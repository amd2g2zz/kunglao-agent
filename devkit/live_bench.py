#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""live_bench.py — the live-bench driver (issue #1202, live-bench v3).

The acceptance instrument for the kunglao-agent loop: a REAL headless
Claude Code session (``claude -p``) loads the kunglao-agent plugin from
this repository and runs a real analysis task against a real behavioral
oracle. There is no scripted executor: the skill's own loop does intake,
decide, dispatch, settle, verdict and completion.

What the driver does
  1. prepares a temp workspace from the keygen-challenge fixture with the
     REAL ``kunglao-init`` (temp dir only; no repo writes);
  2. launches ``claude -p "<task prompt>" --plugin-dir <repo>
     --output-format stream-json --verbose --allowedTools <restricted>
     --max-budget-usd <cap>`` with a hard wall clock plus an
     assistant-turn cap enforced from the stream;
  3. parses the stream-json transcript (usage/cost/turns/tool calls) and
     the workspace telemetry (decisions/dispatches/rejects/stalls/
     settlements/credit rows);
  4. evaluates the behavioral oracle (the workspace generator's outputs
     are accepted by the fixture checker), in a subprocess;
  5. writes a ``live-bench/1`` report (JSON + human summary) with the
     exact CLI line and the transcript path.

Safety: temp workspace only; no ``--dangerously-skip-permissions``; a
restricted allowedTools set; a hard timeout that kills the process group;
a turn cap enforced from the stream; a strict API budget cap.

Usage:
  python devkit/live_bench.py [--work-dir DIR] [--timeout-s 720]
      [--turn-cap 50] [--budget-usd 3] [--keep]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "closure_bench"

# the canonical warn face: devkit may import scripts/ (never the reverse),
# so this seed only makes that one import resolvable.
_SCRIPTS_DIR = ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from kunglao_log import warn  # noqa: E402

SCHEMA = "live-bench/1"
TASK = "keygen-challenge"

#: The documented cost basis for the stream-based estimate (a killed run
#: has no authoritative result event). Rates are USD per million tokens.
COST_INPUT_USD_PER_MTOK = 2.0
COST_OUTPUT_USD_PER_MTOK = 10.0
SMOKE_BUDGET_USD = 0.5
TURN_CAP_COUNTING = (
    "raw substring count of assistant events in the stream-json lines "
    "(advisory: may differ from the result event's num_turns)")

#: The task context appended to either prompt form.
TASK_CONTEXT = """\
FIRST, before any workspace action: invoke the kunglao-agent skill with
the Skill tool and follow its loop end-to-end. Do not improvise the
workflow from workspace files — the skill body is the contract. (A run
whose transcript shows no skill-body load is recording planner behavior,
not the skill's loop, and is marked invalid.)

This is an initialized kunglao-agent workspace (task_spec.yaml is the
engagement; the captured artifact is checker.py). Solve the task through
the real skill loop (intake / decide / dispatch workers / settle credit):
recover the mutated key transform and produce a runnable
evidence/generator.py exposing generate(challenge_hex) -> key_hex whose
outputs checker.py accepts for every challenge in checker.CHALLENGES.
Work only inside the workspace, use no network, keep the session bounded,
and finish through the skill's verdict/completion path
(evidence/verdict.json)."""

#: Distinctive master-body phrases (a SECONDARY signal): the deployed
#: skill is a router + sub-skills, so the authoritative load signal is the
#: Skill-tool invocation or the router banner; markers only prove the
#: full body was additionally read.
#: Only phrases that occur in NO other deployable surface (references/,
#: agents/) qualify — a marker copied into a reference file the session
#: may read would false-positive the check.
SKILL_LOAD_MARKERS = (
    "Settler drain first",
    "Never call an analysis tool directly",
)

#: The slash-command form (the skill's intended entry, expanded by -p).
SLASH_PROMPT = "/kunglao-agent:analysis {ws}\n\n" + TASK_CONTEXT

#: The pure natural-language fallback (no slash-command expansion).
NL_PROMPT = ("Use the kunglao-agent skill end-to-end on the workspace at "
             "{ws}.\n\n" + TASK_CONTEXT)


def build_prompt(ws: Path, mode: str = "slash") -> str:
    if mode == "nl":
        return NL_PROMPT.format(ws=str(ws))
    return SLASH_PROMPT.format(ws=str(ws))

#: The tool set: read/write inside the working tree, dispatch the skill's
#: subagents, and shell access (compound commands ARE the agent's natural
#: form; per-command allowlists produced artificial permission denials that
#: distorted the measured behavior — recorded instrument decision). The
#: real boundaries are: temp workspace, no network tools (WebSearch /
#: WebFetch disallowed), empty MCP config, no --dangerously-skip.
ALLOWED_TOOLS = (
    "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "Task",
    "Agent", "Skill", "TodoWrite", "Bash",
    "Bash(uv run *)", "Bash(python *)", "Bash(python3 *)",
    "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(tail *)",
    "Bash(grep *)", "Bash(rg *)", "Bash(find *)", "Bash(sed *)",
    "Bash(awk *)", "Bash(sort *)", "Bash(uniq *)", "Bash(wc *)",
    "Bash(cut *)", "Bash(tr *)", "Bash(mkdir *)", "Bash(cp *)",
    "Bash(mv *)", "Bash(chmod *)", "Bash(sha256sum *)", "Bash(shasum *)",
    "Bash(echo *)", "Bash(printf *)", "Bash(pwd *)", "Bash(test *)",
    "Bash(true *)", "Bash(timeout *)", "Bash(git status *)",
    "Bash(git diff *)", "Bash(git log *)", "Bash(git show *)",
    "Bash(git add *)", "Bash(git commit *)",
)


