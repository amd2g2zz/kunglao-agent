# -*- coding: utf-8 -*-
from __future__ import annotations

import sys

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
except (ImportError, OSError):  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
"""worker_budget_core — constants, IO, parsing, claim-register primitives.

#568: extracted from worker_budget.py (was 1847L > 800L limit). This module
holds the cross-cutting primitives the gates / sinks modules import from."""



import json
import re
import subprocess
from pathlib import Path

import yaml

from _path_hygiene import (  # #671 sys.path hygiene authority
    ensure_scripts_path,
    load_hooks_lib,
)

# ---------- constants ----------

MAX_WORKERS = 3
MAX_PROMOTION_ATTEMPTS = 3

# v0.1.3 (#604): worker-level silent-failure retry counter. Distinct from
# MAX_PROMOTION_ATTEMPTS (#520) which tracks claim-level PROVEN attempts.
# MAX_RETRIES tracks WORKER-level silent-failure retries on the same
# (worker_id, claim_id): when a worker silently dies/hangs and gets
# re-dispatched 3 times on the same claim, the gate escalates to BLOCKED +
# failure-analysis artifact. The two counters are independent — a claim can
# have promotion_attempts=2 while a worker simultaneously has retries=2 on it.
MAX_RETRIES = 3

RETRY_COUNTER_FILE = 'runs/.retry-counter.yaml'

# v1.9.39 (#475): env-state freshness gate constants. TTL aligns with the
# scripts/kunglao-monitor.py advisory (drift detection uses the same value).
# #597: the TTL VALUE is single-sourced in scripts/liveness_policy.py (THE
# liveness-minutes source; hooks/ and scripts/ ship together, #444 posture).
# #671: module-level membership via the hygiene authority (was a literal
# existence check + insert — equivalent spellings could still stack).
ENV_STATE_FILE = 'runs/env-state.json'
ensure_scripts_path()
from liveness_policy import ENV_STATE_TTL_MINUTES  # noqa: E402,F401 — re-exported to gates
# #861 单源化保留：无 claim 的 v0 裸前缀（非 claim 派发）是 budget 本地边缘
# 合同——claim 派发的识别已单源到 lib_kunglao.parse_dispatch。
# v0 retirement (compat-rot sweep 2026-09-29): the lookahead excludes the
# claim FORM — "[T1 tools=x] claim C-NN" is a retired v0 claim envelope and
# must parse to absent, not leak through the bare-prefix edge.
_V0_PREFIX_FALLBACK = re.compile(r'^\[T(\d)\s+tools=([^\]]+)\](?!\s*claim\b)')


VM_TOOLS = {'vmr-shell', 'rev-frida'}
KNOWN_TOOLS = ('vmr-shell', 'rev-frida', 'malware-framework')

# VM-only dynamic tools (per SKILL.md §Hard prohibitions #5).
# `mcp__x64dbg__start_session` and `mcp__x64dbg__connect_to_session` launch or bind a
# HOST x64dbg — the sample would execute on the host, bypassing
# `block_malware_exec` (which only matches Bash, not MCP). The VM-only path is
# `mcp__x64dbg__connect_remote(host=VM_IP, ...)`, after the VM-side x64dbg is
# launched via vmr-shell. `mcp__frida__spawn` / `mcp__frida__attach` if invoked
# with a host PID likewise run the sample on the host. Use rev-frida via the
# VM-resident frida-server (<VM_IP>:1337) instead. See
# `references/orchestration/dynamic-re-tool-priority.md` for the launch sequence.
HOST_FORBIDDEN_TOOLS = (
    'mcp__x64dbg__start_session',
    'mcp__x64dbg__connect_to_session',
    'mcp__x64dbg__terminate_session',  # host-side cleanup; do not bind to host session in the first place
    'mcp__x64dbg__connect_to_instance',  # alias path
    'mcp__frida__spawn',
    'mcp__frida__attach',
)


