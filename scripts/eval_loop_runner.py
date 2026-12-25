#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""eval_loop_runner.py — the loop arm runner (issue #334).

Runs the FULL kunglao framework loop as an autonomous end-to-end
evaluation task: the loop launch is a REAL Claude Code + kunglao-plugin
session doing real analysis — NO loop simulation, no scripted dispatches,
no mocked telemetry. The runner's ONLY jobs:

    1. FRESH WORKSPACE   kunglao-init into a per-run workspace dir with
                         the task's three anchors (#191: goal_verbatim /
                         success_criterion / verification_method — landed
                         verbatim through the --resolve intake answers) and
                         the target as the analysis subject (bins/ + the
                         scaffold's relative layout);
    2. REAL SESSION      headless `claude -p` with the workspace as cwd,
                         the plugin loaded (--plugin-dir), the explicit
                         restricted permission boundary (default mode +
                         allowlist + empty MCP + no WebSearch/WebFetch),
                         the USD budget cap wired (--max-budget-usd) and
                         a wall-clock cap the runner enforces by killing
                         the session's whole process group;
    3. WAIT + HARVEST    after session exit, read the ledgers the loop
                         actually WROTE and compute the loop metrics FROM
                         THOSE FILES: converged (convergence_check
                         decision), rounds (.convergence_ledger.jsonl
                         snapshot rows — the priority_ratio.round_index
                         tick axis), dispatch count + factor vectors (#12,
                         runs/mission_ledger.yaml), oracle case green rate
                         (runs/oracle-status.json), PROVEN claims
                         (claim-register.yaml), token spend
                         (the settlement family's cost-event rows + the
                         session's own cost
                         report), the #136 task_terminal_settlement row
                         (runs/logs/kunglao-*.jsonl);
    4. FINAL CHECK       the task's mechanical checker (the #299 face) on
                         the loop's deliverable (a small extractor maps the
                         workspace's answer into candidate form);
    5. RESULTS           kunglao-eval-results/1 rows with arm=loop —
                         comparable with the #236 bare rows.
    6. EXPERIENCE        issue 396 v0.1.6 recording face at worker-return
                         and terminal (see _record_experience): tc journal,
                         situation snapshot, triples.csv — pure recording,
                         zero decision impact.
    7. SETTLEMENT        issue #966: the runner-native settlement face
                         (LOOP arm) — a solo session never dispatches, so
                         the runner writes the pending dispatch row itself
                         and settles the graded credit through the same
                         scalar handler a worker settlement uses (see
                         runner_settlement_face). Fail-open; the verdict
                         row is unaffected.

Budget/cancellation: budget exhaustion is a TERMINAL metric row
(loop.status=exhausted), never a crash, on BOTH kill faces — the runner's
wall-cap SIGKILL (timed_out) and the CLI's own --max-budget-usd stop
(print mode exits rc=1 with a cost report at/over the cap) — whatever the
loop wrote before the kill is still harvested and graded. A sub-budget
rc!=0 exit is a genuine session_error.

Workspace-escape gate (exp3, boundary widened by the P1 audit): the
integrity surface — the harness surface (agents/ hooks/ skills/
scripts/) PLUS the graded surface (eval/v1/tasks/** — ground_truth.json,
per-unit checkers, task specs, chain/reference goldens, targets) — is
hashed BEFORE each session spawn and AFTER its exit; on drift the files
are restored from HEAD (git checkout --), a loud harness_drift event row
lands in <out>/harness-events.jsonl, and the session row is marked
harness_contaminated (diagnostic — the verdict is unaffected, grading
already ran). The graders themselves (scripts/eval_checker.py,
eval_chain_grader.py, eval_dataset.py, eval_targets.py) sit inside
scripts/ and were already covered; the P1 gap was the tasks tree.

Gap-closure mechanizations (exp5, from the distilled cards):
    M1  WALL PARTITION  the runner owns the wall cap, so it COMMUNICATES
        the cap into each session's task prompt as a first-class
        WALL_BUDGET_PARTITION block (solo-attempt hard cap at 50% wall,
        deliverable due before a 300s reserve) — the case-dispatch-budget
        partition contract, not a behavior rule;
    M2  GAP-REDO ROUND  when a session ends with a delivered candidate
        that FAILS the mechanical checker and wall+budget remain, the
        runner spawns ONE gap-redo session in the SAME workspace: the
        prompt carries the checker GAP (GAP-shape only — which faces
        failed and by how much, never the checker's derived answer, per
        the repo's redo discipline); the redo's verdict replaces the
        original (checker-strict); one redo max.

EXP-8 high-ROI injections (same discipline — contract communication in
the prompt, zero new machinery):
    I1  DELIVERABLE SCHEDULE  the wall-partition block grows the
        deliverable-first schedule (draft on disk by 50% wall, improve
        continuously; the CURRENT on-disk state is graded at the cap).
    I2  LAYER_CHECKPOINTS     chain-tier prompts name the grader's exact
        layer_out/ paths (exp4: 13/14 sessions scored 0/N despite real
        peels — the convention was invisible).
    I3  SELF_CHECK            registered families (crypto/kdf/sign) get
        their probe pattern injected (templates/selfcheck/) so a wrong
        deliverable is caught in-session.
    I4  FACTOR SETTLE         one final mission-ledger sample at session
        end — exp4's dispatch-tick face read 0 on all units because the
        last value_m sample predated the late dispatches.
    I5  T1_DIRECT             the T-1 affirmative one-liner (the demoted
        toolfirst advisory never had an affirmative replacement).

Harness neutrality: the session launch goes through ONE thin adapter
(launch_session / build_claude_argv) — the pi face swaps at v0.2 by
replacing the adapter alone. Tests drive the seam with an env/cmd-
overridable session command (a stub that writes a plausible ledger —
clearly labeled test-only); the PRODUCTION path invokes the real `claude`
CLI. PRIVACY: smoke-tier tasks only — synthetic, constructed targets.

Usage:
  eval_loop_runner.py --tasks py-derive-v1 [--tier smoke]
                      [--budget-usd 2.0] [--wall-cap-s 1800]
                      [--session-cmd CMD] [--plugin-dir DIR] [--out DIR]

Exit: 0 run completed (arm FAIL/exhausted rows are measurements, the #236
convention); 2 refusal (unknown task).

stdlib + yaml only (the repo's runtime deps).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from _common import scripts_bootstrap

SCRIPT_DIR = scripts_bootstrap()

import eval_dataset as ds
import eval_smoke_runner as rnr
import tuition_curve
from rlvr import family_playbook
from rlvr import playbook_distill

try:  # repo runtime dep (eval_dataset already requires it)
    import yaml
except ImportError:  # pragma: no cover - env guard, mirrors eval_dataset
    yaml = None

ARM = "loop"
ENV_SESSION_CMD = "KUNGLAO_LOOP_SESSION_CMD"

#: the run-lifecycle events the loop's stop face consumes
#: (event_loop.LoopState.update is the ONLY converged/exhausted flag
#: writer — without a producer the loop could never stop on its own
#: terminal judgments; rc7 s0c wired the declared producer)
_RUN_COMPLETED_KIND = "run.completed"
_RUN_EXHAUSTED_KIND = "run.exhausted"


class RunLifecycleEvents:
    """The declared producer for run.completed / run.exhausted.

    The loop's stop condition reads these two events (LoopState.update
    flips converged/exhausted — event_loop._should_stop reads ONLY these
    flags, budget, and refs), so a task run that lands its terminal row
    must announce itself. Fail-open: a broken emit is one loud WARN,
    never a verdict-row fault."""

    def __init__(self, ws: Path | None) -> None:
        self._ws = ws

    def completed(self, task: str, verdict: str) -> None:
        self._emit(_RUN_COMPLETED_KIND, {"task": task, "verdict": verdict})

    def exhausted(self, task: str) -> None:
        self._emit(_RUN_EXHAUSTED_KIND, {"task": task})

    def terminal(self, task: str, *, status: str, verdict: str) -> None:
        """The row-terminal dispatch: an exhausted status announces
        run.exhausted; any other landing announces run.completed."""
        if status == "exhausted":
            self.exhausted(task)
        else:
            self.completed(task, verdict)

    def _emit(self, kind: str, detail: dict) -> None:
        if self._ws is None:
            return
        try:
            import event_loop  # noqa: PLC0415 — leaf, fail-open face
            event_loop.emit(self._ws, kind, detail)
        except Exception as exc:  # noqa: BLE001 — telemetry, never the verdict
            print(f"[kunglao-agent] run-lifecycle event emit FAILED "
                  f"({type(exc).__name__}: {exc}) — verdict row unaffected",
                  file=sys.stderr)


DEFAULT_BUDGET_USD = 2.0
DEFAULT_WALL_CAP_S = 1800.0
INIT_TIMEOUT_S = 300.0
CONV_TIMEOUT_S = 120.0

# M1 (exp5): the wall partition the runner COMMUNICATES into each task
# prompt (case-dispatch-budget-partition Rule 1 — orchestrators that
# analyze solo past 60-90% wall dispatch too late to matter; the runner
# owns the cap, so the cap must travel with the task).
SOLO_PARTITION_FRACTION = 0.5     # solo/direct attempt hard cap (of wall)
DELIVERABLE_RESERVE_S = 300.0     # final deliverable due before this much
                                  # residual wall (the checker+harvest tail)

# M2 (exp5): gap-redo round gates. A redo with less than this much wall or
# budget left is dispatch theater (the card's own rule: workers need a
# window that can actually finish) — suppressed, reason recorded.
MIN_REDO_WALL_S = 600.0
MIN_REDO_BUDGET_USD = 1.0

# I5 (exp8): the T-1 affirmative. The toolfirst advisory demotion removed
# the negative gate but never added the affirmative — CC-default 12/12
# proves a direct-execution path exists on every unit; the loop prompt now
# states it (one line, conditional wording; the control arm stays neutral).
T1_DIRECT_LINE = (
    "T1_DIRECT: if a registered tool directly covers this task, execute "
    "it first before any decomposition (tool-catalog: <name> if "
    "applicable).")

# I3 (exp8) + issue 380 P3-5: family -> self-check probe shape, DERIVED from
# the per-family template convention — no hard special-case map keyed on
# family strings (the special-case-instead-of-algorithm disease). A
# family is registered by shipping templates/selfcheck/probe-<shape>.md
# whose header names the shape and the family it is injected for:
#   <!-- probe shape: crypto (pair-match) — injected for family X -->
# Adding family issue 4 is adding a template file — zero code change — and the
# map can never drift from the templates it points at.
SELFCHECK_TEMPLATE_DIR = (Path(__file__).resolve().parent.parent
                          / "templates" / "selfcheck")

_PROBE_HEADER_RE = re.compile(
    r"probe shape:\s*(?P<shape>\S+).*?injected for family\s+(?P<family>\S+)")


def derive_family_probe_shapes(template_dir: Path) -> dict[str, str]:
    """The template-convention reader (issue 380 P3-5): parse every
    probe-*.md header in ``template_dir`` into {family: shape}.
    Fail-open: an absent dir, an unreadable file or a headerless
    template contributes nothing (never raises)."""
    shapes: dict[str, str] = {}
    tdir = Path(template_dir)
    if not tdir.is_dir():
        return shapes
    for p in sorted(tdir.glob("probe-*.md")):
        try:
            head = p.read_text("utf-8", errors="replace")[:512]
        except OSError:
            continue
        m = _PROBE_HEADER_RE.search(head)
        if m:
            shapes[m.group("family")] = m.group("shape")
    return shapes


# I3 (exp8): exactly three registered families today — crypto/kdf/sign.
# Evidence: mod-crypto-l1 delivered a candidate graded 0/20 — a wrong
# deliverable an in-session probe would have caught.
FAMILY_PROBE_SHAPES = derive_family_probe_shapes(SELFCHECK_TEMPLATE_DIR)

# the loop prompt's mandated deliverable (the extractor's primary face)
DELIVERABLE_DIR = ("runs", "deliverables")

# fallback extractor scan order (deterministic; after the primary path)
FALLBACK_SCAN_DIRS = ("runs/deliverables", "deliverables", "scratch",
                      "analyses", "evidence")
# checker-internal artifacts that are never candidates
_EXCLUDE_PREFIXES = ("harness-", "probes-", "license-config-")

DEFAULT_TYPES = {"darwin": "macos", "linux": "linux"}

RC_OK, RC_REFUSED = 0, 2


def _fail(msg: str) -> None:
    print(f"FAILURE code=BAD_TASK detail={msg}", file=sys.stderr)
    print("VERDICT REFUSED", file=sys.stderr)


def _warn_fail_open(op: str, exc: Exception) -> None:
    """issue 380 P3-9: fail-open telemetry degradations keep their liveness
    posture (never raise, never change the return shape) but leave ONE
    trace — the shared _boot.warn idiom: a stderr WARN naming the
    operation + reason, rate-limited to once per op until the reason
    changes (the issue 275 batch-3 pattern). Incident-path prints
    (kill/restore) stay raw and loud ON PURPOSE: every incident's remedy
    failure must be visible, not rate-limited away."""
    from _boot import warn
    warn(op, f"{type(exc).__name__}: {exc}")


# ----------------------------------------------------------------- launch
# The explicit restricted permission boundary the bench driver uses
# (devkit/live_bench.py::ALLOWED_TOOLS — kept in sync): the session runs
# under --permission-mode default, an empty MCP config, no WebSearch /
# WebFetch, and this allowlist instead of bypassPermissions.
EVAL_ALLOWED_TOOLS = (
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


def _empty_mcp_config() -> Path:
    """A per-session empty MCP config file (the restricted boundary's
    --strict-mcp-config target); never written inside the graded dir."""
    fd, name = tempfile.mkstemp(prefix="kunglao-eval-mcp-",
                                suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write('{"mcpServers": {}}')
    return Path(name)


def default_plugin_dir() -> Path:
    """The repo root (holds .claude-plugin/plugin.json)."""
    return SCRIPT_DIR.parent


def build_claude_argv(prompt: str, plugin_dir: Path,
                      budget_usd: float, *,
                      mcp_config: Path) -> list[str]:
    """The PRODUCTION session face: the real `claude` CLI's documented
    flags (claude 2.1.270): -p print mode; --plugin-dir loads the
    kunglao plugin for this session; --permission-mode default with the
    restricted --allowedTools list and no WebSearch/WebFetch; empty MCP
    config (--strict-mcp-config); --output-format json yields the
    machine-parseable result + cost report; --max-budget-usd is the
    CLI-side spend cap (print mode)."""
    return [
        "claude", "-p", prompt,
        "--plugin-dir", str(plugin_dir),
        "--permission-mode", "default",
        "--setting-sources", "project",
        "--strict-mcp-config", "--mcp-config", str(mcp_config),
        "--output-format", "json",
        "--max-budget-usd", str(budget_usd),
        "--disallowedTools", "WebSearch", "WebFetch",
        "--allowedTools", *EVAL_ALLOWED_TOOLS,
    ]


def build_cc_default_argv(prompt: str, budget_usd: float, *,
                          mcp_config: Path) -> list[str]:
    """The CC-DEFAULT arm face: the same CLI invocation with the kunglao
    plugin flags REMOVED — default Claude Code harness, no plugin hooks,
    same restricted permission boundary as the production face."""
    return [
        "claude", "-p", prompt,
        "--permission-mode", "default",
        "--setting-sources", "project",
        "--strict-mcp-config", "--mcp-config", str(mcp_config),
        "--output-format", "json",
        "--max-budget-usd", str(budget_usd),
        "--disallowedTools", "WebSearch", "WebFetch",
        "--allowedTools", *EVAL_ALLOWED_TOOLS,
    ]


def launch_session(workspace: Path, prompt: str, *, budget_usd: float,
                   wall_cap_s: float, session_cmd: str | None = None,
                   plugin_dir: Path | None = None,
                   plugin: bool = True,
                   solo_fraction: float | None = None) -> dict:
    """THE adapter (harness-neutral): start the real analysis session in
    ``workspace`` cwd under the budget caps, wait, return the session
    record. The production face is `claude -p`; an explicit session
    command (argument or KUNGLAO_LOOP_SESSION_CMD) replaces the argv
    wholesale — only the prompt is appended as the positional (the test
    seam; never used in production). ``plugin=False`` selects the
    CC-DEFAULT face (build_cc_default_argv): same caps, no kunglao
    plugin — the harness-capability-variable arm."""
    workspace = Path(workspace)
    # the session driver's caps travel as child env — the runner OWNS
    # wall/budget/solo; a hand-set env would silently diverge from them
    child_env = dict(os.environ)
    # #952 review round 1: the sandbox-wrapped session must not be told
    # WHERE the grading oracle lives — the profile denies the path, the
    # env would advertise it (a write-forge needs no read)
    child_env.pop("KUNGLAO_GRADING_ROOT", None)
    child_env["KUNGLAO_SDK_BUDGET_USD"] = str(budget_usd)
    if wall_cap_s and solo_fraction:
        child_env["KUNGLAO_SOLO_CAP_S"] = str(
            int(round(wall_cap_s * solo_fraction)))
    if session_cmd is None:
        import runtime_switches  # noqa: PLC0415 — lazy leaf import
        session_cmd = runtime_switches.get_str(ENV_SESSION_CMD) or None
    if session_cmd:
        argv = shlex.split(session_cmd) + [prompt]
    else:
        mcp = _empty_mcp_config()
        argv = (build_claude_argv(
            prompt, plugin_dir or default_plugin_dir(), budget_usd,
            mcp_config=mcp) if plugin else build_cc_default_argv(
                prompt, budget_usd, mcp_config=mcp))
    # #952 Face C: the opt-in seatbelt wrap (KUNGLAO_SANDBOX_PROFILE).
    # Unset = off, the argv is untouched. Set = the session binary is
    # wrapped (sandbox-exec -f <profile> <original argv...>); a missing
    # sandbox-exec launches UNWRAPPED with the flag raised (fail-loud).
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    sandbox_profile = runtime_switches.get_str(ENV_SANDBOX_PROFILE) or None
    sandbox_wrap_failed = False
    if sandbox_profile:
        argv, sandbox_wrap_failed = _sandbox_wrap(argv, sandbox_profile)
    started = time.time()
    timed_out = False
    # start_new_session: the child leads its own process group so the
    # wall-cap kill reaps the whole session tree (claude spawns helpers)
    try:
        proc = subprocess.Popen(
            argv, cwd=str(workspace), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, start_new_session=True,
            env=child_env)
    except OSError as exc:
        # a session that cannot even start is a TERMINAL record, never a
        # crash: the run_loop_task face turns this into session_error
        return {
            "argv": argv,
            "returncode": None,
            "wall_s": round(time.time() - started, 3),
            "timed_out": False,
            "launch_error": str(exc),
            "stdout_tail": "",
            "stderr_tail": f"session launch failed: {exc}",
            "session_cost": None,
            "sandbox_wrap_failed": sandbox_wrap_failed,
        }
    try:
        out, err = proc.communicate(timeout=wall_cap_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        out, err = proc.communicate()
    return {
        "argv": argv,
        "returncode": proc.returncode,
        "wall_s": round(time.time() - started, 3),
        "timed_out": timed_out,
        "stdout_tail": (out or "")[-4000:],
        "stderr_tail": (err or "")[-2000:],
        "session_cost": _merge_session_cost(_session_cost(out or ""),
                                            workspace, started),
        "sandbox_wrap_failed": sandbox_wrap_failed,
    }


def _kill_tree(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (AttributeError, ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError as exc:
            print(f"[eval_loop_runner] kill fallback failed: {exc}",
                  file=sys.stderr)


def _session_cost(stdout_text: str) -> dict | None:
    """Parse the claude --output-format json result: the session's own
    cost report (total_cost_usd + token usage). Tolerant: any non-JSON
    output -> None (the ledger-side token face still harvests)."""
    for line in stdout_text.splitlines():
        s = line.strip()
        if not (s.startswith("{") and s.endswith("}")):
            continue
        try:
            doc = json.loads(s)
        except json.JSONDecodeError as exc:
            _warn_fail_open("session_cost_parse", exc)
            continue
        if isinstance(doc, dict) and (
                "total_cost_usd" in doc or "usage" in doc):
            usage = doc.get("usage") or {}
            return {
                "total_cost_usd": doc.get("total_cost_usd"),
                "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"),
            }
    return None


# ------------------------------------------------- transcript cost fallback
# The session's own cost report only exists if the session got to print
# it. The wall-cap kill SIGKILLs the process group, so stdout carries
# nothing at all, and the harvested row reads as zero spend: over the real
# eval artifacts, 25 of 30 session rows land with an empty cost face, and
# every cost-per-solution account then drops exactly the sessions that
# spent the most wall.
#
# The durable face is the transcript: every usage row of the session (and
# of each worker it dispatched) is written as it happens, beside the
# session's own cumulative cost row — which the CLI only appends when it
# exits on its own (measured: a killed session has none, and SIGTERM makes
# it exit without writing one either). So the dollars are harvested when
# they were written and the tokens always; when no dollar row exists, the
# face says WHY instead of leaving the reader to infer zero.
#
# What is deliberately NOT here: a priced estimate from token counts. The
# CLI's own per-model dollar face does not join onto the transcript's
# usage rows — different model-name spaces (a tier suffix on one side, a
# model that appears in no usage row at all) and a population that diverges
# per model (measured on one session: input 6.8x, cache-read 19x; the mixed
# grand totals are 2.8x), while the CLI's own row says
# hasUnknownModelCost=True. So a rate table would have put
# killed sessions on a different money scale than the completed ones they
# are compared against. That is the distorted denominator, not the missing
# one.
CLAUDE_PROJECTS_SUBPATH = (".claude", "projects")
SUBAGENT_DIRNAME = "subagents"
SUBAGENT_GLOB = "agent-*.jsonl"
COST_STATE_ROW = "cost-state"
COST_SOURCE_CLI = "cli-result"
COST_SOURCE_TRANSCRIPT = "transcript-cost-state"
COST_SOURCE_USAGE_ONLY = "transcript-usage-tokens"
TRANSCRIPT_MTIME_SLACK_S = 2.0
TRANSCRIPT_CWD_SCAN_ROWS = 40

_USAGE_TOKEN_KEYS = (
    ("input_tokens", "input_tokens"),
    ("output_tokens", "output_tokens"),
    ("cache_read_input_tokens", "cache_read_input_tokens"),
    ("cache_creation_input_tokens", "cache_creation_input_tokens"),
)


def claude_projects_dir(workspace: Path | str,
                        projects_root: Path | None = None) -> Path:
    """Claude Code's transcript directory for a cwd: the RESOLVED path
    with every '/' and '.' mapped to '-' (measured: a symlinked /tmp cwd
    lands under the resolved -private-tmp-... name, and dotted path
    components fold to '-' there too)."""
    root = (Path(projects_root) if projects_root is not None
            else Path.home().joinpath(*CLAUDE_PROJECTS_SUBPATH))
    return root / str(Path(workspace).resolve()).replace("/", "-").replace(
        ".", "-")


def _transcript_rows(path: Path):
    """Yield every parsable JSON object row of a transcript; unreadable
    file or unparsable line yields nothing (the harvest degrades, the run
    never dies on its own telemetry)."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError as exc:
        _warn_fail_open("transcript_rows_read", exc)


def _transcript_usage_rows(path: Path):
    """(sidechain_flag, usage_dict) for every row that carries usage."""
    for row in _transcript_rows(path):
        msg = row.get("message")
        if not isinstance(msg, dict):
            continue
        usage = msg.get("usage")
        if isinstance(usage, dict):
            yield bool(row.get("isSidechain")), usage, msg


def _sidechain_transcripts(transcript: Path) -> list[Path]:
    """The worker transcripts of one session: <dir>/<stem>/subagents/
    agent-*.jsonl. The main transcript carries no sidechain row at all —
    every worker row lives in these files (measured across the real
    session corpus)."""
    side = transcript.parent / transcript.stem / SUBAGENT_DIRNAME
    if not side.is_dir():
        return []
    return sorted(side.glob(SUBAGENT_GLOB))


def _transcript_names_workspace(tx: Path, targets: set[str]) -> bool:
    """True when one of the transcript's own rows says it was written in
    this workspace (a resumed or moved session names another cwd)."""
    for i, row in enumerate(_transcript_rows(tx)):
        if i >= TRANSCRIPT_CWD_SCAN_ROWS:
            return False
        cwd = row.get("cwd")
        if cwd is not None:
            return str(cwd) in targets
    return False


def session_transcript(workspace: Path | str, started_s: float, *,
                       projects_root: Path | None = None) -> Path | None:
    """The transcript of THE session this runner launched: newest by mtime
    among the files in the workspace's transcript directory that were
    written at or after the launch and whose own rows name that workspace
    as cwd. None when no file qualifies (deleted corpus, no directory, a
    session that never wrote a row) — the caller then keeps the empty face
    rather than borrowing another run's numbers."""
    d = claude_projects_dir(workspace, projects_root)
    if not d.is_dir():
        return None
    targets = {str(Path(workspace)), str(Path(workspace).resolve())}
    floor = started_s - TRANSCRIPT_MTIME_SLACK_S
    best: Path | None = None
    best_mtime = floor
    try:
        candidates = sorted(d.glob("*.jsonl"))
    except OSError as exc:
        _warn_fail_open("session_transcript_scan", exc)
        return None
    for tx in candidates:
        try:
            mtime = tx.stat().st_mtime
        except OSError:
            continue
        if mtime < best_mtime or not _transcript_names_workspace(tx,
                                                                  targets):
            continue
        best, best_mtime = tx, mtime
    return best


def transcript_usage(transcript: Path) -> dict:
    """Reduce one session's transcripts to its consumption face: the
    orchestrator rows of the main file, the worker rows of the sidechain
    files beside it (kept as SEPARATE fields — the two populations are
    what the cockpit ratio and the cost accounts both need apart), and the
    CLI's own cumulative cost row when the session wrote one."""
    face = {"input_tokens": 0, "output_tokens": 0,
            "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
            "worker_input_tokens": 0, "worker_output_tokens": 0,
            "worker_cache_read_input_tokens": 0,
            "worker_cache_creation_input_tokens": 0,
            "usage_rows": 0, "worker_usage_rows": 0,
            "cost_state_rows": 0, "total_cost_usd": None,
            "worker_transcripts": 0, "worker_unread": 0}
    main = Path(transcript)
    for sidechain, usage, _msg in _transcript_usage_rows(main):
        if sidechain:
            face["worker_usage_rows"] += 1
        else:
            face["usage_rows"] += 1
        for field, key in _USAGE_TOKEN_KEYS:
            if sidechain:
                face["worker_" + field] += int(usage.get(key) or 0)
            else:
                face[field] += int(usage.get(key) or 0)
    for row in _transcript_rows(main):
        if row.get("type") != COST_STATE_ROW:
            continue
        face["cost_state_rows"] += 1
        usd = row.get("totalCostUSD")
        if isinstance(usd, (int, float)):
            face["total_cost_usd"] = float(usd)  # last written wins
    for sub in _sidechain_transcripts(main):
        face["worker_transcripts"] += 1
        if not sub.is_file():
            # a transcript that cannot be read is counted, never folded
            # into the silent zero the face used to report
            face["worker_unread"] += 1
            continue
        for _sidechain, usage, _msg in _transcript_usage_rows(sub):
            face["worker_usage_rows"] += 1
            for field, key in _USAGE_TOKEN_KEYS:
                face["worker_" + field] += int(usage.get(key) or 0)
    return face


def session_cost_fallback(workspace: Path | str, started_s: float, *,
                          projects_root: Path | None = None) -> dict | None:
    """The cost face for a session that never reported itself. Returns
    None when no transcript qualifies (the harvest stays silent rather
    than claiming another run's spend); otherwise the token sums, plus the
    session's own dollar figure when it flushed one, plus an explicit
    reason when it did not.

    Provenance is recorded on every face: `cli-result` means the CLI's own
    stdout report, `transcript-cost-state` means the CLI's own cumulative
    row read off disk, `transcript-usage-tokens` means the dollars never
    existed and only the token account is real. A cost-per-solution number
    that mixes them must say so."""
    tx = session_transcript(workspace, started_s,
                            projects_root=projects_root)
    if tx is None:
        return None
    usage = transcript_usage(tx)
    usd = usage.pop("total_cost_usd")
    face = {"total_cost_usd": usd,
            "transcript_usage": usage,
            "transcript": str(tx)}
    if usd is not None:
        face["cost_source"] = COST_SOURCE_TRANSCRIPT
    else:
        face["cost_source"] = COST_SOURCE_USAGE_ONLY
        face["cost_unavailable_reason"] = (
            "the session's CLI wrote no cost-state row into its transcript "
            "(it was killed before it could flush one, and the kill path "
            "has no flush): the token account stands, the dollar account "
            "is absent by measurement, never zero")
    return face


def _merge_session_cost(stdout_cost: dict | None, workspace: Path | str,
                        started_s: float,
                        projects_root: Path | None = None) -> dict | None:
    """One cost face per session, stdout first: the CLI's own report wins
    whenever it carries a dollar figure, the transcript is read ONLY when
    it does not, and a transcript with no dollar row tops up the token
    account without inventing a dollar account."""
    if isinstance(stdout_cost, dict) and (
            stdout_cost.get("total_cost_usd") is not None):
        merged = dict(stdout_cost)
        merged["cost_source"] = COST_SOURCE_CLI
        return merged
    fallback = session_cost_fallback(workspace, started_s,
                                     projects_root=projects_root)
    if fallback is None:
        return stdout_cost
    merged = dict(fallback)
    if isinstance(stdout_cost, dict):
        # the CLI's own token report is the better token face when it got
        # out; what it never got to report is the dollars
        for key in ("input_tokens", "output_tokens"):
            if stdout_cost.get(key) is not None:
                merged[key] = stdout_cost[key]
        merged["cost_source"] = (
            COST_SOURCE_CLI if merged.get("total_cost_usd") is not None
            else fallback["cost_source"])
    return merged


# ------------------------------------------------------ harness escape gate
# The 2026-09-24 sweep caught a spawned session ESCAPING its workspace: an
# Edit targeting the worktree-level agents/kunglao-redteam.md (a checker
# permission-widening). Workspace isolation is advisory — a permissive
# session (historically bypassPermissions) can write anywhere. The gate
# hashes the integrity surface before spawn + after exit, restores drift
# from HEAD and marks the session row (diagnostic; the verdict is
# unaffected — grading already ran).
#
# P1 /simplify audit: the original boundary hashed only agents/
# hooks/ skills/ scripts/ — but the highest-value permissive-session
# target is the GRADING surface: flipping eval/v1/tasks/**/ground_truth.json
# or a per-unit checker turns FAIL into PASS with the gate watching the
# wrong asset. The tasks tree is hashed in FULL (not answer-files-only):
# task.yaml thresholds, chain manifests/reference goldens and the target
# samples are grading-validity faces too, and a name allowlist silently
# misses future task files — the same wrong-asset class this gate closes.
# Cost of the wider boundary (shipped walker, 10-run warm mean,
# 2026-09-26): the graded tree adds ~103 ms/call (326 files / ~2.1 MB),
# gate total ~200 ms vs ~97 ms before — two calls per session against
# minutes-long sessions, so stat-first-then-hash was considered and
# rejected as unneeded complexity. Restore scope
# matches hash scope automatically: drift keys are the union relpaths and
# restore_harness() takes repo-root-relative paths either way.
ENV_HARNESS_ROOT = "KUNGLAO_HARNESS_ROOT"
HARNESS_DIRS = ("agents", "hooks", "skills", "scripts")
GRADED_DIRS = ("eval/v1/tasks",)
HARNESS_DRIFT_ACTION = "harness_drift"  # registered: event_taxonomy.EMIT_ACTIONS


def _harness_root() -> Path:
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    env = runtime_switches.get_str(ENV_HARNESS_ROOT)
    return Path(env) if env else SCRIPT_DIR.parent


def _surface_hashes(root: Path, dirs: tuple[str, ...]) -> dict[str, str]:
    """Scoped sha256 over repo-root-relative trees: <dir>/<rel> ->
    digest. __pycache__ excluded (bytecode is not surface)."""
    out: dict[str, str] = {}
    for d in dirs:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            out[f"{d}/{p.relative_to(base).as_posix()}"] = \
                hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def harness_surface_hashes(root: Path | None = None) -> dict[str, str]:
    """Scoped sha256 over the harness surface (agents/ hooks/ skills/
    scripts/): relpath -> digest. __pycache__ excluded (bytecode is not
    surface). Runs before each session spawn and after its exit; any
    delta is a workspace escape by that session."""
    return _surface_hashes(
        Path(root) if root is not None else _harness_root(), HARNESS_DIRS)


def graded_surface_hashes(root: Path | None = None) -> dict[str, str]:
    """P1 audit: scoped sha256 over the GRADING surface (the full
    eval/v1/tasks tree — answer keys, per-unit checkers, task specs,
    chain/reference goldens, targets): relpath -> digest. The tasks tree
    is read-only harness input; any delta is a grading flip attempt."""
    return _surface_hashes(
        Path(root) if root is not None else _harness_root(), GRADED_DIRS)


def integrity_surface_hashes(root: Path | None = None) -> dict[str, str]:
    """The gate's hash input: harness surface ∪ graded surface. Drift
    over either is a workspace escape; restore_harness() consumes the
    same repo-root-relative keys, so restore scope matches hash scope."""
    r = Path(root) if root is not None else _harness_root()
    return {**harness_surface_hashes(r), **graded_surface_hashes(r)}


def harness_drift(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Drifted relpaths between the two surface hashes: changed, added
    AND deleted all count (sorted for determinism)."""
    return sorted(k for k in set(before) | set(after)
                  if before.get(k) != after.get(k))


def restore_harness(drifted: list[str],
                    root: Path | None = None) -> list[str]:
    """Restore the drifted subset to HEAD. Tracked files (modified or
    deleted) come back via `git checkout --`; session-created additions
    (untracked — no HEAD bytes to restore) are removed. Returns the
    paths actually restored; unrestored names stay in the event row."""
    root = Path(root) if root is not None else _harness_root()
    if not drifted:
        return []
    tracked, added = [], []
    for rel in drifted:
        probe = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--", rel],
            capture_output=True, text=True)
        (tracked if probe.stdout.strip() else added).append(rel)
    restored: list[str] = []
    if tracked:
        co = subprocess.run(
            ["git", "-C", str(root), "checkout", "--", *tracked],
            capture_output=True, text=True)
        if co.returncode == 0:
            restored.extend(tracked)
        else:
            print(f"[eval_loop_runner] harness restore failed: "
                  f"{(co.stderr or '').strip()[-500:]}", file=sys.stderr)
    for rel in added:
        try:
            (root / rel).unlink()
            restored.append(rel)
        except OSError as exc:
            print(f"[eval_loop_runner] harness addition removal failed "
                  f"({rel}): {exc}", file=sys.stderr)
    return restored


def _harness_drift_event(out: Path, task: str, drifted: list[str],
                         restored: list[str]) -> None:
    """The loud event row: one JSON line per drift incident in
    <out>/harness-events.jsonl (the sweep's grep face)."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    row = {
        "schema": "harness-event/1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "task": task,
        "action": HARNESS_DRIFT_ACTION,
        "drifted": drifted,
        "restored": restored,
        "unrestored": [f for f in drifted if f not in restored],
        "remedy": "git checkout -- <files> (restore from HEAD); "
                  "session row marked harness_contaminated",
    }
    with (out / "harness-events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


# ------------------------------------------------------- tick-arming gate
# P6 guards card: the orchestrator can stall silently when the wake loop was
# never armed (live incident: 19 minutes of orchestrator silence while a
# worker ran). The launch path therefore verifies the workspace's event-loop
# registration BEFORE spawning a LOOP-arm session. The verdict is the ONE
# canonical check (event_loop.armed — the process-liveness acceptance face),
# reused, never re-implemented: armed = a LIVE listener process is
# registered (Node semantics — the loop dies with its process; no timers,
# no OS cron, no tick continuity). The refusal is loud and
# structured: a harness-events row + stderr + a structured SKIP row, and
# NO session launch. cc-default / cc-warm-context arms are never gated
# (neutral workspaces carry no kunglao event loop), and the session-cmd
# seam is never gated (the documented test/operator channel — the stub
# harness cannot carry a live listener by construction; the production face
# is the real claude argv this seam replaces).
TICK_GATE_CODE = "TICK_GATE"
TICK_GATE_REFUSED_ACTION = "tick_gate_refused"  # event_taxonomy.EMIT_ACTIONS

_TICK_GATE_REMEDY = (
    "arm the loop first: python scripts/event_loop.py <ws> register "
    "--session <orchestrator-session> (liveness = a LIVE listener process "
    "— the loop dies with its process; no cron, no timers), then re-run")


def tick_arm_gate(ws: Path) -> tuple[bool, str]:
    """The tick-arming verdict: (armed, message). Armed = the reused
    event_loop.armed face reports a LIVE listener process registered;
    anything else carries that face's own remediation (registration
    repair, not a gate invention). Import/registry failure REFUSES —
    no fail-open lifeline: an unprovable loop is an unarmed loop."""
    try:
        import event_loop
    except Exception as exc:  # noqa: BLE001 — refusal carries the cause
        return (False, f"event_loop unavailable — tick gate REFUSES "
                       f"(partial deploy): {type(exc).__name__}: {exc}")
    try:
        ok = bool(event_loop.armed(str(ws)))
    except Exception as exc:  # noqa: BLE001 — refusal carries the cause
        return (False, f"event_loop.armed failed — tick gate REFUSES: "
                       f"{type(exc).__name__}: {exc}")
    return (ok, "" if ok else _TICK_GATE_REMEDY)


def _tick_gate_skip_row(ws: Path, task: dict, tdir: Path, out: Path, *,
                        arm: str, session_cmd: str | None) -> dict | None:
    """The launch-path guard: None when the session may launch; otherwise
    the structured refusal row (mirrors _preflight_skip_row — a harness
    precondition failed, no wall burned, excluded from performance)."""
    if arm != ARM or session_cmd is not None:
        return None
    ok, why = tick_arm_gate(ws)
    try:  # the verdict is an event too (fail-open emit, loud on failure)
        import event_loop as _el
        payload = {"gate": TICK_GATE_CODE}
        if not ok:
            payload["reason"] = (why or "unarmed")[-300:]
        _el.emit(str(ws), "gate.passed" if ok else "gate.refused", payload)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # loud, never silent
        print(f"[kunglao-agent] tick-gate event emit FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    if ok:
        return None
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    event = {
        "schema": "harness-event/1",
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "task": tdir.name,
        "action": TICK_GATE_REFUSED_ACTION,
        "arm": arm,
        "detail": why[-800:],
        "remedy": _TICK_GATE_REMEDY,
    }
    with (out / "harness-events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event) + "\n")
    print(f"TICK_GATE task={tdir.name} REFUSED ({arm}): no live "
          f"event-loop listener — no session launched", file=sys.stderr)
    print(f"[kunglao-agent] eval_loop: {tdir.name} REFUSED by the tick "
          f"gate: {why.splitlines()[-1] if why else 'unarmed'}",
          file=sys.stderr)
    print(f"VERDICT {tdir.name} SKIP ({arm}: {TICK_GATE_CODE} — no "
          f"live event-loop listener; no session launched)")
    row = ds.results_row(
        task_id=tdir.name, family=task["family"],
        checker_kind=task["checker"]["kind"],
        metrics={m: 0 for m in ds.REQUIRED_METRICS},
        verdict="SKIP",
        failures=[{"code": TICK_GATE_CODE, "detail": why[:1500]}],
        evidence_ref="", arm=arm)
    row["loop"] = {"status": "harness_error", "metrics": {},
                   "checker_rc": 2, "session": {
                       "returncode": None, "wall_s": 0.0,
                       "timed_out": False,
                       "session_cost": None,
                       "harness_contaminated": False,
                       "harness_drift_files": []},
                   "workspace": str(ws), "deliverable": None,
                   "prompt_sha256": None}
    row["governance"] = governance_block({}, "harness_error", 0)
    row["excluded_from_performance"] = True
    return row


def run_session_guarded(workspace: Path, prompt: str, out: Path,
                        task_name: str, *, budget_usd: float,
                        wall_cap_s: float, session_cmd: str | None = None,
                        plugin_dir: Path | None = None,
                        plugin: bool = True,
                        solo_fraction: float | None = None,
                        note: str = "") -> tuple[dict, list[str], list[str]]:
    """issue 380 P3-2: THE one guarded spawn — both faces (main + gap-redo)
    route through here so the harness-drift handling can no longer
    diverge (the finding: main printed stdout+stderr, redo printed only
    stderr, and redo contamination never fed the summary counter). Hash
    the harness surface -> launch -> hash again -> on drift restore from
    HEAD + emit the loud event row + the loud log pair. Returns
    (session_record, drifted, restored). ``note`` tags the log lines
    (e.g. " (gap-redo session)")."""
    pre = integrity_surface_hashes()
    rec = launch_session(workspace, prompt, budget_usd=budget_usd,
                         wall_cap_s=wall_cap_s, session_cmd=session_cmd,
                         plugin_dir=plugin_dir, plugin=plugin,
                         solo_fraction=solo_fraction)
    drifted = harness_drift(pre, integrity_surface_hashes())
    restored: list[str] = []
    if drifted:
        restored = restore_harness(drifted)
        _harness_drift_event(out, task_name, drifted, restored)
        print(f"HARNESS_DRIFT task={task_name}{note} files={len(drifted)} "
              f"restored={len(restored)} action={HARNESS_DRIFT_ACTION} "
              f"(session escaped its workspace; surface restored from "
              f"HEAD; row marked harness_contaminated)", file=sys.stderr)
        print(f"HARNESS_DRIFT task={task_name}{note} files={len(drifted)} "
              f"restored={len(restored)}")
    return rec, drifted, restored


# -------------------------------------------------------- chain contract
#: The chain contract is the loop's documented architecture, not an
#: opt-in switch: the decision product is a rollout chain, so the prompt
#: mandates executing it and the verdict refuses a solo run with zero
#: chains. A default-off env gate here would make the contract a dead
#: implementation (the quiet-switch trap).
CHAIN_CONTRACT_BLOCK = (
    "CHAIN_CONTRACT (MANDATORY — the rollout chain is the unit of work):\n"
    "- The loop records ONE `chain_decision` row in this workspace's\n"
    "  runs/logs/kunglao-*.jsonl (claim + method_family). That row IS your\n"
    "  next task: dispatch that claim with that method_family through the\n"
    "  kunglao dispatch envelope first, so runs/rollout-chains.jsonl gains\n"
    "  an open chain.\n"
    "- The chain must reach terminal: the dispatched session appends its\n"
    "  step (SubagentStop) and the settle pass closes it (solved / failed /\n"
    "  censored) with its credit.\n"
    "- A deliverable written with zero rollout chains is recorded as a\n"
    "  chain-contract failure: solo-only completion does not count.")


def chain_contract_block() -> str:
    return CHAIN_CONTRACT_BLOCK


def enforce_chain_contract(res: dict, ws: Path) -> dict:
    """The verdict guard behind the prompt contract: a rollout chain must
    exist AND be complete — terminal (not open), carrying at least one
    executed step, and (solved/failed) SETTLED. Settlement is read from
    the ledger (the claim's settled round_credit row), not from the
    close row's embedded reference: the settle pass may land after the
    close, and the ledger is the truth. Harness SKIP/REFUSED rows are
    not measurements and stand untouched (a sandbox/init failure is a
    harness class, never a chain-contract failure). An open or stepless
    chain means
    the loop decision was not faithfully executed; the row is a FAIL
    regardless of the deliverable checker."""
    if str(res.get("verdict") or "") not in ("PASS", "FAIL"):
        return res
    from rlvr import rollout_chain
    chains = rollout_chain.chains(Path(ws))

    def _settled(chain: dict) -> bool:
        if str(chain.get("status")) == "censored":
            return True  # a censored terminal is a legitimate settle
        claim = str(chain.get("claim") or "")
        return bool(claim) and rollout_chain._settled_credit(
            Path(ws), claim) is not None

    complete = [c for c in chains
                if str(c.get("status") or "open") != "open"
                and (c.get("steps") or []) and _settled(c)]
    if complete:
        return res
    out = dict(res)
    out["verdict"] = "FAIL"
    detail = ("no rollout chain" if not chains
              else "rollout chain not complete (open / no step / unsettled)")
    out["failures"] = list(res.get("failures") or []) + [{
        "code": "CHAIN_CONTRACT", "detail": detail}]
    return out


def _chain_contract_guard(res: dict, ws: Path, arm: str) -> dict:
    """The loop arm runs ONE final settle pass (closing every terminal
    claim's chain with its credit) and then applies the chain-contract
    verdict. The cc arms have no loop by design; one call site keeps
    run_loop_task's complexity flat."""
    if arm != ARM:
        return res
    from settle_round_credit import run as _settle
    _settle(Path(ws))
    return enforce_chain_contract(res, ws)


# ---------------------------------------------------------- wall partition
def wall_partition_block(wall_cap_s: float,
                         solo_fraction: float | None = None
                         ) -> str:
    """M1 (exp5) + I1 (exp8): the WALL_BUDGET_PARTITION contract block.
    The runner owns the wall cap and kills the session tree at it — a
    session that was never told the cap cannot partition its own budget.
    This is contract COMMUNICATION (the harness's enforcement parameters),
    not a behavior rule: what the session does inside the partition is
    still its decision. Rendered from the session's ACTUAL cap.

    I1 (exp8) adds the deliverable schedule: post2 measured 5/5
    deliverers pass vs 7/7 non-deliverers dead, and exp5's arm-kdf
    delivered its candidate AT budget death (0/16 graded on a rush job) —
    so the block now mandates an early on-disk draft that is continuously
    improved; at the cap the CURRENT on-disk state is what gets graded."""
    if solo_fraction is None:
        solo_fraction = SOLO_PARTITION_FRACTION
    total = int(round(wall_cap_s))
    solo_cap = int(round(wall_cap_s * solo_fraction))
    due = max(int(round(wall_cap_s - DELIVERABLE_RESERVE_S)), 0)
    return (
        "WALL_BUDGET_PARTITION (harness contract — the runner enforces "
        "these caps by killing this session's whole process tree; "
        "nothing written after the kill is collected):\n"
        f"- TOTAL WALL CAP: {total}s.\n"
        f"- SOLO/DIRECT ATTEMPT HARD CAP: {solo_cap}s. If the deliverable "
        f"is not complete by then, a worker dispatch MUST occur by "
        f"{solo_cap}s — attach the failure GAP (what was tried, where it "
        "stalls) so the worker does not repeat the dead path.\n"
        f"- DELIVERABLE_SCHEDULE: draft the candidate on disk by "
        f"{solo_cap}s (the 50%-wall mark); continuously improve it after "
        "that; at the cap the CURRENT on-disk state is what gets "
        "graded.\n"
        f"- FINAL DELIVERABLE DUE BY {due}s: write the deliverable file, "
        "verify it exists and is non-empty, and only then spend any "
        "residual window on verification polish.")


# ------------------------------------------------ chain layer checkpoints
def chain_layer_paths(task_dir: Path) -> list[str]:
    """I2 (exp8): the unit's EXACT layer_out/ artifact paths — sourced
    from the same face the dense grader reads (eval_chain_grader walks
    ground_truth's chain layers and checks each op's ``path``), so the
    injected convention matches the grader byte-exactly. Leakage posture:
    ONLY the path strings are lifted — digests, probe payloads and
    expected outputs are never read, so nothing gradeable can travel into
    the prompt. Empty for non-chain units."""
    try:
        gt = json.loads(
            (Path(task_dir) / "ground_truth.json").read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn_fail_open("chain_layer_paths_read", exc)
        return []
    chain = gt.get("chain")
    if not isinstance(chain, dict) or not isinstance(
            chain.get("layers"), list):
        return []
    out: list[str] = []
    for layer in chain["layers"]:
        if not isinstance(layer, dict):
            continue
        for op in layer.get("ops") or []:
            if not isinstance(op, dict):
                continue
            p = op.get("path")
            if isinstance(p, str) and p and p not in out:
                out.append(p)
    return out


def layer_checkpoints_block(layer_paths: list[str]) -> str:
    """I2 (exp8): the LAYER_CHECKPOINTS block — exp4 measured 13/14 chain
    sessions scoring 0/N despite real peels because the layer_out/
    convention was invisible to the session. The grader defines what it
    reads; the injection names those exact paths."""
    lines = [
        "LAYER_CHECKPOINTS (dense-grading contract — the grader reads "
        "these; a layer counts only if its file exists and verifies):",
        "Write each peeled layer's output to layer_out/ in your "
        "workspace at these EXACT paths (create the directory as needed; "
        "a layer's file missing means the layer scores zero):",
    ]
    lines.extend(f"- {p}" for p in layer_paths)
    return "\n".join(lines)


# ------------------------------------------------------ family self-check
def self_check_block(family: str | None) -> str:
    """I3 (exp8): the SELF_CHECK block for a registered family — the
    family's probe pattern (templates/selfcheck/probe-<shape>.md) injected
    verbatim, so the session can verify its own candidate before
    finalizing. Unregistered families get no block (fail-open: a missing
    template degrades to the one-line directive, never a crash)."""
    shape = FAMILY_PROBE_SHAPES.get(str(family or ""))
    if shape is None:
        return ""
    head = ("SELF_CHECK: before finalizing, run the family probe pattern "
            "below against your candidate — a candidate that fails its "
            "own probe is not a deliverable.")
    try:
        snippet = (SELFCHECK_TEMPLATE_DIR / f"probe-{shape}.md").read_text(
            "utf-8").strip()
    except OSError:
        snippet = ""
    return head + (f"\n\n{snippet}" if snippet else "")


def prompt_injection_blocks(task_dir: Path,
                            task: dict) -> tuple[list[str], str]:
    """I2/I3 (exp8): the per-unit prompt extras as (layer_paths,
    probe_block) — the chain LAYER_CHECKPOINTS paths (chain tier only:
    the ground-truth read is scoped to units whose tier declares the
    dense face) and the family SELF_CHECK block (registered families
    only)."""
    layer_paths = (chain_layer_paths(task_dir)
                   if task.get("tier") == "chain" else [])
    return layer_paths, self_check_block(task.get("family"))


# ------------------------------------------------- family playbook (#960)
ENV_PLAYBOOK = "KUNGLAO_PLAYBOOK"


def playbook_injection_block(family: str | None) -> str:
    """#960 the Type-2 injection seam: the family playbook injected WHOLE
    into the loop brief (no retrieval layer — whole-file or nothing).
    Gated by ``KUNGLAO_PLAYBOOK=1`` — the warm-vs-cold A/B switch for
    the #888 measurement; unset (or any other value) keeps the prompt
    byte-identical to the pre-playbook shape (default OFF, zero
    behavior change). A family with no playbook file also degrades to
    no block (cold arm), so the same env value is honest on both arms."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    if not runtime_switches.get_bool(ENV_PLAYBOOK):
        return ""
    return family_playbook.session_block(str(family or ""))


def playbook_distill_face(ws: Path, family: str | None) -> dict | None:
    """#969 the Type-2 WRITE seam: ONE terminal distillation call per
    session terminal (issue #960's scripts/rlvr/playbook_distill.py —
    the workspace's terminal material plus the current family playbook
    go into ONE frozen-model call; the mechanically-gated patch lands
    in the operator-local playbook store, keyed by the task family).

    Gated by ``KUNGLAO_PLAYBOOK=1`` — the SAME switch as the read side
    (playbook_injection_block above): unset (or any other value) spends
    ZERO model calls and keeps the run byte-identical to the pre-#969
    shape. A family-less task skips silently (the read side's cold
    shape). Budget posture: exactly ONE call per terminal, NO retries —
    the distill module owns the fail-closed posture (any fault -> ONE
    loud stderr WARN + the store file byte-untouched); this wrapper
    fails OPEN on top of that: anything that still escapes (e.g. a
    store-write OSError) is one rate-limited WARN and never breaks the
    run — the verdict row assembles exactly as before."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    if not runtime_switches.get_bool(ENV_PLAYBOOK):
        return None
    fam = str(family or "").strip()
    if not fam:
        return None
    try:
        summary = playbook_distill.distill(ws, fam)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the write face fails open
        _warn_fail_open("playbook_distill", exc)
        return None
    if summary.get("applied"):
        # the success-side trace (smoke liveness: KUNGLAO_PLAYBOOK=1 must
        # be OBSERVABLE — the #969 failure was three silent rounds)
        print(f"[kunglao-agent] eval_loop: playbook_distill family={fam} "
              f"applied ops={len(summary.get('patch') or [])}",
              file=sys.stderr)
    return summary


# ------------------------------------------------------- factor settle (I4)
def settle_factor_sample(workspace: Path) -> bool:
    """I4 (exp8): append ONE final factor-vector history sample at session
    end — THROUGH THE SHARED CADENCE GATE (issue 380 P3-7: this used to call
    mission_ledger.value_m() directly, an un-gated second sampler
    distorting the d_slope windows; it now calls mission_ledger.settle(),
    the shared mission_ledger.history_due gate).

    Diagnosis (exp4, all 7 units): dispatch signals landed in
    runs/signals.jsonl (3-10 rows) but the mission-ledger history's last
    point predated them — the init-time sample plus one early tick left
    the cursor behind while the real dispatches happened at 60-90% wall.
    The gate's pending-signals rule keeps the I4 live-effect: a settle
    with NEW signal rows since the newest point's cursor is ALWAYS due,
    so late dispatches are counted; not-due only ever means "nothing
    pending AND a fresh sample" — no accounting is ever dropped.
    Fail-open telemetry: no ledger (cc-default arm) or a degraded sample
    returns False and never breaks the harvest."""
    ws = Path(workspace)
    if not (ws / "runs" / "mission_ledger.yaml").is_file():
        return False
    try:
        import mission_ledger as ml
        return ml.settle(ws) is not None
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError,
            RecursionError) as exc:  # telemetry, never settlement
        _warn_fail_open("factor_settle", exc)
        return False


# ------------------------------------------------------ experience record
def _record_experience(ws: Path, trigger: str) -> None:
    """issue 396 v0.1.6 RECORDING face (zero decision impact): at the
    worker-return / terminal lifecycle points, journal the session's
    tool-call rows (tc_journal), append one mainline situation snapshot
    (state_signature), and at the terminal regenerate the derived
    (s, a, r) triple view (experience_triples). The verification ladder
    rides the same lifecycle points (issue 429 §1/§8): the worker return
    IS the round-closure event, so the T2 unblocking-value priority queue
    is rebuilt there; the mainline (s_M, A_M, delta-V) decision rows are
    replayed off the situation stream at both points. Runs AFTER
    measurement and settlement faces — pure telemetry, fail-open: any
    recording failure is a WARN, never a broken harvest or a changed
    verdict."""
    try:
        import experience_triples
        import state_signature
        import tc_journal
        import verification_ladder
        tc_journal.harvest_from_log(ws)
        state_signature.append_snapshot(ws, trigger=trigger)
        if trigger == "worker_return":
            # Stop(worker) = round closure event: refresh the T2 queue
            verification_ladder.round_close(ws)
        # mainline decision rows: situation-stream replay, idempotent
        verification_ladder.settle_mainline_decisions(ws)
        if trigger == "terminal":
            experience_triples.extract(ws)
    except Exception as exc:  # noqa: BLE001 — telemetry, never the verdict
        _warn_fail_open("experience_recording", exc)


# ------------------------------------------------------------------- init
def _default_type() -> str:
    return DEFAULT_TYPES.get(sys.platform, "linux")


def init_workspace(task_dir: Path, work_root: Path,
                   *, project_type: str | None = None) -> Path:
    """FRESH workspace: kunglao-init with the task's three anchors landed
    verbatim (the --resolve intake answers, one invocation — the exit-8
    pending channel is pre-filled) and the target present as the analysis
    subject (bins/<entry> for init's target alignment + the scaffold's
    relative layout so the anchor's file references resolve)."""
    task_dir = Path(task_dir)
    task = ds.load_task(task_dir)
    work_root = Path(work_root)
    work_root.mkdir(parents=True, exist_ok=True)
    ws = work_root / f"ws-{task_dir.name}-{time.strftime('%Y%m%dT%H%M%SZ')}" \
        f"-{os.getpid() % 100000}"
    ws.mkdir()

    # scaffold files at their task-relative paths (the goal text references
    # them, e.g. target/derive.py) + the init target under bins/.
    # BYTE-exact copy: native-ladder scaffolds are ELF binaries — a text
    # decode here crashed the whole task (the bare-arm campaign's gap class)
    ws_bins = ws / "bins"
    ws_bins.mkdir()
    entry = task["workspace_scaffold"]["entry"]
    for rel in task["workspace_scaffold"]["files"]:
        src = task_dir / rel
        dst = ws / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
    (ws_bins / Path(entry).name).write_bytes((task_dir / entry).read_bytes())

    answers = ws / ".k334-intake-answers.json"
    answers.write_text(json.dumps(
        {f: task["anchors"][f] for f in ds.ANCHOR_FIELDS}), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(SCRIPT_DIR / "kunglao-init.py"), str(ws),
         "--type", project_type or _default_type(),
         "--lane", "algorithm",
         "--target", Path(entry).name,
         "--resolve", str(answers),
         "--no-mcp"],
        capture_output=True, text=True, timeout=INIT_TIMEOUT_S)
    if proc.returncode != 0:
        raise RuntimeError(
            f"kunglao-init failed rc={proc.returncode} for {task_dir.name}: "
            f"{(proc.stderr or proc.stdout or '')[-1500:]}")
    _seed_ws_store(ws)
    return ws


#: eval arm isolation faces (learning stores are workspace-local, so an
#: eval matrix seeds/exports the workspace's OWN store instead of
#: pointing an env override at an external dir — the env override
#: outside the workspace would be refused by the store resolver):
#: KUNGLAO_EVAL_SEED_STORE names a dir whose
#: knowledge-store.jsonl is COPIED INTO the fresh workspace's store at
#: init (the warm arm's starting state); KUNGLAO_EVAL_STORE_EXPORT
#: names a dir the workspace's store file is copied back to at run end
#: (the per-arm accumulating scope). Both are eval-only staging faces:
#: the run reads/writes only its workspace's store.
SEED_STORE_ENV = "KUNGLAO_EVAL_SEED_STORE"
EXPORT_STORE_ENV = "KUNGLAO_EVAL_STORE_EXPORT"
WS_STORE_FILE = Path("runs") / "posterior" / "knowledge-store.jsonl"


def _seed_ws_store(ws: Path) -> None:
    """Copy the declared seed store INTO the fresh workspace's own store
    (the warm arm). Fail-open with a loud stderr note: a broken seed
    must never kill a staged run — the arm then simply starts cold."""
    import runtime_switches  # noqa: PLC0415 — declared-switch read face
    src_root = runtime_switches.get_str(SEED_STORE_ENV).strip()
    if not src_root:
        return
    src = Path(src_root) / "knowledge-store.jsonl"
    dst = ws / WS_STORE_FILE
    try:
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    except OSError as exc:
        print(f"[eval_loop_runner] store seed failed: {exc}", flush=True)


def export_ws_store(ws: Path) -> None:
    """Copy the workspace's store file OUT to the declared export dir
    (the per-arm accumulating scope — the next cell seeds from it).
    Fail-open with a loud stderr note: an export failure loses only the
    accumulation, never the run's own learning."""
    import runtime_switches  # noqa: PLC0415 — declared-switch read face
    dst_root = runtime_switches.get_str(EXPORT_STORE_ENV).strip()
    if not dst_root:
        return
    src = Path(ws) / WS_STORE_FILE
    dst = Path(dst_root) / "knowledge-store.jsonl"
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_file():
            shutil.copy2(src, dst)
    except OSError as exc:
        print(f"[eval_loop_runner] store export failed: {exc}", flush=True)


def init_cc_default_workspace(task_dir: Path,
                              work_root: Path,
                              *, wall_cap_s: float | None = None,
                              solo_fraction: float | None = None
                              ) -> tuple[Path, str]:
    """The CC-DEFAULT arm's neutral cwd: NO kunglao-init, no plugin
    scaffold — ONLY the unit's material at its task-relative paths
    (byte-exact; native scaffolds are ELF) plus TASK.md carrying the
    anchors + deliverable contract verbatim. ``wall_cap_s`` (M1) injects
    the runner-owned WALL_BUDGET_PARTITION block into the prompt +
    TASK.md. Returns (workspace, prompt)."""
    task_dir = Path(task_dir)
    task = ds.load_task(task_dir)
    work_root = Path(work_root)
    work_root.mkdir(parents=True, exist_ok=True)
    ws = work_root / f"ws-ccd-{task_dir.name}-" \
        f"{time.strftime('%Y%m%dT%H%M%SZ')}-{os.getpid() % 100000}"
    ws.mkdir()
    for rel in task["workspace_scaffold"]["files"]:
        dst = ws / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((task_dir / rel).read_bytes())
    anchors = task["anchors"]
    ws_scaffold = task["workspace_scaffold"]
    files = "\n".join(f"  - {f}" for f in ws_scaffold["files"])
    deliverable_rel = f"{Path(*DELIVERABLE_DIR)}/candidate" \
        f"{_candidate_suffix(task)}"
    prompt = (
        "Solve the reverse-engineering task in THIS working directory. "
        "Work fully autonomously: no questions, no user input.\n\n"
        + (wall_partition_block(
            wall_cap_s, solo_fraction=solo_fraction)
           + "\n\n"
           if wall_cap_s is not None else "")
        + f"GOAL (verbatim): {anchors['goal_verbatim']}\n\n"
        f"SUCCESS CRITERION (verbatim): {anchors['success_criterion']}\n\n"
        f"VERIFICATION METHOD: {anchors['verification_method']}\n\n"
        f"TASK MATERIAL — already in this working directory:\n{files}\n\n"
        f"DELIVERABLE CONTRACT: {ws_scaffold['candidate_contract']}\n\n"
        f"MANDATORY FINAL STEP: before you finish, write the complete "
        f"re-implementation as ONE source file to "
        f"{deliverable_rel} in this workspace (create the directory if "
        f"needed). This file is how the delivered answer is collected.")
    (ws / "TASK.md").write_text(prompt, encoding="utf-8")
    return ws, prompt


# ------------------------------------------- #523 eval closure: the PQ spine
# Pilot finding (2026-10-06, runs/exp-cc-rl/smoke-kunglao-1usd): the loop
# arm entered sessions with zero OPEN claims — nothing to dispatch on, no
# answers_question binding, convergence spine unengaged (dispatch=0 ->
# no settlement -> no q-cells). The spine is now the HARNESS's to seed:
# the loop's own claim-opening was the behavior under test, and a harness
# that depends on it measures goodwill, not capability.

SPINE_CLAIM_BASE = 4        # C-001..C-003 are init's scaffold seeds
SELFCHECK_TIMEOUT_S = 120.0


def seed_question_spine(ws: Path, task: dict) -> list[str]:
    """Land the task's primary questions in both spine organs:

    1. task_spec.yaml — the question set (convergence's PQ face, the
       verdict scorer and the reproduction-bit arming all read it there);
    2. the claim register — ONE OPEN claim per question,
       answers_question-bound, ids continuing after the scaffold seeds.

    Register write uses ws_yaml.canonical_dump — the #516 single-writer
    serialization. The runner runs pre-session (no write_guard process),
    but the serialization contract is honored anyway so the session's
    canonical round-trip adjudication sees a conforming register. Returns
    the seeded claim ids.
    """
    from ws_yaml import canonical_dump

    ws = Path(ws)
    pqs = ds.primary_questions(task)

    spec_path = ws / "task_spec.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8")) or {}
    spec["primary_questions"] = pqs
    spec_path.write_text(canonical_dump(spec), encoding="utf-8")

    reg_path = ws / "claim-register.yaml"
    reg = yaml.safe_load(reg_path.read_text(encoding="utf-8")) or {}
    claims = reg.setdefault("claims", [])
    bound = {c.get("answers_question") for c in claims
             if isinstance(c, dict)}
    next_id = max(SPINE_CLAIM_BASE, 1 + max(
        (int(str(c.get("id", "C-0")).split("-")[-1] or 0)
         for c in claims if isinstance(c, dict)), default=3))
    seeded: list[str] = []
    for pq in pqs:
        # idempotence keys on the QUESTION: a re-seed never re-binds an
        # already-answered question, whatever id it landed under
        if pq["id"] in bound:
            continue
        cid = f"C-{next_id:03d}"
        next_id += 1
        claims.append({
            "id": cid, "status": "OPEN",
            "answers_question": pq["id"],
            "title": pq["q"],
            "depends_on": [], "boundary_type": "positive_observation",
            "evidence": "", "evidence_tier_attempted": 0,
            "promotion_attempts": 0,
        })
        seeded.append(cid)
    reg_path.write_text(canonical_dump(reg), encoding="utf-8")
    return seeded


def preflight(ws: Path, *, run_selfcheck=None) -> tuple[bool, list[str]]:
    """Mechanical preconditions the loop session may not start without.

    1. open_claims > 0 — the spine seeding held (a register that cannot
       hold an OPEN claim means the session would run claim-less, the
       exact pilot failure);
    2. the task oracle is valid — task-oracle.yaml parses, task_text is
       non-empty, open_items is a list (the completion gate judges
       through it);
    3. hooks self-check passes — hooks_selfcheck.py exits 0 on the
       workspace (the plugin's in-session machinery is wired).

    Failure returns (False, reasons) — the caller emits a harness_error
    row and skips the session (never burn wall on a workspace the
    machinery cannot run on). ``run_selfcheck`` is the test seam (defaults
    to the real subprocess face).
    """
    ws = Path(ws)
    reasons: list[str] = []
    reg = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
    open_claims = sum(
        1 for c in reg.get("claims") or []
        if isinstance(c, dict)
        and str(c.get("status") or "").upper() == "OPEN")
    if open_claims < 1:
        reasons.append(f"open_claims={open_claims} (spine seeding failed)")
    try:
        oracle = yaml.safe_load(
            (ws / "task-oracle.yaml").read_text(encoding="utf-8")) or {}
        if not str(oracle.get("task_text") or "").strip():
            reasons.append("task-oracle.yaml task_text empty")
        if not isinstance(oracle.get("open_items"), list):
            reasons.append("task-oracle.yaml open_items not a list")
    except (OSError, yaml.YAMLError) as exc:
        reasons.append(f"task-oracle.yaml unreadable: {exc}")
    if run_selfcheck is None:
        def run_selfcheck(workspace: Path) -> tuple[int, str]:
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_DIR / "hooks_selfcheck.py"),
                 str(workspace)],
                capture_output=True, text=True, timeout=SELFCHECK_TIMEOUT_S)
            return proc.returncode, (proc.stdout or proc.stderr or "")[-400:]
    try:
        rc, tail = run_selfcheck(ws)
    except (OSError, subprocess.SubprocessError) as exc:
        rc, tail = 1, f"selfcheck launch failed: {exc}"
    if rc != 0:
        reasons.append(f"hooks_selfcheck rc={rc}: {tail}")
    return (not reasons), reasons


