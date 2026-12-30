"""Reject unsupported behavior propensities using synthetic workspaces."""
import json
from types import SimpleNamespace


from rlvr import consolidated_ledger as cl
from e2e.checkpoints import _stamp_ope_propensity


def _record(ws, claim, family, *, propensity=0.5, reward=1.0, dispatch_id=None, **env_extra):
    (ws / 'runs' / 'logs').mkdir(parents=True, exist_ok=True)
    decision_id = dispatch_id or claim
    env = {'family': family, 'dispatch_id': decision_id, 'propensity': propensity,
           'candidates': {'a': {'weight': 1.0}, 'b': {'weight': 1.0}}}
    env.update(env_extra)
    with (ws / 'runs' / 'logs' / 'e2e-audit.jsonl').open('a') as f:
        f.write(json.dumps({'event': 'method_family_recorded', 'claim': claim,
                            'detail': {'method_family': family, 'envelope': env}}) + '\n')
    transition = {'schema': 'transition/1', 'dispatch_id': decision_id, 'a': family,
                  'probability_action': 'method_family',
                  'probability_source': env.get('probability_source'),
                  'information_set': env.get('information_set'), 'propensity': propensity}
    if reward != 'absent':
        transition['r_incr'] = reward
    assert cl.append(ws, 'experience', transition)














def _rewrite(ws, edit):
    """Parse both on-disk carriers, let ``edit`` change their rows, write them back."""
    audits = ws / 'runs/logs/e2e-audit.jsonl'
    transitions = ws / 'runs/experience.jsonl'
    audit_rows = [json.loads(line) for line in audits.read_text().splitlines()]
    transition_rows = [json.loads(line) for line in transitions.read_text().splitlines()]
    edit(audit_rows, transition_rows)
    audits.write_text(''.join(json.dumps(row) + '\n' for row in audit_rows))
    transitions.write_text(''.join(json.dumps(row) + '\n' for row in transition_rows))






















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
















def test_a_strict_leader_keeps_its_ranking_when_only_the_tail_ties(tmp_path):
    report = _uniform_population(tmp_path, lambda family: float(family == 'a'))

    estimates = {policy: entry['snips'] for policy, entry in report['policies'].items()}

    assert estimates['eps-greedy'] > estimates['thompson'] == estimates['uniform']
    assert report['verdict']['best'] == 'eps-greedy'
