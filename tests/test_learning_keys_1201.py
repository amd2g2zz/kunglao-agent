# -*- coding: utf-8 -*-
"""Learning-key acceptance tests (closure-bench A4/A5/A6/A8).

Pins:
  - the dispatch arm key is built from the EFFECTIVE arm: the sampled
    recipe arm id, the effective verification mode, the dispatch's real
    tier;
  - a dispatch envelope missing a v2 arm field lands an observation row
    marked ``arm_defaulted`` instead of silently keying a different cell;
  - the settlement bank records the settled dispatch's actual spend as
    ``cost_t`` so the family cost prior reaches ``settled-median``;
  - a banked settlement credit reaches the event loop's policy
    observation feed;
  - the recipe-arm selection and the bank share one recipe key space.
"""
from __future__ import annotations

import pytest

import event_loop
from rlvr import dispatch_selection
from rlvr import q_cells
from rlvr import recipe_arms
from rlvr import step_ledger

FAM = "static-decompile"          # a family with registered recipe arms
AGENT = "kunglao-worker"
DID_A = "a1b2c3d4e5f6"
DID_B = "b1b2c3d4e5f6"


def _meta(**over) -> dict:
    meta = {"version": 2, "method_family": FAM, "action_type": "dispatch",
            "context_recipe": "facts_snapshot", "verification_mode": "static",
            "control": "continue", "tier": 1}
    meta.update(over)
    return meta


def _ws(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _status(ws, tokens, seconds, agent: str = AGENT) -> None:
    (ws / "runs" / f"worker-status-{agent}.md").write_text(
        f"status: DONE\ntokens: {tokens}\nduration_s: {seconds}\n",
        encoding="utf-8")


def _record(ws, *, claim="C-1", did=DID_A, tier=1, meta=None,
            agent=AGENT) -> dict:
    out = q_cells.record_dispatch_observation(
        ws, "envelope", envelope_meta=meta if meta is not None else _meta(),
        claim=claim, agent=agent, dispatch_id=did, tier=tier)
    assert out.get("appended") is True, out
    return out


def _last(ws) -> dict:
    return q_cells.JSONLQStore(ws).observations()[-1]


def _settlement_row(ws) -> dict:
    rows = [r for r in q_cells.JSONLQStore(ws).observations()
            if r.get("source") == "settlement"]
    assert rows, "no settlement row banked"
    return rows[-1]


# ------------------------------------------------------- A4: effective arm

def test_sampled_recipe_and_real_tier_build_the_arm_key(tmp_path):
    ws = _ws(tmp_path)
    _record(ws, tier=1)
    row = _last(ws)
    assert row["recipe_source"] == "sampled"
    parts = row["arm_key"].split("|")
    assert parts[0] == FAM
    assert parts[1] == "facts_snapshot", (
        "the envelope context_recipe keys the cell (K20)")
    assert row["recipe_id"] in recipe_arms.arm_ids_for(FAM)
    assert row["recipe_id"] != parts[1]
    assert parts[2] == "static"
    assert parts[3] == "1"
    assert row["tier"] == 1


def test_declared_recipe_deviation_keys_the_executed_arm(tmp_path):
    ws = _ws(tmp_path)
    meta = _meta(recipe_id="custom:manual")
    _record(ws, meta=meta)
    row = _last(ws)
    assert row["recipe_source"] == "declared"
    assert row["recipe_id"] == "custom:manual"
    assert row["arm_key"].split("|")[1] == "facts_snapshot"


# ------------------------------------------------- A5: no silent defaults

def test_missing_v2_arm_field_marks_the_row_loud(tmp_path):
    ws = _ws(tmp_path)
    meta = _meta()
    meta.pop("verification_mode")
    _record(ws, meta=meta)
    row = _last(ws)
    assert row.get("arm_defaulted") is True
    # the schema default is still served, but the row names the defect
    assert row["arm_key"].split("|")[2] == "none"


def test_missing_v2_action_field_marks_the_row(tmp_path):
    ws = _ws(tmp_path)
    meta = _meta()
    meta.pop("action_type")
    _record(ws, meta=meta)
    assert _last(ws).get("arm_defaulted") is True


def test_complete_v2_envelope_is_not_marked(tmp_path):
    ws = _ws(tmp_path)
    _record(ws)
    assert "arm_defaulted" not in _last(ws)


# ------------------------------------------------ A6: the cost writer

def test_settlement_cost_comes_from_worker_usage(tmp_path):
    ws = _ws(tmp_path)
    _status(ws, tokens=1000, seconds=2)
    _record(ws)
    out = q_cells.observe_settlement(ws, DID_A, 1.0)
    assert out.get("appended") is True, out
    row = _settlement_row(ws)
    assert row["cost_t"] == pytest.approx(
        round(1000 / 10_000 + 2 / 3_600, 6), abs=1e-9)
    assert row["cost_source"] == "worker-status"


def test_step_ledger_wall_time_is_the_fallback_spend(tmp_path):
    ws = _ws(tmp_path)
    step_ledger.record_step(ws, step_ledger.build_step_row(
        session_id=AGENT, tool="Bash", tool_input={"command": "probe"},
        tool_response={}, duration_ms=3_600_000))
    _record(ws)
    out = q_cells.observe_settlement(ws, DID_A, 1.0)
    assert out.get("appended") is True, out
    row = _settlement_row(ws)
    assert row["cost_t"] == pytest.approx(1.0, rel=1e-6)
    assert row["cost_source"] == "step-ledger"


def test_family_cost_prior_reaches_settled_median(tmp_path):
    ws = _ws(tmp_path)
    _status(ws, tokens=1000, seconds=2)
    _record(ws, claim="C-1", did=DID_A)
    assert q_cells.observe_settlement(ws, DID_A, 1.0).get("appended")
    _status(ws, tokens=3000, seconds=6)
    _record(ws, claim="C-2", did=DID_B)
    assert q_cells.observe_settlement(ws, DID_B, 0.0).get("appended")
    anchor = q_cells.task_open_signature(ws)
    prior = dispatch_selection.family_cost_prior(ws, anchor, FAM)
    low = round(1000 / 10_000 + 2 / 3_600, 6)
    high = round(3000 / 10_000 + 6 / 3_600, 6)
    assert prior["source"] == "settled-median"
    assert prior["n"] == 2
    assert prior["cost"] == pytest.approx((low + high) / 2, abs=1e-9)


def test_explicit_cost_is_the_fixture_override(tmp_path):
    ws = _ws(tmp_path)  # no worker status, no step rows
    _record(ws)
    q_cells.observe_settlement(ws, DID_A, 1.0, cost_t=0.25)
    row = _settlement_row(ws)
    assert row["cost_t"] == pytest.approx(0.25)
    assert row["cost_source"] == "caller"


def test_absent_spend_is_never_fabricated(tmp_path):
    ws = _ws(tmp_path)  # no worker status, no step rows
    _record(ws)
    assert q_cells.observe_settlement(ws, DID_A, 1.0).get("appended")
    row = _settlement_row(ws)
    assert "cost_t" not in row
    assert "cost_source" not in row


# ----------------------------------------- A8: the policy observation feed

def test_settled_credit_event_reaches_the_policy(tmp_path):
    ws = _ws(tmp_path)
    _status(ws, tokens=1000, seconds=2)
    event_loop.register_listener(ws, session="learning-keys")
    _record(ws)
    # the signed micro credit (the policy observation feed) emits the
    # settle.appended receipt; the legacy ladder row is audit-only
    assert q_cells.observe_signed_step_credit(ws, DID_A, 0.6).get("appended")
    policy = event_loop.ThompsonPolicy(seed=7)
    state = event_loop.LoopState(ws)
    observed = 0
    for event in event_loop.iter_pending(ws):
        obs = state.update(event)
        if obs is None:
            continue
        policy.observe(*obs)
        observed += 1
    assert observed >= 1
    assert policy.observations >= 1
    moved = policy.alpha != {a: 1.0 for a in event_loop.ACTION_SPACE} or \
        policy.beta != {a: 1.0 for a in event_loop.ACTION_SPACE}
    assert moved


def test_pending_dispatch_does_not_feed_the_policy(tmp_path):
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="learning-keys-pending")
    _record(ws)
    state = event_loop.LoopState(ws)
    for event in event_loop.iter_pending(ws):
        assert state.update(event) is None


