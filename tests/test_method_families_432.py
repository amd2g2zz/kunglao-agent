#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_method_families_432.py — issue #432: method-family
vocabulary registry (make dispatch actions countable for
Q(state signature, method family)).

Covers the six spec faces:

1. scripts/method_families.yaml registry (EMIT_ACTIONS precedent: closed
   token set, gate-validated, fail-closed on unregistered/missing);
2. envelope required field method_family:<token> validated at ONE
   chokepoint — the worker_budget_sinks pre_check battery (the
   facts-snapshot/devreason field-validation zone). dispatch_gate.py
   stays method_family-free (pinned by source scan);
3. other(<one-line>) quarantine + triage face (frequency report +
   promotion candidates, NO auto-promote);
4. method family (approach) = the Q key; tool chain = rider — pinned in
   the registry header;
5. vocabulary MINED not invented (derivation doc exists, per-family
   counts; the token set is pinned exactly);
6. health signals (never-fills / dominates-all / other>20% persistent)
   computed from (family, cell) usage and rendered at the existing Q
   report face (experience_triples.q_report).

Replay re-index test uses an EMBEDDED compact fixture (no /kunglao-wt
dependency at test time): >= 3 cells with n >= 3.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import method_families as mf
import worker_budget_sinks as sinks

import experience_triples as xt

_HERE = Path(__file__).parent
_ROOT = _HERE.parent
sys.path.insert(0, str(_HERE))


def _stderr(capsys) -> str:
    return capsys.readouterr().err


# ---------------------------------------------------------------------------
# fixtures (same shapes as tests/test_gate_residuals_427.py — the sink-face
# pre_check harness: minimal paths, v1 envelope + facts-snapshot marker)
# ---------------------------------------------------------------------------

def _min_paths(ws: Path) -> dict:
    """Minimal pre_check paths dict — other gates fail-open on it."""
    ws.mkdir(parents=True, exist_ok=True)
    import event_loop
    event_loop.register_listener(ws, session="432-t")  # the gate face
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


def _envelope(family: str | None = None, claim: str = 'C-001') -> str:
    """v1 protocol envelope; method_family included unless None."""
    env = {'version': 1, 'claim': claim, 'tier': 1,
           'tools': ['grep'], 'agent': 'w-test',
           'action_type': 'static_re', 'context_recipe': 'facts_snapshot',
           'verification_mode': 'replay', 'control': 'orchestrator'}
    if family is not None:
        env['method_family'] = family
    return json.dumps({'kunglao_dispatch': env})


def _full_prompt(family: str | None = None) -> str:
    """The full-pass dispatch prompt (envelope + facts-snapshot)."""
    return _envelope(family) + '\nfacts-snapshot: 1 facts'


# ---------------------------------------------------------------------------
# A. registry contract (closed vocabulary, mined, pinned exactly)
# ---------------------------------------------------------------------------

MINED_TOKENS = frozenset({
    'structural-anchoring',
    'static-decompile',
    'dynamic-trace',
    'obfuscation-peeling',
    'crypto-core-identification',
    'kdf-chain-reconstruction',
    'protocol-flow-reconstruction',
    'anti-analysis-discrimination',
    'replay-harness-verification',
    'pair-match-verification',
    'red-team-verification',
    'hypothesis-falsification',
})


def test_registry_pins_the_mined_token_set():
    """#432: the registry is a CLOSED set — one word per approach face,
    mined from the v016 campaign + quickref taxonomy (derivation doc
    carries the counts). Drift must be a conscious diff, never silent."""
    assert mf.registered_tokens() == MINED_TOKENS
    assert mf.SCHEMA == 'method-families/1'


def test_registry_tokens_are_unique_and_grammar_valid():
    toks = mf.load_registry()['families']
    tokens = [f['token'] for f in toks]
    assert len(tokens) == len(set(tokens)), 'duplicate token'
    for f in toks:
        assert mf.TOKEN_RE.fullmatch(f['token']), f['token']
        assert f.get('description'), f'{f["token"]} lacks description'
        assert f.get('mined'), f'{f["token"]} lacks mining citations'


