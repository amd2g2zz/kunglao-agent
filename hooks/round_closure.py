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

The closure is a PURE STATE AUDIT face: it writes status/audit rows
and emits loop events — never credit (the settlement write side
converged on rlvr.settlement_gate, whose only production caller is the
synchronous ChainEnvironment SETTLE phase; the SubagentStop sweep no
longer settles anything, it emits ``settle.pending`` for the loop).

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



#: the settle-vocabulary mirror of rlvr.crystallize.FAIL_OUTCOMES /
#: worker_budget_sinks.DISPATCH_FAILURE_STATUSES — owned per tree (a
#: hooks→scripts import at module level would re-bind by ambient
#: sys.path order).
_FAILURE_OUTCOMES = frozenset({"blocked", "failed", "error"})


def _pending_launches(ws: Path) -> list[dict]:
    """The unsettled dispatch-launch stashes, oldest first (the pure
    stash read — the settle grain it used to feed is gone; the audit
    faces only need the launch identity)."""
    try:
        from rlvr import launch_stash as _ls
        runs = Path(ws) / "runs"
        if not runs.is_dir():
            return []
        out: list[dict] = []
        for path in sorted(runs.glob("dispatch-launch-*.json")):
            ident = _ls.stash_identity(path)
            if ident is None:
                continue
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            out.append({"claim": ident[0], "action_type": ident[1],
                        "path": str(path),
                        "dispatch_id": str(doc.get("dispatch_id") or ""),
                        "attempt_id": str(doc.get("attempt_id") or "")})
        return out
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("round_closure_pending_launches", f"{type(exc).__name__}: {exc}")
        return []


def _stop_audit_faces(ws: Path, session_id: str,
                      agent_id: str) -> dict | None:
    """The stop boundary's pure audit faces: the closed dispatch face's
    end row (face-span telemetry on the ONE dispatch ledger id) and the
    chain registry's step line (an index row over the session's stop).
    No settlement, no credit: the write side converged on
    rlvr.settlement_gate. Own fail-open cage."""
    launches = _pending_launches(ws)
    if not launches:
        return None
    pending = launches[0]
    act_outcome = _worker_outcome(ws, pending)
    receipt: dict = {"claim": pending.get("claim"),
                     "attempt_id": pending.get("attempt_id") or None,
                     "step_id": None, "outcome": act_outcome,
                     "exit": 0 if act_outcome == "completed" else 1,
                     "duration_ms": _step_duration_ms(ws, pending)}
    try:
        with scripts_on_path():
            from rlvr import face_spans as _fs
            launch_dispatch_id = _fs.stash_dispatch_id(
                ws, str(pending.get("claim") or ""))
            if launch_dispatch_id:
                _fs.span_end(ws, dispatch_id=launch_dispatch_id,
                             claim=pending.get("claim"),
                             outcome=act_outcome,
                             agent=agent_id or None,
                             attempt_id=pending.get("attempt_id"))
    except (ImportError, OSError, ValueError, KeyError) as exc:
        warn("round_closure_face_span", f"{type(exc).__name__}: {exc}")
    try:
        with scripts_on_path():
            from rlvr import rollout_chain
            sid = str(pending.get("dispatch_id") or session_id)
            step_id = f"stop-{sid}"[:64]
            receipt["step_id"] = step_id
            rollout_chain.stop_face(
                ws, claim=str(pending.get("claim") or ""),
                step_id=step_id,
                dispatch_hint=str(pending.get("dispatch_id") or ""))
    except (ImportError, OSError, ValueError, KeyError) as exc:
        warn("round_closure_chain_step", f"{type(exc).__name__}: {exc}")
    return receipt


def _step_duration_ms(ws: Path, pending) -> float | None:
    """The completed session's aggregated step duration (hash-only tool
    rows carry no duration — None is the honest value)."""
    try:
        with scripts_on_path():
            from rlvr import step_ledger as _sl
            claim = str((pending or {}).get("claim") or "")
            for row in _sl.read_step_grains(ws):
                if claim and str(row.get("claim_ref") or "") == claim:
                    d = row.get("duration_ms")
                    if isinstance(d, (int, float)):
                        return float(d)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("round_closure_step_duration", f"{type(exc).__name__}: {exc}")
    return None