# ---------- best-first priority advisory (imports scripts/priority_ratio.py) ----------
# #499: priority_ratio is THE sanctioned next-claim scorer (specs/phase-4/
# contract.md §1 — the DECIDE ranker). #107 rebuilt it: ONE Thompson ranker
# (sampled case posterior + W_DOWNSTREAM·downstream_term — the #295 governed
# removal deleted the λ·ΔH face, docs/adr-001-strategy-parameter-governance.md);
# the explore/exploit dual path and
# its second ranking face are deleted — there is no other authority to
# disagree with anymore (#100/#101 die at the root).
_SKILL_ROOT = Path(__file__).resolve().parent.parent
ensure_scripts_path()  # #671 idempotent membership (was bare insert)
try:
    from priority_ratio import (priority_ratio as _ratio_rank,
                                round_index as _round_index,
                                EvidenceView as _EvidenceView,
                                action_tier as _action_tier)  # #680 tier contract
    from retract_claim import RETRACTED  # retracted = terminal (#331)
    from status_defs import TERMINAL  # noqa: F401 — re-exported via gates surface
    _PRIORITY_AVAILABLE = True
except (ImportError, OSError) as exc:  # pragma: no cover - hook stays usable if the scorer moves
    warn("priority_ratio_import", f"{type(exc).__name__}: {exc}")
    _PRIORITY_AVAILABLE = False
    _action_tier = None  # #680: tiercons gate skips when the scorer is gone

GENERIC_WORK_AGENT = 'kunglao-worker'

# ---------- #475: tool_error_policy wiring (the missing consumer, #309 debt) ----------
# tool_error_policy.py (WARN=3 / DISABLE=5 hysteresis) had zero consumers —
# this import + post_check application is the mechanical wiring; the policy
# module stays the single sanctioned source (thresholds are never copied).
ensure_scripts_path()  # #671 idempotent membership (was bare insert)
try:
    import tool_error_policy as _tep
    TOOL_ERROR_POLICY_LOADED = True
except (ImportError, OSError) as exc:  # pragma: no cover — hook stays usable if the policy moves
    warn("tool_error_policy_import", f"{type(exc).__name__}: {exc}")
    _tep = None
    TOOL_ERROR_POLICY_LOADED = False

TOOL_ERRORS_FILE = 'runs/tool-errors.json'

# ---------- #461: dispatch linkage (hook_activation renewal entry reuse) ----------
# The four lifecycle effects a PASSING dispatch must have (issue #461 core
# claim: spawn IS a lifecycle event). Reuses hook_activation's existing
# primitives (dispatch_linkage = update_state/write_state/renew) and the
# existing unified event log (kunglao_log.emit -> runs/logs/kunglao-*.jsonl,
# the #459 target) — no new activation mechanism, no fourth liveness
# representation (#446 F-class red line). Import-guarded fail-open: a hook
# must stay usable even if the scripts/ modules move.
ensure_scripts_path()  # #671 idempotent membership (was bare insert)
try:
    import hook_activation as _ha_link
except (ImportError, OSError) as exc:  # pragma: no cover - hook stays usable if the module moves
    warn("hook_activation_import", f"{type(exc).__name__}: {exc}")
    _ha_link = None
try:
    import kunglao_log as _klog
except (ImportError, OSError) as exc:  # pragma: no cover - logging must never break the hook
    warn("kunglao_log_import", f"{type(exc).__name__}: {exc}")
    _klog = None


def _load_yaml(path):
    if not path or not Path(path).exists():
        return {}
    return yaml.safe_load(Path(path).read_text(encoding='utf-8')) or {}


def _run_py(args, cwd=None):
    """Run a skill script, fail-open: any subprocess failure -> None."""
    try:
        return subprocess.run(
            [sys.executable] + args,
            capture_output=True, text=True, timeout=20,
            cwd=cwd, encoding="utf-8", errors="replace",
        )
    except (subprocess.SubprocessError, OSError):
        return None


def check_plan_drift(paths):
    """v1.9.29: plan-drift gate wired into PreToolUse. FAIL_OPEN on any
    subprocess/workspace resolution failure — the hook stays usable."""
    ws = paths.get('workspace')
    if not ws:
        return True, ''
    r = _run_py([str(_SKILL_ROOT / 'scripts' / 'plan_drift_detector.py'),
                 str(ws), '--active-only'])
    if r is None:
        return True, ''
    if r.returncode == 0:
        return True, ''
    return False, f"plan drift detected (rc={r.returncode}): {(r.stderr or r.stdout or '')[:200]}"