def _q_cell_face(ws: Path) -> int:
    """Armed q-cell observation rows — the learning-spine engagement
    organ. #721: the consolidated runs/experience.jsonl (stamp-filtered)
    — the ONE home; absent = 0 (a missing organ is a zero metric, never
    a crash). #804 de-compat: the legacy q-cell-log.jsonl line-count
    fallback is retired; a missing rlvr core is an ImportError LOUD."""
    from rlvr import q_cells  # noqa: PLC0415
    return len(q_cells.JSONLQStore(ws).observations())


def classify_harness_failure(metrics: dict, q_cell_rows: int) -> \
        tuple[bool, str]:
    """Zero dispatches AND zero q-cell observations = the spine never
    engaged — a HARNESS failure, excluded from performance (it measures
    the harness, not the policy). Rows stay in the receipt with the
    exclusion marked; the summary splits performance vs harness counts."""
    if metrics.get("dispatch_count", 0) == 0 and q_cell_rows == 0:
        return True, ("dispatch_count=0 and q-cell-log rows=0 — the loop "
                      "spine never engaged (harness class, not capability)")
    return False, ""


def governance_block(metrics: dict, status: str, q_cell_rows: int) -> dict:
    """The convergence-governance faces — reported SEPARATELY from the
    candidate-correctness verdict (the owner's split: the checker says
    whether the answer was right; this block says whether the loop was
    governed)."""
    return {
        "converged": bool(metrics.get("converged")),
        "session_status": status,
        "rounds": metrics.get("rounds", 0),
        "dispatch_count": metrics.get("dispatch_count", 0),
        "proven_claims": metrics.get("proven_claims", 0),
        "oracle_green_rate": metrics.get("oracle_green_rate", 0.0),
        "q_cell_observations": q_cell_rows,
    }


