# -*- coding: utf-8 -*-
"""Extension 2: fault / noise injection and operational-fault experiments.

Every experiment here is deterministic and seeded; classes return plain
JSON-ready evidence dicts and pre-registered verdict rows.

  CreditNoiseSweep     misattribution rate eps sweep (wrong-arm and
                       wrong-step/claim variants) over the L1 arena
  RewardNoiseSweep     outcome-flip rate eta + reward attenuation
  DelayedSettlement    settlement delayed K decisions; join coverage and
                       degradation
  NonStationarityRun   best-arm flip at T; adaptation lag under the
                       shipped adaptive schedule vs a static decay
  ColdStartProbe       cold-start selection spread + sparse evidence
  OperationalFaults    duplicate settlement, out-of-order join, missing
                       receipt, forged identity, crash-resume
  CalibrationPriorRun  confidently-wrong injected prior (H3b)
"""
from __future__ import annotations

import math
import random
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _valueproof1319 import (  # noqa: E402
    ArenaRun, ArenaTruth, Bootstrap, L1Arena, L1Workspace,
    ArenaTruth as _Truth, SwitchState, ToleranceCheck, round6, sha256_text,
    stable_rng)
from rlvr import q_cells as qc  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import settlement_gate as gate  # noqa: E402
from rlvr import settlement_scorer as scorer  # noqa: E402


def mean(values: list[float | None]) -> float | None:
    vals = [float(v) for v in values if v is not None]
    return round(sum(vals) / len(vals), 6) if vals else None


def rank_correlation(xs: list[float], ys: list[float]) -> float:
    """Spearman rank correlation with average ties."""
    if len(xs) != len(ys) or len(xs) < 2:
        return 0.0

    def _ranks(vals: list[float]) -> list[float]:
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        out = [0.0] * len(vals)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) \
                    and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = avg
            i = j + 1
        return out

    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx)
           * sum((b - my) ** 2 for b in ry)) ** 0.5
    return round(num / den, 6) if den > 0 else 0.0


class SweepBase:
    """Shared sweep driver over the L1 arena."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap):
        self.truth = truth
        self.bootstrap = bootstrap
        self.arena = L1Arena(truth, bootstrap=bootstrap)

    def run_cell(self, seeds: list[int], decisions: int,
                 **switch_kwargs) -> list[ArenaRun]:
        switch = SwitchState.from_bits("110", **switch_kwargs)
        return [self.arena.run(seed, switch, decisions)
                for seed in seeds]

    @staticmethod
    def summary(runs: list[ArenaRun]) -> dict:
        return {
            "success_rate": mean([r.success_rate() for r in runs]),
            "late_success_rate": mean([r.late_success_rate() for r in runs]),
            "cumulative_belief_regret": mean(
                [r.cumulative_belief_regret() for r in runs]),
            "mean_abs_calibration_error": mean(
                [r.mean_abs_calibration_error() for r in runs]),
            "repeat_miss_per_100": mean(
                [r.repeat_miss_per_100() for r in runs]),
            "time_to_first_solve": mean(
                [float(r.time_to_first_solve()) for r in runs]),
            "success_by_seed": [round(r.success_rate(), 6) for r in runs],
            "regret_by_seed": [round(r.cumulative_belief_regret(), 6)
                               for r in runs],
            "calibration_by_seed": [
                r.mean_abs_calibration_error() for r in runs],
        }


class CreditNoiseSweep(SweepBase):
    """Misattribution rate eps sweep: fraction of settled rows credited
    to a wrong arm (mode=family) or a wrong step/claim (mode=claim)."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 eps_values: list[float], modes: tuple[str, ...],
                 seeds: list[int], decisions: int, bare_seeds: list[int]):
        super().__init__(truth, bootstrap)
        self.eps_values = [float(e) for e in eps_values]
        self.modes = tuple(modes)
        self.seeds = list(seeds)
        self.decisions = int(decisions)
        self.bare_seeds = list(bare_seeds)

    def _sweep(self, mode: str) -> dict:
        cells: list[dict] = []
        for eps in self.eps_values:
            runs = self.run_cell(self.seeds, self.decisions,
                                 credit_eps=eps, credit_mode=mode)
            cells.append({"eps": eps, **self.summary(runs)})
        eps = [c["eps"] for c in cells]
        succ = [c["success_rate"] for c in cells]
        return {
            "mode": mode,
            "cells": cells,
            "spearman_eps_success": rank_correlation(eps, succ),
        }

    def bare_summary(self) -> dict:
        runs = [self.arena.run(seed, SwitchState.from_bits("000"),
                               self.decisions)
                for seed in self.bare_seeds]
        return self.summary(runs)

    def run(self) -> dict:
        by_mode = {mode: self._sweep(mode) for mode in self.modes}
        return {"sweeps": by_mode, "bare": self.bare_summary()}