def _stalled_remedy_exemption(ws, claim_id, payload, prompt_text):
    """The remedy exemption of the rc=1 STALLED and rc=2 SPINNING faces,
    single-sourced the same way as the verifier-remediation pass-through:
    the identity predicate lives in hooks/lib_kunglao (load_hooks_lib),
    and the remedy STATE comes from the detector module itself
    (scripts/convergence_health.stalled_state) — this face never
    re-implements the verdict, it only intersects the dispatch identity
    with it.

    Fail-CLOSED on every unresolvable input (no target claim, lib outage,
    detector state unresolvable, predicate error): the exemption may only
    ever OPEN for the detector's own prescribed remedy; anything else —
    and everything on infra failure — keeps the legacy block.

    Returns (allowed, note)."""
    cid = str(claim_id or "").strip()
    if not cid:
        return False, "no target claim"
    try:
        lib = load_hooks_lib()
    except Exception:  # noqa: BLE001 — lib outage: legacy block applies
        return False, "hooks lib unavailable (fail-closed)"
    try:
        ensure_scripts_path()
        import convergence_health as _ch  # scripts/ single source (state)
        state = _ch.stalled_state(Path(ws))
    except Exception:  # noqa: BLE001 — unreadable state: fail-closed
        return False, "detector state unresolvable (fail-closed)"
    if not state:
        # rc=1/rc=2 from the subprocess but neither STALLED nor SPINNING on
        # re-derive (a ledger change between the two reads) — do not
        # exempt on drift.
        return False, "not STALLED/SPINNING on re-derive (fail-closed)"
    depth = state.get("remedy_depth") or 0
    try:
        ok = lib.is_stalled_remedy_dispatch(
            ws, cid, payload, prompt_text,
            state.get("stuck_ids"), state.get("flatlined_open_ids"),
            remedy_depth=depth)
    except Exception:  # noqa: BLE001 — predicate error: fail-closed
        return False, "remedy predicate error (fail-closed)"
    if not ok:
        return False, "not the prescribed remedy"
    # Round-2 escalation telemetry: every admitted remedy dispatch appends
    # an operator-action row (excluded from the trajectory by assess) so
    # stalled_state can count consecutive cycles — at >= max depth the
    # follow-through channel closes on the NEXT decision. Fail-open: the
    # admit must never break because its own telemetry could not be written.
    try:
        ensure_scripts_path()
        from convergence_check import record_operator_action
        record_operator_action(
            Path(ws), action="stalled_remedy_admitted",
            actor="hook:worker_budget", claim_id=cid,
            reason=f"issue-249 remedy dispatch admitted (depth={depth})")
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry is best-effort,
        # never silent (the silent-except ratchet counts bare passes): the
        # depth counter just misses this row, observed on stderr.
        print(f'[kunglao-agent] remedy admit telemetry skipped: {exc!r}',
              file=sys.stderr)
    return True, (f"stuck={state.get('stuck_ids') or []} "
                  f"flatline_open={len(state.get('flatlined_open_ids') or [])} "
                  f"depth={depth}")


