#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lib_kunglao.py — kunglao-agent shared library (Phase 2 E2.4).

Consolidates duplicated implementations across hooks:
  - workspace resolution (dispatch_gate._resolve_workspace / worker_pulse._resolve_workspace / worker_budget._resolve_paths)
  - dispatch parsing (v1 canonical JSON envelope — the v0 regex is retired,
    compat-rot sweep 2026-09-29)
  - activation check (dispatch_gate hand-written JSON+expiry vs worker_pulse is_active_strict)

E2.4 criteria: lib singleton behavior-equivalent to each original
implementation — same fixture output, byte-identical diff.

Design: single module imported by all hooks; pure functions, no state.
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

try:  # normal load paths (hook subprocess: script dir; pytest: pythonpath)
    from _path_hygiene import ensure_scripts_path, on_path  # #671 authority
except ImportError:  # by-path exec WITHOUT hooks/ on sys.path — the eight
    # scripts-side _load_worker_lib consumers (convergence_check,
    # backtrack_gate, event_taxonomy, external_kicker, kunglao_status,
    # progress_report, reconcile_workers) load THIS
    # file via spec_from_file_location under "lib_kunglao_hooks"; their
    # subprocess sys.path has scripts/ but not hooks/. Self-bootstrap the
    # authority by path (registered under its canonical name so every
    # later `import _path_hygiene` shares this one instance).
    import importlib.util as _ilu
    _hyg_spec = _ilu.spec_from_file_location(
        "_path_hygiene", Path(__file__).resolve().parent / "_path_hygiene.py")
    _hyg = _ilu.module_from_spec(_hyg_spec)
    sys.modules["_path_hygiene"] = _hyg
    _hyg_spec.loader.exec_module(_hyg)
    ensure_scripts_path = _hyg.ensure_scripts_path
    on_path = _hyg.on_path

# ---- dispatch prefix regex (single source) ----
# v0 protocol RETIRED (compat-rot sweep 2026-09-29, owner ruling D2):
# the legacy "[T<N> tools=a,b] claim C-NN" regex is deleted — the parse
# face accepts the v1 canonical JSON envelope ONLY. SKILL.md declares the
# v0 text prefix replay-only; the sole live producer (blind_gate
# remediation prose) emits v1.

# v1 protocol marker — find the JSON object containing the
# "kunglao_dispatch" key. We grab the surrounding braces by scanning
# forward for balanced `{`/`}` rather than relying on a non-greedy
# capture (which fails on nested dicts/lists in v1 payloads).
DISPATCH_JSON_START_RE = re.compile(
    r"\{\s*\"kunglao_dispatch\"\s*:",
)

DISPATCH_PROTOCOL_VERSION = 1
# v2 (issue #539 WS1): the external-SMDP action tuple rides the envelope —
# action_type (the policy's chosen act, incl. distill/recall meta-actions),
# context_recipe, verification_mode, branch_budget, control. v1 envelopes
# stay first-class: every v2 field defaults on a v1 read (back-fill, never
# reject). The 4-dim arm key (family|recipe|verif|tier) is DERIVED, not
# carried — tier already rides the envelope.
DISPATCH_PROTOCOL_VERSIONS = (1, 2)
ACTION_TYPES = ("dispatch", "verify", "recall-history", "distill-online",
                "distill-hybrid", "replan", "rollback", "stop",
                # WS4 (#546): the discovery-layer move — obstacles reach
                # K + tried arms collapsed => generate novel hypotheses
                # outside the failed set (verifier-gated admission)
                "expand")
CONTEXT_RECIPES = ("minimal", "facts_snapshot", "facts_anti_hints",
                   "full_recall")
VERIFICATION_MODES = ("none", "replay_probe", "oracle_case", "red_team")


def envelope_v2_defaults(payload: dict) -> dict:
    """The v2 action fields with their schema defaults — the ONE face
    every consumer reads the action tuple through (kwargs-drift guard).

    #804 de-compat: this used to be the v1-envelope BACK-FILL (a legacy
    shape silently served); it is now the schema-default reader only —
    an envelope missing the v2 fields is a LOUD emitter defect (the
    battery warns naming the gaps), never a supported input shape."""
    return {
        "action_type": str(payload.get("action_type") or "dispatch"),
        "context_recipe": str(payload.get("context_recipe")
                              or "facts_snapshot"),
        "verification_mode": str(payload.get("verification_mode")
                                 or "none"),
        "branch_budget": (payload.get("branch_budget")
                          if isinstance(payload.get("branch_budget"), dict)
                          else {}),
        "control": str(payload.get("control") or "continue"),
    }


# ---- #567 SECURITY: MCP tool prefix enforcement (single source) ----
# Only mcp__kunglao__* is sanctioned in this workspace. Any other MCP
# namespace (mcp__unknown__, mcp__external__) is rejected at the dispatch
# gate with rc=2 — the same posture as HOST_FORBIDDEN_TOOLS in
# hooks/worker_budget.py (exact-name deny-list); the MCP gate extends that
# posture to prefix-based matching. Adding a new namespace requires
# deleting this entry, never bypassing the check.
MCP_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "mcp__unknown__",
    "mcp__external__",
)


def check_mcp_prefix(tool_name: str) -> tuple[bool, str | None]:
    """Return (allowed, reason) for a tool name under the MCP prefix gate.

    - mcp__kunglao__*       -> (True, None)
    - mcp__unknown__*       -> (False, reason naming the offender)
    - mcp__external__*      -> (False, reason naming the offender)
    - empty / non-MCP name  -> (True, None) (the helper only governs MCP)
    - substring trap        -> NOT triggered: match is startswith on the
      literal prefix tuple, so `mcp__kunglao_unknown__foo` passes.
    """
    if not tool_name:
        return True, None
    for prefix in MCP_FORBIDDEN_PREFIXES:
        if tool_name.startswith(prefix):
            return False, (
                f"MCP prefix {prefix!r} is forbidden by issue #567 — only "
                f"mcp__kunglao__* is sanctioned in this workspace; "
                f"got {tool_name!r}"
            )
    return True, None


def _balanced_json_at(text: str, start: int) -> int:
    """Return the index just past the balanced JSON object that starts at
    `start` (must point at '{'). Tracks strings + escaped chars so braces
    inside strings don't fool the counter."""
    depth = 0
    in_str = False
    escape = False
    i = start
    while i < len(text):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1  # unbalanced


def _envelope_payload(text: str) -> dict | None:
    """The `kunglao_dispatch` payload dict, or None (the ONE parse face)."""
    m = DISPATCH_JSON_START_RE.search(text)
    if not m:
        return None
    end = _balanced_json_at(text, m.start())
    if end < 0:
        return None
    try:
        payload_obj = json.loads(text[m.start():end])
    except (json.JSONDecodeError, ValueError):
        return None
    payload = payload_obj.get("kunglao_dispatch")
    return payload if isinstance(payload, dict) else None