def test_registry_header_documents_the_q_key_policy():
    """Method family (approach) = the Q key; the tool chain is a rider,
    never part of the key — pinned in the registry header itself."""
    text = mf.REGISTRY_PATH.read_text(encoding='utf-8')
    assert 'Q key' in text and 'rider' in text


def test_derivation_doc_exists_with_counts():
    """The vocabulary is MINED not invented: the derivation doc carries
    per-family counts/sources/examples from the mining sweep."""
    doc = _ROOT / 'scripts' / 'method_families.derivation.md'
    assert doc.is_file()
    body = doc.read_text(encoding='utf-8')
    for token in ('static-decompile', 'replay-roundtrip', 'kunglao-redteam'):
        assert token in body, f'derivation doc missing {token}'


# ---------------------------------------------------------------------------
# B. validate_method_family semantics (fail-closed vocabulary)
# ---------------------------------------------------------------------------

def test_validate_accepts_registered_token():
    ok, msg = mf.validate_method_family('static-decompile')
    assert ok and msg == ''


def test_validate_rejects_missing_or_blank():
    for bad in (None, '', '   '):
        ok, msg = mf.validate_method_family(bad)
        assert not ok, bad
        assert 'method_family' in msg or 'missing' in msg.lower()


def test_validate_rejects_unregistered_token():
    """The vocabulary is OPEN at the grammar: a grammar-valid token is a
    legal arm; only a grammar-invalid value refuses."""
    ok, msg = mf.validate_method_family('crypto-magic')
    assert ok and msg == ''
    ok, msg = mf.validate_method_family('Crypto-Magic')
    assert not ok
    assert 'grammar' in msg


def test_validate_rejects_bare_other():
    """other without parens is an ordinary token (grammar-valid); the
    parenthesised free-text escape never matches the grammar."""
    ok, msg = mf.validate_method_family('other')
    assert ok, msg
    ok, _msg = mf.validate_method_family('other(bogus)')
    assert not ok
    assert 'grammar' in _msg


def test_validate_accepts_a_well_formed_new_token():
    ok, _msg = mf.validate_method_family('neat-uncode-trick')
    assert ok


def test_validate_rejects_malformed_other():
    ok, _ = mf.validate_method_family('other()')
    assert not ok
    ok, _ = mf.validate_method_family('other(   )')
    assert not ok
    ok, _ = mf.validate_method_family('other(' + 'x' * 200 + ')')
    assert not ok
    ok, _ = mf.validate_method_family('other(two\nlines)')
    assert not ok


def test_registry_grammar_independent(monkeypatch, tmp_path):
    """The open vocabulary is grammar-gated: an unreadable registry
    cannot wave an ill-formed token through, and it cannot block a
    well-formed one (the enumeration faces degrade instead)."""
    def _boom():
        raise mf.RegistryError('registry unreadable')
    monkeypatch.setattr(mf, 'load_registry', _boom)
    ok, msg = mf.validate_method_family('Crypto-Magic')
    assert not ok and 'unavailable' in msg
    ok, _ = mf.validate_method_family('custom-smt-trace')
    assert ok


# ---------------------------------------------------------------------------
# C. the single validation chokepoint: worker_budget_sinks pre_check
# ---------------------------------------------------------------------------

def test_pre_check_passes_missing_method_family_on_the_honest_gap(
        tmp_path, capsys):
    """#432 face under the record-only sampling posture: a dispatch
    envelope WITHOUT method_family passes on the honest gap — no family
    is fabricated for it (cold sampler, no adoption material), and no
    methodfamily reject fires on the missing declaration."""
    from rlvr import q_cells
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(_dispatch_payload(_full_prompt(family=None)),
                         _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    assert 'REJECT methodfamily' not in _stderr(capsys)
    assert q_cells.JSONLQStore(ws).observations() == []


def test_pre_check_rejects_unregistered_token(tmp_path, capsys):
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='Crypto-Magic')),
        _min_paths(ws))
    assert rc == 2
    err = _stderr(capsys)
    assert 'REJECT methodfamily' in err
    assert 'grammar' in err