def check_convergence_health(paths, claim_id=None, payload=None,
                             prompt_text=""):
    """v1.9.29: STALLED/SPINNING gate wired into PreToolUse. FAIL_OPEN on any
    subprocess/workspace resolution failure.

    At the rc=1 STALLED and rc=2 SPINNING faces the prescribed-remedy
    dispatch is EXEMPT: a remedy-declared dispatch of a stuck claim, or of
    a freshly minted fan-out sub-claim, passes — the gate must not
    deadlock its own remedy. Every other dispatch stays rejected at both
    faces, and rc=4 keeps the fail-open crash semantics. Callers that pass
    no dispatch context (legacy 1-arg calls, tests) keep the exact prior
    block behavior — the exemption is off without a claim id.
    """
    ws = paths.get('workspace')
    if not ws:
        return True, ''
    r = _run_py([str(_SKILL_ROOT / 'scripts' / 'convergence_health.py'),
                 str(ws)])
    if r is None:
        return True, ''
    if r.returncode in (1, 2):
        face = 'STALLED' if r.returncode == 1 else 'SPINNING'
        allowed, note = _stalled_remedy_exemption(ws, claim_id, payload,
                                                  prompt_text)
        if allowed:
            return True, (f"convergence {face} - prescribed remedy "
                          f"dispatch admitted ({note}; issue-249 exemption)")
        return False, f"convergence {face} - diagnose before dispatching"
    if r.returncode == 4:
        # #3: the check crashed — rc=4 is NOT a stall. FAIL OPEN (the same
        # owner-sanctioned broken-gate posture as the _run_py/resolve
        # fail-opens above) but never silently: the message is returned as
        # the hook's reason text and echoed to stderr.
        msg = ("convergence health check crashed (rc=4) — failing open; "
               "investigate scripts/convergence_health.py")
        print(f'[kunglao-agent] {msg}', file=sys.stderr)
        return True, msg
    return True, ''


def check_backtrack_gate(paths):
    """v1.9.29: stuck-worker backtrack gate wired into PreToolUse (#38).
    Mirrors check_plan_drift / check_convergence_health: runs the existing
    backtrack_gate.py via _run_py (20s timeout) and FAIL_OPEN on any
    subprocess/workspace resolution failure — the hook stays usable.

    backtrack_gate rc:
      0  -> clean (no stuck workers, or stuck-but-valid-backtrack)
      1  -> stuck worker(s) without a valid `## backtrack` block
      2  -> stuck >30m, decision != redispatch (stale un-actioned)
      other/None -> fail open (broken gate must not block dispatch)
    """
    ws = paths.get('workspace')
    if not ws:
        return True, ''
    r = _run_py([str(_SKILL_ROOT / 'scripts' / 'backtrack_gate.py'),
                 str(ws)])
    if r is None:
        return True, ''
    if r.returncode == 0:
        return True, ''
    if r.returncode == 1:
        return False, ("stuck worker(s) without a valid `## backtrack` block - "
                       "force a backtrack decision before dispatching")
    if r.returncode == 2:
        return False, ("stuck worker(s) with stale backtrack (>30m un-actioned, "
                       "decision != redispatch) - escalate or override to redispatch")
    return True, ''  # unknown rc -> fail open


