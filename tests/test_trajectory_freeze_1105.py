# -*- coding: utf-8 -*-
"""tests/test_trajectory_freeze_1105.py — the trajectory-credit freeze
(issue #1105, owner ruling 2026-11-28).

The repo follows the training-free RL route (frozen model; learning in
the selection layer — priors over (action, parameters) — and experience
curation; reward is one polarity-bearing scalar per decision). The
trajectory-credit layer is a different paradigm and is FROZEN (cut
power, not delete code). The four frozen faces REFUSE service
explicitly:

  1. rlvr.incremental_reward.append_transition — the transition close
     (the append_transition/record_launch production chain's settling
     half). Refusal = None + ONE warn (the module's fail-open telemetry
     posture, 1-F1/1-F2/1-F3 precedent); no row, the stash is untouched.
  2. rlvr.l1_value.record_terminal_return — the rollout-return
     recording. Refusal = {"recorded": False, "reason": "frozen"}
     (the face's own refuse-structure posture).
  3. rlvr.step_grain.settle_step's credit/transition settlement legs —
     the step-credit scoring/bank and the transition close. The
     MECHANICAL step-record bookkeeping survives: the step-record/2 row
     lands with its claim_ref, the launch stash lifecycle (write at
     dispatch, consume at settle) keeps the sync barrier semantics, and
     the attributed-waste pricing stays.
  4. rlvr.episode_settle.settle_mission — the mission A1 episode
     settlement. Refusal raises (the module's Standard-11 loud posture).

The modules carry DEPRECATED = True (the retirement-gate registry
input, scripts/retirement_gate.py via devkit/governance_binding.py).

The mechanical faces record_launch (the dispatch-launch stash write —
the barrier's subject and the settle claim mapping) and the step-record
aggregation stay live: normal observation is unaffected by the freeze.
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import episode_settle as es  # noqa: E402
from rlvr import incremental_reward as ir  # noqa: E402
from rlvr import l1_value as lv  # noqa: E402
from rlvr import step_grain as sg  # noqa: E402
from rlvr import step_ledger as sl  # noqa: E402

NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone.utc)


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(yaml.safe_dump(
        {"claims": [{"id": "C-1105", "status": "IN_PROGRESS"}]}),
        encoding="utf-8")
    return ws


def _tool_rows(ws: Path, session_id: str, n: int) -> None:
    for i in range(n):
        row = {
            "schema": "step-record/1", "session_id": session_id,
            "call_id": f"call-{i}", "ts": "2026-11-28T11:59:00Z",
            "duration_ms": 10}
        assert sl.record_step(ws, row) is not None


# ---- 1. the transition close refuses ----------------------------------------

def test_append_transition_refuses_service(tmp_path, monkeypatch) -> None:
    """With a live launch stash present, append_transition banks NOTHING:
    None returned, no transition row, ONE warn naming the freeze, and
    the stash is left intact (a refusal is no service — it consumes
    nothing)."""
    ws = _ws(tmp_path)
    assert ir.record_launch(ws, "C-1105", "static-first") is not None
    warnings: list[tuple] = []

    import kunglao_log
    monkeypatch.setattr(kunglao_log, "warn",
                        lambda op, reason, **kw:
                        warnings.append((str(op), str(reason))))
    row = ir.append_transition(ws, "C-1105", "DISPATCHED", r_settle=1.0)
    assert row is None
    assert ir.read_transitions(ws) == []
    assert (ws / "runs" / "dispatch-launch-C-1105.json").is_file(), (
        "a refusal consumes nothing — the stash stays intact")
    assert warnings and "frozen" in warnings[0][1].lower()
    assert warnings[0][0] == "incremental_reward.append_transition"


def test_frozen_transition_refusal_does_not_bank_later(tmp_path) -> None:
    """A second settle attempt against the untouched stash also refuses —
    the ledger never gains a transition row through the frozen face."""
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-1105", "static-first")
    assert ir.append_transition(ws, "C-1105", "DISPATCHED") is None
    assert ir.append_transition(ws, "C-1105", "TIMEOUT",
                                action_type="verify") is None
    assert ir.read_transitions(ws) == []


# ---- 2. the rollout-return recording refuses --------------------------------

def test_record_terminal_return_refuses_service(tmp_path) -> None:
    """The terminal-return face refuses with its own refuse structure and
    lands no observation row in the L1 value log."""
    ws = _ws(tmp_path)
    out = lv.record_terminal_return(
        ws, "C-1105", 1.0, signature="a" * 12, action_kind="dispatch")
    assert out == {"recorded": False, "reason": "frozen"}
    assert lv.default_store(ws).observations() == []


# ---- 3. settle_step's credit/transition legs refuse; mechanics survive ------

def test_settle_step_legs_refuse_mechanics_survive(tmp_path) -> None:
    """The mechanical step-record/2 row lands (claim_ref mapped from the
    launch stash, tool rows aggregated), the stash is consumed at the
    settle (the barrier lifts — the mechanical lifecycle), and the
    frozen legs report refusal: transition None, credit None, nothing
    banked — even on the explicit eval face (blind=False)."""
    ws = _ws(tmp_path)
    assert ir.record_launch(
        ws, "C-1105", "static-first",
        branch_budget={"wall_s": 3600}) is not None
    _tool_rows(ws, "sess-1105", 3)
    receipt = sg.settle_step(ws, "sess-1105", outcome="completed",
                             now=NOW, blind=False)
    assert receipt is not None, "the mechanical settle still runs"
    grains = sl.read_step_grains(ws, "sess-1105")
    assert len(grains) == 1 and grains[0]["claim_ref"] == "C-1105"
    assert grains[0]["tool_calls"] == 3
    # the frozen legs
    assert receipt["transition"] is None
    assert receipt["step_credit"] is None
    assert receipt["credit_banked"] is False
    assert ir.read_transitions(ws) == []
    # the mechanical stash lifecycle: consumed at settle, barrier lifts
    assert not (ws / "runs" / "dispatch-launch-C-1105.json").exists()
    ok, msg = sg.barrier_verdict(ws, now=NOW)
    assert ok, msg


def test_settle_step_still_prices_attributed_waste(tmp_path) -> None:
    """The branch_budget.wall_s overrun pricing is mechanical budget
    accounting, not trajectory credit — it survives the freeze."""
    ws = _ws(tmp_path)
    assert ir.record_launch(
        ws, "C-1105", "static-first",
        branch_budget={"wall_s": 60}) is not None
    # the settle clock must be AHEAD of the launch stamp (record_launch
    # writes the real wall clock): an hour later the 60 s budget is
    # overrun no matter when the test runs
    receipt = sg.settle_step(
        ws, "sess-1105", outcome="completed",
        now=datetime.now(timezone.utc) + timedelta(hours=1), blind=True)
    assert receipt is not None
    waste = receipt.get("waste")
    assert waste is not None and waste["kind"] == "wall_s_overrun"


def test_mechanical_launch_stash_write_survives(tmp_path) -> None:
    """record_launch is the mechanical barrier subject + settle claim
    mapping — it keeps writing (the freeze cuts the trajectory close,
    not the sync machinery)."""
    ws = _ws(tmp_path)
    doc = ir.record_launch(ws, "C-1105", "static-first")
    assert doc is not None
    ok, msg = sg.barrier_verdict(ws, now=NOW)
    assert not ok, "an unsettled step still blocks the next dispatch"
    assert "C-1105" in msg


# ---- 4. the mission A1 settlement refuses -----------------------------------

def test_settle_mission_refuses_service(tmp_path) -> None:
    """settle_mission raises the freeze refusal BEFORE any register read
    (the module's loud posture — Standard 11: refusals raise to the
    caller); no episode lands."""
    ws = _ws(tmp_path)
    with pytest.raises(es.MissionSettleFrozen):
        es.settle_mission(ws)
    pool = ws / "episode_pool"
    assert not pool.exists() or not list(pool.glob("*.md"))


def test_settle_mission_refusal_is_total(tmp_path) -> None:
    """Even a terminal register gets the refusal — the A1 settlement
    line is frozen, not conditioned on workspace state."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(yaml.safe_dump(
        {"claims": [{"id": "C-1", "status": "PROVEN"}]}),
        encoding="utf-8")
    with pytest.raises(es.MissionSettleFrozen):
        es.settle_mission(ws)


# ---- 5. the mechanical registry ---------------------------------------------

def test_deprecated_markers_registered() -> None:
    """The four frozen-layer modules carry DEPRECATED = True — the
    mechanical registry input the retirement gate reads
    (scripts/retirement_gate.py via devkit/governance_binding.py)."""
    for rel in ("scripts/rlvr/incremental_reward.py",
                "scripts/rlvr/l1_value.py",
                "scripts/rlvr/step_grain.py",
                "scripts/rlvr/episode_settle.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "DEPRECATED = True" in text, rel
