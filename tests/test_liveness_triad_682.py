# -*- coding: utf-8 -*-
"""tests/test_liveness_triad_682.py — the #682 scheduler liveness triad.

Three defects, three fixes + one regression pin:

  a) cadence_advisor.active_workers had NO freshness cut — a killed
     worker leaves an in-progress status tail whose stale mtime still
     counted as busy, pinning the advisor at FLOOR_MIN forever (live
     evidence: C006/C019; 94% of fires in [4,6] min over 156 ticks).
  b) heartbeat_touch seeded last_tick_ts from activity_ts (setdefault)
     — tool activity then masquerades as a tick for every last_tick_ts
     reader (monitor M5.2, external_kicker tick_fresh, resume). The tick
     stream is cron-owned; the activity stream is observation-only.
  c) the liveness dispatch gate (worker_budget_sinks.check_heartbeat_alive)
     and WORKGUARD (workguard.actionable_set) each demanded the other's
     precondition: dispatch REJECT (liveness) <-> turn-exit BLOCK
     (workguard). The fix shares the GATE'S OWN verdict as a workguard
     wall: a dead heartbeat walls the actionable set (legal sleep), so
     the retry loop cannot form.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from _factories import write_claims_register, write_worker_status

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
HOOKS = ROOT / "hooks"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import cadence_advisor as ca  # noqa: E402
import workguard  # noqa: E402

import worker_budget_sinks as wbs  # noqa: E402 (hooks/ on pytest pythonpath)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _mk_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    write_claims_register(ws, [{"id": "C-1", "status": "OPEN",
                                "statement": "probe C-1"}])
    return ws


def _write_hb(ws: Path, state: dict) -> Path:
    p = ws / "runs" / ".heartbeat.json"
    p.write_text(json.dumps(state), encoding="utf-8")
    return p


def _load_touch_hook():
    name = "heartbeat_touch_hook_682"
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            name, HOOKS / "heartbeat_touch.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod


# ===========================================================================
# a) zombie workers must not pin the cadence at the floor
# ===========================================================================

def test_zombie_worker_does_not_pin_cadence_at_floor(tmp_path):
    """An in-progress status tail whose mtime aged past the freshness
    cut is a zombie: excluded from active_workers, and the advisor steps
    UP (quiet) instead of pinning at FLOOR_MIN."""
    ws = _mk_ws(tmp_path)
    write_worker_status(ws, "C006", "in-progress", age_min=30)  # zombie
    assert ca.active_workers(ws) == [], "stale in-progress tail still counted"
    outs = [ca.advise(ws) for _ in range(3)]
    out = outs[-1]
    assert out["evaluation_due"] is True
    assert out["recommended_interval_min"] == 10  # quiet: 5 -> +5
    assert "busy" not in out["reason"], out["reason"]
    assert out["sources"]["workers"] == []


def test_fresh_worker_still_counts_busy(tmp_path):
    """The freshness cut must not blind the advisor to LIVE workers."""
    ws = _mk_ws(tmp_path)
    write_worker_status(ws, "C006", "in-progress")  # fresh mtime
    assert ca.active_workers(ws) == ["C006"]
    outs = [ca.advise(ws) for _ in range(3)]
    out = outs[-1]
    assert "busy" in out["reason"], out["reason"]
    assert out["recommended_interval_min"] == 5  # floor via busy
    assert out["sources"]["workers"] == ["C006"]


# ===========================================================================
# b) tool activity must never seed / advance the tick signal
# ===========================================================================




def _stale_hb_state() -> dict:
    then = _now() - timedelta(hours=2)
    return {"started_ts": _iso(then), "interval_min": 5,
            "last_tick_ts": _iso(then), "loop_registered": True,
            "tick_history": [_iso(then), _iso(then + timedelta(minutes=5))]}


def test_liveness_and_workguard_do_not_mutually_block(tmp_path):
    """Targeted repro of the #682(c) deadlock: stale heartbeat + OPEN
    claim. The gate rejects every dispatch AND workguard must NOT demand
    one — the liveness wall makes legal sleep, so the loop
    'dispatch REJECT -> stop BLOCK -> retry' cannot form."""
    ws = _mk_ws(tmp_path)
    state_path = ws / "analysis_state.txt"
    state_path.write_text("{}", encoding="utf-8")
    _write_hb(ws, _stale_hb_state())
    alive, _msg = wbs.check_heartbeat_alive(state_path)
    assert alive is False, "the repro premise: the gate rejects dispatches"
    res = workguard.actionable_set(ws)
    assert res["claims"] == [], (
        f"workguard still demands a dispatch the gate would reject: {res}")
    assert res["legal_sleep"] is True, res
    assert any(w["wall"] == "liveness" for w in res["walls"]), res


def test_check_heartbeat_alive_listening_verdict(tmp_path):
    """The gate's authority is the event loop: a LIVE listener passes,
    an un-registered workspace rejects with the register guidance."""
    import event_loop
    ws = _mk_ws(tmp_path)
    state_path = ws / "analysis_state.txt"
    state_path.write_text("{}", encoding="utf-8")
    ok, msg = wbs.check_heartbeat_alive(state_path)
    assert ok is False and "register" in msg
    event_loop.register_listener(ws, session="triad-t")
    ok, msg = wbs.check_heartbeat_alive(state_path)
    assert ok is True, msg


def test_live_listener_does_not_wall(tmp_path):
    """A live listener never produces the LIVENESS wall."""
    import event_loop
    ws = _mk_ws(tmp_path)
    write_claims_register(ws, [{"id": "C-001", "status": "OPEN"}])
    event_loop.register_listener(ws, session="triad-w")
    now = _now()
    res = workguard.actionable_set(ws, now=now)
    walls = res.get("walls") or []
    assert not [w for w in walls if w.get("wall") == "liveness"], walls


def test_unarmed_ws_keeps_prior_workguard_behavior(tmp_path):
    """An un-armed workspace still produces the LIVENESS wall (the
    dispatch refusal semantics survive the topology swap)."""
    ws = _mk_ws(tmp_path)
    res = workguard.actionable_set(ws, now=_now())
    walls = res.get("walls") or []
    assert any(w.get("wall") == "liveness" for w in walls), walls
