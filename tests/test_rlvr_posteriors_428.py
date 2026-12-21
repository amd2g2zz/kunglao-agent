# -*- coding: utf-8 -*-
"""tests/test_rlvr_posteriors_428.py — the DTS γ-schedule pins.

The (state, arm) Bernoulli row store that issue 428 originally shipped
here is retired (its write face never had a production caller; the
credit-to-arm loop settled on the selection_fold channel). What stays
pinned is the module's live face: the outcome-adaptive γ schedule, the
constant-γ factory, and the EX-2-cited shipped defaults.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import posteriors as rp  # noqa: E402


def _fhex(value) -> str:
    return float(value).hex()


class TestSchedules:
    def test_gamma_constant_is_constant(self):
        sched = rp.gamma_constant(0.95)
        assert [sched.next_gamma(1) for _ in range(5)] == [0.95] * 5

    def test_gamma_constant_domain_enforced(self):
        for bad in (0, -1, 1.5, float("nan")):
            with pytest.raises(ValueError):
                rp.gamma_constant(bad)
        assert rp.gamma_constant(1.0).gamma() == 1.0

    def test_adaptive_poor_outcomes_hold_gamma_near_floor(self):
        """Owner semantics: poor recent outcomes → γ grows slowly (stays
        near the floor = strong forgetting → self-heal capacity)."""
        sched = rp.OutcomeAdaptiveGamma(gamma_floor=0.8, ema_lambda=0.9)
        first = sched.next_gamma(0)
        assert first == pytest.approx(0.9)  # m0 = 0.5 → γ0 = 0.8+0.2·0.5
        gammas = [sched.next_gamma(0) for _ in range(40)]
        assert all(g >= 0.8 for g in gammas)          # floor respected
        assert all(g2 <= g1 for g1, g2 in zip(gammas, gammas[1:]))
        assert gammas[-1] < 0.81                       # pinned near floor

    def test_adaptive_improving_outcomes_anneal_to_one(self):
        sched = rp.OutcomeAdaptiveGamma(gamma_floor=0.8, ema_lambda=0.9)
        [sched.next_gamma(0) for _ in range(10)]
        gammas = [sched.next_gamma(1) for _ in range(60)]
        assert all(g2 >= g1 for g1, g2 in zip(gammas, gammas[1:]))
        assert gammas[-1] > 0.99                       # γ → 1 when improving

    def test_adaptive_is_deterministic_and_isolated(self):
        """Two fresh schedules on the same stream produce identical γ
        sequences (no hidden global state), and one schedule's state
        never leaks into another."""
        def run():
            sched = rp.OutcomeAdaptiveGamma(gamma_floor=0.8, ema_lambda=0.9)
            return [sched.next_gamma(o) for o in (1, 0, 0, 1, 1, 0)]
        seq1, seq2 = run(), run()
        assert seq1 == seq2
        assert len(set(map(_fhex, seq1))) == len(seq1)

    def test_adaptive_domain_enforced(self):
        for floor, lam in ((0, 0.9), (-0.1, 0.9), (1.0, 0.9), (0.8, 0),
                           (0.8, 1), (0.8, 1.5), (float("nan"), 0.9)):
            with pytest.raises(ValueError):
                rp.OutcomeAdaptiveGamma(gamma_floor=floor, ema_lambda=lam)

    def test_adaptive_observes_clamped_fractional_outcomes(self):
        """The EMA domain: fractional credit streams in [0, 1] drive the
        same schedule (out-of-band values clamp), so one schedule can
        serve every DTS read face."""
        sched = rp.OutcomeAdaptiveGamma(gamma_floor=0.8, ema_lambda=0.9)
        sched.observe(1.5)   # clamps to 1
        sched.observe(-0.5)  # clamps to 0
        m_after = (0.9 * 0.5) + 0.1 * 1.0    # m1 from the clamped good
        m_after = 0.9 * m_after + 0.1 * 0.0  # m2 from the clamped bad
        assert sched.gamma() == pytest.approx(0.8 + 0.2 * m_after)


# ---------- defaults ship as EX-2-cited constants ----------------------------

class TestDefaults:
    def test_named_constants_exist_and_are_in_domain(self):
        for name in ("PRIOR_ALPHA_DEFAULT", "PRIOR_BETA_DEFAULT",
                     "GAMMA_FLOOR_DEFAULT", "ADAPTIVE_EMA_LAMBDA_DEFAULT"):
            assert hasattr(rp, name), name
        assert 0.0 < rp.GAMMA_FLOOR_DEFAULT < 1.0
        assert 0.0 < rp.ADAPTIVE_EMA_LAMBDA_DEFAULT < 1.0
        assert rp.PRIOR_ALPHA_DEFAULT > 0.0
        assert rp.PRIOR_BETA_DEFAULT > 0.0

    def test_default_schedule_is_the_outcome_adaptive_one(self):
        sched = rp.default_schedule()
        assert isinstance(sched, rp.OutcomeAdaptiveGamma)
        assert sched.gamma_floor == rp.GAMMA_FLOOR_DEFAULT
        assert sched.ema_lambda == rp.ADAPTIVE_EMA_LAMBDA_DEFAULT

    def test_constants_cite_ex2_calibration(self):
        """The free-parameter discipline: defaults cite EX-2, not vibes —
        the module docstring + constant comments must carry the citation."""
        source = Path(rp.__file__).read_text(encoding="utf-8")
        assert "EX-2" in source
        assert "ex2-gamma-calibration" in source

    def test_retired_store_face_is_gone(self):
        """The dead row-store face (write face never had a production
        caller) stays retired — the module exposes the schedule and the
        prior constants only."""
        for gone in ("record", "read", "fold", "PosteriorView",
                     "row_schema_lint", "SCHEMA"):
            assert not hasattr(rp, gone), gone