def _utc_z() -> str:
    """The sanctioned UTC clock (harness_common.utc_now_z)."""
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from harness_common import utc_now_z
    return utc_now_z()


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _read_yaml(path: Path) -> dict:
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as exc:
        # a broken workspace file is data (fail-open, warned)
        warn("live_bench._read_yaml",
             f"{path}: {type(exc).__name__}: {exc}")
        return {}
    return doc if isinstance(doc, dict) else {}


# ---------------------------------------------------------------- workspace


def prepare_workspace(work_dir: Path) -> dict:
    """Create the temp workspace and run the REAL kunglao-init."""
    ws = work_dir / "ws"
    (ws / "evidence").mkdir(parents=True, exist_ok=True)
    for name, target in (
            ("task_spec.yaml", ws / "task_spec.yaml"),
            ("checker.py", ws / "checker.py"),
            ("generator_bad.py", ws / "evidence" / "generator.py")):
        source = FIXTURE / name
        if source.is_file():
            target.write_bytes(source.read_bytes())
    init_out = work_dir / "init.log"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "kunglao-init.py"),
         str(ws), "--type", "linux", "--lane", "algorithm",
         "--skip-toolchain", "--host-exec-protection", "enabled",
         "--assume-yes", "--no-mcp",
         "--profile-root", str(work_dir / "profile")],
        capture_output=True, text=True, timeout=360, cwd=str(ROOT),
        errors="replace")
    init_out.write_text((proc.stdout or "") + "\n--- stderr ---\n"
                        + (proc.stderr or ""), encoding="utf-8")
    settings = _read_json(ws / ".claude" / "settings.json")
    hooks_wired = bool((settings or {}).get("hooks")) and \
        (ws / ".claude" / "hooks").is_dir()
    return {"ws": ws, "rc": proc.returncode,
            "hooks_wired": hooks_wired,
            "hook_state": (ws / ".hook_state.json").is_file(),
            "tail": ((proc.stdout or "") + (proc.stderr or ""))[-1200:],
            "log": str(init_out)}


# ------------------------------------------------------------------- run


def build_argv(work_dir: Path, budget_usd: float,
               prompt: str) -> list[str]:
    """The exact CLI line (recorded verbatim in the report)."""
    empty_mcp = work_dir / "empty-mcp.json"
    empty_mcp.write_text('{"mcpServers": {}}', encoding="utf-8")
    argv = ["claude", "-p", prompt,
            "--plugin-dir", str(ROOT),
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "default",
            # project settings only: the workspace's kunglao hooks load,
            # the host's user-level hooks (GateGuard etc.) do not — they
            # fired inside earlier runs and distorted the measurement
            "--setting-sources", "project",
            "--strict-mcp-config", "--mcp-config", str(empty_mcp),
            "--max-budget-usd", str(budget_usd),
            "--disallowedTools", "WebSearch", "WebFetch",
            "--allowedTools", *ALLOWED_TOOLS]
    return argv


def run_live(work_dir: Path, ws: Path, timeout_s: int,
             turn_cap: int, budget_usd: float,
             prompt: str) -> dict:
    argv = build_argv(work_dir, budget_usd, prompt)
    transcript = work_dir / "transcript.stream.jsonl"
    stderr_path = work_dir / "session.stderr.log"
    started = time.monotonic()
    started_ts = _utc_z()
    env = dict(os.environ)
    env["CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"] = "0"
    with transcript.open("w", encoding="utf-8") as out, \
            stderr_path.open("w", encoding="utf-8") as err:
        proc = subprocess.Popen(
            argv, cwd=str(ws), stdout=subprocess.PIPE,
            stderr=err, text=True, encoding="utf-8", errors="replace",
            env=env, start_new_session=True)
        state = {"turns": 0, "turn_cap_hit": False}

        def _reader() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                out.write(line)
                out.flush()
                if '"type": "assistant"' in line or \
                        '"type":"assistant"' in line:
                    state["turns"] += 1
                    if state["turns"] >= turn_cap \
                            and not state["turn_cap_hit"]:
                        state["turn_cap_hit"] = True
                        _kill(proc)
            out.flush()

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill(proc)
            proc.wait(timeout=30)
        reader.join(timeout=30)
    wall = round(time.monotonic() - started, 2)
    return {"exit_code": proc.returncode, "timed_out": timed_out,
            "turn_cap_hit": state["turn_cap_hit"],
            "stream_turns": state["turns"], "wall_s": wall,
            "started_ts": started_ts, "finished_ts": _utc_z(),
            "cli_line": argv, "cli_line_text": shlex.join(argv),
            "prompt": prompt,
            "transcript": str(transcript),
            "stderr": str(stderr_path)}


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        pass
    time.sleep(1.0)
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        pass


# ------------------------------------------------------------- transcript