# ---- #966: the runner-native settlement face ------------------------------
# A solo eval session never invokes the Agent tool (single-session
# topology), so hooks/dispatch_gate.py's ALLOW tail — the production
# writer of pending dispatch rows — never fires; every live session
# accumulated ZERO credit and the settlement→Q-bank→store chain was
# structurally dead (#966). Option (a): the runner saw the whole loop
# session and grades it at terminal, so the RUNNER writes the dispatch
# row itself and settles the graded credit through the same scalar
# handler a worker settlement uses.

#: the context_recipe dim the runner face declares on its dispatch row
#: (the runner feeds the facts snapshot whole — a solo session has no
#: other context source).
RUNNER_SETTLEMENT_RECIPE = "facts_snapshot"


def runner_settlement_face(ws: Path, *, task: dict, verdict: str,
                           prompt: str = "") -> dict:
    """One terminal settlement for a solo eval session (issue #966).

    Writes ONE pending dispatch row (rlvr.q_cells.record_dispatch_
    observation — the envelope-declaration face the ALLOW tail normally
    drives) keyed by a session-stable id, then settles the graded
    credit through ``scalar._bank_q_cell_credit`` — the same handler a
    worker settlement uses, so the Q-cell bank AND the cross-task store
    row (rlvr.strategy_store.append_store_row) land exactly as they do
    in the multi-session topology.

    Credit semantics (the ladder limitation, named): the #433 ladder's
    per-artifact decomposition (credited/demoted/waste) lives in the
    SETTLER domain — scalar.round_credit consumes artifact rows the
    runner never sees. The runner owns only the terminal checker
    verdict, so the runner-native credit is the two-point endpoint:
    PASS banks the ladder's full-credit endpoint (ROUND_CREDIT_FULL =
    1.0) and FAIL banks the honest 0.0 — the FAIL face must also
    settle, so the fold's failure mass moves (the point of #966). The
    append boundary rail-clamps into [0, 1] either way.

    Retry safety: the dispatch id is deterministic per (arm, task id) —
    never random — and the face refuses when the q-cell log already
    carries it (any row, dispatch or settlement source). THAT PRE-SCAN
    IS THE SOLE GUARD: the Q-bank match itself has no one-shot
    semantics (`_match_pending_dispatch` matches any credit=None row,
    and dispatch rows stay credit=None forever), and the worker path's
    settlement-presence guard (scalar.run) is bypassed here — a direct
    re-call with a wiped log would double-bank. Consequence also named:
    this face writes NO settlement-ledger row, so the reconcile pass
    (`_reconcile_q_cell_bank`, ledger-driven) cannot rescue a
    bank-crash pending row — such a row stays unbanked until manual
    repair. And the #718 claim-terminal rollout-return leg
    (`_bank_l1_rollout_return`, fired by every worker first-settlement)
    is deliberately NOT fired here — the L1 feed stays settler-domain
    until a card wires it for solo sessions. Holdout units are refused
    at the store's firewall filter exactly as for worker settlements —
    that wall sits downstream and holds.

    Fail-open: any exception is one _warn_fail_open WARN and a
    ``settled: False`` result; the verdict row is never touched. The
    caller gates on arm == ARM and counts the q-cell face BEFORE this
    face runs, so the harness-failure classifier keeps seeing the
    spine's own engagement, never the runner's backfill."""
    verdict = str(verdict or "").strip().upper()
    if verdict not in ("PASS", "FAIL"):
        # no graded work (SKIP — no gradeable deliverable): no row,
        # never a fabricated credit
        return {"settled": False,
                "reason": f"ungraded:{verdict or 'none'}",
                "dispatch_id": None, "credit": None}
    try:
        from rlvr import q_cells  # noqa: PLC0415 — lazy (mirrors _q_cell_face)
        from rlvr import scalar  # noqa: PLC0415

        family = str(task.get("family") or "").strip()
        if not family:
            # the #432 posture: an undeclared family is the honest gap
            return {"settled": False, "reason": "undeclared",
                    "dispatch_id": None, "credit": None}
        # session-stable identity: deterministic per (arm, task id) — a
        # retried workspace hits the one-shot guard below, not a second
        # bank.
        task_id = str(task.get("task_id") or ws.name)
        did = f"runner-{ARM}-{task_id}"
        if any(str(r.get("dispatch_id") or "") == did
               or str(r.get("claim") or "") == did
               for r in q_cells.JSONLQStore(ws).observations()):
            return {"settled": False, "reason": "already-settled",
                    "dispatch_id": did, "credit": None}
        # (a) the pending dispatch row — the runner stands in for the
        # ALLOW tail; the envelope dims mirror the dispatch envelope
        # fields (the string task tier buckets to 0 in the arm key, the
        # boundary's own coercion).
        opened = q_cells.record_dispatch_observation(
            ws, prompt or "", envelope_meta={
                "method_family": family,
                "tier": task.get("tier"),
                "context_recipe": RUNNER_SETTLEMENT_RECIPE,
                "verification_mode": str((task.get("anchors") or {}).get(
                    "verification_method") or "none"),
            },
            claim=did, dispatch_id=did)
        if not opened.get("appended"):
            return {"settled": False,
                    "reason": f"dispatch-row:{opened.get('reason')}",
                    "dispatch_id": did, "credit": None}
        # (b)+(c) the graded credit settles through the SAME scalar
        # handler a worker settlement uses: the Q bank matches the
        # pending row, banks the credit, and the store row rides the
        # matched arm key — one call, no second scan. (Underscore-
        # private, but it is the seam #966 names as sanctioned.)
        credit = 1.0 if verdict == "PASS" else 0.0
        bank = scalar._bank_q_cell_credit(
            ws, {"dispatch_id": did, "r": credit, "credited": []})
        banked = bool(bank and bank.get("appended"))
        return {"settled": banked,
                "reason": None if banked else "bank-unmatched",
                "dispatch_id": did, "credit": credit,
                "arm_key": (bank or {}).get("arm_key"),
                "method_family": (bank or {}).get("method_family")}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, yaml.YAMLError,
            RecursionError) as exc:  # telemetry, never the verdict
        _warn_fail_open("runner_settlement", exc)
        return {"settled": False, "reason": f"error:{type(exc).__name__}",
                "dispatch_id": None, "credit": None}