def check_priority(reg_path, deps_path, dispatched_cid, ws=None):
    """Best-first priority audit — v1.9.24 returns (ok, msg, deviated). #499:
    ranks by the authoritative scorer (priority_ratio.py — specs/phase-4/
    contract.md §1). #792 keeps that scorer ONE deterministic ranker
    (posterior-mean case value + W_DOWNSTREAM·downstream_term — the same
    rank DECIDE issues with, no seed axis), so the audit and DECIDE share
    a single ranking face and an authority_mismatch is structurally
    impossible (#100/#101 die at the root; the second face is deleted
    with the phase gate).

    Silent for rank-#1 dispatches; ADVISORY when the dispatched claim is not
    the top-ranked dispatchable one. `deviated=True` means the dispatch
    departed from rank #1 and a `reasoning:` field is HARD-REQUIRED in the
    dispatch prompt (pre_check rejects without it — anti-spoof: prevents
    "pretend-priority" dispatches that skip the recorded-deviation discipline).

    The ranking is deterministic from the posterior state (#792) — there
    is no weights/override face (the old priority_weights/PRIORITY_WEIGHTS override
    does not apply to the authority scorer; the inert task_spec_path
    signature-stability parameter is deleted, compat-rot sweep 2026-09-29).

    Caller-side filtering is the caller's job (contract §1 — the pure function
    takes no ws): failure-blocked claims (failed attempt, no current
    failure_analysis) are excluded so this audit never contradicts
    convergence_check, and RETRACTED counts as terminal (#331), matching the
    convergence truth face. The filter stays MINIMAL on purpose (injection
    M4 guard): RETRACTED is the one status ratio.is_open misses
    (status_defs.TERMINAL is frozen without it), so it is removed here;
    DEFERRED/STALE/PROVEN/... terminal rows STAY in the list handed to
    _ratio_rank — is_open already excludes them from candidacy.
    """
    if not _PRIORITY_AVAILABLE or not dispatched_cid:
        return (True, '', False)
    reg = _load_yaml(reg_path)
    deps = _load_yaml(deps_path)
    claims = [c for c in (reg.get('claims') or []) if c.get('id')]
    evidence = _EvidenceView()
    seed_round = None
    if ws:
        ws_path = Path(ws)
        try:
            import failure_analysis_gate as fag
            blocked_ids = {b['claim_id'] for b in fag.scan_workspace(ws_path)
                           if b.get('state') == 'BLOCKED'}
            claims = [c for c in claims if c.get('id') not in blocked_ids]
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError, yaml.YAMLError) as exc:  # pragma: no cover
            warn("check_priority", f"{type(exc).__name__}: {exc}")
        evidence = _EvidenceView.from_workspace(ws_path)
        seed_round = _round_index(ws_path)
    # RETRACTED is terminal (#331) — ratio.is_open keys off status_defs.TERMINAL
    # (frozen without RETRACTED), so THIS caller removes it. Every other
    # terminal-status row is kept: is_open already excludes it from candidacy.
    claims = [c for c in claims if (c.get('status') or '').upper() != RETRACTED]
    actions = _ratio_rank(claims, deps, evidence, round_no=seed_round)
    authority = 'evidence-mean'
    if not actions:
        return (True, '', False)
    top = actions[0]
    if top.claim_id == dispatched_cid:
        return (True, '', False)  # rank #1 - silent
    rank = next((i + 1 for i, a in enumerate(actions) if a.claim_id == dispatched_cid), None)
    if rank is None:
        return (True, f'ADVISORY: {dispatched_cid} not in dispatchable set '
                      f'({authority} rank #1 = {top.claim_id} score {top.score}); '
                      f'blocked by deps/promotion, or already terminal?', False)
    return (True, f'ADVISORY [{authority}]: dispatched {dispatched_cid} rank #{rank} '
                  f'(score {actions[rank - 1].score}); rank #1 is {top.claim_id} '
                  f'(score {top.score}) - record a reasoning for the deviation.', True)


# ---------- parsing ----------

def parse_dispatch(description: str) -> tuple[int, list[str], str | None]:
    """Parse the dispatch shape -> (tier, tools, claim_id). #861 单源化。

    Delegates to hooks/lib_kunglao.py:parse_dispatch — the v1 canonical
    JSON envelope is the only recognized claim dispatch (the v0 claim
    prefix is RETIRED, compat-rot sweep 2026-09-29; previously the face
    parsed the v0 prefix only, silently disarming the budget cid gates on
    v1 dispatches — issue #861, B1).

    边缘合同保留：无 claim 的 v0 裸前缀（非 claim 派发，如 init-worker 类）
    是 budget 本地合同——lib 单源只建模 claim 派发，故此回退留在本地。"""
    lib = load_hooks_lib()
    tier, tools, cid = lib.parse_dispatch(description)
    if tier == 0:
        m = _V0_PREFIX_FALLBACK.match(description)
        if m:
            return (int(m.group(1)),
                    [t.strip() for t in m.group(2).split(',') if t.strip()],
                    None)
    return (tier, tools, cid)