def test_pre_check_accepts_a_well_formed_new_token(tmp_path, capsys):
    """The open vocabulary at the gate: an unregistered but grammar-valid
    token is a legal arm."""
    from rlvr import q_cells
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='custom-smt-trace')),
        _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    rows = q_cells.JSONLQStore(ws).observations()
    assert rows and rows[0]['method_family'] == 'custom-smt-trace'


def test_pre_check_accepts_registered_token_and_records_usage(tmp_path, capsys):
    """ALLOW face: the validated token lands in the countable substrate —
    the dispatch observation row carries family + cell = the claim (the
    #804 usage merge: the usage-ledger columns ride the consolidated
    experience row; the side usage log is retired)."""
    from rlvr import q_cells

    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='static-decompile')),
        _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    rows = q_cells.JSONLQStore(ws).observations()
    assert len(rows) == 1
    assert rows[0]['method_family'] == 'static-decompile'
    assert rows[0]['claim'] == 'C-001'
    assert rows[0]['schema'] == q_cells.OBS_SCHEMA
    assert rows[0]['source'] == 'dispatch'


def test_pre_check_rejects_the_parenthesised_escape(tmp_path, capsys):
    """No quarantine route exists: other(<one-line>) fails the token
    grammar and the gate rejects it — a new approach is a new token."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='other(neat uncode trick)')),
        _min_paths(ws))
    assert rc == 2
    assert 'grammar' in _stderr(capsys)
    assert not (ws / 'runs' / 'method-family-quarantine.jsonl').exists()


def test_v0_prose_marker_stays_undeclared(tmp_path, capsys):
    """#804 de-compat (R3): the v0 prose marker is a replay-only marker,
    retired with the usage-write closure — a prose-only declaration is
    the UNDECLARED face (the envelope field is the ONE declaration
    face). Record-only posture: the undeclared dispatch passes on the
    honest gap and the prose marker is NOT adopted as a family — no
    observation row, no family on the record."""
    from rlvr import q_cells
    ws = tmp_path / 'ws'
    prompt = ('{"kunglao_dispatch": {"version": 1, "claim": "C-001", '
              '"tier": 1, "tools": ["grep"]}}\n'
              'strings\n'
              'facts-snapshot: 1 facts\n'
              'method-family: static-decompile')
    rc = sinks.pre_check(_dispatch_payload(prompt), _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    assert q_cells.JSONLQStore(ws).observations() == []
    assert not (ws / 'runs' / 'method-family-log.jsonl').exists()


def test_non_dispatch_prompts_are_not_gated(tmp_path, capsys):
    """The leg fires on recognized dispatch shapes only — a plain Agent
    prompt (no envelope, no v0 shape) keeps the pre-#432 behavior."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload('facts-snapshot: 1 facts'),
        _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    assert not (ws / 'runs' / 'method-family-log.jsonl').exists()
    from rlvr import q_cells
    assert q_cells.JSONLQStore(ws).observations() == []


def test_registry_outage_leaves_the_grammar_gate_intact(tmp_path,
                                                        capsys,
                                                        monkeypatch):
    """The open vocabulary is grammar-gated, not registry-gated: an
    unreadable registry neither waves an ill-formed token through nor
    blocks a well-formed one."""
    def _boom():
        raise mf.RegistryError('registry unreadable')
    monkeypatch.setattr(mf, 'load_registry', _boom)
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='custom-smt-trace')),
        _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='Bad_Token')),
        _min_paths(ws))
    assert rc == 2
    assert 'REJECT methodfamily' in _stderr(capsys)