class RewardNoiseSweep(SweepBase):
    """Outcome flips at rate eta and success-reward attenuation."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 flip_values: list[float], attenuation_values: list[float],
                 seeds: list[int], decisions: int):
        super().__init__(truth, bootstrap)
        self.flip_values = [float(v) for v in flip_values]
        self.attenuation_values = [float(v) for v in attenuation_values]
        self.seeds = list(seeds)
        self.decisions = int(decisions)

    def run(self) -> dict:
        flips: list[dict] = []
        for eta in self.flip_values:
            runs = self.run_cell(self.seeds, self.decisions,
                                 reward_flip_eta=eta)
            flips.append({"eta": eta, **self.summary(runs)})
        atten: list[dict] = []
        for value in self.attenuation_values:
            runs = self.run_cell(self.seeds, self.decisions,
                                 reward_attenuation=value)
            atten.append({"attenuation": value, **self.summary(runs)})
        bare = self.run_cell(self.seeds, self.decisions, reward=False)
        return {
            "flip_cells": flips,
            "flip_spearman": rank_correlation(
                [c["eta"] for c in flips],
                [c["success_rate"] for c in flips]),
            "attenuation_cells": atten,
            "attenuation_spearman": rank_correlation(
                [c["attenuation"] for c in atten],
                [c["success_rate"] for c in atten]),
            "bare": self.summary(bare),
        }


class DelayedSettlement(SweepBase):
    """Settlement rows arrive K decisions late; the decision_id join
    must land (or the decision must be explicitly censored)."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 delay: int, seeds: list[int], decisions: int):
        super().__init__(truth, bootstrap)
        self.delay = int(delay)
        self.seeds = list(seeds)
        self.decisions = int(decisions)

    def run(self) -> dict:
        immediate = self.run_cell(self.seeds, self.decisions)
        delayed = self.run_cell(self.seeds, self.decisions,
                                delay=self.delay)
        coverage = [sum(1 for r in run.records
                        if r.realized_p is not None) / len(run.records)
                    for run in delayed]
        return {
            "delay": self.delay,
            "immediate": self.summary(immediate),
            "delayed": self.summary(delayed),
            "join_coverage_mean": round(mean(coverage), 6),
            "join_coverage_min": round(min(coverage), 6),
            "success_delta": [
                round(a.success_rate() - b.success_rate(), 6)
                for a, b in zip(immediate, delayed)],
        }


