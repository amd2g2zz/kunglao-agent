# -*- coding: utf-8 -*-
"""tests/test_suppression_replay_1306.py — replay before hard suppression.

Pins (#1306):
  1. History/no-history contrast: a family with a PROVEN production
     history plus N fresh failures keeps nonzero sampling at warn level
     (a sampling penalty, never exclusion); a family with no production
     history suppresses to exclusion (weight 0, selection probability 0).
  2. Replay determinism: the replay evidence document is a
     byte-deterministic projection over the ledger rows (same rows ->
     same bytes and digest; the evidence names the PROVEN receipts).
  3. Sample-size label: the evidence carries the sample size with the
     rule-of-three 0-on-n upper bound when no PROVEN receipt exists.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import q_cells  # noqa: E402
from rlvr import suppression  # noqa: E402

SIG = "a" * 12
FAM_PROVEN = "static-decompile"
FAM_DEAD = "dynamic-trace"


def _arm(family: str) -> str:
    return f"{family}|facts_snapshot|none|0"


def _fail_row(family: str, ts: str = "2026-12-30T00:00:00Z") -> dict:
    """One settled step-reward failure row (r_step = -1 -> p = 0)."""
    return {"schema": q_cells.OBS_SCHEMA, "ts": ts,
            "source": "settlement", "signature_hash": SIG,
            "method_family": family, "arm_key": _arm(family),
            "credit": -1.0, "cost_t": 0.0,
            "credit_kind": q_cells.CREDIT_KIND_STEP_REWARD}


def _proven_row(family: str, claim: str = "C-PROVEN") -> dict:
    """One PROVEN production outcome row (claim-level A1 settlement)."""
    return {"schema": q_cells.OBS_SCHEMA, "ts": "2026-12-31T00:00:00Z",
            "source": "a1", "signature_hash": SIG,
            "method_family": family, "arm_key": _arm(family),
            "dispatch_id": f"disp-{claim}", "claim": claim,
            "credit": 0.9,
            "reward_block": {"settlement_kind": "PROVEN", "r": 0.9},
            "credit_kind": q_cells.CREDIT_KIND_A1_REWARD}


def _rows(n_failures: int = 200) -> list[dict]:
    """PROVEN history for FAM_PROVEN, then a fresh failure streak for
    both families (interleaved so both carry recent failure mass)."""
    rows = [_proven_row(FAM_PROVEN)]
    for _ in range(n_failures):
        rows.append(_fail_row(FAM_PROVEN))
        rows.append(_fail_row(FAM_DEAD))
    return rows


# ------------------------------------------------------ the guard face

class TestSuppressionGuard:
    def test_proven_history_caps_at_warn_no_history_excludes(self):
        weights = {FAM_PROVEN: 0.001, FAM_DEAD: 0.001}
        gauge = {FAM_PROVEN: 0.001, FAM_DEAD: 0.001}
        out, decisions = suppression.apply_suppression_guard(
            weights, gauge, _rows())
        # the PROVEN-history family keeps nonzero sampling (warn-level)
        assert out[FAM_PROVEN] == pytest.approx(suppression.WARN_FLOOR)
        assert decisions[FAM_PROVEN]["level"] == "warn"
        assert out[FAM_PROVEN] > 0.0
        # the no-history family suppresses to exclusion unchanged
        assert out[FAM_DEAD] == 0.0
        assert decisions[FAM_DEAD]["level"] == "excluded"

    def test_family_above_the_warn_floor_is_untouched(self):
        out, decisions = suppression.apply_suppression_guard(
            {FAM_DEAD: 0.4}, {FAM_DEAD: 0.4}, _rows())
        assert out[FAM_DEAD] == 0.4
        assert decisions == {}

    def test_replay_names_the_proven_receipts(self):
        _out, decisions = suppression.apply_suppression_guard(
            {FAM_PROVEN: 0.001}, {FAM_PROVEN: 0.001}, _rows())
        evidence = decisions[FAM_PROVEN]["replay"]
        assert evidence["schema"] == suppression.REPLAY_SCHEMA
        assert evidence["proven_receipts"] == ["disp-C-PROVEN"]
        assert evidence["proven_count"] == 1
        assert evidence["sample_size"] == 201  # 1 PROVEN + 200 failures
        assert evidence["bound_shape"] == "observed"


# ------------------------------------------------------ determinism

class TestReplayDeterminism:
    def test_replay_is_byte_deterministic_from_the_ledger(self):
        a = suppression.SuppressionReplay(FAM_PROVEN, _rows()).to_doc()
        b = suppression.SuppressionReplay(FAM_PROVEN, _rows()).to_doc()
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
        assert a == b and a["digest"] == b["digest"]

    def test_replay_depends_only_on_the_rows(self):
        base = suppression.SuppressionReplay(FAM_PROVEN, _rows()).to_doc()
        changed = suppression.SuppressionReplay(
            FAM_PROVEN, _rows() + [_fail_row(FAM_PROVEN)]).to_doc()
        assert changed["sample_size"] == base["sample_size"] + 1
        assert changed["digest"] != base["digest"]

    def test_other_family_rows_do_not_move_the_replay(self):
        rows = _rows()
        plain = suppression.SuppressionReplay(FAM_PROVEN, rows).to_doc()
        extra = rows + [_proven_row(FAM_DEAD, claim="C-OTHER")]
        again = suppression.SuppressionReplay(FAM_PROVEN, extra).to_doc()
        assert again == plain


# ------------------------------------------------------ evidence label

class TestEvidenceLabel:
    def test_zero_on_n_carries_the_rule_of_three_bound(self):
        replay = suppression.SuppressionReplay(FAM_DEAD, _rows())
        doc = replay.to_doc()
        assert doc["proven_count"] == 0 and doc["proven_receipts"] == []
        assert doc["bound_shape"] == "rule-of-three"
        n = doc["sample_size"]
        assert n == 200
        assert doc["upper_bound"] == pytest.approx(
            min(1.0, suppression.RULE_OF_THREE / n))

    def test_empty_sample_reads_the_conservative_bound(self):
        doc = suppression.SuppressionReplay(FAM_DEAD, []).to_doc()
        assert doc["sample_size"] == 0
        assert doc["upper_bound"] == 1.0
        assert doc["bound_shape"] == "rule-of-three"


# ---------------------------------------------- the sampler consumes it

def _sample(rows, rng_seed: int = 5) -> dict:
    store = q_cells.InMemoryStore(rows)
    return q_cells.sample_method_family(
        SIG, {FAM_PROVEN: 1.0, FAM_DEAD: 1.0}, store,
        rng=random.Random(rng_seed))


class TestSamplerPin:
    def test_history_family_keeps_nonzero_sampling_feasible(self):
        """N fresh failures drive both families to the exclusion level;
        the replay keeps the PROVEN-history family samplable at warn
        level and excludes the no-history family."""
        receipt = _sample(_rows())
        cands = receipt["candidates"]
        proven = cands[FAM_PROVEN]
        dead = cands[FAM_DEAD]
        assert proven["suppression"]["level"] == "warn"
        assert proven["suppression"]["weight_after"] >= \
            suppression.WARN_FLOOR
        assert proven["selection_probability"] > 0.0
        assert dead["suppression"]["level"] == "excluded"
        assert dead["suppression"]["weight_after"] == 0.0
        assert dead["selection_probability"] == 0.0

    def test_no_history_family_is_never_drawn(self):
        drawn = {_sample(_rows(), rng_seed=s)["family"] for s in range(40)}
        assert FAM_DEAD not in drawn
        assert FAM_PROVEN in drawn

    def test_unsuppressed_families_carry_no_suppression_block(self):
        rows = [_proven_row(FAM_DEAD)]
        receipt = _sample(rows)
        assert "suppression" not in receipt["candidates"][FAM_PROVEN]
        assert "suppression" not in receipt["candidates"][FAM_DEAD]
