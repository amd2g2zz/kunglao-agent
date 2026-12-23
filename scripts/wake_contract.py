#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wake_contract.py — enforce the EXISTING one-shot wake contract.

The one-shot wake sources already exist on the event-wakeup topology:

  - a completed worker: the SubagentStop closure emits
    ``settle.appended`` / ``worker.completed`` (hooks/round_closure.py);
  - a fired deadline: ``event_loop._fire_due_timer`` emits
    ``worker.reap-window`` and renames the contract to ``.fired``.

This module instruments the DECISION loop around those sources and adds
NO mechanism of its own: it schedules nothing, renews nothing and keeps
no periodic state. Each decision turn appends ONE ``decision_turn``
metric row plus the canonical klog row; when the inter-turn gap exceeds
``DECISION_GAP_ALARM_MIN`` while dispatchable work exists (or when a
consumed wake event reaches its decision later than the same bound) it
also appends a ``gap_alarm`` metric row and emits ``wake_gap_alarm``.

The two faces are deliberately separate: the metric row is the
append-only measurement (``runs/.wake-metrics.jsonl``), the canonical
klog row is the operator-facing event stream.

Fail-open boundary: the instrument is telemetry and MUST never kill the
decision loop — every I/O failure degrades to ONE canonical warn.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from kunglao_log import emit as _klog_emit, warn
from liveness_policy import DECISION_GAP_ALARM_MIN

#: the alarm bound (seconds); the issue's acceptance is a >5-minute
#: inter-turn gap while work exists. One source: liveness_policy.
WAKE_LATENCY_ALARM_S = DECISION_GAP_ALARM_MIN * 60.0
CADENCE_SCHEMA = "decision-cadence/1"
METRIC_SCHEMA = "wake-metric/1"
CADENCE_REL = Path("runs") / ".decision-cadence.json"
METRICS_REL = Path("runs") / ".wake-metrics.jsonl"

#: the one-shot wake sources this instrument measures (both are
#: producer-side facts, never fabricated here).
WAKE_EVENT_KINDS = ("settle.appended", "worker.completed",
                    "worker.reap-window")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def _parse_ts(raw) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _read_cadence(ws: Path) -> dict:
    try:
        doc = json.loads((ws / CADENCE_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _append_metric(ws: Path, row: dict) -> None:
    try:
        path = ws / METRICS_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        warn("wake_metric", f"{type(exc).__name__}: {exc}")


def _write_cadence(ws: Path, row: dict) -> None:
    try:
        path = ws / CADENCE_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(row, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        warn("wake_cadence", f"{type(exc).__name__}: {exc}")


def _judge_turn(prior_ts: datetime | None, moment: datetime,
                event_moment: datetime | None,
                dispatchable: int) -> tuple[float | None, float | None,
                                            list[str]]:
    """The contract math: prior-decision gap and event->decision latency
    against the bound. The gap only alarms while dispatchable work
    exists; a wake event's latency alarms on its own (the event IS the
    work that waited)."""
    gap_s = None
    if prior_ts is not None:
        gap_s = max(0.0, (moment - prior_ts).total_seconds())
    latency_s = None
    if event_moment is not None:
        latency_s = max(0.0, (moment - event_moment).total_seconds())
    reasons: list[str] = []
    if gap_s is not None and gap_s > WAKE_LATENCY_ALARM_S \
            and int(dispatchable or 0) > 0:
        reasons.append("gap")
    if latency_s is not None and latency_s > WAKE_LATENCY_ALARM_S:
        reasons.append("wake_latency")
    return gap_s, latency_s, reasons


def _emit_faces(ws: Path, row: dict, reasons: list[str]) -> None:
    try:
        _klog_emit(
            ws, actor="event_loop", action="decision_turn",
            detail=json.dumps({"source": row["source"],
                               "gap_s": row["gap_s"],
                               "wake_latency_s": row["wake_latency_s"],
                               "dispatchable": row["dispatchable"]},
                              ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError,
            RuntimeError) as exc:
        # telemetry never gates the loop (emit seam injectable in tests)
        warn("wake_turn_emit", f"{type(exc).__name__}: {exc}")
    if not reasons:
        return
    _append_metric(ws, dict(row, kind="gap_alarm", reasons=reasons))
    try:
        _klog_emit(
            ws, actor="event_loop", action="wake_gap_alarm",
            detail=f"gap_s={row['gap_s']}; "
                   f"wake_latency_s={row['wake_latency_s']}; "
                   f"dispatchable={row['dispatchable']}; "
                   f"source={row['source']}; "
                   f"reasons={','.join(reasons)}")
    except (OSError, ValueError, KeyError, TypeError,
            RuntimeError) as exc:
        # telemetry never gates (emit seam injectable in tests)
        warn("wake_alarm_emit", f"{type(exc).__name__}: {exc}")


def record_turn(ws: Path | str, *, source: str,
                event_ts: str | None = None, dispatchable: int = 0,
                now: datetime | None = None) -> dict:
    """Record ONE decision turn and judge the wake contract.

    ``source`` names the consumed event kind (or ``decide`` for the
    per-turn face). ``event_ts`` is the wake event's own timestamp when
    the turn consumed one. Returns the decision-turn row; the alarm is
    mirrored into a second metric row plus the ``wake_gap_alarm`` klog
    row."""
    ws = Path(ws)
    moment = now or _now()
    prior = _read_cadence(ws)
    gap_s, latency_s, reasons = _judge_turn(
        _parse_ts(prior.get("last_decision_ts")), moment,
        _parse_ts(event_ts), dispatchable)
    row = {
        "schema": METRIC_SCHEMA,
        "ts": _iso(moment),
        "kind": "decision_turn",
        "source": str(source or ""),
        "dispatchable": int(dispatchable or 0),
        "gap_s": None if gap_s is None else round(gap_s, 3),
        "wake_latency_s": None if latency_s is None else round(latency_s, 3),
        "prior_decision_ts": prior.get("last_decision_ts"),
        "alarm": bool(reasons),
        "alarm_reasons": reasons,
    }
    _append_metric(ws, row)
    _emit_faces(ws, row, reasons)
    _write_cadence(ws, {
        "schema": CADENCE_SCHEMA,
        "last_decision_ts": row["ts"],
        "last_source": row["source"],
        "decision_count": int(prior.get("decision_count") or 0) + 1,
    })
    return row


def record_event_turn(ws: Path | str, event: dict,
                      dispatchable: int) -> None:
    """The loop-body seam: one decision turn for a consumed event.
    Never raises — the instrument must not gate the decision step."""
    try:
        record_turn(ws, source=str(event.get("kind") or ""),
                    event_ts=event.get("ts"),
                    dispatchable=dispatchable)
    except (OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        # telemetry never gates the step (narrowed: the turn body is
        # cadence read/judge + internally-caged metric/emit/write faces)
        warn("wake_turn", f"{type(exc).__name__}: {exc}")
