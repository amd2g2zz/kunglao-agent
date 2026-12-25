#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dispatch_gate.py - narrow PreToolUse enforcement for failure-blocked claims (v1.9.7).

WHY: convergence_check / priority.py / failure_analysis_gate are all
agent-invoked — an orchestrator that skips them is unconstrained. This hook
is the ONLY enforcement that can't be ignored: it fires on the Agent tool
itself, at exactly one point — when the orchestrator tries to dispatch a
worker for a claim that is failure-blocked.

SMART = narrow + alive-only:
  - fires ONLY when the dispatch targets a failure-blocked claim
  - fires ONLY while kunglao-agent is ACTIVATED (30-min TTL, renewed by the
    orchestrator at Phase 0 / heartbeat). Expired activation = hooks sleep.
    A stale activation from a dead session cannot keep firing.
  - it injects corrective guidance (hookSpecificOutput.additionalContext),
    not a hard abort — the orchestrator can record the analysis and proceed.

#496 decision teeth (value selection gets enforcement on this face):
  - top-1: dispatching a non-top-1 claim (rank >= 2 under
    worker_budget.check_priority — the single ranking source, #499/#107
    authority = priority_ratio Thompson ranker, one value) without an
    `agent-reasoning:` prefix
    REJECTs; with the reason it passes and leaves a
    priority_deviation trace in the unified log (exact copy of the #310
    agenttype-deviation structure).
  - capability card: the target claim's (or its obstacle_for parent's)
    #495 validated_capability mentions tool family F, the dispatch
    declares a disjoint family, and the prompt shows no
    `capability-disproof: <family>` -> REJECT (disprove the card first —
    trajectory-1 replay: frida validated, switching to xposed needs the
    frida failure shown). FAIL_OPEN when no card / no known families.
  - strategy log: a passing dispatch carrying `[strategy <id>]` appends
    the dispatch row consumed by priority_ratio's novelty (opt-in).

#452 (派发协议结构化) — dispatch protocol:
  v1 (the only protocol): the canonical JSON envelope
    {"kunglao_dispatch": {"version": 1, "claim": "C-409", "tier": 1,
      "tools": [...], "agent": "ghidra-light", ...}}
  The v0 regex prefix is retired (the compat-rot sweep) and the
  protocol label is consumed nowhere (rc7 s0c). Parsing lives in
  hooks/lib_kunglao.py:parse_dispatch (single source). On parse failure,
  this hook emits a stderr warning + hookSpecificOutput warning so a broken
  prompt is NOT silent (the pre-#452 silent-return-0 hid protocol drift).

The declared-tools rack face — the dispatch `tools=` rack is NOT gated:
  tool selection belongs to the chain, a declared rack is accepted as-is,
  the worker self-restricts to its frontmatter rack, and names the harness
  cannot grant are simply not granted. The §1c write-floor survives only
  as a demoted WARN on an explicitly declared partial rack (no Write/Edit),
  observation-only: no verdict, no orchestrator fix-prose. Agent identity:
  payload subagent_type/name or v1 meta.agent; no identity / unknown agent
  -> skip. Rides the structural corridor like the MCP-prefix gate: fires
  before activation.

Wiring (in .claude/settings.json PreToolUse, Agent matcher — kunglao-agent
dispatches via the Agent tool):
  {"matcher": "Agent", "hooks": [{"type": "command",
    "command": "uv run --project <skill_root> <skill_root>/hooks/dispatch_gate.py"}]}
"""
from __future__ import annotations
# The canonical warn — ONE implementation (process-wide
# dedupe per (op, reason) + the ledger face). The stderr-only fallback is
# the partial-deploy lifeline (scripts/ not importable here); production
# imports kunglao_log.
try:
    from _path_hygiene import ensure_scripts_path as _esp406
    _esp406()
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
    from kunglao_log import warn
except (ImportError, SyntaxError):  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

try:  # #801 Face 2: the gate-layering authority (hooks/, same directory)
    import gate_policy
except ImportError:  # by-path exec WITHOUT hooks/ on sys.path — the
    # subprocess-driver pattern (the same shape as the _path_hygiene
    # bootstrap below). Self-bootstrap by path under the canonical name.
    import importlib.util as _ilg
    _gp_spec = _ilg.spec_from_file_location(
        "gate_policy", Path(__file__).resolve().parent / "gate_policy.py")
    gate_policy = _ilg.module_from_spec(_gp_spec)
    sys.modules["gate_policy"] = gate_policy
    _gp_spec.loader.exec_module(gate_policy)

try:  # normal load paths (hook subprocess: script dir; pytest: pythonpath)
    from _path_hygiene import load_hooks_lib, on_path, scripts_on_path  # #671 authority
except ImportError:  # by-path exec WITHOUT hooks/ on sys.path — the
    # subprocess-driver pattern (tests/test_failopen_emit loads this file
    # via spec_from_file_location inside a python tmp/driver.py whose
    # sys.path has the driver dir, not hooks/). Self-bootstrap by path,
    # registered under the canonical name so later imports share it.
    import importlib.util as _ilu
    _hyg_spec = _ilu.spec_from_file_location(
        "_path_hygiene", Path(__file__).resolve().parent / "_path_hygiene.py")
    _hyg = _ilu.module_from_spec(_hyg_spec)
    sys.modules["_path_hygiene"] = _hyg
    _hyg_spec.loader.exec_module(_hyg)
    on_path = _hyg.on_path
    scripts_on_path = _hyg.scripts_on_path
    load_hooks_lib = _hyg.load_hooks_lib

SKILL_DIR = Path(__file__).resolve().parent.parent  # kunglao-agent/
HOOK_STATE = Path(".hook_state.json")

# #55 XML injection standard: the gate's DECISION faces (REJECT guidance,
# must-stop refusal, failure-blocked corrective injection) land in the
# agent's context wrapped in <gate-verdict>...</gate-verdict> so the agent
# can tell a kunglao gate verdict from third-party tool output
# (references/contracts/xml-injection-standard.md). The verdict text — including the
# repair path — sits INSIDE the tag; the Claude Code hook JSON contract
# (hookSpecificOutput.additionalContext, rc/decision fields) is untouched,
# and STDERR summaries (the operator channel) stay untagged. Tags mark,
# they never gate: rc and payload shape are unchanged.
GATE_VERDICT_TAG = "gate-verdict"


def _gate_verdict(text: str) -> str:
    """Wrap one gate verdict face in the #55 producer tag."""
    return f"<{GATE_VERDICT_TAG}>\n{text}\n</{GATE_VERDICT_TAG}>"


# #603: append-only top-1 REJECT ledger — one JSON row per REJECT, the
# durable face of `_top1_enforcement`'s rc=2 path (pre-#603 the REJECT was
# trace-only; an orchestrator looping on the same deviation accumulated
# rejections with nothing on disk to count). Consumed by
# scripts/kunglao_resume.py; NEVER wired into the #604 retry counter
# (v0.1.3 adjudication — REJECT is pre-dispatch, worker attribution is
# structurally unreliable).
GATE_REJECTIONS_LOG = Path("runs/gate-rejections.jsonl")
# #600: one-time dormant-WARN sentinel for the capability-card tooth
# (②(a)). The gate runs as a fresh process per dispatch, so the
# "exactly once" guarantee must live on disk (same discipline as the
# runs/.retry-counter.yaml state file). Written AFTER the WARN lands;
# a failed write only degrades to a repeated WARN later — never a
# blocked dispatch and never a silent gate.
DORMANT_SENTINEL = Path("runs/.capability-dormant-warned")


def _resolve_workspace(payload: dict) -> Path | None:
    """Delegate to hooks.lib_kunglao.resolve_workspace_canonical (#865).

    The pre-#865 inline body used `cwd / malware-analysis-workspace` and
    `cwd` as fixed sibling literals — that worked under DEFAULT_LAYOUT
    but silently bypassed env-manifest overrides (B2 substance). The
    canonical helper reads `layout.workspace_dir` from the manifest via
    `_env_layout`, so a workspace declared `layout.workspace_dir =
    "research"` is now resolved correctly here as well as in
    env_check_gate and recall_inject. Probe order and sentinel are
    identical to the inline body so this delegation is fixture-equivalent
    for callers — it is the identity, not the implementation, that the
    B3 audit ruling pinned.
    """
    from _path_hygiene import load_hooks_lib
    return load_hooks_lib().resolve_workspace_canonical(payload)


def _kunglao_active(ws: Path) -> bool:
    """kunglao-agent active iff dispatch_gate in active_hooks AND not expired
    (30-min TTL, renewed by the orchestrator at Phase 0 / heartbeat).

    v1.9.7 default-inactive for hooks: no state file → hooks sleep. The
    orchestrator must explicitly activate at Phase 0, and renew every
    30 min, or the hooks go quiet — activation is a real liveness signal."""
    state_path = ws / HOOK_STATE
    if not state_path.exists():
        return False
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        from kunglao_log import warn  # noqa: PLC0415 — the canonical face
        warn("dispatch_gate_activation_read",
             f"{type(exc).__name__}: {exc} — reads as NOT active")
        return False
    # expiry check first — a stale activation must not fire
    expires = state.get("expires_at")
    if expires:
        try:
            exp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if datetime.now(tz=timezone.utc) > exp:
                return False  # expired — hooks sleep
        except (ValueError, TypeError):
            return False
    active = state.get("active_hooks", [])
    paused = state.get("paused_hooks", [])
    if "dispatch_gate" in paused:
        return False
    if "dispatch_gate" in active:
        return True
    return False


def _failure_blocked_ids(ws: Path) -> set:
    """Claims with a failed attempt but no current failure_analysis."""
    try:
        with scripts_on_path():  # #671 scoped membership
            import failure_analysis_gate as fag
        return {b["claim_id"] for b in fag.scan_workspace(ws) if b.get("state") == "BLOCKED"}
    except (ImportError, OSError, yaml.YAMLError, AttributeError, TypeError,
            KeyError, ValueError):
        return set()


def _extract_prompt_text(payload: dict) -> str:
    """Build the prompt blob from the tool_input payload shape.

    v1.9.8: handle all payload shapes (prompt / description / task / input as
    string or dict) so the gate survives whichever field carries the dispatch
    prompt."""
    tool_input = payload.get("tool_input") or {}
    prompt_parts: list[str] = []
    if isinstance(tool_input, dict):
        for k in ("prompt", "description", "task", "input"):
            v = tool_input.get(k)
            if v:
                prompt_parts.append(str(v))
        if not prompt_parts:
            prompt_parts = [str(v) for v in tool_input.values() if str(v)]
    else:
        prompt_parts = [str(tool_input)]
    return " ".join(prompt_parts)


def _parse_dispatch(text: str) -> tuple[str | None, str | None]:
    """Parse the dispatch protocol: the v1 canonical JSON envelope (the
    only protocol — the v0 regex is retired by the compat-rot sweep;
    parsing lives in hooks/lib_kunglao.py:parse_dispatch, single source).

    Returns (claim_id, protocol_version) or (None, reason). The shared
    parser lives in hooks/lib_kunglao.py; this thin wrapper exists so the
    gate doesn't have to know about import order / sys.path tricks."""
    try:
        _shared_parse = load_hooks_lib().parse_dispatch
    except (OSError, ImportError, SyntaxError) as exc:  # pragma: no cover — defensive
        # No local fallback: a lib_kunglao outage must surface
        # as an explicit failure — a silent degrade would resurrect the
        # double-representation the protocol owners exist to prevent.
        return (None, f"lib_kunglao import failed ({exc!r})")
    _tier, _tools, claim_id = _shared_parse(text)
    if claim_id is None:
        return (None, "v1 envelope unmatched")
    return (claim_id, "v1")


def _declared_irreversible(text: str) -> bool:
    """#447 declaration-over-inference: a v1 dispatch MAY declare
    `"reversible": false` in its JSON payload. That is a STRUCTURAL,
    language-independent must-stop signal — the agent states its intent
    instead of the gate inferring it from prose (prose enumeration is
    unfinishable in any language; command grammar below is enumerable).

    Load-bearing enforcement order for must-stop:
      1. declared field (this function) — v1 only
      2. command grammar (_DISPATCH_MUST_STOP_RULES) — vmrun delete /
         git push --force are commands, a finite grammar, enumerable
    Prose sniffing lives in scripts/ask_for_direction_gate.py as a
    best-effort tripwire, never load-bearing."""
    try:
        parse_dispatch_json = load_hooks_lib().parse_dispatch_json
    except (OSError, ImportError, SyntaxError):
        return False
    _, _, claim_id, meta = parse_dispatch_json(text)
    if claim_id is None or not isinstance(meta, dict):
        return False
    return meta.get("reversible") is False


def _warn_unparseable(claim_id: str | None, reason: str | None) -> None:
    """#452: when neither v0 nor v1 protocol matches, emit a visible signal.

    Pre-#452 the hook was silent-return-0; that hid protocol drift. Now we
    log to stderr AND inject an additionalContext warning so the orchestrator
    (and CI / logs) can see the gate did NOT recognise the dispatch."""
    print(
        "dispatch_gate: unrecognized dispatch protocol "
        f"(v1 envelope unmatched: {reason})",
        file=sys.stderr,
        flush=True,
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": (
                "dispatch_gate: WARN — unrecognized dispatch protocol "
                "(v1 envelope unmatched). Gate is INACTIVE for this dispatch. "
                "See references/orchestration/dispatch-protocol.md. Add a JSON "
                '{"kunglao_dispatch":{"version":1,"claim":"C-NN","tier":N,...}} '
                "prefix to the Agent prompt."
            ),
        },
    }, ensure_ascii=False), flush=True)


# #447 Type S — irreversible-action dispatcher. English-only on principle
# (mixing languages in regex is brittle, user directive).
# #601: (rule_id, pattern) pairs — the rule id rides the must_stop trace
# row's matched_rule field so post-hoc triage can tell WHAT fired (the
# pre-#601 list returned matched text only, unjudgable after the fact).
# English-only + word boundaries + argument shapes; controls for every
# family live in tests/test_must_stop_coverage_601.py.
_DISPATCH_MUST_STOP_RULES: tuple[tuple[str, str], ...] = (
    # VM / snapshot destruction
    ("must_stop_vm_destruct",
     r"\b(?:rm|delete|remove|destroy)\s+(?:vm|VM|vmx|snapshot)\b"),
    ("must_stop_snapshot_ops",
     r"\b(?:snapshot\s+delete|snapshot\s+revert|vmrun\s+delete)\b"),
    # destructive git
    ("must_stop_git_force_push", r"\bgit\s+push\s+--force\b"),
    ("must_stop_git_hard_reset", r"\bgit\s+reset\s+--hard\b"),
    ("must_stop_git_clean_force", r"\bgit\s+clean\s+-fd\b"),
    # public publish
    ("must_stop_public_publish",
     r"\b(?:public\s+publish|public\s+release|publish\s+to\s+pypi|publish\s+to\s+npm)\b"),
    # #601 family 1 — chmod wide grant (world/group-writable numeric modes,
    # optionally recursive; optional leading sticky bit). o+w symbolic too.
    # Controls: 755/644/+x must NOT fire.
    ("must_stop_chmod_permissive",
     r"\bchmod\s+(?:-[a-zA-Z]+\s+)*(?:[0-2]?[67][67][67]\b|o\+w\b)"),
    # #601 family 2 — recursive directory destruction WITHOUT the VM keyword
    # (rm with any r-bearing short flag cluster or --recursive). The legacy
    # VM-anchored rules above keep firing for VM paths; this closes the
    # no-VM gap. Controls: `rm notes.txt` (no r flag) must NOT fire.
    ("must_stop_rm_recursive",
     r"\brm\s+(?:(?:-[a-zA-Z]*r[a-zA-Z]*|--recursive)\s+)+"),
    # #601 family 3 — pipe a fetched URL straight into an interpreter
    # (network-fetched code execution). The [^|;&] bound keeps the pipe
    # inside the fetcher's own segment. Controls: plain download (no pipe)
    # and local pipes (cat | grep) must NOT fire.
    ("must_stop_pipe_remote_exec",
     r"\b(?:curl|wget|curl\.exe)\b[^|;&]{0,300}\|\s*"
     r"(?:\S+\s+)?(?:bash|sh|zsh|dash|ksh|python3?|pwsh|powershell)\b"),
    # #601 family 4 — privileged-execute wrapper followed by a command
    # (query carve-outs: -l / -V / -h / --list; the (?![\s-]) keeps `-l`
    # itself from satisfying \S). Controls: sudo -l/-V must NOT fire.
    ("must_stop_priv_exec",
     r"\b(?:sudo|doas|pkexec)\s+(?!-l\b|-V\b|-h\b|--list\b)(?:--?\S+\s+)*(?![\s-])\S"),
)

