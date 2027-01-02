# -*- coding: utf-8 -*-
"""H1 / H2a property experiments: counterfactual attribution, the
cost-quadrant gate table, and the dose-response pin."""
from __future__ import annotations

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
    ArenaTruth, L1Workspace, round6)
from rlvr import q_cells as qc  # noqa: E402
from rlvr import reward_signal as rs  # noqa: E402


class CounterfactualL1:
    """H1a (scripted multi-step chain): swap the decisive artifact at
    step k; the settled credit delta must land on step k's arm only."""

    CREDITS = (0.9, 0.6, 1.0)

    def __init__(self, truth: ArenaTruth):
        self.truth = truth

    def _rows(self, k: int | None) -> list[dict]:
        rows = []
        for index, credit in enumerate(self.CREDITS):
            completion = 0.0 if index == k else float(credit)
            r = rs.compute_reward(completion, 0.0,
                                  self.truth.cost_tokens,
                                  self.truth.cost_seconds)
            rows.append({"arm": self.truth.arm_ids[index], "r": r,
                         "dispatch_id": f"step-{index + 1}",
                         "claim": self.truth.claim_ids[0]})
        return rows

    def _fold(self, rows: list[dict]) -> dict[str, tuple[float, float]]:
        base = Path(tempfile.mkdtemp(prefix="vp1319-cf-"))
        try:
            ws = L1Workspace(base, self.truth).stage()
            sig = qc.scenario_signature(ws)
            for row in rows:
                qc.observe_step_reward(
                    ws, sig,
                    qc.arm_key(row["arm"], "facts_snapshot", "none", 0),
                    row["r"], dispatch_id=row["dispatch_id"],
                    claim=row["claim"])
            view = qc.fold(qc.JSONLQStore(ws), gamma=1.0)
            return {qc.family_of_action(ak): (round(c.success, 6),
                                              round(c.failure, 6))
                    for (_sig, ak), c in view.cells.items()}
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def _one_k(self, k: int) -> dict:
        base_rows = self._rows(None)
        pert_rows = self._rows(k)
        base_cells = self._fold(base_rows)
        pert_cells = self._fold(pert_rows)
        arms = set(base_cells) | set(pert_cells)
        deltas = {
            arm: [round(pert_cells.get(arm, (0.0, 0.0))[i]
                        - base_cells.get(arm, (0.0, 0.0))[i], 6)
                  for i in (0, 1)]
            for arm in sorted(arms)}
        own = self.truth.arm_ids[k]
        own_delta = sum(abs(v) for v in deltas[own])
        neighbor = sum(sum(abs(v) for v in deltas[a])
                       for a in arms if a != own)
        neighbor_rows_same = (
            [r for i, r in enumerate(base_rows) if i != k]
            == [r for i, r in enumerate(pert_rows) if i != k])
        return {
            "step": k + 1,
            "own_arm": own,
            "own_delta": round(own_delta, 6),
            "neighbor_delta": round(neighbor, 6),
            "neighbor_rows_identical": bool(neighbor_rows_same),
            "attribution_binary": bool(
                neighbor_rows_same and neighbor <= 1e-6 and own_delta > 1e-6),
        }

    def run(self) -> dict:
        steps = [self._one_k(k) for k in range(len(self.CREDITS))]
        return {
            "steps": steps,
            "attribution_all": all(s["attribution_binary"] for s in steps),
            "max_neighbor_delta": max(s["neighbor_delta"] for s in steps),
        }