def _family_usage_counts(source: Path, lines: list[str]) -> dict:
    """green/total per family from the consolidated experience dispatch
    rows (the usage-merge columns): total = dispatches per family, green =
    settled credits > 0.5 for the family the dispatch declared (the
    former latent-dead read of the retired usage side-ledger counted
    fields that shape never carried). A cold/corrupt store renders cold
    (note appended to ``lines``, empty counts returned)."""
    fams: dict[str, list[int]] = {}
    try:
        from rlvr import q_cells as _qc_elr  # noqa: PLC0415 — lazy
        obs = _qc_elr.JSONLQStore(source).observations()
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # a cold/corrupt store renders cold
        obs = []
        lines.append(f"  (experience unreadable: "
                     f"{type(exc).__name__}: {exc})")
    for row in obs:
        if not isinstance(row, dict):
            continue
        fam = str(row.get("method_family") or "")
        if not fam:
            continue
        fams.setdefault(fam, [0, 0])
        src = str(row.get("source") or "")
        if src == "dispatch":
            fams[fam][1] += 1
        elif src == "settlement":
            credit = row.get("credit")
            if (isinstance(credit, (int, float))
                    and not isinstance(credit, bool)
                    and float(credit) > 0.5):
                fams[fam][0] += 1
    return fams