def _must_stop_dispatch(prompt_text: str) -> str | None:
    """Return the FIRST matching rule id, or None (#601: rule identity, not
    matched text — the id rides the trace row's matched_rule field; the only
    pre-existing consumers assert truthiness, so the shape change is
    compatible)."""
    for rule_id, pat in _DISPATCH_MUST_STOP_RULES:
        if re.search(pat, prompt_text, re.IGNORECASE):
            return rule_id
    return None


def _warn_must_stop(ws: Path, claim_id: str | None, prompt_text: str,
                    rule: str | None) -> int:
    """#447 must-stop hook: emit stderr + hookSpecificOutput + HARD_PAUSE.

    #601: adds the third piece of the #600 WARN face shape — a unified-log
    trace (action=must_stop, already in event_taxonomy.EMIT_ACTIONS) whose
    matched_rule field says WHICH rule fired (`declared:reversible_false`
    when the v1 declared field fired with no grammar match). The trace is
    fail-open: emit failure never changes the HARD_PAUSE decision.

    Unlike scripts/ask_for_direction_gate.py which sees the orchestrator's
    PRINTED text, this hook sees the dispatch PROMPT itself — catching
    irreversible actions BEFORE the worker runs. Per
    references/contracts/agent-three-state-charter.md: must-stop events MUST HARD_PAUSE regardless
    of any other state (precedence over Type C convergence)."""
    excerpt = prompt_text[:300].replace("\n", " ")
    cid = claim_id or "(no claim)"
    rule_label = rule or "declared:reversible_false"
    print(
        f"dispatch_gate: HARD_PAUSE Type S (must-stop, rule={rule_label}) — "
        f"irreversible action detected in dispatch for {cid}. "
        f"Refusing to dispatch.",
        file=sys.stderr,
        flush=True,
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": _gate_verdict(
                f"dispatch_gate: HARD_PAUSE Type S (must-stop, #447, "
                f"rule={rule_label}). Irreversible action detected in "
                f"dispatch for {cid}. "
                f"Per references/contracts/agent-three-state-charter.md, irreversible actions "
                f"MUST be explicitly approved by the user. Refusing to "
                f"dispatch this worker. Excerpt: {excerpt!r}"
            ),
        },
    }, ensure_ascii=False), flush=True)
    _emit_trace(ws, "must_stop", claim_id,
                f"matched_rule={rule_label}; excerpt={excerpt}", exit_code=2,
                matched_rule=rule_label)
    # issue-1005 S8: the refusal stamps its OWN reason class — an
    # irreversible-action refusal is NOT a retryable dispatch failure,
    # and the reject row it lands must never increment the per-claim
    # retry counter (the feedback face excludes this class from the
    # counts; the row stays for the audit).
    _stamp_reject("must_stop",
                  f"irreversible action refused (rule={rule_label})")
    return 2


# ===================== #496 decision teeth =====================

# ③ strategy dispatch marker: `[strategy <id>]` anywhere in the prompt.
STRATEGY_MARKER_RE = re.compile(r"\[strategy\s+([A-Za-z0-9._-]+)\]")
#: issue-1004 R2b: the dispatch rows write the telemetry family
#: directly, stamped at write — the family file is the only face since
#: the issue-1004 R3 schema cutover
STRATEGY_LOG_SCHEMA = "strategy-log/1"
# issue-496 review F4: the ledger used to append unbounded (every marked
# dispatch +1 row, and a reader re-read the whole file). The family file
# is append-only (no rewrite path exists), so the bound lives on the
# READ faces — windowed to the most recent STRATEGY_LOG_MAX rows, whose
# SINGLE source is rlvr.triples (imported at the read face; no second
# semantic value).


def _reject_with_guidance(name: str, msg: str, fix: str,
                          issue: str = "496", ws: Path | None = None,
                          gate_class: str = "format") -> int:
    """#496: REJECT with guidance — the exact structure worker_budget._reject
    and _warn_must_stop already use: stderr `REJECT <name>` summary + stdout
    hookSpecificOutput.additionalContext carrying a concrete fix path.
    `issue` attributes the face to its own issue (default keeps the four
    #496-era call sites byte-identical).

    #801 Face 2 layering: the rejection CLASS decides the verdict
    (hooks/gate_policy). The default class is `format` — admission-discipline
    rejections DEMOTE to WARN + telemetry sidecar (runs/gate-rejections.jsonl,
    exit_code 0) and return rc 0: the fix path rides the tool result, so the
    orchestrator corrects in-turn instead of burning a full context re-read
    per rc=2 loop (#741 shape). Hard classes (execution_surface here) keep
    exit 2 — pass gate_class= explicitly at such sites."""
    # issue-1005 S8: the shared reject helpers are the reason face of the
    # rc=2 tail's row — stamp regardless of the class (a demoted reject
    # is bookkeeping only; the tail writes the row on rc=2 alone).
    _stamp_reject(name, msg)
    print(f"REJECT {name}: {msg}", file=sys.stderr, flush=True)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": _gate_verdict(
                f"dispatch_gate: REJECT {name} (#{issue}). {msg}\n\n"
                f"How to fix:\n{fix}"
            ),
        },
    }, ensure_ascii=False), flush=True)
    if not gate_policy.should_block(gate_class):
        # #801: demote() is the SINGLE entry — sidecar row + `gate_warn`
        # ledger row + the R2a bounded-repetition counter all ride it.
        return gate_policy.demote("dispatch_gate", gate_class, name, msg,
                                  ws=ws)
    return 2


def _gate_error_reject(ws: Path | None, gate: str, claim_id: str | None,
                       exc: BaseException, fix: str,
                       trace_id: str | None = None) -> int:
    """Owner ruling 2026-09-28: a gate that ERRORS must NOT pass the
    action. Structured, loud, durable fail-closed face for gate-error
    rejections — stderr WARN + `gate_error` trace + one durable row in
    runs/gate-rejections.jsonl (#603 contract: a REJECT must never be
    trace-only) + REJECT guidance carrying the exception class and
    message, so the blocker is diagnosable in one read. `ws=None` skips
    the trace/ledger side effects (helpers without a workspace scope
    still reject loudly)."""
    msg = f"gate error (fail-closed) - {type(exc).__name__}: {exc}"
    warn(f"gate_error:{gate}", f"{type(exc).__name__}: {exc}")
    if ws is not None:
        # literal action strings: the #880 orphan scanner cannot see
        # f-string emissions, and each face must stay registered
        if gate == "top1":
            _emit_trace(ws, "top1_gate_error", claim_id,
                        f"reason=gate_error; exc={type(exc).__name__}: {exc}",
                        trace_id=trace_id)
        elif gate == "capability":
            _emit_trace(ws, "capability_gate_error", claim_id,
                        f"reason=gate_error; exc={type(exc).__name__}: {exc}",
                        trace_id=trace_id)
    # #801 Face 2: the gate-error face is SELF-HEALTH class — a crashed
    # gate must never block the action (the 51job FATAL shape: a gate
    # crash locked the claim-register and stopped the mission). This
    # SUPERSEDES the 2026-09-28 fail-closed ruling for self-health per
    # #801; the loud WARN + the sidecar row + the gate_error traces are
    # the compensating observability.
    print(f"REJECT {gate}: {msg}", file=sys.stderr, flush=True)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": _gate_verdict(
                f"dispatch_gate: WARN {gate} (self-health demoted, #801). "
                f"{msg}\n\nThe gate crashed — proceeding WITHOUT its "
                f"verdict; fix:\n{fix}"
            ),
        },
    }, ensure_ascii=False), flush=True)
    return gate_policy.demote("dispatch_gate", "self_health", gate, msg,
                              ws=ws)


def _emit_trace(ws: Path, action: str, claim_id: str, detail: str,
                exit_code: int | None = None,
                matched_rule: str | None = None,
                trace_id: str | None = None) -> None:
    """Deviation/disproof/REJECT trace into the unified event log (kunglao_log,
    the #459 face #461 dispatch events already use — self_redirects.jsonl is
    the #447 ask-back VIOLATION counter and must stay unpolluted).
    Action words are registered in event_taxonomy.EMIT_ACTIONS; exit_code
    carries the gate's rc on REJECT faces (#459). #601: matched_rule forwards
    the additive schema field (must-stop face) — None for the legacy faces.
    #879: trace_id joins the row into its mission chain. Logging never breaks
    the gate: fail-open, stderr note only."""
    try:
        with scripts_on_path():  # #671 scoped membership
            from kunglao_log import emit
        emit(ws, "hook:dispatch_gate", action, claim=claim_id, detail=detail,
             exit=exit_code, matched_rule=matched_rule, trace_id=trace_id)
    except (ImportError, SyntaxError) as exc:  # a trace must never block dispatch
        print(f"dispatch_gate: trace emit failed ({action}: {exc!r})",
              file=sys.stderr, flush=True)


def _resolve_dispatch_trace(ws: Path, prompt_text: str) -> tuple[str | None, bool]:
    """#879: trace_id resolution at the dispatch face (the path EVERY
    kunglao dispatch passes once it survives activation + parse).

    Source order:
      1. v1 envelope `trace_id` (meta passthrough, format-valid) — the
         orchestrator-declared chain id, reused verbatim (mission-stable);
      2. otherwise the mission-stable allocator (kunglao_log.allocate_trace_id,
         state in runs/.trace-state.json) — same mission keeps ONE id.

    Returns (trace_id, allocated). Invalid declared values draw a stderr
    WARN + fresh allocation. Never raises — a trace must never block
    dispatch."""
    declared = None
    try:
        meta = load_hooks_lib().parse_dispatch_json(prompt_text or "")[3]
        if isinstance(meta, dict):
            declared = meta.get("trace_id")
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # metadata best-effort only
        declared = None
    try:
        with scripts_on_path():
            from kunglao_log import allocate_trace_id, validate_trace_id
        if isinstance(declared, str) and validate_trace_id(declared):
            return declared, False
        tid, created = allocate_trace_id(ws)
        if declared is not None:
            warn("trace_id_invalid",
                 f"trace_id {declared!r} invalid "
                 f"(want tr-<mission>-<seq>, #879); allocated {tid}")
        return tid, created
    except (ImportError, SyntaxError):  # trace must never block dispatch
        return (declared if isinstance(declared, str) else None), False


def _micro_retro_block(ws: Path, claim_id: str) -> str | None:
    """#882 micro-retro: the "前车之鉴" block for the dispatch contract —
    the K most recent settlements at the same (scene, operation), read O(1)
    from backtrack_loop's settlement index (runs/.retro-index.json; the
    register-carrier settlement face maintains it). Advisory context only —
    it never moves the ALLOW — and None when the key has no settlement
    history (zero-noise #754)."""
    try:
        with scripts_on_path():  # #671 scoped membership
            from backtrack_loop import micro_lessons_context
        return micro_lessons_context(ws, claim_id)
    except (ImportError, OSError, yaml.YAMLError, AttributeError, TypeError,
            KeyError, ValueError):  # a retro must never block dispatch
        return None


def _rollout_template_face(ws: Path, claim_id: str, prompt_text: str,
                           trace_id: str | None = None) -> int | None:
    """Card A rollout prompt templates: an envelope declaring
    `prompt_template` has its template group rendered HERE — the
    rendered segments ride additionalContext (the additive segment the
    worker actually reads). Three postures, strictly separated:

      - field absent -> None WITHOUT any side effect: the gate is
        byte-identical to the pre-Card-A behavior (the additive
        contract);
      - declared+valid -> one additionalContext block (the rendered
        group) + one prompt_template_rendered trace row (the template
        id + version recorded — the auditability ruling);
      - declared+broken (unknown ref / missing / unknown param /
        unknown slot / ref-action mismatch) -> the format-class face
        via _reject_with_guidance: loud demoted verdict naming the
        offender + durable sidecar row, NOTHING of the template
        injects. The renderer itself is fail-closed (the wall's refusal
        posture); the gate's exit decision belongs to the
        hooks/gate_policy layering authority, whose closed hard-class
        allowlist this face does not extend.
    """
    try:
        block = load_hooks_lib().dispatch_prompt_template(prompt_text)
    except (OSError, ImportError, SyntaxError):  # parse trouble: no declared block
        return None
    if block is None:
        return None
    try:
        with scripts_on_path():  # scoped membership, the chain-family cutover
            from rlvr import prompt_templates as _pt
        rendered = _pt.render_declared(block)
        text = rendered.block()
    except ValueError as exc:  # TemplateRenderError / ActionParamError —
        # the envelope's declared contract failed at the wall
        return _reject_with_guidance(
            "prompt_template",
            f"declared rollout prompt template failed to render - "
            f"{type(exc).__name__}: {exc}",
            "fix the envelope's prompt_template block (action/params/"
            "template_ref must satisfy rlvr.action_params and the "
            "rlvr/templates/<kind>.yaml artifact) — or drop the field "
            "to dispatch without a template; the dispatch will NOT "
            "carry the declared template segments.",
            issue="rollout-templates-a", ws=ws)
    except (ImportError, SyntaxError, OSError, yaml.YAMLError) as exc:
        # machinery, not contract
        return _gate_error_reject(
            ws, "prompt_template", claim_id, exc,
            "repair the rlvr.prompt_templates face wiring "
            "(scripts_on_path import) so the declared template can "
            "render.", trace_id=trace_id)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": text,
        }
    }, ensure_ascii=False), flush=True)
    _emit_trace(ws, "prompt_template_rendered", claim_id,
                f"template={rendered.template_ref} "
                f"version={rendered.version} "
                f"segments={len(rendered.segments)}",
                trace_id=trace_id)
    return None


