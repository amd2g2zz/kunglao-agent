#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M1 (#1005): the production learning switch — KUNGLAO_SCHEDULER=uniform
must take effect at the production sampling entries
(strategy_store.method_sample / reconcile_declaration, the face
``method_lead`` renders too) without touching the default path.

Two hard pins — the acceptance bar of the slice:

  * the default path is pinned byte-for-byte: the receipts below were
    re-captured for the two-level signal migration (the learned fixture
    now banks ONE signed micro step; derivation in the golden comment)
    and every non-exact switch value must reproduce them identically;
  * the uniform arm draws without the learned Q (day-one Beta(1,1)
    cells), with equal-weight candidates, and never touches recording.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from rlvr import priors, q_cells, strategy_store


#: default-path golden: re-captured for the two-level signal migration and
#: again for rc6 K15 (decision seeds now hash q_cells.selection_fold, A1
#: rows only). The learned fixture banks ONE signed micro step (credit
#: 0.8) instead of the retired legacy settlement row. Derivation: the
#: micro fold's family mass is (0.8, 0.0); the family-grain cell read has
#: no local mass, so the anchor mean is 1.8/2.8 = 0.642857 at weight 0.8;
#: the ECPO noisy-anchor fallback (n=0.8 < 2, macro mean 0.5) gives
#: m = 0.4*0.642857 + 0.6*0.5 = 0.557143; alpha = 1 + 0.8*m =
#: 1.4457142857142857, beta = 1 + 0.8*(1-m) = 1.3542857142857143. The
#: schedule observed the 0.8 credit, so the post-replay gamma is 0.906.
#: rc7 R1b1: the draw law is one continuous stream (no per-family
#: child seeds); the theta values and the sampled family were
#: re-captured under that law — the belief parameters (alpha / beta /
#: gamma) are unchanged. The switch-invariance pins below compare every
#: path against THIS same golden.
METHOD_SAMPLE_GOLDEN = json.loads('''
{
  "candidate_sources": {
    "dynamic-trace": [
      "llm_prior",
      "intake:runs/llm-prior.json"
    ],
    "static-decompile": [
      "llm_prior",
      "intake:runs/llm-prior.json",
      "history_weight"
    ]
  },
  "candidates": {
    "dynamic-trace": {
      "alpha": 1.0,
      "beta": 1.0,
      "credit_authority": 0.0,
      "p_llm": 0.3333333333333333,
      "sampling_alpha": 1.3333333333333333,
      "sampling_beta": 1.6666666666666667,
      "selection_probability": 0.357358,
      "theta": 0.446582,
      "weight": 0.44658233559294436
    },
    "static-decompile": {
      "alpha": 1.6,
      "beta": 1.4,
      "credit_authority": 0.0,
      "p_llm": 0.6666666666666666,
      "sampling_alpha": 2.2666666666666666,
      "sampling_beta": 1.7333333333333334,
      "selection_probability": 0.642642,
      "theta": 0.716233,
      "weight": 0.71623253801229
    }
  },
  "family": "static-decompile",
  "gamma": 0.902,
  "prior_source": "llm_prior",
  "probability_source": "unknown",
  "schema": "q-cell-sample/1",
  "signature_hash": "aaaaaaaaaaaa"
}
''')


RECONCILE_GOLDEN = json.loads('''
{
  "actual_method_family": "static-decompile",
  "candidate_sources": {
    "dynamic-trace": [
      "llm_prior",
      "intake:runs/llm-prior.json"
    ],
    "static-decompile": [
      "llm_prior",
      "intake:runs/llm-prior.json",
      "history_weight"
    ]
  },
  "candidates": {
    "dynamic-trace": {
      "alpha": 1.0,
      "beta": 1.0,
      "credit_authority": 0.0,
      "p_llm": 0.3333333333333333,
      "sampling_alpha": 1.3333333333333333,
      "sampling_beta": 1.6666666666666667,
      "selection_probability": 0.380372,
      "theta": 0.446582,
      "weight": 0.44658233559294436
    },
    "static-decompile": {
      "alpha": 1.5166666666666666,
      "beta": 1.4833333333333334,
      "credit_authority": 0.0,
      "p_llm": 0.6666666666666666,
      "sampling_alpha": 2.183333333333333,
      "sampling_beta": 1.8166666666666669,
      "selection_probability": 0.619628,
      "theta": 0.696646,
      "weight": 0.6966462546518433
    }
  },
  "conditional_sampler_weight": 0.619628,
  "deviates": false,
  "method_source": "sampled-adoption",
  "prior_source": "llm_prior",
  "probability_source": "selection_law_exact",
  "propensity": 0.619628,
  "round_lead": null,
  "sampled_conditional_weight": 0.619628,
  "sampled_family": "static-decompile",
  "sampled_propensity": null,
  "supported": true
}
''')


def _build_case(root: Path, *, learned: bool) -> Path:
    """One intake-seeded workspace; ``learned`` additionally banks one
    settled observation into the static-decompile cell (the fixture the
    default-identity goldens were captured on)."""
    ws = root
    (ws / "runs").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(
        "family: native-signature\nlane: binary\n"
        "verification_method: replay-evidence\n"
        "constraints:\n  dynamic_re: allowed\n"
        "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
        "    candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8",
    )
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - id: C-001\n    status: OPEN\n"
        "    answers_question: PQ1\n",
        encoding="utf-8",
    )
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    if learned:
        # the proposal face (dispatch rows) and the outcome face
        # (settled credit) are separate rows under the split model
        assert q_cells.append_observation(
            ws, "aaaaaaaaaaaa", "static-decompile", None,
            source="dispatch", claim="C-first", dispatch_id="dispatch-1",
            arm_key_col=q_cells.arm_key(
                "static-decompile", "facts_snapshot", "none", 1),
        )["appended"]
        assert q_cells.append_observation(
            ws, "aaaaaaaaaaaa", "static-decompile", 0.8,
            source="settlement", claim="C-first", dispatch_id="dispatch-1",
            arm_key_col=q_cells.arm_key(
                "static-decompile", "facts_snapshot", "none", 1),
            credit_kind=q_cells.CREDIT_KIND_STEP_REWARD,
        )["appended"]
    return ws


