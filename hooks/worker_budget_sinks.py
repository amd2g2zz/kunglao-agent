# -*- coding: utf-8 -*-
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
except Exception:  # noqa: BLE001 — fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
from worker_budget_core import (  # noqa: F401 — broad re-export surface:
    # worker_budget.py aggregator + tests consume these via module attrs
    MAX_WORKERS, MAX_PROMOTION_ATTEMPTS, ENV_STATE_FILE, ENV_STATE_TTL_MINUTES,
    HOST_FORBIDDEN_TOOLS, TOOL_ERRORS_FILE, _SKILL_ROOT,
    VM_TOOLS, KNOWN_TOOLS,
    check_priority, check_plan_drift, check_convergence_health, check_backtrack_gate,
    parse_dispatch, detect_self_cap, scan_actual_tools,
    load_hooks_lib,
    _ratio_rank, _EvidenceView, _PRIORITY_AVAILABLE,
    _tep, TOOL_ERROR_POLICY_LOADED, _ha_link, _klog,
    _load_yaml, _run_py, _atomic_write, read_active_workers, register_dispatch_worker,
    _cancel_registration_timer,  # per-dispatch deadline timer, terminal face
)  # noqa: E402,F401
from worker_budget_core import check_claim_status_change  # noqa: E402,F401
from cost_input_capture import check_cost_breaker, COST_BREAKER_FIX  # noqa: E402
from worker_budget_gates import (
    check_workers_lt_3, check_promotion_attempts, check_tools_allowed,
    check_max_retries,  # #427: the #604 breaker wired into live enforcement
    check_host_forbidden_tools, check_deadline, check_tier_gate,
    check_tier_consistency,  # #680: envelope tier == action_tier(claim)
    check_tier_envelope,  # P6 guards: tier wall/call/spend envelope TIMEOUT gate
    check_no_self_cap, check_worker_plan, check_tool_first,
    check_claim_granularity,  # #241: plan-size / domain-span gate
    check_tool_search_citation,  # issue 243: tool-search citation beat (plan-check point)
    check_handroll_floor,  # issue 243: >50-line script vs available-CLI WARN floor
    record_tool_search_citations,  # issue 243: cited --find results -> provenance rows
    check_rotation_experiment,  # issue #341: rotation-flagged claim requires the experiment-template marker
    compare_register_change,  # noqa: F401 — re-exported to worker_budget aggregator
    compare_register_change_proven_gate,
    check_zero_output_circuit,  # #256: A4 thrash breaker in the production battery
    check_step_settled,  # #690: settle->update->decide sync barrier
    check_branch_budget,  # #690: branch_budget.retries hard constraint
    remove_worker,
    toolfirst_pass_record,  # #880 approval-point pass face + operation label
)  # noqa: E402,F401

import hashlib
import json
import re
import sys
import time
from pathlib import Path

# #432: the method-family vocabulary owner (scripts/ sibling — importable
# because the _esp406 bootstrap above already put scripts/ on sys.path; the
# deploy manifest ships method_families.py + method_families.yaml with the
# other scripts). THE single field-validation chokepoint lives in this
# file's pre_check (the facts-snapshot/devreason field-validation zone);
# dispatch_gate.py deliberately stays method_family-free so the envelope
# contract has ONE owner (a second leg there would resurrect the
# two-vocabularies drift the closed registry exists to prevent). A partial
# deployment without the module degrades the gate to a fail-closed REJECT
# (never a crash, never a silent open) — _method_family_gate checks None.
try:
    import method_families as _mf432
except Exception:  # noqa: BLE001 — partial-deploy lifeline shape
    _mf432 = None

"""worker_budget_sinks — Pre+Post ToolUse entry points (pre_check / post_check / main).

#568: extracted from worker_budget.py. Sinks orchestrate the gates over
Claude Code's hook payload and emit REJECT guidance via
hookSpecificOutput.additionalContext (#270)."""

# #235 added corrective guidance to env_check_gate only; worker_budget's 12
# pre_check gates (+ snapshot + devreason) REJECTed bare — `print REJECT + exit
# 2` with no hint on how to fix, and the user reported "the hook still just
# rejects outright without giving any hint" (原文 Chinese, 2026-08-13).
# Every REJECT now ALSO emits a
# hookSpecificOutput.additionalContext JSON on stdout with a concrete fix path
# (same dual channel as dispatch_gate.py:137-151 / env_check_gate.py:104-113).
# REJECT semantics are unchanged: exit 2 + stderr `REJECT <name>` summary.
# additionalContext is per-check, concrete and executable — never boilerplate.

# #55 XML injection standard: gate verdicts are producer-attributed — the
# guidance text is wrapped in <gate-verdict>...</gate-verdict> at the
# emission site (_reject) so the agent can tell a kunglao gate verdict from
# third-party tool output (references/contracts/xml-injection-standard.md). Tags mark,
# they never gate: rc and payload shape unchanged; stderr stays untagged.
GATE_VERDICT_TAG = "gate-verdict"


def _gate_verdict(text: str) -> str:
    """Wrap one gate verdict face in the #55 producer tag."""
    return f"<{GATE_VERDICT_TAG}>\n{text}\n</{GATE_VERDICT_TAG}>"


REJECT_FIXES: dict[str, dict[str, str]] = {
    'costbreaker': {'additionalContext': COST_BREAKER_FIX},
    'workers': {
        'additionalContext': (
            'active workers >= MAX_WORKERS (3) - slot-full, the loop has no '
            'capacity for another worker. Fix: wait for an active worker to '
            'finish (runs/worker-status-*.md last status line = done), or '
            'TaskStop the stuck/retired worker to release a slot, then '
            're-dispatch.'
        ),
    },
    'cap': {
        'additionalContext': (
            'per-claim cost cap reached: promotion_attempts >= 3. Fix: STOP '
            're-dispatching this claim - re-dispatch keeps rejecting by design. '
            'Run uv run --project <skill> <skill>/scripts/failure_analysis_gate.py <ws> <claim> '
            '(answer the 3 questions), record the next method, then re-dispatch '
            '- or mark the claim DEFERRED / supersede it.'
        ),
    },
    'stepsettled': {
        'additionalContext': (
            'the #690 sync barrier: a prior step is unsettled - the last '
            'dispatched worker has not completed (SubagentStop has not '
            'settled its step). Fix: WAIT for the active worker to stop '
            '(its SubagentStop settles the step and lifts the barrier), '
            'then re-dispatch. If the worker is gone (crash/kill) the '
            'barrier self-admits after the stale TTL '
            '(liveness_policy.STEP_SETTLE_TTL_MINUTES) with a warn.'
        ),
    },
    'envelope': {
        'additionalContext': (
            'a P6 tier-envelope TIMEOUT: an active worker exceeded its own '
            'tier caps (wall / tool calls / USD) - further dispatches stay '
            'rejected until it is settled. Fix: run the sanctioned settle '
            'command '
            'uv run --project <skill> python <skill>/scripts/reconcile_workers.py <ws> --settle-over-envelope '
            '(or --settle <worker_id>). It lands or keeps the '
            'envelope_timeout terminal row and its timeout triage '
            '(granularity / envelope / method), clears the worker\'s '
            'runs/analysis_state.txt [active_workers] entry, and prints '
            'what it settled; then re-dispatch. Repeated zero-output '
            'TIMEOUTs flip the forced-split marker '
            '(runs/.granularity-faults.json) - decompose the oversized '
            'claim at plan review via claim_granularity --split.'
        ),
    },
    'branchbudget': {
        'additionalContext': (
            'the #690 branch act budget: branch_budget.retries is exhausted '
            '(dispatch_count reached the envelope budget). Fix: STOP '
            're-dispatching this branch - mint a FINE-GRAINED split claim '
            'for the remaining sub-goal (claim_granularity / mint_split_claims) '
            'and dispatch that instead; a stale budget needs a fresh envelope '
            'with a larger branch_budget only after the failure analysis.'
        ),
    },
    'tools': {
        'additionalContext': (
            'a dispatched tool requires a forbidden task_spec constraint. Fix: run uv run --project <skill> <skill>/scripts/vm_detonation_choice.py <ws> --tool '
            '<gated-tool>; it emits a kind="choice" pending decision '
            '(allow-for-task / keep-forbidden / static-reconstruction). Collect '
            'the answer via the native question capability, re-enter with '
            '--resolve <answers.json>; only that path may change '
            'task_spec.constraints.vm_detonation — never edit task_spec yourself.'
        ),
    },
    'hostchan': {
        'additionalContext': (
            'host-channel dynamic tool forbidden (SKILL.md hard-prohibitions '
            '#5 - sample must never execute on the host). Fix: only '
            'mcp__x64dbg__connect_remote(host=192.168.20.128) is allowed - launch the '
            'VM-side x64dbg via vmr-shell first, then connect_remote; or '
            'rev-frida against the VM frida-server (192.168.20.128:1337). '
            'Never start_session / connect_to_session / connect_to_instance / '
            'terminate_session / frida spawn / frida attach.'
        ),
    },
    'deadline': {
        'additionalContext': (
            'time budget exhausted (now >= deadline_ts). Fix: the run is over '
            'budget - either close the run out (write closeout, mark claims '
            'accordingly), or get user approval to extend: write a new '
            'deadline_ts in analysis_state.txt (or raise '
            'task_spec.time_budget_minutes) and re-dispatch after the '
            'extension is in place.'
        ),
    },
    'tier': {
        'additionalContext': (
            'tier gate: tier=N dispatch requires every open claim at '
            'evidence_tier_attempted >= N-1. Fix: complete the lower-tier '
            'evidence first - raise the open claim\'s evidence_tier_attempted '
            'in claim-register.yaml by doing that tier\'s work (static/CTI '
            'before VM), then re-dispatch the tier=N claim.'
        ),
    },
    'tiercons': {
        'additionalContext': (
            'tier mismatch (#680): the dispatch envelope\'s `tier` must '
            'equal min(evidence_tier_attempted+1, 3) for the target claim '
            '(action_tier). Fix: re-dispatch with the tier named in the '
            'REJECT message - the rank_feeds event payload (`tiers` key) '
            'shows the computed tier per claim. To deliberately deviate, '
            'prefix the dispatch prompt with `agent-reasoning: <why>` '
            '(the deviation is recorded, not silently skipped).'
        ),
    },
    'selfcap': {
        'additionalContext': (
            'self-imposed time cap in the dispatch description but '
            'task_spec.time_budget_minutes=0/unset (contract: no budget until '
            'convergence). Fix: remove the cap wording from the dispatch '
            'description ("no self-cap" / "until closed"), or set '
            'task_spec.time_budget_minutes > 0 to authorise a ceiling - '
            'then re-dispatch.'
        ),
    },
    'heartbeat': {
        'additionalContext': (
            'heartbeat NOT registered / STALE - dispatching without monitoring '
            'is the #1 recurring failure. Fix BEFORE dispatching: run '
            'uv run --project <skill> <skill>/scripts/event_loop.py <ws> register '
            '--session <id> (a LIVE listener process is the monitoring '
            'credential; liveness = process liveness + refs, no cron) so '
            'monitoring is verifiably alive before the worker starts.'
        ),
    },
    'drift': {
        'additionalContext': (
            'plan drift detected (plan files lag reality). Fix: run '
            'uv run --project <skill> <skill>/scripts/plan_drift_detector.py <ws> --active-only '
            'to list the drifted items, then update global_plan.txt and/or '
            'runs/plan-C*.md to match what the run actually does (new claim, '
            'dropped step, superseded plan) - record the deviation reasoning - '
            'and re-check before re-dispatching. The gate verifies the '
            'amendment (issue-281): the same drift persisting 3 detection '
            'rounds emits a plan_repair_overdue escalation.'
        ),
    },
    'health': {
        'additionalContext': (
            'convergence loop unhealthy (STALLED / SPINNING). Fix: run '
            'uv run --project <skill> <skill>/scripts/convergence_health.py <ws> for the '
            'diagnostic - STALLED: re-prime the loop (workers/heartbeat alive? '
            'claim actually in progress?); SPINNING: reconcile what is being '
            're-done (usually a missing verify/promote step), then dispatch '
            'the remedy the diagnostic prints - at STALLED and SPINNING '
            'alike only a dispatch carrying its remedy marker for a stuck '
            'claim (or a sub-claim minted from it) is admitted, every other '
            'dispatch is rejected; with no stuck claim there is no remedy '
            'target - collapse the spin, then resume.'
        ),
    },
    'batteryreg': {
        'additionalContext': (
            'hook battery registry gate (issue 805, fail-closed): the '
            'battery cannot prove its own registration, so the dispatch '
            'is refused instead of silently ungated. Fix: make '
            'hooks/battery.yaml load + validate — run '
            'python -c "import battery_registry; '
            'print(battery_registry.validate_registry())" from hooks/ and '
            'repair the listed registry error(s); if a NEW check was added '
            'to the pre_check battery, REGISTER it in hooks/battery.yaml '
            'first (entry + trigger.gate + cost_class + telemetry_word + '
            'liveness_fingerprint in devkit/liveness_fingerprints.json — '
            '不入册不许跑).'
        ),
    },
    'backtrack': {
        'additionalContext': (
            'stuck worker(s) without a valid backtrack decision. Fix: append a '
            '"## backtrack" block to the stuck worker\'s '
            'runs/worker-status-*.md (decision: redispatch / escalate / '
            'retry_different + reason + new_approach), or resolve the stall '
            'directly, then re-run uv run --project <skill> <skill>/scripts/backtrack_gate.py '
            '<ws> to confirm clean before re-dispatching.'
        ),
    },
    'zerooutput': {
        'additionalContext': (
            'zero-output circuit tripped (v1.9.40, #256): the dispatch '
            'would repeat a same-family action fingerprint that hit N '
            'consecutive checkpoints with no belief change on THIS claim '
            '(facts/_INDEX.md + claim-register.yaml content). Fix: run '
            'uv run --project <skill> <skill>/scripts/failure_analysis_gate.py <ws> <claim> '
            '(answer the 3 questions), record the next method — the '
            'block clears itself once the workspace belief moves (the '
            'gate re-checks freshness every dispatch), or remove '
            'runs/zero-output-fingerprint.json as the last-resort escape '
            'hatch — then re-dispatch a DIFFERENT action family.'
        ),
    },
    'plan': {
        'additionalContext': (
            'plan-first gate (#239 v2: dispatch carries intent, not a plan — '
            'planning is the worker\'s first act of execution). This is a '
            'RE-dispatch: the claim already executed a dispatch, so it '
            'needs its plan reference. Fix: let the WORKER author '
            'runs/plan-C<NN>.md (goal / preflight / steps / fallback) in its '
            'own session — its first sanctioned write — citing its '
            'per-dispatch anchor with a `dispatch-anchor: <dispatch_ts from '
            'the KUNGLAO_DISPATCH_CONTEXT block>` line (worker-authored '
            'provenance, #57 gate 3), or reference the worker-authored plan '
            'path in the dispatch prompt (re-dispatch continuity only) - '
            'then re-dispatch.'
        ),
    },
    'toolfirst': {
        'additionalContext': (
            'tool-first gate (#294): the dispatch text matches a registered '
            'tools/_INDEX.yaml entry but carries no `tool-catalog:` marker. '
            'Fix: read <skill>/tools/_INDEX.md -> pick the matching '
            '_index-<category>.md entry -> add `tool-catalog: <tool-name>` to '
            'the dispatch prompt (or `tool-catalog: none (reasoning: <why '
            'not>)` if the registered tool genuinely does not apply) - then '
            're-dispatch.'
        ),
    },
    'granularity': {
        'additionalContext': (
            'granularity gate (#241: claim granularity discipline). This '
            'claim\'s worker-authored plan is monolithic — exceeds '
            'GRANULARITY_MAX_STEPS=8 enumerated steps or spans multiple '
            'mechanism domains (a monolithic claim degrades every downstream '
            'channel: spawn-recall, evidence verification, per-unit '
            'settlement, TS pricing). Fix: run '
            'uv run --project <skill> <skill>/scripts/claim_granularity.py '
            '<ws> --split <C-NN> (the #234 fan-out at creation time: mints '
            'domain sub-claims with depends_on edges + domain_family tags, '
            'each unit under K steps; the parent is marked SUPERSEDED with '
            'superseded_by = the sub-claim ids so the sub-claims enter the '
            'dispatchable pool), then dispatch the SUB-claims. The stderr '
            'message names the observed split (which steps belong to which '
            'family).'
        ),
    },
    'snapshot': {
        'additionalContext': (
            'anti state-loss marker missing (S1c v1.9.24). Fix: count facts/ '
            'first, then start the dispatch prompt with '
            '"facts-snapshot: N facts at <ts>" (e.g. '
            '"facts-snapshot: 9 facts at 2026-08-13T00:00Z") - the marker '
            'makes the pre-dispatch checkpoint verifiable - then re-dispatch.'
        ),
    },
    'readtargets': {
        'additionalContext': (
            'a v2 dispatch envelope must carry `read_targets`. Fix: resolve '
            'each task target BEFORE dispatch (GitNexus `context <symbol>` '
            'for code, `rg -n` for non-code) and add '
            '`"read_targets": [{"path": "...", "symbol": "<name>"}]` (or '
            '`{"path": "...", "lines": [start, end]}`) plus `"read_fallback"` '
            '(locate: symbol-first / heading-first / exact-or-gap) to the '
            'envelope. When the task genuinely has no file coordinate, '
            'declare `"read_targets": "none (reasoning: <why>)"`. v1 '
            'envelopes stay advisory; v2 makes the coordinate contract '
            'enforced.'
        ),
    },
    'devreason': {
        'additionalContext': (
            'priority deviation without justification (anti-spoof v1.9.24). '
            'Fix: add "agent-reasoning: <why C-<NN> instead of the ranked #1 '
            'C-<MM>>" to the dispatch prompt, or dispatch the top-ranked claim '
            'instead - the deviation must be recorded, not silently skipped.'
        ),
    },
    'envfresh': {
        'additionalContext': (
            'environment drift (v1.9.39, #475): a capability this dispatch '
            'needs is FAILED or STALE in runs/env-state.json (written by '
            'the env probe). Fix in order: (1) L1 deterministic '
            'repair: uv run --project <skill> <skill>/scripts/env_repair_l1.py '
            '<ws> --all (idempotent; safe no-op without the device); (2) if '
            'STALE: re-run the env probe to refresh the snapshot, then '
            're-dispatch; (3) if L1 cannot repair (VM lease gone), fix the '
            'root cause (re-lease the VM / re-attach the device) and re-init.'
        ),
    },
    'methodfamily': {
        'additionalContext': (
            '#432 method-family vocabulary gate: the declared APPROACH is '
            'not countable — either the declared token is outside the '
            'registered vocabulary (or the other(...) escape is '
            'malformed), or the task_spec constraint layer forbids the '
            'approach (the reject message names which). Fix: declare '
            '"method_family": "<token>" on the kunglao_dispatch v1 '
            'envelope with a registered token. The token names the '
            'approach — the Q(state signature, method family) key — '
            'NEVER the tool chain. Registered tokens live in '
            '<skill>/scripts/method_families.yaml (mined vocabulary; see '
            'method_families.derivation.md). No registered approach fits? '
            'Declare other(<one-line what this actually is>) — the line is '
            'quarantined, triaged via `python scripts/method_families.py '
            '--triage <ws>`, and promoted only by a reviewed registry diff.'
        ),
    },
}