def _top1_enforcement(ws: Path, claim_id: str, prompt_text: str,
                      trace_id: str | None = None) -> int | None:
    """① #496: top-1 enforcement — exact copy of the #310 agenttype-deviation
    pattern with the ranking source swapped for worker_budget.check_priority
    (which ranks by priority_ratio, the #499/#107 Thompson authority — reusing
    it keeps this hook and worker_budget's devreason audit on ONE ranking,
    never two).

    deviated (rank >= 2) + no `agent-reasoning:` prefix -> REJECT (exit 2);
    with the prefix -> pass + stderr `TOP1 (deviation recorded)` +
    priority_deviation trace. rank-None on a healthy audit -> no REJECT.
    Scorer/audit ERRORS -> REJECT (fail-closed, owner ruling 2026-09-28:
    a gate that cannot see must not wave the dispatch through; the
    failure-blocked slice keeps its own #495 injection path)."""
    try:
        with on_path(SKILL_DIR / "hooks"):  # #671 scoped membership
            from worker_budget import check_priority
    except (ImportError, SyntaxError) as exc:  # FAIL_CLOSED (owner ruling 2026-09-28)
        # was #569 AUDIT fail-open-with-trace; flipped fail-closed.
        return _gate_error_reject(
            ws, "top1", claim_id, exc,
            "repair the worker_budget.check_priority wiring (hooks lib) "
            "so the ranking gate can see.", trace_id=trace_id)
    try:
        _ok, msg, deviated = check_priority(
            ws / "claim-register.yaml", ws / "claim_deps.yaml",
            claim_id, ws)
    except (OSError, yaml.YAMLError, AttributeError, ValueError, TypeError,
            KeyError, RuntimeError) as exc:  # FAIL_CLOSED (owner ruling 2026-09-28)
        # was #569 AUDIT fail-open-with-trace; flipped fail-closed.
        return _gate_error_reject(
            ws, "top1", claim_id, exc,
            "repair the priority audit (claim-register/claim-deps/"
            "task_spec readers) so the ranking gate can see.",
            trace_id=trace_id)
    if not deviated:
        if msg:
            print(f"PRIORITY: {msg}", file=sys.stderr, flush=True)
        return None
    if "agent-reasoning:" in (prompt_text or "").lower():
        print(f"TOP1 (deviation recorded): {msg}", file=sys.stderr, flush=True)
        _emit_trace(ws, "priority_deviation", claim_id, msg, trace_id=trace_id)
        return None
    # #459: the REJECT face reaches the unified log too (the excused side
    # already traces; a blocked deviation is the event the post-mortem needs)
    _emit_trace(ws, "top1_reject", claim_id, msg,
                exit_code=0,  # #801: format-class demotion — actual rc
                trace_id=trace_id)
    # #603: a REJECT must be DURABLE, not trace-only. Pre-#603 this face
    # emitted a stderr/stdout trace and nothing else — an orchestrator
    # looping on the same deviation accumulated rejections silently. One
    # side effect, fail-open (bookkeeping must never turn a REJECT into a
    # silent pass; a broken append degrades to a stderr note only):
    #   one row appended to runs/gate-rejections.jsonl — the durable
    #   rejection ledger (append-only JSONL, same shape discipline as
    #   scripts/gate_telemetry.py), consumed by scripts/kunglao_resume.py.
    # ADJUDICATION (v0.1.3): this is the ONLY side effect. REJECT is a
    # PRE-DISPATCH event — worker attribution here is structurally
    # unreliable (the time-fallback key never accumulates; agent-name
    # attribution would trip the #604 MAX_RETRIES breaker on the worker's
    # next COMPLIANT dispatch). runs/.retry-counter.yaml belongs to the
    # orchestrator's silent-failure counting (#604) and must NOT be wired
    # into the REJECT path — semantic contamination.
    try:
        row = {
            "ts": datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
                    .replace("+00:00", "Z"),
            "gate": "top1",
            "claim": claim_id,
            "msg": msg,
            # #801: format-class demotion — the face still rejects (loud
            # REJECT + guidance), the actual call exit is 0.
            "exit_code": 0,
        }
        ledger = ws / GATE_REJECTIONS_LOG
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"dispatch_gate: gate-rejections append failed ({exc!r})",
              file=sys.stderr, flush=True)
    return _reject_with_guidance(
        "top1", msg,
        "add `agent-reasoning: <why this claim instead of the ranked #1>` "
        "to the dispatch prompt (the deviation must be recorded, not "
        "silently skipped — same discipline as the #310 agenttype gate), "
        "or dispatch the top-ranked claim.")


def _mcp_prefix_gate(prompt_text: str) -> int | None:
    """#567 SECURITY: MCP tool prefix enforcement.

    Rejects dispatch payloads declaring any tool whose name carries a
    forbidden MCP prefix (mcp__unknown__*, mcp__external__*). The helper
    is the single source in hooks/lib_kunglao.py:check_mcp_prefix —
    mirrors the HOST_FORBIDDEN_TOOLS posture in worker_budget.py. None
    (pass-through) when the dispatch declares no tools or only sanctioned
    ones. Returns rc=2 with REJECT guidance on the first offender."""
    try:
        _libk = load_hooks_lib()
        check_mcp_prefix = _libk.check_mcp_prefix
        _shared_parse = _libk.parse_dispatch
    except (OSError, ImportError, SyntaxError) as exc:  # FAIL_CLOSED (owner ruling 2026-09-28)
        return _gate_error_reject(
            None, "mcp_prefix", None, exc,
            "repair the lib_kunglao.check_mcp_prefix wiring so the "
            "security gate can see.")
    try:
        tier, tools, _claim_id = _shared_parse(prompt_text or "")
    except (ValueError, TypeError) as exc:  # FAIL_CLOSED (owner ruling 2026-09-28)
        # an unparseable payload is a gate that cannot see — reject, not
        # silently open
        return _gate_error_reject(
            None, "mcp_prefix", None, exc,
            "the dispatch payload could not be parsed for tool "
            "declaration; fix the payload or the parse_dispatch wiring.")
    if not tools:
        return None
    for tool in tools:
        allowed, reason = check_mcp_prefix(tool)
        if not allowed:
            return _reject_with_guidance(
                "mcp_prefix", reason,
                "use only mcp__kunglao__* MCP tools in this workspace — "
                "add new MCP namespaces to lib_kunglao.MCP_FORBIDDEN_PREFIXES "
                "intentionally, never bypass via unknown prefixes.",
                gate_class="execution_surface")
    return None


def _emit_capability_dormant(ws: Path, claim_id: str) -> None:
    """#600: the capability-card tooth (②(a)) arms from the OPTIONAL
    `obstacle_for` field (#497/#495 trajectory-1 promotion writes it).
    When NO claim in the register carries it, capability_switch_violation()
    returns None for every dispatch — the whole #496 capability-switch
    enforcement is a silent no-op (same class as #594/#596: an
    operator-absent field makes a gate mute). The fix is observability,
    NOT a required field (that would break every greenfield workspace):
    emit a ONE-TIME capability_dormant WARN — stderr + additionalContext
    + unified-log trace, the same shape as the #772 redo_leak_warn face
    — so the operator sees the arming state and how to arm it
    (obstacle_for is the arming field; #495 promotion writes it).

    Fail-open: an unreadable register guesses nothing; an empty register
    (no claims) has no enforcement expectation and stays silent; a failed
    sentinel write only degrades to a repeated WARN on a later dispatch.
    """
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
        claims = reg.get("claims") or []
    except (OSError, yaml.YAMLError, AttributeError):  # unreadable register -> guess nothing
        return
    if not claims or any(
            isinstance(c, dict) and c.get("obstacle_for")
            for c in claims):
        return
    if (ws / DORMANT_SENTINEL).exists():
        return
    warn(
        "capability_dormant",
        f"capability-dormant (#600) — no claim in "
        f"claim-register.yaml carries `obstacle_for`, so the #496 "
        f"capability-switch tooth (②(a)) is a silent no-op. Capability "
        f"cards arm from the obstacle_for parent edge; promote obstacle "
        f"claims (#495 failure-analysis promotion) to arm the gate.",
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": (
                "dispatch_gate: WARN capability-dormant (#600). The #496 "
                "capability-switch gate is DORMANT: no claim in "
                "claim-register.yaml carries `obstacle_for` (the arming "
                "field). Capability cards only constrain tool choice via "
                "the obstacle_for parent edge; promote obstacle claims "
                "(#495 failure-analysis promotion) to arm the gate."
            ),
        },
    }, ensure_ascii=False), flush=True)
    _emit_trace(ws, "capability_dormant", claim_id,
                f"reason=no_obstacle_for; claims={len(claims)}; #496 "
                f"capability-switch tooth is dormant (arming field "
                f"obstacle_for absent)")
    try:
        sentinel = ws / DORMANT_SENTINEL
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text(
            datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
            .replace("+00:00", "Z")
            + " #600 capability_dormant WARN emitted once\n",
            encoding="utf-8")
    except OSError as exc:
        print(f"dispatch_gate: dormant sentinel write failed ({exc!r})",
              file=sys.stderr, flush=True)


def _capability_guard(ws: Path, claim_id: str, prompt_text: str,
                      trace_id: str | None = None) -> int | None:
    """②(a) #496: capability card — a validated capability in hand (the
    #495 artifact, read via priority_ratio.EvidenceView) constrains tool
    choice. Switching to a disjoint declared tool family REJECTs unless the
    prompt shows the disproof (`capability-disproof: <family>`); an excused
    switch passes and leaves a capability_switch trace. The card scope is
    the target claim PLUS its obstacle_for parent — the trajectory-1 pivot
    onto the promoted obstacle claim stays covered. Scorer/card ERRORS ->
    REJECT (fail-closed, owner ruling 2026-09-28); an unreadable register
    only narrows the card scope to the claim (best-effort scope, kept).

    #600: arming observability — the tooth above is conditional on the
    OPTIONAL obstacle_for field; with none anywhere in the register it
    silently no-ops. The guard entrance emits the ONE-TIME dormant
    WARN (sentinel runs/.capability-dormant-warned) BEFORE any check
    so the arming state is visible even on the fail-open faces.
    """
    _emit_capability_dormant(ws, claim_id)
    try:
        with scripts_on_path():  # #671 scoped membership
            import priority_ratio as pr
    except (ImportError, SyntaxError) as exc:  # FAIL_CLOSED (owner ruling 2026-09-28)
        return _gate_error_reject(
            ws, "capability", claim_id, exc,
            "repair the priority_ratio wiring so the capability gate can "
            "see.", trace_id=trace_id)
    tools: list[str] = []
    try:
        tools = load_hooks_lib().parse_dispatch(prompt_text or "")[1]
    except (OSError, ImportError, SyntaxError, ValueError, TypeError) as exc:
        # FAIL_CLOSED (owner ruling 2026-09-28)
        # the gate cannot see the declared tool families — reject, not
        # silently open
        return _gate_error_reject(
            ws, "capability", claim_id, exc,
            "the dispatch payload could not be parsed for tool "
            "declaration; fix the payload or the parse_dispatch wiring.",
            trace_id=trace_id)
    claim_ids = {claim_id}
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
        target = next((c for c in (reg.get("claims") or [])
                       if c.get("id") == claim_id), None)
        parent = (target or {}).get("obstacle_for")
        if parent:
            claim_ids.add(str(parent))
    except (OSError, yaml.YAMLError, AttributeError) as exc:
        # register unreadable -> card scope is the claim
        warn("_capability_guard", f"{type(exc).__name__}: {exc}")
    try:
        evidence = pr.EvidenceView.from_workspace(ws)
    except (OSError, yaml.YAMLError, ValueError, TypeError, KeyError) as exc:
        # FAIL_CLOSED (owner ruling 2026-09-28)
        return _gate_error_reject(
            ws, "capability", claim_id, exc,
            "repair the capability-card artifact scan "
            "(priority_ratio.EvidenceView) so the gate can see.",
            trace_id=trace_id)
    v = pr.capability_switch_violation(claim_ids, tools, prompt_text, evidence)
    if v is None:
        # trace the EXCUSED switch: a disproof marker naming a validated
        # family the dispatch moved away from (cold path, recomputed here so
        # the pure judgment stays single-purpose)
        if "capability-disproof:" in (prompt_text or "").lower():
            cap_fams: set[str] = set()
            for cid, cap in evidence.validated_capabilities:
                if cid in claim_ids:
                    cap_fams |= pr.tool_families_from_text(cap)
            disp_fams = pr.tool_families_from_tools(tools)
            if cap_fams and disp_fams and not (cap_fams & disp_fams):
                print(f"CAPABILITY (disproof recorded): {claim_id} switching "
                      f"from validated {sorted(cap_fams)} to "
                      f"{sorted(disp_fams)}", file=sys.stderr, flush=True)
                _emit_trace(ws, "capability_switch", claim_id,
                            f"disproof shown; validated={sorted(cap_fams)} "
                            f"dispatch={sorted(disp_fams)}",
                            trace_id=trace_id)
        return None
    # #459: the capability REJECT face reaches the unified log (trajectory-1
    # pivots must be visible in the event stream, not stderr-only)
    _emit_trace(ws, "capability_reject", claim_id,
                f"validated={v['validated_families']} "
                f"dispatch={v['dispatch_families']}",
                exit_code=0,  # #801: format-class demotion — actual rc
                trace_id=trace_id)
    return _reject_with_guidance(
        "capability",
        f"{claim_id} has a validated capability in hand "
        f"({v['capability'][:120]}) but the dispatch declares a different "
        f"tool family {v['dispatch_families']} (validated: "
        f"{v['validated_families']})",
        "show the disproof first — add `capability-disproof: <family> "
        "(why the validated tool family failed)` to the dispatch prompt "
        "(the #495 analysis already carries the obstacle evidence; the "
        "marker is you SHOWING the card, trajectory-1: switching off "
        "validated frida requires the frida failure) — or keep dispatching "
        "the validated family.")


# ===================== #237 D2: verifier pass-through =====================

# #237 H1: the verifier marker set + the predicate are single-sourced in
# lib_kunglao (VERIFIER_REMEDIATION_AGENTS / is_verifier_remediation_dispatch)
# — worker_budget's pre_check drift gate rides the SAME dispatch (both hooks
# sit on PreToolUse:Agent), and it must reach the identical verdict or the
# honest remediation path deadlocks at the second hook.
def _is_verifier_remediation_dispatch(ws: Path, claim_id: str,
                                      payload: dict,
                                      prompt_text: str) -> bool:
    """#237 D2: True when the dispatch targets a verifier-class agent for a
    PROVEN claim. Delegates to the lib single source shared with
    worker_budget's pre_check drift gate; lib outage -> False (fail-closed
    to the legacy gate behavior — an unavailable resolver must not NEWLY
    open the drift gate)."""
    try:
        return load_hooks_lib().is_verifier_remediation_dispatch(
            ws, claim_id, payload, prompt_text)
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # degraded copy: legacy gate applies
        return False


def _plan_drift_auto(ws: Path, claim_id: str, prompt_text: str,
                     trace_id: str | None = None) -> int | None:
    """#602: plan-drift auto-integration wire-up for L621 dispatch path entry.

    Shells out to scripts/plan_drift_detector.py --auto and translates its
    exit code into a dispatch-gate response:
      - exit 2 (drift-severe, 1+ non-WARN drift)     -> return 2 (BLOCKED)
      - exit 3 (WARN-only, STALE_PLAN_ON_NEW_EVIDENCE) -> return 3 (SATURATED)
      - exit 0 (no drift)                            -> return None (fall through)
      - any OTHER rc (crash / unknown drift)         -> crash face (#102):
          return None (fail-open) BUT observed — stderr note + a
          plan_drift_crashed trace row carrying the rc and the detector's
          last stderr line. Under --auto the only contracted bytes are the
          contracts.PLAN_DRIFT_AUTO_RCS trio; pre-#102 anything else fell
          through SILENTLY (dispatch proceeded, traceback discarded, zero
          telemetry).

    NON-FATAL by design: a false-positive is acceptable — the operator
    can re-dispatch. This is a PreToolUse safety net, NOT a hard gate;
    the BLOCKED escalation only fires on REAL drift-severe events
    (non-WARN classes: ORPHAN_CLAIM / STALE_PLAN_ENTRY / MISSING_DEP_LINK /
    UNANSWERED_QUESTION / STALE_NEXT_STEP / UNVERIFIED_EVIDENCE).

    The 5-second timeout mirrors the dispatch-gate hook posture (a hung
    child process must NOT stall the orchestrator); on timeout we fail-open
    (None) so an environment where plan_drift_detector is slow doesn't
    break dispatch.
    """
    import subprocess as _sp
    script = SKILL_DIR / "scripts" / "plan_drift_detector.py"
    if not script.exists():
        return None
    try:
        with scripts_on_path():  # #671 scoped membership
            from contracts import PLAN_DRIFT_AUTO_RCS
    except (ImportError, SyntaxError):  # registry unavailable: degraded copy
        # of the documented trio (hook crash-safety, NOT a second authority;
        # contracts.py owns the value — #102).
        PLAN_DRIFT_AUTO_RCS = frozenset({0, 2, 3})  # noqa: F841 — fallback binding
    try:
        proc = _sp.run(
            [sys.executable, str(script), str(ws), "--auto"],
            capture_output=True, text=True, timeout=5,
        )
    except (_sp.TimeoutExpired, FileNotFoundError, OSError):
        # NON-FATAL: timeout / spawn failure / missing interpreter -> open
        return None
    except ValueError:  # undecodable child output (text=True) -> open
        return None
    rc = proc.returncode
    if rc == 2:
        # drift-severe -> BLOCKED. Print so the operator tail can see it.
        try:
            tail = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
        except IndexError:
            tail = ""
        # issue-1005 S8: the plan-first family stamps the reason face the
        # rc=2 tail's row carries (this sink exits 2 without the shared
        # reject helpers).
        _stamp_reject("plan_drift", tail or "plan-drift drift-severe")
        print(f"dispatch_gate: plan-drift auto BLOCKED ({claim_id}): {tail}",
              file=sys.stderr, flush=True)
        return 2
    if rc == 3:
        # drift-warning -> SATURATED. Visible but not REJECT.
        warn("plan_drift_saturated",
             f"plan-drift auto SATURATED ({claim_id}): "
             "WARN-only, observe-first")
        return 3
    if rc == 0:
        # no drift -> fall through
        return None
    # #102 crash face: rc outside contracts.PLAN_DRIFT_AUTO_RCS (rc=1 = an
    # unhandled exception inside the detector, e.g. a malformed
    # claim-register.yaml). Fail-open stays (NON-FATAL posture), but the
    # degradation is OBSERVABLE on both channels — stderr for the operator
    # tail, plan_drift_crashed trace row (exit=rc + stderr tail) for the
    # post-mortem. Never a silent fall-through again.
    err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines()
                 if ln.strip()]
    err_tail = err_lines[-1] if err_lines else ""
    print(f"dispatch_gate: plan-drift auto CRASHED (rc={rc}) ({claim_id}): "
          f"detector degraded, dispatch proceeding (fail-open). "
          f"last stderr: {err_tail[:200]}",
          file=sys.stderr, flush=True)
    _emit_trace(ws, "plan_drift_crashed", claim_id,
                f"reason=plan_drift_crash; rc={rc}; "
                f"stderr_tail={err_tail[:200]}",
                exit_code=rc, trace_id=trace_id)
    return None


