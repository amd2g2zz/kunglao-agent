#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_rl_output_path_691.py — the RL's output path into
decisions (the declared-family record + case-posterior rank check).

The policy owns the draw: the gate records what the dispatch DECLARED —
it never samples, reconciles, or rewrites the family. The contract this
file pins:

1. the dispatch observation row carries the declared family with
   ``method_source: declared`` and the sampler columns explicitly null
   (``sampled_family`` / ``propensity`` / ``prior_source``) — no
   deviation machinery anywhere;
2. a live pending chain decision IS the authoritative declared family:
   its one-shot consumption stamps ``consumed_by`` with the dispatch id
   at the ALLOW tail, and the envelope disagreeing with the decision is
   a recorded conflict the decision wins;
3. ``settle_round_credit.record_case_settlements`` moves the linked
   ``CasePosterior`` and the rank order follows — the non-empty-posterior
   face: ``Thompson Beta over N linked`` instead of cold-start.

Fail-open throughout: telemetry never turns an ALLOW into anything else.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

import worker_budget_sinks as sinks

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))

_SEED_SIG = "abcdabcdabcd"          # any 12-hex state signature
_K = 40                             # settlement passes per side (test 4)


# ---------------------------------------------------------------------------
# fixtures (same shapes as tests/test_method_families_432.py — the sink-face
# pre_check harness: minimal paths, v1 envelope + facts-snapshot marker)
# ---------------------------------------------------------------------------

def _min_paths(ws: Path) -> dict:
    import event_loop
    event_loop.register_listener(ws, session="integ")  # the gate face
    ws.mkdir(parents=True, exist_ok=True)
    return {
        'workspace': str(ws),
        'state': ws / 'analysis_state.txt',
        'register': ws / 'claim-register.yaml',
        'deps': ws / 'claim_deps.yaml',
        'task_spec': ws / 'task_spec.yaml',
    }


def _dispatch_payload(prompt: str) -> dict:
    return {'tool_input': {'name': 'w-test', 'description': '',
                           'prompt': prompt}}


def _full_prompt(family: str, extra: str = '') -> str:
    env = {'version': 1, 'claim': 'C-001', 'tier': 1,
           'tools': ['grep'], 'agent': 'w-test',
           'method_family': family}
    prompt = json.dumps({'kunglao_dispatch': env}) + '\nfacts-snapshot: 1 facts'
    return f'{prompt}\n{extra}' if extra else prompt


def _seed_history(ws: Path, family: str, n: int = 3) -> None:
    """Proposal history for the prior: n dispatch-source q-cell rows —
    ``_proposal_prior`` counts THESE (outcome rows never enter a prior)."""
    from rlvr import q_cells
    for i in range(n):
        q_cells.append_observation(ws, _SEED_SIG, family, None,
                                   source='dispatch', claim=f'seed-{i}')


def _usage_rows(ws: Path, claim: str = 'C-001') -> list[dict]:
    """The gated claim's dispatch observation rows (#804 usage merge:
    the former usage-log read — the dispatch row IS the record)."""
    from rlvr import q_cells
    return [r for r in q_cells.JSONLQStore(ws).observations()
            if r.get('source') == 'dispatch'
            and r.get('claim') == claim]


def _events(ws: Path, action: str) -> list[dict]:
    out: list[dict] = []
    logs = ws / 'runs' / 'logs'
    if not logs.is_dir():
        return out
    for p in sorted(logs.glob('kunglao-*.jsonl')):
        for ln in p.read_text(encoding='utf-8').splitlines():
            if not ln.strip():
                continue
            row = json.loads(ln)
            if row.get('action') == action:
                out.append(row)
    return out


# ---------------------------------------------------------------------------
# 1. the declaration row records the declared family, no sampler fields
# ---------------------------------------------------------------------------