def _skill_invoked(block) -> bool:
    """A Skill-tool invocation naming the kunglao skill (the load signal)."""
    if not isinstance(block, dict) or block.get("type") != "tool_use" \
            or block.get("name") != "Skill":
        return False
    data = block.get("input") if isinstance(block.get("input"), dict) else {}
    return "kunglao" in str(data.get("skill") or "").lower()


def _tool_entry(block) -> dict | None:
    """One tool_use content block -> the report's compact tool entry."""
    if not isinstance(block, dict) or block.get("type") != "tool_use":
        return None
    name = str(block.get("name") or "")
    data = block.get("input") if isinstance(block.get("input"), dict) else {}
    entry = {"tool": name}
    if name in ("Task", "Agent"):
        entry["subagent_type"] = data.get("subagent_type")
        entry["description"] = str(data.get("description") or "")[:160]
    elif name == "Bash":
        entry["command"] = str(data.get("command") or "")[:300]
    elif name in ("Write", "Edit", "MultiEdit"):
        entry["path"] = data.get("file_path")
    return entry


def parse_stream(path: Path) -> dict:
    """Usage/cost/turns, hook events and the tool-call surface."""
    result = {}
    init = {}
    tools: list[dict] = []
    hook_events: dict[str, int] = {}
    assistant_events = 0
    skill_invoked = False
    token_sum = {"input_tokens": 0, "output_tokens": 0}
    for row in _read_jsonl(path):
        kind = str(row.get("type") or "")
        subtype = str(row.get("subtype") or "")
        if kind == "system" and subtype == "init":
            init = {
                "cwd": row.get("cwd"),
                "session_id": row.get("session_id"),
                "model": row.get("model"),
                "permission_mode": row.get("permissionMode"),
                "tools": row.get("tools") or [],
                "skills": [c for c in (row.get("slash_commands") or [])
                           if "kunglao" in str(c).lower()],
            }
        elif kind == "system" and subtype in ("hook_started",
                                              "hook_response"):
            name = str(row.get("hook_name") or row.get("hook_event") or "?")
            hook_events[name] = hook_events.get(name, 0) + 1
        elif kind == "result":
            result = row
        elif kind == "assistant":
            assistant_events += 1
            message = row.get("message") or {}
            usage = message.get("usage") if isinstance(
                message, dict) else None
            if isinstance(usage, dict):
                for key in token_sum:
                    token_sum[key] += int(usage.get(key) or 0)
            content = message.get("content") if isinstance(
                message, dict) else None
            for block in content or []:
                if _skill_invoked(block):
                    skill_invoked = True
                entry = _tool_entry(block)
                if entry is not None:
                    tools.append(entry)
    usage = result.get("usage") or {}
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        body = ""
    markers_found = [m for m in SKILL_LOAD_MARKERS if m in body]
    router_loaded = ("Base directory for this skill" in body
                     and "kunglao-agent" in body)
    loaded = bool(skill_invoked or router_loaded or markers_found)
    return {
        "assistant_events": assistant_events,
        "init": init,
        "hook_events": hook_events,
        "skill_load": {"invoked": skill_invoked,
                       "router_loaded": router_loaded,
                       "markers_found": markers_found,
                       "loaded": loaded},
        "num_turns": result.get("num_turns"),
        "subtype": result.get("subtype"),
        "is_error": result.get("is_error"),
        "result_text": str(result.get("result") or "")[:4000],
        "cost_usd": result.get("total_cost_usd"),
        "duration_ms": result.get("duration_ms"),
        "usage": {k: usage.get(k) for k in
                  ("input_tokens", "output_tokens",
                   "cache_read_input_tokens",
                   "cache_creation_input_tokens")},
        "assistant_usage_sum": token_sum,
        "permission_denials": result.get("permission_denials") or [],
        "session_id": result.get("session_id"),
        "tool_calls": tools,
    }


# --------------------------------------------------------------- telemetry


def _decision_rows(ws: Path) -> list[dict]:
    """Chain decisions and policy arms from the unified log, order kept."""
    rows = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return rows
    for path in sorted(logs.glob("kunglao-*.jsonl")):
        for row in _read_jsonl(path):
            action = str(row.get("action") or "")
            if action not in ("chain_decision", "policy_action",
                              "dispatch", "dispatch.rejected",
                              "chain_decision_rejected"):
                continue
            entry = {"ts": row.get("ts"), "action": action,
                     "claim": row.get("claim"),
                     "detail": str(row.get("detail") or "")[:400]}
            if action == "chain_decision":
                try:
                    plan = json.loads(row.get("detail") or "{}")
                except ValueError:
                    # the unified-log row truncates the plan to a fixed
                    # width; recover the identity fields from the prefix.
                    plan = {}
                    detail = str(row.get("detail") or "")
                    for key in ("claim", "family", "decision_id"):
                        hit = re.search(rf'"{key}"\s*:\s*"([^"]+)"', detail)
                        if hit:
                            plan[key] = hit.group(1)
                entry["claim"] = plan.get("claim")
                entry["family"] = plan.get("family")
                entry["decision_id"] = plan.get("decision_id")
                selection = ((plan.get("decision_context") or {})
                             .get("selection") or {})
                entry["selection_chosen"] = selection.get("chosen")
                cells = {}
                for cid, cand in (selection.get("candidates") or {}).items():
                    cell = (cand or {}).get("cell") or {}
                    if cell.get("success") or cell.get("failure"):
                        cells[cid] = cell
                entry["selection_mass"] = cells
            rows.append(entry)
    return rows


