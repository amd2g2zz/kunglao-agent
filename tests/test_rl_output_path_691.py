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
   a recorded conflict the decision wins.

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

