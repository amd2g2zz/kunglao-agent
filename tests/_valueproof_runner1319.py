# -*- coding: utf-8 -*-
"""Runner for the pre-registered value-proof experiment (issue 1319).

CLI (from the repository root):
    uv run python tests/_valueproof_runner1319.py --out <results.json> \
        [--bundle-out <bundle.json>] [--sections all|...]

The runner loads the committed pre-registration file, executes every
experiment, evaluates the pre-registered thresholds into PASS/FAIL
verdict rows, and writes a deterministic results document (no wall
clock, no uuid, no absolute path).
"""
from __future__ import annotations

import os
import sys
import tempfile

if __name__ == "__main__":
    _HOME = tempfile.mkdtemp(prefix="vp1319-home-")
    os.environ["HOME"] = _HOME
    os.environ["USERPROFILE"] = _HOME

import argparse  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _valueproof1319 import (  # noqa: E402
    ArenaTruth, Bootstrap, L1Arena, Preregistration, RESULTS_SCHEMA,
    SwitchState, ToleranceCheck, round6, stable_rng)
from _valueproof_props_1319 import (  # noqa: E402
    CostQuadrantTable, CounterfactualL1, DoseResponse)
from _valueproof_ablation1319 import (  # noqa: E402
    AblationMatrix, RegretWiringProbe, SuperAdditivity)
from _valueproof_faults1319 import (  # noqa: E402
    CalibrationPriorRun, ColdStartProbe, CreditNoiseSweep,
    DelayedSettlement, NonStationarityRun, OperationalFaults,
    RewardNoiseSweep, mean, rank_correlation)
from _valueproof_l2_1319 import (  # noqa: E402
    BundleCarrier, CounterfactualRun, CrashResumeVehicle,
    EngagementExperiment, ProgressCorrelation, RealSampleSeeds,
    SampleRuntime)
import bench_repeat_miss as bench  # noqa: E402

ALL_SECTIONS = ("h1a_l1", "h1b", "h1c", "h2a", "matrix", "h3b", "h2b_scripted",
                "h2b_real", "faults", "determinism")


class VerdictBook:
    """Collects pre-registered threshold checks."""

    def __init__(self):
        self.rows: list[dict] = []

    def check(self, check_id: str, hypothesis: str, description: str,
              threshold, observed, passed: bool) -> bool:
        row = ToleranceCheck(check_id, hypothesis, description, threshold,
                             observed, bool(passed))
        self.rows.append(row.to_doc())
        return bool(passed)

    def by_hypothesis(self) -> dict:
        out: dict[str, dict] = {}
        for row in self.rows:
            hid = row["hypothesis"]
            block = out.setdefault(hid, {"checks": [], "passed": 0,
                                         "failed": 0})
            block["checks"].append(row)
            block["passed" if row["verdict"] == "PASS" else "failed"] += 1
        for block in out.values():
            block["verdict"] = (
                "PASS" if block["failed"] == 0
                else "FAIL" if block["passed"] == 0 else "MIXED")
        return out

    def failed_ids(self) -> list[str]:
        return [r["id"] for r in self.rows if r["verdict"] == "FAIL"]

    def to_doc(self) -> dict:
        return {"total": len(self.rows),
                "passed": sum(1 for r in self.rows
                              if r["verdict"] == "PASS"),
                "failed": sum(1 for r in self.rows
                              if r["verdict"] == "FAIL"),
                "failed_ids": self.failed_ids(),
                "checks": list(self.rows)}