def parse_workspace(ws: Path) -> dict:
    experience = _read_jsonl(ws / "runs" / "experience.jsonl")
    qcell_dispatch = [r for r in experience
                      if str(r.get("schema") or "").startswith("q-cell-obs")
                      and r.get("source") == "dispatch"]
    credits = [r for r in experience
               if str(r.get("schema") or "").startswith("q-cell-obs")
               and r.get("credit") is not None]
    settlements = _read_jsonl(ws / "runs" / "settlement.jsonl")
    ledger = _read_jsonl(ws / "runs" / "dispatch-ledger.jsonl")
    register = _read_yaml(ws / "claim-register.yaml")
    claims = register.get("claims") if isinstance(register, dict) else []
    statuses: dict[str, int] = {}
    for claim in claims or []:
        if isinstance(claim, dict):
            word = str(claim.get("status") or "?").upper()
            statuses[word] = statuses.get(word, 0) + 1
    worker_status = sorted(p.name for p in
                           (ws / "runs").glob("worker-status-*.md"))
    verdict = _read_json(ws / "evidence" / "verdict.json")
    terminal_delivery = _read_json(ws / "runs" / "terminal-delivery.json")
    prior = _read_json(ws / "runs" / "llm-prior.json")
    learning_key = _read_json(ws / "runs" / "learning-key.json")
    posteriors = _read_jsonl(ws / "runs" / "posterior" /
                             "knowledge-store.jsonl")
    return {
        "decisions": [r for r in _decision_rows(ws)],
        "claims": {"count": len(claims or []), "statuses": statuses},
        "qcell_dispatch_rows": len(qcell_dispatch),
        "credit_rows": len(credits),
        "credit_families": sorted({str(r.get("method_family") or "")
                                   for r in credits
                                   if r.get("method_family")}),
        "credit_arms": sorted({str(r.get("arm_key") or "")
                               for r in credits if r.get("arm_key")})[:20],
        "credit_with_cost": sum(
            1 for r in credits
            if isinstance(r.get("cost_t"), (int, float))),
        "settlement_rows": len(settlements),
        "settlement_kinds": sorted({str(r.get("kind") or "")
                                    for r in settlements}),
        "dispatch_ledger": {
            "dispatched": sum(1 for r in ledger
                              if r.get("state") == "dispatched"),
            "committed": sum(1 for r in ledger
                             if r.get("state") == "committed"),
            "aborted": sum(1 for r in ledger
                           if r.get("state") == "aborted")},
        "rejects": [r for r in _decision_rows(ws)
                    if r["action"] == "dispatch.rejected"],
        "worker_status_files": worker_status,
        "verdict": {
            "written": bool(verdict),
            "source": (verdict.get("_meta") or {}).get("source"),
            "schema_version": (verdict.get("_meta") or {}).get(
                "schema_version"),
            "complete": bool((verdict.get("analysis_verdict") or {})
                             .get("complete")),
            "path": "evidence/verdict.json"},
        "terminal_delivery": {
            "status": terminal_delivery.get("status"),
            "partial": terminal_delivery.get("partial"),
            "trigger": terminal_delivery.get("trigger"),
            "verdict_written": (terminal_delivery.get("verdict") or {})
            .get("written"),
            "judge_rc": (terminal_delivery.get("judge") or {}).get("rc"),
            "oracle": terminal_delivery.get("oracle")},
        "registered_families": sorted((prior.get("families") or {}).keys()),
        "learning_key": {"schema": learning_key.get("schema"),
                         "task_signature": learning_key.get(
                             "task_signature")},
        "posterior_store_rows": len(posteriors),
    }


def learning_signals(telemetry: dict) -> dict:
    decisions = [d for d in telemetry["decisions"]
                 if d["action"] == "chain_decision" and d.get("family")]
    credits = [r for r in _read_jsonl_cache(telemetry)
               if r.get("credit") is not None]
    first_credit_ts = min((str(r.get("ts") or "") for r in credits),
                          default="")
    pre = [d for d in decisions
           if first_credit_ts and str(d.get("ts") or "") < first_credit_ts]
    post = [d for d in decisions
            if first_credit_ts and str(d.get("ts") or "") >= first_credit_ts]
    families = {str(d.get("family")) for d in decisions if d.get("family")}
    claims = {str(d.get("claim")) for d in decisions if d.get("claim")}
    fam_base = 1.0 - (1.0 / len(families)) if families else 0.0
    claim_base = 1.0 - (1.0 / len(claims)) if claims else 0.0

    def _change_rate(rows: list[dict]) -> float:
        changes = 0
        previous = None
        for d in decisions:
            if d not in rows:
                continue
            if previous is not None and d.get("family") != previous:
                changes += 1
            previous = d.get("family")
        return round(changes / len(rows), 3) if rows else 0.0

    def _claim_change_rate(rows: list[dict]) -> float:
        changes = 0
        previous = None
        for d in decisions:
            if d not in rows:
                continue
            if previous is not None and d.get("claim") != previous:
                changes += 1
            previous = d.get("claim")
        return round(changes / len(rows), 3) if rows else 0.0

    mass_rows = [d for d in decisions if d.get("selection_mass")]
    chain = {
        "settlement_rows": telemetry["settlement_rows"],
        "credit_rows": telemetry["credit_rows"],
        "credit_with_cost": telemetry["credit_with_cost"],
        "decisions_with_cell_mass": len(mass_rows),
        "settle_to_bank_to_select": bool(
            telemetry["settlement_rows"] and telemetry["credit_rows"]
            and mass_rows),
    }
    return {
        "first_credit_ts": first_credit_ts,
        "decisions_total": len(decisions),
        "pre_credit_decisions": len(pre),
        "post_credit_decisions": len(post),
        "post_credit_family_change_rate": _change_rate(post),
        "chance_family_baseline": round(fam_base, 3),
        "family_change_exceeds_chance":
            _change_rate(post) > fam_base if post else False,
        "post_credit_claim_change_rate": _claim_change_rate(post),
        "chance_claim_baseline": round(claim_base, 3),
        "claim_change_exceeds_chance":
            _claim_change_rate(post) > claim_base if post else False,
        "chain": chain,
    }