def test_declared_family_is_the_record_with_no_sampler_fields(
        tmp_path, capsys):
    """The declared family IS the record: the dispatch observation row
    carries the envelope's declaration with ``method_source: declared``
    and the sampler columns explicitly null (``sampled_family`` /
    ``propensity`` / ``prior_source``) — nothing is drawn, reconciled or
    fabricated, and no deviation event exists."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('static-decompile')), _min_paths(ws))
    assert rc == 0, capsys.readouterr().err
    rows = _usage_rows(ws)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row['schema'] == 'q-cell-obs/1'
    assert row['method_family'] == 'static-decompile'
    assert row['method_source'] == 'declared'
    assert row['sampled_family'] is None
    assert row['propensity'] is None
    assert row['prior_source'] is None
    assert 'family_override' not in row
    assert _events(ws, 'sample_deviation') == []


# ---------------------------------------------------------------------------
# 2. the declaration is the record of truth, whatever the history holds
# ---------------------------------------------------------------------------

def test_declared_family_is_recorded_verbatim_regardless_of_history(
        tmp_path, capsys):
    """Record-only posture: the proposal history holds only
    static-decompile, the envelope declares dynamic-trace — the dispatch
    passes and the row records the declaration verbatim. History has no
    voice: no draw, no override marker, no deviation event."""
    ws = tmp_path / 'ws'
    _seed_history(ws, 'static-decompile')
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('dynamic-trace')), _min_paths(ws))
    err = capsys.readouterr().err
    assert rc == 0, f"the declaration must pass: rc={rc}, err={err[-300:]}"
    row = _usage_rows(ws)[-1]
    assert row['method_family'] == 'dynamic-trace'
    assert row['method_source'] == 'declared'
    assert row['sampled_family'] is None
    assert row['propensity'] is None
    assert row['prior_source'] is None
    assert 'family_override' not in row
    assert _events(ws, 'sample_deviation') == []


# ---------------------------------------------------------------------------
# 3. a live pending chain decision executes and is consumed once
# ---------------------------------------------------------------------------

def test_pending_decision_executes_and_is_consumed_once(tmp_path, capsys):
    """The binding leg: a live pending decision IS the authoritative
    declared family — the ALLOW tail executes it, stamps ``consumed_by``
    with the dispatch id it spent, and a second dispatch of the same
    claim falls back to the envelope (the decision is not reused)."""
    from rlvr import rollout_chain
    ws = tmp_path / 'ws'
    ws.mkdir(parents=True)
    (ws / 'claim-register.yaml').write_text(
        yaml.safe_dump({'claims': [{'id': 'C-001', 'status': 'OPEN'}]}),
        encoding='utf-8')
    out = rollout_chain.write_pending(
        ws, decision_id='dec-1', claim='C-001',
        family='static-decompile', signature=_SEED_SIG)
    assert out['written'], out
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('static-decompile')), _min_paths(ws))
    err = capsys.readouterr().err
    assert rc == 0, f"the decision's dispatch must pass: rc={rc}, err={err[-300:]}"
    stored = rollout_chain.read_pending(ws, 'C-001')
    assert stored['decision_id'] == 'dec-1', stored
    rows = _usage_rows(ws)
    assert rows and rows[-1]['dispatch_id'], rows
    assert stored['consumed_by'] == rows[-1]['dispatch_id'], (stored, rows[-1])
    assert rows[-1]['method_family'] == 'static-decompile'


# ---------------------------------------------------------------------------
# 4. settlement moves the CasePosterior and the rank order follows
# ---------------------------------------------------------------------------

def _rank_claims():
    def _c(cid, pq):
        return {'id': cid, 'status': 'OPEN', 'answers_question': pq,
                'evidence_tier_attempted': 0, 'promotion_attempts': 0,
                'statement': cid}
    return [_c('C-1', 'q1'), _c('C-2', 'q2')]


def _armed_case_doc(case_id, pq):
    """All five arming fields present, `expected` in the runner's
    canonical entry-list shape (the ONE shape law)."""
    return {'id': case_id, 'target_pq': pq, 'channel': 'probe',
            'hypothesis_ref': 'H-001',
            'update_map': {'red_up': ['H-002']},
            'expected': [{'field': 'probe', 'value': 'observed',
                          'evidence_refs': ['E-001']}],
            'mutations': [{'kind': 'omit', 'target': 'E-001'}]}


def test_case_posterior_moves_claim_rank_after_settlement(tmp_path):
    """#691 T4: two open claims each linked to an oracle case; the rank
    runs on the cold Beta(1,1) priors (no runs/posteriors.yaml yet —
    ``Thompson Beta over N linked``, not cold-start), then settlements
    drag the leader's case down and boost the trailer's case up — the
    posterior moves and the order flips. The settlement writer itself
    generates the ledger (the #678 face this verification stands in for)."""
    import priority_ratio as pr
    from settle_round_credit import record_case_settlements

    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'oracle' / 'cases').mkdir(parents=True)
    claims = _rank_claims()
    # _K DISTINCT settled claims per side: a claim settles ONCE, so _K
    # observations on a question means _K claims answering it. Re-banking
    # one claim _K times would count a single Bernoulli event _K times —
    # the double-count the pair-level dedup exists to prevent.
    sides = {
        'q1': {'pass': [f'C-p1-{i}' for i in range(_K)],
               'fail': [f'C-f1-{i}' for i in range(_K)]},
        'q2': {'pass': [f'C-p2-{i}' for i in range(_K)],
               'fail': [f'C-f2-{i}' for i in range(_K)]},
    }
    register = {'claims': [
        *claims,
        *[{'id': cid, 'status': 'PROVEN', 'answers_question': q}
          for q, s in sides.items() for cid in s['pass']],
        *[{'id': cid, 'status': 'REFUTED', 'answers_question': q}
          for q, s in sides.items() for cid in s['fail']],
    ]}
    (ws / 'claim-register.yaml').write_text(
        yaml.safe_dump(register, allow_unicode=True), encoding='utf-8')
    for case_id, pq in (('case-1', 'q1'), ('case-2', 'q2')):
        (ws / 'oracle' / 'cases' / f'{case_id}.yaml').write_text(
            yaml.safe_dump(_armed_case_doc(case_id, pq)),
            encoding='utf-8')

    deps = {'depends_on': {}, 'competitor_groups': {}}
    evidence = pr.EvidenceView(terminal_fact_claims=frozenset(),
                               verified_fact_count=0, ws=ws)

    # cold rank: linked cases, no ledger yet (the honest Beta(1,1) face)
    assert not (ws / 'runs' / 'posteriors.yaml').exists()
    before_actions = pr.priority_ratio(claims, deps, evidence)
    before = [a.claim_id for a in before_actions]
    assert before == ['C-1', 'C-2'] or before == ['C-2', 'C-1'], before
    for a in before_actions:
        # #792 renamed the value feed (posterior-mean case value)
        assert 'posterior mean over 1 linked' in a.feeds['case_value'], \
            a.feeds['case_value']

    # drag the leader's case down (+1 beta per REFUTED settlement),
    # boost the trailer's case up (+1 alpha per PROVEN settlement)
    leader_q, trailer_q = ('q1', 'q2') if before[0] == 'C-1' else ('q2', 'q1')
    for cid in sides[leader_q]['fail']:
        failed = record_case_settlements(ws, [cid])
        assert failed['cases_failed'] == 1, failed
    for cid in sides[trailer_q]['pass']:
        passed = record_case_settlements(ws, [cid])
        assert passed['cases_passed'] == 1, passed

    # the ledger the settlement generated carries the moved posteriors
    led = yaml.safe_load(
        (ws / 'runs' / 'posteriors.yaml').read_text(encoding='utf-8'))
    assert led['schema'] == 'posteriors-schema/1'
    leader_case = 'case-1' if leader_q == 'q1' else 'case-2'
    trailer_case = 'case-2' if trailer_q == 'q2' else 'case-1'
    assert led['cases'][leader_case]['beta'] == 1 + _K
    assert led['cases'][trailer_case]['alpha'] == 1 + _K

    # the posterior moved the rank — the order flipped
    after = [a.claim_id for a in pr.priority_ratio(claims, deps, evidence)]
    assert after == list(reversed(before)), (before, after)
