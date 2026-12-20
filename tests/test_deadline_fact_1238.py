# -*- coding: utf-8 -*-
"""#1238 deadline-as-a-fact: the timeout outcome is a pure function of
(timer row, clock) — derivation at read, piggybacked physical landing,
and the hook-side overdue sweep. The accident matrix:

  1. loop alive            -> call_later fires (existing wiring, pinned
                              in test_timer_host_wiring_1001)
  2. loop dead, session alive -> the SubagentStop sweep settles
  3. everything dead, later restart -> the read face derives fired
     semantics with NO physical row; the censor holds; the first write
     face lands the fact
  4. attribution: env_anomaly (worker never reported) vs
     budget_too_small (worker was reporting) — direction quality is
     never auto-judged
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import rlvr.consolidated_ledger as ledger  # noqa: E402
import rlvr.rollout_timer as timer  # noqa: E402
import rlvr.rollout_timer_host as timer_host  # noqa: E402

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
DEADLINE = NOW + timedelta(minutes=30)
TS = timer._TS_FORMAT


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "analysis_state.txt").write_text("", encoding="utf-8")
    return ws


def _arm(ws: Path, rid: str = "r-1", claim: str = "C-1",
         base: float = 30.0) -> dict:
    return timer.arm(ws, rid, claim=claim, kind="claim",
                     difficulty="hard", now=NOW, base_estimate_min=base)


def _timer_rows(ws: Path) -> list[dict]:
    return ledger.read(ws, "telemetry",
                       schema_prefix=timer.TIMER_SCHEMA)


# ------------------------------------------------- the read-face fact

def test_derivation_presents_fired_without_landing(tmp_path):
    ws = _ws(tmp_path)
    _arm(ws)
    state = timer.timer_state(ws, "r-1", now=DEADLINE + timedelta(minutes=1))
    assert state["state"] == "fired"
    assert state["fired_ts"] == DEADLINE.strftime(TS)  # the logical point
    assert state["stop_reason"] == "deadline"
    assert state["excluded_from_strategy_learning"] is True
    # the read NEVER lands a row — one armed row only
    assert len(_timer_rows(ws)) == 1
    assert _timer_rows(ws)[0]["state"] == "armed"


def test_derivation_before_deadline_and_after_cancel_is_noop(tmp_path):
    ws = _ws(tmp_path)
    _arm(ws)
    state = timer.timer_state(ws, "r-1", now=NOW + timedelta(minutes=1))
    assert state["state"] == "armed"
    timer.cancel(ws, "r-1", now=NOW + timedelta(minutes=2), reason="early")
    state = timer.timer_state(ws, "r-1", now=DEADLINE + timedelta(minutes=1))
    assert state["state"] == "canceled"  # cancel semantics win, not fired
    assert "fired_ts" not in state


def test_cancel_lands_the_derived_fact_first(tmp_path):
    ws = _ws(tmp_path)
    _arm(ws)
    timer.cancel(ws, "r-1", now=DEADLINE + timedelta(minutes=1),
                 reason="round close")
    rows = _timer_rows(ws)
    assert [r["state"] for r in rows] == ["armed", "fired", "canceled"]
    fired = rows[1]
    assert fired["fired_ts"] == DEADLINE.strftime(TS)
    assert fired["excluded_from_strategy_learning"] is True
    # the canceled fold keeps the fired fact visible
    folded = timer.timer_state(ws, "r-1", now=NOW + timedelta(hours=1))
    assert folded["state"] == "canceled"
    assert folded["fired_ts"] == DEADLINE.strftime(TS)


def test_fire_lands_physically_on_a_derived_fact(tmp_path):
    ws = _ws(tmp_path)
    _arm(ws)
    fired = timer.fire(ws, "r-1", now=DEADLINE + timedelta(minutes=1))
    assert fired["fired"] is True
    assert fired["idempotent"] is False  # the physical landing
    rows = _timer_rows(ws)
    assert rows[-1]["state"] == "fired"
    assert rows[-1]["fired_ts"] == (DEADLINE + timedelta(minutes=1)
                                    ).strftime(TS)


# ------------------------------- the accident pin: censor with no fire

def test_round_close_censors_via_the_derived_fact_without_any_fire(
        tmp_path, monkeypatch):
    """Accident row 3: the loop died before the deadline, nothing ever
    fired — the round close still censors (derived fact) and the first
    write face (cancel) lands fired -> canceled."""
    ws = _ws(tmp_path)
    committed_id = "d-1238"
    timer_host.arm_for_dispatch(ws, "C-1", committed_id,
                                base_estimate_min=30.0, now=NOW)
    monkeypatch.setattr(timer_host, "_resolve_rollout_id",
                        lambda _ws, _claim: committed_id)
    receipt = timer_host.round_close_face(ws, {
        "claim": "C-1", "outcome": "completed",  # a late finish
        "duration_ms": 40 * 60000, "wall_s": 2400,
    }, now=DEADLINE + timedelta(minutes=10))
    assert receipt["censored"] is True
    assert receipt["learned"] is False
    rows = _timer_rows(ws)
    assert [r["state"] for r in rows] == ["armed", "fired", "canceled"]
    budget_rows = ledger.read(ws, "telemetry",
                              schema_prefix=timer.BUDGET_SCHEMA)
    # the strategic budget row never lands (censored); the timeout
    # coefficient learns only through the fire face / sweep
    assert budget_rows == []


# ------------------------------------------------------- the sweep face

def test_sweep_settles_only_overdue_entries(tmp_path):
    ws = _ws(tmp_path)
    rid_due, rid_future = "r-due", "r-future"
    timer.arm(ws, rid_due, claim="C-1", kind="claim", difficulty="hard",
              now=datetime.now(timezone.utc) - timedelta(minutes=60),
              base_estimate_min=30.0)
    timer.arm(ws, rid_future, claim="C-2", kind="claim", difficulty="hard",
              now=datetime.now(timezone.utc), base_estimate_min=30.0)
    real_now = datetime.now(timezone.utc)
    wake = {
        rid_due: {"rollout_id": rid_due,
                  "deadline_ts": (real_now - timedelta(minutes=1)
                                  ).strftime(TS), "claim": "C-1"},
        rid_future: {"rollout_id": rid_future,
                     "deadline_ts": (real_now + timedelta(minutes=30)
                                     ).strftime(TS), "claim": "C-2"},
    }
    (ws / "runs" / "rollout-timer-wake.json").write_text(
        json.dumps(wake), encoding="utf-8")

    receipts = timer_host.deadline_sweep_face(ws)
    assert [r["rollout_id"] for r in receipts] == [rid_due]
    assert receipts[0]["fired"] is True
    assert timer.timer_state(ws, rid_due)["state"] == "canceled"
    assert timer.timer_state(ws, rid_future)["state"] == "armed"
    # the sweep is idempotent: the settled entry cleared, the sweep
    # again settles nothing
    assert timer_host.deadline_sweep_face(ws) == []


# ------------------------------------------------------- the attribution

def test_attribution_env_anomaly_when_the_worker_never_reported(
        tmp_path):
    ws = _ws(tmp_path)
    _arm(ws, claim="C-1")
    (ws / "analysis_state.txt").write_text(
        "worker_id=w-1 | claim_id=C-1 | dispatched_at=1000 | tier=2\n",
        encoding="utf-8")
    receipt = timer_host.deadline_fire_face(ws, "r-1", now=DEADLINE)
    assert receipt["fired"] is True
    attr = receipt["attribution"]
    assert attr["cause"] == "env_anomaly"
    assert attr["worker_status_tails"]["w-1"] == ["<absent>"]


def test_attribution_budget_too_small_when_the_worker_was_reporting(
        tmp_path):
    ws = _ws(tmp_path)
    _arm(ws, claim="C-1")
    (ws / "facts").mkdir()
    (ws / "facts" / "F001.md").write_text("fact", encoding="utf-8")
    (ws / "analysis_state.txt").write_text(
        "worker_id=w-1 | claim_id=C-1 | dispatched_at=1000 | tier=2\n",
        encoding="utf-8")
    (ws / "runs" / "worker-status-w-1.md").write_text(
        "[00:01Z] step | status: tracing\n"
        "[00:02Z] step | status: tracing\n", encoding="utf-8")
    receipt = timer_host.deadline_fire_face(ws, "r-1", now=DEADLINE)
    attr = receipt["attribution"]
    assert attr["cause"] == "budget_too_small"
    assert "status: tracing" in attr["worker_status_tails"]["w-1"][-1]
    assert attr["facts_open"] == ["F001.md"]


def test_attribution_unattributed_when_no_worker_row_resolves(tmp_path):
    """The registry was rewritten/empty: the cause is never a silent
    guess (#1238 review fix) — it names the gap."""
    ws = _ws(tmp_path)
    _arm(ws, claim="C-1")
    receipt = timer_host.deadline_fire_face(ws, "r-1", now=DEADLINE)
    assert receipt["attribution"]["cause"] == "unattributed"
    assert receipt["attribution"]["worker_status_tails"] == {}


def test_sweep_survives_a_corrupt_deadline_entry(tmp_path):
    ws = _ws(tmp_path)
    real_now = datetime.now(timezone.utc)
    timer.arm(ws, "r-ok", claim="C-1", kind="claim", difficulty="hard",
              now=real_now - timedelta(minutes=31), base_estimate_min=30.0)
    (ws / "runs" / "rollout-timer-wake.json").write_text(
        json.dumps({
            "r-bad": {"rollout_id": "r-bad",
                      "deadline_ts": "not-a-timestamp", "claim": "C-9"},
            # a genuinely naive stamp: the aware-vs-naive comparison
            # raises inside the per-entry try (#1238 review fix)
            "r-naive": {"rollout_id": "r-naive",
                        "deadline_ts": real_now.strftime("%Y-%m-%dT%H:%M:%S"),
                        "claim": "C-2"},
            "r-ok": {"rollout_id": "r-ok",
                     "deadline_ts": (real_now - timedelta(minutes=1)
                                     ).strftime(TS), "claim": "C-1"},
        }), encoding="utf-8")
    receipts = timer_host.deadline_sweep_face(ws)
    # the corrupt and naive entries are skipped, never sink the sweep
    assert [r["rollout_id"] for r in receipts] == ["r-ok"]


def test_the_landed_fired_row_carries_the_attribution(tmp_path):
    ws = _ws(tmp_path)
    _arm(ws, claim="C-1")
    (ws / "analysis_state.txt").write_text(
        "worker_id=w-1 | claim_id=C-1 | dispatched_at=1000 | tier=2\n",
        encoding="utf-8")
    (ws / "runs" / "worker-status-w-1.md").write_text(
        "[00:01Z] step | status: tracing\n", encoding="utf-8")
    timer_host.deadline_fire_face(ws, "r-1", now=DEADLINE)
    rows = _timer_rows(ws)
    fired = [r for r in rows if r.get("state") == "fired"]
    assert len(fired) == 1
    assert fired[0]["attribution"]["cause"] == "budget_too_small"
    assert "facts_open" in fired[0]["attribution"]
