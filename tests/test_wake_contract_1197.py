# -*- coding: utf-8 -*-
"""tests/test_wake_contract_1197.py — the control-plane wake instrument.

The one-shot wake contract already exists (SubagentStop closure ->
``settle.appended`` / ``worker.completed``; fired deadline ->
``worker.reap-window``). This card instruments the DECISION loop around
it: one metric + klog row per decision turn, and a loud alarm when the
inter-turn gap exceeds five minutes while dispatchable work exists (or
when a wake event reaches its decision later than the bound). No
periodic mechanism is introduced.

Pinned here:
  (a) a SubagentStop-produced settle event consumes exactly ONE decision
      and wakes it inside the bound;
  (b) a duplicate delivery of the same row is a no-op;
  (c) a >5-minute inter-turn gap with a dispatchable claim alarms loudly
      (metric row + klog row);
  (d) a >5-minute gap with no dispatchable work stays silent;
  (e) the instrument schedules nothing (no cron / renewal surface).
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import event_loop  # noqa: E402
import round_closure  # noqa: E402
import wake_contract  # noqa: E402


def _decision_ws(tmp_path: Path) -> Path:
    """The event-loop decision fixture: one dispatchable OPEN claim and a
    seeded method-family prior (the real decide_chain requires support)."""
    ws = tmp_path / "wsd"
    (ws / "runs").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(
        "family: native-signature\nlane: binary\n"
        "verification_method: replay-evidence\n"
        "constraints:\n  dynamic_re: allowed\n"
        "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
        "    candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "PROVEN"},
            {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        ]}), encoding="utf-8")
    from rlvr import priors
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    return ws


def _metrics(ws: Path) -> list[dict]:
    path = ws / wake_contract.METRICS_REL
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _klog_actions(ws: Path) -> list[str]:
    out: list[str] = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return out
    for path in sorted(logs.glob("kunglao-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                out.append(str(row.get("action") or ""))
    return out


def _events(ws: Path) -> dict:
    return json.loads((ws / "runs" / ".event-loop.json").read_text(
        encoding="utf-8"))


def _stub_executors() -> dict:
    return {a: (lambda w, a, s: None) for a in event_loop.ACTION_SPACE}


# ------------------------------------------------------------------ (a)+(b)
def test_subagent_stop_produces_exactly_one_decision_within_the_bound(
        tmp_path, monkeypatch):
    """A completed worker (the real SubagentStop producer seam) wakes the
    decision loop once, inside DECISION_GAP_ALARM_MIN; the duplicate
    delivery of the same row produces no second decision. The stop's
    loop-visible wake event is worker.completed (the sweep settles
    nothing — settlement books through the gate)."""
    ws = _decision_ws(tmp_path)
    # The closure emits with the real producer seam; its event row is
    # stamped two minutes before the measured decision turn.
    stop_ts = "2026-12-12T00:00:00Z"
    monkeypatch.setattr(event_loop, "_now", lambda: stop_ts)
    round_closure.emit_loop_events(ws, {"claim": "C-002",
                                        "attempt_id": "a-1",
                                        "step_id": "s-1",
                                        "outcome": "DONE"},
                                   "sess-1197")
    # The loop decides two minutes later (the worst case inside the bound).
    monkeypatch.setattr(wake_contract, "_now", lambda: datetime(
        2026, 12, 12, 0, 2, 0, tzinfo=timezone.utc))
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    emitter = event_loop.EventEmitter(ws)
    event = event_loop.iter_pending(ws)[0]
    assert event["kind"] == "worker.completed"
    assert asyncio.run(event_loop._mdp_step(
        ws, event, state, policy, emitter, _stub_executors())) is None
    rows = [r for r in _metrics(ws) if r["kind"] == "decision_turn"]
    assert len(rows) == 1, "one consumed wake = one decision turn"
    assert rows[0]["source"] == "worker.completed"
    assert rows[0]["wake_latency_s"] == 120.0
    assert rows[0]["alarm"] is False
    # duplicate delivery of the same file row: no second decision, no row
    assert asyncio.run(event_loop._mdp_step(
        ws, event, state, policy, emitter, _stub_executors())) is None
    assert len([r for r in _metrics(ws) if r["kind"] == "decision_turn"]) == 1
    assert "decision_turn" in _klog_actions(ws)


# --------------------------------------------------------------------- (c)
def test_gap_over_five_minutes_with_work_alarms_loudly(tmp_path):
    """6 minutes between decision turns with a dispatchable claim: the
    turn asserts the alarm AND lands both faces (metric row + klog)."""
    ws = _decision_ws(tmp_path)
    base = datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)
    wake_contract.record_turn(ws, source="decide", dispatchable=1, now=base)
    row = wake_contract.record_turn(
        ws, source="decide", dispatchable=1, now=base + timedelta(minutes=6))
    assert row["gap_s"] == 360.0
    assert row["alarm"] is True and "gap" in row["alarm_reasons"]
    rows = _metrics(ws)
    assert [r["kind"] for r in rows] == [
        "decision_turn", "decision_turn", "gap_alarm"]
    assert rows[-1]["gap_s"] == 360.0 and rows[-1]["dispatchable"] == 1
    assert "wake_gap_alarm" in _klog_actions(ws)
    assert wake_contract.DECISION_GAP_ALARM_MIN == 5


# --------------------------------------------------------------------- (d)
def test_gap_without_dispatchable_work_stays_silent(tmp_path):
    ws = _decision_ws(tmp_path)
    base = datetime(2026, 12, 12, 0, 0, 0, tzinfo=timezone.utc)
    wake_contract.record_turn(ws, source="decide", dispatchable=0, now=base)
    row = wake_contract.record_turn(
        ws, source="decide", dispatchable=0, now=base + timedelta(minutes=6))
    assert row["alarm"] is False
    assert [r["kind"] for r in _metrics(ws)] == [
        "decision_turn", "decision_turn"]


def test_wake_latency_over_the_bound_alarms(tmp_path):
    """A consumed wake event that reaches its decision later than the
    bound is the same failure measured from the event's own clock."""
    ws = _decision_ws(tmp_path)
    now = datetime(2026, 12, 12, 0, 10, 0, tzinfo=timezone.utc)
    row = wake_contract.record_turn(
        ws, source="worker.completed", event_ts="2026-12-12T00:04:00Z",
        dispatchable=0, now=now)
    assert row["wake_latency_s"] == 360.0
    assert row["alarm"] is True and "wake_latency" in row["alarm_reasons"]


# --------------------------------------------------------------------- (e)
def test_the_instrument_schedules_nothing(tmp_path):
    """The wake instrument adds no periodic mechanism: no cron surface,
    no renewal, no tick. (A13's no-auto-renew guard stays the owner.)"""
    source = (ROOT / "scripts" / "wake_contract.py").read_text(
        encoding="utf-8")
    for forbidden in ("CronCreate", "CronDelete", "cron", "call_later",
                      "asyncio"):
        assert forbidden not in source, (
            f"wake_contract must not introduce {forbidden!r} — the retired "
            "heartbeat/cron stack stays retired")