# Self-cap detection patterns (sub-agents silently imposing time limits the
# orchestrator did not request). The contract per SKILL.md §3 + DESIGN §15 is
# "no time cap unless task_spec.time_budget_minutes is set"; a user-side change
# to "no budget until closed" runs must propagate as ZERO self-cap.
# Allowed escape: the dispatcher must explicitly say "no self-cap" or
# the orchestrator explicitly negates by including "no time cap" /
# "without time cap" in the same description.
_SELF_CAP_RE = re.compile(
    r'(?:'
    # Hard self-caps with explicit duration (keyword-then-number).
    # IMPORTANT: `cap` standalone needs \b; compound forms (hard cap, wall-clock cap)
    # need \s+ between components because `\bcap` fails to match inside `hard cap`
    # (no word boundary between the space and `cap`).
    # Bare `s` for "30s" abbreviation allowed, with word boundary on the trailing side
    # so "30 ships" doesn't false-positive.
    r'(?:\b(?:cap|max(?:imum)?|limit)|hard\s+cap|wall[- ]?clock\s+cap)[a-z ]{0,15}'
    r'\d+\s*(?:min(?:ute)?s?|sec(?:ond)?s?|hour|day)s?\b|'
    r'\d+\s*s\b'
    # Number-then-duration as a tail qualifier (e.g. "30s window", "5 min cap")
    # Allow 1-letter abbrev: "30s" / "5m" / "2h" / "1d"
    r'|\b\d+\s*(?:m|min(?:ute)?s?|s|sec(?:ond)?s?|h|hour|day)s?\s+(?:cap|window|timeout|budget|wall[- ]?clock|deadline|limit)'
    # Bare duration mentions
    r'|\b(?:run|execute|emulate|sleep|idle)\s+for\s+\d+\s*(?:s|min|sec|hour|day)\b'
    # Wall-time stoppage
    r'|\bstop\s+after\s+\d+\s*(?:s|min|sec|hour)\b'
    r')',
    re.IGNORECASE,
)


def detect_self_cap(description: str) -> tuple[bool, list[str]]:
    """Find self-imposed time caps in a dispatch description.

    The orchestrator contract is "don't add your own time limits unless the
    user authorised them via task_spec.time_budget_minutes > 0". A user who
    replies "no budget, until convergence" is explicit zero.

    Returns (found, offenders); offenders is the list of matched substrings.
    The caller (pre_check) decides whether to reject or just log.
    """
    # allowlist: explicit negation phrases
    negation = re.compile(r"\b(?:no\s+self[- ]?cap|no\s+time\s+cap|no\s+budget|without\s+(?:a\s+)?time\s+cap|drop\s+time\s+cap|until\s+(?:it[''’]?s\s+)?(?:closed|done)|don[''’]?t\s+stop\s+for)\b", re.IGNORECASE)
    if negation.search(description):
        # negation present — only flag if absolute duration numeric appears AFTER negation context
        # For simplicity in v1.8.1: a negation phrase anywhere in description suppresses all caps.
        return (False, [])
    matches = _SELF_CAP_RE.findall(description)
    return (len(matches) > 0, matches)


def tool_to_constraint(tool: str) -> str | None:
    """Map a tool name to the task_spec constraint key it requires, or None."""
    if tool in VM_TOOLS or tool.startswith('mcp__x64dbg'):
        return 'vm_detonation'
    return None


def scan_actual_tools(transcript: str) -> list[str]:
    """Extract tool names actually invoked by a worker (for PostToolUse audit)."""
    found = set(re.findall(r'mcp__[a-z0-9_]+', transcript))
    for name in KNOWN_TOOLS:
        if name in transcript:
            found.add(name)
    return sorted(found)


# ---------- active_workers segment IO ----------

def _format_worker(w: dict) -> str:
    tools = ','.join(w.get('tools', []) or [])
    return (
        f"worker_id={w['worker_id']} | claim_id={w.get('claim_id', '')} | "
        f"dispatched_at={w.get('dispatched_at', 0)} | tier={w.get('tier', 1)} | "
        f"tools={tools}"
    )


def _parse_worker_line(line: str) -> dict:
    entry = {}
    for part in line.split(' | '):
        k, _, v = part.partition('=')
        entry[k.strip()] = v.strip()
    entry['tier'] = int(entry.get('tier', 1))
    if 'dispatched_at' in entry:
        try:
            entry['dispatched_at'] = int(entry['dispatched_at'])
        except ValueError as exc:
            warn("_parse_worker_line", f"{type(exc).__name__}: {exc}")
    raw = entry.get('tools', '')
    entry['tools'] = [t.strip() for t in raw.split(',') if t.strip()] if raw else []
    return entry


def read_active_workers(path: Path) -> list[dict]:
    if not path.exists():
        return []
    in_seg = False
    out = []
    for line in path.read_text(encoding='utf-8').splitlines():
        s = line.strip()
        if s == '[active_workers]':
            in_seg = True
            continue
        if s == '[/active_workers]':
            break
        if in_seg and ' | ' in line:
            out.append(_parse_worker_line(line))
    return out