class NonStationarityRun(SweepBase):
    """Best arm flips at T: adaptation lag under the shipped adaptive
    schedule vs a static gamma=1.0 schedule."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 after_arms: dict, flip_at: int, seeds: list[int],
                 decisions: int, window: int = 10, threshold: int = 6):
        super().__init__(truth, bootstrap)
        self.after_arms = dict(after_arms)
        self.flip_at = int(flip_at)
        self.seeds = list(seeds)
        self.decisions = int(decisions)
        self.window = int(window)
        self.threshold = int(threshold)

    def _lag(self, run: ArenaRun, new_best: str) -> int:
        census = self.decisions - self.flip_at + 1
        for start in range(self.flip_at, self.decisions - self.window + 1):
            win = run.records[start:start + self.window]
            if sum(1 for r in win if r.family == new_best) \
                    >= self.threshold:
                return start - self.flip_at + 1
        return census

    def _runs(self, gamma: float | None) -> list[ArenaRun]:
        runs = []
        for seed in self.seeds:
            switch = SwitchState.from_bits(
                "110", flip_at=self.flip_at,
                arm_truth_after=(self.after_arms,), gamma=gamma)
            runs.append(self.arena.run(seed, switch, self.decisions))
        return runs

    def _schedule(self, gamma: float | None) -> list[int]:
        new_best = max(self.after_arms, key=lambda k: self.after_arms[k])
        return [self._lag(run, new_best) for run in self._runs(gamma)]

    def _window_stats(self, runs: list[ArenaRun]) -> dict:
        pre_regret, post_regret, pre_succ, post_succ = [], [], [], []
        for run in runs:
            pre = run.records[max(0, self.flip_at - 10):self.flip_at]
            post = run.records[self.flip_at:self.flip_at + 10]
            pre_regret.append(mean([r.belief_regret for r in pre]) or 0.0)
            post_regret.append(mean([r.belief_regret for r in post])
                              or 0.0)
            pre_succ.append(sum(1 for r in pre if r.ok) / len(pre))
            post_succ.append(sum(1 for r in post if r.ok) / len(post))
        return {
            "pre_regret": mean(pre_regret),
            "post_regret": mean(post_regret),
            "pre_success": mean(pre_succ),
            "post_success": mean(post_succ),
        }

    def run(self) -> dict:
        shipped_runs = self._runs(None)
        new_best = max(self.after_arms,
                       key=lambda k: self.after_arms[k])
        shipped = [self._lag(run, new_best) for run in shipped_runs]
        static = self._schedule(1.0)
        paired = [b - a for a, b in zip(shipped, static)]
        return {
            "flip_at": self.flip_at,
            "new_best": new_best,
            "shipped_lags": shipped,
            "static_gamma1_lags": static,
            "shipped_lag": self.bootstrap.mean_ci(
                [float(v) for v in shipped], tag="shift-shipped"),
            "static_lag": self.bootstrap.mean_ci(
                [float(v) for v in static], tag="shift-static"),
            "lag_delta": self.bootstrap.mean_ci(
                [float(v) for v in paired], tag="shift-delta"),
            "shipped_windows": self._window_stats(shipped_runs),
        }


class ColdStartProbe:
    """Cold-start selection spread and sparse-evidence behaviour."""

    def __init__(self, truth: ArenaTruth):
        self.truth = truth

    def _probs(self, rows: list[dict]) -> dict[str, float]:
        base = Path(tempfile.mkdtemp(prefix="vp1319-cold-"))
        try:
            ws = L1Workspace(base, self.truth).stage()
            sig = qc.scenario_signature(ws)
            for row in rows:
                qc.observe_step_reward(
                    ws, sig,
                    qc.arm_key(row["family"], "facts_snapshot", "none", 0),
                    row["r"], dispatch_id=row["dispatch_id"],
                    claim=self.truth.claim_ids[0])
            receipt = qc.sample_method_family(
                sig, {a: 1.0 for a in self.truth.arm_ids},
                qc.JSONLQStore(ws), rng=random.Random(0))
            return {str(f): round(float(c["selection_probability"]), 6)
                    for f, c in receipt["candidates"].items()}
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def run(self) -> dict:
        arm = self.truth.arm_ids[0]
        fail = self.truth.r_failure()
        ok = self.truth.r_success()
        cold = self._probs([])
        one_fail = self._probs([{"family": arm, "r": fail,
                                 "dispatch_id": "cold-f"}])
        one_ok = self._probs([{"family": arm, "r": ok,
                               "dispatch_id": "cold-o"}])
        return {
            "cold": cold,
            "after_one_failure": one_fail,
            "after_one_success": one_ok,
            "cold_spread": round(max(cold.values()) - min(cold.values()), 6),
            "failure_arm_probability": one_fail[arm],
            "failure_min_arm_probability": min(one_fail.values()),
            "success_arm_probability": one_ok[arm],
        }


class CalibrationPriorRun(SweepBase):
    """H3b: confidently-wrong injected prior on the worst claim (rows
    credited at the top rail across every family), then healing as real
    outcomes warm the cells."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 bad_claim: str, injected_rows: int, injected_r: float,
                 seeds: list[int], decisions: int,
                 early_window: int = 20, late_window: int = 20):
        super().__init__(truth, bootstrap)
        self.bad_claim = bad_claim
        self.injected_rows = int(injected_rows)
        self.injected_r = float(injected_r)
        self.seeds = list(seeds)
        self.decisions = int(decisions)
        self.early_window = int(early_window)
        self.late_window = int(late_window)

    def _claim_stats(self, runs: list[ArenaRun]) -> dict:
        early_cal: list[float] = []
        late_cal: list[float] = []
        late_abs: list[float] = []
        early_share: list[float] = []
        late_share: list[float] = []
        for run in runs:
            early = [r for r in run.records
                     if r.claim == self.bad_claim
                     and r.index < self.early_window
                     and r.calibration_error is not None]
            late = [r for r in run.records
                    if r.claim == self.bad_claim
                    and r.index >= self.decisions - self.late_window
                    and r.calibration_error is not None]
            early_cal.append(mean([r.calibration_error for r in early])
                             or 0.0)
            late_cal.append(mean([r.calibration_error for r in late])
                            or 0.0)
            late_abs.append(mean([abs(r.calibration_error)
                                  for r in late]) or 0.0)
            early_share.append(sum(
                1 for r in run.records
                if r.index < self.early_window
                and r.claim == self.bad_claim) / self.early_window)
            late_share.append(sum(
                1 for r in run.records
                if r.index >= self.decisions - self.late_window
                and r.claim == self.bad_claim) / self.late_window)
        return {
            "early_signed_calibration_error": mean(early_cal),
            "late_signed_calibration_error": mean(late_cal),
            "late_abs_calibration_error": mean(late_abs),
            "early_bad_claim_share": mean(early_share),
            "late_bad_claim_share": mean(late_share),
            "_early": early_cal,
            "_late": late_cal,
            "_late_abs": late_abs,
        }

    def run(self) -> dict:
        control = self.run_cell(self.seeds, self.decisions)
        injected = self.run_cell(
            self.seeds, self.decisions,
            injected_claim=self.bad_claim,
            injected_rows=self.injected_rows,
            injected_all_families=True,
            injected_r=self.injected_r)
        inj = self._claim_stats(injected)
        ctrl = self._claim_stats(control)
        diffs = [a - b for a, b in zip(inj["_early"], ctrl["_early"])]
        heal = [a - b for a, b in zip(inj["_early"], inj["_late"])]
        return {
            "injected": {k: v for k, v in inj.items()
                         if not k.startswith("_")},
            "control": {k: v for k, v in ctrl.items()
                        if not k.startswith("_")},
            "early_difference": self.bootstrap.mean_ci(diffs,
                                                       tag="cal-early-diff"),
            "healing_delta": self.bootstrap.mean_ci(heal,
                                                    tag="cal-healing"),
            "late_abs": self.bootstrap.mean_ci(inj["_late_abs"],
                                               tag="cal-late-abs"),
        }