def dispatch_protocol_version(text: str) -> int | None:
    """The envelope version (1 or 2), or None when no valid envelope.

    v2 is the action-tuple envelope; read_targets enforcement is
    version-scoped: v1 stays advisory, v2 is a hard gate.
    """
    payload = _envelope_payload(text)
    if payload is None:
        return None
    try:
        version = int(payload.get("version", 0))
    except (TypeError, ValueError):
        return None
    return version if version in DISPATCH_PROTOCOL_VERSIONS else None


def dispatch_authorization(text: str) -> dict | None:
    """The envelope's `authorization` block, or None when absent/malformed.

    The orchestrator copies `task_spec.authorization` verbatim into the
    dispatch; a dispatch without the block is not authorized. This is the
    ONE read face for that field — the scope decision itself lives in
    `rlvr.authorization` (exact match, fail closed).
    """
    payload = _envelope_payload(text)
    if payload is None:
        return None
    block = payload.get("authorization")
    return block if isinstance(block, dict) else None


def dispatch_prompt_template(text: str) -> dict | None:
    """The envelope's `prompt_template` block, or None when absent or
    not a mapping. The ONE read face for the declared rollout prompt
    template reference (the Card A templates face renders it at the
    dispatch gate's ALLOW tail) — mirrors dispatch_authorization's
    read posture."""
    payload = _envelope_payload(text)
    if payload is None:
        return None
    block = payload.get("prompt_template")
    return block if isinstance(block, dict) else None



def parse_dispatch_json(text: str) -> tuple[int, list[str], str | None, dict | None]:
    """Parse the dispatch JSON envelope.

    Returns (tier, tools, claim_id, raw_metadata). (0, [], None, None) on
    failure — the recognized protocol versions are v1 and v2.
    """
    payload = _envelope_payload(text)
    if payload is None:
        return (0, [], None, None)
    if int(payload.get("version", 0)) not in DISPATCH_PROTOCOL_VERSIONS:
        return (0, [], None, None)
    claim_id = payload.get("claim")
    tier = int(payload.get("tier", 0))
    if not isinstance(claim_id, str) or not re.fullmatch(r"C-\d+", claim_id):
        return (0, [], None, None)
    if tier not in (1, 2, 3):
        return (0, [], None, None)
    raw_tools = payload.get("tools") or []
    if not isinstance(raw_tools, list):
        raw_tools = []
    tools = [str(t).strip() for t in raw_tools if str(t).strip()]
    meta = {k: v for k, v in payload.items()
            if k not in ("version", "claim", "tier", "tools")}
    return (tier, tools, claim_id, meta)


def parse_dispatch(text: str) -> tuple[int, list[str], str | None]:
    """Parse a v1 dispatch envelope -> (tier, tools, claim_id).

    (0, [], None) if absent. The v0 text prefix is RETIRED (compat-rot
    sweep 2026-09-29): only the v1 canonical JSON envelope is recognized;
    historical v0 rows in runs/logs are workspace data (replay-read by
    substring, never through this face)."""
    v1 = parse_dispatch_json(text)
    return (v1[0], v1[1], v1[2])


# ---- read_targets advisory: coordinates-first dispatch ---------------------
# The orchestrator resolves each task target BEFORE dispatch (GitNexus
# context / rg -n) and records path + (symbol or lines) in the v1
# envelope, together with the re-anchor strategy the worker follows when
# the coordinates no longer match at execution time (a revised file moves
# them). Phase 1 is ADVISORY: the hook logs the status and never rejects.
# The fallback covers TWO orthogonal failure classes, declared separately:
#   locate failure    — the file/range no longer matches (revised file,
#                       moved heading, deleted path): mechanical re-anchor
#                       via `read_fallback` (symbol-first / heading-first)
#                       or stop with a GAP (exact-or-gap).
#   relevance failure — the coordinates READ FINE but the content does not
#                       address the current question/scenario: no mechanical
#                       rule can resolve this, so `relevance_fallback`
#                       delegates the decision to the worker's LLM
#                       (semantic-decide): revise the plan, request a
#                       corrected target, or record the GAP with its
#                       reasoning — never keep searching.
READ_FALLBACKS = ("symbol-first", "heading-first", "exact-or-gap")
READ_RELEVANCE_FALLBACKS = ("semantic-decide",)
DEFAULT_RELEVANCE_FALLBACK = "semantic-decide"
READ_TARGETS_OPT_OUT_RE = re.compile(
    r"^\s*none\s*\(.*reasoning:", re.IGNORECASE | re.DOTALL)
#: Size cap for the line-count check. Above it the file is not read at all
#: (fail-open): a dispatch hook must never block on a giant file.
READ_TARGET_MAX_BYTES = 2 * 1024 * 1024


def _read_target_path_errors(where: str, path: str, lines, item: dict,
                             workspace: str | Path | None) -> list[str]:
    """Containment, existence and line-count checks for one target.

    A path escaping the workspace (absolute, ``../``, or a symlink pointing
    outside) or a non-regular file is reported, never read. The line-count
    check is fail-open above ``READ_TARGET_MAX_BYTES`` — a dispatch hook
    must not block on a giant file.
    """
    if workspace is None:
        return []
    root = Path(workspace).resolve()
    try:
        target = (root / path).resolve()
        target.relative_to(root)
    except (OSError, ValueError):
        return [f"{where}: path escapes the workspace: {path}"]
    if item.get("missing") is True:
        return []
    if not target.exists():
        return [f"{where}: path does not exist: {path}"]
    if not target.is_file():
        return [f"{where}: path is not a regular file: {path}"]
    if lines is None:
        return []
    try:
        if target.stat().st_size > READ_TARGET_MAX_BYTES:
            return []
        n_lines = len(target.read_text(
            encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return []
    if lines[1] > n_lines:
        return [f"{where}: lines end {lines[1]} > file length {n_lines}"]
    return []


def _read_target_errors(item, idx: int,
                        workspace: str | Path | None) -> list[str]:
    """One target's shape + consistency errors (empty list = valid)."""
    where = f"read_targets[{idx}]"
    if not isinstance(item, dict):
        return [f"{where}: target must be an object"]
    path = item.get("path")
    if not isinstance(path, str) or not path.strip():
        return [f"{where}: path is required (non-empty string)"]
    symbol = item.get("symbol")
    lines = item.get("lines")
    has_symbol = isinstance(symbol, str) and bool(symbol.strip())
    has_lines = isinstance(lines, (list, tuple))
    errors: list[str] = []
    if has_symbol == has_lines:
        errors.append(
            f"{where}: exactly one of `symbol` or `lines` is required")
        has_lines = False
    elif has_lines and (
            len(lines) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool)
                       for n in lines)
            or lines[0] < 1 or lines[1] < lines[0]):
        errors.append(
            f"{where}: lines must be [start, end] with 1 <= start <= end")
        has_lines = False
    if item.get("why") is not None and not isinstance(item.get("why"), str):
        errors.append(f"{where}: why must be a string when present")
    errors.extend(_read_target_path_errors(
        where, path, lines if has_lines else None, item, workspace))
    return errors


