# -*- coding: utf-8 -*-
"""posteriors.py — the DTS γ-schedule module (Discounted Thompson Sampling,
issue 428 + 420 P2).

Retirement note: the (state, arm) Bernoulli row store that once lived
here (schema ``posterior-store/1``; record/read/fold/PosteriorView over
``knowledge-store.jsonl``) is removed — its write face never had a
production caller, and the credit-to-arm learning loop settled on the
selection_fold/q_cells channel. The γ schedule and the prior constants
are the module's live faces; every consumer imports the schedule, none
imports the store.

ONE engine: DTS everywhere, day one (owner ruling 2026-09-29: DTS
REPLACES TS — there is no plain-TS default and no activation-pending
shim anywhere on this surface).

γ schedule — outcome-adaptive (owner semantics 1:1): poor recent
outcomes → γ grows slowly (stays near the floor = strong forgetting, so
early misattribution decays out — self-healing against issue 421-residual
noise); improving outcomes → γ → 1. Declared form:

    m ← λ·m + (1-λ)·outcome   (EMA of outcomes, m0 = 0.5)
    γ  = floor + (1-floor)·m  ∈ (0, 1]

Free-parameter discipline: γ_floor and λ are MEASURED, not vibes — the
calibration replay lives in ``experiments/ex2-gamma-calibration.md``
(synthetic drift injected into a posterior bank; tracking error across
constant {0.9, 0.95, 0.98, 0.99, 1.0} + the adaptive schedule) and the
shipped defaults cite those numbers. Prior strength
(PRIOR_ALPHA/BETA_DEFAULT) is the learning-rate knob: how many
observations a cell carries at birth.

Determinism: the EMA recurrence runs one IEEE multiply + add per
element, input order — bit-exact replay is pinned in
tests/test_rlvr_posteriors_428.py. No numpy float crosses a boundary
(numpy policy 3, issue 420).
"""
from __future__ import annotations

import math

# Pseudo-count priors = the learning-rate knob (prior strength = how many
# observations a newborn cell carries). Beta(1, 1) uniform: every arm is
# equally plausible until data arrives. EX-2 varies prior strength as a
# sensitivity axis; the uniform unit prior stayed optimal on the
# calibrated grid (experiments/ex2-gamma-calibration.md).
PRIOR_ALPHA_DEFAULT = 1.0
PRIOR_BETA_DEFAULT = 1.0

# EX-2 calibration result (experiments/ex2-gamma-calibration.md, declared
# synthetic: 4-arm bank, flip arm 0.8→0.2 at t=300, T=600, 25 seeds —
# experiments/ex2_gamma_calibration.py, bit-anchored to the γ recurrence):
# chosen = outcome-adaptive floor=0.8 / EMA λ=0.9.
#   post-flip tracking err 0.181 (const γ=1.0: 0.430 — never heals; const
#   γ=0.9: 0.134 at the price of PERMANENT forgetting + worst-tier pre-flip
#   noise 0.093 ≈ adaptive's 0.095), regret 43.5 (γ=1.0: 69.9), cold-start
#   width 0.167 — 2nd widest of the grid (owner: 冷启动偏向更大探索空间).
# floor=0.9 variants hold γ too close to 1 while wounded (post_err ≈ 0.30).
GAMMA_FLOOR_DEFAULT = 0.8
ADAPTIVE_EMA_LAMBDA_DEFAULT = 0.9


# --- γ schedules (declared forms; EX-2-calibrated constants above) ----------

def _require_gamma(name: str, value) -> float:
    """γ domain wall: numeric, finite, in (0, 1]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number in (0, 1], got {value!r}")
    g = float(value)
    if math.isnan(g) or math.isinf(g) or not (0.0 < g <= 1.0):
        raise ValueError(f"{name} must be in (0, 1], got {value!r}")
    return g


class _ConstantGamma:
    """γ = c for every observation (the EX-2 calibration grid face)."""

    def __init__(self, gamma: float):
        self.gamma_const = _require_gamma("gamma", gamma)

    @property
    def gamma_floor(self) -> float:  # symmetry with OutcomeAdaptiveGamma
        return self.gamma_const

    ema_lambda = None  # a constant schedule has no EMA

    def gamma(self) -> float:
        return self.gamma_const

    def observe(self, outcome) -> None:  # stateless: nothing to fold in
        return None

    def next_gamma(self, outcome) -> float:
        self.observe(outcome)
        return self.gamma()


class OutcomeAdaptiveGamma:
    """The outcome-adaptive schedule (declared form, see module doc).

    γ is a function of the PAST outcome stream only (no peeking):
    ``γ = floor + (1-floor)·m`` with ``m`` the EMA of outcomes. Poor
    stretch → m falls → γ sits near the floor (strong forgetting, the
    self-heal window); improving → m rises → γ anneals to 1.

    DECLARED v0.1.6 simplification: the EMA observes the outcome stream
    it is fed — one global regime per bank in the EX-2 calibration. A
    wounded cell that stops being played cannot feed its own bad
    outcomes in (EX-2 finding 3, experiments/ex2-gamma-calibration.md);
    per-cell γ routing is the named v0.2 refinement.
    """

    def __init__(self, gamma_floor: float = GAMMA_FLOOR_DEFAULT,
                 ema_lambda: float = ADAPTIVE_EMA_LAMBDA_DEFAULT):
        floor = _require_gamma("gamma_floor", gamma_floor)
        if isinstance(floor, bool) or not (0.0 < floor < 1.0):
            raise ValueError(
                f"gamma_floor must be in (0, 1) exclusive, got {gamma_floor!r}")
        lam = _require_gamma("ema_lambda", ema_lambda)
        if isinstance(lam, bool) or not (0.0 < lam < 1.0):
            raise ValueError(
                f"ema_lambda must be in (0, 1) exclusive, got {ema_lambda!r}")
        self.gamma_floor = floor
        self.ema_lambda = lam
        self._m = 0.5  # neutral seed: a newborn cell is neither good nor bad

    def gamma(self) -> float:
        """γ in force for the NEXT observation (from past outcomes only)."""
        return self.gamma_floor + (1.0 - self.gamma_floor) * self._m

    def observe(self, outcome) -> None:
        """Fold one outcome into the EMA: ``m ← λ·m + (1−λ)·outcome``.
        Domain: Bernoulli 0/1 (the outcome vocabulary) AND fractional
        outcomes in [0, 1] (the credit streams — e.g. q_cells'
        rail-clamped round credit — so ONE schedule drives every DTS
        read face). Bernoulli inputs are bit-identical to the 0/1
        truthiness fold; out-of-band values clamp into [0, 1]."""
        o = max(0.0, min(1.0, float(outcome)))
        self._m = self.ema_lambda * self._m + (1.0 - self.ema_lambda) * o

    def next_gamma(self, outcome) -> float:
        """Convenience: γ now, then fold the outcome in (engine loop)."""
        g = self.gamma()
        self.observe(outcome)
        return g


def gamma_constant(gamma: float) -> _ConstantGamma:
    """Constant-γ schedule factory (the EX-2 calibration grid face)."""
    return _ConstantGamma(gamma)


def default_schedule() -> OutcomeAdaptiveGamma:
    """THE shipped default schedule (the EX-2 constants above) — the one
    γ face of the DTS engine. Every module-wide default imports THIS; no
    duplicated constants anywhere (owner ruling 2026-09-29)."""
    return OutcomeAdaptiveGamma(gamma_floor=GAMMA_FLOOR_DEFAULT,
                                ema_lambda=ADAPTIVE_EMA_LAMBDA_DEFAULT)


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
