#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_sampled_binds_794.py — the sampler draw is recorded evidence.

Record-only sampling posture: the dispatch envelope's declaration is the
policy; the gate's own draw is evidence on the record, never a gate.

  - declared == sampled            -> pass (unchanged);
  - declared != sampled, SILENT    -> pass, and the deviation is recorded
    (family_override with the reason slot explicitly null + one
    ``sample_deviation`` event — the 17/17 production shape can never
    recur silently because the pair is on the row);
  - declared != sampled, reasoned  -> pass, and the ``agent-reasoning:``
    line rides the deviation record;
  - an undeclared dispatch adopts the gate's own draw as its
    declaration when the sampler has material; a cold sampler leaves
    the honest gap (no family fabricated);
  - the task contract stays a REJECT: a sampled dynamic-trace under a
    ``dynamic_re: forbidden`` task_spec still refuses (the constraint
    runs after the adoption);
  - the off-registry other(...) escape keeps the #432 quarantine face.

Synthetic fixtures throughout (public repo): the sampler view is
monkeypatched at the sink boundary — no private corpora.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import worker_budget_sinks as sinks

_SEED_SIG = "abcdabcdabcd"


def _min_paths(ws: Path) -> dict:
    ws.mkdir(parents=True, exist_ok=True)
    import event_loop
    event_loop.register_listener(ws, session='794-t')  # the gate face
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
           'method_family': family, "action_type": "static_re", "context_recipe": "facts_snapshot", "verification_mode": "replay", "control": "orchestrator"}
    prompt = json.dumps({'kunglao_dispatch': env}) + '\nfacts-snapshot: 1 facts'
    return f'{prompt}\n{extra}' if extra else prompt


def _undeclared_prompt(extra: str = '') -> str:
    """The envelope declares no method_family — the undeclared face."""
    env = {'version': 1, 'claim': 'C-001', 'tier': 1,
           'tools': ['grep'], 'agent': 'w-test', "action_type": "static_re", "context_recipe": "facts_snapshot", "verification_mode": "replay", "control": "orchestrator"}
    prompt = json.dumps({'kunglao_dispatch': env}) + '\nfacts-snapshot: 1 facts'
    return f'{prompt}\n{extra}' if extra else prompt


def _seed_history(ws: Path, family: str, n: int = 3) -> None:
    from rlvr import q_cells
    for i in range(n):
        q_cells.append_observation(ws, _SEED_SIG, family, None,
                                   source='dispatch', claim=f'seed-{i}')


def _usage_rows(ws: Path, claim: str = "C-001") -> list[dict]:
    """The gated claim"s dispatch observation rows (#804 usage merge:
    the former usage-log read — the dispatch row IS the record)."""
    from rlvr import q_cells
    return [r for r in q_cells.JSONLQStore(ws).observations()
            if r.get("source") == "dispatch"
            and r.get("claim") == claim]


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


def _detail(row: dict) -> dict:
    det = row.get('detail')
    if isinstance(det, str):
        return json.loads(det)
    return det or {}


# ---------- 1. the 17/17 shape: silent deviation passes, recorded --------





# ---------- 2. the coherent recorded deviation passes --------------------



# ---------- 3. the undeclared face: adopt the draw, or the honest gap ----

def test_undeclared_with_cold_sampler_passes_without_a_fabricated_family(
        tmp_path, capsys):
    """No declaration + no sampler material -> the honest gap: the
    dispatch passes, no family is fabricated anywhere (no observation
    row, no method_family on the lifecycle record, no deviation)."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_undeclared_prompt()), _min_paths(ws))
    assert rc == 0, capsys.readouterr().err
    assert _usage_rows(ws) == []
    dispatches = _events(ws, 'dispatch')
    assert len(dispatches) == 1
    assert 'method_family=' not in (dispatches[0].get('detail') or '')
    assert _events(ws, 'sample_deviation') == []
    assert not (ws / 'runs' / 'method-family-quarantine.jsonl').exists()




# ---------- 4. the kept boundary: the task contract still refuses --------



# ---------- 5. the unchanged faces ---------------------------------------

def test_matched_declaration_still_passes(tmp_path, capsys):
    ws = tmp_path / 'ws'
    _seed_history(ws, 'static-decompile')
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('static-decompile')), _min_paths(ws))
    assert rc == 0, capsys.readouterr().err
    assert _events(ws, 'sample_deviation') == []


def test_cold_sampler_still_fails_open(tmp_path, capsys):
    """No prior material -> the honest all-None gap -> no deviation, no
    reject: cold-start dispatches are not the record contract's business."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('dynamic-trace')), _min_paths(ws))
    assert rc == 0, capsys.readouterr().err


def test_other_escape_keeps_the_quarantine_face(tmp_path, capsys):
    """The #432 off-registry escape is a triage face, not a bind-contract
    declaration — it keeps passing (and quarantining) even when sampler
    material exists."""
    ws = tmp_path / 'ws'
    _seed_history(ws, 'static-decompile')
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt('other(neat uncode trick)')),
        _min_paths(ws))
    assert rc == 0, capsys.readouterr().err
    q = ws / 'runs' / 'method-family-quarantine.jsonl'
    assert q.is_file() and 'neat uncode trick' in q.read_text(
        encoding='utf-8')








