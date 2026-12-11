# -*- coding: utf-8 -*-
"""Envelope settle face + per-dispatch deadline timers.

Three behaviours are pinned here, written before the implementation:

  1. SETTLE FACE — a leaked ``analysis_state.txt [active_workers]`` row
     (worker terminal hook never fired) must be clearable by a sanctioned
     command that also writes the ``envelope_timeout`` terminal row and
     runs the timeout triage. After one settle the admission gate passes.
  2. DEATH-AWARE RECONCILE — a worker whose status file is silent beyond
     ``liveness_policy.DEAD_WORKER_MINUTES`` must not count as active when
     ``[active_workers]`` is rebuilt from ground truth.
  3. TIMER COVERAGE — every registered worker dispatch arms a one-shot
     rollout-timer row, including non-claim-transition dispatches
     (redteam / remediation / probe); the worker terminal path cancels it;
     the published id is accepted by ``rollout_timer_wake.py --wake``.
     Claim-transition dispatches keep their single timer (no double-arm).

Integration tier: tmp-path file fixtures; the wake face runs as a
subprocess because that CLI IS the production wake entrypoint.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import reconcile_workers as rw  # noqa: E402
import worker_budget_core as wbc  # noqa: E402
import worker_budget_gates as wbg  # noqa: E402
import worker_budget_sinks as sinks  # noqa: E402
import rlvr.consolidated_ledger as ledger  # noqa: E402
import rlvr.rollout_timer as rollout_timer  # noqa: E402
import rlvr.rollout_timer_host as timer_host  # noqa: E402

NOW_EPOCH = 1_000_000.0
NOW_DT = datetime.fromtimestamp(NOW_EPOCH, tz=timezone.utc)
NOW_DT_ISO = NOW_DT.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- helpers

def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "analysis_state.txt").write_text(
        "[active_workers]\n[/active_workers]\n", encoding="utf-8")
    return ws


def _worker_line(worker_id: str, claim: str = "C-001",
                 dispatched_at: int = 999_000, tier: int = 1) -> str:
    return (f"worker_id={worker_id} | claim_id={claim} | "
            f"dispatched_at={dispatched_at} | tier={tier} | tools=grep")


def _write_workers(ws: Path, lines: list[str]) -> None:
    (ws / "analysis_state.txt").write_text(
        "[active_workers]\n" + "\n".join(lines) + "\n[/active_workers]\n",
        encoding="utf-8")


def _active_ids(ws: Path) -> set[str]:
    ids: set[str] = set()
    in_seg = False
    for line in (ws / "analysis_state.txt").read_text(
            encoding="utf-8").splitlines():
        if line.strip() == "[active_workers]":
            in_seg = True
            continue
        if line.strip() == "[/active_workers]":
            break
        if in_seg and "worker_id=" in line:
            ids.add(line.strip().split("worker_id=", 1)[1].split(" |", 1)[0])
    return ids


def _gate(ws: Path):
    return wbg.check_tier_envelope(
        {"workspace": str(ws), "state": ws / "analysis_state.txt"},
        tier=1, now=NOW_EPOCH)


def _log_rows(ws: Path, action: str) -> list[dict]:
    out: list[dict] = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return out
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("action") == action:
                out.append(row)
    return out


def _timer_rows(ws: Path) -> list[dict]:
    return ledger.read(ws, "telemetry",
                       schema_prefix=rollout_timer.TIMER_SCHEMA)


def _wake_map(ws: Path) -> dict:
    p = ws / "runs" / "rollout-timer-wake.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


def _write_status(ws: Path, stem: str, status: str,
                  age_s: int = 0) -> Path:
    runs = ws / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    p = runs / f"worker-status-{stem}.md"
    p.write_text(f"[00:00Z] step | status: {status}\n", encoding="utf-8")
    if age_s:
        stamp = time.time() - age_s
        os.utime(p, (stamp, stamp))
    return p


# ---------------------------------------------- 1. the sanctioned settle face

def test_leaked_row_is_settled_once_and_the_gate_passes(tmp_path):
    """The live-run shape: a registered worker with no terminal hook, wall
    far past its tier envelope, calls=0. The gate rejects; one settle call
    clears the ledger the gate reads, and the terminal/triage row lands."""
    ws = _ws(tmp_path)
    _write_workers(ws, [_worker_line("w1796912857", "C-006",
                                     dispatched_at=996_011, tier=1)])

    ok, msg = _gate(ws)
    assert not ok, "a T1 worker 3989s into a 600s envelope must REJECT"
    assert "w1796912857" in msg and "TIMEOUT" in msg
    assert "--settle-over-envelope" in msg, (
        f"the gate reason must name the sanctioned command: {msg}")

    receipts = rw.settle_workers(ws, over_envelope=True, now=NOW_EPOCH)
    assert [r["worker"] for r in receipts] == ["w1796912857"]
    # the admission gate already landed the one terminal row on its reject;
    # settle must reuse the dedupe mark, never duplicate the row.
    assert receipts[0]["terminal_row_emitted"] is False
    assert receipts[0]["triage"]["verdict"] == "granularity_fault"

    ok2, msg2 = _gate(ws)
    assert ok2, f"admission must pass after one settle: {msg2}"
    assert _active_ids(ws) == set()

    timeout_rows = _log_rows(ws, "envelope_timeout")
    assert len(timeout_rows) == 1, timeout_rows
    detail = json.loads(timeout_rows[0]["detail"])
    assert detail["worker"] == "w1796912857"
    assert detail["over"][0]["dim"] == "wall_s"

    settle_rows = _log_rows(ws, "worker_settled")
    assert len(settle_rows) == 1, settle_rows
    settle_detail = json.loads(settle_rows[0]["detail"])
    assert settle_detail["schema"] == "worker-settle/1"
    assert settle_detail["triage"]["memory_landing"] == "sizing_record"
    assert settle_detail["artifacts"] == 0


def test_settle_by_explicit_worker_id_clears_without_an_overrun(tmp_path):
    """--settle <id> is explicit: an in-envelope zombie is still clearable,
    and the terminal row honestly reports no exceeded dimension."""
    ws = _ws(tmp_path)
    _write_workers(ws, [_worker_line("w-zombie", "C-007",
                                     dispatched_at=999_900, tier=1)])
    receipts = rw.settle_workers(ws, ["w-zombie"], now=NOW_EPOCH)
    assert len(receipts) == 1
    assert receipts[0]["over"] == []
    assert receipts[0]["wall_s"] == pytest.approx(100.0)
    assert receipts[0]["terminal_row_emitted"] is True
    assert _active_ids(ws) == set()
    assert len(_log_rows(ws, "envelope_timeout")) == 1
    assert len(_log_rows(ws, "worker_settled")) == 1


def test_settle_leaves_other_worker_rows_intact(tmp_path):
    ws = _ws(tmp_path)
    _write_workers(ws, [
        _worker_line("w-over", "C-001", dispatched_at=996_011, tier=1),
        _worker_line("w-fresh", "C-002", dispatched_at=999_990, tier=1),
    ])
    receipts = rw.settle_workers(ws, over_envelope=True, now=NOW_EPOCH)
    assert [r["worker"] for r in receipts] == ["w-over"]
    assert _active_ids(ws) == {"w-fresh"}


def test_settle_with_no_match_is_a_clean_no_op(tmp_path):
    ws = _ws(tmp_path)
    assert rw.settle_workers(ws, over_envelope=True, now=NOW_EPOCH) == []
    assert rw.settle_workers(ws, ["absent"], now=NOW_EPOCH) == []


def test_the_envelope_reject_guidance_names_the_command():
    fix = sinks.REJECT_FIXES["envelope"]["additionalContext"]
    assert "reconcile_workers.py" in fix
    assert "--settle-over-envelope" in fix
    assert "--settle <worker_id>" in fix


# ------------------------------------------- 2. death-aware reconcile rebuild

def test_reconcile_drops_a_dead_in_progress_status(tmp_path):
    """Silence beyond DEAD_WORKER_MINUTES = gone (the #11 death line): the
    rebuilt ledger must not resurrect the slot."""
    ws = _ws(tmp_path)
    _write_status(ws, "w-dead", "in-progress", age_s=3 * 3600)
    assert rw.reconcile_workers(ws) == 0
    assert _active_ids(ws) == set()


def test_reconcile_keeps_a_fresh_in_progress_status(tmp_path):
    ws = _ws(tmp_path)
    _write_status(ws, "w-live", "in-progress", age_s=0)
    assert rw.reconcile_workers(ws) == 1
    assert _active_ids(ws) == {"worker-status-w-live"}


def test_reconcile_clears_a_leaked_row_with_no_status_file(tmp_path):
    """The exact live-run deadlock: the row exists only in the cache, no
    status file ever existed. Reconcile rewrites the SAME ledger the
    admission gate reads, so the gate passes afterwards."""
    ws = _ws(tmp_path)
    _write_workers(ws, [_worker_line("w-leaked", "C-006",
                                     dispatched_at=996_011, tier=1)])
    ok, _ = _gate(ws)
    assert not ok
    assert rw.reconcile_workers(ws) == 0
    ok2, msg2 = _gate(ws)
    assert ok2, msg2


def test_reconcile_drops_a_dead_plan_only_worker(tmp_path):
    ws = _ws(tmp_path)
    plan = ws / "runs" / "plan-C009.md"
    plan.write_text("goal: x\n", encoding="utf-8")
    old = time.time() - 3 * 3600
    os.utime(plan, (old, old))
    assert rw.reconcile_workers(ws) == 0
    assert _active_ids(ws) == set()


# ------------------------------------- 3. per-dispatch one-shot timer coverage

def test_registration_arms_a_timer_for_a_non_rollout_dispatch(tmp_path):
    ws = _ws(tmp_path)
    receipt = timer_host.arm_for_registration(
        ws, worker_id="kunglao-redteam", claim="C-001",
        dispatched_at=1000, dispatch_rollout_id="d-not-committed",
        method_family="static", base_estimate_min=10.0, now=NOW_DT)
    assert receipt["skipped"] is False
    rows = _timer_rows(ws)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["rollout_id"] == timer_host.worker_rollout_id(
        "kunglao-redteam", 1000)
    assert row["claim"] == "C-001"
    assert row["kind"] == "static"
    assert row["state"] == "armed"
    assert row["base_min"] == 10.0
    assert row["budget_min"] == 15.0  # policy floor
    assert row["rollout_id"] in _wake_map(ws)


def test_registration_skips_an_already_armed_dispatch_timer(tmp_path):
    """Claim-transition arming stays as-is: when the dispatch ledger id
    already owns an armed row, the registration face adds NO second timer."""
    ws = _ws(tmp_path)
    rollout_timer.arm(ws, "d-committed", claim="C-001", kind="claim",
                      difficulty="hard", now=NOW_DT)
    receipt = timer_host.arm_for_registration(
        ws, worker_id="kunglao-worker", claim="C-001", dispatched_at=1000,
        dispatch_rollout_id="d-committed", base_estimate_min=10.0,
        now=NOW_DT)
    assert receipt["skipped"] is True
    rows = _timer_rows(ws)
    assert len(rows) == 1, f"double-arm detected: {rows}"
    assert rows[0]["rollout_id"] == "d-committed"


def test_terminal_cancels_the_registration_timer(tmp_path):
    ws = _ws(tmp_path)
    timer_host.arm_for_registration(
        ws, worker_id="kunglao-redteam", claim="C-001", dispatched_at=1000,
        dispatch_rollout_id="d-not-committed", base_estimate_min=30.0,
        now=NOW_DT)
    rid = timer_host.worker_rollout_id("kunglao-redteam", 1000)
    receipts = timer_host.cancel_worker_timers(
        ws, worker_id="kunglao-redteam", claim="C-001", dispatched_at=1000)
    assert [r["rollout_id"] for r in receipts] == [rid]
    state = rollout_timer.timer_state(ws, rid)
    assert state["state"] == "canceled"
    assert rid not in _wake_map(ws)


def test_the_wake_cli_accepts_the_registration_id(tmp_path):
    ws = _ws(tmp_path)
    timer_host.arm_for_registration(
        ws, worker_id="kunglao-redteam", claim="C-001", dispatched_at=1000,
        dispatch_rollout_id="d-not-committed", base_estimate_min=10.0,
        now=NOW_DT)
    row = _timer_rows(ws)[0]
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "rollout_timer_wake.py"), str(ws),
         "--wake", row["rollout_id"], "--now", row["deadline_ts"]],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    receipt = json.loads(proc.stdout)
    assert receipt["rollout_id"] == row["rollout_id"]
    assert receipt["stop"]["stop_reason"] == "deadline"
    assert receipt["canceled"] is True


def test_the_register_site_helper_arms_and_the_terminal_helper_cancels(tmp_path):
    """The production composition at the hooks/worker_budget_sinks.py call
    sites: the register helper derives the tier budget (T2 -> 30 min base)
    and the terminal helper cancels the derived id."""
    ws = _ws(tmp_path)
    paths = {"workspace": str(ws), "state": ws / "analysis_state.txt"}
    entry = {"worker_id": "w-9", "claim_id": "C-001",
             "dispatched_at": 1000, "tier": 2, "tools": ["grep"]}
    wbc.register_dispatch_worker(paths, entry, None, None)
    assert _active_ids(ws) == {"w-9"}
    row = _timer_rows(ws)[0]
    assert row["base_min"] == 30.0
    wbc._cancel_registration_timer(paths, entry)
    rid = timer_host.worker_rollout_id("w-9", 1000)
    assert rollout_timer.timer_state(ws, rid)["state"] == "canceled"


def test_tier_wall_minutes_single_sources_the_gate_table():
    assert wbc._tier_wall_minutes(1) == 10.0
    assert wbc._tier_wall_minutes(2) == 30.0
    assert wbc._tier_wall_minutes(3) == 90.0
    assert wbc._tier_wall_minutes(9) is None