def _record_reject(name: str, msg: str, paths: dict,
                   claim: str | None = None) -> None:
    """#683: a REJECT must be DURABLE, not stdout-only — one row appended
    to runs/gate-telemetry.jsonl (the shared gate-telemetry face,
    gate_telemetry.append_row), gate=worker_budget.<name>, rc=2 (the exit
    code this emission site returns), msg = the rejection reason. Pre-#683
    every worker_budget gate verdict (tier / cap / liveness / heartbeat /
    ...) printed and vanished — an orchestrator looping on the same
    REJECT accumulated silently and a post-mortem had nothing to count.

    Fail-open: bookkeeping must never change the verdict (a broken/absent
    ledger degrades to ONE rate-limited warn, the issue-275 batch-3
    posture) — the REJECT still fires either way.

    ``claim`` is the dispatch's claim id when one parsed (None scopes the
    row to the audit marker the feedback face ignores). The second seam
    mirrors the dispatch-gate hook's rc=2 tail: one ``dispatch-reject/1``
    row into the unified experience ledger (the decision machine's
    feedback face counts it — backoff below the retry limit, terminal at
    the limit — so a refusal becomes a state transition instead of a
    re-emitted verdict), reason token ``worker_budget.<name>`` naming the
    refusing gate; then the scheduler wake event, durable row first.
    Each seam rides its own fail-open envelope in the same posture as
    the telemetry face above."""
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws:
        return
    try:
        import gate_telemetry as _gt
        _gt.append_row(ws, f'worker_budget.{name}', 2, msg=msg)
    except Exception as exc:  # noqa: BLE001 — telemetry never breaks enforcement
        warn('reject_telemetry', f'{type(exc).__name__}: {exc}')
    claim_token = str(claim or '').strip() or None
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        from harness_common import utc_now_z
        from rlvr import dispatch_reject as _dr
        row = _dr.build_reject_row(
            claim=claim_token or _dr.UNPARSED_CLAIM,
            reason=f'worker_budget.{name}',
            detail=msg,
            trace_id=None,
            ts=utc_now_z())
        _dr.append_reject(ws, row)
        wake_claim = claim_token or _dr.UNPARSED_CLAIM
    except Exception as exc:  # noqa: BLE001 — the row never breaks enforcement
        warn('reject_row', f'{type(exc).__name__}: {exc}')
        wake_claim = claim_token
    # the scheduler-events stream seam is retired with the stream (the
    # durable dispatch-reject ledger row above stays the wake truth)
    try:  # the wake topology's event face: a refusal is an event too
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        import event_loop as _el
        _el._emit_quiet(ws, 'dispatch.rejected',
                        {'task': wake_claim or 'unparsed',
                         'reason': f'worker_budget.{name}'})
    except Exception as exc:  # noqa: BLE001 — the emit never breaks enforcement
        warn('reject_event_loop_emit', f'{type(exc).__name__}: {exc}')


def _reject(name: str, msg: str, paths: dict,
            claim: str | None = None) -> int:
    """REJECT with guidance (issue #270): stderr summary + stdout JSON
    hookSpecificOutput.additionalContext. Exit 2 semantics unchanged.

    #55: the guidance lands in agent context wrapped in
    <gate-verdict>...</gate-verdict> — verdict + repair path read as one
    producer-attributed unit (references/contracts/xml-injection-standard.md). The
    tag is applied HERE, at the emission site, so the REJECT_FIXES table
    and the stderr summary stay raw. Tags mark, never gate: rc=2 unchanged.

    #683: THE chokepoint for every worker_budget gate REJECT — the durable
    telemetry row is written HERE, so tier/cap/liveness/heartbeat and the
    whole pre_check battery are auditable without touching each gate.

    ``claim`` is the dispatch's claim id when the caller has one in
    scope (the battery, the read-targets and method-family gates all
    do); it names the refused dispatch on the durable row."""
    print(f'REJECT {name}: {msg}', file=sys.stderr)
    _record_reject(name, msg, paths, claim=claim)
    # the per-tick audit join needs the skip EVENT at the moment it
    # happens: one dispatch_skipped ledger row per gate REJECT (the gate
    # name rides matched_rule, the reason rides detail; the claim id is
    # not resolvable at this chokepoint without widening the signature).
    # Fail-open: telemetry never moves the verdict, rc stays 2.
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if ws and _klog is not None:
        try:
            _klog.emit(Path(ws), 'hook:worker_budget',
                       action='dispatch_skipped',
                       matched_rule=str(name or '') or None,
                       detail=str(msg or '')[:300])
        except Exception as exc:  # noqa: BLE001 — the skip row never gates
            warn('reject_skip_row', f'{type(exc).__name__}: {exc}')
    entry = REJECT_FIXES.get(name)
    if not entry:
        return 2
    fix = entry['additionalContext']
    fix = fix.replace('<skill>', str(_SKILL_ROOT)).replace('<ws>',
                                                           paths.get('workspace') or '<ws>')
    print(json.dumps({
        'hookSpecificOutput': {
            'hookEventName': 'PreToolUse',
            'additionalContext': _gate_verdict(
                f'worker_budget REJECT {name}: {msg}\n\n'
                f'How to fix:\n{fix}'
            ),
        },
    }, ensure_ascii=False))
    return 2


# ---------- hook entry ----------

def check_heartbeat_alive(state_path: Path) -> tuple[bool, str]:
    """v1.9.28 lineage, the event-loop face: a dispatch REQUIRES the wake
    loop to be verifiably alive. armed = a LIVE listener process
    registered AND refs non-empty (pending workers / open claims) —
    process liveness; no cron, no tick continuity (the retired
    continuous-tick standard died with the cron face)."""
    try:
        ws = Path(state_path).resolve().parent  # analysis_state.txt -> ws
        import event_loop
        ok = bool(event_loop.listening(ws))
    except Exception as exc:  # noqa: BLE001 — the gate must answer, never crash
        return (False, f'event-loop probe unavailable ({exc}) - register: '
                       'event_loop.py <ws> register --session <id>')
    if ok:
        return (True, 'event loop listening (live listener process)')
    return (False,
            'event loop NOT LISTENING - monitoring is not verifiably alive. '
            'BEFORE dispatching, run:\n'
            '  uv run --project <skill> <skill>/scripts/event_loop.py <ws> '
            'register --session <id>\n'
            'liveness = process liveness (a live listener) + refs; no cron.')

# module-level timedelta for the gate (datetime itself stays local-import,
# same convention as check_heartbeat_alive)
from datetime import timedelta as _env_timedelta  # noqa: E402

# which env capabilities a dispatch actually needs: VM-channel tools and any
# tier>=2 dynamic work (T2/T3 run in the VM / on-device per the tier ladder).
_ENV_CAP_FOR_TOOL_PREFIX = (
    'mcp__ghidra__',      # decompiler MCP — bridge liveness
    'mcp__x64dbg__',      # remote debugger — VM channel
)