def _write_plan_receipt(ws: Path, claim_id: str | None) -> None:
    """#773 W3 — plan() consumes live: the policy's admission receipt
    lands at the dispatch ALLOW tail (runs/plan-receipts.jsonl, schema
    plan-receipt/1); the liveness fingerprint rl-admission-consumed
    reads it. Fail-open: a planner hiccup never blocks dispatch."""
    if not claim_id:
        return
    try:
        with scripts_on_path():  # #671 scoped membership
            from rlvr import l1_planner as _l1p
        # dispatch_cost: the tier-1 floor price (the gate has no envelope
        # tier here — the caller's cost model refines when the envelope
        # carries one; the receipt's SHAPE is the contract, #773 W3).
        receipt = _l1p.plan_for_claim(ws, claim_id, dispatch_cost=1.0)
        path = ws / "runs" / "plan-receipts.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        # #769: the candidate projection rides the row (additive — the
        # consumers' admitted/chosen keys are untouched): per candidate
        # key the sampled shape the policy-state projection and the
        # statusline render. Numbers only — the hash-only ledger
        # boundary posture inherits verbatim.
        candidates = {
            key: {k: doc.get(k)
                  for k in ("action_kind", "cost", "ratio", "theta",
                            "alpha", "beta")}
            for key, doc in (receipt.get("candidates") or {}).items()
            if isinstance(doc, dict)}
        row = {"schema": "plan-receipt/1",
               "ts": datetime.now(tz=timezone.utc).isoformat(
                   timespec="seconds").replace("+00:00", "Z"),
               "claim": claim_id,
               "state_signature": receipt.get("state_signature"),
               "admitted": receipt.get("admitted") or [],
               "chosen": (receipt.get("chosen") or {}).get("key"),
               "candidates": candidates}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError) as exc:  # never blocks dispatch
        print(f"dispatch_gate: plan-receipt write failed ({exc!r})",
              file=sys.stderr, flush=True)


def _log_strategy_dispatch(ws: Path, claim_id: str, prompt_text: str) -> None:
    """③ #496: append the strategy dispatch row on the PASS path — the only
    writer the strategy-novelty interface needs. attempts_at_snapshot is the
    claim's current promotion_attempts, so a later #495 analysis with a
    higher covers_attempt counts as a same-strategy failure. Since
    issue-1004 R2b the row lands in the consolidated telemetry family
    file (runs/telemetry.jsonl, ``strategy-log/1`` stamp at write); the
    legacy rel stays readable through the compat window. Fail-open.

    local-fix (owner review 2026-10-10): the marker was an OPT-IN gate with
    no emitting side — the orchestrator was never told to carry
    `[strategy <id>]`, so the log stayed empty, round-strategy's compose had
    no input, and the strand cycled in degraded mode. Now a markerless pass
    lands a `strategy: "default", declared: false` row (honest: no strategy
    was declared) — the row the #120 read path and the compose face need. A
    marker keeps its richer row.

    Cross-face note (issue-1005 S5): the SAME ALLOW tail also appends the
    strategic-action declaration row (`_log_strategic_declaration`), which
    parses the same `[strategy <id>]` marker but classifies it as a ROUTE
    face: `declared: true` ONLY for a closed-set route word (FIGHT /
    BYPASS / INVEST). Any other strategy id — including the compose face's
    "default" — is `declared: true` HERE and `declared: false, route: null`
    THERE, DELIBERATELY: the strategy-log answers "was a novelty strategy
    named?", the declaration row "was a strategic route chosen?". A
    cross-log join must key on (claim, dispatch ts) and read this
    difference first; neither face's recorded value may be "fixed"."""
    m = STRATEGY_MARKER_RE.search(prompt_text or "")
    declared = m is not None
    strategy = m.group(1) if m else "default"
    snapshot = 0
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
        target = next((c for c in (reg.get("claims") or [])
                       if c.get("id") == claim_id), None)
        snapshot = int((target or {}).get("promotion_attempts") or 0)
    except (OSError, yaml.YAMLError, AttributeError, ValueError, TypeError):
        # unreadable register: snapshot 0, row kept
        snapshot = 0
    row = {
        "schema": STRATEGY_LOG_SCHEMA,
        "ts": datetime.now(tz=timezone.utc).isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
        "event": "dispatch",
        "strategy": strategy,
        "declared": declared,
        "claim": claim_id,
        "attempts_at_snapshot": snapshot,
    }
    try:
        with scripts_on_path():  # scoped membership
            from rlvr import consolidated_ledger as _cl
        # the consolidated append: flock-guarded, stamped, append-only —
        # the read faces window to the most recent STRATEGY_LOG_MAX rows
        # (single source rlvr.triples; see the constant block above)
        _cl.append(ws, "telemetry", row)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError) as exc:
        # print-on-error, never blocks
        print(f"dispatch_gate: strategy-log write failed ({exc!r})",
              file=sys.stderr, flush=True)


def _log_strategic_declaration(ws: Path, claim_id: str, prompt_text: str,
                               trace_id: str | None) -> None:
    """issue-1005 S5: append the dispatch's strategic-route declaration
    row (`strategic-action/1` in the unified experience ledger, via
    rlvr.strategic_action) at the same ALLOW tail the strategy-log row
    uses. The route face parses the SAME `[strategy <id>]` marker: a
    marker naming one of the closed route words (FIGHT/BYPASS/INVEST)
    declares the route; a markerless pass (or a marker naming a strategy
    id, not a route word) lands the honest gap row (`declared: false` /
    `route: null`) — a silent default must never be the norm, and the
    settle side maps the absence toward SURRENDER per the disposition
    algebra. The behavior propensity is the route's PRIOR share
    (Laplace-smoothed, recent window) computed before this dispatch's own
    row appends (a choice never raises its own propensity). Repeated
    dispatches APPEND (history; the last row is the live face). Fail-open:
    print-on-error, never raise into the gate (the strategy-log write
    posture).

    Cross-face note: this row and the strategy-log row come from the SAME
    `[strategy <id>]` marker but classify it independently — the
    strategy-log face answers "was a novelty strategy named?" (declared:
    true for ANY marker, raw token kept), this face answers "was a
    strategic route chosen?" (declared: true ONLY for a closed-set route
    word; a strategy id like "default" lands the honest gap). A
    `[strategy default]` dispatch therefore legitimately produces
    {declared: true} in the strategy-log and {declared: false, route:
    null} in the declaration row — a DELIBERATE semantic difference, not
    a contradiction to repair. A cross-log join must key on (claim,
    dispatch ts) and read this note first; neither face's recorded value
    may be changed to match the other."""
    try:
        with scripts_on_path():  # scoped membership
            from harness_common import utc_now_z
            from rlvr import strategic_action as _sa
        m = STRATEGY_MARKER_RE.search(prompt_text or "")
        token = m.group(1) if m else ""
        route = token.strip().upper()
        if route not in _sa.STRATEGIC_ACTIONS:
            route = None
        propensity = _sa.route_propensity(ws, route)
        row = _sa.build_declaration_row(
            claim=claim_id, route=route, propensity=propensity,
            declared=route is not None, trace_id=trace_id, ts=utc_now_z())
        _sa.append_declaration(ws, row)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError) as exc:  # never blocks dispatch
        print(f"dispatch_gate: strategic-action write failed ({exc!r})",
              file=sys.stderr, flush=True)


# ===================== the dispatch-reject feedback seam =====================

# issue-1005 S8: the reason face of THIS process's single reject
# decision. The hook process handles exactly ONE dispatch payload, the
# stamping sinks fire at the reject decision, and the rc=2 tail reads
# the face exactly once in the same process — so the last stamp IS
# this dispatch's reject, and a stale reason can never ride a later
# verdict (there are no later verdicts in a one-payload process).
_LAST_REJECT: dict = {}


def _stamp_reject(name: str, msg: str) -> None:
    """Record the reject face identity (gate name + short message) for
    the tail's row write. Bookkeeping only — never a verdict."""
    _LAST_REJECT.clear()
    _LAST_REJECT["name"] = str(name or "gate_reject").strip() or "gate_reject"
    _LAST_REJECT["msg"] = str(msg or "")[:300]


def _log_dispatch_reject(ws: Path, claim_id: str) -> None:
    """issue-1005 S8: append the dispatch-reject row
    (`dispatch-reject/1` in the unified experience ledger, via
    rlvr.dispatch_reject) at THE reject tail — main()'s rc=2 face, the
    one point every hard reject of this gate exits through. The row
    mirrors the house transition-row vocabulary (claim_ref/dispatch_id,
    action_type=dispatch, o.status=rejected with the gate reason in
    o.class, identity ts) so the decision machine's feedback face
    (convergence_check via rlvr.dispatch_reject.feedback_face) can stop
    re-emitting a verdict whose dispatch the gate keeps refusing. The
    reason face comes from the stamped sink identity (an un-stamped
    structural face degrades to the named default — the row still lands,
    never silent). Fail-open: print-on-error, never raise into the gate
    (the strategic-declaration write posture)."""
    try:
        with scripts_on_path():  # scoped membership
            from harness_common import utc_now_z
            from rlvr import dispatch_reject as _dr
        row = _dr.build_reject_row(
            claim=claim_id,
            reason=_LAST_REJECT.get("name") or "gate_reject",
            detail=_LAST_REJECT.get("msg") or None,
            trace_id=_ATTEMPT.get("trace"),
            ts=utc_now_z())
        _dr.append_reject(ws, row)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError) as exc:  # never blocks the reject
        print(f"dispatch_gate: dispatch-reject write failed ({exc!r})",
              file=sys.stderr, flush=True)
    # the per-tick audit join needs the skip EVENT at the moment it
    # happens: the same reject, one dispatch_skipped row in the unified
    # ledger (claim-scoped, gate name in matched_rule). Nested cage AFTER
    # the durable row: a broken ledger module must never abort the
    # dispatch-reject row above.
    try:
        with scripts_on_path():  # scoped membership
            from kunglao_log import emit as _emit_skip
        _emit_skip(ws, "hook:dispatch_gate", action="dispatch_skipped",
                   claim=str(claim_id or "") or None,
                   matched_rule=_LAST_REJECT.get("name") or None,
                   detail=str(_LAST_REJECT.get("msg") or "")[:300])
    except (ImportError, SyntaxError) as exc:  # the skip row never gates
        print(f"dispatch_gate: dispatch_skipped emit failed ({exc!r})",
              file=sys.stderr, flush=True)
    # the scheduler-events producer seam: the SAME fact, one append into
    # the wake stream (derived from the data already in hand; the stream
    # is a wake channel — the ledger row above stays the durable truth).
    # NESTED cage, AFTER the durable row: a broken/incomplete deploy of
    # the stream module must never abort the ledger write above, and a
    # stream failure must never read as a dispatch-reject write failure.
    # the scheduler-events stream seam is retired with the stream (the
    # durable ledger row above stays the wake truth)


# ===================== #105 dispatch intent record =====================

# THE roi-intents producer (audit A8): #49 shipped record_intent with zero
# production callers, so runs/roi-intents.jsonl stayed empty and the value
# spine (outcome_capture -> settle_intent -> case_bank) never received data.
# The dispatch ALLOW tail is the one face every real dispatch passes, so the
# intent row is recorded THERE — after the #496 teeth, before the worker
# starts.
#
# Declaration faces parsed from the dispatch prompt (#97 owns the prompt
# FIELD contract; this issue only lands the writer):
#   v1 structured — kunglao_dispatch meta keys uncertainty / preconditions /
#                   expected_artifact
#   prose         — `uncertainty:` / `preconditions:` / `expected_artifact:`
#                   markers, case-insensitive, first match wins
#
# Schema mapping onto the frozen #49 record_intent contract:
#   declared uncertainty -> uncertainty  (the ruling-3 "WHICH uncertainty")
#   preconditions        -> context_tags (ruling 1's context dimension:
#                           value = method x context x outcome; the
#                           applicability preconditions ARE that context)
#   dispatched agent     -> method       (the executed-method identity)
#
# Fail-open: a missing declaration, a declaration-parse failure or a
# record-write failure NEVER blocks the dispatch — the face degrades to an
# `intent_unparsed` event (kunglao_log, registered word) and rc stays 0.
_INTENT_UNCERTAINTY_RE = re.compile(r"\buncertainty:\s*([^\n]+)",
                                    re.IGNORECASE)
_INTENT_PRECONDITIONS_RE = re.compile(r"\bpreconditions?:\s*([^\n]+)",
                                      re.IGNORECASE)
_INTENT_ARTIFACT_RE = re.compile(r"\bexpected[-_]artifact:\s*([^\n]+)",
                                 re.IGNORECASE)


def _intent_precondition_list(value) -> list[str]:
    """Normalize a preconditions declaration to a clean tag list."""
    if value is None:
        return []
    if isinstance(value, str):
        parts = re.split(r"[,;]", value)
    elif isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        parts = [str(value)]
    return [p.strip() for p in parts if p.strip()]


def _parse_intent_declaration(prompt_text: str) -> dict:
    """(uncertainty, preconditions, expected_artifact) from the dispatch
    prompt — v1 JSON meta first, prose markers second. Absent fields
    degrade to "" / []; a structurally broken meta raises (the caller
    catches and emits intent_unparsed)."""
    text = prompt_text or ""
    meta: dict = {}
    try:
        parsed = load_hooks_lib().parse_dispatch_json(text)
        if isinstance(parsed[3], dict):
            meta = parsed[3]
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # structured face best-effort
        meta = {}

    def _declared(key: str, pattern: re.Pattern) -> str:
        v = meta.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
        m = pattern.search(text)
        return m.group(1).strip() if m else ""

    def _declared_tags(key: str, pattern: re.Pattern) -> list[str]:
        v = meta.get(key)
        if isinstance(v, (str, list, tuple)):
            tags = _intent_precondition_list(v)
            if tags:
                return tags
        return _intent_precondition_list(
            m.group(1) if (m := pattern.search(text)) else None)

    return {
        "uncertainty": _declared("uncertainty", _INTENT_UNCERTAINTY_RE),
        "preconditions": _declared_tags("preconditions",
                                        _INTENT_PRECONDITIONS_RE),
        "expected_artifact": _declared("expected_artifact",
                                       _INTENT_ARTIFACT_RE),
    }


