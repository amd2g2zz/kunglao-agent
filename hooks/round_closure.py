#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hooks/round_closure.py — SubagentStop wiring (event-wakeup topology,
issue 434): the round-closure event feed + the kernel closure faces.

Between-turns wakes come from worker completion notifications — but the
closure itself left no ledger row the decision faces could consume (the
lifecycle pipe existed with no live producer on this event). This hook
appends ONE closure event row per SubagentStop: a lifecycle_completed
transition (kunglao_log.emit_lifecycle — the established subagent
lifecycle face) carrying the session identity in detail.

Since issue 462 the closure event is ALSO the production host of the
kernel's round-closure faces (#429 §6: Stop(worker) IS the round
closure): W1 composes + versions ONE round-strategy object per decision
event (the compose single-point's host), and W6 builds + drains the T2
unblocking-value priority queue (no longer eval-only). Since the online
distillation capability the closure also scans the report surface for
shelf-miss signals (marker / unknown-format probe) and stamps the
trigger state the orchestrator's tick consumes.

Issue #690 makes the closure the SETTLEMENT POINT (step := one subagent
completion): the first kernel face settles the pending step — the
session's tool-call rows aggregate into one step-record/2 row, the
transition closes at the settle (CUT since #1105: the transition ledger
is FROZEN — the mechanical face consumes the launch stash so the barrier
still lifts), and a branch_budget.wall_s overrun lands in
attributed-waste — BEFORE compose decides, so the strategy object always
sees post-settlement state (settle -> update -> decide). No pending step
(a non-worker subagent stop) writes nothing.