def _read_fallback_errors(meta: dict) -> list[str]:
    """The two fallback halves: locate (required) + relevance (optional)."""
    errors: list[str] = []
    fallback = meta.get("read_fallback")
    if fallback is None:
        errors.append("read_fallback is required with read_targets "
                      f"(one of {', '.join(READ_FALLBACKS)})")
    elif not isinstance(fallback, str) or fallback not in READ_FALLBACKS:
        errors.append(f"read_fallback must be one of {', '.join(READ_FALLBACKS)}")
    relevance = meta.get("relevance_fallback")
    if relevance is not None and (
            not isinstance(relevance, str)
            or relevance not in READ_RELEVANCE_FALLBACKS):
        errors.append("relevance_fallback must be one of "
                      f"{', '.join(READ_RELEVANCE_FALLBACKS)}")
    return errors


def read_targets_status(meta: dict | None,
                        workspace: str | Path | None = None
                        ) -> tuple[str, list[str]]:
    """Validate the advisory ``read_targets`` block -> (status, errors).

    Status: ``not_dispatch`` (no v1 envelope — ``parse_dispatch_json``
    returned ``None``), ``missing`` (envelope without the key), ``opt_out``
    (``none (reasoning: ...)``), ``ok``, or ``malformed`` (defects listed
    in ``errors``).

    The pair (coordinates, fallback rule) is the contract: coordinates
    without a failure rule are reported as malformed — a worker that
    cannot re-anchor falls back to an unbounded tree search, which is the
    behaviour this block exists to retire.
    """
    if meta is None:
        return ("not_dispatch", [])
    raw = meta.get("read_targets")
    if raw is None:
        return ("missing", [])
    if isinstance(raw, str):
        if READ_TARGETS_OPT_OUT_RE.match(raw):
            return ("opt_out", [])
        return ("malformed",
                ["read_targets must be a list of target objects or "
                 "`none (reasoning: ...)`"])
    if not isinstance(raw, list) or not raw:
        return ("malformed", ["read_targets must be a non-empty list"])
    errors = [e for idx, item in enumerate(raw)
              for e in _read_target_errors(item, idx, workspace)]
    errors.extend(_read_fallback_errors(meta))
    return ("ok" if not errors else "malformed", errors)


# ---- blind read-target authorization (the barrier's EXEMPT set) -----------
# A blind-class dispatch (red-team / settler) may declare the producer
# faces it is AUTHORIZED to read: the attack targets the act verifies
# against. The declared paths become the read barrier's per-act exempt
# set; everything undeclared stays behind the wall, and the policy
# learning faces are never exemptable (they live outside any envelope).
# `blind_scope: raw-evidence-only` is the explicit pure-blind declaration
# — it strips the exemption entirely; the DEFAULT is
# read-targets-authorized.

#: the pure-blind declaration value: no declared path exempts anything
BLIND_SCOPE_RAW_EVIDENCE_ONLY = "raw-evidence-only"


def read_target_paths(meta: dict | None) -> tuple[str, ...]:
    """The normalized (case-folded, workspace-relative posix) paths the
    dispatch envelope's ``read_targets`` authorize, in declaration order,
    deduplicated. Empty tuple when the envelope declares no usable
    exemption: no meta, absent/shape-broken block, the ``none (reasoning:
    ...)`` opt-out, or the pure-blind ``blind_scope`` declaration (which
    outranks any declared paths). Malformed items and workspace-escaping
    paths are dropped, never honored — the exemption can only ever
    SHRINK relative to what the gate validated. Path normalization is
    the ``./``-strip + ``/``-trim shape ``rt_read_barrier._norm_rel``
    uses, so a declared path and a read target land on one comparable
    form."""
    if not isinstance(meta, dict):
        return ()
    scope = str(meta.get("blind_scope") or "").strip().lower()
    if scope == BLIND_SCOPE_RAW_EVIDENCE_ONLY:
        return ()
    raw = meta.get("read_targets")
    if not isinstance(raw, list):
        return ()
    out: list[str] = []
    for item in raw:
        path = item.get("path") if isinstance(item, dict) else None
        if not isinstance(path, str) or not path.strip():
            continue
        s = str(path).replace("\\", "/").strip()
        while s.startswith("./"):
            s = s[2:]
        s = s.strip("/")
        if not s or ".." in s.split("/"):
            continue
        out.append(s.lower())
    return tuple(dict.fromkeys(out))


def is_blind_class_agent(agent: str) -> bool:
    """True when an agent NAME belongs to a blind class (the red-team or
    settler families — the two families the read barrier arms on). The
    verdict-scorer is deliberately NOT blind-class: it is a scorer
    corridor, not a barriered act."""
    low = str(agent or "").lower()
    return (any(m in low for m in SETTLER_AGENT_MARKERS)
            or any(m in low for m in REDTEAM_AGENT_MARKERS))


# ---- #237 D2/H1: verifier-remediation dispatch identity (single source) ----

# Verifier-class agents (the #57 blind_gate VERIFIER_AGENT_MARKERS set).
# A dispatch targeting one of these for a PROVEN claim IS the flagged
# UNVERIFIED_EVIDENCE set's remediation; both hook faces that ride
# PreToolUse:Agent (dispatch_gate's drift blocker, worker_budget's drift
# gate) must agree on that identity or the honest path deadlocks again.
VERIFIER_REMEDIATION_AGENTS = ("kunglao-redteam", "verdict-scorer")

# Agent-family markers for the verifier-role dispatch distinction (the
# single source; rt_read_barrier consumes these for its blind-read
# barrier). Verifier-role is role-only — unlike the remediation predicate
# it does not require a PROVEN claim.
REDTEAM_AGENT_MARKERS = ("kunglao-redteam", "redteam", "red-team", "red_team")
SETTLER_AGENT_MARKERS = ("kunglao-settler", "settler")
VERIFIER_ROLE_AGENTS = (VERIFIER_REMEDIATION_AGENTS
                        + REDTEAM_AGENT_MARKERS + SETTLER_AGENT_MARKERS)


def is_verifier_role_agent(agent: str) -> bool:
    """True when an agent NAME belongs to the verifier role (red-team /
    verdict-scorer / settler families). Role-only — no claim-status
    intersection."""
    low = str(agent or "").lower()
    return any(m in low for m in VERIFIER_ROLE_AGENTS)