@pytest.fixture
def learned_ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws = tmp_path / "case"
    monkeypatch.setenv("KUNGLAO_POSTERIOR_STORE", str(tmp_path / "isolated"))
    return _build_case(ws, learned=True)


# ------------------------------------------------------ default identity

def test_default_method_sample_matches_current_golden(learned_ws: Path,
                                                         monkeypatch):
    monkeypatch.delenv("KUNGLAO_SCHEDULER", raising=False)
    receipt = strategy_store.PosteriorStrategyStore(
        learned_ws).method_sample("aaaaaaaaaaaa")
    assert receipt == METHOD_SAMPLE_GOLDEN


def test_default_reconcile_matches_current_golden(learned_ws: Path,
                                                     monkeypatch):
    monkeypatch.delenv("KUNGLAO_SCHEDULER", raising=False)
    view = strategy_store.reconcile_declaration(learned_ws, None)
    assert view == RECONCILE_GOLDEN


@pytest.mark.parametrize("value", ["dts", "TRUE", "1", "uniform ", " Uniform"])
def test_non_exact_switch_values_leave_the_default_path_identical(
        learned_ws: Path, monkeypatch, value):
    monkeypatch.setenv("KUNGLAO_SCHEDULER", value)
    receipt = strategy_store.PosteriorStrategyStore(
        learned_ws).method_sample("aaaaaaaaaaaa")
    assert receipt == METHOD_SAMPLE_GOLDEN


# ------------------------------------------------------- the uniform arm

def test_uniform_sample_flattens_prior_and_drops_learned_cells(
        learned_ws: Path, monkeypatch):
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    receipt = strategy_store.PosteriorStrategyStore(
        learned_ws).method_sample("aaaaaaaaaaaa")
    assert receipt["scheduler"] == "uniform"
    # the switch changes the draw law, never the authorized candidate set
    assert set(receipt["candidates"]) == set(METHOD_SAMPLE_GOLDEN["candidates"])
    for family, cand in receipt["candidates"].items():
        # no learned Q: every cell posterior stays the day-one Beta(1,1)
        assert (cand["alpha"], cand["beta"]) == (1.0, 1.0), family
        # equal-weight candidates: the flat 1.0 prior
        assert cand["p_llm"] == 1.0, family
        # the flat law: score = theta (flat prior, no learned extras)
        assert cand["weight"] == pytest.approx(cand["theta"], abs=1e-4), family
        # learned provenance withheld: no history/case weight tags
        assert not any(tag.endswith("_weight")
                       for tag in receipt["candidate_sources"][family]), family
    assert receipt["prior_source"] == "llm_prior"
    assert receipt["probability_source"] == "unknown"


def test_uniform_draw_matches_its_own_cold_start(
        tmp_path: Path, monkeypatch):
    import random

    learned = _build_case(tmp_path / "learned", learned=True)
    virgin = _build_case(tmp_path / "virgin", learned=False)
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    # the same seed: what differs between the two draws must then be
    # ONLY the learned state — and under uniform there is none.
    monkeypatch.setattr(q_cells, "q_cells_seed_state",
                        lambda _ws: (random.Random(3), 0))
    learned_receipt = strategy_store.PosteriorStrategyStore(
        learned).method_sample("aaaaaaaaaaaa")
    virgin_receipt = strategy_store.PosteriorStrategyStore(
        virgin).method_sample("aaaaaaaaaaaa")
    assert learned_receipt == virgin_receipt
    assert learned_receipt["scheduler"] == "uniform"
    for cand in learned_receipt["candidates"].values():
        assert (cand["alpha"], cand["beta"]) == (1.0, 1.0)


def test_uniform_reconcile_suggestions_ignore_credit(
        learned_ws: Path, monkeypatch):
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    # the uniform draw ignores the learned credit: the reconcile view
    # renders the flat law on every candidate
    view = strategy_store.reconcile_declaration(learned_ws, None)
    assert view["sampled_family"] == view["actual_method_family"]
    for family, cand in view["candidates"].items():
        assert cand["p_llm"] == 1.0, family
        assert (cand["alpha"], cand["beta"]) == (1.0, 1.0), family
        assert not any(tag.endswith("_weight")
                       for tag in view["candidate_sources"][family]), family
    # the probability/credit attribution faces are NOT part of this
    # switch (recording stays untouched): the honest unknown-law face
    assert view["propensity"] is None
    assert view["probability_source"] == "unknown"


def test_uniform_sampling_records_nothing_new(learned_ws: Path,
                                              monkeypatch):
    log = learned_ws / "runs" / "experience.jsonl"
    before = log.read_text() if log.exists() else ""
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    store = strategy_store.PosteriorStrategyStore(learned_ws)
    store.method_sample("aaaaaaaaaaaa")
    strategy_store.reconcile_declaration(learned_ws, None)
    after = log.read_text() if log.exists() else ""
    assert after == before


# ------------------------------------------------------ registry sync

def test_registry_syncs_scheduler_owner_to_strategy_store():
    import runtime_switches as rs

    spec = rs.SWITCHES["KUNGLAO_SCHEDULER"]
    assert (spec.type, spec.default) == ("str", "")
    assert spec.owner == "scripts/rlvr/strategy_store.py"
    assert "strategy_store" in spec.doc and "checkpoints" in spec.doc