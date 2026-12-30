"""Reject unsupported behavior propensities using synthetic workspaces."""
from types import SimpleNamespace

from e2e.checkpoints import _stamp_ope_propensity


def test_learned_stamp_is_the_receipts_exact_conditional_weight(tmp_path):
    ctx = SimpleNamespace(repo=tmp_path, ws=tmp_path)
    receipt = {'family': 'b',
               'candidates': {'a': {'weight': 2.0}, 'b': {'weight': 6.0},
                              'c': {'weight': 2.0}}}
    _stamp_ope_propensity(ctx, receipt, False, 'b', None)
    weights = {f: float(c['weight'])
               for f, c in receipt['candidates'].items()}
    assert receipt['propensity'] == round(
        weights['b'] / sum(weights.values()), 4)
    assert receipt['propensity'] == 0.6
    assert receipt['probability_source'] == 'selection_law_exact'


def test_unreconstructable_receipts_fall_to_the_unknown_face(tmp_path):
    ctx = SimpleNamespace(repo=tmp_path, ws=tmp_path)
    cases = [
        # the chosen family is absent from the receipt's candidates
        {'family': 'a', 'candidates': {'b': {'weight': 1.0}}},
        # every candidate weight is zero: the total is not a support
        {'family': 'a', 'candidates': {'a': {'weight': 0.0},
                                       'b': {'weight': 0.0}}},
        # a non-finite weight cannot be a probability numerator
        {'family': 'a', 'candidates': {'a': {'weight': float('nan')},
                                       'b': {'weight': 1.0}}},
        # a candidate without a weight entry
        {'family': 'a', 'candidates': {'a': {'p_llm': 1.0},
                                       'b': {'weight': 1.0}}},
        # a candidate that is not a mapping
        {'family': 'a', 'candidates': {'a': 'bad', 'b': {'weight': 1.0}}},
        # a stringy weight is not a number
        {'family': 'a', 'candidates': {'a': {'weight': '1.0'},
                                       'b': {'weight': 1.0}}},
        # a boolean weight is not a probability weight
        {'family': 'a', 'candidates': {'a': {'weight': True},
                                       'b': {'weight': 1.0}}},
        # a non-positive weight cannot enter a proportional support
        {'family': 'a', 'candidates': {'a': {'weight': -1.0},
                                       'b': {'weight': 3.0}}},
        {'family': 'a', 'candidates': {'a': {'weight': 0.0},
                                       'b': {'weight': 3.0}}},
        # no candidates at all
        {'family': 'a', 'candidates': None},
    ]
    for receipt in cases:
        _stamp_ope_propensity(ctx, receipt, False, 'a', None)
        assert receipt['propensity'] is None, receipt
        assert receipt['probability_source'] == 'unknown', receipt
