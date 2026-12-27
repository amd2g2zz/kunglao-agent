# -*- coding: utf-8 -*-
"""tests/test_dts_dispatch_selection_1168.py — the dispatch selection law.

Pinned contracts:

  - the claim choice is a DTS draw per dispatchable claim from the
    claim's own (task-open anchor, method family) cell: a flat set of
    fresh claims explores across seeds instead of following the
    register order, and an untried cell is the wide Beta(1,1);
  - a claim whose cell at the anchor holds settled failure mass is
    drawn below an untried claim, deterministically for a fixed seed;
  - the cost is a family prior: the settled-history median at the
    anchor when observations exist, else the family cost table (never
    a flat 1.0); the decision record carries the value/cost;
  - the same seed and state replay the same selection;
  - the selection read is anchor-scoped: observations at another
    signature never score a claim;
  - the real intake paths (the intake confirm and the loop's
    claim-seeding seam) write the weak multi-family seed prior, so the
    mock round harness stops being the only caller;
  - the chain decision consumes the law and hands the receipt to the
    pending decision record.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS,):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import event_loop  # noqa: E402
import intake_draft  # noqa: E402
import pq_claims  # noqa: E402
from rlvr import consolidated_ledger as _cl  # noqa: E402
from rlvr import dispatch_selection as ds  # noqa: E402
from rlvr import learning_seal as _seal  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402

FAM = "static-decompile"
FAM_RUN = "dynamic-trace"
FOREIGN_SIG = "0" * 12

_TASK_SPEC = (
    "family: native-signature\nlane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n  dynamic_re: allowed\n"
    "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
    "    candidates: [static-decompile, dynamic-trace]\n"
)


def _ws(tmp_path: Path, *, claims=("C-002", "C-003", "C-004",
                                   "C-005", "C-006")) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    rows = [{"id": cid, "status": "OPEN", "answers_question": "PQ1"}
            for cid in claims]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    priors.seed_intake_prior(ws, families=[FAM, FAM_RUN])
    return ws


def _anchor(ws: Path) -> str:
    return qc.task_open_signature(ws)


def _settle(ws: Path, claim: str, reward: float,
            family: str = FAM) -> None:
    """Bank one settlement's MACRO reward (the selection feed is the A1
    reward row — the scalar ladder is audit-only)."""
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim)
    assert out["appended"], out
    block = {"completion": max(reward, 0.0), "milestone_progress": 0.0,
             "cost_term": 0.0, "r": reward}
    assert qc.observe_reward(ws, claim, block,
                             rubric_version=1)["appended"]


def _cost_row(ws: Path, anchor: str, family: str, cost: float, *,
              claim: str = "C-002", credit: float = 1.0) -> None:
    row = {
        "schema": "q-cell-obs/1",
        "ts": "2026-12-11T00:00:00Z",
        "source": "settlement",
        "signature_hash": anchor,
        "method_family": family,
        "arm_key": qc.arm_key(family, "facts_snapshot", "none", 0),
        "claim": claim,
        "agent": "fixture",
        "dispatch_id": "d-" + claim,
        "credit": credit,
        "cost_t": cost,
    }
    assert _cl.append(ws, "experience", _seal.sign_row(row))


# ------------------------------------------------- the selection law


def test_flat_tie_explores_the_candidate_set(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    picks = [ds.select_claims(ws, anchor, FAM, seed=seed)["chosen"]
             for seed in range(12)]
    assert set(picks) != {"C-002"}, (
        "the register head must not be the deterministic winner")
    assert len(set(picks)) >= 2, picks
    rec = ds.select_claims(ws, anchor, FAM, seed=3)
    thetas = [c["theta"] for c in rec["candidates"].values()]
    assert len(set(thetas)) > 1, "the per-claim draws must differ"
    assert all(0.0 < t < 1.0 for t in thetas)


def test_failure_mass_is_drawn_below_an_untried_claim(tmp_path):
    """A claim whose cell holds settled failure mass draws below an
    untried claim: the macro context carries one success (raising the
    context mean the failure posterior is shrunk toward), the failed
    claim banks the negative reward, the untried claim stays Beta(1,1).
    The pin compares the belief-mean reference ratio and the drawn theta
    mean over the seed grid (the sampled draw is independent per
    candidate, so a small seed sample's count split is noise)."""
    ws = _ws(tmp_path, claims=("C-001", "C-002", "C-003"))
    anchor = _anchor(ws)
    _settle(ws, "C-001", 1.0)
    _settle(ws, "C-002", -1.0)
    rec = ds.select_claims(ws, anchor, FAM, seed=1)
    failed = rec["candidates"]["C-002"]["cell"]
    untried = rec["candidates"]["C-003"]["cell"]
    assert failed["failure"] > 0.0 and failed["beta"] > 1.0
    assert untried["failure"] == 0.0 and untried["beta"] == 1.0
    assert rec["candidates"]["C-003"]["reference_ratio"] > \
        rec["candidates"]["C-002"]["reference_ratio"]
    means = {}
    for claim in ("C-002", "C-003"):
        means[claim] = sum(
            ds.select_claims(ws, anchor, FAM, seed=seed)
            ["candidates"][claim]["theta"] for seed in range(256)) / 256
    assert means["C-003"] > means["C-002"], (
        f"the untried claim must be drawn higher on average: {means}")
    chosen = [ds.select_claims(ws, anchor, FAM, seed=seed)["chosen"]
              for seed in range(64)]
    assert chosen.count("C-003") > chosen.count("C-002"), chosen


def test_same_seed_and_state_replay_the_same_selection(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    first = ds.select_claims(ws, anchor, FAM, seed=7)
    second = ds.select_claims(ws, anchor, FAM, seed=7)
    assert first == second
    other = ds.select_claims(ws, anchor, FAM, seed=8)
    assert first["candidates"] != other["candidates"]


def test_selection_record_carries_value_and_cost_per_candidate(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec = ds.select_claims(ws, anchor, FAM, seed=1)
    assert rec["schema"] == "dispatch-selection/1"
    assert rec["chosen"] in rec["candidates"]
    for claim in ("C-002", "C-003", "C-004", "C-005", "C-006"):
        cand = rec["candidates"][claim]
        for key in ("theta", "value", "cost", "ratio", "cell", "prior",
                    "cost_source"):
            assert key in cand, (claim, key)
        assert cand["cost"] > 0.0
        assert cand["ratio"] == pytest.approx(
            cand["value"] / cand["cost"], abs=1e-5)
        assert cand["value"] > 0.0


# ------------------------------------------------------- the cost prior


def test_family_cost_table_prices_the_cold_workspace(tmp_path):
    ws = _ws(tmp_path, claims=("C-002",))
    anchor = _anchor(ws)
    read = ds.family_cost_prior(ws, anchor, FAM)
    run = ds.family_cost_prior(ws, anchor, FAM_RUN)
    assert read["source"] == "family-table"
    assert run["source"] == "family-table"
    assert read["cost"] == 1.0
    assert run["cost"] == 3.0
    assert read["cost"] != run["cost"]


def test_settled_history_median_reprices_the_family(tmp_path):
    ws = _ws(tmp_path, claims=("C-002",))
    anchor = _anchor(ws)
    for cost in (2.0, 4.0, 9.0):
        _cost_row(ws, anchor, FAM_RUN, cost)
    prior = ds.family_cost_prior(ws, anchor, FAM_RUN)
    assert prior == {"family": FAM_RUN, "cost": 4.0,
                     "source": "settled-median", "n": 3}
    rec = ds.select_claims(ws, anchor, FAM_RUN, seed=1)
    assert rec["cost"]["cost"] == 4.0
    for cand in rec["candidates"].values():
        assert cand["cost"] == 4.0
        assert cand["cost_source"] == "settled-median"


def test_cost_history_is_anchor_scoped(tmp_path):
    ws = _ws(tmp_path, claims=("C-002",))
    anchor = _anchor(ws)
    _cost_row(ws, FOREIGN_SIG, FAM_RUN, 99.0)
    assert ds.family_cost_prior(ws, anchor, FAM_RUN)["source"] == \
        "family-table"


def test_claim_mass_is_anchor_scoped(tmp_path):
    ws = _ws(tmp_path, claims=("C-002", "C-003"))
    anchor = _anchor(ws)
    qc.append_observation(ws, FOREIGN_SIG, FAM, -1.0,
                          source=qc.A1_SOURCE, claim="C-002",
                          credit_kind=qc.CREDIT_KIND_A1_REWARD,
                          arm_key_col=qc.arm_key(
                              FAM, "facts_snapshot", "none", 0))
    rec = ds.select_claims(ws, anchor, FAM, seed=0)
    assert rec["candidates"]["C-002"]["cell"]["failure"] == 0.0


# ------------------------------------------------------------- the feeder


def _ws_without_prior(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    rows = [{"id": "C-002", "status": "OPEN",
             "answers_question": "PQ1"}]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    return ws


def _assert_weak_seed(ws: Path) -> None:
    doc = priors.read_intake_prior(ws)
    assert doc is not None, "the seed prior must exist"
    fams = doc["families"]
    assert len(fams) >= 2, fams
    mass = sum(float(r["alpha"]) + float(r["beta"])
               for r in fams.values())
    assert mass == pytest.approx(priors.BETA_SEED_CAP, rel=1e-9)
    for row in fams.values():
        mean = float(row["alpha"]) / (float(row["alpha"])
                                      + float(row["beta"]))
        assert 0.0 < mean < 0.5


def test_intake_confirm_writes_the_seed_prior(tmp_path):
    ws = _ws_without_prior(tmp_path)
    intake_draft.scaffold(ws)
    report = intake_draft.confirm(ws, {
        "confirmed": True,
        "classification_confirmed": True,
        "primary_questions": [{"id": "PQ1", "q": "derive the result"}],
        "deliverables": ["the recovered algorithm"],
        "acceptance": ["the answer reproduces"],
        "not_done": ["no cleanup of the sample"],
        "diff_vs_verbatim": ["the question was split into one PQ"],
    })
    assert report["task_spec"] is not None
    _assert_weak_seed(ws)


def test_loop_seam_writes_the_seed_prior_once(tmp_path):
    ws = _ws_without_prior(tmp_path)
    pq_claims.seed_from_task_spec(ws)
    _assert_weak_seed(ws)
    path = ws / priors.SEED_REL
    before = path.read_bytes()
    pq_claims.seed_from_task_spec(ws)
    assert path.read_bytes() == before, (
        "an existing seed must not be rewritten on later turns")


# ----------------------------------------------- the chain decision wiring


def test_chain_decision_uses_the_selection_law(tmp_path):
    ws = _ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 5
    picks = {event_loop.chain_decision(ws, st, seed=seed)["claim"]
             for seed in range(12)}
    assert len(picks) >= 2, picks
    plan = event_loop.chain_decision(ws, st, seed=3)
    sel = plan["decision_context"]["selection"]
    assert sel["schema"] == "dispatch-selection/1"
    assert sel["chosen"] == plan["claim"]
    assert sel["family"] == plan["family"]
    assert len(sel["candidates"]) == 5
    for cand in sel["candidates"].values():
        assert {"theta", "value", "cost", "ratio"} <= set(cand)


def test_pending_record_carries_the_selection(tmp_path):
    ws = _ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 5
    seen: dict = {}

    def executor(w, action, s):
        import json
        base = Path(w) / "runs" / ".chain-decisions"
        files = sorted(base.glob("pending-*.json"))
        if files:
            seen["doc"] = json.loads(files[-1].read_text(encoding="utf-8"))

    assert event_loop.decide_chain(ws, st, {"run_chain": executor},
                                   seed=5) is True
    doc = seen["doc"]
    selection = doc["decision_context"]["selection"]
    assert selection["chosen"] == doc["claim"]
    assert doc["claim"] in selection["candidates"]
    chosen = selection["candidates"][doc["claim"]]
    assert chosen["value"] > 0.0 and chosen["cost"] > 0.0


def test_chain_decision_replays_under_the_session_seed(tmp_path):
    ws = _ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 5
    first = event_loop.chain_decision(ws, st, seed=11)
    second = event_loop.chain_decision(ws, st, seed=11)
    assert first["claim"] == second["claim"]
    assert first["decision_context"]["selection"] == \
        second["decision_context"]["selection"]