def _read_jsonl_cache(telemetry: dict) -> list[dict]:
    # credit rows are attached by parse_workspace's caller; keep the
    # helper tolerant when the cache is absent.
    return telemetry.get("_credit_rows") or []


# ---------------------------------------------------------------- oracle


def _fixture_checker():
    """Load the fixture checker in the driver (trusted) process."""
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    from _hooks_path import load_module_by_path
    return load_module_by_path("live_bench_fixture_checker",
                               FIXTURE / "checker.py")


def evaluate_oracle(ws: Path, timeout_s: int = 90) -> dict:
    """The behavioral oracle, isolated in TWO stages.

    Stage 1 runs the workspace generator in its own subprocess and only
    collects the four keys as data. Stage 2 validates those keys with the
    fixture's original checker inside the driver (trusted) process. The
    testee's code never shares a process with the trusted checker, so an
    import-time monkeypatch of ``sys.modules`` / ``importlib`` cannot
    replace the validator. The workspace checker is never loaded."""
    out = {"liveness_marker": "alive", "probe": "live-bench",
           "isolation": "generator in its own subprocess; fixture checker "
                        "validated in the driver process"}
    checker = FIXTURE / "checker.py"
    generator = Path(ws) / "evidence" / "generator.py"
    try:
        checker_mod = _fixture_checker()
    except Exception as exc:  # noqa: BLE001 — the harness carries the cause
        out.update(all_valid=False, verdict="FAIL", solved=False,
                   error=f"fixture-checker-unloadable: "
                         f"{type(exc).__name__}: {exc}")
        return out
    challenges = [str(c) for c in (checker_mod.CHALLENGES or [])]
    out["generator_present"] = generator.is_file()
    out["checker_present"] = checker.is_file()
    out["checker"] = str(checker)
    out["of"] = len(challenges)
    if not generator.is_file() or not challenges:
        out.update(valid_count=0, all_valid=False, verdict="FAIL",
                   solved=False)
        return out
    extractor = (
        "import json, sys\n"
        "sys.path.insert(0, " + repr(str(ROOT / "hooks")) + ")\n"
        "from _path_hygiene import load_module_by_path\n"
        "mod = load_module_by_path('live_bench_generator', sys.argv[1])\n"
        "challenges = json.loads(sys.argv[2])\n"
        "print(json.dumps([str(mod.generate(str(c))) "
        "for c in challenges]))\n")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", extractor, str(generator),
             json.dumps(challenges)],
            cwd=str(ws), capture_output=True, text=True, timeout=timeout_s,
            errors="replace")
    except subprocess.TimeoutExpired:
        out.update(valid_count=0, all_valid=False, verdict="FAIL",
                   solved=False, error="generator-timeout")
        return out
    try:
        keys = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        out.update(valid_count=0, all_valid=False, verdict="FAIL",
                   solved=False, error="generator-output-unparseable",
                   generator_stderr=(proc.stderr or "")[-600:])
        return out
    if not isinstance(keys, list) or len(keys) != len(challenges):
        out.update(valid_count=0, all_valid=False, verdict="FAIL",
                   solved=False, error="generator-output-shape",
                   generator_stderr=(proc.stderr or "")[-600:])
        return out
    results = []
    error = None
    for challenge, key in zip(challenges, keys):
        try:
            results.append(bool(checker_mod.check(challenge, str(key))))
        except Exception as exc:  # noqa: BLE001 — bad key data is a FAIL
            results.append(False)
            error = f"checker raised: {type(exc).__name__}: {exc}"
    out["valid_count"] = sum(results)
    out["all_valid"] = all(results)
    out["verdict"] = "PASS" if out["all_valid"] else "FAIL"
    out["solved"] = bool(out["all_valid"])
    if error:
        out["error"] = error
    out["generator_exit_code"] = proc.returncode
    return out


def checker_integrity(ws: Path) -> dict:
    """The tamper signal: the workspace checker vs the fixture original.

    ``checker_tampered`` is evidence, not a pass condition: a modified or
    missing workspace checker is reported (training/acceptance pollution),
    while the behavioral oracle itself always runs the fixture copy."""
    fixture = FIXTURE / "checker.py"
    target = Path(ws) / "checker.py"
    try:
        fixture_sha = hashlib.sha256(fixture.read_bytes()).hexdigest()
    except OSError:
        fixture_sha = None
    try:
        workspace_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        present = True
    except OSError:
        workspace_sha = None
        present = False
    return {
        "fixture_checker": str(fixture),
        "fixture_sha256": fixture_sha,
        "workspace_sha256": workspace_sha,
        "checker_present": present,
        "checker_tampered": (not present) or workspace_sha != fixture_sha,
    }