def _worker_outcome(ws: Path, pending) -> str:
    """The settled step's outcome from the worker's OWN status log (the
    last ``status:`` token, the single parse point in the hooks lib),
    mapped onto the audit vocabulary. The producer narrative never
    moves credit — the word is audit telemetry only since the write
    side converged on the gate."""
    if not pending:
        return "completed"
    try:
        claim = str(pending.get("claim") or "")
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



def _terminal_bus_faces(ws: Path) -> None:
    """The terminal stop faces (pure state audit): the late-fact index
    flush backstop. Own fail-open cage: a face failure is one loud warn
    and never disturbs the subagent's own stop path."""
    try:
        with scripts_on_path():
            import update_index as _ui
            _ui.flush_missing(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:
        warn("round_closure_fact_index_flush", f"{type(exc).__name__}: {exc}")


def emit_loop_events(ws: Path, receipt, session_id: str) -> None:
    """The event-loop producer seam: worker.completed carries the
    terminal session, dispatch.completed the loop-visible kind — and a
    parked settlement awaiting a ruling emits ``settle.pending`` for the
    loop (the sweep never settles; the loop dispatches the settler).
    Fail-open loud: an emit failure prints one stderr line, never
    blocks the stop."""
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        import event_loop as _el
        if str(session_id or "").strip():
            _el._emit_quiet(ws, "worker.completed", {"worker": session_id})
            # the #1236 B dispatch lifecycle producer: the rollout's
            # terminal rides the loop-visible kind (task = the claim)
            task = str((receipt or {}).get("claim") or "") or session_id
            _el._emit_quiet(ws, "dispatch.completed", {"task": task})
        _settle_pending_face(ws)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # the emit never blocks the stop
        warn("round_closure_event_loop_emit", f"{type(exc).__name__}: {exc}")


def _settle_pending_face(ws: Path) -> None:
    """The sweep's ONLY settlement voice now (the write side converged
    on the gate): parked informed inputs awaiting a ruling emit ONE
    ``settle.pending`` event row per entry — the loop's dispatch read
    face. Caged like every face here."""
    try:
        with scripts_on_path():
            from rlvr import settlement_gate as gate
            import event_loop as _el
            for entry in gate.pending_rulings(ws):
                _el._emit_quiet(ws, "settle.pending", {"entry": {
                    "claim": entry.get("claim"),
                    "step_id": entry.get("step_id")}})
    except (ImportError, OSError, ValueError, KeyError) as exc:
        warn("round_closure_settle_pending", f"{type(exc).__name__}: {exc}")


def _kernel_faces(ws: Path, session_id: str = "",
                  agent_id: str = "", stop_token: str = "") -> dict | None:
    """The production round-closure kernel faces (pure state audit +
    policy-state projection + closure kernel + RL digest).

    Stop(worker) IS the round-closure event (#429 §6); the stop hosts
    the audit faces only — the settlement write side converged on
    ``rlvr.settlement_gate`` (the synchronous environment owns it).

      - the stop audit faces: the face-span end row + the chain step
        line (index rows; never credit).
      Returns the audit receipt (claim/step_id) or None — a stop with
      no pending launch.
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
    # the closure battery's launch gate is WARN-ONLY here (the
    # closure's fail-open double cage is contractual: a registry
    # trouble is one rate-limited warn and never disturbs the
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
    try:
        with scripts_on_path():
            receipt = _stop_audit_faces(ws, session_id, agent_id)
    except (ImportError, OSError, ValueError, KeyError) as exc:  # audit face, never blocks
        warn("round_closure_stop_audit", f"{type(exc).__name__}: {exc}")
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
    # the terminal stop faces (the fact index flush backstop) —
    # hosted in _terminal_bus_faces, run after the audit/wake faces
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