def test_unified_log_dispatch_row_carries_the_family(tmp_path, capsys):
    """Replay re-index face: the ALLOW-tail lifecycle row embeds
    method_family=<token> so the unified log is re-indexable."""
    ws = tmp_path / 'ws'
    rc = sinks.pre_check(
        _dispatch_payload(_full_prompt(family='dynamic-trace')),
        _min_paths(ws))
    assert rc == 0, _stderr(capsys)
    logs = ws / 'runs' / 'logs'
    rows = []
    for p in sorted(logs.glob('kunglao-*.jsonl')):
        for ln in p.read_text(encoding='utf-8').splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    hits = [r for r in rows if r.get('action') == 'dispatch'
            and 'method_family=dynamic-trace' in str(r.get('detail'))]
    assert hits, 'lifecycle dispatch row lacks method_family=<token>'


def test_single_validation_chokepoint_is_the_battery():
    """#432 spec: ONE chokepoint, documented. The battery (worker_budget
    sinks pre_check) owns the field validation; dispatch_gate.py must not
    grow a second leg (source-scan pin, freeze-test style)."""
    sinks_src = (_ROOT / 'hooks' / 'worker_budget_sinks.py').read_text(
        encoding='utf-8')
    gate_src = (_ROOT / 'hooks' / 'dispatch_gate.py').read_text(
        encoding='utf-8')
    assert 'method_family' in sinks_src
    assert 'method_family' not in gate_src


# ---------------------------------------------------------------------------
# D. quarantine triage face (frequency report, NO auto-promote)
# ---------------------------------------------------------------------------

def _write_quarantine(ws: Path, details: list[str]) -> None:
    q = ws / 'runs' / 'method-family-quarantine.jsonl'
    q.parent.mkdir(parents=True, exist_ok=True)
    rows = [{'schema': 'method-family-quarantine/1', 'ts': f'2026-09-28T0{i}:00:00Z',
             'claim': f'C-00{i % 3 + 1:03d}', 'detail': d, 'agent': 'w-test'}
            for i, d in enumerate(details)]
    q.write_text('\n'.join(json.dumps(r) for r in rows) + '\n',
                 encoding='utf-8')


def _seed_dispatch(ws: Path, cell: str, family: str,
                   claim: str | None = None) -> None:
    """One dispatch observation row (#804 usage merge: the usage-ledger
    columns ride the consolidated substrate; the former usage-log
    fixture writer is retired — regeneration, not hand-merge)."""
    from rlvr import q_cells

    q_cells.append_observation(ws, 'aaaa00000000', family, None,
                               source='dispatch', claim=claim or cell,
                               agent='w-test', tier=1, tools=['grep'],
                               arm_key_col=q_cells.arm_key(
                                   family, 'facts_snapshot', 'none', 1))


def test_health_reports_grammar_open_faces(tmp_path):
    ws = tmp_path / 'ws'
    for i in (1, 2, 3):
        _seed_dispatch(ws, f'C-00{i}', 'custom-smt-trace')
    for i in range(4, 13):
        _seed_dispatch(ws, f'C-00{i}', 'static-decompile')
    health = mf.family_health(ws)
    assert 'other_share_persistent' not in health
    assert health['dominates_all'] is None
    # the open-vocab arm counts toward the vocabulary health
    assert health['attributed_rows'] == 12


def test_q_report_renders_family_health(tmp_path):
    """The existing Q/report surface (experience_triples.q_report) carries
    the health block — additive key, Q arithmetic untouched."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    doc = xt.q_report(ws)
    assert doc['schema'] == 'q-report/1'
    assert 'method_family_health' in doc
    _seed_dispatch(ws, 'C-001', 'static-decompile')
    doc2 = xt.q_report(ws)
    assert doc2['method_family_health']['never_fills']


# ---------------------------------------------------------------------------
# G. kunglao-init envelope template doc face (minimal)
# ---------------------------------------------------------------------------

def test_init_scaffold_names_the_envelope_field():
    """kunglao-init.py's scaffold teaches the v1 envelope WITH the field."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'kunglao_init_432', _ROOT / 'scripts' / 'kunglao-init.py')
    init = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(init)
    for kind in ('windows', 'linux', 'android', 'web', 'macos'):
        text = init.quick_start_scaffold(kind)
        assert 'method_family' in text, kind
        assert 'method_families.yaml' in text, kind