# ------------------------------------ the selection/bank key-space replay

def test_selection_and_bank_share_the_recipe_key_space(tmp_path):
    ws = _ws(tmp_path)
    _status(ws, tokens=1000, seconds=2)
    _record(ws)
    assert q_cells.observe_settlement(ws, DID_A, 1.0).get("appended")
    row = _settlement_row(ws)
    recipe_id = row["recipe_id"]
    # the context_recipe dim and the tool-chain recipe_id stay distinct
    assert row["arm_key"].split("|")[1] == "facts_snapshot"
    assert row["arm_key"].split("|")[1] != recipe_id
    # the recipe-arm policy reads the credited arm under the same id
    fold = recipe_arms.arm_fold(ws)
    assert fold[recipe_id]["success"] >= 1.0
    report = recipe_arms.replay_report(ws)
    mean = report["families"][FAM]["mean_credit"][recipe_id]
    assert mean == pytest.approx(1.0)
    # the claim selection reads the family projection of the A1 reward
    # row (the macro selection feed; the ladder row is audit-only there)
    assert q_cells.observe_reward(
        ws, DID_A,
        {"completion": 1.0, "milestone_progress": 0.0, "cost_term": 0.0,
         "r": 1.0}, rubric_version=1)["appended"]
    assert q_cells.family_of_action(row["arm_key"]) == FAM
    mass = dispatch_selection.claim_cell_mass(
        q_cells.JSONLQStore(ws).observations(),
        q_cells.task_open_signature(ws), FAM)
    # the relative advantage banks the credit's deviation from the
    # neutral 0.5 (Beta(1,1) prior mean) — a single 1.0 settle banks 0.5
    assert mass["success"] >= 0.5