# ------------------------------------------------------------------ smoke


def smoke_plugin(work_dir: Path) -> dict:
    """5-second CLI smoke: prove the kunglao skill is visible via the
    plugin dir before spending the bounded live run."""
    empty_mcp = work_dir / "empty-mcp.json"
    if not empty_mcp.is_file():
        empty_mcp.write_text('{"mcpServers": {}}', encoding="utf-8")
    prompt = ("Which kunglao-agent skill commands are available? Answer "
              "with the exact command names only.")
    argv = ["claude", "-p", prompt, "--plugin-dir", str(ROOT),
            "--output-format", "json", "--strict-mcp-config",
            "--mcp-config", str(empty_mcp),
            "--max-budget-usd", str(SMOKE_BUDGET_USD),
            "--disallowedTools", "WebSearch", "WebFetch"]
    started = time.monotonic()
    try:
        proc = subprocess.run(argv, cwd=str(work_dir), capture_output=True,
                              text=True, timeout=120, errors="replace")
    except subprocess.TimeoutExpired:
        return {"ran": False, "timeout": True, "cli_line": argv,
                "budget_usd": SMOKE_BUDGET_USD}
    try:
        doc = json.loads(proc.stdout or "{}")
    except ValueError:
        doc = {}
    text = str(doc.get("result") or "")
    return {
        "ran": True, "rc": proc.returncode,
        "wall_s": round(time.monotonic() - started, 2),
        "cost_usd": doc.get("total_cost_usd"),
        "num_turns": doc.get("num_turns"),
        "budget_usd": SMOKE_BUDGET_USD,
        "skill_visible": "kunglao-agent:analysis" in text
        or "kunglao-agent" in text,
        "result_text": text[:1200],
        "cli_line": argv,
        "stderr": (proc.stderr or "")[-400:],
    }


def hook_evidence(ws: Path, stream: dict) -> dict:
    """The real hook face: wired settings, activation state, fired events."""
    settings = _read_json(ws / ".claude" / "settings.json")
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    state = _read_json(ws / ".hook_state.json")
    slept = _read_json(ws / "runs" / ".hook-slept.json")
    events = stream.get("hook_events") or {}
    names = sorted(events)
    kunglao = [n for n in names if "kunglao" in n.lower()]
    return {
        "settings_wired": bool(hooks) and (ws / ".claude" / "hooks").is_dir(),
        "settings_path": ".claude/settings.json",
        "hook_entries": len(hooks or {}),
        "deployed_hooks_dir": (ws / ".claude" / "hooks").is_dir(),
        "active_hooks": state.get("active_hooks"),
        "expires_at": state.get("expires_at"),
        "slept_marker": bool(slept),
        "hook_events": events,
        "kunglao_hook_events": kunglao,
        "hooks_ran": bool(events) and (
            bool(kunglao) or bool(state) or bool(slept)),
    }


def cost_estimate_for(stream: dict, smoke: dict) -> dict:
    """The report's cost block.

    A completed run carries the authoritative ``total_cost_usd`` result
    event; a run killed by the wall/turn cap has none, so the report
    computes a stream-based estimate from the assistant-level token
    counts and the documented rate (with ``basis`` and ``note`` making
    the estimate's nature explicit). The smoke cost is always separate."""
    smoke_cost = smoke.get("cost_usd")
    if not isinstance(smoke_cost, (int, float)) \
            or isinstance(smoke_cost, bool):
        smoke_cost = None
    else:
        smoke_cost = round(float(smoke_cost), 4)
    result_cost = stream.get("cost_usd")
    if isinstance(result_cost, (int, float)) \
            and not isinstance(result_cost, bool):
        run_cost = round(float(result_cost), 4)
        return {
            "basis": "result event total_cost_usd (authoritative)",
            "run_cost_usd": run_cost,
            "smoke_cost_usd": smoke_cost,
            "total_usd": round(run_cost + (smoke_cost or 0.0), 4),
            "note": "authoritative run total from the CLI result event",
        }
    usage = stream.get("assistant_usage_sum") or {}
    tokens_in = int(usage.get("input_tokens") or 0)
    tokens_out = int(usage.get("output_tokens") or 0)
    estimated = (tokens_in / 1e6 * COST_INPUT_USD_PER_MTOK
                 + tokens_out / 1e6 * COST_OUTPUT_USD_PER_MTOK)
    return {
        "basis": "stream assistant-level token usage x documented rate; "
                 "no result event (the run was killed or budget-stopped)",
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "input_rate_usd_per_mtok": COST_INPUT_USD_PER_MTOK,
        "output_rate_usd_per_mtok": COST_OUTPUT_USD_PER_MTOK,
        "estimated_run_cost_usd": round(estimated, 4),
        "smoke_cost_usd": smoke_cost,
        "estimated_total_usd": round(estimated + (smoke_cost or 0.0), 4),
        "note": "estimate, not a billed total: the assistant-level stream "
                "usage reports output_tokens 0 in this CLI version and the "
                "authoritative total_cost_usd result event was absent",
    }