The closure ALSO carries the RL digest face (round-closure visibility):
one ``{"systemMessage": "RL: lead=..."}`` line on stdout — the Claude
Code user-facing hook message field — so the operator's scrolling
transcript shows what the RL just decided (method lead in force + its
age + the last settlement) without opening runs/*.jsonl by hand. The
line is rate-limited per DECISION (scripts/rl_digest.py owns the marker
and the template): an unchanged round stays silent, and none in force
renders nothing at all.

Pure-closure posture, fail-open double cage: any error -> rc 0, silent.
A closure observation must never disturb the subagent's own stop path.
"""
from __future__ import annotations
# The canonical warn — ONE implementation (process-wide dedupe per
# (op, reason) + the ledger face). The stderr-only fallback is the
# partial-deploy lifeline; production imports kunglao_log.
try:
    from _path_hygiene import ensure_scripts_path as _esp406
    _esp406()
    from kunglao_log import warn
except ImportError:  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import json
import re
import sys
from pathlib import Path

from _path_hygiene import load_hooks_lib, scripts_on_path  # #671 authority

CLOSURE_ACTOR = "subagent:stop"


def _resolve_workspace(payload: dict) -> Path | None:
    """Workspace markers (claim-register.yaml / .hook_state.json) under
    cwd or cwd/malware-analysis-workspace — the deployed convention."""
    cwd = Path(payload.get("cwd") or payload.get("workspace") or ".")
    for base in [cwd / "malware-analysis-workspace", cwd]:
        if (base / "claim-register.yaml").exists() \
                or (base / ".hook_state.json").exists():
            return base
    return None


#: the settle-vocabulary mirror of rlvr.crystallize.FAIL_OUTCOMES /
#: worker_budget_sinks.DISPATCH_FAILURE_STATUSES — owned per tree (a
#: hooks→scripts import at module level would re-bind by ambient
#: sys.path order).
_FAILURE_OUTCOMES = frozenset({"blocked", "failed", "error"})


def _worker_outcome(ws, pending) -> str:
    """The settled step's outcome from the worker's OWN status log (the
    last ``status:`` token, the single parse point in the hooks lib),
    mapped onto the settle vocabulary: done -> completed; the dispatch
    failure words ride as-is. Retried workers reopen suffixed logs
    (``worker-status-<claim>-<suffix>.md``) — the newest hit wins.
    The dispatch face names the file by WORKER id
    (``worker-status-w1.md`` for claim C-004), so the claim-named lookup
    never matched and every outcome fail-opened to completed. Every status
    file that BINDS the claim — the structured ``- claim: <claim>`` line
    the status-sync contract makes the worker write — joins the
    candidates; the newest file still wins across naming shapes.
    Fail-open: no pending step, an unreadable log, or an unknown token
    settles as completed."""
    if not pending:
        return "completed"
    try:
        claim = str(pending.get("claim") or "")
        # the exact log plus its retry-suffixed reopens
        # (worker-status-<claim>-<suffix>.md); NEWEST log wins — a
        # retry's reopened log is the worker's final word.
        runs = ws / "runs"
        candidates = [runs / f"worker-status-{claim}.md"]
        candidates.extend(runs.glob(f"worker-status-{claim}-*.md"))
        seen = {str(p) for p in candidates}
        if claim:
            binding = re.compile(
                rf"^\s*(?:[-*]\s*)?claim:\s*{re.escape(claim)}\s*$",
                re.MULTILINE)
            for p in runs.glob("worker-status-*.md"):
                if str(p) in seen:
                    continue
                try:
                    if binding.search(
                            p.read_text(encoding="utf-8",
                                        errors="replace")):
                        candidates.append(p)
                except OSError:
                    continue
        candidates = sorted(
            (p for p in candidates if p.is_file()),
            key=lambda p: p.stat().st_mtime, reverse=True)
        for path in candidates:
            last = load_hooks_lib().parse_worker_status(
                path.read_text(encoding="utf-8", errors="replace"))
            if last is None:
                continue
            if last in _FAILURE_OUTCOMES:
                return last
            break   # the newest token decides, even when done
    except (ImportError, OSError, ValueError) as exc:
        warn("round_closure_worker_outcome",
             f"{type(exc).__name__}: {exc} — settling as completed")
    return "completed"


def _dispatch_face_span(ws: Path, pending: dict | None,
                        act_outcome: str, agent_id: str = "") -> None:
    """The closed dispatch face's end row, paired with the release
    tail's start row (worker_budget_sinks.pre_check) on the ONE
    dispatch ledger id. The id rides the launch stash - the settle
    consumes it (append_transition unlinks the launch doc) - so this
    face must run BEFORE the step settle; a missing id (legacy stash /
    read problem) leaves the end row unwritten, never fabricated.
    CAGE_FACE: any failure is one rate-limited warn and never disturbs
    the stop."""
    if not pending:
        return
    try:
        with scripts_on_path():
            from rlvr import face_spans as _fs1005
            launch_dispatch_id = _fs1005.stash_dispatch_id(
                ws, str(pending.get("claim") or ""))
            if not launch_dispatch_id:
                return
            _fs1005.span_end(
                ws, dispatch_id=launch_dispatch_id,
                claim=pending.get("claim"), outcome=act_outcome,
                agent=agent_id or None,
                attempt_id=pending.get("attempt_id"))
    except (ImportError, OSError, ValueError, KeyError) as exc:  # face, never the stop
        warn("round_closure_face_span", f"{type(exc).__name__}: {exc}")


def process_event(payload: dict) -> int:
    """Resolve the workspace, append the closure row, run the kernel
    closure faces, rc 0. #779 face one: the SubagentStop payload's
    agent_id/agent_type (the Task-subagent identity; the probe proved
    session_id stays the PARENT's) threads into the settle face so the
    worker's step aggregates ITS OWN rows, not the whole session's."""
    ws = _resolve_workspace(payload)
    if ws is None:
        return 0
    try:
        # the #1238 deadline sweep: settle every overdue rollout deadline
        # BEFORE the closure faces read censor state — a deadline is a
        # fact of (row, clock), so it lands even while the decision loop
        # is dead. Fail-open: one sweep trouble is ONE warn.
        from rlvr.rollout_timer_host import deadline_sweep_face
        deadline_sweep_face(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # telemetry, never the closure
        warn("round_closure.deadline_sweep",
             f"{type(exc).__name__}: {exc}")
    agent_id = str(payload.get("agent_id") or "")
    receipt = _kernel_faces(ws, session_id=str(payload.get("session_id")
                                                   or ""),
                            agent_id=agent_id) or {}
    detail = {
        "session_id": payload.get("session_id"),
        "transcript": payload.get("transcript_path"),
        "source": "SubagentStop",
    }
    # #779 face one: the Task-subagent identity rides the closure row
    # (worker rows only — plain rows keep their exact pre-change shape).
    if payload.get("agent_id"):
        detail["agent_id"] = payload.get("agent_id")
        if payload.get("agent_type"):
            detail["agent_type"] = payload.get("agent_type")
    # the completion row closes the dispatch loop (Face 4 of the
    # progress-coupling card): a WORKER stop carries claim/duration/exit
    # + the attempt binding; a non-worker stop stays silent (the
    # designed posture — only real dispatch completions emit).
    # the closure-row contract: ONE row per SubagentStop —
    # the between-turns wake topology reads it (tracker: the wake face).
    # A WORKER stop's row is
    # ENRICHED with the dispatch-loop binding (claim/duration/exit/
    # attempt); a non-worker stop's row stays plain, exactly as before.
    if receipt:
        detail.update({
            "claim": receipt.get("claim"),
            "attempt_id": receipt.get("attempt_id"),
            "step_id": receipt.get("step_id"),
            "outcome": receipt.get("outcome"),
            "exit": receipt.get("exit"),
        })
    try:
        with scripts_on_path():
            import kunglao_log
            # conditionally-keyed: a plain (non-worker) row keeps its
            # exact pre-change key set — the explicit nulls would be a
            # row-shape drift for the wake-topology consumers
            telemetry = ({"claim": receipt.get("claim"),
                          "duration_ms": receipt.get("duration_ms"),
                          "exit": receipt.get("exit")} if receipt else {})
            kunglao_log.emit_lifecycle(
                ws, CLOSURE_ACTOR, "completed", **telemetry,
                detail=json.dumps(detail, ensure_ascii=False))
    except (ImportError, OSError, ValueError) as exc:  # recorder, never blocks
        warn("round_closure", f"{type(exc).__name__}: {exc}")
    return 0


def _decision_receipt_claims(ws: Path, stop_token: str = "") -> set[str]:
    """Claims the persisted convergence decision receipts FOR THIS STOP
    already carry — the canonical ``decision_snapshot`` event's
    conditional ``pending_settlements`` key, scoped by the receipt's
    ``stop_token`` tag. A receipt suppresses only its OWN stop: an older
    receipt (token-bearing or tokenless) never silences a new
    token-bearing stop while the claim is still pending. A tokenless call
    keeps the historical scope (every receipt counts). Unreadable bytes
    are "nothing carried": the decision face may re-run, never a
    fabricated receipt."""
    carried: set[str] = set()
    stop_token = str(stop_token or "")
    try:
        logs = Path(ws) / "runs" / "logs"
        paths = sorted(logs.glob("kunglao-*.jsonl"))
        for path in paths:
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) \
                        or row.get("action") != "decision_snapshot":
                    continue
                try:
                    detail = json.loads(str(row.get("detail") or ""))
                except ValueError:
                    continue
                if not isinstance(detail, dict):
                    continue
                if stop_token and str(
                        detail.get("stop_token") or "") != stop_token:
                    continue
                for item in detail.get("pending_settlements") or []:
                    if isinstance(item, dict) and item.get("claim"):
                        carried.add(str(item["claim"]))
    except (OSError, ValueError) as exc:  # receipt read, never the stop
        warn("round_closure_decision_receipt",
             f"{type(exc).__name__}: {exc}")
    return carried


def _settlement_decision_face(ws: Path, stop_token: str = "") -> dict:
    """The settlement-cadence face at the stop boundary: a parked blind
    input that no decision FOR THIS STOP carries yet yields ONE
    synchronous convergence decision, persisted through the canonical
    decision face (the ``decision_snapshot`` event then carries
    ``pending_settlements`` tagged with the invocation's stop token) with
    its decision turn recorded on the wake-contract instrument, so the
    next read of the decision surface hands the settler drain to the
    orchestrator. Per-stop idempotent: the same token cannot double-emit,
    while a later stop re-surfaces a claim that is still pending. No
    parked input -> no decision. Fail-open loud: one canonical warn,
    never the worker's own stop."""
    try:
        with scripts_on_path():
            from rlvr import settlement_wire as wire
            import convergence_check as cc
            import wake_contract as cadence
            pending = wire.pending_settlements(ws)
            claims = [str(p.get("claim") or "") for p in pending
                      if str(p.get("claim") or "")]
            if not claims or set(claims) <= _decision_receipt_claims(
                    ws, stop_token):
                return {}
            decision = cc.decide(ws, stop_token=stop_token)
            # the decide face's own writer: the stop-time decision is a
            # measured turn (the cadence instrument's row/klog receipt)
            cadence.record_turn(ws, source="worker.completed",
                                dispatchable=int(
                                    decision.get("open_count") or 0))
        return {
            "decision": str(decision.get("decision") or ""),
            "pending_settlements": [
                {"claim": str(p.get("claim") or ""),
                 "path": str(p.get("path") or "")} for p in pending],
        }
    except (ImportError, OSError, ValueError, KeyError,
            SystemExit) as exc:  # cage, never the stop
        warn("round_closure_settlement_decision",
             f"{type(exc).__name__}: {exc}")
        return {}


def _pending_matches_stop(pending, agent_id: str,
                          session_id: str) -> bool:
    """True when a SubagentStop belongs to the pending launch — or when
    either side carries no identity (fail-open: an unbound stash keeps
    the pre-gate behavior). The launch stash's bound ``agent_id``
    (written at Agent PostToolUse from the host's agentId) and
    ``session_id`` are the launch identity; a stop for an
    unrelated/phantom subagent must not consume the launch (its own
    stop does)."""
    if not isinstance(pending, dict):
        return True
    stop_agent = str(agent_id or "").strip()
    stop_session = str(session_id or "").strip()
    want_agent = str(pending.get("agent_id") or "").strip()
    if want_agent and stop_agent and want_agent != stop_agent:
        return False
    want_session = str(pending.get("session_id") or "").strip()
    if want_session and stop_session and want_session != stop_session:
        return False
    return True


def _select_pending_stop(pending_steps: list[dict], agent_id: str,
                         session_id: str) -> dict | None:
    """Pick the pending launch this stop owns across ALL live stashes
    (parallel workers each hold one). A stash matches when every
    identity field carried on BOTH sides agrees; a comparison field
    absent on either side fails open (matches). With no stop identity
    the oldest stash is selected; an unbound stash stays eligible.
    None = no live stash, or every live stash carries a differing
    identity (a phantom/foreign stop)."""
    if not pending_steps:
        return None
    stop_agent = str(agent_id or "").strip()
    stop_session = str(session_id or "").strip()
    if not stop_agent and not stop_session:
        return pending_steps[0]

    def _bound(p: dict) -> bool:
        return bool(str(p.get("agent_id") or "").strip()
                    or str(p.get("session_id") or "").strip())

    for p in pending_steps:
        if _bound(p) and _pending_matches_stop(p, agent_id, session_id):
            return p
    for p in pending_steps:
        if not _bound(p):
            return p
    return None


def _blind_settlement_face(ws: Path, wire, pending,
                           act_outcome: str = "", stop_token: str = "") -> dict:
    """The blind face at the stop boundary: PARK the pending step's
    blind input doc (the production writer — the kunglao-settler
    dispatch read face consumes it), then SETTLE every parked claim that
    has a ruling. The step window (since the launch, until now) feeds
    the artifact scan; the scorer's exclusion wall filters it. The act
    outcome (this face's own outcome resolution — the word the step
    settled under) rides the park into the consumer-side sidecar, so
    the learner feed's censoring route classifies the act exactly as
    the round-credit close path does. An empty artifact window is a
    LOUD skip — a zero-byte doc is never parked (the settler would have
    nothing to rule over), and the writer fills the claim's resolved
    value question when the caller passes none. Fail-open inside its
    own cage — a parking failure is ONE warn and never the settle; the
    unblinded judgment is NEVER a fallback."""
    out: dict = {}
    try:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        # one opaque token per stop invocation (no payload per-stop id)
        stop_token = str(stop_token or now.isoformat())
        parked: list[str] = []
        if pending:
            claim = str(pending.get("claim") or "")
            artifacts = wire.step_window_artifacts(
                ws, str(pending.get("ts") or ""), until=now)
            if not artifacts:
                # an empty window leaves the settler nothing to rule
                # over: skip loudly instead of parking a zero-byte doc
                warn("round_closure_blind_park",
                     f"{claim}: the step window holds no raw artifact — nothing to blind-settle")
            else:
                try:
                    res = wire.park_blind_input(ws, claim, artifacts, act_outcome=act_outcome)
                    if res.get("parked") or not res.get("reason"):
                        parked = [claim]
                    else:
                        warn("round_closure_blind_park", f"{claim}: {res.get('reason')}")
                except ValueError as exc:
                    warn("round_closure_blind_park", f"{claim}: {exc}")
        settled = wire.settle_face(ws)
        decision = _settlement_decision_face(ws, stop_token)
        # the row-shape contract: a stop with nothing parked/settled/decided
        # reports NOTHING (a non-worker stop stays plain)
        if not parked and not settled and not decision:
            return {}
        out["parked_claims"] = parked
        if settled:
            out["settled"] = [
                {"claim": r.get("claim"), "settled": r.get("settled"),
                 "reason": r.get("reason")} for r in settled]
        out.update(decision)
        return out
    except (ImportError, OSError, ValueError, KeyError) as exc:  # the blind face never blocks
        warn("round_closure_blind_face", f"{type(exc).__name__}: {exc}")
        return out


def _distill_trigger_face(ws: Path) -> None:
    """Online distillation trigger face (its own fail-open cage): scan
    the just-completed worker's report surface for miss signals and
    emit/stamp the production trigger rows."""
    try:
        with scripts_on_path():
            import online_distill
            triggers = online_distill.scan_triggers(ws)
            for t in triggers:
                reason = online_distill.refuse_reason(ws, t.token)
                online_distill.emit_trigger_row(
                    ws, t, allowed=(not reason), reason=reason)
            # #487: the stamp carries the problem formulation + the
            # per-facet coverage matrix (fail-open — a formulation
            # failure stamps the pre-#487 shape and warns once)
            formulation = (online_distill.formulate_for_trigger(
                ws, triggers[0]) if triggers else None)
            online_distill.stamp_trigger(ws, triggers,
                                         formulation=formulation)
    except Exception as exc:  # noqa: BLE001 — capability, never blocks
        warn("round_closure_distill", f"{type(exc).__name__}: {exc}")


def _chain_step_face(ws: Path, dispatch_hint: str | None,
                     receipt: dict | None) -> None:
    """The rollout chain's step line at the stop boundary (one subagent
    session = one chain): the settled step joins its chain by the
    dispatch id resolved from the launch stash BEFORE the settle
    consumed it, falling back to the claim's unique open chain. Own
    fail-open cage: a chain failure is one canonical warn and never
    disturbs the stop path; no chain (pre-wire workspace, non-worker
    stop) stays silent."""
    if not isinstance(receipt, dict):
        return
    try:
        with scripts_on_path():
            from rlvr import rollout_chain
            rollout_chain.stop_face(
                ws, claim=str(receipt.get("claim") or ""),
                step_id=str(receipt.get("step_id") or ""),
                dispatch_hint=dispatch_hint)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # never the stop path
        warn("round_closure_chain_step", f"{type(exc).__name__}: {exc}")


def _terminal_bus_faces(ws: Path) -> None:
    """The terminal-trigger-bus stop faces (the trigger-bus slice),
    appended after the settle/wake faces in _kernel_faces — the stop is
    the DETERMINISTIC beat that actually fires (subagent:stop rows),
    where the sweep previously rode only convergence_check's CONVERGED
    branch and the scalar settlement had only the LLM-discretionary
    tick as host. Each face keeps its own fail-open cage: a bus
    failure is one loud warn and never disturbs the subagent's own
    stop path. Own function so _kernel_faces stays under the
    complexity budget."""
    # Trigger-bus fix: the orphan launch-stash sweep rides the
    # DETERMINISTIC trigger — every SubagentStop self-check scans the
    # namespace. It ran only in convergence_check's CONVERGED branch
    # before, so a session that died mid-run (the measured shape:
    # the worker torn down with the session, no SubagentStop, the stash
    # pending forever) never swept. The settle face above already consumed
    # the pending step, so what the sweep names is exactly what the settle
    # could NOT consume (a refused legacy stash, a typed sibling, a
    # foreign leftover) — read-only, ONE loud warn per orphan batch, the
    # stash left intact (the seal's fail-closed ruling is untouched).
    try:
        with scripts_on_path():
            from rlvr import launch_stash as _ir1104
            _ir1104.sweep_orphan_launches(ws)
    except Exception as exc:  # noqa: BLE001 — the sweep never blocks
        warn("round_closure_orphan_sweep", f"{type(exc).__name__}: {exc}")
    # orchestrator supplement (R1 same-family gap): the scalar settlement
    # pass rides the DETERMINISTIC stop face — settle_round_credit.run
    # assembles the dispatch set from the terminal claims and settles the
    # credit ladder + banks the q-cell settlement credit (source=settlement;
    # the tick-host mechanism row credit_settle stays, gate always — the
    # two hosts are idempotent behind scalar's settlement-presence guard).
    # The measured production shape banked ZERO settlement-source rows
    # because the only host was the LLM-discretionary tick; the stop is
    # the beat that actually fires (subagent:stop rows). Fail-open cage.
    try:
        with scripts_on_path():
            import settle_round_credit as _src1104
            _src1104.run(ws)
    except Exception as exc:  # noqa: BLE001 — settlement bookkeeping
        # never disturbs the subagent's own stop path
        warn("round_closure_credit_settle", f"{type(exc).__name__}: {exc}")
    # late-fact index flush: idempotent stop-face backstop for facts
    # written without the upsert CLI (own fail-open cage).
    try:
        with scripts_on_path():
            import update_index as _ui
            _ui.flush_missing(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # face, never blocks the stop
        warn("round_closure_fact_index_flush", f"{type(exc).__name__}: {exc}")


def emit_loop_events(ws: Path, receipt, session_id: str) -> None:
    """The event-loop producer seam: settle.appended carries the receipt
    row (a receipt-less round is quiet — no synthetic row),
    worker.completed carries the terminal session. Fail-open loud: an
    emit failure prints one stderr line, never blocks the stop."""
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        import event_loop as _el
        if isinstance(receipt, dict) \
                and str(receipt.get("claim") or "").strip():
            row = dict(receipt)
            if row.get("credit") is None \
                    and row.get("credit_banked") is not False \
                    and not row.get("credit_emitted"):
                step_credit = row.get("step_credit")
                if isinstance(step_credit, (int, float)) \
                        and not isinstance(step_credit, bool):
                    row["credit"] = step_credit
            credit = row.get("credit")
            if isinstance(credit, (int, float)) \
                    and not isinstance(credit, bool) \
                    and not str(row.get("credit_kind") or ""):
                row["credit_kind"] = "signed_step"
            _el._emit_quiet(ws, "settle.appended", {"row": row})
        if str(session_id or "").strip():
            _el._emit_quiet(ws, "worker.completed", {"worker": session_id})
            # the #1236 B dispatch lifecycle producer: the rollout's
            # terminal rides the loop-visible kind (task = the claim)
            task = str((receipt or {}).get("claim") or "") or session_id
            _el._emit_quiet(ws, "dispatch.completed", {"task": task})
    except (ImportError, OSError, ValueError, KeyError) as exc:  # the emit never blocks the stop
        warn("round_closure_event_loop_emit", f"{type(exc).__name__}: {exc}")


def _step_settle_faces(ws: Path, session_id: str, agent_id: str,
                       stop_token: str) -> tuple[dict | None, dict]:
    """The step-settlement face group: the stop→launch identity gate,
    the dispatch face-span end row, the chain step line, the step settle
    and the blind park/settle face. Own fail-open cage: a settle-face
    failure is one canonical warn and never blocks the stop."""
    receipt = None
    blind_receipt: dict = {}
    try:
        from rlvr import step_settle
        from rlvr import settlement_wire
        pending_steps = step_settle.pending_steps(ws)
        pending = _select_pending_stop(pending_steps, agent_id, session_id)
        act_outcome = _worker_outcome(ws, pending)
        if pending is None:
            if pending_steps:
                claims = ", ".join(
                    str(p.get("claim") or "") for p in pending_steps)
                warn("round_closure_stop_mismatch",
                     f"the stop (agent_id={agent_id or '?'}) matches no "
                     f"pending launch among [{claims}] — launches stay "
                     f"pending for their own stops")
        else:
            # the face-span end row must read the launch stash BEFORE
            # the settle - append_transition consumes it below
            _dispatch_face_span(ws, pending, act_outcome, agent_id)
            # the chain registry's dispatch id — resolved from the SAME
            # launch stash the settle is about to consume (after the
            # settle the mapping is gone); no pending step reads as no
            # dispatch id
            from rlvr import launch_stash as _ir_chain
            chain_dispatch = _ir_chain.current_dispatch_id(
                ws, str(pending.get("claim") or ""),
                action_type=str(pending.get("action_type")
                                or "dispatch"))
            receipt = step_settle.settle_step(
                ws, session_id, outcome=act_outcome,
                agent_id=agent_id or None, blind=True, pending=pending)
            # the chain registry's step line — one line-class beside the
            # settle (own fail-open cage; no chain = silent skip)
            _chain_step_face(ws, chain_dispatch, receipt)
        blind_receipt = _blind_settlement_face(
            ws, settlement_wire, pending, act_outcome=act_outcome,
            stop_token=stop_token) or {}
    except (ImportError, OSError, ValueError, KeyError) as exc:  # settle face, never blocks
        warn("round_closure_settle", f"{type(exc).__name__}: {exc}")
    return receipt, blind_receipt


def _kernel_faces(ws: Path, session_id: str = "",
                  agent_id: str = "", stop_token: str = "") -> dict | None:
    """The production round-closure kernel faces (step settlement +
    policy-state projection + closure kernel + RL digest).

    Stop(worker) IS the round-closure event (#429 §6), so this hook now
    hosts what until now fired only from eval_loop_runner:

      - #690 step settlement (FIRST face — settle -> update -> decide):
        the pending step settles here — session tool-call rows aggregate
        into one step-record/2 row (claim_ref via the dispatch-launch
        mapping), the transition used to close via
        the transition close (retired with the frozen trajectory-credit
        layer — the mechanical face consumes the stash so the barrier
        still lifts), and a branch_budget.wall_s
        overrun lands in attributed-waste.
        Compose below therefore always reads post-settlement state, and
        the dispatch-gate barrier (worker_budget_gates.check_step_settled)
        lifts exactly when this face consumed the stash. No pending step
        = a non-worker subagent stop = nothing written, nothing warned.

      Returns the settle receipt (the additive Face-4 telemetry keys:
      claim/attempt_id/wall_s/outcome/duration_ms/exit) or None — a
      non-worker stop settles nothing.
      - W6: the T2 unblocking-value priority queue builds AND drains
        here (verification_ladder.round_close + drain_t2_queue) — a
        production round consumes its queue head, not just the eval
        loop. NOTE the on-disk queue is written TWICE per closure in
        two ordered shapes: round_close persists the full ``{queue}``
        snapshot, then drain overwrites with ``{dispatched, remaining}``
        — a consumer must tolerate both shapes at that path (the final
        state after a closure is the drained one).
      - W1: the compose single-point composes + versions ONE
        round-strategy object per decision event
        (rlvr.compose.compose + write_strategy; tick = the round axis —
        priority_ratio.round_index, machine-independent, never a wall
        clock). Compose dedups by content_hash, so repeated stops on an
        unchanged workspace re-write nothing — the per-decision-event
        invariant is "per SubagentStop with marker-resolved workspace,
        deduped by content" (#462 recorded scope).
      - Online distillation trigger face: scan the just-completed
        worker's report surface for miss signals (the shelf-miss marker
        in worker status files / an unknown-format probe failure). A
        firing signal emits the production trigger row
        (distill_attempt, phase=triggered — a SIGNAL: the act itself is
        the orchestrator's decision per the loop protocol) and stamps
        runs/distill-trigger.json the orchestrator's tick reads. Budget
        is checked here so the row carries the honest refusal.
      - RL digest face (round-closure visibility): one user-visible line
        per NEW decision (scripts/rl_digest.emit — template + rate limit
        live there), printed as ``{"systemMessage": ...}`` so the
        transcript shows the lead in force + age + last settlement.

    Fail-open double cage: each face is wrapped separately — a kernel
    failure is one rate-limited warn and never disturbs the subagent's
    own stop path."""
    # the step settlement — SubagentStop IS the step boundary, and it
    # runs FIRST so every decision face below sees post-settlement
    # state (settle -> update -> decide). Silent when no step is
    # pending. The stop face is BLIND-ONLY: the unblinded step-level
    # credit judgment has no production reader — it survives as
    # rlvr.step_settle.settle_step's library face for direct callers
    # (eval harnesses), and no environment value can steer a production
    # stop back into it. Blind mode keeps the hash-only mechanical
    # bookkeeping (the act closure), skips the producer-surface credit
    # legs, PARKS the blind input doc for the kunglao-settler subagent,
    # and settles any ruling that arrived. The wire face rides its own
    # cage: a wire failure never disturbs the stop path and never falls
    # back INTO the unblinded judgment.
    # the closure battery registers too — the launch gate here is
    # WARN-ONLY (the closure's fail-open double cage is contractual: a
    # registry trouble is one rate-limited warn and never disturbs the
    # subagent's stop path; the dispatch battery's gate is the
    # fail-closed one).
    try:
        import battery_registry
        _bat = battery_registry.launch_gate(
            battery_registry.registered_names("closure"),
            battery="closure")
        if _bat:
            warn(battery_registry.LAUNCH_WARN_OP, _bat)
    except (ImportError, OSError, ValueError, KeyError) as _exc:  # cage, never the stop path
        warn("battery_registry_launch",
             f"{type(_exc).__name__}: {_exc}")
    receipt = None
    blind_receipt: dict = {}
    try:
        with scripts_on_path():
            receipt, blind_receipt = _step_settle_faces(
                ws, session_id, agent_id, stop_token)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # settle face, never blocks
        warn("round_closure_settle", f"{type(exc).__name__}: {exc}")
    if blind_receipt:
        receipt = dict(receipt or {}, blind_settlement=blind_receipt)
    # the rollout timer's round-close face: cancel the finished
    # rollout's one-shot deadline and learn its outcome from the run's
    # actuals (a deadline-fired rollout is censored — cancel only,
    # never learn). Runs after the step settlement so the outcome reads
    # post-settlement state; its own fail-open cage like every face here.
    try:
        with scripts_on_path():
            from rlvr import rollout_timer_host
            rollout_timer_host.round_close_face(ws, receipt)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # face, never blocks the stop
        warn("round_closure_rollout_timer", f"{type(exc).__name__}: {exc}")
    # the scheduler-events producer seam: the settle fact is already in
    # hand — one append into the wake stream so the event-driven wake
    # path sees the round close. The face is fully caged (a broken
    # stream degrades to False + one canonical warn); a receipt-less
    # round is quiet — no synthetic row.
    # the event-loop producer seam (the wake topology's stream): the
    # settled round and the worker terminal are events. Caged like every
    # face here (fail-open, loud on failure).
    emit_loop_events(ws, receipt, session_id)
    # the terminal-trigger-bus stop faces (orphan sweep + scalar
    # settlement credit) — hosted in _terminal_bus_faces (the
    # fail-open cages and their full rationale live there), run right
    # after the settle/wake faces so every reader below sees the
    # post-sweep, post-bank state
    _terminal_bus_faces(ws)
    # #769: the policy-state projection — ONE runs/policy-state.json per
    # round close, projected from the same plan receipts the dispatch
    # gate lands (candidates / admitted / chosen / posterior summary /
    # round / ts). The operator's statusline reads it without opening
    # ledgers; the policy-state-fresh liveness fingerprint reads it as
    # the face-fired evidence. Fail-open inside its own cage.
    try:
        with scripts_on_path():
            import policy_state
            policy_state.run_face(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # projection face, never blocks
        warn("round_closure_policy_state", f"{type(exc).__name__}: {exc}")
    try:
        with scripts_on_path():
            import priority_ratio  # the round axis (machine-independent)
            from rlvr import compose
            obj = compose.compose(ws, tick=priority_ratio.round_index(ws))
            compose.write_strategy(ws, obj)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # kernel face, never blocks
        warn("round_closure_compose", f"{type(exc).__name__}: {exc}")
    # The RL digest line — ONE user-visible line per new
    # decision (rate-limited + rendered by scripts/rl_digest.py). It runs
    # AFTER the compose face so it reads the strategy object just versioned
    # (and the one in force when compose is caged); the systemMessage
    # envelope is the Claude Code field rendered in the transcript.
    # Card B2: the envelope carries the chain narrative too (the pending
    # chain-open / stage / settle lines + the settle snapshot at settle
    # events, all throttled inside rl_digest) — a display-only addition
    # inside this same cage; the decision line's rate limit is untouched.
    try:
        with scripts_on_path():
            import rl_digest
            digest_line = rl_digest.emit_transcript(ws)
        if digest_line:
            print(json.dumps({"systemMessage": digest_line},
                             ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 — decision face, never blocks
        warn("round_closure_digest", f"{type(exc).__name__}: {exc}")
    try:
        with scripts_on_path():
            import verification_ladder
            verification_ladder.round_close(ws)
            verification_ladder.drain_t2_queue(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # kernel face, never blocks
        warn("round_closure_t2", f"{type(exc).__name__}: {exc}")
    _distill_trigger_face(ws)
    # the per-tick audit join row (host=round_closure): the closure host's
    # end-of-tick face, joining the round's durable rows — decision /
    # targets / launched / landed / skipped / promotions. Runs LAST so it
    # reads the post-settle, post-sweep state every face above wrote.
    # Fail-open inside its own cage: the row never disturbs the stop path.
    try:
        with scripts_on_path():
            from tick_summary import emit_tick_summary
            emit_tick_summary(ws, host="round_closure")
    except (ImportError, OSError, ValueError, KeyError) as exc:  # audit row, never the stop
        warn("round_closure_tick_summary", f"{type(exc).__name__}: {exc}")

    return receipt if isinstance(receipt, dict) else None

def main_with_payload(payload: dict) -> int:
    return process_event(payload)


def main(stdin_stream=None) -> int:
    """SubagentStop entry: JSON payload on stdin. FAIL_OPEN on every
    error face — rc 0, silent."""
    try:
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        data = stream.read()
        payload = json.loads(data) if data else {}
    except (json.JSONDecodeError, OSError, ValueError):
        return 0
    try:
        return process_event(payload)
    except Exception:  # noqa: BLE001 — body-level fail-open
        return 0


if __name__ == "__main__":
    sys.exit(main())
