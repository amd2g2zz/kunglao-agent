"""Controlled OPE experiment: independent actions are owned by the evaluator."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from devkit.experiments import ope_randomized_1034 as exp
from rlvr import learning_seal, q_cells

ROOT = Path(__file__).resolve().parents[1]
A, B = 'static-decompile', 'dynamic-trace'
TRIALS = 5000
# design.md, the calibration record: each configuration's observed A count,
# the expected count and the tolerance the protocol fixed beforehand.
# Re-recorded for the sampled-argmax law (2026-12-28): the prior enters the
# sampling Beta as one pseudo-observation at its normalised mean
# (alpha + p, beta + 1 - p), the draw is argmax(theta . multiplier).
RECORDED = {
    'asymmetric': (3892, 3895.68, 118.33),
    'history': (2654, 2608.86, 142.29),
    'excluded': (5000, 5000.0, 1.0),
    'downweighted': (0, 0.49, 3.80),
}
# the same selection laws integrated over their posterior draws. This is the
# comparison target: a property of the law, so it stays put when a receipt's
# own weights move.
LAW_TARGET = {
    'asymmetric': 3895.678,
    'history': 2608.859,
    'excluded': 5000.0,
    'downweighted': 0.489,
}


def test_seeded_fixed_weight_control_replays_and_matches_distribution():
    weights = {'a': 0.9, 'b': 0.1}
    first = exp.evaluate(weights, 31, {'a': 1, 'b': 0}, 2000)
    second = exp.evaluate(weights, 31, {'a': 1, 'b': 0}, 2000)
    assert first == second
    count_a = sum(x['family'] == 'a' for x in first['decisions'])
    assert abs(count_a / 2000 - 0.9) < 0.03
    assert all(x['propensity'] == pytest.approx(0.9 if x['family'] == 'a' else 0.1)
               for x in first['decisions'])
    assert first['verdict'] == 'exploratory'




def test_experiment_rejects_receipt_tampering_and_information_set_mismatch():
    result = exp.evaluate({'a': 0.9, 'b': 0.1}, 31, {'a': 1, 'b': 0}, 50)
    rows = result['decisions']
    assert exp.verify_receipts({'a': 0.9, 'b': 0.1}, 31, rows)
    tampered = [dict(row) for row in rows]
    tampered[0]['propensity'] = 0.123
    assert not exp.verify_receipts({'a': 0.9, 'b': 0.1}, 31, tampered)
    assert not exp.verify_receipts({'a': 0.8, 'b': 0.2}, 31, rows)
    tampered[0] = {**rows[0], 'information_set': 'state_only'}
    assert not exp.verify_receipts({'a': 0.9, 'b': 0.1}, 31, tampered)




@pytest.fixture(scope='module')
def calibration():
    """The four recorded configurations over seeds 0..4999, run once."""
    return {row['scenario']: row for row in exp.sampler_calibration()}


@pytest.mark.parametrize('scenario', sorted(RECORDED))
def test_observed_count_stays_inside_the_recorded_tolerance(calibration, scenario):
    # Arrange
    _, expected, tolerance = RECORDED[scenario]

    # Act
    observed = calibration[scenario]['observed_A']

    # Assert
    assert abs(observed - expected) <= tolerance


@pytest.mark.parametrize('scenario', sorted(LAW_TARGET))
def test_comparison_target_is_the_law_itself_not_the_receipts_own_weights(calibration, scenario):
    # Act
    target = calibration[scenario]['expected_A']

    # Assert
    assert target == pytest.approx(LAW_TARGET[scenario], abs=0.05)


def test_sampler_that_stops_applying_the_prior_is_refused(monkeypatch):
    # Arrange
    monkeypatch.setattr(q_cells, '_normalize_prior',
                        lambda prior: {family: 1.0 for family in prior})

    # Act
    def calibrate():
        return exp.sampler_calibration()

    # Assert
    with pytest.raises(AssertionError, match='asymmetric: observed'):
        calibrate()


@pytest.mark.parametrize('damage, refusal', [
    # a zero-weight candidate outside the requested support rides the receipt
    ("receipt['candidates']['unrequested'] = {'weight': 0.0}", 'the requested support is'),
    # a credited family's posterior ignores its history
    ("receipt['candidates'].get('dynamic-trace', {}).update(alpha=1.0)", 'did not move'),
], ids=['support', 'posterior'])
def test_receipt_checks_hold_under_optimized_python(damage, refusal):
    # Arrange
    code = (
        'from rlvr import q_cells\n'
        'draw = q_cells.sample_method_family\n'
        'def damaged(*args, **kwargs):\n'
        '    receipt = draw(*args, **kwargs)\n'
        f'    {damage}\n'
        '    return receipt\n'
        'q_cells.sample_method_family = damaged\n'
        'from devkit.experiments import ope_randomized_1034 as experiment\n'
        'experiment.sampler_calibration()\n'
    )

    # Act
    completed = subprocess.run(
        [sys.executable, '-O', '-c', code], cwd=ROOT, capture_output=True, text=True,
        env={**os.environ,
             'PYTHONPATH': os.pathsep.join((str(ROOT), str(ROOT / 'scripts')))},
        timeout=600)

    # Assert
    assert refusal in completed.stderr, completed.stderr






def test_compare_admits_every_execution_the_production_stamp_bound(stamped_population):
    # Act
    report = stamped_population[1]

    # Assert
    assert report['decisions'] == TRIALS


def test_compare_recovers_the_recorded_frequency_of_the_stamped_sampler(stamped_population):
    # Arrange
    _, expected, tolerance = RECORDED['asymmetric']
    observed = stamped_population[2]

    # Act
    estimate = stamped_population[1]['policies']['thompson']['snips']

    # Assert
    assert abs(estimate - expected / TRIALS) <= tolerance / TRIALS
    assert estimate == pytest.approx(observed / TRIALS, abs=1e-3)


def test_history_discount_is_a_modifier_that_enters_the_weights():
    # Arrange
    history = [{'schema': q_cells.OBS_SCHEMA, 'source': 'settlement',
                'signature_hash': 'aaaaaaaaaaaa', 'method_family': B,
                'arm_key': q_cells.arm_key(B, 'facts_snapshot', 'none', 1),
                'dispatch_id': f'history-{i}', 'credit': 1.0,
                'credit_kind': q_cells.CREDIT_KIND_SIGNED_STEP}
               for i in range(4)]
    # stated by hand: gamma=0.25 leaves 1 + .25 + .25^2 + .25^3 of credited
    # success; the shrunk anchor mean (1 + mass)/(2 + mass) enters the ECPO
    # noisy-anchor fallback (n = mass < 2) which blends toward 0.5 at
    # weight min(1, n / 2)
    mass = 1 + 0.25 + 0.25 ** 2 + 0.25 ** 3
    anchor = (1 + mass) / (2 + mass)
    weight = min(1.0, mass / 2.0)
    m = weight * anchor + (1.0 - weight) * 0.5
    discounted = (1 + mass * m, 1 + mass * (1 - m))
    law = {A: ((1.0 + 0.9, 1.0 + 0.1), 1.0),
           B: ((discounted[0] + 0.1, discounted[1] + 0.9), 1.0)}

    # Act
    row = exp.measure_selection('discounted', {A: 0.9, B: 0.1}, history, None, law, gamma=0.25)

    # Assert
    assert abs(row['observed_A'] - row['expected_A']) <= row['tolerance_count']


def test_credited_history_moves_the_posterior_on_a_host_with_an_armed_learning_seal(
        tmp_path, monkeypatch):
    # Arrange
    # the key lives in this test's directory: the host's real key is never read.
    # Armed, the production fold refuses every row that carries no seal.
    key = tmp_path / 'key'
    key.write_bytes(b'k' * 64)
    monkeypatch.setattr(learning_seal, 'KEY_PATH', key)
    # the seal anchors its build once per process: anchor it here, not on a
    # version another test left behind (tests/test_seal_799.py does the same)
    monkeypatch.setattr(learning_seal, '_ANCHOR', {'build': None})
    history = [{'schema': q_cells.OBS_SCHEMA, 'source': 'settlement',
                'signature_hash': 'aaaaaaaaaaaa', 'method_family': B,
                'arm_key': q_cells.arm_key(B, 'facts_snapshot', 'none', 1),
                'dispatch_id': f'history-{i}', 'credit': 1.0,
                'credit_kind': q_cells.CREDIT_KIND_SIGNED_STEP}
               for i in range(4)]
    law = {A: ((1.0 + 0.9, 1.0 + 0.1), 1.0),
           B: ((13.0 / 3 + 0.1, 5.0 / 3 + 0.9), 1.0)}

    # Act
    row = exp.measure_selection('history', {A: 0.9, B: 0.1}, history, None, law)

    # Assert
    # the act cannot arm or disarm the channel, so the precondition is checked
    # here with the outcome: unarmed, the count below would pass as well
    assert learning_seal.armed(), 'the isolated key did not arm the learning channel'
    assert abs(row['observed_A'] - row['expected_A']) <= row['tolerance_count']