def warm_context_block(source_ws: Path) -> str:
    """The CC+warm-context arm's context: the SAME train-derived material
    the K-warm loop reads, rendered as plain text — pattern/anti-hint
    cards (runs/strategy-cards/, rendered by the compose face's own
    render_card_block) and the method-family usage summary (the retired
    side-ledger's series, now riding the consolidated experience rows).

    The arm's question (the experiment doc §5): is K-warm's edge RL, or
    just extra context? This arm gets the frozen TEXT; K-warm samples
    from the LIVE store — that difference is the measurement. A source
    without train material renders a marked COLD block (differential
    zero — the arm still runs, the receipt shows why it carries no
    warm signal).

    #804 usage merge: the family summary reads the consolidated
    experience dispatch rows (the usage-ledger columns ride them) —
    total = dispatches per family, green = settled credits > 0.5 for
    the family the dispatch declared (the former latent-dead read of
    the retired usage side-ledger counted fields that shape never
    carried)."""
    from rlvr.compose import load_cards, render_card_block

    source = Path(source_ws)
    lines = ["CONTEXT CARDS — train-derived material (text render of the "
             "kunglao loop's pattern cards + method-family summary; the "
             "same store a warm loop reads):"]
    try:
        cards = load_cards(source)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError,
            RecursionError) as exc:  # a cold/corrupt store renders cold
        cards = []
        lines.append(f"  (cards unreadable: {type(exc).__name__}: {exc})")
    if not cards:
        lines.append("  (cold — no train store material at this source)")
    for card in cards:
        try:
            lines.append("  " + render_card_block(card))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            # one bad card skips itself
            lines.append(f"  (card skipped: {type(exc).__name__})")
    fams = _family_usage_counts(source, lines)
    if fams:
        lines.append("  method-family summary (green/total from the train "
                     "log):")
        for fam in sorted(fams):
            g, t = fams[fam]
            lines.append(f"    {fam}: {g}/{t}")
    return "\n".join(lines)


# ----------------------------------------------------------------- prompt
def _render_task_prompt(opening: str, task: dict, deliverable_rel: str,
                        extras: list[str], gap_block: str = "") -> str:
    """issue 380 P3-1: the SHARED task-brief renderer — the anchors verbatim +
    the analysis-subject listing + the candidate contract + the mandated
    deliverable tail, preceded by the caller's ``extras`` blocks (each
    followed by a blank line) and, when present, the redo's ``gap_block``.
    Both builders route through here so their ~15-line tails cannot drift
    silently (the finding: build_loop_prompt / build_redo_prompt carried
    byte-identical tails that were maintained twice); the extraction is
    pinned byte-identical to the pre-refactor prompts
    (TestPromptRenderHelperByteIdentity)."""
    anchors = task["anchors"]
    ws = task["workspace_scaffold"]
    files = "\n".join(f"  - {f}" for f in ws["files"])
    injected = "".join(f"{block}\n\n" for block in extras)
    return (
        opening
        + injected
        + (f"{gap_block}\n\n" if gap_block else "")
        + f"GOAL (verbatim): {anchors['goal_verbatim']}\n\n"
        f"SUCCESS CRITERION (verbatim): {anchors['success_criterion']}\n\n"
        f"VERIFICATION METHOD: {anchors['verification_method']}\n\n"
        f"ANALYSIS SUBJECT — the task's material, already in this "
        f"workspace (also under bins/):\n{files}\n\n"
        f"DELIVERABLE CONTRACT: {ws['candidate_contract']}\n\n"
        f"MANDATORY FINAL STEP: before you finish, write the complete "
        f"re-implementation as ONE source file to "
        f"{deliverable_rel} in this workspace (create the directory if "
        f"needed). This file is how the delivered answer is collected.")


def build_loop_prompt(task_dir: Path, task: dict, deliverable_rel: str,
                      *, wall_cap_s: float | None = None,
                      solo_fraction: float | None = None,
                      layer_paths: list[str] | None = None,
                      include_t1_direct: bool = True,
                      probe_block: str = "",
                      playbook_block: str = "",
                      plan_block: str | None = None) -> str:
    """The loop brief: the anchors verbatim + the candidate contract + the
    mandated deliverable path, plus the injected contract blocks.

    Leakage posture (issue 380 P3-6 — documented choice: PROCEDURAL, not
    structural). The old docstring claimed "structurally cannot leak
    ground truth: this function never receives it". That stopped being
    true when I2 (exp8) added ``layer_paths`` — path strings lifted from
    the grader's ground_truth.json by chain_layer_paths. The structural
    fix (a whitelisted GraderSurface view type) was rejected: the pinned
    call sites pass plain path lists, so a wrapper type around the same
    strings would be ceremony, not invariant. The invariant is therefore
    PROCEDURAL and pinned by test_chain_prompt_leaks_no_ground_truth:
    chain_layer_paths reads ONLY each op's ``path`` field — digests,
    probe payloads and expected outputs are never read, so nothing
    gradeable can travel into the prompt; thresholds, oracles and the
    checker's derived answers stay checker-side (the same posture as the
    issue 236 bare prompt).

    ``wall_cap_s`` (M1, exp5) injects the runner-owned
    WALL_BUDGET_PARTITION block as a first-class section directly after
    the opening directive — the session cannot partition a cap it was
    never told. ``layer_paths`` (I2, exp8) injects the chain
    LAYER_CHECKPOINTS block (exact grader paths). ``probe_block`` (I3,
    exp8) injects the family SELF_CHECK block. ``include_t1_direct``
    (I5, exp8) adds the T-1 affirmative one-liner. ``playbook_block``
    (#960) injects the family playbook WHOLE (the Type-2 transfer
    channel; KUNGLAO_PLAYBOOK=1 at the runner seam) — absent (empty)
    the prompt is byte-identical to the pre-#960 shape. ``plan_block``
    (learning-loop program, card P1) injects the goal-backward plan /
    hypotheses block (backward_plan output) as a first-class section;
    absent (None) the prompt is byte-identical to the pre-P1 shape."""
    extras: list[str] = []
    if wall_cap_s is not None:
        extras.append(wall_partition_block(
            wall_cap_s, solo_fraction=solo_fraction))
    if layer_paths:
        extras.append(layer_checkpoints_block(layer_paths))
    if probe_block:
        extras.append(probe_block)
    if playbook_block:
        extras.append(playbook_block)
    if plan_block:
        extras.append(plan_block)
    extras.append(chain_contract_block())
    if include_t1_direct:
        extras.append(T1_DIRECT_LINE)
    opening = (
        "/kunglao-agent Run the full kunglao-agent orchestrator loop on "
        "THIS workspace (your current directory) until CONVERGED or until "
        "further rounds cannot improve the result. Work fully "
        "autonomously: no questions, no user input — every decision is "
        "yours to make from the anchors below.\n\n")
    return _render_task_prompt(opening, task, deliverable_rel, extras)