def _env_caps_needed(tier: int, tools: list[str]) -> set[str]:
    """Env capabilities this dispatch depends on (vm_reachable for VM-channel
    tools / tier>=2; mcp_bridge for MCP decompiler tools)."""
    caps: set[str] = set()
    if tier >= 2:
        caps.add('vm_reachable')
    for t in tools:
        if t in VM_TOOLS or t.startswith('mcp__x64dbg'):
            caps.add('vm_reachable')
        if t.startswith(_ENV_CAP_FOR_TOOL_PREFIX[0]) or t.startswith('mcp__ida'):
            caps.add('mcp_bridge')
        # #474 follow-up: jdb/jdwp-driving tools gate on the jdwp capability
        if 'jdwp' in t or 'jdb' in t:
            caps.add('jdwp_debug')
    return caps


def check_env_fresh(paths: dict, tier: int = 0, tools: list[str] | None = None) -> tuple[bool, str]:
    """#475: three-state env-state freshness gate — PURE FILE READ (<5ms).

    Missing/corrupt env-state.json -> FAIL_OPEN + hint (env freshness is
    new; pre-existing workspaces must not start failing). Explicit FAIL on a
    capability this dispatch needs -> REJECT with L1 repair guidance. Any
    needed entry older than 2x TTL -> REJECT with the self-heal hint (run
    the env probe refreshes the snapshot by construction).
    """
    ws = paths.get('workspace')
    if not ws:
        return True, ''
    from datetime import datetime, timezone
    p = Path(ws) / ENV_STATE_FILE
    if not p.exists():
        return True, ('no runs/env-state.json — env freshness unverified; '
                      'the env probe writes it, or re-init')
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        # #475 review HIGH-1: valid JSON of the WRONG SHAPE (list top-level,
        # string entries) parses fine then crashes on .get — guard both.
        if not isinstance(data, dict):
            raise ValueError('env-state.json top level is not an object')
        per = data.get('per_capability') or {}
        if not isinstance(per, dict):
            raise ValueError('per_capability is not an object')
    except (OSError, ValueError, json.JSONDecodeError):
        return True, 'env-state.json unreadable/malformed — fail open (re-run the env probe to rewrite)'
    needed = _env_caps_needed(tier, tools or [])
    if not needed:
        return True, ''
    now = datetime.now(timezone.utc)
    stale_line = _env_timedelta(minutes=ENV_STATE_TTL_MINUTES * 2)
    for cap in sorted(needed):
        entry = per.get(cap)
        if not entry or not isinstance(entry, dict):
            continue  # unprobed or wrong-shape — not evidence, fail open
        if entry.get('status') == 'fail':
            return (False,
                    f'env drift: {cap} FAIL ({(entry.get("detail") or "")[:120]}) - '
                    f'run L1 repair: uv run --project <skill> <skill>/scripts/env_repair_l1.py <ws> --all')
        ts = entry.get('last_probe_ts', '')
        try:
            age = now - datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
        except ValueError:
            continue  # unparseable ts — not evidence of drift; fail open
        if age > stale_line:
            return (False,
                    f'env-state STALE: {cap} last probe {int(age.total_seconds()//60)} min ago '
                    f'(> {ENV_STATE_TTL_MINUTES * 2}) - re-run the env probe to refresh, then re-dispatch')
    return True, ''


def check_env_premise(paths: dict, tier: int = 0,
                      tools: list[str] | None = None) -> tuple[bool, str]:
    """#340 scope B: premise-probe reconciliation at the dispatch seam.

    When this dispatch needs capability X (`_env_caps_needed` — the single
    source of capability names), an ACTIVE env-attribution premise in
    blockers/*.md claims X unavailable, and runs/env-state.json shows X
    liveness PASS, two machine-readable records disagree and the probe
    wins: the premise is marked SUSPECT (append-only history line), a
    one-shot on-demand capability re-probe is scheduled (the #474 channel,
    scripts/premise_gate.run_pending_reprobe), and
    `env_premise_contradiction` is emitted to the event ledger. The
    dispatch itself is NEVER rejected on the stale premise — routing, not
    awareness (#340 design axiom).

    Posture (owner ruling 2026-09-28): the DESIGNED no-op paths keep their
    pass — missing workspace, no needed caps, missing/unreadable
    env-state.json (pinned by test). An ERROR is fail-closed: a crashed
    vocabulary lookup or reconciliation REJECTS the dispatch with the
    cause (a gate that cannot see must not wave the action through; a
    buggy gate blocking dispatches until fixed is the accepted
    tradeoff). The (True, '') shape remains the contract for every
    non-error path: this check is the channel that kills the false
    premise, not another gate for the orchestrator to argue with."""
    ws = paths.get('workspace')
    if not ws:
        return True, ''
    try:
        needed = _env_caps_needed(tier, tools or [])
    except Exception as exc:  # noqa: BLE001 — FAIL_CLOSED (owner ruling 2026-09-28)
        warn('gate_error:env_caps_vocab', f'{type(exc).__name__}: {exc}')
        return (False, f'ENV-PREMISE GATE: capability vocabulary failed '
                       f'({type(exc).__name__}: {exc}) — gate error is '
                       'fail-closed; repair _env_caps_needed before '
                       'dispatching.')
    if not needed:
        return True, ''
    p = Path(ws) / ENV_STATE_FILE
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        per = data.get('per_capability') if isinstance(data, dict) else None
        if not isinstance(per, dict):
            per = {}
    except (OSError, ValueError, json.JSONDecodeError):
        return True, ''  # missing/corrupt env-state: fail-open (unchanged)
    try:
        import premise_gate
        premise_gate.reconcile_dispatch(Path(ws), needed, per)
    except Exception as exc:  # noqa: BLE001 — FAIL_CLOSED (owner ruling 2026-09-28)
        warn("gate_error:env_premise_reconcile", f'{type(exc).__name__}: {exc}')
        return (False, f'ENV-PREMISE GATE: reconciliation crashed '
                       f'({type(exc).__name__}: {exc}) — gate error is '
                       'fail-closed; repair premise_gate wiring before '
                       'dispatching.')
    return True, ''


def _declared_trace_id(prompt: str) -> str | None:
    """#879: the v1 envelope's optional `trace_id` (meta passthrough), or
    None. Format-invalid declarations degrade to None (the dispatch row stays
    un-attributed — honest; dispatch_gate's WARN face covers the drift)."""
    try:
        lib = load_hooks_lib()
        meta = lib.parse_dispatch_json(prompt or "")[3]
        v = meta.get("trace_id") if isinstance(meta, dict) else None
        if isinstance(v, str):
            if _klog is not None:
                return v if _klog.TRACE_ID_RE.match(v) else None
            import re as _re
            return v if _re.match(r"^tr-[a-z0-9][a-z0-9._-]*-\d+$", v) else None
    except Exception:  # noqa: BLE001 - linkage never blocks dispatch
        return None
    return None



def _tool_call_key(payload: dict) -> str | None:
    """Stable file key for the same host call across hook processes."""
    tool_id = payload.get("tool_use_id")
    if not isinstance(tool_id, str) or not tool_id:
        return None
    return hashlib.sha256(tool_id.encode()).hexdigest()


def _accepted_tool_input(tool_input: dict, view: dict) -> dict:
    """Put the adopted method on the worker's actual input."""
    if view.get("method_source") != "sampled-adoption":
        return tool_input
    prompt = tool_input["prompt"]
    start = load_hooks_lib().DISPATCH_JSON_START_RE.search(prompt)
    if not start:
        raise ValueError("adopted method requires a dispatch envelope")
    doc, size = json.JSONDecoder().raw_decode(prompt[start.start():])
    doc["kunglao_dispatch"]["method_family"] = view["actual_method_family"]
    return {**tool_input, "prompt": (prompt[:start.start()] +
            json.dumps(doc, ensure_ascii=False) +
            prompt[start.start() + size:])}


def _method_adopted_input(payload: dict, paths: dict,
                          view: dict | None) -> dict:
    """The tool_input after any sampled-adoption rewrite (the pre-K11
    face). Only a host-correlated call (tool_use_id + workspace) adopts,
    matching the staging boundary; a rewrite fault is one loud warn."""
    tool_input = payload.get("tool_input") or {}
    if _tool_call_key(payload) is None or not paths.get("workspace"):
        return tool_input
    if not view or not view.get("actual_method_family") \
            or view.get("method_source") != "sampled-adoption":
        return tool_input
    try:
        return _accepted_tool_input(tool_input, view)
    except Exception as exc:  # noqa: BLE001 — missing receipt leaves credit unknown
        warn("method_family.stage", f"{type(exc).__name__}: {exc}")
        return tool_input


def _envelope_family(prompt: str) -> str | None:
    """The dispatch envelope's declared method family (single parse face)."""
    try:
        meta = load_hooks_lib().parse_dispatch_json(prompt or "")[3]
        fam = meta.get("method_family") if isinstance(meta, dict) else None
        return str(fam).strip() if fam else None
    except Exception:  # noqa: BLE001 — envelope parse is best-effort
        return None


def _apply_worker_brief(tool_input: dict, paths: dict, claim,
                        family: str | None = None,
                        dispatch_id: str | None = None,
                        verifier_role: bool = False) -> dict:
    """Append the pending decision's signal binding + applicable compose
    cards to the worker dispatch prompt (rc6 K11). The block is rendered
    by dispatch_context.worker_brief_inject (ONE text source); an already
    injected prompt is left untouched (idempotent). Verifier-role
    dispatches get no worker brief. Fail-open loud: a render fault is ONE
    warn and the original tool_input still dispatches."""
    ws = paths.get("workspace") if isinstance(paths, dict) else None
    prompt = tool_input.get("prompt") if isinstance(tool_input, dict) else None
    if (not ws or not claim or verifier_role
            or not isinstance(prompt, str) or not prompt):
        return tool_input
    try:
        import dispatch_context as _dc
        if _dc.DISPATCH_INJECT_MARKER in prompt:
            return tool_input
        fam = str(family or "").strip() or _envelope_family(prompt)
        block = _dc.worker_brief_inject(
            ws, claim, family=fam, dispatch_id=dispatch_id,
            verifier_role=verifier_role)
        if not block:
            return tool_input
        return {**tool_input, "prompt": f"{prompt}\n\n{block}"}
    except Exception as exc:  # noqa: BLE001 — render fault: one warn, dispatch intact
        warn("worker_brief.inject", f"{type(exc).__name__}: {exc}")
        return tool_input


def _accept_dispatch_input(payload: dict, paths: dict, *, claim, agent,
                           dispatch_id, tier, tools, view, family,
                           verifier_role: bool = False) -> bool:
    """Fold the method-adoption rewrite and the K11 worker brief into ONE
    accepted tool_input, stage the execution receipt, and emit the single
    PreToolUse updatedInput on stdout. Returns the deferred_observation
    flag for _dispatch_lifecycle."""
    accepted = _method_adopted_input(payload, paths, view)
    accepted = _apply_worker_brief(accepted, paths, claim, family=family,
                                   dispatch_id=dispatch_id,
                                   verifier_role=verifier_role)
    deferred = _stage_method_decision(
        payload, paths, claim=claim, agent=agent, dispatch_id=dispatch_id,
        tier=tier, tools=tools, view=view, accepted_input=accepted)
    if accepted != payload.get("tool_input"):
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "updatedInput": accepted,
        }}, ensure_ascii=False))
    return deferred


def _input_digest(tool_input: dict) -> str:
    canonical = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _stage_method_decision(payload: dict, paths: dict, *, claim, agent,
                           dispatch_id, tier, tools, view,
                           accepted_input: dict | None = None) -> bool:
    """Stage host hook calls until PostToolUse proves that they ran."""
    call_key = _tool_call_key(payload)
    if call_key is None or not paths.get("workspace"):
        return False  # direct consumers already own their execution boundary
    if not view or not view.get("actual_method_family") or not dispatch_id:
        return True
    try:
        from _common import atomic_write_text
        from rlvr import learning_seal, q_cells

        accepted = (accepted_input if accepted_input is not None
                    else payload["tool_input"])
        receipt = learning_seal.sign_row({
            "tool_call_key": call_key,
            "input_sha256": _input_digest(accepted),
            "claim": claim, "agent": agent, "dispatch_id": dispatch_id,
            "tier": tier, "tools": tools, "sampler_view": view,
            "signature": q_cells._task_open_signature(paths["workspace"]),
        })
        path = (Path(paths["workspace"]) / q_cells.DISPATCH_DECISION_REL
                / f"{dispatch_id}-{call_key}.json")
        atomic_write_text(path, json.dumps(receipt, ensure_ascii=False), unique=True)
    except Exception as exc:  # noqa: BLE001 — missing receipt leaves credit unknown
        warn("method_family.stage", f"{type(exc).__name__}: {exc}")
    return True