def _record_dispatch_intent(ws: Path, claim_id: str, prompt_text: str,
                            payload: dict) -> None:
    """#105: record the dispatch intent row (runs/roi-intents.jsonl) via
    roi_settlement.record_intent — the producer #50's settlement and the
    #97 case history both read. Called on the #496-teeth-pass tail only:
    a REJECTed/blocked dispatch never declares an intent it did not start.
    Fail-open by contract (see block comment above): every failure face
    emits `intent_unparsed` and returns — never blocks the dispatch."""
    try:
        decl = _parse_intent_declaration(prompt_text)
        with scripts_on_path():  # #671 scoped membership
            import roi_settlement
        res = roi_settlement.record_intent(
            ws, claim_id,
            method=_resolve_dispatch_agent(payload, prompt_text)
            or "dispatch",
            context_tags=decl["preconditions"],
            # #626 local-fix CORRECTION (owner CI 2026-10-10): never
            # backfill a missing declaration with a placeholder text — a
            # fabricated uncertainty switches the ruling-3 gate OFF and
            # the missing-intent census (oracle_cadence) goes blind. An
            # undeclared dispatch stays undeclared: the gate declines,
            # intent_unparsed lands as the durable signal, and the
            # strategy-log row (declared: false) is the compose face's
            # honest input.
            uncertainty=decl["uncertainty"],
            expected_artifact=decl["expected_artifact"])
        if not res.get("ok"):
            # Ruling-3 gate declined (MISSING_UNCERTAINTY): the dispatch
            # proceeds unbanked — the event IS the durable signal.
            _emit_trace(ws, "intent_unparsed", claim_id,
                        f"reason={res.get('reason')} (no named uncertainty "
                        f"in dispatch prompt)")
    except (ImportError, SyntaxError, OSError, ValueError, TypeError) as exc:
        # an intent must never block dispatch
        _emit_trace(ws, "intent_unparsed", claim_id,
                    f"intent parse/record failed ({exc!r})")


# #567 SECURITY: MCP tool prefix enforcement.
DISPATCH_MCP_DOC = "mcp__unknown__*, mcp__external__*"  # doc anchor only

# The rack-curation face — tool selection belongs to the chain, not the
# gate: a declared tools= rack is accepted as-is, the worker self-restricts
# to its frontmatter rack, and names the harness cannot grant are simply
# not granted. The one surviving output is the §1c write-capable-tool
# floor, demoted to a WARN: an explicitly declared partial rack with no
# Write/Edit cannot fulfil the worker file contract (facts/Fxxx.md +
# worker-status) — observation only, no verdict, no orchestrator fix-prose.
# The face is STRUCTURAL like the MCP-prefix gate: it fires before the
# activation check (an observation about the rack is not a session-level
# concern).
#
# Agent identity source order: payload.tool_input.subagent_type ->
# payload.tool_input.name (worker_budget_sinks reads .name today) -> v1 JSON
# meta.agent. No identity / unknown agents/<name>.md -> the face skips
# (legacy v0 text-only payloads never carry an agent name).

_FRONTMATTER_RE_760 = re.compile(r"\A---\s*\n(.*?)\n---", re.DOTALL)
WRITE_CAPABLE_TOOLS = ("write", "edit")


def _agent_frontmatter(agent_name: str | None) -> dict | None:
    """agents/<name>.md frontmatter -> dict (None if unknown/unparseable).

    Local twin of route_capability._parse_frontmatter: hooks must not depend
    on scripts/ private API (#671 boundary); yaml is already imported here.

    #355: a plugin-qualified dispatch id ("kunglao-agent:ghidra-light")
    resolves to its BARE segment — the same convention _waiting_target_id
    already uses for the wait ledger ("a plugin-qualified dispatch id
    matches on its bare segment"). Without this, a qualified id failed the
    agents/<name>.md lookup and silently skipped every frontmatter-keyed
    face (lane gate, #760 tools rack) — an identity-shaped dodge."""
    if not agent_name:
        return None
    name = agent_name.strip().rsplit(":", 1)[-1]
    if not name:
        return None
    path = SKILL_DIR / "agents" / f"{name}.md"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = _FRONTMATTER_RE_760.match(text)
    if not m:
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return data if isinstance(data, dict) else None


def _agent_allowed_tools(agent_name: str | None) -> list[str] | None:
    """agents/<name>.md frontmatter allowedTools -> list (None if unknown).

    Local twin of route_capability._parse_frontmatter: hooks must not depend
    on scripts/ private API (#671 boundary); yaml is already imported here."""
    data = _agent_frontmatter(agent_name)
    if not isinstance(data, dict):
        return None
    tools = data.get("allowedTools")
    if isinstance(tools, str):
        return [t.strip() for t in tools.split(",") if t.strip()]
    if isinstance(tools, list):
        return [str(t).strip() for t in tools if str(t).strip()]
    return None


def _resolve_dispatch_agent(payload: dict, prompt_text: str) -> str | None:
    """Dispatched agent identity from the Agent tool payload or v1 meta.

    #237 H1: delegated to lib_kunglao.resolve_dispatch_agent — the same
    resolver worker_budget's #461 corroboration row uses, so the D2
    pass-through face and the D3 corroborating row can never disagree on
    the agent identity for one payload (a subagent_type-shaped dispatch
    used to resolve here but record `agent=?` in the row, so log
    corroboration never landed)."""
    try:
        return load_hooks_lib().resolve_dispatch_agent(payload, prompt_text)
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # lib outage: identity unknown
        return None


def _write_floor_observation(declared_tools: list[str],
                             agent_name: str) -> str | None:
    """Pure judgment: the §1c write-floor observation, or None when clean.

    The declared rack is never re-validated against allowedTools — tool
    selection belongs to the chain. The one observation kept: an
    explicitly declared partial rack with no Write/Edit cannot fulfil the
    worker file contract (worker-status + facts/Fxxx.md; Bash indirect
    writes do not count)."""
    if not declared_tools:
        return None
    # local-fix (owner ruling 2026-10-10): verifier-class agents are
    # lane-universal adversarial checkers — the challenge must not be
    # tool-limited. The Claude Code harness already grants them everything
    # ("All tools except <disallowedTools>"); kunglao's own rack whitelist
    # must not re-narrow that. Skip the §1c write floor for
    # VERIFIER_REMEDIATION_AGENTS (the checker's own report file is
    # covered by its harness-level Bash/Write surface).
    try:
        from lib_kunglao import VERIFIER_REMEDIATION_AGENTS as _vra_local
    except (ImportError, SyntaxError):  # lib outage keeps the observation
        _vra_local = ()
    if any(m in (agent_name or "") for m in _vra_local):
        return None
    lowered = {t.lower() for t in declared_tools}
    if not any(w in lowered for w in WRITE_CAPABLE_TOOLS):
        return (
            f"the declared rack [{', '.join(declared_tools)}] has no "
            f"write-capable tool (§1c) — the worker file contract "
            f"(facts/Fxxx.md + worker-status) needs Write or Edit")
    return None


def _tools_rack_warn(payload: dict, prompt_text: str) -> None:
    """The rack-curation face, demoted to a WARN — never a verdict.

    A declared tools= rack is accepted as-is: the worker self-restricts to
    its frontmatter rack, and ungrantable names are simply not granted by
    the harness. The only surviving output is the §1c write-floor
    observation on an explicitly declared partial rack — the worker's own
    file contract, observation-only: no REJECT, no orchestrator fix-prose.
    Unknown target / no identity -> not a kunglao worker rack -> skip.
    Fail-open: a parse outage never blocks a dispatch."""
    try:
        _, declared_tools, _claim = load_hooks_lib().parse_dispatch(
            prompt_text or "")
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # WARN face: fail open, never block
        return
    if not declared_tools:
        return
    agent_name = _resolve_dispatch_agent(payload, prompt_text)
    if agent_name is None or _agent_allowed_tools(agent_name) is None:
        return
    observation = _write_floor_observation(list(declared_tools), agent_name)
    if observation is None:
        return
    warn("tools_write_floor", observation)
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": (
                f"dispatch_gate: WARN tools write-floor. {observation}. "
                f"The rack stands as declared — tool selection belongs to "
                f"the chain, and the worker self-restricts to its "
                f"frontmatter rack."),
        },
    }, ensure_ascii=False), flush=True)


# ======================== issue 208 lane routing gate ======================
# The malware-only agents (pefile-signature / floss-filter / go-symbols /
# ghidra-light) declare `lane: malware` in their frontmatter. Agent
# markdown cannot refuse to load — the harness loads a definition, no hook
# observes that — so the enforceable point is the dispatch: the lane gate
# refuses to hand a malware-lane-only methodology to a workspace whose
# task contract declares another lane, with a structured message naming
# the agent, the lane and the routing fix. The lane-less default is
# retired (rc7 s0c): a workspace that declares NO lane refuses
# lane-bound dispatches with the declare-the-lane guidance.
#
# #342: a checker may hold MORE than one lane — kunglao-redteam declares
# `lane: malware|web` so the unified verifier is dispatchable on the web
# lane (its web face: captured I/O pairs + unpack_out registries +
# camoufox instrumentation) while the four maker specialists stay
# malware-only. The declaration is the '|' multi-lane form; the gate
# refuses when the workspace lane is OUTSIDE the declared set, so the
# issue-208 refusals (algorithm/protocol/data/app) are preserved verbatim.
#
# #355 (supersedes the checker's lane LIST, not the maker contracts): the
# owner ruled the checker is defined by its FUNCTION — adversarial
# verification — not by any material domain, and ALL evidence gets
# red-team checking. kunglao-redteam declares NO `lane:`; the gate treats
# a lane-absent agent as permitted on every lane, so the four lanes #342
# left refused (algorithm/protocol/data/app) are now admitted too. The
# `lane:` axis remains exactly what it was for the four malware-lane
# maker specialists (ghidra-light / go-symbols / pefile-signature /
# floss-filter): an opt-in material contract, enforced verbatim.

# The lane enum mirrors scripts/lane_spec.py (the single source). Hooks load
# standalone and must not import scripts/, so the tuple is repeated here with
# a test pinning the two sets equal.
LANE_ENUM = ("malware", "algorithm", "protocol", "web", "data", "app")
MALWARE_LANE = "malware"
LANE_TASK_SPEC = "task_spec.yaml"


def _agent_lane_declaration(agent_name: str | None) -> tuple[str, ...]:
    """agents/<name>.md frontmatter `lane:` as the declared lane set.

    The issue-208 single-lane form (`lane: malware`) and the #342
    multi-lane form (`lane: malware|web`) parse identically here; tokens
    outside LANE_ENUM are dropped and duplicates collapse. An absent,
    non-scalar or all-unknown value declares NOTHING (empty tuple) — and
    since #355, nothing declared means lane-UNIVERSAL: the checker-role
    agents (dispatched by protocol position, never by claim routing —
    #310) declare no `lane:` at all and are admitted on every lane. The
    `lane:` axis is a maker-side opt-in material contract; the exemption
    is file truth, not a runtime identity grant, so the only way to change
    an agent's lane extent is a reviewable diff to its agents/<name>.md —
    the dispatch payload cannot influence it."""
    fm = _agent_frontmatter(agent_name)
    if not isinstance(fm, dict):
        return ()
    raw = fm.get("lane")
    if not isinstance(raw, str):
        return ()
    return tuple(dict.fromkeys(t.strip().lower() for t in raw.split("|")
                               if t.strip().lower() in LANE_ENUM))


def _workspace_lane(ws: Path) -> str | None:
    """<ws>/task_spec.yaml `lane:` (None on absent/blank/unknown value).

    An unrecognized value is NOT a lane: the contract is malformed, and the
    gate must not invent a lane to refuse on (kunglao-init fails such a
    contract closed at init)."""
    path = ws / LANE_TASK_SPEC
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8",
                                             errors="replace"))
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    raw = data.get("lane")
    if isinstance(raw, str) and raw.strip().lower() in LANE_ENUM:
        return raw.strip().lower()
    return None


def _lane_gate(payload: dict, prompt_text: str, ws: Path) -> int | None:
    """Issue 208: refuse a lane-bound agent on a lane it does not declare.

    #342: the declaration is a SET (malware-only agents declare one lane;
    #355: a checker-role agent declares NONE — kunglao-redteam carries no
    `lane:` at all, so the gate admits it on every lane (the owner ruling:
    adversarial verification is a function, not a domain — ALL evidence
    gets red-team checking). The lane contract binds maker-type agents
    only; the refusal fires only when a NON-EMPTY declaration excludes the
    workspace lane.

    Fires on the structural corridor (pre-activation), independent of the
    dispatch claim-id parse: the lane binding is a routing contract, not a
    session concern. No agent identity / no `lane:` binding / no declared
    workspace lane -> None (pass)."""
    agent_name = _resolve_dispatch_agent(payload, prompt_text)
    declared = _agent_lane_declaration(agent_name)
    if not declared:
        return None
    lane = _workspace_lane(ws)
    if lane is None:
        # rc7 s0c legacy purge: the lane-less default is retired — a
        # workspace that declares NO lane is not silently the malware
        # lane. A lane-bound agent has no admitted lane here: refuse
        # with the declare-the-lane guidance (the lane-gate message shape).
        return _reject_with_guidance(
            "lane_routing",
            f"{agent_name} is a lane-bound agent "
            f"({' | '.join(f'lane: {d}' for d in declared)}) and this "
            f"workspace declares NO lane — the lane-less default is "
            f"retired; the gate cannot route a lane-bound methodology "
            f"without a declared lane.",
            f"record the matching `lane:` in task_spec.yaml (the lane "
            f"comes from the task contract, never from the dispatch) "
            f"and re-dispatch — or dispatch an agent that declares no "
            f"`lane:` (kunglao-worker is the default executor).")
    if lane in declared:
        return None
    return _reject_with_guidance(
        "lane_routing",
        f"{agent_name} is a lane-bound agent "
        f"({' | '.join(f'lane: {d}' for d in declared)}) and this workspace "
        f"declares lane: {lane} — its declared methodology does not apply "
        f"to this task's material.",
        f"dispatch an agent whose contract matches lane: {lane} "
        f"(kunglao-worker is the default executor; web-re-worker owns "
        f"web/JS claims) — or, if this task really does match the agent's "
        f"declared lanes, record the matching `lane:` in task_spec.yaml and "
        f"re-dispatch. The lane comes from the task contract, never from "
        f"the dispatch: do not switch the workspace lane to unblock one "
        f"worker.")


# ===================== #109 hypothesis admission gate =====================

# THE other roi-intents face (read side): #105 made the dispatch ALLOW tail
# the producer of runs/roi-intents.jsonl; the first-dispatch face here reads
# the SAME file back as one of the two production dispatch-history sources
# (the other being the #496/#120 strategy-log read path below). Together
# they answer "was this PQ neighborhood already dispatched once?" —
# claim-keyed rows joined to claim-register answers_question.
ROI_INTENTS_LOG = Path("runs/roi-intents.jsonl")
# #109 admission bar — single source: scripts/arms_policy (#649 owner
# rulings 2026-10-10: floor 3 / default 5 / ceiling 8). The guarded import
# keeps the hook import-clean on partial deploys; the fallback mirrors the
# policy floor.
try:
    from _path_hygiene import ensure_scripts_path as _esp_arms649
    _esp_arms649()
    from arms_policy import MIN_COMPARISON_ARMS as MIN_ADMITTED_CANDIDATES
except (ImportError, SyntaxError):  # partial deploy keeps the frozen floor
    MIN_ADMITTED_CANDIDATES = 3