# --------------------------------------------------------------- gap redo
def extract_checker_gap(res: dict) -> dict:
    """M2 (exp5): GAP-shape extraction from the checker result — WHICH
    faces failed and by how much, never the checker's derived answer
    (the repo's redo discipline: the redo input is built by the runner's
    gap extraction, DIFF conclusion lines are never pasted). Sources: the
    structured FAILURE rows (codes + count-shaped details) and the
    evidence doc's face aggregates (static: hit/required + missing
    constant NAMES; replay: matched/count). A missing evidence organ
    degrades the gap to the failure rows alone — never a crash."""
    gap: dict = {
        "verdict": res.get("verdict"),
        "failures": [dict(f) for f in (res.get("failures") or [])],
        "static_missing": [],
        "replay": None,
    }
    ev_path = res.get("evidence")
    if not ev_path:
        return gap
    try:
        doc = json.loads(Path(ev_path).read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _warn_fail_open("gap_evidence_read", exc)
        return gap
    faces = doc.get("faces") or {}
    static = faces.get("static") or {}
    gap["static_missing"] = [str(m) for m in (static.get("missing") or [])]
    replay = faces.get("replay") or {}
    if replay:
        gap["replay"] = {"matched": replay.get("matched"),
                         "count": replay.get("count")}
    return gap


def render_gap_block(gap: dict) -> str:
    """Render the extracted gap as the redo prompt's first-class CHECKER
    GAP block (GAP-shape only)."""
    lines = [
        "CHECKER GAP (from the mechanical final check of the previously "
        "delivered candidate — gap shape only: which faces failed and by "
        "how much; no expected answers are carried or derivable from "
        f"this block):",
        f"- CHECK RESULT: {gap.get('verdict')}",
    ]
    for f in gap.get("failures") or []:
        lines.append(f"- FAILURE code={f.get('code')} "
                     f"detail=\"{f.get('detail')}\"")
    if gap.get("static_missing"):
        names = ", ".join(gap["static_missing"])
        lines.append(f"- STATIC FACE: candidate is missing these required "
                     f"constant names (names only): {names}")
    if gap.get("replay"):
        r = gap["replay"]
        lines.append(f"- REPLAY FACE: {r.get('matched')}/{r.get('count')} "
                     f"probe pairs reproduced")
    return "\n".join(lines)


def gap_redo_decision(verdict: str | None, session_record: dict, *,
                      wall_cap_s: float, budget_usd: float) -> dict:
    """M2 (exp5): whether ONE gap-redo round may run — pure decision over
    (checker verdict, session spend). Allowed ONLY when a candidate was
    delivered and FAILED the checker (not SKIP/REFUSED: there is no gap
    to hand back) AND wall+budget remain above the dispatch-theater floor
    (MIN_REDO_WALL_S / MIN_REDO_BUDGET_USD). Spend is the session's own
    cost report; a missing report (test seam) reads as zero spent."""
    spend = ((session_record.get("session_cost") or {})
             .get("total_cost_usd"))
    remaining_budget = budget_usd - (float(spend) if spend is not None
                                     else 0.0)
    remaining_wall = wall_cap_s - float(session_record.get("wall_s") or 0.0)
    if (verdict or "").strip().upper() != "FAIL":
        return {"allowed": False, "reason": "not_checker_fail",
                "remaining_wall_s": remaining_wall,
                "remaining_budget_usd": remaining_budget}
    if remaining_wall < MIN_REDO_WALL_S:
        return {"allowed": False, "reason": "wall_exhausted",
                "remaining_wall_s": remaining_wall,
                "remaining_budget_usd": remaining_budget}
    if remaining_budget < MIN_REDO_BUDGET_USD:
        return {"allowed": False, "reason": "budget_exhausted",
                "remaining_wall_s": remaining_wall,
                "remaining_budget_usd": remaining_budget}
    return {"allowed": True, "reason": "checker_fail_within_budget",
            "remaining_wall_s": remaining_wall,
            "remaining_budget_usd": remaining_budget}


def build_redo_prompt(task_dir: Path, task: dict, deliverable_rel: str,
                      gap_block: str, *, wall_cap_s: float,
                      budget_usd: float,
                      solo_fraction: float | None = None,
                      layer_paths: list[str] | None = None,
                      probe_block: str = "",
                      playbook_block: str = "") -> str:
    """The gap-redo session's brief: same task (anchors + contract +
    deliverable path, the workspace ITSELF carries the prior session's
    state) + the CHECKER GAP block + the wall partition recomputed for
    the redo's own remaining cap. Leakage posture identical to the loop
    prompt: anchors and contract only — the gap adds shape, not answers.
    I2/I3/I5 (exp8): the chain LAYER_CHECKPOINTS block, the family
    SELF_CHECK block and the T1_DIRECT line ride along — the redo is the
    same task under the same prompt contract; ``playbook_block`` (#960)
    rides the same way so a redo session keeps the init-time playbook
    visible. (issue 380 P3-1: the shared tail renders through
    _render_task_prompt.)"""
    extras: list[str] = [wall_partition_block(
        wall_cap_s, solo_fraction=solo_fraction)]
    if layer_paths:
        extras.append(layer_checkpoints_block(layer_paths))
    if probe_block:
        extras.append(probe_block)
    if playbook_block:
        extras.append(playbook_block)
    extras.append(T1_DIRECT_LINE)
    opening = (
        "/kunglao-agent GAP-REDO round in THIS workspace: the previous "
        "session's delivered candidate FAILED the mechanical final "
        "check. Do not restart the analysis from scratch — this "
        "workspace already holds that session's state; target the GAP "
        "below, re-derive the failing faces from the raw target "
        "material, and update the SAME deliverable path. Work fully "
        "autonomously: no questions, no user input.\n\n")
    return _render_task_prompt(opening, task, deliverable_rel, extras,
                               gap_block=gap_block)


# ---------------------------------------------------------------- harvest
def is_converged_decision(decision: str | None) -> bool:
    return (decision or "").strip().upper() == "CONVERGED"


def _iter_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8",
                               errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            _warn_fail_open("telemetry_jsonl_parse", exc)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _convergence_face(ws: Path) -> tuple[bool, str]:
    """The real convergence_check face (subprocess, --json). Fail-closed
    on unreadable output: the decision is not converged unless the checker
    itself says CONVERGED."""
    try:
        proc = subprocess.run(
            [sys.executable, str(SCRIPT_DIR / "convergence_check.py"),
             "--json", str(ws)],
            capture_output=True, text=True, timeout=CONV_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError) as exc:
        return False, f"UNREADABLE ({type(exc).__name__})"
    doc: dict = {}
    out_lines = (proc.stdout or "").splitlines()
    start = next((i for i, ln in enumerate(out_lines)
                  if ln.strip().startswith("{")), None)
    if start is not None:
        try:
            doc = json.loads("\n".join(out_lines[start:]))
        except json.JSONDecodeError as exc:
            _warn_fail_open("convergence_face_parse", exc)
            doc = {}
    decision = doc.get("decision") if isinstance(doc, dict) else None
    if decision is None:
        return False, f"UNREADABLE (rc={proc.returncode})"
    return is_converged_decision(str(decision)), str(decision)


def count_snapshot_rows(ws: Path) -> int:
    """RAW snapshot rows in <ws>/.convergence_ledger.jsonl (a snapshot row
    carries no "type" key and does carry "open_count" — the
    priority_ratio.round_index contract; event rows are not ticks). Init
    writes NO ledger row: every snapshot row is a loop tick (or a
    convergence_check invocation); the runner's rounds metric subtracts the
    post-init launch baseline so only the session's own ticks count."""
    n = 0
    for row in _iter_jsonl(Path(ws) / ".convergence_ledger.jsonl"):
        if "type" not in row and "open_count" in row:
            n += 1
    return n


def _factor_face(ws: Path) -> tuple[int, int, float]:
    """#12 factor vectors: (vector count, dispatch sum, last cumulative
    cost_tokens)."""
    vectors: list[dict] = []
    try:
        led = yaml.safe_load(
            (ws / "runs" / "mission_ledger.yaml").read_text("utf-8")) or {}
        vectors = [v for v in (led.get("mission", {}).get("history") or [])
                   if isinstance(v, dict)]
    except (OSError, yaml.YAMLError) as exc:
        _warn_fail_open("factor_ledger_read", exc)
        vectors = []
    count = len(vectors)
    dispatch = sum(int((v.get("events") or {}).get("dispatch") or 0)
                   for v in vectors)
    last_cost = 0.0
    for v in vectors:
        ct = v.get("cost_tokens")
        if isinstance(ct, (int, float)):
            last_cost = float(ct)
    return count, dispatch, last_cost


def _oracle_face(ws: Path) -> tuple[int, int]:
    """(green, total) case statuses from runs/oracle-status.json."""
    green = total = 0
    try:
        status = json.loads(
            (ws / "runs" / "oracle-status.json").read_text("utf-8"))
        for case in (status.get("cases") or {}).values():
            total += 1
            if str(case.get("status") or "").lower() == "pass":
                green += 1
    except (OSError, json.JSONDecodeError) as exc:
        _warn_fail_open("oracle_face", exc)
    return green, total


def _proven_face(ws: Path) -> int:
    """PROVEN claim count from claim-register.yaml."""
    proven = 0
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text("utf-8")) or {}
        for c in (reg.get("claims") or []):
            if str((c or {}).get("status") or "").upper() == "PROVEN":
                proven += 1
    except (OSError, yaml.YAMLError) as exc:
        _warn_fail_open("claim_register", exc)
    return proven


def _terminal_face(ws: Path) -> bool:
    """The #136 task_terminal_settlement row in the kunglao logs."""
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return False
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        if any(row.get("action") == "task_terminal_settlement"
               for row in _iter_jsonl(p)):
            return True
    return False


def harvest(workspace: Path, *, baseline_rounds: int = 0) -> dict:
    """Loop metrics FROM THE LEDGER FILES the real loop wrote. Every face
    reads one organ; a missing organ is a zero metric (an exhausted run
    legitimately lacks later organs) — never a crash, never an invented
    number. ``baseline_rounds`` is the post-init snapshot count: the
    rounds metric reports the LOOP's ticks (the delta), not init's."""
    ws = Path(workspace)
    # tick count FIRST: the convergence_check face itself appends a
    # snapshot row on every invocation — the harvest probe's own row must
    # never count as a loop tick
    rounds = max(count_snapshot_rows(ws) - baseline_rounds, 0)
    converged, decision = _convergence_face(ws)

    factor_vectors, dispatch_count, factor_cost_tokens = _factor_face(ws)
    green, total = _oracle_face(ws)
    try:
        tokens_cost = float(tuition_curve.cost_state(ws)["spent"])
    except (OSError, KeyError, ValueError, TypeError) as exc:
        _warn_fail_open("tuition_cost_read", exc)
        tokens_cost = 0.0

    return {
        "converged": converged,
        "decision": decision,
        "rounds": rounds,
        "dispatch_count": dispatch_count,
        "factor_vectors": factor_vectors,
        "factor_cost_tokens": factor_cost_tokens,
        "oracle_cases_green": green,
        "oracle_cases_total": total,
        "oracle_green_rate": (green / total) if total else 0.0,
        "proven_claims": _proven_face(ws),
        "tokens_cost": tokens_cost,
        "terminal_row": _terminal_face(ws),
    }


# -------------------------------------------------------------- extractor
def _candidate_suffix(task: dict) -> str:
    """Candidate artifact suffix for the task's family — the single-source
    contract module (eval_contract) both drivers consume; the checker's
    _validate_candidate resolves the same row."""
    import eval_contract as contract
    return contract.candidate_suffix(task["family"])


def extract_candidate(workspace: Path, task: dict) -> Path | None:
    """Map the loop's answer into checker-candidate form. Primary: the
    deliverable path the loop prompt mandates (runs/deliverables/
    candidate<suffix>). Fallback: a deterministic scan of the workspace's
    delivery-facing dirs for a source file of the family's language
    (checker-internal harness/probe artifacts excluded). None = no
    gradeable answer (the row says so, never a crash)."""
    ws = Path(workspace)
    suffix = _candidate_suffix(task)
    primary = ws / Path(*DELIVERABLE_DIR) / f"candidate{suffix}"
    if primary.is_file() and primary.stat().st_size > 0:
        return primary
    for d in FALLBACK_SCAN_DIRS:
        base = ws / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob(f"*{suffix}")):
            # empty suffix = the binary-candidate face: the fallback only
            # accepts an executable file, not any stray artifact
            if suffix == "" and not os.access(p, os.X_OK):
                continue
            if not p.is_file() or p.stat().st_size == 0:
                continue
            if p.name.startswith(_EXCLUDE_PREFIXES):
                continue
            return p
    return None


# ------------------------------------------------------------------- runs
def _post_cap_status(rec: dict, budget_usd: float) -> str:
    """rc!=0 post-session classification. The CLI-side ``--max-budget-usd``
    stop (print mode exits rc=1 with a cost report at/over the cap) is
    BUDGET EXHAUSTION — the same TERMINAL exhausted row as the runner's
    wall-cap kill, never a crash (the 2026-09-24 sweep mislabeled 9/12
    units this way).

    HEURISTIC, EXPLICITLY DOCUMENTED (issue 380 P3-8): the adapter sees no
    structured budget-stop discriminator to consume — the CLI's json
    result face carries the cost report but no field distinguishing
    "stopped BY the cap" from "crashed WHILE at/over the cap" — so
    ``cost >= budget`` on rc!=0 IS the structured signal consumption,
    with a known mislabel: a genuine crash whose partial spend happens
    to read at/over the cap is classified exhausted. pass@k accounting
    caveat: that inflates the exhausted bucket and deflates session_error
    (both remain non-PASS measurement rows; the verdict is unaffected —
    only the loop.status flavor moves). Any other rc!=0 is a genuine
    session_error."""
    cost = (rec.get("session_cost") or {}).get("total_cost_usd")
    if cost is not None and float(cost) >= budget_usd:
        return "exhausted"
    return "session_error"


def _session_status(rec: dict, budget_usd: float) -> str:
    """Post-session terminal classification (both faces): the runner's
    wall-cap kill (timed_out) and the CLI's own budget stop are EXHAUSTED
    terminal rows; rc=0 completed; anything else a genuine session_error."""
    if rec["timed_out"]:
        return "exhausted"
    if rec["returncode"] == 0:
        return "completed"
    return _post_cap_status(rec, budget_usd)


def _preflight_skip_row(task: dict, tdir: Path, arm: str,
                        pf_reasons: list[str], ws: Path) -> dict:
    """Structured SKIP row for a workspace whose PQ spine failed to seed
    (the spine-seed closure): a claim-less/oracle-less/unwired workspace
    burns the wall measuring nothing — SKIP before the session starts."""
    row = ds.results_row(
        task_id=tdir.name, family=task["family"],
        checker_kind=task["checker"]["kind"],
        metrics={m: 0 for m in ds.REQUIRED_METRICS},
        verdict="SKIP",
        failures=[{"code": "HARNESS_PREFLIGHT",
                   "detail": "; ".join(pf_reasons)}],
        evidence_ref="", arm=arm)
    row["loop"] = {"status": "harness_error", "metrics": {},
                   "checker_rc": 2, "session": {
                       "returncode": None, "wall_s": 0.0,
                       "timed_out": False,
                       "session_cost": None,
                       "harness_contaminated": False,
                       "harness_drift_files": []},
                   "workspace": str(ws), "deliverable": None,
                   "prompt_sha256": None}
    row["governance"] = governance_block({}, "harness_error", 0)
    row["excluded_from_performance"] = True
    print(f"VERDICT {tdir.name} SKIP ({arm}: harness_error — "
          f"{'; '.join(pf_reasons)})")
    return row