def _record_executed_method(payload: dict, paths: dict) -> None:
    """Publish only after the host reports running the accepted input."""
    call_key = _tool_call_key(payload)
    ws = paths.get("workspace")
    if call_key is None or not ws:
        return
    try:
        from rlvr import consolidated_ledger, learning_seal, q_cells, settlement_wire

        matches = list((Path(ws) / q_cells.DISPATCH_DECISION_REL).glob(
            f"*-{call_key}.json"))
        if len(matches) != 1:
            return
        path = matches[0]
        receipt = json.loads(path.read_text(encoding="utf-8"))
        tool_input = payload.get("tool_input", {})
        if not learning_seal.trusted_rows([receipt], op="dispatch.decision"):
            return
        if (receipt.get("tool_call_key") != call_key
                or _input_digest(tool_input) != receipt["input_sha256"]):
            return
        with consolidated_ledger.family_lock(ws, "settlement"):
            if not any(r.get("dispatch_id") == receipt["dispatch_id"]
                       for r in q_cells.dispatch_rows(ws)):
                recorded = _qcell_record_dispatch(
                    paths, tool_input["prompt"], receipt["claim"], receipt["agent"],
                    receipt["dispatch_id"], tier=receipt["tier"], tools=receipt["tools"],
                    sampler_view=receipt["sampler_view"], signature=receipt["signature"])
                if not recorded:
                    return
        if settlement_wire.bank_confirmed_dispatch(
                ws, receipt["claim"], receipt["dispatch_id"]):
            path.unlink()
    except FileNotFoundError:
        return
    except Exception as exc:  # noqa: BLE001 — telemetry, never worker enforcement
        warn("method_family.executed", f"{type(exc).__name__}: {exc}")


def _qcell_record_dispatch(paths: dict, prompt: str, cid: str | None,
                           agent_name: str,
                           dispatch_id: str | None = None,
                           tier=None, tools=None,
                           sampler_view: dict | None = None,
                           signature: str | None = None) -> bool:
    """#429 §4: record the (signature_hash, method_family) observation
    at the dispatch ALLOW tail — the Q-cell data spine for the TS
    envelope sampler (scripts/rlvr/q_cells.py).

    Fail-open telemetry ONLY: a failure here never turns an ALLOW into
    anything else, and the #432 vocabulary gate stays the sole
    ENFORCEMENT face. This hook imports rlvr.q_cells (never
    state_signature directly — the #396 freeze pins the decision faces
    import-clean); the signature is computed inside the module. A
    missing accepted method leaves no observation."""
    try:
        from rlvr import q_cells as _qc429
        meta = None
        try:
            meta = load_hooks_lib().parse_dispatch_json(prompt)[3]
        except Exception:  # noqa: BLE001 — envelope parse best-effort
            meta = None
        result = _qc429.record_dispatch_observation(
            paths.get('workspace'), prompt, envelope_meta=meta,
            claim=cid, agent=agent_name, dispatch_id=dispatch_id,
            tier=tier, tools=tools, sampler_view=sampler_view,
            **({"signature": signature} if signature else {}))
        if result.get("appended"):
            # the chain registry's mint at the dispatch ALLOW tail — its
            # own fail-open cage, NEVER the observation cage below: a
            # chain failure must not flip this function's result (the
            # executed-method confirmation reads it to decide whether to
            # consume the dispatch decision file).
            # chain-decision-execution-binding task 3: the gate view's
            # decision id (the s1 contract key, present exactly when a
            # pending decision bound this dispatch) rides the chain
            # mint — the chain names its decision.
            _chain_open_face(paths.get('workspace'), cid, result, meta,
                             dispatch_id, agent_name,
                             decision_id=(sampler_view or {}).get(
                                 'decision_id'))
        return bool(result["appended"])
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('qcell_record', f'{type(exc).__name__}: {exc}')
        return False


def _chain_open_face(ws, cid, result, meta, dispatch_id, agent_name,
                     decision_id=None) -> None:
    """Mint the rollout chain for one ALLOWED dispatch (one subagent
    session = one chain). Rides its own fail-open cage: a chain failure
    is one canonical warn and never touches the observation result.
    ``decision_id`` — the pending chain decision the gate view bound to
    this dispatch (chain-decision-execution-binding task 3): stamped on
    the open row so the chain names its decision."""
    try:
        from rlvr import rollout_chain
        meta_map = meta if isinstance(meta, dict) else {}
        rollout_chain.open(ws=ws, claim=cid,
                           method_family=result.get("family"),
                           action=str(meta_map.get("action_type")
                                     or "dispatch"),
                           params=dict(meta_map),
                           dispatch_id=dispatch_id, agent=agent_name,
                           decision_id=decision_id)
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('qcell_chain_open', f'{type(exc).__name__}: {exc}')