def _claim_question_map(ws: Path) -> dict[str, str]:
    """claim id -> answers_question, from claim-register.yaml. Empty map on
    any read failure (an unreadable register cannot identify PQ claims —
    the gate stays silent, same posture as _capability_guard)."""
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):  # unreadable register -> no PQ map
        return {}
    out: dict[str, str] = {}
    for c in (reg.get("claims") or []):
        if isinstance(c, dict) and c.get("id") and c.get("answers_question"):
            out[str(c["id"])] = str(c["answers_question"])
    return out


def _workspace_pq_ids(ws: Path) -> set[str]:
    """Primary-question ids from task_spec.yaml via THE canonical parse
    (#77 — the same parser hypothesis_seeder and mission_ledger consume;
    a local twin would re-create the two-parsers drift #77 exists to
    prevent). Empty set on absence/read failure: a workspace with no
    readable task_spec has no PQ neighborhoods, so the admission gate has
    nothing to guard (fail-open)."""
    try:
        spec = yaml.safe_load(
            (ws / "task_spec.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):  # no/unreadable task_spec -> no PQs
        return set()
    try:
        with scripts_on_path():  # #671 scoped membership
            from convergence_check import _parse_primary_questions
        pqs, _err = _parse_primary_questions(
            spec if isinstance(spec, dict) else {})
    except (ImportError, SyntaxError):  # parser outage -> no PQs, gate silent
        return set()
    return {str(qid) for qid, _need in (pqs or [])}


def _strategy_log_rows(ws: Path) -> list[dict]:
    """The strategy-log dispatch rows for the first-dispatch face: the
    telemetry-family read (legacy unstamped rows first via the compat
    window, then the stamped family rows), windowed to the most recent
    STRATEGY_LOG_MAX rows — the issue-496 F4 bound, single-sourced from
    rlvr.triples (the triples arm join windows the SAME stream with the
    SAME value, so a claim outside the window resolves NEITHER here nor
    there). Boundary honesty: the old write-side truncate held MAX+1
    rows per file (truncate then append), so a row between MAX and
    MAX+1 is windowed out where the old file read kept it — this face
    reads that as "no history", which only makes the gate check MORE,
    never silently allow. Fail-open: an unreadable family reads as no
    history (never a raise into the gate)."""
    try:
        with scripts_on_path():  # issue-671 scoped membership
            from rlvr import consolidated_ledger as _cl
            from rlvr import triples as _tr
        rows = _cl.read(ws, "telemetry", schema_prefix="strategy-log")
    except (ImportError, SyntaxError, OSError, ValueError, TypeError):
        # unreadable face -> no history
        return []
    return rows[-_tr.STRATEGY_LOG_MAX:]


def _pq_dispatched_before(ws: Path, qid: str,
                          claim_question: dict[str, str]) -> bool:
    """#109 first-dispatch face: True when any dispatch-history row's claim
    answers `qid`. Two production row sources, both claim-keyed:
      - the strategy-log dispatch rows (event=dispatch; the issue-496
        writer, the telemetry family read — see ``_strategy_log_rows``);
      - runs/roi-intents.jsonl   claim_id rows (#105 producer).
    Fail-open by direction: an unreadable/absent face reads as "no history",
    which can only make the gate check MORE (the admission itself then
    decides), never silently allow. A REJECTed dispatch writes no row
    (both faces sit on the ALLOW tail), so the REJECT->file-candidates->
    re-dispatch loop stays inside "first dispatch" until it passes."""
    for row in _strategy_log_rows(ws):
        if not isinstance(row, dict) or row.get("event") != "dispatch":
            continue
        cid = str(row.get("claim") or "").strip()
        if cid and claim_question.get(cid) == qid:
            return True
    try:
        lines = (ws / ROI_INTENTS_LOG).read_text(
            encoding="utf-8", errors="replace").splitlines()
    except OSError:  # unreadable face -> no history from it
        return False
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        cid = str(row.get("claim_id") or "").strip()
        if cid and claim_question.get(cid) == qid:
            return True
    return False


def _emit_probe_price(ws: Path, claim_id: str,
                      trace_id: str | None = None) -> None:
    """issue-760: the supply-admission face's price read — ONE advisory
    `probe_price` trace with the claim's PQ probe price (expected gain
    decayed by the issue-800 dispatch-ledger repeat count). A pricing
    outage degrades to the `probe_price_fail_open` trace; neither word
    ever gates (this face's verdict is returned before/after,
    unchanged)."""
    try:
        with scripts_on_path():  # scoped membership
            from rlvr import pricing as _pricing760
        priced = _pricing760.price_for_claim(ws, claim_id)
        if priced is not None:
            _emit_trace(ws, "probe_price", claim_id,
                        f"target={priced['target']}; "
                        f"status={priced['status']}; "
                        f"gain_bits={priced['gain_bits']:.3f}; "
                        f"repeat={priced['repeat']}; "
                        f"price={priced['price']:.6f}",
                        trace_id=trace_id)
    except (ImportError, SyntaxError, OSError, yaml.YAMLError, ValueError,
            TypeError, KeyError) as exc:  # pricing must never gate
        _emit_trace(ws, "probe_price_fail_open", claim_id,
                    f"reason={type(exc).__name__}: {exc}",
                    trace_id=trace_id)


def _capability_probe_gate(ws: Path, claim_id: str, prompt_text: str,
                           trace_id: str | None = None,
                           verifier_remediation: bool = False,
                           payload: dict | None = None) -> int | None:
    """#812 dispatch-gate capability probes: the dispatch's METHOD family
    (matched from the prompt's android keywords) consults its REQUIRED
    capability facts AT the gate. A probe FAIL refuses the dispatch
    (execution_surface class — a dead tool/device surface) with the
    family's alternative arm; a SKIP/absent fact never fabricates a
    refusal (the conservative rule — and the incident's anti-pattern:
    refusing on a channel-absent skip is exactly how "host frida missing"
    became "device has no root").

    Facts, not commands: the gate consults the TTL fact cache
    (capability_probe.facts — fresh env-state.json snapshot first, then
    runs/.capability-probe-cache.json, one on-demand probe when both are
    stale) so the #475 narrow+low-IO dispatch shape survives while the
    facts are TTL-fresh. Verifier-remediation dispatches pass (the D2
    honest path) — the exemption SELF-RESOLVES from the payload when the
    caller did not pass the resolved flag (the _supply_admission
    sleep-face contract: the honest path must never depend on a call-site
    remembering the flag, and it must sleep BEFORE any probe cost; the
    CI interaction pin test_verifier_remediation_passes holds both).
    Resolver outages fail open there — production's authoritative main()
    flag still governs. Any probe-infrastructure outage fails open too
    (WARN + capability_probe_fail_open trace) — a broken cache must not
    brick dispatch."""
    if verifier_remediation:
        return None
    if payload is not None and _is_verifier_remediation_dispatch(
            ws, claim_id, payload, prompt_text):
        return None
    try:
        with scripts_on_path():  # #671 scoped membership
            import capability_probe as cp
            from init_state import read_project_type
        ptype = read_project_type(ws)
        if ptype is None:
            return None  # undeclared lane — the android vocabulary sleeps
        matched = cp.match_required(prompt_text or "", ptype)
        if not matched:
            return None
        required = sorted({cap for _fam, caps in matched for cap in caps})
        try:
            facts = cp.facts(ws, required)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:  # outage tiering: fail-open
            _emit_trace(ws, "capability_probe_fail_open", claim_id,
                        f"reason=facts_read_failed; "
                        f"exc={type(exc).__name__}: {exc}", trace_id=trace_id)
            return None
        failed = {name: entry for name, entry in facts.items()
                  if str(entry.get("status")) == "fail"}
        if not failed:
            unverified = sorted(name for name, entry in facts.items()
                                if str(entry.get("status")) == "skip")
            if unverified:
                # the incident's visibility face: a REQUIRED fact skipped
                # means the root/tool check did NOT execute — say so in
                # the machine log instead of silence
                _emit_trace(ws, "capability_probe_unverified", claim_id,
                            f"required={required}; skip={unverified} "
                            f"(check did not execute — no device verdict "
                            f"exists)", trace_id=trace_id)
            return None
        failed_words = ", ".join(
            f"{name} FAIL ({(entry.get('detail') or '')[:60]})"
            for name, entry in sorted(failed.items()))
        alternatives = "; ".join(
            f"{family} -> {cp.alternative_for(family)}"
            for family, caps in matched
            if any(cap in failed for cap in caps) and cp.alternative_for(family))
        _emit_trace(ws, "capability_probe_reject", claim_id,
                    f"failed={sorted(failed)}; required={required}",
                    exit_code=2, trace_id=trace_id)
        return _reject_with_guidance(
            "capability_probe",
            f"{claim_id} dispatches into a dead capability lane: "
            f"{failed_words}. These are SEPARATE facts — a host-side face "
            f"failing says NOTHING about the device-side face (and vice "
            f"versa); no device verdict exists from this evidence.",
            f"pivot to the proven alternative arm — {alternatives} — or "
            f"repair the surface (install/restore the missing capability, "
            f"the init gate's AGENT-DO ladder owns the repair commands) "
            f"and re-dispatch. Facts surface: runs/env-state.json + "
            f"runs/.capability-probe-cache.json (TTL "
            f"{cp.PROBE_TTL_SECONDS}s).",
            issue="812", ws=ws, gate_class="execution_surface")
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError, yaml.YAMLError) as exc:
        # the gate must never brick dispatch
        try:
            from kunglao_log import warn
            warn("capability_probe_gate", f"{type(exc).__name__}: {exc}")
        except (ImportError, SyntaxError):  # logging failure keeps the fallthrough
            print(f"dispatch_gate: capability-probe gate error ({exc!r})",
                  file=sys.stderr, flush=True)
        return None


def _supply_admission(ws: Path, claim_id: str, payload: dict,
                      trace_id: str | None = None,
                      verifier_remediation: bool = False) -> int | None:
    """Supply admission (teeth): a claim cannot reach dispatch without
    >= 1 OPEN hypothesis linked to it carrying >= 1 non-empty candidate.
    The supply floor that makes the exploration layer un-ignorable —
    claim birth stubs it (scripts/hypothesis_bridge.py ensure_claim_stub
    via the mint/split paths); this face refuses what was born without
    one (the production shape: real workspaces holding claims with zero
    H-* files).

    Linkage faces (the sanctioned claim-binding vocabulary):
      - a hypotheses/<H-ID>.md whose claim_id == the dispatched claim; or
      - the register row's hypothesis_ref -> an OPEN family hypothesis
        (the arm-bridge shape: an arm claim IS a hypothesis candidate,
        the family names the parent).

    Teeth scope (owner task directive alongside the logs-panel findings;
    the design-phase panel's Phase-1 advisory is superseded for THIS
    face — the pricing card brings the incentive layer, the supply floor
    is structural): store READABLE + no linked open hypothesis -> REJECT
    with guidance naming the one-command fix. The rejection rides the
    HARD evidence class (a charter face: the competing-explanations
    requirement is evidence protocol, not input formatting — the
    gate-layering authority's format demotion keeps the PQ-neighborhood
    face advisory; THIS face is the floor under it). Fail-open (the
    outage tiering) retained ONLY for an unreadable carrier: a
    hypothesis-store outage WARNs + traces hypothesis_supply_fail_open
    and proceeds — a broken store must not brick a mission (the
    self-health shape).

    Sleeping faces: hypotheses/ carrier absent (a pre-carrier workspace —
    same arming shape as the PQ face's task_spec guard), claim not found
    in the register (not this face's contract), and verifier-remediation
    dispatches (the D2 honest trust path must never be blocked on
    supply)."""
    if verifier_remediation:
        return None
    hyp_dir = ws / "hypotheses"
    if not hyp_dir.is_dir():
        return None  # pre-carrier workspace — not scaffolded yet
    try:
        with scripts_on_path():  # scoped membership
            import hypothesis_store as hs
        hyps = hs.HypothesisStore(hyp_dir).list_all()
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            AttributeError) as exc:  # outage tiering: carrier down
        print(
            f"dispatch_gate: WARN hypothesis-supply fail-open — "
            f"hypothesis carrier unreadable ({type(exc).__name__}), supply "
            f"admission not enforced for {claim_id}",
            file=sys.stderr, flush=True,
        )
        _emit_trace(ws, "hypothesis_supply_fail_open", claim_id,
                    f"reason=carrier_read_failed; "
                    f"exc={type(exc).__name__}: {exc}", trace_id=trace_id)
        return None
    try:
        reg = (yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8"))
            or {})
    except (OSError, yaml.YAMLError):  # unreadable register: claim unknown
        return None  # not this face's contract (other faces own it)
    row = next((c for c in (reg.get("claims") or [])
                if isinstance(c, dict)
                and str(c.get("id") or "") == claim_id), None)
    if row is None:
        return None

    def _live(h) -> bool:
        return (getattr(h, "status", "") == "open"
                and any(str(c).strip() for c in (h.candidates or [])))

    linked = any(h.claim_id == claim_id and _live(h) for h in hyps)
    if not linked:
        # the arm-bridge shape: the arm claim IS the candidate (its
        # minted row carries the arm_key/statement), so the register's
        # hypothesis_ref face counts the family hypothesis on OPEN alone —
        # a drained scaffold (candidates=[]) is the lint-clean state.
        ref = str(row.get("hypothesis_ref") or "").strip()
        if ref:
            linked = any(h.id == ref and h.status == "open" for h in hyps)
    if linked:
        # issue-760 pricing face — the dispatch qualification read
        # (advisory telemetry, never a gate decision): the claim's PQ
        # probe price rides the unified log at the approval point, so the
        # repeat-probe pathology (a dead path re-probed N times) is
        # visible where dispatches are minted. Fail-open both ways.
        _emit_probe_price(ws, claim_id, trace_id=trace_id)
        return None
    # the REJECT face reaches the unified log like top1/capability.
    _emit_trace(ws, "hypothesis_supply_reject", claim_id,
                f"linked_open=0; hyps={len(hyps)}", exit_code=2,
                trace_id=trace_id)
    return _reject_with_guidance(
        "hypothesis_supply",
        f"{claim_id} carries no OPEN hypothesis — the claim cannot reach "
        f"dispatch without >= 1 linked open hypothesis holding a real "
        f"candidate (the supply floor: the exploration layer was built "
        f"and wired but never fed; a claim with zero rival explanations "
        f"is how edge findings get chased as major ones).",
        f"file the birth stub: `python scripts/hypothesis_bridge.py "
        f"{ws} --ensure-stub {claim_id}` (or mint the family arms via "
        f"`hypothesis_bridge.py --mint`), then re-dispatch. The stub "
        f"carries the claim's stated mechanism as H1 — name the rival(s) "
        f"and the discriminating observation before the first dispatch "
        f"into the PQ neighborhood.",
        issue="794", ws=ws, gate_class="evidence")



# ===================== R2 capability axis: lane capability gate =====================

# The env floor under dispatch eligibility (the live-run logs review:
# frida missing was known and only warned, dynamic-trace still went 9x —
# lane capability never gated dispatch). Representation vs execution
# split: the init face owns the capability STATE (lane_profile vocabulary +
# runs/env-state.json); the probe-execution card owns probing. This gate
# only READS the state: a dispatch whose declared tools mechanically
# require an env capability that the near-time env-state records DOWN is
# REJECTED with the wake condition — zero capability-fabricated
# dispatches. skip/absent/stale/unreadable state = no opinion (fail-open;
# the gate never fabricates a capability from silence).
_LANE_CAPABILITY_PROXIMITY_FALLBACK_MINUTES = 30