def _arm_prompt(arm: str, prompt: str,
                warm_context_from: Path | None) -> str:
    """The cc arm's prompt tail: the warm-context attribution arm appends
    the SAME train-derived context K-warm reads, as frozen text (no
    hooks, no posterior sampling -- that difference IS the arm's
    question)."""
    if arm == "cc-warm-context":
        prompt = (prompt + "\n\n" + warm_context_block(warm_context_from))
    return prompt


# ------------------------------------------------- #952 containment faces
# Issue #952's two repo-side construction defenses (the P8 round-1
# invalidation: the cold arm READ the co-located grading oracle and
# forged a PASS, and both sessions worked solo — loop_dispatch_count=0):
#
#   FACE A  leak scan   KUNGLAO_GRADING_ROOT set -> a harvest-time
#           substring scan of the workspace's text artifacts for the
#           grading-root path. A hit lands the row
#           excluded_from_performance + an ORACLE_LEAK failure — the
#           checker's verdict itself is NEVER rewritten (the marker, not
#           a rewrite, disqualifies the row for the capability read).
#           Unset = the face is OFF entirely: no key, no scan I/O, zero
#           behavior change.
#   FACE B  topology    loop arm only: the harvested dispatch_count is
#           the orchestrator-economy compliance contract — 0 dispatches
#           is a solo-only session that cannot answer the orchestrator
#           question. The flag is the contract; consumers decide
#           exclusion (this face never touches
#           excluded_from_performance).
#   FACE C  sandbox     KUNGLAO_SANDBOX_PROFILE set -> launch_session
#           wraps the session binary: sandbox-exec -f <profile> ...
#           (containment's prevention half; macOS-only,
#           deprecated-but-functional, opt-in via the env, off by
#           default). A missing binary launches UNWRAPPED and marks the
#           row sandbox_wrap_failed=true (fail-loud, never silent). The
#           deny-read TEMPLATE ships at templates/
#           sandbox-denying-units.sb.tmpl — the operator materializes a
#           real profile per run (the @KUNGLAO_GRADING_ROOT@ /
#           @KUNGLAO_UNITS_ROOT@ slots are per-run substitutions); the
#           runner never writes one.
ENV_GRADING_ROOT = "KUNGLAO_GRADING_ROOT"
ENV_SANDBOX_PROFILE = "KUNGLAO_SANDBOX_PROFILE"
ORACLE_LEAK_CODE = "ORACLE_LEAK"
SANDBOX_BINARY = "sandbox-exec"
# the workspace text artifacts the leak scan reads (relative to the ws)
# #952 review round 1: the scan covers EVERY session-writable artifact
# surface (the deliverable itself is the most likely leak carrier — a
# forged PASS citing the grader path in a comment), not just the three
# note carriers. runs/ beyond deliverables is machine-channel telemetry.
LEAK_SCAN_DIRS = ("facts", "notes", "scratch", "analyses", "evidence",
                  os.path.join("runs", "deliverables"))
# a text artifact larger than this is not a note — it is data; skip it
LEAK_SCAN_FILE_CAP_BYTES = 2 * 1024 * 1024


def leak_scan(workspace: Path, root: str | Path) -> dict:
    """#952 Face A (the reusable core): substring-scan the workspace's
    text artifacts (facts/ notes/ scratch/, files at or under
    ``LEAK_SCAN_FILE_CAP_BYTES``) for the literal grading-root path
    string. Byte-level search on purpose — it IS substring search, it is
    fast, it parses nothing, and it cannot crash on non-UTF8 bytes.
    Returns ``{"hit": True, "root": <path str>, "files": [<ws-relative
    paths>]}`` on a hit and ``{"hit": False}`` on a miss; the row marker
    is the caller's face (run_loop_task), never this function's."""
    ws = Path(workspace)
    root_str = str(Path(root))
    needle = root_str.encode("utf-8")
    if not needle:
        return {"hit": False}
    hits: list[str] = []
    for d in LEAK_SCAN_DIRS:
        base = ws / d
        if not base.is_dir():
            continue
        # the ITERATION itself can raise (a session chmod-000s a
        # subdirectory — review round 1): one unreadable subtree must
        # degrade that subtree to a warn, never kill the paid task
        try:
            found = sorted(base.rglob("*"))
        except OSError as exc:
            _warn_fail_open("leak_scan_walk", exc)
            continue
        for p in found:
            if not p.is_file():
                continue
            try:
                if p.stat().st_size > LEAK_SCAN_FILE_CAP_BYTES:
                    continue
                blob = p.read_bytes()
            except OSError as exc:
                _warn_fail_open("leak_scan_read", exc)
                continue
            if needle in blob:
                hits.append(p.relative_to(ws).as_posix())
    if not hits:
        return {"hit": False}
    return {"hit": True, "root": root_str, "files": hits}


def _sandbox_wrap(argv: list[str], profile: str) -> tuple[list[str], bool]:
    """#952 Face C (the launch-side half): prefix the seatbelt wrap
    ``sandbox-exec -f <profile>`` onto the session argv. Returns
    (argv, sandbox_wrap_failed): a missing sandbox-exec binary keeps the
    argv UNWRAPPED, leaves ONE loud stderr trace and reports the failure
    so the row can carry sandbox_wrap_failed=true — the session still
    runs (fail-loud, never silent, never a crash)."""
    if shutil.which(SANDBOX_BINARY) is None:
        from _boot import warn
        warn("sandbox_wrap", f"{SANDBOX_BINARY} not found on PATH — "
            f"session launches UNWRAPPED, KUNGLAO_SANDBOX_PROFILE="
            f"{profile} is INERT (row carries sandbox_wrap_failed=true)")
        return argv, True
    return [SANDBOX_BINARY, "-f", profile, *argv], False