def write_active_workers(path: Path, workers: list[dict]) -> None:
    """Rewrite the [active_workers] segment from the given rows.

    The ONE segment writer the register/remove faces and the worker-settle
    face share, so the ledger the admission gates read and the ledger the
    settle face repairs are written through the same protocol."""
    text = path.read_text(encoding='utf-8') if path.exists() else ''
    new_lines = [_format_worker(w) for w in workers]
    _atomic_write(path, _replace_segment(text, new_lines))


def _replace_segment(text: str, new_worker_lines: list[str]) -> str:
    lines = text.splitlines()
    out = []
    in_seg = False
    written = False
    for line in lines:
        s = line.strip()
        if s == '[active_workers]':
            in_seg = True
            out.append('[active_workers]')
            out.extend(new_worker_lines)
            written = True
            continue
        if s == '[/active_workers]':
            in_seg = False
            out.append('[/active_workers]')
            continue
        if not in_seg:
            out.append(line)
    if not written:
        if out and out[-1] != '':
            out.append('')
        out.append('[active_workers]')
        out.extend(new_worker_lines)
        out.append('[/active_workers]')
    return '\n'.join(out) + '\n'


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(text, encoding='utf-8')
    tmp.replace(path)


# ---------- the envelope_timeout terminal row (shared writer) ----------

ENVELOPE_TIMEOUT_ACTION = 'envelope_timeout'
_ENVELOPE_TIMEOUT_STATE = 'runs/.envelope-timeout.json'


def _read_timeout_marks(ws: Path) -> dict:
    """The already-emitted TIMEOUT markers (fail-open: {} on any problem)."""
    p = ws / _ENVELOPE_TIMEOUT_STATE
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def emit_envelope_timeout(ws: str | Path, worker_id: str,
                          claim_id: str | None, tier: int, wall_s: float,
                          cons: dict | None = None,
                          overruns=()) -> bool:
    """ONE envelope_timeout terminal row per over-envelope worker.

    Shared by the admission gate and the worker-settle face: identical row
    shape and the same dedupe mark, so a re-evaluation never duplicates the
    row while the rejection stays live. Fail-open: observability never
    gates. Returns True only when a fresh row landed."""
    workspace = Path(ws)
    worker = str(worker_id)
    claim = claim_id or None
    key = f'{worker}:{claim}'
    marks = _read_timeout_marks(workspace)
    if key in marks:
        return False
    try:
        import kunglao_log
        from harness_common import utc_now_z
        consumption = dict(cons or {"calls": 0, "usd": 0.0})
        detail = json.dumps(
            {"worker": worker, "tier": int(tier), "over": list(overruns),
             "wall_s": round(float(wall_s), 1),
             "calls": consumption["calls"], "usd": consumption["usd"]},
            ensure_ascii=False, sort_keys=True)
        kunglao_log.emit(workspace, 'hook:worker_budget',
                         ENVELOPE_TIMEOUT_ACTION, claim=claim, detail=detail)
        _atomic_write(workspace / _ENVELOPE_TIMEOUT_STATE, json.dumps(
            {**marks, key: {"ts": utc_now_z()}}, ensure_ascii=False,
            sort_keys=True))
        return True
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # logging never breaks the gate
        warn('envelope_timeout_emit', f'{type(exc).__name__}: {exc}')
        return False


# ---------- per-dispatch deadline timers (registration/terminal faces) ----------

def _tier_wall_minutes(tier) -> float | None:
    """The tier envelope's wall cap in minutes — the registration timer's
    base estimate, single-sourced from the gate's own table. An unknown
    tier returns None (the rollout policy's cold start)."""
    try:
        from worker_budget_gates import envelope_for
        return float(envelope_for(int(tier))['wall_s']) / 60.0
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never the dispatch
        warn('registration_timer_tier', f'{type(exc).__name__}: {exc}')
        return None


