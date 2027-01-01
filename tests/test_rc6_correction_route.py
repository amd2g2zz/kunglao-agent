# -*- coding: utf-8 -*-
"""tests/test_rc6_correction_route.py — the mechanical correction route
and the step-failure producer.

The route rules a monitor.stale stall on the state plane: an
environment anomaly on the in-flight dispatch (a known active worker's
status file absent — the environment never let it report) holds the
replan and lets the open chain continue; every other cause is a
genuine direction stall and routes to the planner's full replan (the
resample leg). The step-failure producer emits exactly once per
0->failing transition over the micro bank's signed-step credits, the
same rising-edge discipline the stale producer uses.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import event_loop as el  # noqa: E402
import planner_handler  # noqa: E402


@pytest.fixture()
def ws(tmp_path):
    w = tmp_path / "ws"
    w.mkdir()
    (w / "runs").mkdir()
    planner_handler.bind_workspace(w)
    return w


def _open_chain_with_worker(monkeypatch, w: Path, claim: str = "C-1",
                            status_file: bool = False) -> None:
    """An open rollout chain on ``claim`` (the chain ledger's folded
    open view — the route reads the open chain, never a relay) + a
    dispatched worker row (the attribution snapshot's surface)."""
    from rlvr import consolidated_ledger as cl
    from rlvr import learning_seal as seal
    cl.append(w, "chains", seal.sign_row({
        "schema": "rollout-chain/1", "chain_id": "rl-1", "ts":
        "2026-12-01T00:00:00Z", "claim": claim, "family": "aes-kdf",
        "action": "dispatch", "params_effective": {}, "dispatch_id":
        "d-1", "agent": "kunglao-worker", "status": "open"}))
    (w / "analysis_state.txt").write_text(
        f"worker_id=w-1 | claim_id={claim} | dispatched_at=1000 | tier=2\n",
        encoding="utf-8")
    if status_file:
        (w / "runs" / "worker-status-w-1.md").write_text(
            "[00:01Z] step | status: tracing\n", encoding="utf-8")


def _register(w: Path, claim: str, status: str) -> None:
    (w / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": claim, "status": status}]}),
        encoding="utf-8")


class TestCorrectionRoute:
    def test_env_anomaly_routes_to_retry(self, ws, monkeypatch):
        _open_chain_with_worker(monkeypatch, ws)
        route = planner_handler.correction_route(ws)
        assert route["route"] == "retry"
        assert route["cause"] == "env_anomaly"
        assert route["claim"] == "C-1"

    def test_reporting_worker_routes_to_replan(self, ws, monkeypatch):
        _open_chain_with_worker(monkeypatch, ws, status_file=True)
        route = planner_handler.correction_route(ws)
        assert route["route"] == "replan"
        assert route["cause"] == "budget_too_small"

    def test_no_open_chain_is_not_a_stall_route(self, ws):
        route = planner_handler.correction_route(ws)
        assert route["route"] == "replan"
        assert route["cause"] == "no-inflight-claim"

    def test_handle_monitor_stale_holds_the_replan_on_retry(
            self, ws, monkeypatch):
        _open_chain_with_worker(monkeypatch, ws)

        class _Ctx:
            kind = "monitor.stale"
            detail = {"source": "poll-beat"}
            ts = "2026-12-21T00:00:00Z"

        out = planner_handler.handle_monitor_stale(_Ctx())
        assert out["route"] == "retry"
        assert out["cause"] == "env_anomaly"
        # the hold writes NO plan — the replan leg is the resample
        assert not (ws / planner_handler.PLAN_REL).exists()

    def test_handle_monitor_stale_replans_when_the_worker_reported(
            self, ws, monkeypatch):
        _open_chain_with_worker(monkeypatch, ws, status_file=True)
        _register(ws, "C-1", "OPEN")

        class _Ctx:
            kind = "monitor.stale"
            detail = {"source": "poll-beat"}
            ts = "2026-12-21T00:00:00Z"

        out = planner_handler.handle_monitor_stale(_Ctx())
        assert "plan" in out  # the full replan receipt shape
        assert (ws / planner_handler.PLAN_REL).exists()


class TestStepFailureProducer:
    def _bank(self, w: Path, credits: list[float]) -> None:
        import json
        rows = [{"schema": "experience/1", "ts": f"t{i}",
                 "credit_kind": "signed_step", "credit": c}
                for i, c in enumerate(credits)]
        (w / "runs" / "experience.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n",
            encoding="utf-8")

    def test_streak_counts_only_consecutive_failing_step_credits(self, ws):
        self._bank(ws, [0.4, -0.2, -0.1, -0.3])
        assert el._step_failure_streak(ws) == 3

    def test_streak_stops_at_a_positive_step(self, ws):
        self._bank(ws, [-0.2, 0.5, -0.1, -0.3])
        assert el._step_failure_streak(ws) == 2

    def test_streak_skips_non_step_kinds(self, ws):
        import json
        rows = [
            {"schema": "experience/1", "ts": "t0",
             "credit_kind": "a1_reward", "credit": 1.0},
            {"schema": "experience/1", "ts": "t1",
             "credit_kind": "signed_step", "credit": -0.2},
            {"schema": "experience/1", "ts": "t2",
             "credit_kind": "signed_step", "credit": -0.3},
            {"schema": "experience/1", "ts": "t3",
             "credit_kind": "signed_step", "credit": -0.1},
        ]
        (ws / "runs" / "experience.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n",
            encoding="utf-8")
        assert el._step_failure_streak(ws) == 3

    def test_producer_emits_once_on_the_rising_edge(self, ws, monkeypatch):
        emitted: list[tuple[str, dict]] = []

        def _spy(workspace, kind, detail, **kw):
            emitted.append((kind, detail))

        monkeypatch.setattr(el, "emit", _spy)
        monkeypatch.setattr(el, "self_check", lambda _ws: None)
        monkeypatch.setattr(el, "timer_wake_due", lambda _ws: None)
        monkeypatch.setattr(el, "worker_reap_scan", lambda _ws: [])
        el._STEP_FAILED_WS.pop(str(ws), None)
        self._bank(ws, [-0.2, -0.3, -0.1])
        el._poll_faces(ws)   # the edge: 0 -> failing
        el._poll_faces(ws)   # same edge: no second emit
        steps = [k for k, _d in emitted
                 if k == el.MONITOR_STEP_FAILURE_KIND]
        assert len(steps) == 1

    def test_taxonomy_declares_the_new_kinds(self):
        assert "monitor.step-failure" in el.EVENTS
        assert "verdict.delivered" in el.EVENTS
        assert el.EVENTS["monitor.step-failure"]["producer"].startswith(
            "scripts/event_loop.py")