def is_verifier_role_dispatch(payload: dict, prompt_text: str = "") -> bool:
    """Role-only check: a dispatch to a red-team / verdict-scorer / settler
    agent never rides the producer dispatch transaction (no
    OPEN->IN_PROGRESS claim flip, no launch stash, no producer committed
    dispatch count)."""
    return is_verifier_role_agent(
        resolve_dispatch_agent(payload or {}, prompt_text or "") or "")


def resolve_dispatch_agent(payload: dict, prompt_text: str) -> str | None:
    """Dispatched agent identity from the Agent tool payload or v1 meta.

    #237 H1 single source: hooks/dispatch_gate._resolve_dispatch_agent (the
    D2 verifier pass-through face) and hooks/worker_budget_sinks.pre_check
    (the #461 corroboration row) MUST agree on the agent identity for one
    payload — the row's `agent=` marker is what plan_drift_detector's D3
    log corroboration matches, so a resolver split resurrects the deadlock
    for whichever payload shape the row face fails to resolve.

    Probe order: tool_input.subagent_type (Claude Code's native Agent tool
    shape) -> tool_input.name -> v1 dispatch meta.agent. None when no
    candidate carries a non-blank string.
    """
    tool_input = payload.get("tool_input") or {}
    if isinstance(tool_input, dict):
        for key in ("subagent_type", "name"):
            v = tool_input.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
    _, _, _claim_id, meta = parse_dispatch_json(prompt_text or "")
    if isinstance(meta, dict):
        v = meta.get("agent")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def is_verifier_remediation_dispatch(ws, claim_id: str,
                                     payload: dict | None = None,
                                     prompt_text: str = "") -> bool:
    """#237 D2: True when the dispatch targets a verifier-class agent for a
    PROVEN claim.

    PROVEN is the UNVERIFIED_EVIDENCE precondition (the class fires only
    for PROVEN claims), so the register status is the cheap intersection
    test with the flagged set — no detector re-run in-process. A verifier
    dispatch for a non-PROVEN claim is ordinary traffic and stays under
    the drift gates. Register-unreadable -> False (fail-closed to the
    legacy gate behavior).
    """
    agent = resolve_dispatch_agent(payload or {}, prompt_text or "") or ""
    if not any(m in agent for m in VERIFIER_REMEDIATION_AGENTS):
        return False
    try:
        reg = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            yaml.YAMLError, RecursionError) as exc:
        # register unreadable -> no pass-through (the legacy gate applies)
        warn("is_verifier_remediation_dispatch", f"{type(exc).__name__}: {exc}")
        return False
    target = next((c for c in (reg.get("claims") or [])
                   if c.get("id") == claim_id), None)
    return ((target or {}).get("status") or "").upper() == "PROVEN"


# ---- #249: STALLED remedy-exemption identity (single source) ----

# The remedy-declared dispatch marker. A dispatch prompt carrying this line
# declares "I am the convergence gate's own prescribed remedy" — admitted ONLY
# in intersection with detector state (the stuck set / the minted frontier),
# never on the marker alone. convergence_health's STALLED and SPINNING
# action prose prints the same literal; the cross-face sync is pinned by
# tests/test_stalled_remedy_249.py (scripts/ must not import the hooks twin,
# so the constant is duplicated there with a pinning test — same posture as
# the #237 H1 agent markers before lib became their single source).
STALLED_REMEDY_MARKER = "remedy: decompose"

# Escalation: the admit telemetry action row the rc=1 and rc=2 faces append
# for EVERY admitted remedy dispatch; the detector's stalled_state counts
# consecutive cycles from these rows, and at depth
# >= STALLED_REMEDY_MAX_DEPTH the follow-through channel closes (channel A
# stays open, bounded by the plan/zerooutput battery) — repeated remedy
# cycles escalate toward the human face instead of mint-looping.
STALLED_REMEDY_ADMIT_ACTION = "stalled_remedy_admitted"
STALLED_REMEDY_MAX_DEPTH = 2


def is_stalled_remedy_dispatch(ws, claim_id, payload=None, prompt_text="",
                               stuck_ids=None, flatlined_open_ids=None,
                               remedy_depth=0) -> bool:
    """True when the dispatch IS the convergence gate's own prescribed
    remedy, at the STALLED or the SPINNING face. A dispatch-prompt
    declaration (the marker, here) intersected with DETECTOR STATE — never
    the declaration alone, never the state without a declared purpose.

    Two narrow channels, both marker-gated:
      A. remedy-declared: the target claim is in the STUCK set (dispatched
         but flat) — the diagnosis / decomposition-execution dispatch the
         verdict's action prescribes.
      B. minted follow-through: the target claim is ABSENT from the
         flatlined trailing open set AND register-OPEN AND its depends_on
         references a STUCK claim — mint provenance read from the same
         register row (the issue-234 siblings and the issue-241 splits
         both depend_on their stuck parent; operator-agnostic on THAT
         pin). A fresh unrelated OPEN claim — even a marked one — is NOT
         the split's output and is refused (review round-1 HIGH: ->OPEN
         registration is ungated, so "register-OPEN + fresh" alone would
         admit self-minted work).

    Remedy-depth escalation: remedy_depth >= STALLED_REMEDY_MAX_DEPTH
    (consecutive admitted cycles on this stuck episode, counted by
    convergence_health.stalled_state from the admit telemetry rows)
    closes channel B — repeated cycles narrow the exemption to channel A
    and escalate to the human face instead of mint-looping.

    Fail-closed: blank claim id, unreadable register, empty flatline set,
    or no stuck parent -> False (the legacy block applies). Scope: the
    CALLER (the worker_budget rc=1 / rc=2 faces) guarantees the STALLED or
    SPINNING verdict; both faces share this predicate, channels and depth
    cap. `payload` is accepted for signature
    symmetry with the #237 predicate (any agent class may carry the
    remedy; no payload read today).
    """
    if STALLED_REMEDY_MARKER not in (prompt_text or ""):
        return False
    cid = str(claim_id or "").strip()
    if not cid:
        return False
    stuck = set(stuck_ids or [])
    if cid in stuck:
        return True  # channel A (never depth-gated: bounded by the battery)
    flat = set(flatlined_open_ids or [])
    if not flat or cid in flat:
        return False
    if int(remedy_depth or 0) >= STALLED_REMEDY_MAX_DEPTH:
        return False  # escalation: follow-through channel closed
    try:
        reg = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            yaml.YAMLError, RecursionError) as exc:
        # register unreadable -> no pass-through (the legacy block applies)
        warn("is_stalled_remedy_dispatch", f"{type(exc).__name__}: {exc}")
        return False
    target = next((c for c in (reg.get("claims") or [])
                   if isinstance(c, dict) and c.get("id") == cid), None)
    if target is None or str(target.get("status") or "").upper() != "OPEN":
        return False
    deps = {str(d).strip() for d in (target.get("depends_on") or [])}
    return bool(deps & stuck)  # channel B: mint provenance -> a stuck parent