def _arm_registration_timer(paths: dict, entry: dict,
                            dispatch_id: str | None,
                            method_family: str | None) -> None:
    """Arm the one-shot deadline for EVERY registered worker dispatch.

    The claim-transition commit owns the timer only when its register
    rewrite lands (an OPEN claim). Verifier / remediation / probe
    dispatches do not transition a claim and used to own no timer at all;
    this face arms one at worker registration, keyed on the worker row so
    the terminal path can cancel exactly this timer. When the dispatch
    ledger id already owns a timer row (the claim-transition arm), the
    host face skips — no double-arm. Fail-open: a timer fault is one
    stderr WARN and never disturbs the approved dispatch."""
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws:
        return
    try:
        from rlvr import rollout_timer_host as _timer_host
        _timer_host.arm_for_registration(
            ws,
            worker_id=str(entry.get('worker_id') or ''),
            claim=str(entry.get('claim_id') or ''),
            dispatched_at=entry.get('dispatched_at', 0),
            dispatch_rollout_id=dispatch_id,
            method_family=method_family,
            base_estimate_min=_tier_wall_minutes(entry.get('tier')))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry, never the dispatch
        print(f'[kunglao-agent] registration timer WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)


def _cancel_registration_timer(paths: dict, removed: dict | None) -> None:
    """Cancel the worker's timer(s) on its terminal path (the
    remove_worker caller), so a finished worker leaves no orphan timer
    and no published wake contract. Covers both the worker-derived
    registration id and the claim's latest committed dispatch id."""
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws or not isinstance(removed, dict):
        return
    try:
        from rlvr import rollout_timer_host as _timer_host
        _timer_host.cancel_worker_timers(
            ws, worker_id=str(removed.get('worker_id') or ''),
            claim=str(removed.get('claim_id') or '') or None,
            dispatched_at=removed.get('dispatched_at', 0))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry, never the hook
        print(f'[kunglao-agent] registration timer cancel WARN '
              f'(fail-open): {type(exc).__name__}: {exc}', file=sys.stderr)


def register_dispatch_worker(paths: dict, entry: dict,
                             dispatch_id: str | None,
                             method_family: str | None) -> None:
    """The approval-point worker composition: register the row in the
    admission ledger, then arm the dispatch's one-shot deadline.

    Registering and arming are one face so a dispatch can never land a
    worker row without a timer (the leaked-row / no-timer wedge class)."""
    state = paths.get('state') if isinstance(paths, dict) else None
    if state is not None:
        from worker_budget_gates import register_worker
        register_worker(Path(state), entry)
    _arm_registration_timer(paths, entry, dispatch_id, method_family)


# ---------- claim-status change guard (v1.9.29) ----------
# maker-checker: a WORKER (maker) must never self-promote a claim to PROVEN /
# NEGATIVE / REFUTED / DEFERRED (terminal statuses). Only the orchestrator may
# write terminal status, and only AFTER the kunglao-redteam adversarial pass.
# This hook rejects worker Write/Edit that flips a claim to terminal status.

TERMINAL_CLAIM_STATUSES = {'PROVEN', 'NEGATIVE', 'REFUTED', 'DEFERRED'}


def _claim_statuses(reg_path: Path) -> dict[str, str] | None:
    try:
        d = _load_yaml(reg_path)
        claims = d.get('claims') or []
        if isinstance(claims, dict):
            claims = list(claims.values())
        return {c.get('id'): c.get('status') for c in claims if c.get('id')}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, yaml.YAMLError) as exc:
        warn("claim_statuses", f"{type(exc).__name__}: {exc}")
        return None


def check_claim_status_change(reg_path: Path, agent_name: str) -> tuple[bool, str]:
    """Reject worker self-promotion to terminal status via claim-register edits.

    Returns (ok, reason). ok=False means the Write/Edit must be blocked.
    """
    if not reg_path.exists():
        return True, 'no register'
    if not agent_name or agent_name in ('orchestrator', 'main', 'kunglao-orch'):
        return True, 'orchestrator exempt'
    before = _claim_statuses(reg_path)
    if before is None:
        return True, 'register unreadable'
    # determine changed file from cwd hint is not reliable here; instead, we
    # inspect the file that this hook fired for via tool_input. See post_check.
    return True, 'deferred-to-postcompare'