class CostQuadrantTable:
    """H1b: the cost-quadrant gate table computed from an independent
    pre-registered formula (never from the implementation under test)."""

    def __init__(self, *, completions: list[float],
                 cost_cells: list[list[float]], tokens_norm: float,
                 seconds_norm: float,
                 completion_weight: float = 1.0,
                 milestone_weight: float = 1.0):
        self.completions = [float(c) for c in completions]
        self.cost_cells = [(float(t), float(s)) for t, s in cost_cells]
        self.tokens_norm = float(tokens_norm)
        self.seconds_norm = float(seconds_norm)
        self.completion_weight = float(completion_weight)
        self.milestone_weight = float(milestone_weight)

    def expected(self, completion: float, tokens: float,
                 seconds: float) -> float:
        ret = self.completion_weight * completion
        cost = min(1.0, tokens / self.tokens_norm
                   + seconds / self.seconds_norm)
        gate = 1.0 - min(max(ret, 0.0), 1.0)
        return ret - cost * gate

    def run(self) -> dict:
        cells: list[dict] = []
        for completion in self.completions:
            for tokens, seconds in self.cost_cells:
                want = self.expected(completion, tokens, seconds)
                got = rs.compute_reward(completion, 0.0, tokens, seconds)
                cells.append({
                    "completion": completion,
                    "cost_tokens": tokens,
                    "cost_seconds": seconds,
                    "expected": round6(want),
                    "observed": round6(got),
                    "match": abs(got - want) <= 1e-9,
                })
        high = [c["observed"] for c in cells
                if c["completion"] == 1.0]
        low_high_cost = [
            c["observed"] for c in cells
            if c["completion"] == 0.0
            and c["cost_tokens"] == 3000.0 and c["cost_seconds"] == 3.0]
        low_max_cost = [
            c["observed"] for c in cells
            if c["completion"] == 0.0
            and c["cost_tokens"] == 10000.0]
        mid = [c for c in cells if c["completion"] == 0.5]
        mid_ok = all(
            abs(c["observed"] - c["expected"]) <= 1e-9 for c in mid)
        expected_low = self.expected(0.0, 3000.0, 3.0)
        return {
            "cells": cells,
            "n_cells": len(cells),
            "all_match": all(c["match"] for c in cells),
            "high_return_full": all(abs(v - 1.0) <= 1e-9 for v in high),
            "low_return_negative": bool(
                low_high_cost and low_high_cost[0] < 0.0
                and abs(low_high_cost[0] - expected_low) <= 1e-6),
            "low_return_max_cost_saturated": bool(
                low_max_cost and abs(low_max_cost[0] + 1.0) <= 1e-9),
            "mid_headroom": mid_ok,
        }


class DoseResponse:
    """H2a: k identical rewards move the posterior mean monotonically
    toward p = (r + 1) / 3 while the variance shrinks."""

    def __init__(self, truth: ArenaTruth, *, r_values: list[float],
                 steps: int = 30):
        self.truth = truth
        self.r_values = [float(r) for r in r_values]
        self.steps = int(steps)

    @staticmethod
    def _beta_stats(mean: float, total: float) -> tuple[float, float]:
        alpha = mean * total
        beta = (1.0 - mean) * total
        var = alpha * beta / (total * total * (total + 1.0))
        return alpha / total, var

    def _series(self, r: float) -> dict:
        base = Path(tempfile.mkdtemp(prefix="vp1319-dose-"))
        try:
            ws = L1Workspace(base, self.truth).stage()
            sig = qc.scenario_signature(ws)
            arm = self.truth.arm_ids[0]
            means: list[float] = []
            variances: list[float] = []
            for step in range(1, self.steps + 1):
                qc.observe_step_reward(
                    ws, sig,
                    qc.arm_key(arm, "facts_snapshot", "none", 0), r,
                    dispatch_id=f"dose-{step}",
                    claim=self.truth.claim_ids[0])
                fold = qc.fold(qc.JSONLQStore(ws), gamma=1.0)
                alpha, beta = qc.cell_posterior(fold, sig, arm)
                mean = alpha / (alpha + beta)
                var = alpha * beta / (
                    (alpha + beta) ** 2 * (alpha + beta + 1.0))
                means.append(round6(mean))
                variances.append(var)
            p = (r + 1.0) / 3.0
            diffs = [abs(m - p) for m in means]
            if p >= 0.5:
                directional = all(b >= a - 1e-9
                                  for a, b in zip(means, means[1:]))
            else:
                directional = all(b <= a + 1e-9
                                  for a, b in zip(means, means[1:]))
            shrinking = all(b < a for a, b in zip(variances,
                                                 variances[1:]))
            return {
                "r": r,
                "p": round6(p),
                "means": means,
                "variances": [round(v, 9) for v in variances],
                "directional": directional,
                "variance_shrinks": shrinking,
                "final_abs_gap": round6(diffs[-1]),
                "final_mean": means[-1],
            }
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def run(self) -> dict:
        series = [self._series(r) for r in self.r_values]
        return {
            "series": series,
            "directional_all": all(s["directional"] for s in series),
            "variance_all": all(s["variance_shrinks"] for s in series),
            "max_final_gap": max(s["final_abs_gap"] for s in series),
        }