class ValueProofRunner:
    """Executes the value-proof program sections and evaluates them."""

    def __init__(self, prereg: Preregistration, *, work_root: Path | None = None,
                 progress=None):
        self.prereg = prereg
        self.bootstrap = Bootstrap(
            prereg.section("bootstrap")["resamples"],
            prereg.section("bootstrap")["seed"],
            prereg.section("bootstrap")["ci"])
        self.truth = prereg.l1_truth()
        self.work_root = Path(work_root) if work_root is not None else Path(
            tempfile.mkdtemp(prefix="vp1319-work-"))
        self.work_root.mkdir(parents=True, exist_ok=True)
        self.progress = progress or (lambda message: None)
        self.book = VerdictBook()
        self.sections: dict = {}
        self.findings: list[dict] = []
        self._runtime = None
        self.seed_info: dict = {}

    # -------------------------------------------------- helpers

    def _paired(self, a: list[float], b: list[float], tag: str) -> dict:
        return self.bootstrap.stat_ci([x - y for x, y in zip(a, b)],
                                      tag=tag)

    def _runtime_ready(self) -> SampleRuntime:
        if self._runtime is None:
            self.progress("preparing docker runtime")
            self._runtime = SampleRuntime(base=self.work_root / "runtime"
                                          ).ensure()
        return self._runtime

    # -------------------------------------------------- H1b

    def section_h1b(self) -> dict:
        self.progress("section h1b: cost-quadrant table")
        world = self.prereg.section("world")["quadrants"]
        result = CostQuadrantTable(
            completions=world["completions"],
            cost_cells=world["cost_cells"],
            tokens_norm=world["tokens_norm"],
            seconds_norm=world["seconds_norm"],
            completion_weight=world["completion_weight"],
            milestone_weight=world["milestone_weight"]).run()
        tolerance = self.prereg.threshold("H1b", "tolerance")
        n_cells = self.prereg.threshold("H1b", "n_cells")
        self.book.check(
            "h1b.table", "H1b",
            "every cell equals the independent cost-quadrant formula",
            {"n_cells": n_cells, "tolerance": tolerance},
            {"n_cells": result["n_cells"],
             "mismatches": [c for c in result["cells"] if not c["match"]]},
            result["n_cells"] == n_cells and result["all_match"])
        self.book.check(
            "h1b.high_return_full", "H1b",
            "completion 1.0 banks full credit at every cost",
            "r == 1.0 at all cost cells", result["high_return_full"],
            result["high_return_full"])
        self.book.check(
            "h1b.low_return_negative", "H1b",
            "low return plus high cost banks negative credit",
            "r == -cost_term < 0 for completion 0 at (3000, 3)",
            result["low_return_negative"], result["low_return_negative"])
        self.book.check(
            "h1b.low_return_max_cost", "H1b",
            "low return at maximal cost saturates at -1.0",
            "r == -1.0 for completion 0 at (10000, 3600)",
            result["low_return_max_cost_saturated"],
            result["low_return_max_cost_saturated"])
        self.book.check(
            "h1b.mid_headroom", "H1b",
            "completion 0.5 pays the cost in proportion to its headroom",
            "r == 0.5 - 0.5 * cost_term", result["mid_headroom"],
            result["mid_headroom"])
        self.sections["h1b"] = {
            "cells": result["cells"],
            "n_cells": result["n_cells"],
            "all_match": result["all_match"],
        }
        return self.sections["h1b"]

    # -------------------------------------------------- H2a

    def section_h2a(self) -> dict:
        self.progress("section h2a: dose response")
        th = self.prereg.section("thresholds")["H2a"]
        result = DoseResponse(self.truth, r_values=th["r_values"],
                              steps=th["steps"]).run()
        self.book.check(
            "h2a.directional", "H2a",
            "posterior mean moves monotonically toward (r+1)/3",
            "monotone toward p for all r", result["directional_all"],
            result["directional_all"])
        self.book.check(
            "h2a.variance_shrinks", "H2a",
            "Beta variance shrinks strictly with each observation",
            "strictly decreasing variance for all r",
            result["variance_all"], result["variance_all"])
        self.book.check(
            "h2a.convergence", "H2a",
            "posterior mean reaches p within the tolerance",
            {"final_gap_max": th["final_gap_max"]},
            result["max_final_gap"],
            result["max_final_gap"] <= th["final_gap_max"])
        self.sections["h2a"] = result
        return result

    # -------------------------------------------------- H1a L1

    def section_h1a_l1(self) -> dict:
        self.progress("section h1a_l1: counterfactual attribution")
        th = self.prereg.section("thresholds")["H1a"]
        result = CounterfactualL1(self.truth).run()
        self.book.check(
            "h1a.l1_attribution", "H1a",
            "swapping step k's artifact moves only step k's arm cell",
            {"steps": th["l1_steps"],
             "max_neighbor_delta": th["max_neighbor_delta"]},
            {"steps": result["steps"],
             "max_neighbor_delta": result["max_neighbor_delta"]},
            result["attribution_all"]
            and result["max_neighbor_delta"] <= th["max_neighbor_delta"])
        self.sections["h1a_l1"] = result
        return result

    # -------------------------------------------------- matrix + A/B + H2d/H3a/H3c/H3d

    def section_matrix(self) -> dict:
        self.progress("section matrix: 2^3 ablation matrix")
        seeds = self.prereg.seeds("l1")
        decisions = int(self.prereg.section("seeds")["l1_decisions"])
        matrix = AblationMatrix(self.truth, self.bootstrap, seeds=seeds,
                                decisions=decisions)
        runs_by_arm, evidence = matrix.run()
        sa = SuperAdditivity(self.bootstrap, runs_by_arm).run()
        probe = RegretWiringProbe().scan()
        verdicts = self._evaluate_matrix(runs_by_arm, sa, probe)
        h3a = self._evaluate_h3a(runs_by_arm)
        h3c = self._evaluate_h3c(runs_by_arm)
        h3d = self._evaluate_h3d(runs_by_arm)
        h2d = self._evaluate_h2d(runs_by_arm)
        results = {
            "evidence": evidence,
            "super_additivity": sa,
            "wiring_probe": probe,
            "h2d": h2d,
            "h3a": h3a,
            "h3c": h3c,
            "h3d": h3d,
            "g_collapse": verdicts["g_collapse"],
        }
        self.sections["matrix"] = results
        return results

    def _success(self, runs, bits: str) -> list[float]:
        return [r.success_rate() for r in runs[bits]]

    def _evaluate_matrix(self, runs, sa: dict, probe: dict) -> dict:
        th = self.prereg.section("thresholds")["A"]
        g_th = self.prereg.section("thresholds")["B"]
        p = {bits: self._success(runs, bits) for bits in sa["P"]}
        ci = {bits: sa["P"][bits] for bits in sa["P"]}
        p100_diff = ci["100"]["mean"] - ci["000"]["mean"]
        self.book.check(
            "A.credit_only_no_effect", "A",
            "P(100) equals P(000): credit alone is a ledger",
            {"abs_diff_max": th["single_abs_diff_max"]},
            {"P100": ci["100"]["mean"], "P000": ci["000"]["mean"],
             "diff": round6(p100_diff)},
            abs(p100_diff) <= th["single_abs_diff_max"])
        self.book.check(
            "A.reward_without_credit", "A",
            "P(010) <= P(000): reward without attribution trains on noise",
            "P010 <= P000",
            {"P010": ci["010"]["mean"], "P000": ci["000"]["mean"]},
            ci["010"]["mean"] <= ci["000"]["mean"])
        d_cr_c = self._paired(p["110"], p["100"], "A-CR-C")
        self.book.check(
            "A.CR_beats_C", "A",
            "P(110) > P(100) with a separated CI",
            "CI lower bound > 0", d_cr_c,
            self.bootstrap.excludes_zero_positive(d_cr_c))
        d_cr_r = self._paired(p["110"], p["010"], "A-CR-R")
        self.book.check(
            "A.CR_beats_R", "A",
            "P(110) > P(010) with a separated CI",
            "CI lower bound > 0", d_cr_r,
            self.bootstrap.excludes_zero_positive(d_cr_r))
        d_full = self._paired(p["111"], p["110"], "A-full-CR")
        self.book.check(
            "A.full_beats_CR", "A",
            "P(111) > P(110): the regret-tuned next chain adds value",
            "CI lower bound > 0", d_full,
            self.bootstrap.excludes_zero_positive(d_full))
        loo_c = self._paired(p["111"], p["011"], "A-loo-C")
        self.book.check(
            "A.loo_C", "A",
            "leave-one-out C: P(111) - P(011) > 0",
            "CI lower bound > 0", loo_c,
            self.bootstrap.excludes_zero_positive(loo_c))
        loo_r = self._paired(p["111"], p["101"], "A-loo-R")
        self.book.check(
            "A.loo_R", "A",
            "leave-one-out R: P(111) - P(101) > 0",
            "CI lower bound > 0", loo_r,
            self.bootstrap.excludes_zero_positive(loo_r))
        loo_g = self._paired(p["111"], p["110"], "A-loo-G")
        self.book.check(
            "A.loo_G_collapse", "A",
            "leave-one-out G collapses: P(111) == P(110)",
            {"abs_max": th["g_collapse_abs_max"]}, loo_g,
            abs(loo_g["mean"]) <= th["g_collapse_abs_max"])
        g_equal = all(
            all(abs(a - b) <= 1e-9 for a, b in zip(p[bits], p[bits[:2] + "0"]))
            for bits in ("001", "011", "101", "111"))
        self.book.check(
            "A.g_collapse_streams", "A",
            "every G=1 arm duplicates its G=0 twin per seed",
            "max abs per-seed difference == 0", g_equal, g_equal)
        self.book.check(
            "A.g_wiring_read_face", "A",
            "the shipped regret scoreboard has no behavioral consumer",
            "behavioral_consumers == []",
            {"behavioral_consumers": probe["behavioral_consumers"],
             "append_consumers": probe["append_consumers"]},
            probe["g_collapsed"])
        gap = sa["super_additivity_gap"]
        self.book.check(
            "B.super_additivity", "B",
            "Delta_all > sum of single-factor effects",
            "CI lower bound > 0", gap,
            self.bootstrap.excludes_zero_positive(gap))
        i_cr = sa["interactions"]["CR"]
        self.book.check(
            "B.interaction_CR", "B",
            "C x R pairwise interaction > 0",
            "CI lower bound > 0", i_cr,
            self.bootstrap.excludes_zero_positive(i_cr))
        for name, key in (("interaction_CG", "CG"),
                          ("interaction_RG", "RG")):
            inter = sa["interactions"][key]
            self.book.check(
                f"B.{name}", "B",
                f"{key} interaction vanishes under the G collapse",
                {"abs_max": g_th["ratio_abs_max"]}, inter,
                abs(inter["mean"]) <= g_th["ratio_abs_max"])
        return {"g_collapse": {"streams_identical": g_equal,
                               "wiring": probe}}

    def _evaluate_h2d(self, runs) -> dict:
        th = self.prereg.section("thresholds")["H2d"]
        p = {bits: self._success(runs, bits) for bits in ("000", "010")}
        diff = self._paired(p["010"], p["000"], "placebo-bare")
        passed = (abs(diff["mean"]) <= th["abs_diff_max"]
                  and diff["hi"] <= th["ci_upper_max"])
        self.book.check(
            "h2d.placebo_no_improvement", "H2d",
            "shuffled reward-arm association yields no systematic gain",
            {"abs_diff_max": th["abs_diff_max"],
             "ci_upper_max": th["ci_upper_max"]},
            diff, passed)
        return {"placebo_minus_bare": diff}

    def _evaluate_h3a(self, runs) -> dict:
        th = self.prereg.section("thresholds")["H3a"]
        learner = runs["110"]
        uniform = runs["000"]
        l_reg = [r.cumulative_belief_regret() for r in learner]
        u_reg = [r.cumulative_belief_regret() for r in uniform]
        ratio = round(mean(l_reg) / mean(u_reg), 6)
        diff = self._paired(u_reg, l_reg, "h3a-u-l")
        self.book.check(
            "h3a.learner_lower", "H3a",
            "learner cumulative belief regret below the uniform curve",
            {"ratio_max": th["learner_ratio_max"],
             "ci": "lower bound of uniform - learner > 0"},
            {"ratio": ratio, "uniform_minus_learner": diff},
            ratio <= th["learner_ratio_max"]
            and self.bootstrap.excludes_zero_positive(diff))
        l_early = [r.early_belief_regret() for r in learner]
        l_late = [r.late_belief_regret() for r in learner]
        sub = self._paired(l_early, l_late, "h3a-sublinear")
        self.book.check(
            "h3a.sublinear", "H3a",
            "learner belief regret falls from the early to the late window",
            "CI lower bound of early - late > 0", sub,
            self.bootstrap.excludes_zero_positive(sub))
        u_early = [r.early_belief_regret() for r in uniform]
        u_late = [r.late_belief_regret() for r in uniform]
        u_ratio = round(mean(u_late) / mean(u_early), 6)
        self.book.check(
            "h3a.uniform_linear", "H3a",
            "uniform control curve stays flat",
            {"min": th["uniform_ratio_min"],
             "max": th["uniform_ratio_max"]},
            {"late_over_early": u_ratio},
            th["uniform_ratio_min"] <= u_ratio <= th["uniform_ratio_max"])
        return {
            "learner_cum_regret": self.bootstrap.mean_ci(
                l_reg, tag="h3a-l"),
            "uniform_cum_regret": self.bootstrap.mean_ci(
                u_reg, tag="h3a-u"),
            "ratio": ratio,
            "curves": {
                "learner_cumulative": [self._cumulative(r) for r in learner],
                "uniform_cumulative": [self._cumulative(r) for r in uniform],
            },
        }

    @staticmethod
    def _cumulative(run) -> list[float]:
        out: list[float] = []
        running = 0.0
        for rec in run.records:
            running += float(rec.belief_regret or 0.0)
            out.append(round(running, 6))
        return out

    def _evaluate_h3c(self, runs) -> dict:
        th = self.prereg.section("thresholds")["H3c"]
        learner = runs["110"]
        early = [r.early_belief_regret() for r in learner]
        late = [r.late_belief_regret() for r in learner]
        online_delta = self._paired(early, late, "h3c-online")
        self.book.check(
            "h3c.online_converges", "H3c",
            "late online belief regret below the early window",
            "CI lower bound of early - late > 0", online_delta,
            self.bootstrap.excludes_zero_positive(online_delta))
        gaps = [r.oracle_gap() for r in learner]
        oracle_agreement = [abs(l - g / 3.0)
                            for l, g in zip(late, gaps)]
        agreement = mean(oracle_agreement)
        self.book.check(
            "h3c.oracle_agreement", "H3c",
            "late online regret agrees with the post-hoc oracle gap (image units)",
            {"max": th["oracle_agreement_max"]},
            {"mean_abs_difference": agreement,
             "per_seed": [round6(v) for v in oracle_agreement]},
            agreement <= th["oracle_agreement_max"])
        true_late = [r.late_true_regret() for r in learner]
        true_mean = mean(true_late)
        self.book.check(
            "h3c.late_true_small", "H3c",
            "late true regret against the known oracle is small",
            {"max": th["late_true_max"]}, true_mean,
            true_mean <= th["late_true_max"])
        self.book.check(
            "h3c.oracle_gap_nonnegative", "H3c",
            "the post-hoc oracle upper bound is non-negative",
            "oracle_gap >= 0", {"min": min(gaps), "max": max(gaps)},
            min(gaps) >= 0.0)
        return {
            "online_early": mean(early), "online_late": mean(late),
            "oracle_gap_image": round(mean(gaps) / 3.0, 6),
            "agreement": agreement,
            "late_true_regret": true_mean,
        }

    def _evaluate_h3d(self, runs) -> dict:
        th = self.prereg.section("thresholds")["H3d"]
        learner = runs["110"]
        frozen = runs["000"]
        diffs: list[float] = []
        for run in learner:
            pairs = [(float(r.belief_regret or 0.0),
                      float(r.operator_shift))
                     for r in run.records
                     if r.operator_shift is not None]
            if not pairs:
                diffs.append(0.0)
                continue
            regrets = sorted(p[0] for p in pairs)
            hi = regrets[int(0.67 * len(regrets))]
            lo = regrets[int(0.33 * len(regrets))]
            high = [p[1] for p in pairs if p[0] >= hi]
            low = [p[1] for p in pairs if p[0] <= lo]
            diffs.append(round(mean(high) - mean(low), 6))
        ci = self.bootstrap.stat_ci(diffs, tag="h3d")
        self.book.check(
            "h3d.coupling", "H3d",
            "high-regret decisions are followed by larger operator shifts",
            {"min": th["high_minus_low_min"], "ci": "lower bound > 0"},
            {"high_minus_low": ci, "per_seed": diffs},
            ci["mean"] >= th["high_minus_low_min"]
            and self.bootstrap.excludes_zero_positive(ci))
        control_shift = max(
            abs(float(r.operator_shift or 0.0))
            for run in frozen for r in run.records
            if r.operator_shift is not None) if frozen else 0.0
        self.book.check(
            "h3d.frozen_no_coupling", "H3d",
            "the frozen control shows zero operator shift",
            {"max": th["control_shift_max"]},
            round6(control_shift),
            control_shift <= th["control_shift_max"])
        return {"high_minus_low": ci, "per_seed": diffs,
                "frozen_max_shift": round6(control_shift)}

    # -------------------------------------------------- H3b

    def section_h3b(self) -> dict:
        self.progress("section h3b: confidently-wrong prior calibration")
        cal = self.prereg.section("faults")["calibration"]
        th = self.prereg.section("thresholds")["H3b"]
        result = CalibrationPriorRun(
            self.truth, self.bootstrap,
            bad_claim=cal["bad_claim"],
            injected_rows=cal["injected_rows"],
            injected_r=cal["injected_r"],
            seeds=self.prereg.seeds("l1"),
            decisions=int(self.prereg.section("seeds")["l1_decisions"]),
            early_window=cal["early_window"],
            late_window=cal["late_window"]).run()
        inj = result["injected"]
        ctrl = result["control"]
        self.book.check(
            "h3b.early_spike", "H3b",
            "injected bad claim's early calibration error is positive",
            {"min": th["early_signed_min"]},
            {"injected": inj["early_signed_calibration_error"],
             "control": ctrl["early_signed_calibration_error"]},
            (inj["early_signed_calibration_error"] or 0.0)
            >= th["early_signed_min"])
        excess = result["early_difference"]
        self.book.check(
            "h3b.excess_over_control", "H3b",
            "injected early error exceeds the control's early error",
            {"min": th["early_excess_min"], "ci": "lower bound > 0"},
            excess,
            (excess["mean"] or 0.0) >= th["early_excess_min"]
            and self.bootstrap.excludes_zero_positive(excess))
        heal = result["healing_delta"]
        self.book.check(
            "h3b.heals", "H3b",
            "calibration error falls as the cells warm",
            {"min": th["healing_min"], "ci": "lower bound > 0"},
            heal,
            (heal["mean"] or 0.0) >= th["healing_min"]
            and self.bootstrap.excludes_zero_positive(heal))
        late_abs = result["late_abs"]
        self.book.check(
            "h3b.late_bounded", "H3b",
            "late absolute calibration error stays bounded",
            {"max": th["late_abs_max"]}, late_abs,
            (late_abs["mean"] or 0.0) <= th["late_abs_max"])
        self.book.check(
            "h3b.prior_pulls_early", "H3b",
            "the wrong prior pulls the bad claim early",
            {"min": th["early_share_min"]},
            inj["early_bad_claim_share"],
            (inj["early_bad_claim_share"] or 0.0)
            >= th["early_share_min"])
        self.book.check(
            "h3b.no_prior_lockin", "H3b",
            "the selector releases the bad claim late",
            {"max": th["late_share_max"]},
            {"late_share": inj["late_bad_claim_share"],
             "early_share": inj["early_bad_claim_share"]},
            (inj["late_bad_claim_share"] or 0.0) <= th["late_share_max"]
            and (inj["late_bad_claim_share"] or 0.0)
            < (inj["early_bad_claim_share"] or 0.0))
        self.sections["h3b"] = result
        return result

    # -------------------------------------------------- H2b scripted

    def _bench_seed(self, seed: int, rounds: int) -> dict:
        out = self.work_root / f"bench-{seed}"
        doc = bench.build_doc(rounds, seed, out)
        arms = {}
        for arm in doc["arms"]:
            arms[arm["name"]] = {
                "repeat_misses": arm["repeat_misses"],
                "miss_rate_per_100": arm["miss_rate_per_100"],
                "curve": arm["curve"],
                "families": [r["family"] for r in arm["rounds"]],
                "oracles": [r["oracle"] for r in arm["rounds"]],
                "missed": [r["missed"] for r in arm["rounds"]],
            }
        return {"seed": seed, "arms": arms}

    def section_h2b_scripted(self) -> dict:
        self.progress("section h2b_scripted: repeat-miss bench")
        th = self.prereg.section("thresholds")["H2b_scripted"]
        dead_seeds = self.prereg.seeds("bench_dead")
        base_seeds = self.prereg.seeds("bench_base_rate")
        rounds = int(th["rounds"])
        dead_docs = [self._bench_seed(seed, rounds) for seed in dead_seeds]
        base_docs = [self._bench_seed(seed, rounds) for seed in base_seeds]
        loop_miss = [d["arms"]["loop"]["miss_rate_per_100"]
                     for d in dead_docs]
        frozen_miss = [d["arms"]["frozen"]["miss_rate_per_100"]
                       for d in dead_docs]
        bare_miss = [d["arms"]["bare"]["miss_rate_per_100"]
                     for d in dead_docs]
        dead_arm = self.truth.dead_arm
        mismatch = 0
        dead_rounds = 0
        for doc in dead_docs:
            bare = doc["arms"]["bare"]
            for family, oracle in zip(bare["families"], bare["oracles"]):
                if family == dead_arm:
                    dead_rounds += 1
                    if oracle != "fail":
                        mismatch += 1
        diff = self._paired(frozen_miss, loop_miss, "bench-loop-frozen")
        self.book.check(
            "h2bS.loop_beats_frozen", "H2b_scripted",
            "loop repeat-miss below the frozen posterior on dead seeds",
            {"loop_max": th["loop_max_miss_per_100"],
             "frozen_expected": th["frozen_miss_per_100"],
             "ci": "lower bound of frozen - loop > 0"},
            {"loop": self.bootstrap.mean_ci(loop_miss, tag="bench-l"),
             "frozen": self.bootstrap.mean_ci(frozen_miss,
                                              tag="bench-f"),
             "frozen_minus_loop": diff},
            mean(loop_miss) <= th["loop_max_miss_per_100"]
            and self.bootstrap.excludes_zero_positive(diff))
        self.book.check(
            "h2bS.frozen_linear", "H2b_scripted",
            "frozen posterior stays at the linear per-round ceiling",
            th["frozen_miss_per_100"],
            {"mean": mean(frozen_miss), "per_seed": frozen_miss},
            all(abs(v - th["frozen_miss_per_100"]) <= 1e-9
                for v in frozen_miss))
        order_ok = (mean(loop_miss) <= mean(frozen_miss)
                    <= mean(bare_miss))
        self.book.check(
            "h2bS.order_loop_frozen_bare", "H2b_scripted",
            "the issue order loop <= frozen <= bare",
            "loop <= frozen and frozen <= bare",
            {"loop": mean(loop_miss), "frozen": mean(frozen_miss),
             "bare": mean(bare_miss)},
            order_ok)
        self.book.check(
            "h2bS.bare_oracle_mismatch", "H2b_scripted",
            "structural prediction: bare probe oracle mismatches its actual draw",
            "at least one bare dead round with a non-fail oracle",
            {"mismatch_rounds": mismatch, "dead_rounds": dead_rounds},
            mismatch > 0)
        base_clean = all(
            all(arm["repeat_misses"] == 0 for arm in d["arms"].values())
            for d in base_docs)
        self.book.check(
            "h2bS.base_rate_tie", "H2b_scripted",
            "base-rate seed ties at zero misses for every arm",
            "zero misses per arm on the base-rate control seed",
            [{"seed": d["seed"],
              "misses": {k: v["repeat_misses"]
                         for k, v in d["arms"].items()}}
             for d in base_docs],
            base_clean)
        result = {
            "dead_seeds": dead_docs,
            "base_rate": base_docs,
            "summary": {
                "loop_miss_per_100": self.bootstrap.mean_ci(
                    loop_miss, tag="bench-l-mean"),
                "frozen_miss_per_100": self.bootstrap.mean_ci(
                    frozen_miss, tag="bench-f-mean"),
                "bare_miss_per_100": self.bootstrap.mean_ci(
                    bare_miss, tag="bench-b-mean"),
            },
            "bare_oracle_mismatch": {
                "mismatch_rounds": mismatch, "dead_rounds": dead_rounds},
        }
        self.sections["h2b_scripted"] = result
        self.findings.append({
            "id": "bench_bare_probe_mismatch",
            "detail": ("the bare arm's probe oracle samples Policy over the "
                       "live store while the actual round draw uses the flat "
                       "uniform face; the oracle disagrees with the actual "
                       "family, undercounting repeat misses"),
            "evidence": {"mismatch_rounds": mismatch,
                         "dead_rounds": dead_rounds},
        })
        self.findings.append({
            "id": "bench_seed_degeneracy",
            "detail": ("the bench reuses one explicit seed per round with a "
                       "flat uniform draw, so a non-dead first draw yields "
                       "zero misses for every arm; frozen and bare coincide "
                       "when the opening posterior store is empty"),
            "evidence": {"base_rate": [
                {k: v["repeat_misses"] for k, v in d["arms"].items()}
                for d in base_docs]},
        })
        return result

    # -------------------------------------------------- faults

    def section_faults(self) -> dict:
        self.progress("section faults: noise and operational faults")
        faults = self.prereg.section("faults")
        th = self.prereg.section("thresholds")["faults"]
        seeds = self.prereg.seeds("l1_fault")
        decisions = int(self.prereg.section("seeds")["l1_fault_decisions"])
        credit = CreditNoiseSweep(
            self.truth, self.bootstrap,
            eps_values=faults["credit_eps"],
            modes=("both", "claim"),
            seeds=seeds, decisions=decisions,
            bare_seeds=seeds).run()
        reward = RewardNoiseSweep(
            self.truth, self.bootstrap,
            flip_values=faults["reward_flip_eta"],
            attenuation_values=faults["reward_attenuation"],
            seeds=seeds, decisions=decisions).run()
        delay = DelayedSettlement(
            self.truth, self.bootstrap, delay=int(faults["delay"]),
            seeds=seeds, decisions=decisions).run()
        ns = self._nonstationarity(faults["nonstationarity"])
        cold = ColdStartProbe(self.truth).run()
        ops = self._operational_faults()
        self._evaluate_faults(credit, reward, delay, ns, cold, ops, th)
        result = {"credit": credit, "reward": reward, "delay": delay,
                  "nonstationarity": ns, "cold_start": cold,
                  "operational": ops}
        self.sections["faults"] = result
        return result

    def _nonstationarity(self, cfg: dict) -> dict:
        ns_truth = ArenaTruth(
            claims={str(k): float(v) for k, v in cfg["claims"].items()},
            arms={str(k): float(v) for k, v in cfg["before_arms"].items()},
            dead_arm=self.truth.dead_arm,
            cost_tokens=self.truth.cost_tokens,
            cost_seconds=self.truth.cost_seconds)
        return NonStationarityRun(
            ns_truth, self.bootstrap,
            after_arms={str(k): float(v)
                        for k, v in cfg["after_arms"].items()},
            flip_at=int(cfg["flip_at"]),
            seeds=self.prereg.seeds("l1"),
            decisions=int(cfg["decisions"]),
            window=int(cfg["window"]),
            threshold=int(cfg["threshold"])).run()

    def _operational_faults(self) -> dict:
        runtime = self._runtime_ready()
        ops = OperationalFaults(
            self.truth, crash_vehicle=CrashResumeVehicle(runtime))
        duplicate = ops.duplicate_settlement()
        forged = ops.forged_identity()
        out_of_order = ops.out_of_order_join()
        missing = ops.missing_receipt()
        crash = ops.crash_resume()
        self.findings.append({
            "id": "chain_env_abort_leaves_journal",
            "detail": ("ChainEnvironment aborts a failed role act through "
                       "claims_store.apply('abort_dispatch'), which flips the "
                       "register status but leaves the dispatch journal; a "
                       "same-process re-dispatch answers intent-in-flight "
                       "until the journal is cleared by recovery/abort"),
            "evidence": {"in_process_redispatch":
                         crash.get("in_process_redispatch"),
                         "recovery": crash.get("recovery")},
        })
        return {"duplicate_settlement": duplicate,
                "forged_identity": forged,
                "out_of_order_join": out_of_order,
                "missing_receipt": missing,
                "crash_resume": crash}

    def _evaluate_faults(self, credit, reward, delay, ns, cold, ops, th):
        fam = credit["sweeps"]["both"]
        clm = credit["sweeps"]["claim"]
        bare = credit["bare"]
        self.book.check(
            "faults.credit_both_spearman", "faults",
            "full misattribution degrades success monotonically",
            {"max": th["credit_spearman_max"]},
            fam["spearman_eps_success"],
            fam["spearman_eps_success"] <= th["credit_spearman_max"])
        self.book.check(
            "faults.credit_claim_spearman", "faults",
            "wrong-step/claim misattribution degrades success monotonically",
            {"max": th["credit_spearman_max"]},
            clm["spearman_eps_success"],
            clm["spearman_eps_success"] <= th["credit_spearman_max"])
        half_delta = self._cell_delta(fam, 0.0, 0.5)
        self.book.check(
            "faults.credit_half_vs_zero", "faults",
            "eps=0.5 degrades below eps=0",
            {"min": th["eps_half_delta_min"]}, half_delta,
            (half_delta["mean"] or 0.0) >= th["eps_half_delta_min"])
        edge_both = next(c for c in fam["cells"] if c["eps"] == 1.0)
        diff = round(edge_both["success_rate"]
                     - bare["success_rate"], 6)
        self.book.check(
            "faults.credit_eps1_bare", "faults",
            "eps=1.0 lands at the bare baseline",
            {"abs_max": th["high_noise_bare_gap_max"]},
            {"eps1": edge_both["success_rate"],
             "bare": bare["success_rate"], "diff": diff},
            abs(diff) <= th["high_noise_bare_gap_max"])
        edge_claim = next(c for c in clm["cells"] if c["eps"] == 1.0)
        self.findings.append({
            "id": "wrong_step_variant_edge",
            "detail": ("claim-only (wrong-step) misattribution leaves the "
                       "family axis learning, so its edge stays above the "
                       "bare baseline"),
            "evidence": {"eps1_claim": edge_claim["success_rate"],
                         "bare": bare["success_rate"]},
        })
        self.book.check(
            "faults.reward_flip_spearman", "faults",
            "outcome flips degrade success monotonically",
            {"max": th["flip_spearman_max"]},
            reward["flip_spearman"],
            reward["flip_spearman"] <= th["flip_spearman_max"])
        flip_half = next(c for c in reward["flip_cells"]
                         if c["eta"] == 0.5)
        flip_gap = round(flip_half["success_rate"]
                         - reward["bare"]["success_rate"], 6)
        self.book.check(
            "faults.reward_flip_half_bare", "faults",
            "eta=0.5 lands near the bare baseline",
            {"abs_max": th["flip_half_bare_gap_max"]},
            {"eta_half": flip_half["success_rate"],
             "bare": reward["bare"]["success_rate"], "diff": flip_gap},
            abs(flip_gap) <= th["flip_half_bare_gap_max"])
        self.book.check(
            "faults.attenuation_spearman", "faults",
            "reward attenuation degrades success monotonically",
            {"min": th["attenuation_spearman_min"]},
            reward["attenuation_spearman"],
            reward["attenuation_spearman"] >= th["attenuation_spearman_min"])
        att = {c["attenuation"]: c for c in reward["attenuation_cells"]}
        att_delta = self._paired(att[1.0]["success_by_seed"],
                                 att[0.25]["success_by_seed"],
                                 "atten-1-vs-025")
        self.book.check(
            "faults.attenuation_edge", "faults",
            "full reward outperforms the 0.25 attenuation",
            "CI lower bound of 1.0 - 0.25 > 0", att_delta,
            self.bootstrap.excludes_zero_positive(att_delta))
        self.book.check(
            "faults.delay_join_coverage", "faults",
            "delayed settlement still joins every decision",
            {"min": th["join_coverage_min"]},
            {"min": delay["join_coverage_min"],
             "mean": delay["join_coverage_mean"]},
            delay["join_coverage_min"] >= th["join_coverage_min"])
        self.book.check(
            "faults.delay_degrades", "faults",
            "delayed settlement does not beat immediate settlement",
            "mean immediate - delayed >= 0",
            mean(delay["success_delta"]),
            mean(delay["success_delta"]) >= 0.0)
        self.book.check(
            "faults.nonstationarity_shipped_lag", "faults",
            "the shipped adaptive schedule re-converges within the bound",
            {"max": th["shipped_lag_max"]},
            ns["shipped_lag"], ns["shipped_lag"]["mean"]
            <= th["shipped_lag_max"])
        self.book.check(
            "faults.nonstationarity_static_slower", "faults",
            "a static gamma=1.0 schedule adapts slower than the shipped one",
            "CI lower bound of static - shipped > 0", ns["lag_delta"],
            self.bootstrap.excludes_zero_positive(ns["lag_delta"]))
        self.book.check(
            "faults.cold_start_spread", "faults",
            "cold selection is uniform across arms",
            {"max": th["cold_spread_max"]}, cold["cold_spread"],
            cold["cold_spread"] <= th["cold_spread_max"])
        self.book.check(
            "faults.cold_start_exploration", "faults",
            "one observation never locks in or zeroes an arm",
            {"min": th["cold_min_probability"],
             "success_max": th["cold_success_max"]},
            {"failure_arm_probability":
                cold["failure_arm_probability"],
             "failure_min_arm_probability":
                cold["failure_min_arm_probability"],
             "success_arm_probability":
                cold["success_arm_probability"]},
            cold["failure_arm_probability"] > th["cold_min_probability"]
            and cold["failure_min_arm_probability"]
            > th["cold_min_probability"]
            and cold["success_arm_probability"]
            < th["cold_success_max"])
        dup = ops["duplicate_settlement"]
        self.book.check(
            "faults.duplicate_settlement", "faults",
            "duplicate settlement is idempotent",
            "one step row and unchanged fold after a replay",
            dup, dup["idempotent"])
        forged = ops["forged_identity"]
        self.book.check(
            "faults.forged_identity", "faults",
            "a self-declared settler identity is refused in vivo",
            "settled False and zero step rows",
            forged, forged["refused"])
        ooo = ops["out_of_order_join"]
        self.book.check(
            "faults.out_of_order_join", "faults",
            "out-of-order settlement arrival yields the same join",
            "ordered == out_of_order", ooo["join_stable"],
            ooo["join_stable"])
        miss = ops["missing_receipt"]
        self.book.check(
            "faults.missing_receipt_censored", "faults",
            "a malformed receipt is skipped and an orphan row never crashes",
            "no crash, n_skipped == 1, orphan join is (None, 0)",
            miss,
            miss["no_crash"] and miss["n_skipped"] == 1
            and miss["orphan_join"] == [None, 0])
        crash = ops["crash_resume"]
        self.book.check(
            "faults.crash_resume", "faults",
            "crash mid-chain loses no credit and doubles none",
            "no priced row before resume; exactly one after",
            crash, crash["no_lost_or_double_credit"])

    def _cell_delta(self, sweep: dict, eps_a: float, eps_b: float) -> dict:
        a = next(c for c in sweep["cells"] if c["eps"] == eps_a)
        b = next(c for c in sweep["cells"] if c["eps"] == eps_b)
        diffs = [round(x - y, 6)
                 for x, y in zip(a["success_by_seed"],
                                 b["success_by_seed"])]
        return self.bootstrap.stat_ci(diffs,
                                      tag=f"eps-{eps_a}-{eps_b}")

    # -------------------------------------------------- L2 real sample

    def section_l2(self) -> dict:
        self.progress("section l2: real-sample carrier")
        runtime = self._runtime_ready()
        root = self.work_root / "l2"
        root.mkdir(parents=True, exist_ok=True)
        h1a = self._l2_h1a(runtime, root)
        h1c = self._l2_h1c(runtime, root)
        engagement = self._l2_engagement(runtime, root)
        bundle = BundleCarrier(runtime).build(root / "bundle",
                                              self.prereg.seeds("l2")[0])
        bundle_doc = bundle.pop("bundle")
        self.sections["l2"] = {
            "h1a": h1a, "h1c": h1c, "engagement": engagement,
            "bundle": bundle, "trajectory_bundle": bundle_doc,
        }
        return self.sections["l2"]

    def _l2_h1a(self, runtime, root: Path) -> dict:
        th = self.prereg.section("thresholds")["H1a"]
        seeds = self.prereg.seeds("l2")
        runs = [CounterfactualRun(runtime).run_seed(seed, root / "h1a")
                for seed in seeds]
        all_binary = all(r["attribution_binary"] for r in runs)
        max_leak = max(r["leakage_delta"] for r in runs)
        all_rows = all(r["neighbor_rows_identical"] for r in runs)
        self.book.check(
            "h1a.l2_attribution", "H1a",
            "real-sample stage-3 artifact swap moves only stage-3's arm cell",
            {"seeds": th["l2_seeds"],
             "max_leakage": th["max_neighbor_delta"],
             "neighbor_rows_identical": True},
            {"attributed": sum(1 for r in runs
                               if r["attribution_binary"]),
             "max_leakage": round6(max_leak),
             "max_rows_identical": all_rows},
            len(runs) == th["l2_seeds"] and all_binary
            and max_leak <= th["max_neighbor_delta"] and all_rows)
        return {"runs": runs, "all_attributed": all_binary,
                "max_leakage": round6(max_leak)}

    def _l2_h1c(self, runtime, root: Path) -> dict:
        th = self.prereg.section("thresholds")["H1c"]
        seeds = self.prereg.seeds("l2_h1c")
        result = ProgressCorrelation(runtime).run(seeds, root / "h1c")
        self.book.check(
            "h1c.spearman", "H1c",
            "settled credits correlate with ground-truth stage progress",
            {"rho_min": th["spearman_min"], "n_min": th["n_min"]},
            {"rho": result["spearman_rho"], "n": result["n_pairs"]},
            result["spearman_rho"] >= th["spearman_min"]
            and result["n_pairs"] >= th["n_min"])
        return result

    def _l2_engagement(self, runtime, root: Path) -> dict:
        cfg = self.prereg.section("engagement")
        seeds = self.prereg.seeds("l2")
        experiment = EngagementExperiment(
            runtime, chains=int(cfg["chains"]),
            bundle_seed=seeds[0])
        raw = experiment.run(seeds, root / "engagement")
        rows = {arm: raw[arm] for arm in cfg["arm_modes"]}
        v = self._evaluate_engagement(rows, seeds)
        self.findings.append({
            "id": "frozen_equals_bare_empty_opener",
            "detail": ("with an empty opening posterior store the frozen "
                       "posterior arm and the bare uniform arm draw from the "
                       "same uniform prior (Policy ignores runs/llm-prior.json), "
                       "so the two control arms coincide"),
            "evidence": {"frozen_equals_bare": v["frozen_equals_bare"]},
        })
        return {"rows": rows, "evaluation": v}

    def _evaluate_engagement(self, rows: dict, seeds: list[int]) -> dict:
        th_b = self.prereg.section("thresholds")["H2b_real"]
        th_c = self.prereg.section("thresholds")["H2c"]
        loop, frozen, bare = rows["loop"], rows["frozen"], rows["bare"]

        def series(block, key, skip_none=True):
            vals = [r[key] for r in block]
            if skip_none:
                vals = [v for v in vals if v is not None]
            return [float(v) for v in vals]

        succ = lambda b: series(b, "success_rate")
        real1 = [self._paired(succ(loop), succ(frozen), "eng-loop-frozen"),
                 self._paired(succ(loop), succ(bare), "eng-loop-bare")]
        self.book.check(
            "h2b_real.success_loop_above_controls", "H2b_real",
            "loop success rate above frozen and bare with separated CIs",
            {"diff_min": th_b["success_diff_min"],
             "ci": "lower bounds > 0"},
            {"loop_minus_frozen": real1[0],
             "loop_minus_bare": real1[1]},
            all(self.bootstrap.excludes_zero_positive(ci)
                and ci["mean"] >= th_b["success_diff_min"]
                for ci in real1))
        late_dead = lambda b: series(b, "late_dead_share")
        d_late = self._paired(late_dead(frozen), late_dead(loop),
                              "eng-late-dead")
        self.book.check(
            "h2b_real.late_dead_share", "H2b_real",
            "loop late dead-arm share below the frozen control",
            {"loop_max": th_b["late_dead_share_max"],
             "ci": "lower bound of frozen - loop > 0"},
            {"loop": mean(late_dead(loop)),
             "frozen": mean(late_dead(frozen)),
             "frozen_minus_loop": d_late},
            mean(late_dead(loop)) <= th_b["late_dead_share_max"]
            and self.bootstrap.excludes_zero_positive(d_late))
        miss = lambda b: series(b, "repeat_miss_per_100")
        d_miss = self._paired(miss(frozen), miss(loop), "eng-miss")
        self.book.check(
            "h2b_real.repeat_miss_below_control", "H2b_real",
            "loop repeat-miss per 100 below the frozen control",
            "CI lower bound of frozen - loop > 0", d_miss,
            self.bootstrap.excludes_zero_positive(d_miss))
        frozen_clean = [
            {k: v for k, v in r.items()
             if k not in ("arm_mode", "seed", "bundle_digest")}
            for r in frozen]
        bare_clean = [
            {k: v for k, v in r.items()
             if k not in ("arm_mode", "seed", "bundle_digest")}
            for r in bare]
        frozen_eq_bare = frozen_clean == bare_clean
        self.book.check(
            "h2b_real.frozen_equals_bare", "H2b_real",
            "documented collapse: frozen posterior equals bare on a cold opener",
            "frozen and bare summaries identical",
            {"identical": frozen_eq_bare}, frozen_eq_bare)
        s_shift = series(loop, "success_shift")
        f_shift = series(loop, "failure_shift")
        s_ci = self.bootstrap.mean_ci(s_shift, tag="eng-success-shift")
        f_ci = self.bootstrap.mean_ci(f_shift, tag="eng-failure-shift")
        self.book.check(
            "h2c.success_shift_positive", "H2c",
            "after a solved chain the successful arm's probability rises",
            {"min": th_c["success_shift_min"],
             "ci": "lower bound > 0"},
            s_ci,
            (s_ci["mean"] or 0.0) >= th_c["success_shift_min"]
            and self.bootstrap.excludes_zero_positive(s_ci))
        self.book.check(
            "h2c.failure_shift_negative", "H2c",
            "after a failed chain the failed arm's probability falls",
            {"max": th_c["failure_shift_max"],
             "ci": "upper bound < 0"},
            f_ci,
            (f_ci["mean"] or 0.0) <= th_c["failure_shift_max"]
            and self.bootstrap.excludes_zero_negative(f_ci))
        control_shift = max(
            [float(r["max_abs_shift"]) for r in frozen]
            + [float(r["max_abs_shift"]) for r in bare])
        self.book.check(
            "h2c.control_shift_zero", "H2c",
            "frozen and bare controls show zero operator shift",
            {"max": th_c["control_shift_max"]},
            round6(control_shift),
            control_shift <= th_c["control_shift_max"])
        ttfs = lambda b: series(b, "time_to_first_solve")
        d_ttfs = self._paired(ttfs(frozen), ttfs(loop), "eng-ttfs")
        self.book.check(
            "h2c.time_to_first_solve", "H2c",
            "the loop reaches its first solve sooner than the control",
            "CI lower bound of frozen - loop > 0", d_ttfs,
            self.bootstrap.excludes_zero_positive(d_ttfs))
        self.book.check(
            "h2c.no_decoy_lockin", "H2c",
            "the loop does not lock in on the decoy arm",
            {"late_dead_share_max": th_b["late_dead_share_max"]},
            mean(late_dead(loop)),
            mean(late_dead(loop)) <= th_b["late_dead_share_max"])
        return {
            "frozen_equals_bare": frozen_eq_bare,
            "loop_success": self.bootstrap.mean_ci(succ(loop),
                                                   tag="eng-loop-s"),
            "frozen_success": self.bootstrap.mean_ci(succ(frozen),
                                                     tag="eng-frz-s"),
            "bare_success": self.bootstrap.mean_ci(succ(bare),
                                                   tag="eng-bare-s"),
            "loop_repeat_miss": self.bootstrap.mean_ci(miss(loop),
                                                       tag="eng-loop-m"),
            "frozen_repeat_miss": self.bootstrap.mean_ci(miss(frozen),
                                                         tag="eng-frz-m"),
            "late_dead_share": {
                "loop": self.bootstrap.mean_ci(late_dead(loop),
                                               tag="eng-loop-d"),
                "frozen": self.bootstrap.mean_ci(late_dead(frozen),
                                                 tag="eng-frz-d")},
            "success_shift": s_ci,
            "failure_shift": f_ci,
            "ttfs": {"loop": self.bootstrap.mean_ci(ttfs(loop),
                                                    tag="eng-loop-t"),
                     "frozen": self.bootstrap.mean_ci(ttfs(frozen),
                                                      tag="eng-frz-t")},
        }

    # -------------------------------------------------- determinism

    def section_determinism(self) -> dict:
        self.progress("section determinism: replay self-check")
        arena = L1Arena(self.truth, bootstrap=self.bootstrap)

        def _mini(seed: int, bits: str) -> list[dict]:
            run = arena.run(seed, SwitchState.from_bits(bits), 8)
            return [{"i": r.index, "fam": r.family, "claim": r.claim,
                     "ok": r.ok, "r": round6(r.r_step),
                     "regret": r.belief_regret,
                     "realized": r.realized_p}
                    for r in run.records]

        first = {"000": _mini(7, "000"), "110": _mini(7, "110")}
        second = {"000": _mini(7, "000"), "110": _mini(7, "110")}
        identical = first == second
        digest = hashlib.sha256(json.dumps(first, sort_keys=True).encode(
            "utf-8")).hexdigest()
        self.book.check(
            "determinism.replay", "determinism",
            "a fixed seed reproduces the arena records byte-identically",
            "run(seed) == run(seed) for arms 000 and 110",
            {"identical": identical, "digest": digest}, identical)
        return {"identical": identical, "digest": digest}

    def run_all(self, sections: tuple[str, ...]) -> dict:
        runners = {
            "h1a_l1": self.section_h1a_l1,
            "h1b": self.section_h1b,
            "h2a": self.section_h2a,
            "matrix": self.section_matrix,
            "h3b": self.section_h3b,
            "h2b_scripted": self.section_h2b_scripted,
            "faults": self.section_faults,
            "determinism": self.section_determinism,
        }
        needs_l2 = any(s in ("h1c", "h2b_real") for s in sections)
        if needs_l2 and "h1c" not in sections:
            self.progress("section l2: real-sample carrier")
            self.section_l2()
        for name in sections:
            if name in ("h1c", "h2b_real"):
                if "l2" not in self.sections:
                    self.progress("section l2: real-sample carrier")
                    self.section_l2()
                self.progress(f"section {name}: covered by l2")
                continue
            runners[name]()
        return self._assemble()

    def _assemble(self) -> dict:
        surprises = self._surprises()
        return {
            "schema": RESULTS_SCHEMA,
            "issue": 1319,
            "prereg_sha256": self.prereg.sha256,
            "base_commit": str(self.prereg.section("base_commit")),
            "bootstrap": self.prereg.section("bootstrap"),
            "verdicts": self.book.to_doc(),
            "hypotheses": self.book.by_hypothesis(),
            "sections": self.sections,
            "surprises": surprises,
            "findings": self.findings,
        }

    def _surprises(self) -> dict:
        out: dict[str, dict] = {}
        faults = self.sections.get("faults") or {}
        matrix = self.sections.get("matrix") or {}
        l2 = self.sections.get("l2") or {}
        h3b = self.sections.get("h3b") or {}
        if faults:
            fam = faults["credit"]["sweeps"]["both"]["cells"]
            eps = [c["eps"] for c in fam]
            succ = [c["success_rate"] for c in fam]
            non_mono = any(b > a + 0.02 for a, b in zip(succ, succ[1:]))
            out["non_monotonic_degradation"] = {
                "observed": non_mono,
                "evidence": {"eps": eps, "success": succ}}
            bare = faults["credit"]["bare"]["success_rate"]
            edges = [
                faults["credit"]["sweeps"]["both"]["cells"][-1][
                    "success_rate"],
                faults["reward"]["flip_cells"][-1]["success_rate"]]
            worse = any(e < bare - 0.05 for e in edges)
            out["high_noise_worse_than_bare"] = {
                "observed": worse,
                "evidence": {"high_noise_edges": edges, "bare": bare}}
            ns = faults["nonstationarity"]
            out["staleness_window"] = {
                "observed": (ns["shipped_lag"]["mean"] or 0.0) > 20.0,
                "evidence": ns["shipped_lag"]}
            win = ns.get("shipped_windows") or {}
            lies = (win.get("post_regret", 9) < win.get("pre_regret", 0)
                    and win.get("post_success", 9)
                    < win.get("pre_success", 0))
            out["yardstick_lies"] = {"observed": bool(lies), "evidence": win}
        if matrix:
            p = matrix["super_additivity"]["P"]
            out["negative_learning"] = {
                "observed": p["111"]["mean"] < p["100"]["mean"],
                "evidence": {"P111": p["111"]["mean"],
                             "P100": p["100"]["mean"]}}
        if l2:
            eng = l2.get("engagement", {}).get("evaluation", {})
            dead = eng.get("late_dead_share", {}).get("loop", {})
            out["decoy_lock_in"] = {
                "observed": (dead.get("mean") or 0.0) > 0.33,
                "evidence": dead}
        if h3b:
            inj = h3b["injected"]
            out["prior_lock_in"] = {
                "observed": (inj["late_bad_claim_share"] or 0.0) > 0.5,
                "evidence": {"late_share":
                             inj["late_bad_claim_share"]}}
        ledger = self.prereg.section("surprise_ledger")
        for entry in ledger:
            out.setdefault(entry["id"], {"observed": False,
                                         "evidence": None})
            out[entry["id"]]["text"] = entry["text"]
        return out