# ---- workspace resolution (single source) ----
def resolve_workspace(payload: dict) -> Path | None:
    """Resolve the kunglao-agent workspace from a hook payload.

    Candidates (first match wins):
      1. payload['workspace'] if it has analysis_state.txt
      2. payload['cwd'] (and its child 'malware-analysis-workspace')
      3. cwd if it has analysis_state.txt
    Returns None if no candidate resolves.
    """
    def _is_ws(p: Path) -> bool:
        return (p / "analysis_state.txt").exists()

    cands: list[Path] = []
    for key in ("workspace", "cwd"):
        v = payload.get(key)
        if v:
            p = Path(v)
            cands.extend([p, p / "malware-analysis-workspace"])
    cands.append(Path.cwd())
    for c in cands:
        if _is_ws(c):
            return c
    return None


def resolve_workspace_canonical(payload: dict) -> Path | None:
    """#865 single source for hooks-side workspace resolution.

    Replaces the three inline copies (dispatch_gate._resolve_workspace /
    env_check_gate._resolve_workspace / recall_inject._resolve_workspace)
    that drifted apart — 2/3 of them hardcoded the sibling directory name
    and stopped honoring the env manifest layout. Probe order matches
    the post-#450 dispatch_gate implementation byte-for-byte (so the
    delegation is fixture-equivalent, not merely name-equivalent):

      1. `<cwd>/<layout.workspace_dir>` if it carries layout.claim_register
      2. `cwd` if it carries layout.claim_register
      3. None

    The two pre-existing private copies diverged in two ways:
      * env_check_gate + recall_inject bypassed `_env_layout` entirely,
        so a manifest-declared `layout.workspace_dir = "research"` was
        silently ignored (B2 substance CONFIRMED in audit).
      * docstrings claimed 'same resolution as dispatch_gate.py' but
        the inline bodies were byte-for-byte identical to each other
        (and to a stale dispatch_gate pre-#450 snapshot) — drift was
        invisible until the manifest fix landed (B3 drift CONFIRMED).

    Returns None (matches the inline behavior) when no candidate carries
    the claim-register sentinel — callers fall through to their own
    guidance path. `_env_layout` already does scoped membership (#671):
    the env_manifest import happens under `on_path(scripts_dir)` even
    when called repeatedly in the same process; tests and embedders do
    not leak sys.path entries.
    """
    cwd = Path(payload.get("cwd") or payload.get("workspace") or ".")
    layout = _env_layout(cwd)
    for base in [cwd / layout.workspace_dir, cwd]:
        if (base / layout.claim_register).exists():
            return base
    return None