def _dispatch_lifecycle(paths: dict, tier: int, tools: list[str],
                        cid: str | None, agent_name: str,
                        prompt: str = '',
                        method_family: str | None = None,
                        dispatch_id: str | None = None,
                        sampler_view: dict | None = None,
                        record_observation: bool = True) -> None:
    """#461: apply the dispatch linkage at the approval point — renew the
    activation TTL (auto --renew), complete the active set, flip phase to
    DISPATCH (via hook_activation.dispatch_linkage), and append the
    dispatch event to the unified log (kunglao_log.emit, #459 target).

    Fail-open with a stderr WARN: linkage is liveness/observability and
    must not block an already-approved dispatch. The fail-CLOSED side is
    the TTL itself — if the linkage stops working, the activation expires
    within 30 min and the sleeping hooks reject further dispatches.

    #432: method_family rides the detail as `method_family=<token>` so
    the unified log is replay-re-indexable (scripts/method_families.reindex
    scans this face; consumers parse by substring, appending is safe).
    """
    ws = paths.get('workspace')
    if not ws:
        return
    ws_path = Path(ws)
    fam = f' method_family={method_family}' if method_family and record_observation else ''
    try:
        if _ha_link is not None:
            _ha_link.dispatch_linkage(ws_path)
        if _klog is not None:
            _klog.emit(
                ws_path, 'hook:worker_budget', 'dispatch', claim=cid,
                trace_id=_declared_trace_id(prompt),
                detail=f'tier={tier} tools={",".join(tools)} '
                       f'agent={agent_name or "?"}{fam} '
                       f'(#461 linkage: renew + '
                       f'arm + phase=DISPATCH)')
    except Exception as exc:  # noqa: BLE001 - linkage never blocks dispatch
        print(f'[kunglao-agent] dispatch linkage WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)
    # #429 §4: the round-layer observation (s_r = state-sig/1 at dispatch,
    # method_family declared on the envelope) — the sampler's data spine.
    # Fail-open inside; rejected dispatches above never reach this line.
    if record_observation:
        _qcell_record_dispatch(paths, prompt, cid, agent_name, dispatch_id,
                               tier=tier, tools=tools, sampler_view=sampler_view)


def _resolve_dispatch_agent(payload: dict, prompt_text: str) -> str | None:
    """#237 H1: agent resolver single-sourced with dispatch_gate's D2 face
    (lib_kunglao.resolve_dispatch_agent, all payload shapes). The #461
    corroboration row must name the same agent the pass-through faces
    resolved, or plan_drift_detector's D3 marker check can never
    corroborate the dispatch (subagent_type-shaped dispatches used to
    resolve to `agent=?` here)."""
    try:
        return load_hooks_lib().resolve_dispatch_agent(payload, prompt_text)
    except Exception:  # noqa: BLE001 - identity best-effort, row stays ?-marked
        return None


def _is_verifier_remediation_dispatch(ws, claim_id: str, payload: dict,
                                      prompt_text: str) -> bool:
    """#237 D2: same predicate as dispatch_gate's drift pass-through (lib
    single source). worker_budget's own pre_check drift gate rides the SAME
    dispatch and must reach the identical verdict, or the honest remediation
    path deadlocks at the second hook. Lib outage -> False (legacy drift
    gate applies — an unavailable resolver must not newly open the gate)."""
    try:
        return load_hooks_lib().is_verifier_remediation_dispatch(
            ws, claim_id, payload, prompt_text)
    except Exception:  # noqa: BLE001 — degraded copy: legacy gate applies
        return False


def _is_verifier_role_dispatch(payload: dict, prompt_text: str) -> bool:
    """F2/K5: single-source role-only predicate
    (lib_kunglao.is_verifier_role_dispatch) for the cost-breaker
    exemption — verifier-class dispatches (red-team / verdict-scorer /
    settler) must not be blocked by the breaker that caps runaway
    producer spend. Lib outage -> False (the breaker stays active)."""
    try:
        return load_hooks_lib().is_verifier_role_dispatch(payload, prompt_text)
    except Exception:  # noqa: BLE001 — degraded copy: breaker applies
        return False


def _strategic_declared_face(ws) -> dict | None:
    """issue-1005 S5: the LAST strategic-action declaration row's
    declared face — the PREFERRED declared-face source for the
    reconciliation view (the dispatch seam's own record of the
    strategic route; appended history, last row wins). None on absence
    or outage: the envelope family face stays the fallback and the view
    keeps its pre-change shape. Fail-open: telemetry never blocks the
    gate (one rate-limited warn)."""
    try:
        from rlvr import strategic_action as _sa  # noqa: PLC0415 — lazy
        row = _sa.latest_declaration(ws)
        if row is None:
            return None
        return {"declared_route": row.get("route"),
                "declared_propensity": row.get("propensity"),
                "declared_propensity_interpretation":
                    "historical_smoothed_frequency" if row.get("declared") is True else None,
                "declared_source": _sa.SCHEMA}
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('strategic_declaration.face', f'{type(exc).__name__}: {exc}')
        return None


def _arm_context_of(meta) -> dict | None:
    """The dispatch envelope's arm dims as the sampler's arm_context —
    the SAME dims the ALLOW tail's write face keys the dispatch row
    with, so the gate's own draw addresses the keyed cell the bank will
    write (None when the envelope carries none of them: the pre-change
    unkeyed read face)."""
    if not isinstance(meta, dict):
        return None
    ctx = {}
    for key in ("context_recipe", "verification_mode", "tier",
                "agent_type"):
        if key in meta:
            ctx[key] = meta[key]
    return ctx or None


def _sample_reconciliation(ws, declared: str | None,
                           arm_meta: dict | None = None) -> dict:
    """#691: what the RL sampler would choose for THIS dispatch — the
    gate's own draw (rlvr.strategy_store.reconcile_declaration: the same
    face ``method_lead`` renders, recomputed at dispatch time so nothing
    the envelope says can move it) plus the declared family's propensity
    under it. The envelope meta keys the draw at the dispatch's own arm
    address (the credit-key factory alignment — the propensity the view
    records belongs to the cell the bank writes). issue-1005 S5: the
    strategic-action declaration row is the PREFERRED declared face for
    the strategic route — when the workspace holds a row, the view
    carries ``declared_route`` / ``declared_propensity`` /
    ``declared_source`` beside the method-family reconciliation; with no
    row the view keeps its shape. Fail-open to the all-None gap view: a
    sampler failure is ONE rate-limited warn (error class only) and the
    dispatch proceeds — telemetry never turns an ALLOW into anything
    else."""
    gap = {"sampled_family": None, "propensity": None,
           "prior_source": None, "deviates": False,
           "sampled_propensity": None, "round_lead": None}
    if not ws:
        return gap
    face = _strategic_declared_face(ws)
    try:
        from rlvr import strategy_store as _ss691  # noqa: PLC0415 — lazy
        view = _ss691.reconcile_declaration(ws, declared,
                                            arm_context=_arm_context_of(
                                                arm_meta))
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('method_family.sample_view', f'{type(exc).__name__}: {exc}')
        view = {**gap, "sample_error": type(exc).__name__}
    if view.get("sample_error") and _klog is not None:
        try:
            _klog.emit(Path(ws), 'hook:worker_budget', 'gate_sample_failed',
                       detail=view["sample_error"])
        except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
            warn('method_family.sample_event', f'{type(exc).__name__}: {exc}')
    return {**view, **face} if face else view


def _override_reason(prompt: str) -> str | None:
    """The recorded-decision reason face: an ``agent-reasoning:`` line is
    the dispatch's own logged override rationale — the reason rides the
    ``sample_deviation`` record (a deviation without the line is
    recorded without a reason, never refused)."""
    m = re.search(r'agent-reasoning:[ \t]*([^\n]+)', prompt or '',
                  re.IGNORECASE)
    if not m:
        return None
    return m.group(1).strip()[:200] or None


def _emit_sample_deviation(ws, cid, declared, view: dict,
                           prompt: str) -> None:
    """#691: the deviation from the sampler's draw is a RECORDED
    decision, never a new gate (2026-10-14 acceptance amendment:
    exception paths are decisions with recorded reasons, never a new
    prefix bypass) — one ``sample_deviation`` event into the unified log
    carrying the deviation's logged propensity, the sampler view it
    deviated from, and the dispatch's own recorded reason when it
    declared one (``agent-reasoning:`` — the prefix that excuses the
    top-1 claim rank elsewhere never silences this record). Fail-open: a
    logging failure never blocks the dispatch (one stderr note)."""
    reason = _override_reason(prompt)
    lead = view.get('round_lead')
    detail = json.dumps({
        'declared': str(declared),
        'sampled': view.get('sampled_family'),
        'propensity': view.get('propensity'),
        'prior_source': view.get('prior_source'),
        'round_lead': lead,
        'lead_override': bool(lead) and str(lead) != str(declared),
        'reason': reason,
    }, ensure_ascii=False)
    try:
        if ws and _klog is not None:
            _klog.emit(Path(ws), 'hook:worker_budget', 'sample_deviation',
                       claim=cid, detail=detail,
                       trace_id=_declared_trace_id(prompt))
    except Exception as exc:  # noqa: BLE001 — logging never blocks dispatch
        print(f'worker_budget: sample_deviation emit failed ({exc!r})',
              file=sys.stderr, flush=True)
    print(f'SAMPLE-DEV: declared {declared} != sampled '
          f'{view.get("sampled_family")} '
          f'(propensity={view.get("propensity")})',
          file=sys.stderr, flush=True)


def _pending_chain_decision(ws, cid) -> dict | None:
    """The pending chain decision that binds THIS dispatch's family
    (chain-decision-execution-binding D2/D3). None = absent, expired or
    already consumed — the legacy declared/sampled path stays
    byte-identical. Fail-open: a store outage never blocks the gate."""
    if not ws or not cid:
        return None
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy
        return rollout_chain.pending_decision(ws, cid)
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('chain_decision.pending', f'{type(exc).__name__}: {exc}')
        return None


def _consume_pending_chain_decision(ws, cid, dispatch_id) -> bool:
    """One-shot consumption stamp (``consumed_by``) after the decision's
    family passed validation. Fail-open: telemetry never flips the gate."""
    if not ws or not cid or not dispatch_id:
        return False
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy
        return bool(rollout_chain.mark_pending_consumed(ws, cid, dispatch_id))
    except Exception as exc:  # noqa: BLE001 — telemetry, never the gate
        warn('chain_decision.consume', f'{type(exc).__name__}: {exc}')
        return False


def _bind_pending_decision(ws, cid, declared):
    """chain-decision-execution-binding D2: the pending decision leg.
    Returns ``(decision_family, pending, conflict)`` — a live pending
    decision's family IS the authoritative declared family (the code's
    existing ``actual = declared or sampled`` rule makes it execute); a
    conflict is the envelope declaring a different family (recorded as a
    warn + the view's ``decision_conflict``, never an override — the
    decision wins). An empty family means no live pending decision."""
    pending = _pending_chain_decision(ws, cid)
    decision_family = str(pending.get('family') or '') if pending else ''
    conflict = bool(decision_family and declared
                    and decision_family != declared)
    if conflict:
        warn('chain_decision.conflict',
             f'{cid}: envelope declared {declared} but decision '
             f'{pending.get("decision_id")} names {decision_family} — '
             'the decision wins')
    return decision_family, pending, conflict


def _stamp_pending_view(view, pending, conflict, envelope_declared) -> dict:
    """The binding's receipt on the reconciliation view: the decision id
    and, on conflict, the envelope's family (the decision wins). The view
    rides the dispatch observation row; no new telemetry word."""
    if not pending:
        return view
    view = dict(view or {})
    view['decision_id'] = str(pending.get('decision_id') or '')
    if conflict:
        view['decision_conflict'] = str(envelope_declared)
    return view


def _method_family_gate(paths: dict, prompt: str, cid: str | None,
                        row_agent: str, tier: int,
                        tools: list, dispatch_id: str | None = None,
                        verifier_role: bool = False,
                        ) -> tuple[int | None, str | None, dict | None]:
    """Resolve one method decision and enforce current dispatch eligibility.

    A supported draw can supply an omitted declaration; an explicit one may
    deviate subject to vocabulary/task constraints. A verifier-role dispatch
    never binds or consumes a pending chain decision. Return (reject code or
    None, accepted method or None, decision view); a cold sampler and absent
    declaration leave the method unspecified.
    """
    if cid is None:
        return (None, None, None)
    if _mf432 is None:
        # partial deployment without the registry module — the gate cannot
        # see, so it must not wave the dispatch through (fail-closed)
        return (_reject(
            'methodfamily',
            'method-family registry module unavailable (scripts/'
            'method_families.py not importable) — fail-closed per the '
            '2026-09-28 owner ruling; repair the deployment.', paths,
            claim=cid), None, None)
    mf_meta = None
    try:
        mf_meta = load_hooks_lib().parse_dispatch_json(prompt)[3]
    except Exception:  # noqa: BLE001 — envelope parse is best-effort
        mf_meta = None
    declared = _mf432.declared_value(mf_meta, prompt)
    envelope_declared = declared
    decision_family, pending, conflict = (
        ('', None, False) if verifier_role
        else _bind_pending_decision(paths.get('workspace'), cid, declared))
    declared = decision_family or declared
    view = _sample_reconciliation(paths.get('workspace'), declared,
                                  arm_meta=mf_meta)
    mf_value = view.get('actual_method_family') or declared
    view = _stamp_pending_view(view, pending, conflict, envelope_declared)
    if not mf_value:
        return (None, None, None)
    # the ws threads the overlay admission path: a discovered arm
    # validates only when THIS workspace carries its expansion receipt
    mf_ok, mf_msg = _mf432.validate_method_family(
        mf_value, ws=paths.get('workspace'))
    if not mf_ok:
        return (_reject('methodfamily', mf_msg, paths, claim=cid), None, None)
    from rlvr.strategy_store import method_constraint_violation  # noqa: PLC0415
    restriction = method_constraint_violation(paths.get('workspace'), mf_value)
    if restriction:
        return (_reject('methodfamily', restriction + '; sampler propensity cannot authorize it', paths, claim=cid), None, None)
    # one-shot consumption ONLY after the family passed validation: a
    # dispatch rejected above leaves the decision consumable.
    if pending and _consume_pending_chain_decision(
            paths.get('workspace'), cid, dispatch_id):
        view['decision_consumed_by'] = str(dispatch_id)
    # A deviation from the draw is a recorded decision, never a gate:
    # the reconciliation view rides the usage row below and the
    # sample_deviation event carries the dispatch's own reason when it
    # declared one; other(...) keeps its validation and quarantine route.
    # #804 usage merge (R3): the side usage-ledger write is CLOSED — the
    # #691 reconciliation view rides the dispatch observation row (the
    # ALLOW tail's lifecycle record), never a parallel ledger.
    mf_other = _mf432.parse_other_detail(mf_value)
    if mf_other is not None:
        _mf432.append_quarantine_row(paths.get('workspace'), cid,
                                     mf_other, row_agent)
    if view.get('deviates'):
        _emit_sample_deviation(paths.get('workspace'), cid, mf_value,
                               view, prompt)
    return (None, mf_value, view)


def _read_targets_gate(paths: dict, prompt: str, cid) -> int | None:
    """Coordinates-first dispatch: version-scoped enforcement.

    v1 envelopes stay ADVISORY (a ledger row, no reject). v2 envelopes —
    the action-tuple protocol — REQUIRE the block: a missing/malformed
    `read_targets` without a `none (reasoning: ...)` opt-out is a REJECT.
    Any loader trouble stays fail-open: observability never breaks a
    dispatch.
    """
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws:
        return None
    try:
        lib = load_hooks_lib()
        status, errors = lib.read_targets_status(
            lib.parse_dispatch_json(prompt)[3], ws)
        if status == 'not_dispatch':
            return None
        version = lib.dispatch_protocol_version(prompt)
        enforced = version is not None and version >= 2
        try:
            import kunglao_log
            kunglao_log.emit(
                Path(ws), 'hook:worker_budget',
                'read_targets_gate' if enforced else 'read_targets_advisory',
                claim=cid,
                detail=json.dumps({'status': status,
                                   'errors': errors[:3],
                                   'version': version},
                                  ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001 — logging never gates
            warn('read_targets_gate', f'{type(exc).__name__}: {exc}')
        if enforced and status in ('missing', 'malformed'):
            detail = '; '.join(errors[:3]) or 'read_targets is missing'
            return _reject(
                'readtargets',
                f'v2 dispatch envelope lacks a valid `read_targets` block '
                f'({status}): {detail}', paths, claim=cid)
    except Exception as exc:  # noqa: BLE001 — never crash the hook
        warn('read_targets_gate', f'{type(exc).__name__}: {exc}')
    return None


def _gate_battery(checks: list, paths: dict, payload: dict,
                  prompt: str, cid) -> int | None:
    """Run the assembled gate battery: the registration prerequisite
    (a broken/uncovered registry REFUSES the dispatch — fail-closed),
    the per-check rejection loop, the facts-snapshot hard marker
    (anti state-loss spoof) and the best-first priority audit
    (deviation-reasoning anti-spoof). Returns the reject rc when a gate
    fires, None when the dispatch survives."""
    # issue 805: registration is a LAUNCH PREREQUISITE — the battery may
    # not run one check that is not registered (hooks/battery.yaml, with
    # its telemetry word + liveness fingerprint). A broken/uncovered
    # registry REFUSES the dispatch (fail-closed: the gate battery's
    # native direction — silently ungating would be the B4 posture).
    try:
        import battery_registry
        _unregistered = battery_registry.launch_gate(
            {n for n, _ in checks} | {'snapshot', 'priority',
                                      'methodfamily'})
        if _unregistered:
            return _reject('batteryreg', _unregistered, paths, claim=cid)
    except Exception as _exc:  # noqa: BLE001 — a registry-module trouble
        # must not silently ungate either: refuse with the reason.
        return _reject('batteryreg',
                       f'hook battery registry unreadable: '
                       f'{type(_exc).__name__}: {_exc}', paths, claim=cid)
    for name, (ok, msg) in checks:
        if not ok:
            return _reject(name, msg, paths, claim=cid)
    # §1c v1.9.24 — facts-snapshot marker HARD-REQUIRED (anti state-loss spoof).
    # The orchestrator claims it "ls facts/ before dispatch" (§1c) — make it
    # verifiable: the dispatch prompt must carry `facts-snapshot:` (e.g.
    # "facts-snapshot: 9 facts at <ts>") or the dispatch is REJECTED.
    desc = payload.get('tool_input', {}).get('prompt', '')
    if 'facts-snapshot:' not in desc:
        return _reject('snapshot',
                       'dispatch prompt lacks `facts-snapshot:` marker '
                       '(S1c v1.9.24 - checkpoint state before dispatch).', paths,
                       claim=cid)
    # best-first priority audit — v1.9.24: DEVIATION REASONING IS HARD-REQUIRED.
    # check_priority returns (ok, msg, deviated). If the dispatch deviates from
    # the ranked #1 claim, the prompt MUST carry an explicit `reasoning:` field —
    # otherwise the dispatch is REJECTED (prevents "pretend-priority" spoofing:
    # dispatching a different claim without recording why).
    _pok, pmsg, deviated = check_priority(paths.get('register'), paths.get('deps'), cid, paths.get('workspace'))
    if deviated:
        desc = payload.get('tool_input', {}).get('prompt', '')
        if 'agent-reasoning:' not in prompt:
            return _reject('devreason',
                           'dispatch deviates from priority #1 but has no '
                           '`agent-reasoning:` field (v1.9.24 anti-spoof). '
                           f'PRIORITY: {pmsg}', paths, claim=cid)
        print(f'PRIORITY (deviated w/ reasoning): {pmsg}', file=sys.stderr)
    elif pmsg:
        print(f'PRIORITY: {pmsg}', file=sys.stderr)
    return None


def pre_check(payload: dict, paths: dict) -> int:
    desc = payload.get('tool_input', {}).get('description', '')
    prompt = payload.get('tool_input', {}).get('prompt', '')
    agent_name = payload.get('tool_input', {}).get('name') or ''
    # #237 H1: the #461 corroboration row's agent identity is resolved by
    # the shared resolver (all payload shapes), NOT by the legacy name-only
    # read above — that split left subagent_type-shaped dispatches with
    # `agent=?` in the row, so D3's marker check never corroborated them
    # and the deadlock survived the pass-through for that shape. The gate
    # inputs (worker_id) keep the legacy value: the contract is unchanged
    # by this card.
    row_agent = _resolve_dispatch_agent(payload, prompt) or agent_name or '?'
    verifier_remediation = False  # set after the dispatch parse (needs cid)
    # #862: the dispatch shape belongs to the contract channel (prompt,
    # protocol v1 JSON envelope; v1-first per #861 single-source). The
    # description channel is deprecated replay-only — a shape found there
    # is exactly the B4 silent-dead-gates posture -> fail-closed.
    tier, tools, cid = parse_dispatch(prompt)
    if (tier, tools, cid) == (0, [], None):
        _d_tier, _d_tools, d_cid = parse_dispatch(desc)
        if d_cid:
            return _reject('devchannel',
                           'dispatch shape found in the deprecated '
                           'description channel - protocol v1 requires the '
                           'kunglao_dispatch JSON envelope in the prompt '
                           '(B4/#862).', paths, claim=d_cid)
    # #237 D2: verifier pass-through — a kunglao-redteam / verdict-scorer
    # dispatch for a PROVEN claim IS the flagged UNVERIFIED_EVIDENCE set's
    # remediation; this hook's own drift gate must allow it too (the
    # dispatch_gate face alone left the honest path blocked here, and the
    # #461 corroboration row could never be written through a rejected
    # dispatch).
    verifier_remediation = _is_verifier_remediation_dispatch(
        paths.get('workspace'), cid, payload, prompt)
    verifier_role = _is_verifier_role_dispatch(payload, prompt)
    # #690: the v2 action tuple — branch_budget ({wall_s, retries}, the
    # branch ACT budget) normalized through the ONE consumer face
    # (envelope_v2_defaults). #804 de-compat: the v1-envelope back-fill
    # support is retired — the schema defaults still apply (the budget
    # dims treat absence as unconstrained, never as zero), but a parsed
    # envelope MISSING any v2 action field is a LOUD emitter defect (one
    # rate-limited warn naming the gaps), never a silently served shape.
    _budget = {}
    try:
        _pm = load_hooks_lib().parse_dispatch_json(prompt)
        if isinstance(_pm, tuple) and len(_pm) == 4:
            _meta = _pm[3] or {}
            _missing = [f for f in ('action_type', 'context_recipe',
                                    'verification_mode', 'control')
                        if not str(_meta.get(f) or '').strip()]
            if _missing:
                warn('gate_error:envelope_v1_shape',
                     f"dispatch envelope lacks the v2 action field(s) "
                     f"{_missing} — the v1 back-fill support retired "
                     f"(#804): the emitter must declare the action tuple")
            _budget = (load_hooks_lib().envelope_v2_defaults(_meta)
                       .get('branch_budget') or {})
    except Exception:  # noqa: BLE001 - budget parse is advisory, fail-open
        _budget = {}
    checks = [
        # F2/K5: role-aware breaker — verifier-class dispatches
        # (redteam/settler/verdict-scorer) are exempt (same skip shape as
        # the verifier-remediation tiercons/drift exemptions below);
        # producer/worker dispatches stay fully covered.
        ('costbreaker', (True, '') if verifier_role
         else check_cost_breaker(paths)),
        # #690: the settle->update->decide sync barrier (the grain bound).
        ('stepsettled', check_step_settled(paths)),
        ('workers', check_workers_lt_3(paths)),
        # issue #427: the #604 silent-failure circuit breaker graduates
        # from latent (built, never called by any enforcement path) to
        # live battery enforcement — a dispatch whose (worker_id, claim_id)
        # retry counter has hit MAX_RETRIES=3 is REJECTED with the
        # escalation message (failure-analysis artifact REQUIRED). Worker-
        # health slot, right after workers-lt-3. Worker identity = payload
        # tool_input.name (agent_name) — the SAME identity the approval
        # point registers via register_worker; an absent name stays the
        # gate's own documented FAIL_OPEN skip (no fabricated id). The
        # check's internal FAIL_OPEN-on-scan semantics (missing counter
        # file / unreadable workspace) are unchanged by this wiring.
        ('max_retries', check_max_retries(paths.get('workspace'),
                                          agent_name, cid)),
        ('cap', check_promotion_attempts(paths['register'], cid)),
        # #690: the branch act budget — the claim's independent
        # dispatch_count vs the envelope's branch_budget.retries (NOT
        # promotion_attempts: the dispatch counter the issue measured
        # pinned at 0 across 7 live dispatches).
        ('branchbudget', check_branch_budget(paths, cid, _budget)),
        ('tools', check_tools_allowed(tools, paths['task_spec'])),
        ('hostchan', check_host_forbidden_tools(tools)),
        ('deadline', check_deadline(paths['state'])),
        # P6 guards: tier envelopes — every ACTIVE worker audited against
        # its own tier's wall/call/spend caps; an over-envelope worker REJECTS
        # with its one envelope_timeout terminal row (actual spend/calls)
        # until settled (the P2 triage feeds from it).
        ('envelope', check_tier_envelope(paths, tier)),
        # #680: tier consistency BEFORE the tier ladder gate — on the C-007
        # shape (declared tier=2, eta=0) both would reject; this one carries
        # the ACTIONABLE message (the correct tier = action_tier), while the
        # ladder gate only states the invariant. #680 D2 mirror: skipped for
        # verifier-remediation dispatches — a redteam/verdict-scorer tier is
        # not the claim's evidence-ladder step, and gating it would
        # re-create the blocked-remediation deadlock class the D2
        # pass-through exists to prevent.
        ('tiercons', (True, '') if verifier_remediation
         else check_tier_consistency(paths['register'], cid, tier, prompt)),
        ('tier', check_tier_gate(paths['register'], tier)),
        ('selfcap', check_no_self_cap(desc, paths['task_spec'])),
        # v1.9.28: heartbeat MUST be alive before any dispatch — mechanical
        # gate closes the recurring 'dispatch without monitoring' failure.
        ('heartbeat', check_heartbeat_alive(paths['state'])),
        # v1.9.29: plan drift + convergence health wired in as mechanical
        # gates (historical research-tree r3, R1/R3). FAIL_OPEN inside the checks.
        # #237 D2: skipped for verifier-remediation dispatches (verifier +
        # PROVEN claim) — this gate must not reject the remediation it
        # exists to demand.
        ('drift', (True, '') if verifier_remediation
         else check_plan_drift(paths)),
        # The dispatch context rides along so the STALLED rc=1 and
        # SPINNING rc=2 faces can admit the gate's own prescribed remedy
        # (mirror of the verifier-remediation skip of the drift gate
        # above — same dispatch, both faces must agree). The exemption is
        # INSIDE the rc=1 / rc=2 faces: the crash face is untouched, and
        # every other gate below still applies to a remedy dispatch.
        ('health', check_convergence_health(paths, cid, payload, prompt)),
        # v1.9.39 (#475): env-state freshness gate — a dispatch whose tier/
        # tools need a drifted environment capability is REJECTED; missing/
        # stale-beyond-2xTTL state follows the FAIL_OPEN/self-heal split
        # (see check_env_fresh). Pure file read (<5ms), no subprocess.
        ('envfresh', check_env_fresh(paths, tier, tools)),
        # #340 scope B: premise-probe reconciliation — an env premise that
        # contradicts a liveness PASS in env-state is marked SUSPECT + a
        # one-shot re-probe is scheduled + env_premise_contradiction is
        # emitted; the dispatch is NOT blocked on the stale premise (the
        # probe wins). Fail-open always (see check_env_premise).
        ('envpremise', check_env_premise(paths, tier, tools)),
        # v1.9.29 (#38): stuck-worker backtrack gate — closes the
        # built-but-not-wired gap (backtrack_gate.py existed but was never
        # called from pre_check). FAIL_OPEN; rc 1/2 -> REJECT.
        ('backtrack', check_backtrack_gate(paths)),
        # v1.9.40 (#256): zero-output circuit — the A4 thrash breaker
        # graduates from shadow to the production battery (the canary
        # graduation its own module promised). A tripped fingerprint (>=
        # ZERO_OUTPUT_N same-family actions, no belief change) REJECTs a
        # dispatch that would REPEAT that (claim, tool-family) — other
        # claims/families pass. The gate derives belief freshness ITSELF
        # (stale ledger = reset), so a moved workspace can never stay
        # blocked; missing/unreadable state FAILS OPEN. post_check feeds
        # the streaks it reads (see _record_zero_output_fingerprint).
        ('zerooutput', check_zero_output_circuit(paths.get('workspace'),
                                                 cid, tools)),
        # v1.9.31 (#239): plan-to-execute gate — CONTRACT v2 (owner ruling):
        # dispatch carries intent, not a plan. The FIRST dispatch of a claim
        # passes without any pre-existing plan (planning is the worker's
        # first act of execution); a RE-dispatch beyond the planning round
        # requires the plan reference — the worker-authored plan on disk
        # (content + #57 gate 3 provenance) or the claim's plan path in the
        # dispatch prompt (re-dispatch continuity).
        ('plan', check_worker_plan(paths, cid, prompt)),
        # #241: claim granularity — plan-size / domain-span at the SAME
        # plan-check point (NOT first dispatch: post-#239 the worker has
        # authored no plan yet, so the gate arms on the approval-point log
        # plus the execution evidence, exactly like the plan gate, and
        # fires from the NEXT dispatch on).
        # A monolithic plan REJECTS with the mechanical split directive
        # (mint_split_claims fan-out, issue 234 operator at creation time).
        ('granularity', check_claim_granularity(paths, cid, prompt)),
        # v1.9.32 (#294): tool-first gate — a dispatch whose text matches a
        # registered tools/_INDEX.yaml keyword must cite it (`tool-catalog:`)
        # or explicitly opt out with reasoning. Closes the Swiss-army-test gap
        # where a passing plan gate still let a worker hand-roll a script
        # instead of trying crypto-tool.py for a crypto-decode task.
        ('toolfirst', check_tool_first(paths, desc, prompt)),
        # issue #243: the tool-search BEAT at the SAME plan-check point — a
        # plan proposing to WRITE a new script must cite the --find result it
        # compared against (`tool-search: <keywords> -> <hit|none>`); the
        # standing make-vs-reuse value comparison the wbtest loop skipped.
        ('toolsearch', check_tool_search_citation(paths, cid, prompt)),
        # issue #243 WARN floor: a >50-line workspace script whose capability
        # words match an available CLI/toolbox name ("readelf exists") —
        # WARN, never REJECT; the same standing pass carries `promotion:`
        # notes into the lesson/settlement channel (ladder completion).
        ('handroll', check_handroll_floor(paths, cid, prompt)),
        # issue #341: rotation-experiment gate — a dispatch on a claim the
        # rotation induction has flagged (runtime_value_rotation fired,
        # runs/.rotation-induction.json) REQUIRES the experiment-template
        # marker `rotation-experiment:`; a re-hook-only retry is REJECTED
        # with guidance pointing at the characterization reference card.
        ('rotation', check_rotation_experiment(paths, cid, prompt)),
    ]
    rc = _gate_battery(checks, paths, payload, prompt, cid)
    if rc is not None:
        return rc
    # read_targets (coordinates-first dispatch): version-scoped — v1 logs
    # only, v2 REJECTs a missing/malformed block. Placed BEFORE the
    # method-family audit because that audit writes sampler/quarantine
    # rows: a dispatch rejected for coordinates must not be counted there
    # (a fixed retry would duplicate the rows).
    _rt_rc = _read_targets_gate(paths, prompt, cid)
    if _rt_rc is not None:
        return _rt_rc
    # #800 R2: the ONE dispatch id — minted at the approval point, it
    # lands on the dispatch ledger (begin_dispatch), foreign-keys the
    # q-cell pending row, and survives to settlement attribution
    # (production 2026-10-21/22: rows were claim-alias keyed, the key
    # NULL on 100% of settlement rows). Minted BEFORE the family gate so
    # the pending chain decision's one-shot consumption (consumed_by)
    # carries the same id. Fail-open telemetry.
    _did800 = None
    try:
        from _path_hygiene import ensure_scripts_path as _esp8
        _esp8()
        import claims_store as _cstore8
        _did800 = _cstore8.mint_dispatch_id()
    except Exception as exc:  # noqa: BLE001 — telemetry face, never the verdict
        print(f'[kunglao-agent] dispatch-id mint WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)
    # #432 method-family vocabulary gate — the single validation
    # chokepoint (see _method_family_gate). Placed as the LAST validation
    # leg before the ALLOW-tail side effects: dispatches REJECTED by any
    # battery gate keep their pre-#432 faces byte-identical.
    mf_rc, mf_value, mf_view = _method_family_gate(
        paths, prompt, cid, row_agent, tier, tools,
        dispatch_id=_did800, verifier_role=verifier_role)
    if mf_rc is not None:
        return mf_rc
    # issue 805: the battery's LIVENESS EVIDENCE — a full pass lands ONE
    # durable row (gate=worker_battery, msg=check names) so the per-check
    # fingerprints in devkit/liveness_fingerprints.json can distinguish
    # 'battery ran' from 'battery absent' (absence of evidence = FAIL;
    # rejects carry their own #683 rows). Fail-open: evidence never
    # flips the ALLOW verdict.
    try:
        import gate_telemetry as _gt805
        _gt805.append_row(
            paths.get('workspace'), 'worker_battery', 0,
            msg=','.join(sorted(n for n, _ in checks) +
                        ['methodfamily', 'priority', 'snapshot']))
    except Exception as _exc:  # noqa: BLE001 — evidence never gates
        warn('battery_pass_row', f'{type(_exc).__name__}: {_exc}')
    worker_id = agent_name or f'w{int(time.time())}'
    # #880: the toolfirst PASS face fires here (approval point) with the
    # (keyword->tool) attribution payload, and a MATCHED evaluation persists
    # the claim attributes (operation: / operation_tool:). Gates that reject
    # above keep the dispatch lifecycle-silent (#754); the toolfirst gate's
    # own REJECT face already emitted from check_tool_first.
    # NOTE: use the ORIGINAL description channel — the local `desc` was
    # reassigned to the prompt by the facts-snapshot check above.
    toolfirst_pass_record(paths, cid,
                          payload.get('tool_input', {}).get('description', ''),
                          prompt)
    # issue #243: every cited tool-search --find result in the worker's plan
    # is ONE toolfirst_search provenance row (keywords + result) — the
    # make-vs-reuse value comparison lands in the ledger, not just in prose.
    record_tool_search_citations(paths, cid, prompt)
    # #461: a PASSING dispatch is a lifecycle event — renew TTL / complete
    # the activation set / flip phase to DISPATCH / log the dispatch event
    # (fail-open inside; rejected dispatches above never reach this line).
    # #237 H1: the row carries the shared-resolver identity (row_agent), so
    # a subagent_type-shaped verifier dispatch lands `agent=kunglao-redteam`
    # — the marker plan_drift_detector's D3 corroboration matches.
    # #800 R2: the ONE dispatch id — minted at the approval point, it
    # lands on the dispatch ledger (begin_dispatch), foreign-keys the
    # q-cell pending row, and survives to settlement attribution
    # (production 2026-10-21/22: rows were claim-alias keyed, the key
    # NULL on 100% of settlement rows). Fail-open telemetry.
    deferred_observation = _accept_dispatch_input(
        payload, paths, claim=cid, agent=row_agent, dispatch_id=_did800,
        tier=tier, tools=tools, view=mf_view, family=mf_value, verifier_role=verifier_role)
    _dispatch_lifecycle(paths, tier, tools, cid, row_agent, prompt=prompt,
                        method_family=mf_value, dispatch_id=_did800,
                        sampler_view=mf_view, record_observation=not deferred_observation)
    # #800: the approval-point side effects are ONE claims_store
    # transaction — intent journal first, then the steps (anchor nonce,
    # launch stash, ONE atomic register rewrite carrying the #624 flip +
    # the #680 eta raise + the #690 dispatch_count accrual). A later
    # REJECT in the gate chain unwinds through the journal
    # (dispatch_gate -> claims_store.abort_dispatch); a crash between
    # steps is recovered on the next store open — no partial state, no
    # fail-open saga. Fail-open here: the dispatch verdict is already
    # decided at this line.
    _claims_dispatch_txn(paths, cid=cid, prompt=prompt, agent=row_agent or agent_name,
                         tier=tier, method_family=mf_value, budget=_budget,
                         actor=row_agent or worker_id, dispatch_id=_did800)
    register_dispatch_worker(paths, {
        'worker_id': worker_id, 'claim_id': cid or '', 'tier': tier,
        'dispatched_at': int(time.time()), 'tools': tools}, _did800, mf_value)
    # The release tail's dispatch-face span - ONE start row per
    # released face, keyed on the ONE dispatch ledger id (the id the
    # claims txn just wrote into the launch stash; a txn that did not
    # land leaves no phantom row). The closure pair lands at
    # round_closure. CAGE_FACE: a span failure never disturbs the
    # released dispatch.
    try:
        from rlvr import face_spans as _fs1005
        _fs1005.span_start(paths.get('workspace'), dispatch_id=_did800,
                           claim=cid, agent=row_agent)
    except Exception as exc:  # noqa: BLE001 — telemetry, never the verdict
        warn('face_span.dispatch_start', f'{type(exc).__name__}: {exc}')
    return 0


def _claims_dispatch_txn(paths: dict, *, cid: str | None, prompt: str,
                         agent: str, tier: int, method_family: str | None,
                         budget: dict, actor: str,
                         dispatch_id: str | None = None) -> None:
    """#800: the approval-point dispatch transaction through the ONE
    semantic owner (scripts/claims_store.py). begin (intent journal) ->
    commit (anchor nonce + launch stash + ONE register rewrite: status
    flip, eta raise, dispatch_count accrual). Fail-open with a stderr
    WARN — never flips an already-approved dispatch verdict; a journalled
    intent that never commits is recovered (rolled back) on the next
    store open."""
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws or not cid:
        return
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        import claims_store as _cstore
        _cstore.begin_dispatch(ws, cid, actor=actor, tier=tier, prompt=prompt,
                               agent=agent or _resolve_dispatch_agent({}, prompt),
                               method_family=method_family, branch_budget=budget or None,
                               dispatch_id=dispatch_id)
        _cstore.commit_dispatch(ws, cid)
    except Exception as exc:  # noqa: BLE001 — fail-open (verdict decided)
        print(f'[kunglao-agent] claims-txn WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)


def _apply_tool_error_policy(paths: dict, tool_result: str) -> None:
    """#475: count per-tool consecutive failures in the worker transcript
    result and apply the hysteresis policy (single source: tool_error_policy).

    Detection: an `mcp__<name>__<op> ...: Error: ...` line = one failing
    invocation of that tool; a line naming the tool without an Error marker =
    success (streak reset). State persists in runs/tool-errors.json. WARN →
    stderr advisory; disable_escalate → stderr escalation + the env-state
    entry for the tool's capability is marked failed (repair-ladder input).
    All IO failures fail open (policy must not break post_check).
    """
    if _tep is None:
        return
    ws = paths.get('workspace')
    if not ws:
        return
    runs = Path(ws) / 'runs'
    state_path = runs / 'tool-errors.json'
    try:
        state = json.loads(state_path.read_text(encoding='utf-8')) \
            if state_path.exists() else {}
    except (OSError, json.JSONDecodeError):
        state = {}
    events = []
    for line in tool_result.splitlines():
        low = line.strip()
        m = re.match(r'((?:mcp__)?[a-z0-9_\-]+)', low)
        if not m:
            continue
        tool = m.group(1)
        # only actual tool invocations count — an mcp__ name or a KNOWN_TOOLS
        # entry; a generic word starting an error line must not build a
        # phantom streak ("attempt 3: Error: ..." ≠ tool 'attempt').
        if not (tool.startswith('mcp__') or tool in KNOWN_TOOLS):
            continue
        events.append((tool, 'error' in low.lower() and ':' in low))
    for tool, failed in events:
        rec = state.get(tool) or {'consecutive_failures': 0}
        rec['consecutive_failures'] = 0 if not failed else rec['consecutive_failures'] + 1
        state[tool] = rec
        if not failed:
            continue
        r = _tep.evaluate_streak(rec['consecutive_failures'], tool=tool)
        if r['action'] == 'warn':
            warn("tool_error", f'tool-error WARN: {r["message"]} — switch '
                                f'approach or repair the environment')
        elif r['action'] == 'disable_escalate':
            print(f'[kunglao-agent] tool-error DISABLE: {r["message"]} '
                  f'({r.get("blocker_note", "")})', file=sys.stderr)
            _mark_env_capability_failed(runs, tool)
    try:
        runs.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    except OSError as exc:
        warn("_apply_tool_error_policy", f"{type(exc).__name__}: {exc}")


def _mark_env_capability_failed(runs: Path, tool: str) -> None:
    """disable_escalate side effect: flip the env-state entry for the tool's
    capability to fail, so check_env_fresh + env_drift_watch + env_repair_l1
    all see the drift through the single env-state source."""
    env_path = runs / 'env-state.json'
    # tool name → env capability (same vocabulary as check_env_fresh /
    # env_state_probe): decompiler MCPs hit mcp_bridge, VM-channel tools hit
    # vm_reachable, anything else records under the tool itself so the
    # disable is at least visible in env-state.
    if tool.startswith(('mcp__ghidra', 'mcp__ida')):
        cap = 'mcp_bridge'
    elif tool in VM_TOOLS or tool.startswith('mcp__x64dbg'):
        cap = 'vm_reachable'
    else:
        cap = f'tool:{tool}'
    try:
        data = json.loads(env_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return  # no env-state: the tick will write one; nothing to flip
    import datetime as _dt
    entry = data.setdefault('per_capability', {}).setdefault(cap, {})
    entry.update({
        'status': 'fail',
        'last_probe_ts': _dt.datetime.now(_dt.timezone.utc).isoformat(
            timespec='seconds').replace('+00:00', 'Z'),
        'detail': f'tool {tool} disabled after consecutive errors (hysteresis)',
    })
    try:
        env_path.write_text(json.dumps(data, indent=2), encoding='utf-8')
    except OSError as exc:
        warn("_mark_env_capability_failed", f"{type(exc).__name__}: {exc}")


def _emit_tool_calls(paths: dict, payload: dict, tool_result: str) -> None:
    """#880 RC1: `tool_call` gets a REAL emitter — the Agent PostToolUse face.

    Claim-granularity v1 (explicitly allowed by the card): the subagent's
    transcript arrives only at completion, so per-tool timing is not
    observable — one tool_call row per actually-invoked tool (scan_actual_tools
    over the result), carrying claim / tool / trace_id. duration_ms stays null
    here (fabricating per-tool durations would lie; the claim duration belongs
    to the claim_settled settlement row). Fail-open: the worker entry is gone
    or the log write fails -> no rows, never a crash.
    """
    ws = paths.get('workspace')
    if not ws:
        return
    worker_id = payload.get('tool_input', {}).get('name') or ''
    try:
        entry = next((w for w in read_active_workers(paths['state'])
                      if w.get('worker_id') == worker_id), None)
    except Exception:  # noqa: BLE001 — liveness IO is best-effort
        entry = None
    if not entry or not entry.get('claim_id'):
        return
    tools = scan_actual_tools(tool_result)
    if not tools or _klog is None:
        return
    cid = entry['claim_id']
    trace_id = _declared_trace_id(payload.get('tool_input', {}).get('prompt', ''))
    try:
        for tool in tools:
            _klog.emit(Path(ws), 'hook:worker_budget', 'tool_call', claim=cid,
                       tool=tool, trace_id=trace_id,
                       detail='claim-granularity v1 (#880): tool observed in '
                              'the completed worker transcript')
    except Exception as exc:  # noqa: BLE001 — logging never breaks post_check
        print(f'[kunglao-agent] tool_call emit WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)


def _scan_invoked_tools(transcript: str) -> list[str]:
    """#256 review round 2: actually-invoked-only scan for the thrash
    recorder. Same vocabulary as scan_actual_tools (mcp__ names + the
    KNOWN_TOOLS set) but word-boundary anchored, so a tool name merely
    MENTIONED inside another word ("ripgrep" mentioning grep) does not
    count as an invocation against the fingerprint."""
    found: set[str] = set()
    for m in re.finditer(r'\bmcp__[a-z0-9_]+\b', transcript):
        found.add(m.group(0))
    for name in KNOWN_TOOLS:
        if re.search(rf'\b{re.escape(name)}\b', transcript):
            found.add(name)
    return sorted(found)


# ws -> last WARN reason (rate limit: one WARN per ws until the reason
# changes; a persistently wedged recorder must not print per completion)
_ZOF_WARN_LAST: dict[str, str] = {}


def _zof_warn(ws: str, reason: str) -> None:
    if _ZOF_WARN_LAST.get(ws) == reason:
        return
    _ZOF_WARN_LAST[ws] = reason
    print(f'[kunglao-agent] zero-output fingerprint recorder WARN '
          f'(fail-open): {reason}', file=sys.stderr)


def _record_zero_output_fingerprint(paths: dict, payload: dict,
                                    tool_result: str) -> None:
    """#256: the A4 thrash recorder gets its production trigger.

    post_check IS the "worker action completed" face: every tool the
    completed dispatched worker actually invoked is counted against its
    (tool-family, claim_id) fingerprint (claim-granularity v1 — the same
    discriminator and the same limits as _emit_tool_calls above: only
    workers with an [active_workers] entry carrying a claim_id record,
    so orchestrator-side Agent calls never touch the state).

    Visible fail-open (the #256 asymmetry): liveness first — a recorder
    fault NEVER breaks post_check (rc stays 0) — but the fault is not
    silently swallowed either: a crash AND a no-op recorder (record_action
    returning without a streak payload) both land a stderr WARN, rate-
    limited to once per ws+reason until the reason changes. A PARTIAL
    recording (some tools landed before a fault) says so — it never
    misreports a partial as a total failure. Enforcement is the SEPARATE
    zerooutput pre_check gate, which derives belief freshness itself.
    """
    ws = paths.get('workspace')
    if not ws:
        return
    worker_id = payload.get('tool_input', {}).get('name') or ''
    if not worker_id:
        return
    try:
        entry = next((w for w in read_active_workers(paths['state'])
                      if w.get('worker_id') == worker_id), None)
        if not entry or not entry.get('claim_id'):
            return  # not a dispatched worker completion — out of scope
        invoked = _scan_invoked_tools(tool_result)
        if not invoked:
            return
        import zero_output_fingerprint  # scripts/ on path (#671 authority)
        cid = entry['claim_id']
        landed: list[str] = []
        for tool in invoked:
            try:
                result = zero_output_fingerprint.record_action(
                    Path(ws), tool, cid)
            except Exception as exc:  # noqa: BLE001 - per-tool isolation
                _zof_warn(
                    ws, f'{type(exc).__name__}: {exc} (at tool={tool}); '
                    f'{len(landed)}/{len(invoked)} tools recorded, tools '
                    f'from {tool} on not counted this completion')
                return
            if not isinstance(result, dict) or 'streak' not in result:
                # A no-op recorder must not pass for a healthy one.
                _zof_warn(
                    ws, f'no-op recorder: record_action returned '
                    f'{type(result).__name__} without a streak payload '
                    f'(at tool={tool}); {len(landed)}/{len(invoked)} '
                    f'tools recorded, tools from {tool} on not counted '
                    f'this completion')
                return
            landed.append(tool)
    except Exception as exc:  # noqa: BLE001 - liveness first, fault visible
        _zof_warn(ws, f'{type(exc).__name__}: {exc}')


# Worker terminal statuses that mean the DISPATCH FAILED (#234). Subset of
# lib_kunglao.TERMINAL_WORKER_STATUSES minus done (delivered) — a done
# worker never accrues a strike.
DISPATCH_FAILURE_STATUSES = frozenset({"failed", "blocked", "error"})


def _worker_final_status(ws: str, worker_id: str, tool_result: str) -> str | None:
    """The finished worker's liveness token (#444 single parse point).

    Ground truth is runs/worker-status-<worker>.md (reconcile_workers reads
    the same file). Only when that file is missing/empty does the completed
    transcript serve, and even then ONLY its closing status line (F5): the
    last non-empty line must carry the protocol's `status:` line shape, and
    the token itself is parsed by the CANONICAL parser
    (lib_kunglao.parse_worker_status_tokens — #444 AC-1: no hand-rolled
    status-token regex outside the owner). Anything else yields None —
    absence of a strike, never a guessed one; quoted/echoed `status:`
    fragments elsewhere in the transcript (log excerpts, register quotes)
    can never burn a false strike.
    """
    lib = load_hooks_lib()
    p = Path(ws) / 'runs' / f'worker-status-{worker_id}.md'
    text = ''
    if p.exists():
        text = p.read_text(encoding='utf-8', errors='replace')
    if not text.strip():
        for line in reversed((tool_result or '').splitlines()):
            s = line.strip()
            if not s:
                continue
            if not s.lower().startswith('status:'):
                return None  # the transcript does not CLOSE with a status line
            tokens = lib.parse_worker_status_tokens(s)
            return tokens[-1] if tokens else None
    return lib.parse_worker_status(text)


def _record_dispatch_failure(paths: dict, worker_id: str,
                             tool_result: str, description: str = '') -> None:
    """#234: the dispatch-failure 3-strike face of the Agent PostToolUse sink.

    A finished worker whose terminal status is failed/blocked/error counts
    one promotion attempt against its claim
    (dead_letter.record_dispatch_failure — the live writer the family
    lacked); at 3 strikes the claim escalates to the charter must-ask lane
    (review F6 — the status flip stays an explicit dead_letter --mark
    decision). Fail-open by contract: a missing entry, an unreadable
    register, or a broken import must never break post_check — warnings go
    to stderr, the hook's own rc is untouched. The entry-missing starvation
    path WARNS when a claim dispatch was actually expected (the dispatch
    prompt carries a claim id) and stays silent for non-claim Agent calls
    (F5): a systematic miss must be audible, an unrelated verifier
    completion must not spam.
    """
    ws = paths.get('workspace')
    if not ws or not worker_id:
        return
    try:
        try:
            entry = next((w for w in read_active_workers(paths['state'])
                          if w.get('worker_id') == worker_id), None)
        except Exception:  # noqa: BLE001 — liveness IO is best-effort
            entry = None
        claim_id = (entry or {}).get('claim_id') or ''
        if not claim_id:
            try:
                _tier, _tools, expected = parse_dispatch(description or '')
            except Exception:  # noqa: BLE001 — unparseable prompt: not a claim dispatch
                expected = None
            if expected:
                warn("dispatch_failure",
                     f'#234 dispatch-failure WARN: claim '
                     f'{expected} was dispatched but worker {worker_id} has '
                     f'no [active_workers] entry — strike not recorded '
                     f'(reconcile runs/.kunglao-state)')
            return
        final = _worker_final_status(ws, worker_id, tool_result)
        if final not in DISPATCH_FAILURE_STATUSES:
            return
        from _path_hygiene import scripts_on_path
        with scripts_on_path():  # #671 scoped membership (worker_pulse face)
            import dead_letter as _dl
        r = _dl.record_dispatch_failure(Path(ws), claim_id)
        if r.get('incremented'):
            if int(r.get('attempts') or 0) >= _dl.DLQ_ATTEMPTS:
                escalation = r.get('must_ask') or {}
                if escalation.get('escalated'):
                    print(f'[kunglao-agent] MUST-ASK: {claim_id} hit '
                          f'{r["attempts"]} failed dispatches — charter '
                          f'exhaustion row '
                          f'(blockers/must-ask-{claim_id}.md, status '
                          f'untouched); DEAD stays an explicit '
                          f'dead_letter --mark decision', file=sys.stderr)
                else:
                    # review r2 LOW: the artifact write can fail — the
                    # strike counted, but the escalation surface did not
                    # land; say so instead of pointing at a missing file.
                    warn("must_ask_escalation",
                         f'#234 must-ask escalation WARN '
                         f'on {claim_id}: '
                         f'{escalation.get("reason")}')
            else:
                print(f'[kunglao-agent] #234: dispatch failure recorded on '
                      f'{claim_id} (promotion_attempts={r["attempts"]})',
                      file=sys.stderr)
        else:
            print(f'[kunglao-agent] #234 dispatch failure not recorded: '
                  f'{r.get("reason")}', file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — fail-open, never break the hook
        print(f'[kunglao-agent] #234 dispatch-failure WARN (fail-open): '
              f'{type(exc).__name__}: {exc}', file=sys.stderr)


def _bind_dispatch_agent(paths: dict, payload: dict) -> None:
    """Bind the Agent tool's host-assigned ``agentId`` (PostToolUse
    response) onto the pending launch stash so the SubagentStop face can
    match a stop to its launch. Fail-open: a missing response, an
    unreadable prompt, or a stash write problem leaves the stash as-is
    (the round-closure identity gate fails open when no identity is
    carried)."""
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws:
        return
    response = payload.get('tool_response')
    agent_id = ''
    if isinstance(response, dict):
        agent_id = str(response.get('agentId')
                       or response.get('agent_id') or '').strip()
    if not agent_id:
        m = re.search(r"agentId[\"']?\s*[:=]\s*[\"']?([A-Za-z0-9_-]+)",
                      str(response or ""))
        if m:
            agent_id = m.group(1)
    prompt = payload.get('tool_input', {}).get('prompt', '')
    if not agent_id or _is_verifier_role_dispatch(payload, prompt):
        return
    try:
        _tier, _tools, claim_id = parse_dispatch(prompt)
    except Exception:  # noqa: BLE001 — unparseable prompt: no bind
        claim_id = None
    if not claim_id:
        worker_id = payload.get('tool_input', {}).get('name') or ''
        try:
            entry = next((w for w in read_active_workers(paths['state'])
                          if w.get('worker_id') == worker_id), None)
        except Exception:  # noqa: BLE001 — liveness IO is best-effort
            entry = None
        claim_id = (entry or {}).get('claim_id') or ''
    if not claim_id:
        return
    try:
        from _path_hygiene import ensure_scripts_path as _esp_bind
        _esp_bind()
        from rlvr import launch_stash as _ir
        _ir.record_agent_id(ws, claim_id, agent_id)
    except Exception as exc:  # noqa: BLE001 — telemetry, never post_check
        warn('dispatch_agent_bind', f'{type(exc).__name__}: {exc}')


def post_check(payload: dict, paths: dict) -> int:
    if paths.get("workspace") and payload.get("tool_name") == "Agent":
        try:
            from rlvr import deliverable_checker

            deliverable_checker.capture(paths["workspace"], payload)
        except (OSError, ValueError, RuntimeError) as exc:
            warn("deliverable_checker", f"{type(exc).__name__}: {exc}")
        _bind_dispatch_agent(paths, payload)
    _record_executed_method(payload, paths)
    worker_id = payload.get('tool_input', {}).get('name') or ''
    tool_result = str(payload.get('tool_result', ''))
    # #880: BEFORE remove_worker — the [active_workers] entry carries the
    # claim_id the tool_call rows attribute to.
    _emit_tool_calls(paths, payload, tool_result)
    # #256: same discriminator, same granularity — count the completed
    # worker's actual tools against their (tool, claim) fingerprints so
    # repeated no-progress actions trip the zero-output circuit (enforced
    # by the zerooutput pre_check gate on the NEXT dispatch).
    _record_zero_output_fingerprint(paths, payload, tool_result)
    # #234: same window — the dispatch-failure 3-strike face (fail-open).
    _record_dispatch_failure(
        paths, worker_id, tool_result,
        description=payload.get('tool_input', {}).get('description') or '')
    if worker_id:
        _cancel_registration_timer(paths, remove_worker(paths['state'], worker_id))
    scan_actual_tools(tool_result)  # post-hoc audit (informational)
    # #475: same-tool consecutive-error hysteresis — the #309 policy's first
    # mechanical consumer (warn at 3, disable+escalate at 5, success resets).
    _apply_tool_error_policy(paths, tool_result)
    # ---- v1.9.29 claim-status guard: block worker self-promotion ----
    # A worker must NOT flip a claim to terminal status (PROVEN / NEGATIVE /
    # REFUTED / DEFERRED) — only the orchestrator promotes after the
    # kunglao-redteam adversarial pass. Detect here by checking the dispatched
    # claim's status: if a worker completed and the register shows its claim
    # in a terminal status without a redteam record, that is a self-promotion.
    reg = paths['register']
    agent_name = payload.get('tool_input', {}).get('name') or ''
    if agent_name and reg.exists():
        ok, reason = check_claim_status_change(reg, agent_name)
        if not ok:
            # Log only — the write already happened; the orchestrator's
            # convergence loop treats terminal-without-redteam as STAMP.
            print(f'[kunglao-agent] {reason}', file=sys.stderr)
        # F-B3 (#532): the PROVEN backstop stops being dead code. Unlike
        # check_claim_status_change (log-only, orchestrator-exempt), this
        # gate applies to ALL actors: a newly-PROVEN claim needs BLIND
        # sign-off, period. It is the LAST line of defense behind
        # write_guard — an agent that edits claim-register.yaml through a
        # path the PreToolUse matcher never saw still lands here on the
        # PostToolUse face. The before-snapshot comes from the payload's
        # register_before (populated by the write-guard shadow pipeline /
        # the orchestrator's own pre-dispatch record) or, absent that, the
        # LAST recorded statuses — before=None is the gate's no-op branch,
        # not its happy path, so a real before is always preferred.
        before = payload.get('register_before')
        if before is None:
            before = _register_before_from_state(paths)
        facts_dir = Path(paths.get('workspace') or reg.parent) / 'facts'
        proven_ok, proven_reason = compare_register_change_proven_gate(
            reg, before, agent_name, facts_dir)
        if not proven_ok:
            print(proven_reason, file=sys.stderr)
            _emit_gate_event(paths, 'write_blocked',
                             detail=proven_reason, exit=2)
            return 2
    return 0


def _register_before_from_state(paths: dict) -> dict[str, str] | None:
    """F-B3 (#532) before-snapshot fallback: the LAST record of each claim's
    status that is not the register's CURRENT content — i.e. what a prior
    pre_check/post_check snapshot stashed in runs/.register-snapshot.json.

    Returns None when no prior snapshot exists (the gate's no-before branch:
    the promotion comparison cannot run without a baseline; write_guard's
    shadow pipeline supplies the real one on the write face)."""
    ws = paths.get('workspace')
    if not ws:
        return None
    snap = Path(ws) / 'runs' / '.register-snapshot.json'
    if not snap.exists():
        return None
    try:
        return json.loads(snap.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None


def _emit_gate_event(paths: dict, action: str, *, detail: str, exit: int) -> None:
    """#532 item 5: gate refusals in this hook are observable too.

    Never raises — logging must never break enforcement (kunglao_log.emit
    itself degrades to a stderr warning on write failure)."""
    ws = paths.get('workspace')
    if not ws:
        return
    try:
        import kunglao_log
        kunglao_log.emit(Path(ws), actor='hook', action=action,
                         exit=exit, detail=str(detail)[:2000])
    except Exception as exc:  # noqa: BLE001 - logging never breaks enforcement
        warn("_emit_gate_event", f"{type(exc).__name__}: {exc}")


def _resolve_paths(payload: dict) -> dict:
    ws = Path(payload.get('cwd') or payload.get('workspace') or '.')
    candidates = [ws / 'malware-analysis-workspace', ws]
    for base in candidates:
        if (base / 'analysis_state.txt').exists():
            return {
                'workspace': str(base),
                'state': base / 'analysis_state.txt',
                'register': base / 'claim-register.yaml',
                'deps': base / 'claim_deps.yaml',
                'task_spec': base / 'task_spec.yaml',
            }
    base = candidates[0]
    return {
        'workspace': str(base),
        'state': base / 'analysis_state.txt',
        'register': base / 'claim-register.yaml',
        'deps': base / 'claim_deps.yaml',
        'task_spec': base / 'task_spec.yaml',
    }


def main() -> int:
    payload = json.load(sys.stdin)
    paths = _resolve_paths(payload)
    event = payload.get('hook_event') or payload.get('hook_event_name', '')
    if 'Post' in event:
        return post_check(payload, paths)
    return pre_check(payload, paths)


if __name__ == '__main__':
    sys.exit(main())
