# -*- coding: utf-8 -*-
"""tests/test_reward_signal_1182.py — the Φ step-reward calibration gate.

The distribution sanity gate that lived with the retired mission-settlement
tests. F3a/K19 deleted the verified-dead production face
(``reward_signal.phi_contraction_gain`` / ``step_reward``); the learning-loop
simulation owns the same Φ-contraction model locally, and its calibration
pins move here against the sim's own mock face.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_EXP = ROOT / "experiments" / "learning-loop"
_SIM = _EXP / "sim"
for _p in (_EXP, _SIM, ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import loop_sim  # noqa: E402


def _hyp(hid: str, claim: str) -> dict:
    return {"id": hid, "claim": claim,
            "kill_test": f"an experiment that flips {hid}"}


def test_gain_distribution_is_sane():
    """THE calibration gate: the Φ gain distribution over ~10 synthetic
    step pairs must show active contraction > 0, no-contraction == 0,
    and refutation gain >= confirmation gain — the constants
    (PHI_KILL/PHI_CONFIRM) are sane iff this holds."""
    hyps = [_hyp("H1", "the family is md5"),
            _hyp("H2", "the primitive is poisoned"),
            _hyp("H3", "the composition swaps padding")]
    pairs_refute = [
        "H1 dies: the constant set matches sha256, not md5",
        "H2 is refuted: the known-answer test passes unmutated",
        "H1 and H2 are refuted; H3 survives on the replay evidence",
    ]
    gains_refute = [loop_sim._phi_contraction_gain(hyps, c)
                    for c in pairs_refute]
    pairs_confirm = [
        "H1 survives: the digest matches the mutated md5",
        "H1 and H2 survive: both KATs pass",
        "H3 holds: the padding order replays the capture",
        "H2 holds: the mutated round function reproduces the KAT",
    ]
    gains_confirm = [loop_sim._phi_contraction_gain(hyps, c)
                     for c in pairs_confirm]
    gains_none = [
        loop_sim._phi_contraction_gain(
            hyps, "the weather was pleasant during the run"),
        loop_sim._phi_contraction_gain([], "H1 dies"),
        loop_sim._phi_contraction_gain(hyps, ""),
    ]
    assert len(gains_refute) + len(gains_confirm) + len(gains_none) >= 10
    assert all(0.0 < g <= 1.0 for g in gains_refute), gains_refute
    assert all(0.0 < g <= 1.0 for g in gains_confirm), gains_confirm
    assert gains_none == [0.0, 0.0, 0.0], gains_none
    assert gains_refute[0] > gains_confirm[0], \
        "symmetric 1-vs-1: refutation must outweigh confirmation"
    assert gains_refute[2] > gains_confirm[1]


def test_step_reward_zero_gate_and_cost_bill():
    hyps = [_hyp("H1", "the family is md5"),
            _hyp("H2", "the primitive is poisoned"),
            _hyp("H3", "the composition swaps padding")]
    kill_one = "H1 dies: the constant set matches sha256, not md5"
    assert loop_sim._step_reward(hyps, kill_one, True, True,
                                 0, 0) == pytest.approx(1 / 3)
    assert loop_sim._step_reward(hyps, kill_one, False, True,
                                 0, 0) == 0.0
    assert loop_sim._step_reward(hyps, kill_one, True, False,
                                 0, 0) == 0.0
    theater = ("the run continued; nothing about the hypotheses "
               "was decided today")
    assert loop_sim._step_reward(hyps, theater, True, True, 0, 0) == 0.0
    assert loop_sim._step_reward(hyps, kill_one, True, True,
                                 5000, 0) == pytest.approx(1 / 3 - 0.5)
    assert loop_sim._step_reward(hyps, kill_one, True, True,
                                 20000, 3600) < 0