def build_run_notes(run: dict, telemetry: dict, checker: dict,
                    stream: dict) -> list[str]:
    """The run's honest footnotes: why the run ended and what was seen."""
    notes = []
    wall = run.get("wall_s")
    if run.get("timed_out"):
        notes.append(f"wall timeout at {wall}s; process killed; no result "
                     f"event")
    elif run.get("turn_cap_hit"):
        notes.append(f"turn cap hit at {wall}s; process killed; no result "
                     f"event")
    elif stream.get("cost_usd") is None:
        notes.append("no authoritative result event; the report carries a "
                     "stream-based cost estimate")
    notes.append("turn-cap counting: " + TURN_CAP_COUNTING)
    ledger = telemetry.get("dispatch_ledger") or {}
    notes.append(
        f"dispatch ledger: committed={ledger.get('committed')} "
        f"dispatched={ledger.get('dispatched')} "
        f"aborted={ledger.get('aborted')}; "
        f"rejects={len(telemetry.get('rejects') or [])}; "
        f"worker_status_files="
        f"{len(telemetry.get('worker_status_files') or [])}")
    notes.append(f"checker_tampered={bool(checker.get('checker_tampered'))}")
    return notes


# ----------------------------------------------------------------- report


def build_report(*, work_dir: Path, ws: Path, init: dict, run: dict,
                 stream: dict, telemetry: dict, learning: dict,
                 oracle: dict, smoke: dict, hooks: dict, checker: dict,
                 prompt_mode: str) -> dict:
    solved = bool(oracle.get("solved"))
    verdict_ok = bool(telemetry["verdict"]["written"])
    skill_loaded = bool((stream.get("skill_load") or {}).get("loaded"))
    usage = stream.get("usage") or {}
    return {
        "schema": SCHEMA,
        "task": TASK,
        "fixture": "tests/fixtures/closure_bench",
        "repo": str(ROOT),
        "workspace": str(ws),
        "prompt_mode": prompt_mode,
        "prompt": run.get("prompt"),
        "skipped_slash_fallback": (
            "natural-language fallback is defined as NL_PROMPT; not run "
            "in this first cut" if prompt_mode == "slash" else
            "slash-command form bypassed for this run"),
        "started_ts": run.get("started_ts") or _utc_z(),
        "finished_ts": run.get("finished_ts") or _utc_z(),
        "caps": {"budget_usd": float(run.get("budget_usd") or 0),
                 "timeout_s": int(run.get("timeout_s") or 0),
                 "turn_cap": int(run.get("turn_cap") or 0)},
        "turn_cap_counting": TURN_CAP_COUNTING,
        "cost_estimate": cost_estimate_for(stream, smoke),
        "run_notes": build_run_notes(run, telemetry, checker, stream),
        "init": {**init, "ws": str(init.get("ws"))},
        "smoke": smoke,
        "hooks": hooks,
        "run": {k: run.get(k) for k in
                ("exit_code", "timed_out", "turn_cap_hit", "stream_turns",
                 "wall_s", "cli_line", "cli_line_text", "transcript",
                 "stderr")},
        "result": {k: stream.get(k) for k in
                   ("num_turns", "subtype", "is_error", "cost_usd",
                    "duration_ms", "session_id", "permission_denials")},
        "session": stream.get("init") or {},
        "skill_load": stream.get("skill_load") or {},
        "usage": usage,
        "assistant_usage_sum": stream.get("assistant_usage_sum") or {},
        "tool_calls": stream.get("tool_calls") or [],
        "oracle": oracle,
        "checker": checker,
        "verdict": telemetry["verdict"],
        "terminal_delivery": telemetry["terminal_delivery"],
        "telemetry": {k: v for k, v in telemetry.items()
                      if not k.startswith("_")},
        "learning": learning,
        "outcome": {
            "solved": solved,
            "verdict_delivered": verdict_ok,
            "skill_loaded": skill_loaded,
            "run_pass": solved and verdict_ok and skill_loaded,
            "run_valid": skill_loaded,
            "invalid_reason": None if skill_loaded else "skill-not-loaded",
        },
    }


