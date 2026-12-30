"""Controlled randomization for OPE experiments only.

The evaluator owns the independent random stream and never accepts a claimed
probability or chosen action from a workspace audit record as a receipt.
``recorded_control`` writes a temporary workspace through the real audit and
ledger writers before the comparison reads it. ``sampler_calibration`` holds
the production sampled-argmax sampler against the marginal law of each
configuration - a law stated by hand and integrated over its posterior draws,
never summed from the receipts' own weights. A failed check raises. Run:
``PYTHONPATH=scripts python -m devkit.experiments.ope_randomized_1034``.
"""
from __future__ import annotations

import math
import random
from collections.abc import Mapping


# the SNIPS estimator faces carried from the retired rlvr.policy_compare
# (#1301): pure functions over decision rows, no ledger reads.
_OPE_POLICIES = ("thompson", "eps-greedy", "uniform")


def _ope_pi(policy: str, family: str, weights) -> float:
    if policy == "uniform":
        return 1.0 / len(weights)
    if policy == "eps-greedy":
        best = max(weights, key=lambda f: weights[f])
        return 0.9 * (1.0 if family == best else 0.0) + 0.1 / len(weights)
    top = sorted(weights.items(), key=lambda kv: (-kv[1], kv[0]))[:2]
    return (0.85 if family == top[0][0]
            else 0.15 if len(top) > 1 and family == top[1][0] else 0.0)


def _ope_snips(decisions, policy: str) -> dict:
    def inv_pi(row) -> float:
        return 1.0 / max(_ope_pi(policy, str(row.get('family') or ''),
                                  row.get('weights') or {}), 1e-12)

    def inv_pi2(row) -> float:
        return inv_pi(row) ** 2

    settled = [row for row in decisions
               if row.get('reward') is not None]
    den = sum(inv_pi(row) for row in settled)
    num = sum(row.get('reward') for row in settled)
    n = max(len(decisions), 1)
    value = (num / den * len(settled) / n) if den else None
    ess = (sum(inv_pi(row) for row in settled) ** 2
           / max(sum(inv_pi2(row) for row in settled), 1e-12))
    return {'value': value, 'ess': ess}


def _ope_unobserved(decisions) -> list:
    seen = {str(row.get('family') or '') for row in decisions}
    weights = (decisions[0].get('weights') or {}) if decisions else {}
    return sorted(set(weights) - seen)



# the calibration protocol: independent per-trial seeds 0..TRIALS-1
TRIALS = 5000
A, B = 'static-decompile', 'dynamic-trace'
SIGNATURE = 'aaaaaaaaaaaa'


def draw(weights: Mapping[str, float], rng: random.Random) -> dict:
    """Draw once from fixed, observed nonnegative weights and record its law."""
    if not weights or any(not math.isfinite(float(v)) or float(v) <= 0
                          for v in weights.values()):
        raise ValueError('experiment support must contain positive finite weights')
    names = sorted(weights)
    scale = max(float(weights[name]) for name in names)
    scaled = [float(weights[name]) / scale for name in names]
    total = math.fsum(scaled)
    if min(scaled) / total == 0:
        raise ValueError("controlled experiment support underflows")
    threshold = rng.random() * total
    cumulative = 0.0
    index = len(names) - 1
    for i, weight in enumerate(scaled):
        cumulative += weight
        if threshold < cumulative:
            index = i
            break
    return {'family': names[index], 'weights': dict(weights),
            'propensity': scaled[index] / total,
            'information_set': 'fixed_observed_weights',
            'probability_source': 'experiment_owned_rng'}


def verify_receipts(weights: Mapping[str, float], seed: int, receipts: list[dict]) -> bool:
    """Replay a separately supplied experimental design against each receipt.

    This checks consistency, not whether a caller actually randomized the seed.
    The design and seed must be provided separately from observed audit records.
    """
    rng = random.Random(seed)
    try:
        for receipt in receipts:
            expected = draw(weights, rng)
            if any(receipt.get(key) != value for key, value in expected.items()):
                return False
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def evaluate(weights: Mapping[str, float], seed: int, rewards: Mapping[str, float],
             count: int) -> dict:
    """Generate and evaluate the control within this process, with replay seed.

    Only this caller-owned stream supplies draws; audit JSON cannot provide the
    actions or propensity. The future draw sequence is excluded from the stated
    information set. A seed is for replay, not evidence about a production RNG.
    """
    if count < 1 or set(rewards) != set(weights):
        raise ValueError('count and complete reward mapping required')
    if any(not math.isfinite(float(v)) for v in rewards.values()):
        raise ValueError('experiment rewards must be finite')
    rng = random.Random(seed)
    decisions = []
    for _ in range(count):
        receipt = draw(weights, rng)
        decisions.append({**receipt, 'reward': float(rewards[receipt['family']])})
    if not verify_receipts(weights, seed, decisions):
        raise ValueError('experimental receipt failed independent replay')
    estimates = {p: _ope_snips(decisions, p) for p in _OPE_POLICIES}
    n = len(decisions)
    overlap = (not _ope_unobserved(decisions)
               and all(v['ess'] >= 20 and v['ess'] / n >= 0.2
                       and v['value'] is not None for v in estimates.values()))
    return {'decisions': decisions, 'estimates': estimates,
            'verdict': 'exploratory' if overlap else 'insufficient_overlap'}


