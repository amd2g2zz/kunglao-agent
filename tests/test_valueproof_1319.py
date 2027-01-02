# -*- coding: utf-8 -*-
"""tests/test_valueproof_1319.py — contract pins for the value-proof
program (issue 1319): pre-registration integrity, the L1 arena's
determinism and switch invariants, the H1/H2a property pins, the G
wiring probe, and the docker-free operational faults."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _valueproof1319 as vp  # noqa: E402
import _valueproof_ablation1319 as ablation  # noqa: E402
import _valueproof_faults1319 as faults  # noqa: E402
import _valueproof_l2_1319 as l2  # noqa: E402
import _valueproof_props_1319 as props  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402

PREREG_MD = ROOT / "docs" / "benchmarks" / "value-proof-1319-preregistration.md"

TRUTH = vp.ArenaTruth(
    claims={"C-001": 0.95, "C-002": 0.5, "C-003": 0.1},
    arms={"dynamic-trace": 0.95, "hypothesis-falsification": 0.3,
          "static-decompile": 0.0},
    dead_arm="static-decompile", cost_tokens=3000.0, cost_seconds=3.0)


class TestPreregistration:
    def test_loads_and_schema(self):
        prereg = vp.Preregistration()
        assert prereg.section("schema") == "value-proof-preregistration/1"
        assert prereg.section("base_commit")
        assert prereg.sha256

    def test_every_hypothesis_has_direction_and_falsifier(self):
        prereg = vp.Preregistration()
        hyps = prereg.section("hypotheses")
        for hid in ("H1a", "H1b", "H1c", "H2a", "H2b_scripted",
                    "H2b_real", "H2c", "H2d", "H3a", "H3b", "H3c",
                    "H3d", "A", "B", "faults"):
            assert hid in hyps, hid
            assert hyps[hid]["expected_direction"], hid
            assert hyps[hid]["falsifier"], hid
            assert hid in prereg.section("thresholds"), hid

    def test_markdown_names_every_hypothesis(self):
        text = PREREG_MD.read_text(encoding="utf-8")
        for hid in ("H1a", "H1b", "H1c", "H2a", "H2b", "H2c", "H2d",
                    "H3a", "H3b", "H3c", "H3d", "super-additivity"):
            assert hid in text, hid

    def test_seed_lists_match_rules(self):
        prereg = vp.Preregistration()
        l1 = prereg.seeds("l1")
        assert l1 == list(range(101, 113))
        assert prereg.seeds("l1_fault") == l1[:6]
        l2_rule = [s for s in range(100, 300)
                   if l2.RealSampleSeeds.is_valid(s)][:8]
        assert prereg.seeds("l2") == l2_rule
        assert prereg.seeds("l2_h1c") == l2_rule[:4]

    def test_bench_dead_seed_rule(self):
        prereg = vp.Preregistration()
        arms = {f: 1.0
                for f in sorted(
                    __import__("method_families").registered_tokens())}
        dead = []
        for seed in range(200):
            rec = qc.sample_method_family(
                "0123456789ab", arms, qc.InMemoryStore(()),
                rng=__import__("random").Random(seed))
            if rec["family"] == "static-decompile":
                dead.append(seed)
        assert prereg.seeds("bench_dead") == dead[:8]

    def test_world_truth_constants(self):
        prereg = vp.Preregistration()
        truth = prereg.l1_truth()
        assert truth == TRUTH
        assert truth.r_success() == 1.0
        assert truth.r_failure() == pytest.approx(-0.300833333, abs=1e-6)


class TestL1ArenaInvariants:
    @staticmethod
    def _run(seed: int, bits: str, decisions: int):
        arena = vp.L1Arena(TRUTH)
        return arena.run(seed, vp.SwitchState.from_bits(bits), decisions)

    def test_same_seed_replays_identically(self):
        a = self._run(7, "110", 6)
        b = self._run(7, "110", 6)
        assert a.summary() == b.summary()
        assert [(r.family, r.claim, r.ok, r.r_step, r.belief_regret)
                for r in a.records] == \
            [(r.family, r.claim, r.ok, r.r_step, r.belief_regret)
             for r in b.records]

    def test_credit_only_equals_bare_stream(self):
        bare = self._run(11, "000", 8)
        credit = self._run(11, "100", 8)
        assert [r.family for r in bare.records] == \
            [r.family for r in credit.records]
        assert [r.claim for r in bare.records] == \
            [r.claim for r in credit.records]
        assert bare.summary() == credit.summary()

    def test_g_on_equals_g_off_stream(self):
        without = self._run(11, "110", 8)
        with_g = self._run(11, "111", 8)
        assert without.summary() == with_g.summary()

    def test_shuffled_credit_differs_from_bare(self):
        bare = self._run(11, "000", 8)
        shuffled = self._run(11, "010", 8)
        assert any(r.family != b.family
                   for r, b in zip(shuffled.records, bare.records)) \
            or shuffled.summary() != bare.summary()

    def test_all_eight_arms_run(self):
        arena = vp.L1Arena(TRUTH)
        for bits in ablation.MATRIX_BITS:
            run = arena.run(3, vp.SwitchState.from_bits(bits), 4)
            assert len(run.records) == 4
            assert 0.0 <= run.success_rate() <= 1.0


class TestH1H2aProperties:
    def test_h1a_counterfactual_attribution(self):
        result = props.CounterfactualL1(TRUTH).run()
        assert result["attribution_all"] is True
        assert len(result["steps"]) == 3
        assert result["max_neighbor_delta"] == 0.0
        assert all(s["neighbor_rows_identical"] for s in result["steps"])

    def test_h1b_cost_quadrant_table(self):
        world = vp.Preregistration().section("world")["quadrants"]
        result = props.CostQuadrantTable(
            completions=world["completions"],
            cost_cells=world["cost_cells"],
            tokens_norm=world["tokens_norm"],
            seconds_norm=world["seconds_norm"]).run()
        assert result["n_cells"] == 25
        assert result["all_match"] is True
        assert result["high_return_full"] is True
        assert result["low_return_negative"] is True
        assert result["low_return_max_cost_saturated"] is True
        assert result["mid_headroom"] is True

    def test_h2a_dose_response(self):
        th = vp.Preregistration().threshold("H2a", "r_values")
        result = props.DoseResponse(
            TRUTH, r_values=th, steps=30).run()
        assert result["directional_all"] is True
        assert result["variance_all"] is True
        assert result["max_final_gap"] <= 0.05


class TestWiringAndFaults:
    def test_regret_wiring_is_a_read_face(self):
        probe = ablation.RegretWiringProbe().scan()
        assert probe["g_collapsed"] is True
        assert probe["behavioral_consumers"] == []
        assert "scripts/event_loop.py" in probe["append_consumers"]

    def test_operational_faults_without_docker(self):
        ops = faults.OperationalFaults(TRUTH, crash_vehicle=None)
        dup = ops.duplicate_settlement()
        assert dup["idempotent"] is True
        forged = ops.forged_identity()
        assert forged["refused"] is True
        ooo = ops.out_of_order_join()
        assert ooo["join_stable"] is True
        missing = ops.missing_receipt()
        assert missing["no_crash"] is True
        assert missing["n_skipped"] == 1
        assert missing["orphan_join"] == [None, 0]

    def test_cold_start_probe(self):
        result = faults.ColdStartProbe(TRUTH).run()
        assert result["cold_spread"] <= 0.001
        assert result["failure_arm_probability"] > 0.1
        assert result["failure_min_arm_probability"] > 0.1
        assert result["success_arm_probability"] < 0.95

    def test_bootstrap_reproducible_and_signed(self):
        boot = vp.Bootstrap(500, 1319)
        a = boot.mean_ci([1.0, 2.0, 3.0], tag="t")
        b = boot.mean_ci([1.0, 2.0, 3.0], tag="t")
        assert a == b
        pos = boot.stat_ci([0.1, 0.2, 0.3, 0.4], tag="p")
        assert boot.excludes_zero_positive(pos)
        neg = boot.stat_ci([-0.1, -0.2, -0.3, -0.4], tag="n")
        assert boot.excludes_zero_negative(neg)


class TestRealSampleSeedRule:
    def test_valid_seed_rule_is_deterministic(self):
        seeds = l2.RealSampleSeeds.valid_seeds(14)
        assert seeds == [2, 6, 15, 17, 20, 36, 38, 54, 55, 66, 69, 75,
                         76, 78]
        assert l2.RealSampleSeeds.stage1_pick(2) == "C-001"
        assert l2.RealSampleSeeds.stage2_pick(2) == "C-002"

    def test_engagement_spec_clones_license_claims(self):
        spec = l2.LicenseEngagementSpec(l2.UnitSpec(), 3)
        rows = spec.stages()
        assert [r["claim"] for r in rows] == ["C-101", "C-102", "C-103"]
        assert all(r["action_id"] == "step-3" for r in rows)
        assert len({r["artifact"] for r in rows}) == 3

    def test_family_conditioned_runner_artifacts(self):
        runner = l2.FamilyConditionedRunner.__new__(
            l2.FamilyConditionedRunner)
        spec = l2.UnitSpec()
        runner.spec = spec
        runner.family = "dynamic-trace"
        assert runner._worker_value(Path("."), "stage-3") == spec.verify_ok
        runner.family = "static-decompile"
        assert runner._worker_value(Path("."), "stage-3") == \
            str(spec.static_decoy()["decoy_serial"])
        runner.family = "other-family"
        assert runner._worker_value(Path("."), "stage-3") == \
            l2.FamilyConditionedRunner.WRONG_SERIAL