class OperationalFaults:
    """Duplicate settlement, out-of-order join, missing receipt, forged
    identity, and crash-resume."""

    def __init__(self, truth: ArenaTruth, *, crash_vehicle=None):
        self.truth = truth
        self.crash_vehicle = crash_vehicle

    # ---------------------------------------------- duplicate settlement

    def _new_rl_workspace(self, name: str) -> Path:
        import _rl_e2e
        base = Path(tempfile.mkdtemp(prefix="vp1319-fault-"))
        return _rl_e2e.build_workspace(base / name, seed=0, n_claims=2)

    def duplicate_settlement(self) -> dict:
        import _rl_e2e
        ws = self._new_rl_workspace("dup")
        _rl_e2e.dispatch_round(ws, "C-001", "dynamic-trace")
        _rl_e2e.complete_round(
            ws, "C-001", artifact_rel="evidence/round-C-001.bin",
            payload=b"x" * 32)
        _rl_e2e.rule_round(ws, "C-001", credit=0.8,
                           oracle_verdict="pass")
        first = _rl_e2e.settle_round(ws, "C-001", oracle_verdict="pass",
                                     round_no=1)
        rows_after_first = [r for r in qc.JSONLQStore(ws).observations()
                            if r.get("credit_kind")
                            == qc.CREDIT_KIND_STEP_REWARD
                            and r.get("claim") == "C-001"]
        mass_after_first = qc.cell_table(ws, gamma=1.0)
        second = _rl_e2e.settle_round(ws, "C-001", oracle_verdict="pass",
                                      round_no=1)
        rows_after_second = [r for r in qc.JSONLQStore(ws).observations()
                             if r.get("credit_kind")
                             == qc.CREDIT_KIND_STEP_REWARD
                             and r.get("claim") == "C-001"]
        mass_after_second = qc.cell_table(ws, gamma=1.0)
        steps_first = first.get("steps") or []
        steps_second = second.get("steps") or []
        return {
            "first_settled": bool(first.get("settled")),
            "first_priced": bool(steps_first and steps_first[0].get(
                "appended")),
            "second_duplicate": bool(steps_second
                                     and steps_second[0].get("duplicate")),
            "step_rows_after_first": len(rows_after_first),
            "step_rows_after_second": len(rows_after_second),
            "fold_unchanged": mass_after_first == mass_after_second,
            "idempotent": bool(
                len(rows_after_first) == 1
                and len(rows_after_second) == 1
                and mass_after_first == mass_after_second),
        }

    # -------------------------------------------------- forged identity

    def forged_identity(self) -> dict:
        import _rl_e2e
        ws = self._new_rl_workspace("forged")
        _rl_e2e.dispatch_round(ws, "C-001", "dynamic-trace")
        art = _rl_e2e.complete_round(
            ws, "C-001", artifact_rel="evidence/round-C-001.bin",
            payload=b"y" * 32)
        parked = gate.park_input(
            ws, "C-001", "C-001", ["evidence/round-C-001.bin"])
        gate.write_sealed_verdict(ws, "C-001", {
            "schema": scorer.VERDICT_SCHEMA,
            "identity": "settler:forged-token",
            "claim": "C-001", "step_id": "C-001",
            "actions": [{"action_id": "C-001", "credit": 0.9,
                         "evidence": ["evidence/round-C-001.bin"]}],
            "trajectory_credit": 0.9})
        res = gate.settle(ws, "C-001", step_id="C-001",
                          oracle_verdict="pass")
        rows = [r for r in qc.JSONLQStore(ws).observations()
                if r.get("credit_kind") == qc.CREDIT_KIND_STEP_REWARD]
        return {
            "parked": bool(parked.get("parked")),
            "settled": bool(res.get("settled")),
            "reason": str(res.get("reason") or ""),
            "step_rows": len(rows),
            "refused": not bool(res.get("settled")) and not rows,
        }

    # -------------------------------------------- out-of-order join

    def out_of_order_join(self) -> dict:
        def _face(row_order: list[int]) -> list[dict]:
            base = Path(tempfile.mkdtemp(prefix="vp1319-ooo-"))
            try:
                from _valueproof1319 import L1Workspace
                ws = L1Workspace(base, self.truth).stage()
                sig = qc.scenario_signature(ws)
                ledger = regret.ReceiptLedger(ws)
                from rlvr import dispatch_selection as ds
                selection = ds.select_claims(ws, sig,
                                             self.truth.arm_ids[0], seed=1)
                rows = []
                for i in range(4):
                    did = f"dec-ooo-{i}"
                    ledger.append(selection, decision_id=did, seed=i)
                    rollout_chain.open(
                        ws, self.truth.claim_ids[0], self.truth.arm_ids[0],
                        "dispatch", {}, dispatch_id=f"d-ooo-{i}",
                        agent="fixture", decision_id=did)
                    rows.append((i, self.truth.r_success()
                                 if i % 2 == 0 else self.truth.r_failure()))
                for idx in row_order:
                    i, r = rows[idx]
                    qc.observe_step_reward(
                        ws, sig,
                        qc.arm_key(self.truth.arm_ids[0],
                                   "facts_snapshot", "none", 0),
                        r, dispatch_id=f"d-ooo-{i}",
                        claim=self.truth.claim_ids[0])
                face = regret.RegretCurve(ws).build()["decisions"]
                return [{"decision_id": d["decision_id"],
                         "realized_p": d["realized_p"],
                         "n_settled_rows": d["n_settled_rows"]}
                        for d in face]
            finally:
                shutil.rmtree(base, ignore_errors=True)

        ordered = _face([0, 1, 2, 3])
        shuffled = _face([3, 1, 0, 2])
        return {"ordered": ordered, "out_of_order": shuffled,
                "join_stable": ordered == shuffled}

    # -------------------------------------------------- missing receipt

    def missing_receipt(self) -> dict:
        base = Path(tempfile.mkdtemp(prefix="vp1319-miss-"))
        try:
            ws = L1Workspace(base, self.truth).stage()
            ledger = regret.ReceiptLedger(ws)
            from rlvr import dispatch_selection as ds
            sig = qc.scenario_signature(ws)
            good = ds.select_claims(ws, sig, self.truth.arm_ids[0],
                                    seed=1)
            ledger.append(good, decision_id="dec-good", seed=1)
            rollout_chain.open(
                ws, self.truth.claim_ids[0], self.truth.arm_ids[0],
                "dispatch", {}, dispatch_id="d-good", agent="fixture",
                decision_id="dec-good")
            qc.observe_step_reward(
                ws, sig,
                qc.arm_key(self.truth.arm_ids[0], "facts_snapshot",
                           "none", 0),
                self.truth.r_success(), dispatch_id="d-good",
                claim=self.truth.claim_ids[0])
            orphan = qc.observe_step_reward(
                ws, sig,
                qc.arm_key(self.truth.arm_ids[0], "facts_snapshot",
                           "none", 0),
                self.truth.r_success(), dispatch_id="d-orphan",
                claim=self.truth.claim_ids[0])
            malformed = {
                "schema": regret.SELECTION_SCHEMA,
                "anchor": sig, "family": self.truth.arm_ids[0],
                "seed": 2, "chosen": "C-001", "candidates": {},
                "cost": None,
            }
            appended_bad = ledger.append(malformed,
                                         decision_id="dec-bad", seed=2)
            face = regret.RegretCurve(ws).build()
            join = regret.SettlementJoin(ws)
            return {
                "orphan_settlement_appended": bool(orphan.get("appended")),
                "malformed_receipt_appended": bool(appended_bad),
                "n_receipts": face["n_receipts"],
                "n_decisions": face["n_decisions"],
                "n_skipped": face["n_skipped"],
                "orphan_join": list(join.realizations("d-orphan")),
                "no_crash": True,
            }
        finally:
            shutil.rmtree(base, ignore_errors=True)

    # -------------------------------------------------- crash resume

    def crash_resume(self) -> dict:
        """A role act dies mid-chain: the chain closes failed with no
        priced step and the claim returns dispatchable; the resumed run
        prices exactly one step."""
        if self.crash_vehicle is None:
            raise RuntimeError("crash_resume requires the L2 vehicle")
        return self.crash_vehicle.run()