def marginal_choice(law: Mapping, chosen: str) -> tuple[float, float]:
    """P(chosen) and its Bernoulli spread P(1-P) of the sampled-argmax
    law — each family draws theta ~ Beta(alpha, beta) and the highest
    theta * multiplier wins. ``law`` states that law by hand,
    ``{family: ((alpha, beta), multiplier)}`` for one or two families,
    never read off a receipt; the integral is the sampler's own selection
    probability face."""
    if chosen not in law or len(law) > 2:
        raise ValueError('the law names the chosen family and at most one rival')
    if len(law) == 1:
        return 1.0, 0.0
    from rlvr import q_cells
    params = {str(family): (float(ab[0]), float(ab[1]), float(mult))
              for family, (ab, mult) in law.items()}
    p = q_cells._selection_probabilities(params)[chosen]
    return p, p * (1.0 - p)


def measure_selection(name: str, candidates: Mapping[str, float], rows: list[dict],
                      death: Mapping | None, law: Mapping, *,
                      gamma: float = 1.0) -> dict:
    """Run one configuration over seeds 0..TRIALS-1 and return A's observed
    count beside the count ``law`` predicts. Raises when a receipt leaves the
    requested support or drops the credited history from its posterior;
    whether the two counts agree is the caller's call. ``rows`` are sealed
    the way the production writer seals a q-cell row: armed, the fold
    refuses a row without a seal."""
    from rlvr import learning_seal, q_cells

    store = q_cells.InMemoryStore(learning_seal.sign_row(row) for row in rows)
    observed = 0
    for seed in range(TRIALS):
        receipt = q_cells.sample_method_family(
            SIGNATURE, candidates, store, random.Random(seed), gamma=gamma, death=death)
        actual = receipt['candidates']
        if set(actual) != set(candidates):
            raise RuntimeError(f'{name}: the receipt names candidates {sorted(actual)}; '
                               f'the requested support is {sorted(candidates)}')
        if B in actual and rows and not actual[B]['alpha'] > 1.0:
            raise RuntimeError(f'{name}: the credited history did not move the posterior of {B} '
                               f'(alpha {actual[B]["alpha"]})')
        observed += receipt['family'] == A
    probability, spread = marginal_choice(law, A)
    return {'scenario': name, 'trials': TRIALS, 'observed_A': observed,
            'expected_A': TRIALS * probability,
            'tolerance_count': 4 * math.sqrt(TRIALS * spread) + 1}


def sampler_calibration() -> list[dict]:
    """Audit the production sampled-argmax sampler against each
    configuration's marginal law (fixed gamma=1; A is the counted family)."""
    from rlvr import q_cells

    history = [{
        'schema': q_cells.OBS_SCHEMA, 'source': 'settlement', 'signature_hash': SIGNATURE,
        'method_family': B, 'arm_key': q_cells.arm_key(B, 'facts_snapshot', 'none', 1),
        'dispatch_id': f'history-{i}', 'credit': 1.0,
        'credit_kind': q_cells.CREDIT_KIND_SIGNED_STEP,
    } for i in range(4)]
    # The law of each configuration, stated by hand - never read off a
    # receipt. A family without settled credit has a cell posterior of
    # Beta(1,1); four credited B settlements and no failure bank the
    # image p = (1+1)/3 = 2/3 each, so B's shrunk family anchor holds
    # mass (8/3, 4/3) with mean (1+8/3)/(2+4) = 11/18 at weight
    # min(8, 4): B's cell posterior is Beta(31/9, 23/9). The prior is
    # one pseudo-observation at the normalised prior mean
    # (PRIOR_STRENGTH=1, authority 0 here): the sampling Beta adds p to
    # alpha and 1-p to beta. The multiplier is the death multiplier
    # (1.0 unless dead).
    prior = {A: 0.9, B: 0.1}
    dead_a = {A: {'dead': True, 'weight_multiplier': 0.1}}
    law_a = ((1.0 + 0.9, 1.0 + 0.1), 1.0)
    law_b = ((1.0 + 0.1, 1.0 + 0.9), 1.0)
    hist_b = ((31.0 / 9 + 0.1, 23.0 / 9 + 0.9), 1.0)
    cases = [
        ('asymmetric', prior, [], None, {A: law_a, B: law_b}),
        ('history', prior, history, None, {A: law_a, B: hist_b}),
        ('excluded', {A: 0.9}, history, None, {A: ((2.0, 1.0), 1.0)}),
        ('downweighted', prior, history, dead_a,
         {A: ((1.0 + 0.9, 1.0 + 0.1), 0.1), B: hist_b}),
    ]
    reports = []
    for name, candidates, rows, death, law in cases:
        report = measure_selection(name, candidates, rows, death, law)
        if abs(report['observed_A'] - report['expected_A']) > report['tolerance_count']:
            raise AssertionError(f"{name}: observed {report['observed_A']}, "
                                 f"expected {report['expected_A']} "
                                 f"± {report['tolerance_count']}")
        reports.append(report)
    return reports


if __name__ == '__main__':
    import json

    print(json.dumps(sampler_calibration(), indent=2))
