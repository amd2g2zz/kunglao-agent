# -*- coding: utf-8 -*-
"""tests/test_step_settle_1182.py — the mechanical step settlement.

The successor of the retired step-grain module keeps the mechanical
bookkeeping the owner ruled live: the step-record/2 aggregation with its
claim mapping, the settle -> update -> decide barrier, the launch-stash
lifecycle, attributed-waste pricing, and the dispatch counter read. The
retired credit/transition legs bank nothing and write no warning.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import launch_stash, step_ledger, step_settle  # noqa: E402

from _factories import write_claims_register  # noqa: E402

TS = "2026-10-15T00:00:00Z"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    write_claims_register(ws, [{"id": "C-5", "status": "OPEN",
                                "dispatch_count": 2}])
    return ws


def _tool_rows(ws: Path, session: str, n: int) -> None:
    for i in range(n):
        row = step_ledger.build_step_row(
            session_id=session, tool="Bash",
            tool_input={"command": f"step-{i}"},
            tool_response={"stdout": "x"}, ts=TS)
        assert step_ledger.record_step(ws, row) is not None


def test_settle_lands_the_step_row_and_consumes_the_stash(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "C-5", "static-first") is not None
    _tool_rows(ws, "sess-1", 3)
    receipt = step_settle.settle_step(
        ws, "sess-1", outcome="completed", blind=True)
    assert receipt is not None
    assert receipt["claim"] == "C-5"
    assert receipt["tool_calls"] == 3
    assert receipt["transition"] is None
    assert receipt["blind"] is True
    assert not (ws / "runs" / "dispatch-launch-C-5.json").exists()
    (grain,) = step_ledger.read_step_grains(ws, "sess-1")
    assert grain["claim_ref"] == "C-5"


def test_transition_ledger_gains_nothing(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "C-5", "static-first") is not None
    _tool_rows(ws, "sess-2", 1)
    assert step_settle.settle_step(ws, "sess-2", blind=True) is not None
    from rlvr import transition_ledger
    assert transition_ledger.read_transitions(ws) == []


def test_barrier_closes_when_the_step_settles(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert step_settle.barrier_verdict(ws)[0] is True
    assert launch_stash.record_launch(ws, "C-5", "static-first") is not None
    ok, msg = step_settle.barrier_verdict(ws)
    assert ok is False and "unsettled" in msg
    _tool_rows(ws, "sess-3", 1)
    assert step_settle.settle_step(ws, "sess-3", blind=True) is not None
    assert step_settle.barrier_verdict(ws)[0] is True


def test_stale_pending_step_admits_fail_open(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "C-5", "static-first") is not None
    p = ws / "runs" / "dispatch-launch-C-5.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    aged = (datetime.now(timezone.utc) - timedelta(
        minutes=step_settle.STEP_SETTLE_TTL_MINUTES + 30)
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    p.write_text(json.dumps({**doc, "ts": aged}), encoding="utf-8")
    ok, msg = step_settle.barrier_verdict(ws)
    assert ok is True and "stale pending step" in msg


def test_step_id_is_deterministic_in_session_and_ordinal() -> None:
    assert step_settle.step_id_for("sess-1", 0) == \
        step_settle.step_id_for("sess-1", 0)
    assert step_settle.step_id_for("sess-1", 0) != \
        step_settle.step_id_for("sess-1", 1)


def test_wall_overrun_lands_attributed_waste(tmp_path) -> None:
    ws = _ws(tmp_path)
    launch_stash.record_launch(
        ws, "C-5", "static-first", branch_budget={"wall_s": 0.001})
    _tool_rows(ws, "sess-4", 1)
    receipt = step_settle.settle_step(ws, "sess-4", blind=True)
    assert receipt is not None
    waste = receipt["waste"]
    assert waste is not None
    assert waste["schema"] == step_settle.WASTE_SCHEMA
    assert waste["kind"] == "wall_s_overrun"


def test_dispatch_count_reads_the_register(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert step_settle.dispatch_count(ws, "C-5") == 2
    assert step_settle.dispatch_count(ws, "C-404") == 0