def _lane_capability_gate(ws: Path, claim_id: str, prompt_text: str,
                          trace_id: str | None = None) -> int | None:
    """Refuse a dispatch into a capability the env-state records DOWN.

    Requirement mapping is mechanical: declared tools -> priority_ratio
    tool families -> lane_profile.CAPABILITY_TOOL_FAMILIES reverse map.
    A family with no capability dependency is unconstrained here; a
    DOWN entry REJECTs (exit 2) with the component + the wake
    condition in the guidance; a healthy/skipped/absent entry passes.
    State sourcing: runs/env-state.json via exogenous.state_at (the
    same proximity contract the exogenous classifier uses — one state
    semantics, two consumers). Fail-open on ANY state outage (the
    outage tiering: a broken monitor must not brick a mission)."""
    try:
        tools = load_hooks_lib().parse_dispatch(prompt_text or "")[1]
    except (OSError, ImportError, SyntaxError, ValueError, TypeError):
        # payload contract is the rack gate's face
        return None
    if not tools:
        return None
    try:
        with scripts_on_path():  # scoped membership
            import priority_ratio as pr
            import lane_profile
            import exogenous
        fams = pr.tool_families_from_tools(tools)
        required: list[str] = []
        for fam in sorted(fams):
            for cap in lane_profile.capabilities_for_family(fam):
                if cap not in required:
                    required.append(cap)
        if not required:
            return None
        caps = exogenous.state_at(ws, None)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError) as exc:  # state face outage: fail-open
        print(f"dispatch_gate: WARN lane-capability fail-open — env-state "
              f"unreadable ({type(exc).__name__}: {exc})", file=sys.stderr,
              flush=True)
        return None
    if not caps:
        return None  # no near-time state: silence is not evidence of DOWN
    down = []
    for cap in required:
        entry = caps.get(cap)
        if isinstance(entry, dict) and str(entry.get("status")) == "fail":
            down.append((cap, str(entry.get("detail") or "")))
    if not down:
        return None
    detail = "; ".join(f"{cap}: {text[:80]}" for cap, text in down)
    _emit_trace(ws, "lane_capability_reject", claim_id, f"down={detail}",
                exit_code=2, trace_id=trace_id)
    wake = "; ".join(exogenous.wake_condition(cap) for cap, _ in down)
    return _reject_with_guidance(
        "lane_capability",
        f"{claim_id} declares tools whose method requires "
        f"{', '.join(cap for cap, _ in down)} — the near-time env-state "
        f"records it DOWN ({detail}). Dispatching into a DOWN capability "
        f"is how a run burns attempts on an environment failure that was "
        f"already known (the 9x dynamic-trace pathology).",
        f"repair the capability first (self-recovery L1->L3, "
        f"scripts/env_repair_l1.py) or dispatch a claim whose method "
        f"matches the capabilities that are actually up; the claim wakes "
        f"when the component recovers ({wake}). Do NOT narrate a device/"
        f"environment state the env-state file contradicts — check "
        f"runs/env-state.json per_capability first.",
        issue="791", ws=ws, gate_class="evidence")


def _hypothesis_admission(ws: Path, claim_id: str, payload: dict,
                          trace_id: str | None = None) -> int | None:
    """#109: PQ-neighborhood first-dispatch admission (framework-rigidity
    layer — protocol completeness, not strategy judgment; per the owner's
    two-layer ruling the REJECT reason is "protocol not fulfilled", never
    "method looks bad").

    Trigger: the target claim's answers_question names a task_spec
    primary_question AND that PQ is being dispatched for the FIRST time
    (no claim-keyed dispatch-history row answers it yet). The check: the
    hypothesis layer must hold >= 3 competing explanations for the PQ —
    counted across BOTH faces since the issue 252 bridge: minted family
    arm claims (competitor_group hyp-<H-id> bound to the PQ scaffold) and
    parked store candidate strings (transitional; the cold-start sweep
    converts strings into arms). The issue 412 seeding contract's
    "competing explanations BEFORE dispatching the first C-NN", enforced
    on the one un-bypassable face against the sanctioned representation.
    Subsequent dispatches on the same PQ are
    unrestricted: the first hypothesis round supplies the prior.
    Parks/reinstatements are unaffected (answers_question null -> silent).

    Same enforcement layer as must-stop/top1: activated main flow,
    REJECT-capable (exit 2 + <gate-verdict> repair path via
    _reject_with_guidance). Fail-open (#103 tiering): a hypothesis-store
    read failure emits hypothesis_admission_fail_open (WARN + trace) and
    proceeds — a broken store must not block dispatch.
    """
    claim_question = _claim_question_map(ws)
    qid = claim_question.get(claim_id)
    if not qid or qid not in _workspace_pq_ids(ws):
        return None  # non-PQ claim (or PQ-less workspace) — never triggers
    if _pq_dispatched_before(ws, qid, claim_question):
        return None  # not the first dispatch — the prior exists, pass
    try:
        with scripts_on_path():  # #671 scoped membership
            import hypothesis_store as hs
        candidates = hs.open_candidates_for_question(
            hs.HypothesisStore(ws / "hypotheses").list_all(), qid,
            claim_question)
        # issue 252: family ARMS are the sanctioned competing-explanation
        # representation — the bridge sweep drains parked strings and the
        # no-orphan lint bans re-parking them, so admission counts the
        # minted arm claims too (strings + arms, transitional; a
        # sweep-drained workspace passes through minted arms alone).
        with scripts_on_path():
            import hypothesis_bridge as hb
        try:
            reg_claims = (yaml.safe_load(
                (ws / "claim-register.yaml").read_text(encoding="utf-8"))
                or {}).get("claims") or []
        except (OSError, yaml.YAMLError, AttributeError):  # unreadable register -> no arms
            reg_claims = []
        arms = hb.open_family_arms_for_question(
            reg_claims, hs.HypothesisStore(ws / "hypotheses").list_all(),
            qid, claim_question)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            AttributeError, KeyError) as exc:  # #103 tiering: store outage
        # must not block. WARN + trace, dispatch proceeds unadmitted.
        print(
            f"dispatch_gate: WARN hypothesis-admission fail-open (#109) — "
            f"hypothesis store unreadable ({type(exc).__name__}), admission "
            f"not enforced for {qid}",
            file=sys.stderr, flush=True,
        )
        _emit_trace(ws, "hypothesis_admission_fail_open", claim_id,
                    f"qid={qid}; reason=store_read_failed; "
                    f"exc={type(exc).__name__}: {exc}", trace_id=trace_id)
        return None
    if len(set(candidates) | set(arms)) >= MIN_ADMITTED_CANDIDATES:
        return None
    # #459: the REJECT face reaches the unified log like top1/capability.
    _emit_trace(ws, "hypothesis_admission_reject", claim_id,
                f"qid={qid}; candidates={len(candidates)}; arms={len(arms)}; "
                f"need>={MIN_ADMITTED_CANDIDATES}", exit_code=0,  # #801: format-class demotion — the face still rejects, the call proceeds
                trace_id=trace_id)
    return _reject_with_guidance(
        "hypothesis_admission",
        f"{claim_id} answers {qid}, but the hypothesis layer holds only "
        f"{len(set(candidates) | set(arms))} competing explanation(s) for "
        f"{qid} — the first dispatch into a PQ neighborhood requires "
        f"competing explanations (anchoring risk is highest exactly when "
        f"the system knows least; a single-hypothesis entry is how edge "
        f"findings get chased as major ones).",
        f"mint >={MIN_ADMITTED_CANDIDATES} competing family arms for {qid} via "
        f"`python scripts/hypothesis_bridge.py {ws} --mint <H-ID> "
        f"'<candidate 1>,<candidate 2>'` (the sanctioned representation — "
        f"each arm enters claim-register.yaml as a TS-samplable claim "
        f"with the family linkage; comparison band 3-8 arms, default 5 "
        f"per arms_policy), or file one OPEN hypothesis per "
        f"competitor via hypothesis_store, then re-dispatch. (Filling "
        f"`candidates:` on the `pq:{qid}` scaffold also counts, "
        f"transitionally — the cold-start sweep converts strings into "
        f"arms.)", issue="109")


# ===================== #772 redo-leak WARN (L4) =====================

# A prompt wearing a redo marker is subject to the GAP-ONLY contract (#772):
# it must carry WHERE the prior attempt diverged, never the red team's
# derived values. This face is a HEURISTIC tripwire — value-string overlap
# between the prompt and the latest red-team DIFF. WARN, never REJECT:
# false positives (a year, an unrelated constant) are far too costly for a
# hard block, so the orchestrator self-checks instead.
REDO_MARKERS = ("redo", "重做")
REDO_DIFF_GLOB = "verify-redteam-*.md"
_REDO_LEAK_NUM_RE = re.compile(r"\d{4,}")       # >=4-digit numbers
_REDO_LEAK_HEX_RE = re.compile(r"\b[0-9a-fA-F]{16,}\b")  # >=16-char hex


def _diff_value_strings(diff_text: str) -> list[str]:
    """Extract candidate answer strings from a red-team DIFF."""
    return _REDO_LEAK_NUM_RE.findall(diff_text) \
        + _REDO_LEAK_HEX_RE.findall(diff_text)


def _latest_redteam_diff_text(ws: Path) -> str | None:
    """Most recently written runs/verify-redteam-*.md body, or None."""
    runs = ws / "runs"
    if not runs.is_dir():
        return None
    try:
        hits = sorted(runs.glob(REDO_DIFF_GLOB),
                      key=lambda p: p.stat().st_mtime)
        if not hits:
            return None
        return hits[-1].read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _redo_leak_check(ws: Path, prompt_text: str,
                     claim_id: str | None = None) -> None:
    """#772 L4: WARN-only leak heuristic on redo-marked dispatch prompts.

    Fires pre-activation (rides the #567/#760 structural corridor) when the
    prompt carries a redo/重做 marker AND overlaps the latest verify-redteam
    DIFF on >=4-digit numbers or >=16-char hex strings. Both faces (stderr +
    hookSpecificOutput.additionalContext) carry the overlap so the
    orchestrator can see exactly which strings tripped and re-derive the
    redo input via scripts/dispatch_context.py --redo-diff. Returns rc=0
    path always — this function NEVER blocks."""
    lowered = (prompt_text or "").lower()
    if not any(m in lowered for m in REDO_MARKERS):
        return
    diff_text = _latest_redteam_diff_text(ws)
    if not diff_text:
        return
    overlaps = sorted({v for v in _diff_value_strings(diff_text)
                       if v in (prompt_text or "")})
    if not overlaps:
        return
    sample = ", ".join(overlaps[:5])
    warn(
        "redo_leak",
        f"redo-leak (#772) — redo-marked dispatch "
        f"prompt overlaps the latest red-team DIFF on {len(overlaps)} "
        f"value string(s): [{sample}]. Redo prompts must be GAP-ONLY "
        f"(WHERE it diverged, never the verifier's derived answer). "
        f"Re-check build_redo_context output before sending.")
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": (
                f"dispatch_gate: WARN redo-leak (#772). The redo-marked "
                f"prompt carries value string(s) also present in the latest "
                f"runs/verify-redteam-*.md: [{sample}]. Per #772 a redo "
                f"dispatch must carry GAP shapes only — build the redo "
                f"input with `dispatch_context.py <ws> --redo-diff <file>` "
                f"and strip derived values."),
        },
    }, ensure_ascii=False), flush=True)
    _emit_trace(ws, "redo_leak_warn", claim_id or "(no claim)",
                f"overlaps={len(overlaps)}; sample={sample}")


def _waiting_target_id(ws: Path, agent_name: str | None) -> str | None:
    """The waiting worker (if any) THIS dispatch re-arms, else None.

    Matches the target agent id against the waiting pool from the canonical
    worker-liveness protocol; the pool keys are worker-status file stems, so
    both the bare agent id and the ``worker-status-<agent>`` stem shape
    match. A plugin-qualified dispatch id (``plugin:agent``) matches on its
    bare segment — the wait ledger keys on the agent name. Unreadable
    workspace / protocol outage -> None (no signal)."""
    if not agent_name:
        return None
    name = agent_name.strip()
    if not name:
        return None
    bare = name.rsplit(":", 1)[-1]
    try:
        waiting = load_hooks_lib().scan_waiting_workers(ws)
    except (OSError, ImportError, SyntaxError, ValueError, TypeError,
            KeyError):  # a scan failure must not block dispatch
        return None
    for stem in waiting:
        worker_id = stem.removeprefix("worker-status-")
        if worker_id in (name, bare) or stem in (name, bare):
            return worker_id
    return None


def _delivery_verified(ws: Path, worker_id: str | None) -> tuple[bool, str]:
    """#625 local-fix (owner ruling 2026-10-10): verify-before-unwake. A
    waiting worker's latest delivery must have reached verification before
    its wait may end. Reads the worker-status's declared facts/ artifacts;
    every one present must carry verify_status: passes (or status
    PROVEN/VERIFIED). No declared facts / no status file -> nothing to
    verify (True — fail-open, the W-15 lint owns missing artifacts)."""
    if not worker_id:
        return True, "no worker identity"
    p = Path(ws) / "runs" / f"worker-status-{worker_id}.md"
    if not p.is_file():
        return True, "no status file"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True, "status unreadable"
    facts = re.findall(r"facts/(F[0-9A-Za-z._-]+\.md)", text)
    if not facts:
        return True, "no declared facts"
    unverified: list[str] = []
    for rel in sorted(set(facts)):
        fp = Path(ws) / "facts" / rel.split("facts/")[-1]
        if not fp.is_file():
            continue  # declared-but-missing is the W-15 lint's business
        try:
            ftxt = fp.read_text(encoding="utf-8", errors="replace")
            m = re.match(r"\A---\s*\n(.*?)\n---", ftxt, re.DOTALL)
            fm = yaml.safe_load(m.group(1)) if m else {}
            st = str((fm or {}).get("status") or "").upper()
            vs = str((fm or {}).get("verify_status") or "").lower()
            if st not in {"PROVEN", "VERIFIED"} and vs != "passes":
                unverified.append(rel)
        except (OSError, yaml.YAMLError, AttributeError):
            # an unreadable fact is not evidence
            continue
    if unverified:
        return False, (f"unverified delivery: {', '.join(unverified)} "
                       f"(verify-before-unwake, #625 owner ruling)")
    return True, "delivery verified"


def _write_wait_signal(ws: Path, agent_name: str | None,
                       claim_id: str | None) -> None:
    """UNWAIT: wake a waiting worker a dispatch is about to re-arm.

    One JSON signal file ({"claim", "ts"}); the worker's wait loop consumes
    it (parse -> delete -> flip its status to in-progress) and keeps
    working. FIRE-AND-FORGET: any failure prints a stderr note and returns
    — a signal write must never block or fail the dispatch (hook fail-open
    discipline)."""
    try:
        worker_id = _waiting_target_id(ws, agent_name)
        if worker_id is None:
            return
        # #625 local-fix (owner ruling 2026-10-10): verify-before-unwake —
        # the wake signal must not end a delivery's wait before its facts
        # reached a CONFIRMED verdict. Withheld: the worker keeps waiting;
        # the orchestrator dispatches the verifier, arbitrates, then re-arms.
        _ok, _why = _delivery_verified(ws, worker_id)
        if not _ok:
            print(f"dispatch_gate: UNWAIT withheld — {_why}",
                  file=sys.stderr, flush=True)
            return
        path = ws / "runs" / f"wait-signal-{worker_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        # #863 Family F: utc_now_z is the timestamp single source (the
        # isoformat/replace spelling elsewhere in this file predates the
        # collapse; new code wires the util).
        from harness_common import utc_now_z
        path.write_text(json.dumps({
            # #244 taxonomy: the wait signal carries type dispatch | stop;
            # the gate's wake is the dispatch arm of the vocabulary.
            "type": "dispatch",
            "claim": claim_id,
            "ts": utc_now_z(),
        }, ensure_ascii=False), encoding="utf-8")
    except (ImportError, OSError) as exc:  # a signal must never block dispatch
        print(f"dispatch_gate: wait-signal write failed ({exc!r})",
              file=sys.stderr, flush=True)


_ATTEMPT: dict = {}  # local-fix (#623): this attempt's (ws, claim) for reject-undo