def build_sections(arg: str | None) -> tuple[str, ...]:
    if arg in (None, "all"):
        return ALL_SECTIONS
    names = tuple(part.strip() for part in arg.split(",") if part.strip())
    unknown = [n for n in names if n not in ALL_SECTIONS]
    if unknown:
        raise SystemExit(f"unknown section(s): {unknown}")
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="run the pre-registered value-proof experiment")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bundle-out", type=Path, default=None)
    parser.add_argument("--sections", default="all")
    parser.add_argument("--prereg", type=Path, default=None)
    args = parser.parse_args(argv)
    prereg = Preregistration(args.prereg)
    sections = build_sections(args.sections)
    runner = ValueProofRunner(
        prereg, progress=lambda message: print(f"[vp] {message}",
                                               file=sys.stderr))
    started = time.time()
    doc = runner.run_all(sections)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1)
        + "\n", encoding="utf-8")
    bundle_doc = (doc.get("sections", {}).get("l2") or {}).get(
        "trajectory_bundle")
    if bundle_doc is not None and args.bundle_out is not None:
        args.bundle_out.parent.mkdir(parents=True, exist_ok=True)
        args.bundle_out.write_text(
            json.dumps(bundle_doc, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":")) + "\n", encoding="utf-8")
    verdicts = doc["verdicts"]
    print(f"verdicts: {verdicts['passed']} PASS / {verdicts['failed']} FAIL "
          f"(of {verdicts['total']}) in {time.time() - started:.1f}s")
    if verdicts["failed_ids"]:
        print("FAILED:", ", ".join(verdicts["failed_ids"]))
    print(f"results: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