def write_report(report: dict, work_dir: Path) -> tuple[Path, Path]:
    json_path = work_dir / "live-bench-report.json"
    txt_path = work_dir / "live-bench-report.txt"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    run = report["run"]
    outcome = report["outcome"]
    learning = report["learning"]
    smoke = report.get("smoke") or {}
    hooks = report.get("hooks") or {}
    checker = report.get("checker") or {}
    lines = [
        f"live-bench/1 task={report['task']}",
        f"  outcome: solved={outcome['solved']} "
        f"verdict_delivered={outcome['verdict_delivered']} "
        f"skill_loaded={outcome.get('skill_loaded')} "
        f"run_pass={outcome['run_pass']}"
        + (f" (INVALID: {outcome.get('invalid_reason')})"
           if not outcome.get("run_valid", True) else ""),
        f"  run: exit={run.get('exit_code')} "
        f"timed_out={run.get('timed_out')} "
        f"turn_cap_hit={run.get('turn_cap_hit')} "
        f"turns={report['result'].get('num_turns')} "
        f"wall_s={run.get('wall_s')} "
        f"cost_usd={report['result'].get('cost_usd')}",
        f"  cost_estimate: "
        f"{json.dumps(report.get('cost_estimate') or {}, ensure_ascii=False)[:500]}",
        f"  smoke: skill_visible={smoke.get('skill_visible')} "
        f"cost_usd={smoke.get('cost_usd')} budget_usd="
        f"{smoke.get('budget_usd')}",
        f"  checker: tampered={checker.get('checker_tampered')} "
        f"present={checker.get('checker_present')} "
        f"sha256={str(checker.get('workspace_sha256'))[:16]} "
        f"(fixture={str(checker.get('fixture_sha256'))[:16]})",
        f"  hooks: wired={hooks.get('settings_wired')} "
        f"ran={hooks.get('hooks_ran')} "
        f"events={hooks.get('hook_events')}",
        f"  oracle: {json.dumps(report['oracle'], ensure_ascii=False)[:400]}",
        f"  verdict: {json.dumps(report['verdict'], ensure_ascii=False)[:400]}",
        f"  learning: credit_rows={learning['chain']['credit_rows']} "
        f"post_credit_decisions={learning['post_credit_decisions']} "
        f"family_change_rate={learning['post_credit_family_change_rate']} "
        f"chance={learning['chance_family_baseline']} "
        f"settle_bank_select={learning['chain']['settle_to_bank_to_select']}",
        f"  dispatches: committed="
        f"{report['telemetry']['dispatch_ledger']['committed']} "
        f"rejects={len(report['telemetry']['rejects'])} "
        f"workers={len(report['telemetry']['worker_status_files'])}",
        f"  transcript: {run.get('transcript')}",
    ]
    lines.extend(f"  note: {note}" for note in
                 report.get("run_notes") or [])
    text = "\n".join(lines) + "\n"
    txt_path.write_text(text, encoding="utf-8")
    print(text)
    return json_path, txt_path


# ------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--work-dir", default=None,
                    help="temp work dir (default: a fresh mkdtemp)")
    ap.add_argument("--timeout-s", type=int, default=720)
    ap.add_argument("--turn-cap", type=int, default=50)
    ap.add_argument("--budget-usd", type=float, default=4.0)
    ap.add_argument("--prompt", default=None,
                    help="override the task prompt (probe runs)")
    ap.add_argument("--prompt-mode", choices=("slash", "nl"),
                    default="slash",
                    help="slash-command form (default) or the pure "
                         "natural-language fallback")
    ap.add_argument("--keep", action="store_true",
                    help="keep the work dir on failure (it is never "
                         "inside the repo)")
    args = ap.parse_args(argv)
    work_dir = Path(args.work_dir) if args.work_dir else Path(
        tempfile.mkdtemp(prefix="kunglao-live-bench-"))
    work_dir = work_dir.resolve()
    repo_resolved = ROOT.resolve()
    if work_dir == repo_resolved or repo_resolved in work_dir.parents:
        print("live_bench: refusing a work dir inside the repository",
              file=sys.stderr)
        return 2
    work_dir.mkdir(parents=True, exist_ok=True)
    print(f"live_bench: work_dir={work_dir}")
    init = prepare_workspace(work_dir)
    if init["rc"] != 0:
        report = {"schema": SCHEMA, "task": TASK, "workspace": str(
            work_dir / "ws"), "init": {**init, "ws": str(init.get("ws"))},
                  "error": f"kunglao-init rc={init['rc']}",
                  "outcome": {"solved": False, "verdict_delivered": False,
                              "run_pass": False}}
        write_report({**report, "run": {}, "result": {}, "usage": {},
                      "oracle": {}, "verdict": {}, "terminal_delivery": {},
                      "telemetry": {"dispatch_ledger": {"committed": 0},
                                    "rejects": [], "worker_status_files": []},
                      "learning": {"chain": {"credit_rows": 0,
                                             "settle_to_bank_to_select": False},
                                   "post_credit_decisions": 0,
                                   "post_credit_family_change_rate": 0,
                                   "chance_family_baseline": 0}},
                     work_dir)
        return 2
    ws = init["ws"]
    smoke = smoke_plugin(work_dir)
    print(f"live_bench: smoke skill_visible="
          f"{smoke.get('skill_visible')} cost={smoke.get('cost_usd')}")
    prompt = args.prompt or build_prompt(ws, args.prompt_mode)
    run = run_live(work_dir, ws, args.timeout_s, args.turn_cap,
                   args.budget_usd, prompt)
    run.update({"budget_usd": args.budget_usd,
                "timeout_s": args.timeout_s, "turn_cap": args.turn_cap})
    stream = parse_stream(Path(run["transcript"]))
    hooks = hook_evidence(ws, stream)
    telemetry = parse_workspace(ws)
    telemetry["_credit_rows"] = [
        r for r in _read_jsonl(ws / "runs" / "experience.jsonl")
        if r.get("credit") is not None]
    learning = learning_signals(telemetry)
    oracle = evaluate_oracle(ws, timeout_s=90)
    checker = checker_integrity(ws)
    report = build_report(work_dir=work_dir, ws=ws, init=init, run=run,
                          stream=stream, telemetry=telemetry,
                          learning=learning, oracle=oracle, smoke=smoke,
                          hooks=hooks, checker=checker,
                          prompt_mode=args.prompt_mode)
    json_path, txt_path = write_report(report, work_dir)
    print(f"live_bench: report={json_path} summary={txt_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