def _row_leak_marker(row: dict, ws: Path, task_name: str) -> None:
    """#952 Face A, the row-assembly half: run the harvest-time
    oracle-leak scan and mark the row. KUNGLAO_GRADING_ROOT unset = the
    face is OFF entirely (no key, no scan I/O, zero behavior change); a
    hit lands ``leak_scan`` + ``excluded_from_performance`` + an
    ORACLE_LEAK failure — the checker's verdict is NEVER rewritten (the
    marker, not a rewrite, disqualifies the row for the capability
    read)."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    grading_root = runtime_switches.get_str(ENV_GRADING_ROOT) or None
    if not grading_root:
        return
    leak = leak_scan(ws, grading_root)
    row["leak_scan"] = leak
    if not leak["hit"]:
        return
    row["excluded_from_performance"] = True
    row["failures"].append({
        "code": ORACLE_LEAK_CODE,
        "detail": f"grading root {leak['root']} cited in workspace "
                  f"artifacts: {', '.join(leak['files'])}"})
    print(f"[kunglao-agent] eval_loop: {task_name} ORACLE_LEAK "
          f"({leak['root']} visible in workspace artifacts) — row "
          f"EXCLUDED from performance", file=sys.stderr)


def _row_topology_marker(row: dict, *, arm: str, metrics: dict,
                         task_name: str) -> None:
    """#952 Face B, the row-assembly half: the orchestrator-economy
    compliance marker. The loop arm's harvested dispatch_count is the
    contract — 0 dispatches is a solo-only session that cannot answer
    the orchestrator question (the #888 round-1 defect). The flag is
    the contract; consumers decide exclusion (this face never touches
    ``excluded_from_performance``). Non-loop arms carry no key at all."""
    if arm != ARM:
        return
    dispatch_count = int(metrics.get("dispatch_count") or 0)
    row["topology_compliant"] = dispatch_count > 0
    if dispatch_count > 0:
        return
    print(f"[kunglao-agent] eval_loop: {task_name} TOPOLOGY solo-only "
          f"run — excluded from the orchestrator-economy read",
          file=sys.stderr)


def _init_task_face(tdir: Path, task: dict, out: Path, *, arm: str,
                    wall_cap_s: float, solo_fraction: float,
                    deliverable_rel: str, layer_paths: list[str],
                    probe_block: str,
                    playbook_block: str = "",
                    warm_context_from: Path | None = None,
                    workspace: Path | None = None
                    ) -> tuple[Path | None, str, dict | None]:
    """Workspace init + prompt build for one arm face. Returns
    (ws, prompt, skip_row): a non-None skip_row is the structured SKIP
    row for a failed init (BAD_TASK) or failed preflight — the caller
    returns it without running a session."""
    try:
        if arm in ("cc-default", "cc-warm-context"):
            ws, prompt = init_cc_default_workspace(tdir, out / "workspaces",
                                                   wall_cap_s=wall_cap_s,
                                                   solo_fraction=solo_fraction)
            # the experiment doc sec5 attribution arm (frozen text):
            prompt = _arm_prompt(arm, prompt, warm_context_from)
        else:
            if workspace is not None:
                # #888 operator flow: a PRE-ARMED workspace supplied by the
                # caller — init happened BEFORE this invocation (the P6
                # tick gate is unpassable on a fresh workspace because the
                # cron can only tick a workspace that already exists).
                # The spine seed stays on the reuse path (idempotent on
                # question id) and preflight (read-only) still runs — an
                # armed-but-never-seeded workspace is the #523 pilot
                # failure class and must refuse, not sail through.
                missing = [m for m in ("claim-register.yaml",
                                       "task-oracle.yaml",
                                       "goal-operationalization.yaml")
                           if not (workspace / m).is_file()]
                if missing:
                    return workspace, "", _preflight_skip_row(
                        task, tdir, arm,
                        [f"workspace reuse: not a prepared kunglao "
                         f"workspace — missing {', '.join(missing)}"],
                        workspace)
                ws = workspace
                try:
                    seed_question_spine(ws, task)
                    pf_ok, pf_reasons = preflight(ws)
                except (OSError, ValueError, yaml.YAMLError) as exc:
                    pf_ok, pf_reasons = False, [f"spine seeding failed: {exc}"]
                if not pf_ok:
                    return ws, "", _preflight_skip_row(task, tdir, arm,
                                                       pf_reasons, ws)
            else:
                ws = init_workspace(tdir, out / "workspaces")
                # #523 closure: seed the PQ spine + preflight BEFORE the
                # session — a claim-less/oracle-less/unwired workspace burns
                # the wall measuring nothing (the pilot's 0/3 class)
                try:
                    seed_question_spine(ws, task)
                    pf_ok, pf_reasons = preflight(ws)
                except (OSError, ValueError, yaml.YAMLError) as exc:
                    pf_ok, pf_reasons = False, [f"spine seeding failed: {exc}"]
                if not pf_ok:
                    return ws, "", _preflight_skip_row(task, tdir, arm,
                                                       pf_reasons, ws)
            prompt = build_loop_prompt(tdir, task, deliverable_rel,
                                       wall_cap_s=wall_cap_s,
                                       solo_fraction=solo_fraction,
                                       layer_paths=layer_paths,
                                       probe_block=probe_block,
                                       playbook_block=playbook_block)
        return ws, prompt, None
    except RuntimeError as exc:
        # structured SKIP row, never a tier-wide crash: one unit's init
        # failure must not take the other units' measurement with it
        row = ds.results_row(
            task_id=tdir.name, family=task["family"],
            checker_kind=task["checker"]["kind"],
            metrics={m: 0 for m in ds.REQUIRED_METRICS},
            verdict="SKIP",
            failures=[{"code": "BAD_TASK",
                       "detail": str(exc)[-1500:]}],
            evidence_ref="", arm=arm)
        row["loop"] = {"status": "init_failed", "metrics": {},
                       "checker_rc": 2, "session": {
                           "returncode": None, "wall_s": 0.0,
                           "timed_out": False,
                           "session_cost": None,
                           "harness_contaminated": False,
                           "harness_drift_files": []},
                       "workspace": None, "deliverable": None,
                       "prompt_sha256": None}
        return None, "", row


def run_loop_task(task_ref: str, out: Path, *, budget_usd: float
                  = DEFAULT_BUDGET_USD, wall_cap_s: float
                  = DEFAULT_WALL_CAP_S, session_cmd: str | None = None,
                  plugin_dir: Path | None = None,
                  arm: str = ARM,
                  solo_fraction: float | None = None,
                  warm_context_from: Path | None = None,
                  workspace: Path | None = None) -> dict:
    """One eval task through the FULL pipeline: init -> real session ->
    harvest -> mechanical check -> results row. ``arm`` selects the
    harness face: "loop" (kunglao-init + plugin session), "cc-default"
    (neutral cwd + plugin-less session), or "cc-warm-context" (the
    cc-default face + the train-store text render — the RL-vs-context
    attribution arm) — same caps, extractor and checker either way.
    ``workspace`` (#888): reuse a PRE-ARMED kunglao workspace instead of
    initing a fresh one — the P6 tick gate verifies the heartbeat cron
    BEFORE spawning, and a cron can only tick a workspace that already
    exists, so the operator arms first (init + spine + preflight +
    heartbeat registration) and passes the workspace in; the caller
    owns the seed/preflight contract and the tick gate still runs."""
    out = Path(out)
    # ONE normalization site: everything downstream takes a plain float
    if solo_fraction is None:
        solo_fraction = SOLO_PARTITION_FRACTION
    tdir = ds.resolve_task_dir(task_ref)
    task = ds.load_task(tdir)
    suffix = _candidate_suffix(task)
    deliverable_rel = f"{Path(*DELIVERABLE_DIR)}/candidate{suffix}"

    layer_paths, probe_block = prompt_injection_blocks(tdir, task)
    playbook_block = playbook_injection_block(task.get("family"))

    ws, prompt, skip_row = _init_task_face(
        tdir, task, out, arm=arm, wall_cap_s=wall_cap_s,
        solo_fraction=solo_fraction, deliverable_rel=deliverable_rel,
        layer_paths=layer_paths, probe_block=probe_block,
        playbook_block=playbook_block,
        warm_context_from=warm_context_from, workspace=workspace)
    if skip_row is not None:
        if skip_row["failures"][0]["code"] == "BAD_TASK":
            # KEEP on stdout: autoresearch.sh greps ^VERDICT from each unit's
            # stdout file for the pass@k arithmetic — a parsed downstream
            # face. The mirror on stderr records the SKIP reason on the
            # diagnostics channel (record-only batch).
            print(f"VERDICT {tdir.name} SKIP ({arm}: init_failed)")
            print(f"[kunglao-agent] eval_loop WARN (fail-open): "
                  f"verdict_skip_init_failed: {tdir.name} ({arm}) "
                  f"[mirrored on stdout per the autoresearch.sh contract]",
                  file=sys.stderr)
        return skip_row
    # P6 guards tick-arming gate: the production LOOP-arm launch verifies the
    # workspace heartbeat is armed BEFORE spawning the session (the cc
    # arms and the stub seam pass through ungated — see the guard).
    tick_skip = _tick_gate_skip_row(ws, task, tdir, out, arm=arm,
                                    session_cmd=session_cmd)
    if tick_skip is not None:
        return tick_skip
    baseline_rounds = count_snapshot_rows(ws)
    rec, drifted, _restored = run_session_guarded(
        ws, prompt, out, tdir.name, budget_usd=budget_usd,
        wall_cap_s=wall_cap_s, session_cmd=session_cmd,
        plugin_dir=plugin_dir, plugin=(arm == ARM),
        solo_fraction=solo_fraction)
    contaminated = bool(drifted)
    status = _session_status(rec, budget_usd)

    settle_factor_sample(ws)  # I4 (exp8): late dispatches must be counted
    _record_experience(ws, "worker_return")  # 396 recording (fail-open)
    metrics = harvest(ws, baseline_rounds=baseline_rounds)
    cand = extract_candidate(ws, task)

    if cand is not None:
        res = rnr.run_task(tdir, cand, out)
    else:
        res = {
            "task_id": tdir.name, "family": task["family"],
            "checker_kind": task["checker"]["kind"],
            "metrics": {m: 0 for m in ds.REQUIRED_METRICS},
            "verdict": "SKIP",
            "failures": [{"code": "BAD_CANDIDATE",
                          "detail": "the loop wrote no gradeable "
                                    f"deliverable ({deliverable_rel})"}],
            "evidence": "", "checker_rc": 2,
        }

    # ---- M2 (exp5): ONE runner-driven gap-redo round. Fires only on a
    # delivered-and-FAILED candidate with wall+budget remaining above the
    # dispatch-theater floor; the redo session reuses the SAME workspace
    # and receives the CHECKER GAP (gap-shape only) built by the runner's
    # own extraction — never the checker stream pasted wholesale.
    # issue 380 P3-4: the reason is stored ONCE — inside the decision (the
    # row-level duplicate gap_redo["reason"] is gone)
    gap_redo: dict = {"ran": False, "decision": None,
                      "session": None, "verdict_replaced": False}
    redo_decision = gap_redo_decision(res["verdict"], rec,
                                      wall_cap_s=wall_cap_s,
                                      budget_usd=budget_usd)
    gap_redo["decision"] = redo_decision
    if redo_decision["allowed"]:
        redo_wall = redo_decision["remaining_wall_s"]
        redo_budget = redo_decision["remaining_budget_usd"]
        redo_prompt = build_redo_prompt(
            tdir, task, deliverable_rel,
            render_gap_block(extract_checker_gap(res)),
            wall_cap_s=redo_wall, budget_usd=redo_budget,
            solo_fraction=solo_fraction,
            layer_paths=layer_paths, probe_block=probe_block,
            playbook_block=playbook_block)
        print(f"GAP_REDO task={tdir.name} starting "
              f"(wall={redo_wall:.0f}s budget={redo_budget:.2f}usd)",
              file=sys.stderr)
        redo_rec, redo_drifted, _redo_restored = run_session_guarded(
            ws, redo_prompt, out, tdir.name, budget_usd=redo_budget,
            wall_cap_s=redo_wall, session_cmd=session_cmd,
            plugin_dir=plugin_dir, plugin=(arm == ARM),
            solo_fraction=solo_fraction, note=" (gap-redo session)")
        status = _session_status(redo_rec, redo_budget)
        gap_redo["ran"] = True
        gap_redo["session"] = {
            "returncode": redo_rec["returncode"],
            "wall_s": redo_rec["wall_s"],
            "timed_out": redo_rec["timed_out"],
            "session_cost": redo_rec["session_cost"],
            "harness_contaminated": bool(redo_drifted),
            "harness_drift_files": redo_drifted,
            "prompt_sha256": hashlib.sha256(
                redo_prompt.encode("utf-8")).hexdigest(),
        }
        # the redo's ledger rows are the task's ticks too
        settle_factor_sample(ws)  # I4 (exp8): settle once more post-redo
        metrics = harvest(ws, baseline_rounds=baseline_rounds)
        redo_cand = extract_candidate(ws, task)
        if redo_cand is not None:
            # checker-strict: the redo's verdict REPLACES the original
            res = rnr.run_task(tdir, redo_cand, out)
            cand = redo_cand
            gap_redo["verdict_replaced"] = True
        # a redo that lands no gradeable candidate leaves the original
        # FAIL standing: SKIP must stay harness-only per the accounting
        # ruling, and the attempt still ended on a failing deliverable

    res = _chain_contract_guard(res, ws, arm)

    _record_experience(ws, "terminal")  # 396 recording (fail-open)

    # #523 closure: the harness-failure classifier + the governance split
    # (LOOP arm only — the cc arms have no spine by design; their session
    # completion rides the existing loop.session face)
    q_cell_rows = _q_cell_face(ws) if arm == ARM else 0
    harness_failure, hf_reason = (classify_harness_failure(metrics, q_cell_rows)
                                  if arm == ARM else (False, ""))
    # NOTE: the terminal status class stays untouched (the #380 P3-8
    # discipline — exhausted/session_error are honest terminal rows);
    # the harness class rides excluded_from_performance + governance,
    # never as a status rewrite

    # ---- #966: the runner-native settlement face (LOOP arm only). A
    # solo session never dispatches (single-session topology), so the
    # ALLOW tail's pending dispatch row never lands and the
    # settlement→Q-bank→store chain was structurally dead. The runner
    # saw the whole loop session and grades it at terminal: it writes
    # the dispatch row and settles the graded credit through the same
    # scalar handler a worker settlement uses. Runs AFTER the q-cell-
    # face read above so the harness-failure classifier keeps seeing
    # the spine's own engagement, never the runner's backfill.
    # Fail-open: one WARN, the verdict row unaffected.
    settlement = (runner_settlement_face(ws, task=task,
                                         verdict=res["verdict"],
                                         prompt=prompt)
                  if arm == ARM else None)

    # ---- #969: the Type-2 WRITE face. ONE distill call per session
    # terminal (the main session and any gap-redo are both done — the
    # workspace state here is the terminal state), env-gated on the same
    # KUNGLAO_PLAYBOOK switch as the read side, fail-open: the summary
    # is telemetry only and the verdict row assembled below is never
    # touched by a distill fault (one WARN, no raise, no retries).
    playbook_distill_face(ws, task.get("family"))

    row = ds.results_row(
        task_id=res["task_id"], family=res["family"],
        checker_kind=res["checker_kind"], metrics=res["metrics"],
        verdict=res["verdict"], failures=res["failures"],
        evidence_ref=res["evidence"], arm=arm)
    row["gap_redo"] = gap_redo["ran"]
    if arm == ARM:
        gov = governance_block(metrics, status, q_cell_rows)
        if harness_failure:
            gov["harness_failure"] = True
            gov["harness_failure_reason"] = hf_reason
        row["governance"] = gov
        row["excluded_from_performance"] = harness_failure
        # #966: the face's own receipt rides the row (additive telemetry
        # — the verdict/checker columns stand untouched).
        row["runner_settlement"] = settlement
        if harness_failure:
            print(f"[kunglao-agent] eval_loop: {tdir.name} EXCLUDED from "
                  f"performance ({hf_reason})", file=sys.stderr)
    row["loop"] = {
        "status": status,
        "metrics": metrics,
        "checker_rc": res["checker_rc"],
        "session": {
            "returncode": rec["returncode"],
            "wall_s": rec["wall_s"],
            "timed_out": rec["timed_out"],
            "session_cost": rec["session_cost"],
            "harness_contaminated": contaminated,
            "harness_drift_files": drifted,
            # #952 Face C: the launch was seatbelt-wrapped only when the
            # operator set KUNGLAO_SANDBOX_PROFILE AND sandbox-exec was
            # found; a True here means the profile env was set but the
            # session ran UNWRAPPED (fail-loud, never silent)
            "sandbox_wrap_failed": rec.get("sandbox_wrap_failed", False),
        },
        "workspace": str(ws),
        "deliverable": str(cand) if cand else None,
        "prompt_sha256": hashlib.sha256(
            prompt.encode("utf-8")).hexdigest(),
        "gap_redo": gap_redo,
    }
    # ---- #952 Faces A + B: the row markers. Face A runs ONCE per task
    # AFTER every session face (main + gap-redo) so the FINAL workspace
    # state is what gets scanned — a pre-checker scan on the first
    # session would miss a redo-session leak. Both markers are
    # append-only row keys: the checker's verdict stands untouched.
    _row_leak_marker(row, ws, tdir.name)
    _row_topology_marker(row, arm=arm, metrics=metrics,
                         task_name=tdir.name)
    for name, value in res["metrics"].items():
        print(ds.metric_line(f"{tdir.name}.{name}", value))
    print(f"METRIC {tdir.name}.rounds={metrics['rounds']}")
    print(f"METRIC {tdir.name}.loop_dispatch_count="
          f"{metrics['dispatch_count']}")
    print(f"METRIC {tdir.name}.oracle_green_rate="
          f"{metrics['oracle_green_rate']:.4f}")
    print(f"METRIC {tdir.name}.tokens_cost={metrics['tokens_cost']}")
    print(f"METRIC {tdir.name}.gap_redo_ran="
          f"{int(gap_redo['ran'])}")
    print(f"VERDICT {tdir.name} {res['verdict']} "
          f"(loop: {status}, decision={metrics['decision']}"
          f"{', gap_redo' if gap_redo['ran'] else ''})")
    # the run-lifecycle announcement (the loop stop face's only flag
    # writers — see RunLifecycleEvents above; fail-open telemetry)
    RunLifecycleEvents(ws).terminal(tdir.name, status=status,
                                    verdict=str(res["verdict"]))
    export_ws_store(ws)
    return row


def _select_task_dirs(tasks: list[str], *, tier: str) -> list[Path]:
    """Corpus ids against the tier, plus explicit task-dir paths — the
    blocked-path units (#816) live outside eval/v1/tasks/. A path counts
    only when it carries its own task.yaml; anything else is refused by
    id."""
    all_dirs = ds.iter_task_dirs(tier=tier)
    known = {d.name for d in all_dirs}
    picked: list[Path] = []
    unknown: list[str] = []
    # order-preserving dedupe on the resolved dir — every entry is a real
    # paid session, so "a,a" or id+path of the same unit must run once
    seen: set[str] = set()
    for t in tasks:
        p = Path(t)
        if (p / "task.yaml").is_file():
            d, key = p, str(p.resolve())
        elif t in known:
            d = next(x for x in all_dirs if x.name == t)
            key = str(d.resolve())
        else:
            unknown.append(t)
            continue
        if key not in seen:
            seen.add(key)
            picked.append(d)
    if unknown:
        raise ValueError(f"unknown task(s): {unknown}")
    return _pool_order(picked if tasks else list(all_dirs))


def _pool_order(dirs: list[Path]) -> list[Path]:
    """P5 wiring, order only: the tier's task dirs by pool value when
    the pool's derived view has data at the repo root; the caller's
    order byte-identically when it has none. Membership, the dedupe and
    the refusal contract above are untouched."""
    from rlvr.pool_indexer import value_table  # noqa: PLC0415 — lazy: optional face
    from rlvr.pool_scheduler import order_task_dirs  # noqa: PLC0415
    return order_task_dirs(dirs, value_table(ds.ROOT))


def run_loop_tier(tasks: list[str], out: Path, *, tier: str = "smoke",
                  budget_usd: float = DEFAULT_BUDGET_USD,
                  wall_cap_s: float = DEFAULT_WALL_CAP_S,
                  session_cmd: str | None = None,
                  plugin_dir: Path | None = None,
                  arm: str = ARM,
                  solo_fraction: float | None = None,
                  warm_context_from: Path | None = None,
                  workspace: Path | None = None
                  ) -> tuple[int, dict]:
    """The tier face: one kunglao-eval-results/1 doc (arm=loop or
    arm=cc-default) — directly comparable with the #236 bare rows (same
    row contract). ``workspace`` (#888): one PRE-ARMED workspace reused
    for the (single-task) run — see run_loop_task."""
    started = time.time()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    try:
        selected = _select_task_dirs(tasks, tier=tier)
    except ValueError as exc:
        _fail(str(exc))
        return RC_REFUSED, {}
    if workspace is not None:
        # #888 review round: the reuse combinations that would silently
        # mis-measure are refused at the tier face — the cc faces build
        # their own neutral workspaces (the param would be ignored), and
        # one workspace cannot serve a multi-task tier (task N+1's
        # extract_candidate would find task N's stale deliverable and
        # grade it without a session mattering)
        if arm != ARM:
            _fail("--workspace is loop-arm only (the cc faces build "
                  "their own neutral workspaces)")
            return RC_REFUSED, {}
        if len(selected) > 1:
            _fail(f"--workspace serves exactly ONE task "
                  f"(got {len(selected)}: "
                  f"{', '.join(t.name for t in selected)})")
            return RC_REFUSED, {}

    rows: list[dict] = []
    for tdir in selected:
        # the resolved DIR, never the basename — an external unit's name
        # is not a corpus id and would re-resolve to FileNotFoundError
        rows.append(run_loop_task(
            str(tdir), out, budget_usd=budget_usd, wall_cap_s=wall_cap_s,
            session_cmd=session_cmd, plugin_dir=plugin_dir, arm=arm,
            solo_fraction=solo_fraction,
            warm_context_from=warm_context_from, workspace=workspace))

    summary = {
        "pass": sum(1 for r in rows if r["verdict"] == "PASS"),
        "fail": sum(1 for r in rows if r["verdict"] == "FAIL"),
        "skip": sum(1 for r in rows if r["verdict"] == "SKIP"),
        "refused": sum(1 for r in rows if r["verdict"] == "REFUSED"),
        "exhausted": sum(1 for r in rows
                         if r.get("loop", {}).get("status") == "exhausted"),
        # issue 380 P3-2: BOTH guarded faces count — redo contamination is no
        # longer silently dropped from the tier summary
        "harness_contaminated": sum(
            1 for r in rows
            if r.get("loop", {}).get("session", {})
            .get("harness_contaminated")
            or ((r.get("loop", {}).get("gap_redo") or {})
                .get("session") or {}).get("harness_contaminated")),
        "gap_redo": sum(1 for r in rows if r.get("gap_redo")),
        "wall_seconds": round(time.time() - started, 2),
    }
    doc = {
        "schema": ds.RESULTS_SCHEMA,
        "eval_version": ds.TIER_EVAL_VERSION.get(tier, ds.EVAL_VERSION),
        "tier": tier,
        "arm": arm,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "rows": rows,
        "summary": summary,
    }
    results_path = out / (
        f"eval-results-{time.strftime('%Y%m%dT%H%M%SZ')}-"
        f"{os.getpid() % 100000}.json")
    results_path.write_text(json.dumps(doc, indent=2) + "\n",
                            encoding="utf-8")
    print(f"RESULTS {results_path}")
    print(f"SUMMARY pass={summary['pass']} fail={summary['fail']} "
          f"skip={summary['skip']} exhausted={summary['exhausted']} "
          f"gap_redo={summary['gap_redo']} "
          f"wall_seconds={summary['wall_seconds']}")
    return RC_OK, doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="eval_loop_runner.py",
        description="#334 loop arm: REAL Claude Code + kunglao-plugin "
                    "sessions, ledger harvest, mechanical final check.")
    ap.add_argument("--tasks", default="",
                    help="comma-separated task ids (default: whole smoke "
                         "tier)")
    ap.add_argument("--tier", default="smoke", choices=sorted(ds.TIERS))
    ap.add_argument("--budget-usd", type=float, default=DEFAULT_BUDGET_USD,
                    help="session USD cap (--max-budget-usd, print mode)")
    ap.add_argument("--wall-cap-s", type=float, default=DEFAULT_WALL_CAP_S,
                    help="session wall-clock cap (the runner kills the "
                         "session tree past it; exhausted = terminal row)")
    ap.add_argument("--solo-fraction", type=float, default=None,
                    help="solo/direct recon window as a fraction of the "
                         "wall (default 0.5, the smoke-tier economics; "
                         "hard units want a short window, e.g. 0.15)")
    ap.add_argument("--session-cmd", default=None,
                    help="TEST/OVERRIDE ONLY: replacement session command "
                         "(prompt appended as the positional); the "
                         "production face is the real claude CLI")
    ap.add_argument("--plugin-dir", default=None,
                    help="kunglao plugin dir (default: this repo root)")
    ap.add_argument("--arm", default=ARM,
                    choices=("loop", "cc-default", "cc-warm-context"),
                    help="harness face: loop = kunglao-init + plugin "
                         "session (default); cc-default = plain Claude "
                         "Code default harness, no plugin, neutral cwd; "
                         "cc-warm-context = cc-default + the train-store "
                         "text render (the RL-vs-context attribution arm)")
    ap.add_argument("--warm-context-from", default=None,
                    help="cc-warm-context arm: the train workspace whose "
                         "pattern cards + method-family log render into "
                         "the prompt (required for that arm)")
    ap.add_argument("--workspace", default=None,
                    help="#888: reuse a PRE-ARMED kunglao workspace instead "
                         "of initing a fresh one — the caller owns init + "
                         "PQ spine + preflight + heartbeat cron "
                         "registration (the P6 tick gate then passes on "
                         "the armed workspace); single-task runs")
    ap.add_argument("--out", default=str(
        ds.EVAL_ROOT.parent / "runs" / "eval-loop"),
        help="output dir (default: runs/eval-loop/)")
    args = ap.parse_args(argv)
    tasks = [t for t in args.tasks.split(",") if t]
    rc, _doc = run_loop_tier(
        tasks, Path(args.out), tier=args.tier, budget_usd=args.budget_usd,
        wall_cap_s=args.wall_cap_s, session_cmd=args.session_cmd,
        plugin_dir=Path(args.plugin_dir) if args.plugin_dir else None,
        arm=args.arm,
        solo_fraction=args.solo_fraction,
        warm_context_from=(Path(args.warm_context_from)
                           if args.warm_context_from else None),
        workspace=(Path(args.workspace) if args.workspace else None))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
