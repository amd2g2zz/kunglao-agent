# -*- coding: utf-8 -*-
"""rlvr/terminal_delivery.py — the production TERMINAL DELIVERY face.

The loop's only stop condition (``event_loop.terminal``: converged /
exhausted / budget / refs-empty) had no delivery phase: ``verdict_scorer.
score_workspace`` had zero production callers, so a session could end at
"stalled N" with no ``evidence/verdict.json``, no completion judgment and
no task rollout row. This module is the deterministic terminal phase — no
LLM in the loop:

  1. run the mechanical oracle cadence (the reward channel's own face) so
     the task row's ``oracle_verdict`` signal has its machine source
     (FULL delivery only);
  2. ``verdict_scorer.score_workspace`` -> ``evidence/verdict.json``
     (analysis_verdict schema v11; the delivery marker rides additively);
  3. invoke ``completion_gate.judge`` on the delivered workspace;
  4. settle the task rollout rows (``reward.emit_unified_rows``) for the
     terminal claims (FULL delivery only — a partial delivery is not a
     task settlement);
  5. write the durable loud terminal record ``runs/terminal-delivery.json``
     and one unified-log row per claim.

Two triggers share the face:

  * ``decide: *`` / ``loop: *`` — the decide face's terminal judgment
    (full delivery);
  * ``stop:undelivered`` — the Stop interlock found queued work; the
    delivery is PARTIAL (per-PQ entries keep the answered/unresolved
    split) and the session is refused loudly instead of ending silently.

Hook-activation semantics are preserved: this face never renews hook
activation; an expired activation stays the wake-up call. It only makes
expiry unable to silence an undelivered mission.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

from harness_common import utc_now_z
from kunglao_log import warn
from _common import atomic_write_text
from rlvr import reward
from status_defs import TERMINAL as TERMINAL_STATUSES

SCHEMA = "terminal-delivery/1"

_VERDICT_REL = Path("evidence") / "verdict.json"
_TERMINAL_REL = Path("runs") / "terminal-delivery.json"


def _read_claims(ws: Path) -> list[dict] | None:
    """The register's claim rows; None = no register or unreadable shape.

    Unreadable is treated as UNDECIDABLE (None), never as "no work":
    the Stop interlock defers to the judge faces it cannot improve on."""
    path = ws / "claim-register.yaml"
    if not path.is_file():
        return None
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    rows = doc.get("claims") if isinstance(doc, dict) else doc
    if not isinstance(rows, list):
        return None
    return [r for r in rows if isinstance(r, dict)]


def _status(row: dict) -> str:
    return str(row.get("status") or "open").upper()


def undelivered(ws: Path) -> dict:
    """The Stop interlock's read face.

    ``owed`` is true only for an INITIALIZED mission (task_spec present)
    whose register still carries non-terminal claims — the shape the live
    runs ended on ("stalled N", hooks asleep). A workspace with no
    register / no task_spec is not a deliverable mission: unprovable
    inputs stay with the existing judge faces."""
    ws = Path(ws)
    claims = _read_claims(ws)
    if claims is None:
        return {"owed": False, "claims": [], "reason": "no-register"}
    if not (ws / "task_spec.yaml").is_file():
        return {"owed": False, "claims": [], "reason": "no-task-spec"}
    ids = [str(c.get("id") or "") for c in claims
           if _status(c) not in TERMINAL_STATUSES and c.get("id")]
    if not ids:
        return {"owed": False, "claims": [], "reason": "all-terminal"}
    return {"owed": True, "claims": ids, "reason": "undelivered-claims",
            "next_action": _next_action_line(ws, ids)}


#: The Stop interlock's advisory authority note: the decide face prints
#: the sampled id; the hook never re-picks and never scripts a dispatch.
_ADVISORY_AUTHORITY = (
    "the sampler-selected id it prints is the sole authority — execute "
    "that id, never re-pick from the candidate list (candidate ratios "
    "are reference only)")


def _next_action_line(ws: Path, open_ids: list[str] | None = None) -> str:
    """The Stop interlock's advisory coordinate (never a decision, never
    a fixed sequence, never a dispatch command): a state summary plus the
    decide CLI coordinate. The agent runs the decide face itself and
    executes the sampler-selected id it prints; a read-face failure
    degrades to the summary without the settlement count and never
    raises into the refusal path."""
    pending = 0
    try:
        from rlvr import settlement_wire
        pending = len(settlement_wire.pending_settlements(Path(ws)))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the advisory never blocks
        warn("terminal_delivery.next_action",
             f"{type(exc).__name__}: {exc} — settlement count omitted")
        pending = 0
    summary = (f"{len(open_ids or [])} claim(s) not terminal; "
               f"{pending} parked settlement(s) awaiting the settler")
    return (f"State: {summary}. Next step (advisory — coordinate only): "
            f"run `event_loop.py {ws} decide`; {_ADVISORY_AUTHORITY}.")


def activation_expired(ws: Path) -> bool:
    """Read-only: an activation window with a parseable past expiry.

    The one-shot slept marker + WARNING stay with hook_activation's
    strict check; this face never writes or renews, so the Stop interlock
    can distinguish an expired window from an explicit pause."""
    try:
        import hook_activation
        state = hook_activation.read_state(Path(ws))
        expires = state.get("expires_at")
        if not expires:
            return False
        exp = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    except (ImportError, ValueError, TypeError, OSError):
        return False
    return datetime.now(tz=timezone.utc) > exp


def activation_paused(ws: Path) -> bool:
    """Read-only: the completion gate is EXPLICITLY paused/overridden off.

    An explicit operator opt-out outranks the automatic expiry window
    (the pinned semantics: pause passes, expiry alone is the wake-up
    call). An explicit ``user_override: on`` outranks a stale pause row,
    mirroring hook_activation.is_active_strict's precedence."""
    try:
        import hook_activation
        state = hook_activation.read_state(Path(ws))
    except (ImportError, OSError):
        return False
    override = state.get("user_override")
    override = (override.get("completion_gate")
                if isinstance(override, dict) else None)
    if override == "on":
        return False
    if override == "off":
        return True
    paused = state.get("paused_hooks")
    return "completion_gate" in (paused if isinstance(paused, list) else [])