# ---- activation check (single source) ----
def is_active(ws: Path, hook_name: str, ttl_minutes: int = 30) -> bool:
    """Check kunglao-agent activation with ONE semantic (strict).

    Returns True only if: .hook_state.json exists AND expires_at is in the
    future AND hook_name is in the active set (or set is empty = all active).
    Missing state file = NOT active (strict default; legacy permissive
    default is removed).
    """
    state_file = ws / ".hook_state.json"
    if not state_file.exists():
        return False
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        from kunglao_log import warn  # noqa: PLC0415 — the canonical face
        warn("activation_state_read",
             f"{type(exc).__name__}: {exc} — reads as NOT active")
        return False
    expires = state.get("expires_at", "")
    try:
        exp = datetime.fromisoformat(expires.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False
    if datetime.now(timezone.utc) >= exp:
        return False
    active = state.get("active", {})
    if isinstance(active, dict):
        hook_set = active.get("hooks", [])
    else:
        hook_set = active
    return hook_name in hook_set or not hook_set


# ---- worker-status protocol — THE single parse point (issue #37 → #444) ----
# Wire format (agents/kunglao-worker.md rule #4; append-only log):
#   "[ts] step: ... | status: in-progress"   (pipe-embedded)
#   "status: done"                            (dedicated line)
# Rule: the LAST `status:` token in the file wins. This module is the ONLY
# place in the repo that implements this parse (#444 AC-1, enforced by
# tests/test_worker_liveness_protocol.py). Every other module —
# convergence_check, worker_pulse, external_kicker,
# event_taxonomy, kunglao_status, reconcile_workers — is a CONSUMER via
# parse_worker_status(_tokens) / scan_active_workers / iter_worker_states.
# Pre-#444 these were byte-for-byte mirrors of
# scripts/convergence_check.py:_scan_active_workers (the #37 approach); a
# mirror is still two copies — #444 made this the one implementation and the
# scripts side delegate (importlib by path, unique name lib_kunglao_hooks,
# the external_kicker.should_kick precedent: bare `import lib_kunglao` is
# ambiguous under pytest because bare names resolve by path order).

# #597: the stuck threshold comes from scripts/liveness_policy.py (THE
# single source for liveness minutes). hooks/ runs with its own dir at
# sys.path[0], so scripts/ membership is ensured first via the hygiene
# authority — idempotent and position-stable (missing module = broken
# install, not a degraded mode — hooks/ and scripts/ ship together, #444
# posture). #671: was a literal existence check + bare insert.
ensure_scripts_path()
from liveness_policy import DEAD_WORKER_MINUTES, STUCK_MINUTES  # noqa: E402

# #607: statuses that END a worker's liveness. Anything else — including
# unknown tokens (planning/preflight) and None — counts as active: an
# invisible worker is worse than an extra slot (claim black-hole, #607).
# #244: dismissed (settlement-confirmed dismissal via a `stop` wait signal)
# and unscheduled (wait self-kill) end liveness like the other terminals —
# both are scheduling outcomes, not work failures.
TERMINAL_WORKER_STATUSES = frozenset(
    {"done", "failed", "blocked", "error", "dismissed", "unscheduled"})

# A worker that delivered its claim and is ALIVE awaiting the next dispatch:
# a real sleep-poll wait state whose status file is re-appended every poll,
# so the file mtime IS the heartbeat. NOT terminal (the worker can be
# re-armed by a fresh dispatch signal) and NOT active (it holds no claim and
# must not jam the capacity gate) — scan_active_workers exempts it and
# scan_waiting_workers lists it.
WAITING_WORKER_STATUS = "waiting"

WORKER_STATUS_RE = re.compile(r"status:\s*(\S+)")

# W-15 artifact declarations (#444): workers list deliverable paths on
# `artifacts:` lines (dedicated line OR pipe-embedded, both shapes legal —
# same duality as the status token). `artifacts: none` is the explicit
# zero-file declaration (a W-15 failure: files are the deliverable).
ARTIFACTS_RE = re.compile(
    r"(?:^|\|)\s*artifacts?\s*:\s*([^|\n]+)", re.IGNORECASE | re.MULTILINE)
_NO_ARTIFACTS_MARKERS = frozenset({"none", "-", "(none)"})

# K2 sedimentation declarations (#762): same line-shape duality, SAME token
# grammar as artifacts (`none`/`-`/`(none)` = explicit no-note marker,
# exempt below). The owed-NESS of a note is NOT adjudicated here — that is
# the Stop gate's notes_due face (D5 division: this layer only enforces
# "a declared reference must be real", W-15 law).
NOTES_RE = re.compile(
    r"(?:^|\|)\s*notes\s*:\s*([^|\n]+)", re.IGNORECASE | re.MULTILINE)

# J4 recall feedback (#761): verdict whitelist + optional term scope in
# parens — `recall_useful: yes` or `recall_useful: misleading(risk control,
# memory-layout)`. Same pipe-embedded duality as artifacts/notes. The parse
# point stays HERE (single canonical parse, #444 AC-1); references_recall's
# statistics face imports these helpers.
RECALL_USEFUL_RE = re.compile(
    r"recall_useful:\s*([A-Za-z]+)\s*(?:\(([^)]*)\))?", re.MULTILINE)
RECALL_VERDICTS = frozenset({"yes", "no", "misleading"})


def parse_declared_recall_useful(text: str) -> str | None:
    """Orchestrator-facing recall-usefulness verdict from the DONE line
    (#761 J4). Whitelisted tokens only; the LAST line wins (append-only
    log). Unknown/absent -> None."""
    verdict = None
    for m in RECALL_USEFUL_RE.finditer(text):
        v = m.group(1).lower()
        if v in RECALL_VERDICTS:
            verdict = v
    return verdict


def parse_recall_feedback(text: str) -> tuple[str | None, list[str]]:
    """Finer-grained face of the same last ``recall_useful:`` line: (verdict,
    scoped dictionary terms). Terms are lowercase-deduped order-preserved;
    no parenthetical scope -> ([], the verdict attaches to no dictionary term
    and is NOT counted toward term demotion)."""
    verdict: str | None = None
    terms: list[str] = []
    for m in RECALL_USEFUL_RE.finditer(text):
        v = m.group(1).lower()
        if v not in RECALL_VERDICTS:
            continue
        verdict = v
        raw = m.group(2) or ""
        for tok in raw.split(","):
            t = tok.strip().lower()
            if t and t not in terms:
                terms.append(t)
    return verdict, terms


def parse_worker_status_tokens(text: str) -> list[str]:
    """All ``status:`` tokens in file order, lowercased.

    Empty list = the file has no status line (not active, not delivered).
    Consumers needing first-vs-last semantics (event_taxonomy worker_started)
    read tokens[0]/tokens[-1]; liveness is always the LAST token.
    """
    out = []
    for line in text.splitlines():
        m = WORKER_STATUS_RE.search(line)
        if m:
            out.append(m.group(1).lower())
    return out


def parse_worker_status(text: str) -> str | None:
    """The liveness token: the LAST ``status:`` line wins (append-only log)."""
    tokens = parse_worker_status_tokens(text)
    return tokens[-1] if tokens else None


def parse_declared_artifacts(text: str) -> list[str]:
    """Declared deliverable paths from ``artifacts:`` lines
    (comma/semicolon/whitespace separated, order preserved, deduped).
    [] = legacy file without declarations (W-15-exempt, #444 migration compat).
    """
    out: list[str] = []
    for m in ARTIFACTS_RE.finditer(text):
        for tok in re.split(r"[,;\s]+", m.group(1).strip()):
            if tok and tok not in out:
                out.append(tok)
    return out


def parse_declared_notes(text: str) -> list[str]:
    """Declared durable-result-note paths from ``notes:`` lines (#762 K2).

    Same grammar as parse_declared_artifacts (comma/semicolon/whitespace
    split, order preserved, deduped); ``notes: none`` and friends normalize
    to []. Lives at THE single worker-status parse point per #444 AC-1."""
    out: list[str] = []
    for m in NOTES_RE.finditer(text):
        for tok in re.split(r"[,;\s]+", m.group(1).strip()):
            if (tok and tok.lower() not in _NO_ARTIFACTS_MARKERS
                    and tok not in out):
                out.append(tok)
    return out


def _env_layout(ws: Path):
    """#450: layout conventions from scripts/env_manifest.py (the layout
    single source — the .wt-*/malware-analysis-workspace/runs literals
    used to live inline here). Missing module = broken install, not a
    degraded mode (#444 posture: hooks/ and scripts/ ship together)."""
    scripts_dir = Path(__file__).resolve().parent.parent / "scripts"
    try:
        with on_path(scripts_dir):  # #671 scoped membership
            import env_manifest
    except ImportError as exc:
        raise RuntimeError(
            f"env manifest module missing: {scripts_dir / 'env_manifest.py'} — "
            "hooks/ and scripts/ ship together; reinstall the kunglao-agent "
            "skill") from exc
    return env_manifest.layout_conventions(ws)


def iter_worker_states(workspace: Path) -> list[dict]:
    """One row per worker-status file (single read each), across the canonical
    scan targets: workspace ``runs/`` PLUS every worker-worktree ``runs/``
    (v1.9.13 worktree isolation: worker state lives in each worker's own
    worktree). OSError on glob/read/stat skips that file. ``root`` is the
    workspace the file's declared artifacts resolve against (main root, or
    that worktree's workspace root). #450: the names come from the env
    manifest layout (absent manifest → the pre-#450 defaults, scan targets
    unchanged)."""
    ws = Path(workspace)
    layout = _env_layout(ws)
    roots = [ws]
    try:
        pattern = (f"{layout.worker_worktree_glob}/"
                   f"{layout.worker_worktree_marker}")
        for wt in ws.parent.glob(pattern):
            root = wt.parent / layout.workspace_dir
            if (root / layout.runs_dir).exists():
                roots.append(root)
    except OSError as exc:
        warn("iter_worker_states", f"{type(exc).__name__}: {exc}")
    states = []
    for root in roots:
        runs = root / layout.runs_dir
        if not runs.exists():
            continue
        for p in runs.glob("worker-status-*.md"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
                mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
            except OSError:
                continue
            tokens = parse_worker_status_tokens(text)
            states.append({
                "file": p,
                "root": root,
                "status": tokens[-1] if tokens else None,
                "mtime": mtime,
                "artifacts": parse_declared_artifacts(text),
                "notes": parse_declared_notes(text),  # #762 K2 sedimentation refs
                "recall_useful": parse_declared_recall_useful(text),  # #761 J4
            })
    return states


def scan_active_workers(workspace: Path, states: list | None = None) -> tuple[int, list]:
    """Count active + stuck workers from runs/worker-status-*.md.

    Active = a worker whose LAST ``status:`` line is ``in-progress``. Stuck =
    active files older than STUCK_MINUTES (mtime). ``states`` lets a caller
    that already ran iter_worker_states reuse the single read.

    A LAST status of ``waiting`` (delivered, alive, awaiting the next
    dispatch signal) is exempt from BOTH counts: the wait loop renews the
    file mtime itself, so a waiting file can neither inflate the capacity
    gate nor age into the stuck list. Terminal and waiting files are the
    only exemptions — unknown tokens still count active (invisible worker
    is worse than an extra slot).

    Output shape is FROZEN (#37 consumers): ``(active, stuck)`` where each
    stuck entry is ``{"worker": <file stem>, "age_min": int}`` —
    worker_budget.check_workers_lt_3, worker_pulse flags and kunglao-decide's
    ``stale`` derivation all read exactly this. #11 ADDITIVE key: each stuck
    entry also carries ``dead: bool`` — True when the silence exceeds
    DEAD_WORKER_MINUTES (2x STUCK_MINUTES, liveness_policy): the worker is
    GONE (API disconnect / crash — no more writes, ever), not merely slow.
    backtrack_gate (#38) owns the 20-40 stuck band; the dead band feeds the
    #11 death-event + resume path (scripts/worker_death.py via
    convergence_check._act_stuck_workers).
    """
    if states is None:
        states = iter_worker_states(workspace)
    active = 0
    stuck = []
    cutoff = timedelta(minutes=STUCK_MINUTES)
    dead_cutoff = timedelta(minutes=DEAD_WORKER_MINUTES)
    now = datetime.now(timezone.utc)
    for s in states:
        # #607: only TERMINAL statuses end liveness — unknown statuses
        # (planning/preflight/None) count active so aged ones reach the
        # stuck list (#595 event) instead of vanishing with their claim.
        if s["status"] in TERMINAL_WORKER_STATUSES:
            continue
        if s["status"] == WAITING_WORKER_STATUS:
            continue
        active += 1
        if (now - s["mtime"]) > cutoff:
            stuck.append({"worker": s["file"].stem,
                          "age_min": int((now - s["mtime"]).total_seconds() // 60),
                          "dead": (now - s["mtime"]) > dead_cutoff})  # #11
    return active, stuck


def scan_waiting_workers(workspace: Path, states: list | None = None) -> list[str]:
    """Worker ids whose LAST ``status:`` token is ``waiting`` — the delivered-
    but-alive pool.

    Ids are the worker-status file stems (deduped, file order), scanned
    across the same targets as iter_worker_states (main ``runs/`` plus every
    worker-worktree ``runs/``). Consumers: the dispatch gate (does THIS
    dispatch target a waiting worker? -> write the wake signal) and the
    idle breaker (fingerprint stable + zero active + waiting > 0 = idle
    spin-down, not a stuck loop). ``states`` reuse follows
    scan_active_workers.
    """
    if states is None:
        states = iter_worker_states(workspace)
    out: list[str] = []
    for s in states:
        if s["status"] != WAITING_WORKER_STATUS:
            continue
        stem = s["file"].stem
        if stem not in out:
            out.append(stem)
    return out


def scan_done_artifact_violations(workspace: Path, states: list | None = None) -> list:
    """W-15 (#444): a worker that reports ``done`` must have its declared files.

    Opt-in: only files carrying ``artifacts:`` declarations are checked — a
    legacy done file without declarations stays readable and exempt (migration
    compat; liveness semantics unchanged for every file age). ``artifacts:
    none`` = explicit zero-file completion = W-15 failure ("a worker that
    reports 'done' without files has FAILED" — the W-15 lesson, machine path
    instead of prose). Relative paths resolve against the file's owning
    workspace root (main workspace, or the .wt-* worktree's own workspace);
    absolute paths are checked as-is.
    """
    if states is None:
        states = iter_worker_states(workspace)
    violations = []
    for s in states:
        if s["status"] != "done":
            continue
        declared = s["artifacts"]
        if not declared:
            # bare done is a violation, full stop. The production hole
            # (done trusted, no facts file) lived exactly here — a done
            # worker must declare what it delivered.
            violations.append({"worker": s["file"].stem,
                               "kind": "done-undeclared", "missing": []})
            continue
        if all(t.lower() in _NO_ARTIFACTS_MARKERS for t in declared):
            violations.append({"worker": s["file"].stem,
                               "kind": "done-no-files", "missing": []})
            continue
        missing = [t for t in declared
                   if t.lower() not in _NO_ARTIFACTS_MARKERS
                   and not (Path(t) if Path(t).is_absolute() else s["root"] / t).exists()]
        if missing:
            violations.append({"worker": s["file"].stem,
                               "kind": "declared-missing", "missing": missing})
        # #762 K2: same law for declared durable-note references. Opt-in like
        # artifacts above — a done file with no `notes:` line (or `none`) is
        # exempt here; whether a note was OWED at all is the Stop gate's
        # notes_due adjudication, not liveness business.
        note_missing = [t for t in s.get("notes") or []
                        if not (Path(t) if Path(t).is_absolute()
                                else s["root"] / t).exists()]
        if note_missing:
            violations.append({"worker": s["file"].stem,
                               "kind": "declared-note-missing",
                               "missing": note_missing})
    return violations


# ---- drift detection (alive-but-stuck) — single source for both trees ----
# The session heartbeat stays fresh and the ledger keeps writing rows,
# but state makes ZERO progress — a frozen loop. Time-based
# dead-session detection cannot see it; ledger SIGNATURE ROTATION can.
# D1 signature = (decision, open_ids, partial_count, active_workers,
#    blockers, facts_total) — ts excluded (a fresh timestamp on an
#    identical snapshot is the false-alive signal, not progress);
#    open_count excluded (derivable as len(open_ids)).
# D2 rotation counting: bounded tail read (window tracks the
#    thresholds), corrupt rows skipped — a corrupt ledger line never
#    crashes the gate.
# D3 workers_progressing rides the worker-status protocol above
#    (iter_worker_states — main runs/ plus worktree runs/, last
#    `status:` token decides); freshness flips the stuck rule.
# ---- drift thresholds (tunable) ----
ROTATION_WINDOW = 3            # consecutive identical signatures = drift detected
DRIFT_ESCALATE_ROWS = 6        # persistent drift = escalate to a kick
# minutes thresholds single-sourced in liveness_policy (values unchanged).
from liveness_policy import WORKER_PROGRESS_MINUTES  # noqa: E402  (in-progress status file younger than this = moving)

LEDGER_FILE = ".convergence_ledger.jsonl"

# D1: decision-relevant fields — ts excluded (false-alive), open_count
# excluded (derivable as len(open_ids)).
_SIGNATURE_FIELDS = ("decision", "open_ids", "partial_count",
                     "active_workers", "blockers", "facts_total")

def _tail_signatures(ws: Path, window: int) -> list[tuple]:
    """Last `window` valid signature tuples, oldest-first; malformed rows skipped.

    errors="replace" decoding + per-row parse guard: a corrupt ledger line
    can neither crash the gate nor anchor a run (D2). Missing/empty ledger →
    [].
    """
    from kunglao_log import iter_jsonl  # function-level: scripts/ single source

    path = Path(ws) / LEDGER_FILE
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    sigs: list[tuple] = []
    for row in iter_jsonl(lines[-window:]):
        if not isinstance(row, dict):
            continue
        sig = tuple(row.get(k) for k in _SIGNATURE_FIELDS)
        if any(v is None for v in sig):
            continue
        sigs.append(sig)
    return sigs


def signature_rotation(ws, window: int | None = None) -> int:
    """Consecutive identical ledger signatures ending at the tail (D1/D2).

    Reads the last `window` rows (default max(ROTATION_WINDOW,
    DRIFT_ESCALATE_ROWS) — exactly the horizon all decisions compare
    against), builds signature tuples, and counts the run of rows equal to
    the last VALID row's signature walking backwards. Malformed rows are
    skipped; 0 when there is no valid row to anchor the run.
    """
    n = window if window is not None else max(ROTATION_WINDOW, DRIFT_ESCALATE_ROWS)
    sigs = _tail_signatures(Path(ws), n)
    if not sigs:
        return 0
    ref = sigs[-1]
    count = 0
    for s in reversed(sigs):
        if s == ref:
            count += 1
        else:
            break
    return count


def workers_progressing(ws, now: datetime | None = None,
                        fresh_minutes: int = WORKER_PROGRESS_MINUTES) -> bool:
    """True when ANY in-progress worker status file is younger than fresh_minutes.

    The legitimate-SATURATED exemption: with the worker pool full the
    orchestrator correctly waits — the ledger signature can freeze longer
    than ROTATION_WINDOW while workers grind. A freshly-written in-progress
    status file is mechanical evidence of movement (D3).

    Parsing + scan targets are the canonical worker-liveness protocol
    (iter_worker_states — the exact scan the
    convergence decision uses: workspace runs/ PLUS every .wt-*/ with
    .kunglao-worktree marker worktree dir, v1.9.13 worktree isolation, last
    `status:` token decides); only `in-progress` counts; mtime YOUNGER than
    fresh_minutes. OSError on glob/read/stat skips that file (protocol-level).
    """
    if now is None:
        now = datetime.now(tz=timezone.utc)
    cutoff = now - timedelta(minutes=fresh_minutes)
    states = iter_worker_states(Path(ws))
    return any(s["status"] == "in-progress" and s["mtime"] > cutoff
               for s in states)


def drift_detected(ws) -> bool:
    """Alive-but-stuck: rotation >= ROTATION_WINDOW AND no worker movement.

    The regime time-based detection cannot see: heartbeat fresh, ledger
    writing every loop, zero state progress (F2/F3, wf_5c50b792-f7c).
    """
    return signature_rotation(ws) >= ROTATION_WINDOW and not workers_progressing(ws)


def undo_dispatch_anchor(ws, cid, window_s: float = 90.0) -> bool:
    """#623 local-fix: a REJECTED dispatch attempt must not leave its anchor
    row behind. An earlier hook in the PreToolUse chain (worker_budget)
    stamps the anchor on ITS approval point, before dispatch_gate's own
    gates run — a later REJECT then leaves a row that arms the plan gate on
    this claim's NEXT dispatch, silently voiding the first-dispatch plan
    exemption (observed on C-005: two rejected attempts left rows that
    turned the next launch into a "re-dispatch without plan reference").

    Removes the claim's log's LAST row when it is fresh (stamped within
    window_s — this attempt's own stamp); an old tail row belongs to an
    earlier attempt and is left alone. Fail-open: any parse/IO trouble
    returns False and the log stays untouched."""
    if not ws or not cid:
        return False
    log = Path(ws) / "runs" / f".dispatch-anchor-{str(cid).replace('-', '')}.jsonl"
    if not log.is_file():
        return False
    try:
        rows = [ln for ln in log.read_text(encoding="utf-8").splitlines()
                if ln.strip()]
        if not rows:
            return False
        last = json.loads(rows[-1])
        ts = str(last.get("ts") or "")
        try:
            t = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=timezone.utc)
        except ValueError:
            return False  # legacy/unknown ts shape — conservative no-op
        if (datetime.now(tz=timezone.utc) - t).total_seconds() > window_s:
            return False
        rows = rows[:-1]
        tmp = log.with_suffix(".jsonl.tmp")
        tmp.write_text(("\n".join(rows) + "\n") if rows else "",
                       encoding="utf-8")
        tmp.replace(log)
        return True
    except (OSError, ValueError):
        return False


def fresh_worker_for(ws, cid, fresh_minutes: int = 10) -> bool:
    """#624 local-fix helper: is there a FRESH in-progress worker-status file
    for this claim? (claim key matched on the file's C-NNN token; freshness
    window mirrors the lib's fresh_minutes convention.) Unknown/unreadable
    state is treated as LIVE (conservative: never reopen under uncertainty)."""
    key = str(cid).replace('-', '').upper()
    try:
        for s in iter_worker_states(Path(ws)):
            name = Path(s.get("file") or "").name
            m = re.search(r"[Cc]-?\d+", name)
            if not (m and m.group(0).replace('-', '').upper() == key):
                continue
            if str(s.get("status") or "") != "in-progress":
                continue
            mt = s.get("mtime")
            if mt is not None and (datetime.now(tz=timezone.utc) - mt) < timedelta(minutes=fresh_minutes):
                return True
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        # unknown/unreadable -> conservative (treat as live)
        warn("fresh_worker_for", f"{type(exc).__name__}: {exc}")
        return True
    return False


def reopen_claim_no_worker(ws, cid, fresh_minutes: int = 10) -> bool:
    """#624 local-fix: a rejected dispatch attempt flips its claim OPEN ->
    IN_PROGRESS at the approval point (worker_budget, before dispatch_gate's
    gates run). When a later gate REJECTS the attempt, the claim must flip
    back unless a genuinely fresh worker exists for it — otherwise the
    in-flight marker lies and the dispatch frontier loses the claim. Also
    heals a zombie IN_PROGRESS (no fresh worker at all). Canonical register
    write via ws_yaml (the single-writer renderer). Fail-open: never changes
    the gate verdict."""
    if not ws or not cid:
        return False
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        import ws_yaml as _wsy
        p = Path(ws) / "claim-register.yaml"
        doc = _wsy.yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for c in (doc.get("claims") or []):
            if c.get("id") == cid and str(c.get("status") or "").upper() == "IN_PROGRESS":
                if fresh_worker_for(ws, cid, fresh_minutes):
                    return False
                c["status"] = "OPEN"
                p.write_text(_wsy.canonical_dump(doc), encoding="utf-8")
                return True
        return False
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError, RecursionError) as exc:
        # fail-open: never change the gate verdict
        warn("reopen_claim_no_worker", f"{type(exc).__name__}: {exc}")
        return False
