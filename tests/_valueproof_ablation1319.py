# -*- coding: utf-8 -*-
"""Extension 1: the 2^3 mechanism-switch ablation matrix, super-additivity,
leave-one-out value, and the G-factor structural probe.

Factors (bits in ``CRG`` order):
  C  credit attribution   ON = settlement rows land on the producing
                          arm/claim; OFF = attribution destroyed: the
                          row's family and claim are shuffled within the
                          decision's candidate support, magnitude kept
  R  reward feedback      ON = the settled step reward is observed into
                          the single posterior store; OFF = no row is
                          written (the posterior stays frozen)
  G  regret feedback      ON = the shipped Phase-2 regret-conditioned
                          next-chain path; OFF = no regret-conditioned
                          tuning. ``RegretWiringProbe`` inspects the
                          shipped wiring: the regret scoreboard is a
                          pure read face, so the G factor collapses and
                          G=1 arms duplicate G=0 arms
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _valueproof1319 import (  # noqa: E402
    ArenaRun, ArenaTruth, Bootstrap, L1Arena, SwitchState, round6)

MATRIX_BITS = ("000", "001", "010", "011",
               "100", "101", "110", "111")
TRACK_SHIFT_BITS = ("110", "000")


class ArmSpec:
    """One ablation arm: the three switch bits."""

    def __init__(self, bits: str):
        if len(bits) != 3 or any(c not in "01" for c in bits):
            raise ValueError(f"arm bits must be CRG 0/1, got {bits!r}")
        self.bits = bits
        self.credit = bits[0] == "1"
        self.reward = bits[1] == "1"
        self.regret = bits[2] == "1"

    def switch(self) -> SwitchState:
        return SwitchState.from_bits(self.bits)

    @property
    def label(self) -> str:
        return self.bits

    def to_doc(self) -> dict:
        return {"bits": self.bits, "C": self.credit, "R": self.reward,
                "G": self.regret}


class RegretWiringProbe:
    """Static read of the shipped wiring: who consumes ``rlvr.regret``?

    A behavioral pathway is a consumer that reads the regret face's
    outputs (``RegretCurve``, ``face``, ``belief_regret``,
    ``calibration_error``, ``BeliefRegretEstimator``) to shape a
    decision. The receipt write (``append_receipt``) is an append, not a
    pathway; the facade export is registration, not liveness."""

    SCAN_ROOTS = ("scripts", "hooks")
    CONSUME_PATTERNS = (
        re.compile(r"\bRegretCurve\b"),
        re.compile(r"\bBeliefRegretEstimator\b"),
        re.compile(r"\bbelief_regret\b"),
        re.compile(r"\bcalibration_error\b"),
        re.compile(r"\bSettlementJoin\b"),
        re.compile(r"\bregret\.face\b"),
    )
    APPEND_PATTERNS = (
        re.compile(r"regret\.append_receipt\b"),
        re.compile(r"from rlvr import regret\b"),
        re.compile(r"from rlvr\.regret import\b"),
    )

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else ROOT

    def scan(self) -> dict:
        append_consumers: list[str] = []
        behavioral: list[str] = []
        for scope in self.SCAN_ROOTS:
            base = self.root / scope
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*.py")):
                rel = path.relative_to(self.root).as_posix()
                if rel.endswith("rlvr/regret.py"):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                if any(p.search(text) for p in self.APPEND_PATTERNS):
                    append_consumers.append(rel)
                if any(p.search(text) for p in self.CONSUME_PATTERNS):
                    behavioral.append(rel)
        return {
            "append_consumers": sorted(append_consumers),
            "behavioral_consumers": sorted(behavioral),
            "g_behavioral_path": bool(behavioral),
            "g_collapsed": not behavioral,
        }


class AblationMatrix:
    """Runs the 2^3 arms over the pre-registered seed set."""

    def __init__(self, truth: ArenaTruth, bootstrap: Bootstrap, *,
                 seeds: list[int], decisions: int):
        self.truth = truth
        self.bootstrap = bootstrap
        self.seeds = [int(s) for s in seeds]
        self.decisions = int(decisions)
        self.arena = L1Arena(truth, bootstrap=bootstrap)

    def run(self) -> tuple[dict[str, list[ArenaRun]], dict]:
        runs_by_arm: dict[str, list[ArenaRun]] = {}
        summaries: dict[str, list[dict]] = {}
        for bits in MATRIX_BITS:
            spec = ArmSpec(bits)
            runs = [
                self.arena.run(
                    seed, spec.switch(), self.decisions,
                    track_shift=(bits in TRACK_SHIFT_BITS))
                for seed in self.seeds]
            runs_by_arm[bits] = runs
            summaries[bits] = [run.summary() for run in runs]
        evidence = {
            "arms": {bits: ArmSpec(bits).to_doc() for bits in MATRIX_BITS},
            "seeds": self.seeds,
            "decisions": self.decisions,
            "summaries": summaries,
        }
        return runs_by_arm, evidence


def _per_seed(runs: list[ArenaRun], attr: str) -> list[float]:
    return [float(r.summary()[attr]) for r in runs]


class SuperAdditivity:
    """Single-factor effects, all-on joint effect, pairwise interactions
    and leave-one-out value — every contrast bootstrap over seeds."""

    def __init__(self, bootstrap: Bootstrap,
                 runs_by_arm: dict[str, list[ArenaRun]]):
        self.bootstrap = bootstrap
        self.runs = runs_by_arm

    def _metric(self, bits: str, attr: str = "success_rate") -> list[float]:
        return _per_seed(self.runs[bits], attr)

    def _paired_stat(self, bits_a: str, bits_b: str, attr: str,
                     tag: str) -> dict:
        a = self._metric(bits_a, attr)
        b = self._metric(bits_b, attr)
        return self.bootstrap.stat_ci(
            [x - y for x, y in zip(a, b)], tag=tag)

    def run(self) -> dict:
        p = {bits: self._metric(bits) for bits in MATRIX_BITS}
        p0 = p["000"]
        n_seeds = len(p0)
        deltas = {}
        for bit, bits in (("C", "100"), ("R", "010"), ("G", "001")):
            deltas[bit] = self.bootstrap.stat_ci(
                [x - y for x, y in zip(p[bits], p0)],
                tag=f"delta-{bit}")
        delta_all = self.bootstrap.stat_ci(
            [x - y for x, y in zip(p["111"], p0)], tag="delta-all")
        sum_ci = [deltas["C"]["mean"] + deltas["R"]["mean"]
                  + deltas["G"]["mean"]]
        gap = self.bootstrap.stat_ci(
            [(p["111"][i] - p0[i])
             - ((p["100"][i] - p0[i]) + (p["010"][i] - p0[i])
                + (p["001"][i] - p0[i]))
             for i in range(n_seeds)],
            tag="superadditivity")
        interactions = {}
        for name, (a, b, c, d) in (
                ("CR", ("110", "100", "010", "000")),
                ("CG", ("101", "100", "001", "000")),
                ("RG", ("011", "010", "001", "000"))):
            interactions[name] = self.bootstrap.stat_ci(
                [p[a][i] - p[b][i] - p[c][i] + p[d][i]
                 for i in range(n_seeds)],
                tag=f"interaction-{name}")
        loo = {
            "C": self._paired_stat("111", "011", "success_rate",
                                   "loo-C"),
            "R": self._paired_stat("111", "101", "success_rate",
                                   "loo-R"),
            "G": self._paired_stat("111", "110", "success_rate",
                                   "loo-G"),
        }
        pairwise_equal = {
            bits: self._paired_stat(bits, bits[:2] + "0",
                                    "success_rate", f"gpair-{bits}")
            for bits in ("001", "011", "101", "111")}
        return {
            "P": {bits: self.bootstrap.mean_ci(
                vals, tag=f"P-{bits}") for bits, vals in p.items()},
            "delta_single": deltas,
            "delta_all": delta_all,
            "sum_single_delta": round6(sum_ci[0]),
            "super_additivity_gap": gap,
            "interactions": interactions,
            "leave_one_out": loo,
            "g_pairwise": pairwise_equal,
        }