def activation_flags(ws: Path) -> tuple[bool, bool]:
    """The Stop interlock's read face: ``(expired, explicitly_paused)``."""
    return activation_expired(ws), activation_paused(ws)


def _delivered(ws: Path) -> bool:
    """A completed FULL delivery: the terminal record and its verdict."""
    try:
        doc = json.loads(
            (ws / _TERMINAL_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict):
        return False
    verdict = doc.get("verdict")
    if not isinstance(verdict, dict):
        return False
    return (doc.get("status") == "delivered"
            and doc.get("partial") is False
            and verdict.get("written") is True
            and (ws / _VERDICT_REL).is_file())


def delivery_due(ws: Path | str, *, require_full: bool = False) -> dict:
    """The loop-exit delivery judgment — every loop exit runs this face.

    A mission owes a delivery when it is initialized (task_spec present)
    and no completed FULL delivery exists. ``require_full`` marks the
    refs-empty exits: the refs read already said no non-terminal claim
    remains, so a register that still shows open claims is a race the
    loop exit must not turn into a partial verdict (partial deliveries
    are the Stop interlock's face); such an exit stays unchanged.
    """
    ws = Path(ws)
    claims = _read_claims(ws)
    if claims is None:
        return {"due": False, "reason": "no-register", "claims": []}
    if not (ws / "task_spec.yaml").is_file():
        return {"due": False, "reason": "no-task-spec", "claims": []}
    terminal_ids = [str(c.get("id")) for c in claims
                    if c.get("id") and _status(c) in TERMINAL_STATUSES]
    open_ids = [str(c.get("id")) for c in claims
                if c.get("id") and _status(c) not in TERMINAL_STATUSES]
    if not terminal_ids and not open_ids:
        return {"due": False, "reason": "no-claims", "claims": []}
    if open_ids and require_full:
        return {"due": False, "reason": "open-claims", "claims": open_ids}
    if _delivered(ws):
        return {"due": False, "reason": "already-delivered", "claims": []}
    return {"due": True, "reason": "undelivered",
            "claims": open_ids or terminal_ids}


def deliver_loop_exit(ws: Path | str, trigger: str, *,
                      require_full: bool = False) -> dict:
    """The loop-exit delivery phase: judge, then deliver when due.

    Every loop exit calls this one shared face; a failure stays loud on
    stderr and never raises into the loop, so the exit reason is
    unchanged."""
    try:
        face = delivery_due(ws, require_full=require_full)
        if not face.get("due"):
            return {"status": "skipped", "reason": face.get("reason")}
        return deliver(ws, trigger=trigger)
    except (OSError, RecursionError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the exit stays loud
        print(f"[terminal_delivery] {trigger} FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return {"status": "failed",
                "reason": f"{type(exc).__name__}: {exc}"}


def _load_judge():
    """Load scripts/completion_gate.py under its shared unique name.

    The Stop shim and this face must share ONE module object (the judge
    is a pure function; the module-level warn dedupe stays process-wide).
    Delegates to the canonical by-path loader (get-or-create: the same
    name/path pair the Stop shim uses)."""
    from _hooks_path import load_module_by_path

    return load_module_by_path(
        "completion_gate_scripts",
        Path(__file__).resolve().parents[1] / "completion_gate.py")


def _judge(ws: Path) -> dict:
    """Invoke the completion judge on the delivered workspace."""
    oracle = {}
    path = ws / "task-oracle.yaml"
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            oracle = loaded
    except (OSError, yaml.YAMLError) as exc:
        return {"rc": None, "reason": f"oracle unreadable: "
                                      f"{type(exc).__name__}: {exc}"}
    oracle.setdefault("workspace_path", str(ws))
    try:
        rc, reason = _load_judge().judge(oracle)
    except (ImportError, OSError, SyntaxError, RecursionError, ValueError,
            KeyError, TypeError, AttributeError) as exc:  # the record carries the cause
        return {"rc": None, "reason": f"judge crashed: "
                                      f"{type(exc).__name__}: {exc}"}
    return {"rc": int(rc), "reason": str(reason)}


def _oracle_cadence(ws: Path, claim: str | None) -> dict:
    """Run the mechanical oracle channel so the task signal has its source.

    No armed cases -> the cadence's own no-op. A refusal is recorded
    (never a fabricated green). The client's convention is cwd ==
    workspace, so the run is cwd-pinned and restored here."""
    cases = ws / "oracle" / "cases"
    if not cases.is_dir() or not any(cases.glob("*.yaml")):
        return {"fired": False, "reason": "no_armed_cases"}
    cwd = os.getcwd()
    try:
        os.chdir(ws)
        import oracle_cadence
        return oracle_cadence.run_cadence(ws, claim=claim)
    except (ImportError, OSError, RecursionError, RuntimeError,
            yaml.YAMLError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the record carries the cause
        return {"fired": True, "ran": False,
                "reason": f"cadence_failed: {type(exc).__name__}: {exc}"}
    finally:
        os.chdir(cwd)


def _task_rows(ws: Path) -> list[dict]:
    """Record the task rollout rows for the terminal claims."""
    out = []
    for claim in _read_claims(ws) or []:
        cid = str(claim.get("id") or "")
        status = _status(claim)
        if not cid or status not in TERMINAL_STATUSES:
            continue
        try:
            result = reward.emit_unified_rows(ws, cid, status,
                                              lessons_before=set())
            out.append({"claim": cid, "status": status,
                        "task_rows": result.get("task_rows"),
                        "reason": result.get("reason")})
        except (RuntimeError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # the record carries the cause
            out.append({"claim": cid, "status": status,
                        "task_rows": 0,
                        "reason": f"{type(exc).__name__}: {exc}"})
    return out


def _loud(ws: Path, doc: dict) -> None:
    """The unified-log face: one row per register claim so the partial
    terminal state names the exact queue, not just a count."""
    try:
        import kunglao_log
        for claim in _read_claims(ws) or []:
            cid = str(claim.get("id") or "")
            if not cid:
                continue
            detail = {k: doc.get(k) for k in
                      ("schema", "status", "trigger", "partial", "reason")}
            detail["claim_status"] = _status(claim)
            detail["unresolved"] = (doc.get("verdict") or {}).get(
                "unresolved") or []
            kunglao_log.emit(
                ws, actor="terminal_delivery", action="terminal_delivery",
                claim=cid,
                detail=json.dumps(detail, ensure_ascii=False,
                                  sort_keys=True, default=str))
    except (ImportError, RuntimeError, OSError, RecursionError, ValueError,
            KeyError, TypeError, AttributeError) as exc:  # observability never blocks
        print(f"[terminal_delivery] log FAILED ({type(exc).__name__}: {exc})",
              file=sys.stderr)


def _base_doc(trigger: str, is_partial: bool, open_ids: list[str]) -> dict:
    return {
        "schema": SCHEMA,
        "trigger": str(trigger),
        "ts": utc_now_z(),
        "partial": is_partial,
        "status": "failed",
        "reason": None,
        "undelivered_claims": open_ids,
        "verdict": {"path": _VERDICT_REL.as_posix(), "written": False},
        "judge": {"rc": None, "reason": None},
        "oracle": None,
        "task_rows": [],
    }


def _write_verdict(ws: Path, verdict: dict, *, trigger: str,
                   is_partial: bool, open_ids: list[str], ts: str) -> dict:
    """Write the v11 verdict with the additive delivery marker."""
    analysis = verdict.get("analysis_verdict") or {}
    verdict.setdefault("delivery", {}).update({
        "trigger": str(trigger),
        "partial": is_partial,
        "undelivered_claims": open_ids,
        "ts": ts,
    })
    record = {
        "path": _VERDICT_REL.as_posix(),
        "written": False,
        "source": (verdict.get("_meta") or {}).get("source"),
        "schema_version": (verdict.get("_meta") or {}).get("schema_version"),
        "complete": bool(analysis.get("complete")),
        "correct": bool(analysis.get("correct")),
        "unresolved": list(analysis.get("unresolved") or []),
        "partial": is_partial,
    }
    try:
        atomic_write_text(
            ws / _VERDICT_REL,
            json.dumps(verdict, ensure_ascii=False, indent=2) + "\n")
        record["written"] = True
    except OSError as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def _skip_doc(trigger: str, claims: list[dict] | None) -> dict:
    return {"schema": SCHEMA, "trigger": str(trigger), "ts": utc_now_z(),
            "partial": False, "status": "skipped",
            "reason": "no-claims" if claims is not None else "no-register",
            "verdict": {"path": _VERDICT_REL.as_posix(), "written": False}}


def _finalize(ws: Path, doc: dict, is_partial: bool) -> None:
    if doc["verdict"]["written"]:
        doc["status"] = "partial" if is_partial else "delivered"
    else:
        doc["status"] = "failed"
        doc["reason"] = doc["verdict"].get("error") or "verdict not written"
    _write_terminal(ws, doc)
    _loud(ws, doc)


def deliver(ws: Path | str, *, trigger: str,
            partial: bool | None = None) -> dict:
    """Run the terminal delivery once. Returns the terminal record.

    Never raises into the loop/Stop faces: every phase is explicit and a
    failure is recorded (``status`` blocked/failed) plus one loud stderr
    line — an undelivered mission is visible, never silent."""
    ws = Path(ws)
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    claims = _read_claims(ws)
    if not claims:
        return _skip_doc(trigger, claims)
    face = undelivered(ws)
    open_ids = list(face.get("claims") or [])
    is_partial = bool(open_ids) if partial is None else bool(partial)
    doc = _base_doc(trigger, is_partial, open_ids)
    doc["oracle"] = (None if is_partial
                     else _oracle_cadence(ws, open_ids[0] if open_ids else None))
    try:
        import verdict_scorer
        verdict, err = verdict_scorer.score_workspace(ws)
    except (ImportError, OSError, RecursionError, yaml.YAMLError,
            ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the record carries the cause
        verdict, err = None, f"score_workspace crashed: " \
                             f"{type(exc).__name__}: {exc}"
    if verdict is None:
        doc.update(status="blocked", reason=str(err or "no verdict"))
        doc["judge"] = _judge(ws)
        _write_terminal(ws, doc)
        _loud(ws, doc)
        print(f"[terminal_delivery] BLOCKED ({trigger}): {doc['reason']}",
              file=sys.stderr)
        return doc
    doc["verdict"] = _write_verdict(ws, verdict, trigger=trigger,
                                    is_partial=is_partial,
                                    open_ids=open_ids, ts=doc["ts"])
    doc["judge"] = _judge(ws)
    # A partial delivery is NOT a task settlement: queued claims remain, so
    # no task row is settled here (terminal claims own their settlement
    # triggers). Only a full terminal delivery records the oracle signal.
    doc["task_rows"] = [] if is_partial else _task_rows(ws)
    _finalize(ws, doc, is_partial)
    if doc["status"] != "delivered":
        print(f"[terminal_delivery] {doc['status'].upper()} ({trigger}): "
              f"verdict written={doc['verdict']['written']} "
              f"judge_rc={doc['judge']['rc']} "
              f"unresolved={doc['verdict'].get('unresolved')} "
              f"undelivered={open_ids}", file=sys.stderr)
    return doc


def _write_terminal(ws: Path, doc: dict) -> None:
    try:
        atomic_write_text(
            ws / _TERMINAL_REL,
            json.dumps(doc, ensure_ascii=False, indent=2,
                       sort_keys=True) + "\n")
    except OSError as exc:
        # the delivery verdict is the contract; a failed terminal record is
        # still loud (the caller's stderr face) — never a silent success.
        print(f"[terminal_delivery] terminal record write FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