def main() -> int:
    # local-fix (#623): a rejected attempt must not leave its anchor row —
    # an earlier hook in the chain (worker_budget) stamps on ITS approval
    # point, so any rc=2 from THIS gate rejects an attempt whose row may
    # already be on disk. Undo it (fresh-tail match) before exiting.
    # #800: the approval point's side effects live in a claims_store
    # journal — a REJECT unwinds through ONE journal-driven abort (the
    # fail-open triple undo — undo_dispatch_anchor -> reopen_claim_no_worker
    # -> cancel_step_open — is deleted), and an APPROVED dispatch confirms
    # the journal so its work stands.
    rc = _main_inner()
    # issue-1005 S8: THE reject tail — every hard reject of this gate
    # exits with rc=2 through here, so the durable dispatch-reject row
    # is written HERE (one seam, every reason family; the reason face
    # is whatever the rejecting sink last stamped). The row lands
    # wherever a workspace is resolvable — including a lane-gate
    # refusal of an UNPARSED dispatch, whose row is claim-scoped to the
    # explicit marker the feedback face scopes out; only the
    # workspace-unresolvable class lands no row (no ledger to write
    # to, and it cannot feed a per-workspace retry loop — the skip is
    # documented at the branch). Its own fail-open envelope: the row
    # never changes the verdict, never competes with the journal undo
    # below.
    _row_ws = _ATTEMPT.get("ws") or _ATTEMPT.get("ws_seen")
    if rc == 2 and _row_ws is not None:
        try:
            from _path_hygiene import ensure_scripts_path as _esp1005
            _esp1005()
            from rlvr import dispatch_reject as _dr1005
            _log_dispatch_reject(
                _row_ws, _ATTEMPT.get("cid") or _dr1005.UNPARSED_CLAIM)
        except (ImportError, SyntaxError) as _exc:  # the row never blocks
            print(f"dispatch_gate: dispatch-reject write failed "
                  f"({_exc!r})", file=sys.stderr, flush=True)
    if _ATTEMPT.get("ws") is not None and _ATTEMPT.get("cid"):
        try:
            from _path_hygiene import ensure_scripts_path as _esp800
            _esp800()
            import claims_store as _cstore800
            if rc == 2:
                _cstore800.abort_dispatch(_ATTEMPT["ws"], _ATTEMPT["cid"],
                                          actor="hook:dispatch_gate")
            elif rc == 0:
                _cstore800.confirm_dispatch(_ATTEMPT["ws"], _ATTEMPT["cid"])
                try:
                    # the #1236 B production lifecycle producer: the loop
                    # consumes dispatch.launched (A12 deadline arming rides
                    # the event, no eval-only path)
                    from _path_hygiene import ensure_scripts_path as _esp_b
                    _esp_b()
                    import event_loop as _el
                    _el._emit_quiet(_ATTEMPT["ws"], "dispatch.launched",
                                    {"task": _ATTEMPT["cid"]})
                except (ImportError, SyntaxError) as exc:  # telemetry only
                    warn("dispatch_gate_launch_emit",
                         f"{type(exc).__name__}: {exc}")
        except (ImportError, SyntaxError, OSError, ValueError, TypeError,
                KeyError) as exc:  # undo trouble never changes the verdict
            warn("claims_store_abort", f"{type(exc).__name__}: {exc}")
    return rc


def _main_inner() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0

    ws = _resolve_workspace(payload)
    if ws is not None:
        # issue-1005 S8: the reject tail needs the workspace even when
        # the claim never parsed (a lane-gate refusal on an unparsed
        # dispatch still lands its audit row, claim-scoped to the
        # explicit marker the face scopes out) — stash the resolved
        # workspace separately from the claim-scoped attempt face.
        _ATTEMPT["ws_seen"] = ws
    if ws is None:
        # Even with no workspace resolution, MCP prefix gate must still
        # REJECT forbidden namespaces — the prefix is a structural policy,
        # not a workspace-bound concern. Issue #567.
        # issue-1005 S8: this branch's rc=2 faces land NO reject row —
        # with the workspace unresolvable there is genuinely no ledger
        # to write to, and a workspace-less structural refusal cannot
        # feed a per-workspace retry loop anyway.
        try:
            prompt_text = _extract_prompt_text(payload)
        except (AttributeError, TypeError):  # malformed payload -> no-op
            return 0
        claim_id, _proto = _parse_dispatch(prompt_text)
        if claim_id is None:
            return 0
        rc = _mcp_prefix_gate(prompt_text)
        if rc is not None:
            return rc
        # The rack-curation face is WARN-only; it rides the same
        # structural corridor as the prefix gate above.
        _tools_rack_warn(payload, prompt_text)
        return 0

    # #567 SECURITY: MCP prefix gate runs BEFORE activation check — a
    # forbidden MCP namespace is a structural policy violation, NOT a
    # session-level concern. The gate sleeps for nothing else; it must
    # not sleep for `mcp__unknown__*` / `mcp__external__*`. Hooks may not
    # be activated and the prefix must still REJECT.
    prompt_text = _extract_prompt_text(payload)
    claim_id, proto = _parse_dispatch(prompt_text)
    if claim_id is not None:
        _ATTEMPT["ws"], _ATTEMPT["cid"] = ws, claim_id
        rc = _mcp_prefix_gate(prompt_text)
        if rc is not None:
            return rc
        # The rack-curation face rides the same structural corridor
        # (fires pre-activation; unknown agent -> skip) and never blocks.
        _tools_rack_warn(payload, prompt_text)
        # #772 L4: redo-marked prompts overlapping red-team DIFF value
        # strings draw a WARN (never REJECT) — same structural corridor.
        _redo_leak_check(ws, prompt_text, claim_id)

    # issue 208 lane routing — the same structural corridor as the
    # MCP-prefix and tools-rack faces above: a malware-lane-only agent on a
    # non-malware workspace is
    # refused regardless of the dispatch claim-id parse and of activation.
    rc = _lane_gate(payload, prompt_text, ws)
    if rc is not None:
        return rc

    if not _kunglao_active(ws):
        return 0  # kunglao-agent not activated or expired — hooks sleep

    if claim_id is None:
        # #452: visible signal — gate did not recognise the dispatch
        _warn_unparseable(None, proto)
        return 0

    # #447 must-stop at dispatch time, language-independent first:
    #   1. DECLARED — v1 payload `"reversible": false` (the agent states
    #      its intent; no natural-language inference involved)
    #   2. COMMAND GRAMMAR — vmrun delete / git push --force are commands
    #      (finite grammar, enumerable), not prose
    # Fires BEFORE the failure-blocked lookup — an irreversible action in
    # a healthy claim's dispatch is just as irreversible. Single source:
    # references/contracts/agent-three-state-charter.md.
    # #601: the grammar returns its rule id; both faces land in the trace
    # row's matched_rule field (declared face -> declared:reversible_false).
    rule = _must_stop_dispatch(prompt_text)
    if _declared_irreversible(prompt_text) or rule is not None:
        return _warn_must_stop(ws, claim_id, prompt_text, rule)

    # #879: resolve the mission trace BEFORE the decision teeth so excused
    # deviation rows attribute to the chain; allocation is mission-stable
    # (runs/.trace-state.json) so a REJECTed dispatch wastes nothing — the
    # next passing dispatch of the same mission reuses the id.
    trace_id, trace_allocated = _resolve_dispatch_trace(ws, prompt_text)
    # issue-1005 S8: the reject tail attributes the row to the mission
    # chain when this dispatch resolved one (structural faces that exit
    # before this line carry the None face).
    _ATTEMPT["trace"] = trace_id

    blocked = _failure_blocked_ids(ws)
    if claim_id in blocked:
        # INJECT corrective guidance (not hard block — orchestrator can
        # record the analysis and proceed this same turn). The #495 slice
        # keeps its own response; the #496 teeth below never hijack it
        # (a failure-blocked claim is rank-None under check_priority).
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": _gate_verdict(
                    f"dispatch_gate: {claim_id} is failure-blocked - a prior attempt "
                    f"failed and no failure_analysis is recorded. Per SKILL.md "
                    f"'A failed attempt is not a negative result', run:\n"
                    f"  uv run --project {SKILL_DIR} {SKILL_DIR}/scripts/failure_analysis_gate.py {ws} {claim_id}\n"
                    f"answer the 3 questions (method_assumption / assumption_validity / "
                    f"next_method), then re-dispatch - or dispatch a different claim. "
                    f"A failed attempt is evidence the METHOD failed, not that the "
                    f"behavior is absent."
                ),
            }
        }, ensure_ascii=False))
        return 0

    # #602: plan-drift auto-integration — runs BEFORE the existing dispatch
    # block. Drift-severe -> BLOCKED (rc=2); drift-warning -> SATURATED
    # (rc=3); no drift -> None (fall through). NON-FATAL: false-positive is
    # acceptable (operator can re-dispatch). #102: a crash rc takes the
    # observable degrade face (plan_drift_crashed trace row) — trace_id
    # rides so the row attributes to the mission chain.
    # #237 D2: verifier pass-through — a kunglao-redteam / verdict-scorer
    # dispatch for a PROVEN claim IS the flagged UNVERIFIED_EVIDENCE set's
    # remediation; the B1o blocker must allow it, not reject it (the honest
    # path was structurally absent and self-minting became the only exit).
    # Observed, fail-open: the trace row lands in the unified log.
    # D2: resolve ONCE — the drift pass-through and the supply face
    # share the same verifier-remediation exemption (the honest trust
    # path must never be blocked on supply).
    verifier_remediation = _is_verifier_remediation_dispatch(
        ws, claim_id, payload, prompt_text)
    if verifier_remediation:
        _pt_agent = _resolve_dispatch_agent(payload, prompt_text) or "?"
        _emit_trace(ws, "drift_verifier_passthrough", claim_id,
                    f"verifier dispatch allowed through the drift gate "
                    f"(agent={_pt_agent})", trace_id=trace_id)
    else:
        rc = _plan_drift_auto(ws, claim_id, prompt_text, trace_id=trace_id)
        if rc is not None:
            return rc

    # #812 capability-probe gate — the environment's SEPARATE facts are
    # consulted BEFORE the paperwork teeth: a dead-lane dispatch (host
    # frida gone, device root unverified-then-needed) must not burn the
    # supply/hypothesis faces first. execution_surface class (hard);
    # skip/absent facts and infra outages fail open.
    rc = _capability_probe_gate(ws, claim_id, prompt_text,
                                trace_id=trace_id,
                                verifier_remediation=verifier_remediation,
                                payload=payload)
    if rc is not None:
        return rc

    # Supply admission (the floor UNDER the PQ first-dispatch face): the
    # claim must carry >= 1 linked OPEN hypothesis before it reaches
    # dispatch. Teeth on the readable-carrier case; fail-open on carrier
    # outages; asleep for pre-carrier workspaces and verifier dispatches.
    rc = _supply_admission(ws, claim_id, payload, trace_id=trace_id,
                           verifier_remediation=verifier_remediation)
    if rc is not None:
        return rc

    # R2 capability axis: the env floor — a dispatch into a capability the near-time
    # env-state records DOWN is refused before any strategy tooth (the
    # 9x dynamic-trace pathology: known-DOWN, dispatched anyway).
    rc = _lane_capability_gate(ws, claim_id, prompt_text, trace_id=trace_id)
    if rc is not None:
        return rc

    # #109 hypothesis admission — same enforcement layer as must-stop/top1
    # (activated main flow, REJECT-capable). Protocol completeness precedes
    # the value teeth: a dispatch into an empty PQ competitor field is a
    # protocol violation (#412's unguarded back half) and must not burn a
    # top1 deviation trace first. Fail-open on store outages (#103 tiering).
    rc = _hypothesis_admission(ws, claim_id, payload, trace_id=trace_id)
    if rc is not None:
        return rc

    # #496 decision teeth, in order: top-1 first (the most fundamental
    # deviation), then the capability card, then the strategy log on the
    # pass path. Each REJECTs (exit 2) or returns None to fall through.
    rc = _top1_enforcement(ws, claim_id, prompt_text, trace_id=trace_id)
    if rc is not None:
        return rc
    rc = _capability_guard(ws, claim_id, prompt_text, trace_id=trace_id)
    if rc is not None:
        return rc
    # #882 micro-retro: inject the 前车之鉴 block (same-key settlement
    # history) BEFORE the allow-row faces. additionalContext only — the
    # ALLOW path continues below (no early return, so the #879
    # trace_allocated row and the #496 strategy log keep their faces).
    micro = _micro_retro_block(ws, claim_id)
    if micro:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": micro,
            }
        }, ensure_ascii=False))
    # Card A rollout prompt templates: an envelope declaring
    # `prompt_template` renders its group here — the ADDITIVE segment
    # (declared+valid injects; declared+broken takes the hooks/gate_policy
    # format-class face; the field absent is byte-identical). Contract
    # face BEFORE the allow-tail row producers: a demoted verdict means
    # the declared segments never rode and the tail rows must not
    # record a dispatch that lost its declared template.
    rc = _rollout_template_face(ws, claim_id, prompt_text,
                                trace_id=trace_id)
    if rc is not None:
        return rc
    # #567 SECURITY: MCP prefix gate runs BEFORE this point (see main()
    # ordering) — a forbidden MCP namespace is a structural violation,
    # not a session-level concern, so it cannot be deferred to the
    # activated path.
    # #879: first allocation in a mission leaves one durable row (the
    # reuse face is silent — the linkage dispatch row carries the id).
    if trace_allocated:
        _emit_trace(ws, "trace_allocated", claim_id,
                    "mission-stable allocation (envelope trace_id absent "
                    "or format-invalid)", trace_id=trace_id)
    _log_strategy_dispatch(ws, claim_id, prompt_text)
    # issue-1005 S5: the strategic-route declaration rides the same
    # ALLOW tail — the row is the declared face the sampler
    # reconciliation prefers, and an undeclared dispatch lands the
    # honest gap row whose settle-side residual is SURRENDER.
    _log_strategic_declaration(ws, claim_id, prompt_text, trace_id)
    # #773 W3: the policy's admission receipt at the ALLOW tail — the one
    # point every real dispatch passes (fail-open; see _write_plan_receipt).
    _write_plan_receipt(ws, claim_id)
    # #105: THE roi-intents producer — record the declared intent at the
    # dispatch ALLOW tail (all teeth passed, worker not yet started).
    # Fail-open: intent_unparsed event only, never a blocked dispatch.
    _record_dispatch_intent(ws, claim_id, prompt_text, payload)
    # #12 signal stream: the dispatch ALLOW tail is the one point every
    # dispatch passes — land the structured dispatch row (runs/signals.jsonl)
    # the Δ-estimator's events block counts. Fail-open: telemetry never
    # turns an ALLOW into anything else.
    try:
        with scripts_on_path():  # #671 scoped membership
            from signals_stream import append as _signal_append
        _signal_append(ws, "dispatch", claim=claim_id)
    except (ImportError, SyntaxError) as exc:  # a signal never blocks dispatch
        print(f"dispatch_gate: signal-stream append failed ({exc!r})",
              file=sys.stderr, flush=True)
    # dispatch churn counter: the ALLOW tail is the one face every real
    # dispatch passes, so claim dispatch_count accrues HERE (independent
    # of the DLQ failure strikes — those land at completion). Fail-open:
    # a register hiccup never blocks the dispatch.
    if claim_id:
        try:
            with scripts_on_path():  # scoped membership
                import dead_letter as _dl
            _dl.record_dispatch_count(Path(ws), claim_id)
        except (ImportError, SyntaxError, OSError, yaml.YAMLError,
                AttributeError) as exc:  # a counter never blocks
            print(f"dispatch_gate: dispatch-count increment failed "
                  f"({exc!r})", file=sys.stderr, flush=True)
    # UNWAIT: this dispatch targets a worker parked in the wait loop — write
    # the wake signal so its poll loop re-arms it (fire-and-forget, above).
    _write_wait_signal(ws, _resolve_dispatch_agent(payload, prompt_text),
                       claim_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
