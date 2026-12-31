#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The production learning switch — KUNGLAO_SCHEDULER=uniform must take
effect at the production sampling entries (the e2e envelope sampler and
the loop's chain decision) without touching the default path.

Two hard pins — the acceptance bar of the slice:

  * the default path is seed-pinned and switch-invariant: every
    non-exact switch value reproduces the no-env receipt identically
    (the same seeded draw compared against the no-env face itself);
  * the uniform arm draws without the learned Q (day-one Beta(1,1)
    cells), with equal-weight candidates over the authorized support,
    and never touches recording.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from e2e import checkpoints
from method_families import candidate_support
from rlvr import priors, q_cells


def _build_case(root: Path, *, learned: bool) -> Path:
    """One intake-seeded workspace; ``learned`` additionally banks one
    settled observation into the static-decompile cell (the fixture the
    learned-state contrast pins are captured on)."""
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

@pytest.mark.parametrize("value", ["dts", "TRUE", "1", "uniform ", " Uniform"])
def test_non_exact_switch_values_leave_the_default_path_identical(
        learned_ws: Path, monkeypatch, value):
    monkeypatch.delenv("KUNGLAO_SCHEDULER", raising=False)
    default_fam, default_receipt = checkpoints._sample_envelope_family(
        learned_ws, seed=5)
    assert default_fam and default_receipt is not None
    monkeypatch.setenv("KUNGLAO_SCHEDULER", value)
    fam, receipt = checkpoints._sample_envelope_family(learned_ws, seed=5)
    assert (fam, receipt) == (default_fam, default_receipt)


# ------------------------------------------------------- the uniform arm

def test_uniform_sample_flattens_prior_and_drops_learned_cells(
        learned_ws: Path, monkeypatch):
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    _fam, receipt = checkpoints._sample_envelope_family(learned_ws)
    assert receipt["scheduler"] == "uniform"
    # the switch changes the draw law, never the authorized candidate set
    assert set(receipt["candidates"]) == set(candidate_support(learned_ws))
    for family, cand in receipt["candidates"].items():
        # no learned Q: every cell posterior stays the day-one Beta(1,1)
        assert (cand["alpha"], cand["beta"]) == (1.0, 1.0), family
        # equal-weight candidates: the flat 1.0 prior
        assert cand["p_llm"] == 1.0, family
        # the flat law: score = theta (flat prior, no learned extras)
        assert cand["weight"] == pytest.approx(cand["theta"], abs=1e-4), family
        # learned provenance withheld: the sources name the registry only
        assert receipt["candidate_sources"][family] == ["registry"], family
    assert receipt["prior_source"] == "registry"


def test_uniform_draw_matches_its_own_cold_start(
        tmp_path: Path, monkeypatch):
    learned = _build_case(tmp_path / "learned", learned=True)
    virgin = _build_case(tmp_path / "virgin", learned=False)
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    # the same seed: what differs between the two draws must then be
    # ONLY the learned state — and under uniform there is none.
    learned_receipt = checkpoints._sample_envelope_family(
        learned, seed=3)[1]
    virgin_receipt = checkpoints._sample_envelope_family(
        virgin, seed=3)[1]
    assert learned_receipt == virgin_receipt
    assert learned_receipt["scheduler"] == "uniform"
    for cand in learned_receipt["candidates"].values():
        assert (cand["alpha"], cand["beta"]) == (1.0, 1.0)


def test_uniform_sampling_records_nothing_new(learned_ws: Path,
                                              monkeypatch):
    log = learned_ws / "runs" / "experience.jsonl"
    before = log.read_text() if log.exists() else ""
    monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
    _fam, receipt = checkpoints._sample_envelope_family(learned_ws)
    assert receipt is not None
    after = log.read_text() if log.exists() else ""
    assert after == before


# ------------------------------------------------------ registry sync

def test_registry_syncs_scheduler_owner_to_the_sampling_entries():
    import runtime_switches as rs

    spec = rs.SWITCHES["KUNGLAO_SCHEDULER"]
    assert (spec.type, spec.default) == ("str", "")
    assert spec.owner == "scripts/e2e/checkpoints.py"
    assert "checkpoints" in spec.doc and "chain decision" in spec.doc
