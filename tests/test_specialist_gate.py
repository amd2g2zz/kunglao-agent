# -*- coding: utf-8 -*-
"""tests/test_specialist_gate.py — rollout-worker-topology (#1135): the
specialist claim-routing/agenttype gate retirement contract.

History: issue #310 made "specialist-first" a mechanical gate —
route_capability recommended a specialist agent from the `triggers:`
frontmatter of agents/*.md, and the dispatch battery's agenttype check
REJECTED a deviating dispatch without `agent-reasoning:`. The 2026-12-05
owner ruling retired that topology: kunglao-worker is the ONE analysis
executor (the five specialists are references/methods/ playbooks), the
router emits NO worker recommendation, and the agenttype battery entry is
retired end to end.

Contract pinned here:
  - the router emits no agent type for specialist-shaped claims/features
    (decompile / Go / packer / strings / verdict text — nothing routes)
  - the real agents/ specialist table is empty (role agents excluded)
  - a dispatch naming kunglao-worker for a specialist-shaped claim passes
    pre_check — a dispatch SHALL never be rejected for choosing
    kunglao-worker (the spec scenario)
  - the battery entry is GONE end to end: no `agenttype` registration in
    hooks/battery.yaml, no REJECT fix entry, no check face on the gates
    module (dormant-then-removed: routing retirement hollowed the check)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import yaml

_HERE = Path(__file__).parent
ROOT = _HERE.parent
sys.path.insert(0, str(ROOT / 'scripts'))

from worker_budget import pre_check  # noqa: E402

V2 = ('"action_type": "static_re", "context_recipe": "facts_snapshot", '
      '"verification_mode": "replay", "control": "orchestrator"')


# ---------- the retirement contract ---------------------------------------

def test_router_emits_no_worker_recommendation():
    """Specialist-shaped claims and features route to NOTHING: agent_type is
    None for every case that used to name a specialist."""
    import route_capability
    table = route_capability.load_specialist_table(ROOT / "agents")
    assert table == [], (
        f"the specialist table must be empty after the retirement, got "
        f"{[e['name'] for e in table]}")
    cases = [
        ({}, "decompile and disassemble the main function"),
        ({"language": "Go"}, "identify functions and their signatures"),
        ({}, "extract strings from the sample"),
        ({}, "定位页面 js 里 webhook 的签名参数生成逻辑"),
        ({}, "verify the Authenticode certificate chain"),
        ({}, "produce the final verdict"),
    ]
    for feats, claim_text in cases:
        rec, _rationale = route_capability.recommend_agent_type(
            feats, claim_text, table)
        assert rec is None, (
            f"claim={claim_text!r} features={feats!r} routed to {rec!r} — "
            f"the router must emit no worker recommendation")


def test_the_battery_entry_is_retired_end_to_end():
    """The agenttype check is out of the battery at every face: no yaml
    registration, no REJECT fix guidance, no check face left on the gates
    module (the gate was hollow once routing retired)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "battery_registry_retirement", ROOT / "hooks" / "battery_registry.py")
    br = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(br)
    entries, errors = br.load_registry()
    assert not errors, errors
    names = {e["name"] for e in entries}
    assert "agenttype" not in names, (
        "the agenttype battery entry must be retired from hooks/battery.yaml")

    import importlib.util as _ilu
    spec2 = _ilu.spec_from_file_location(
        "worker_budget_sinks_retirement", ROOT / "hooks" / "worker_budget_sinks.py")
    sinks = _ilu.module_from_spec(spec2)
    spec2.loader.exec_module(sinks)
    assert "agenttype" not in sinks.REJECT_FIXES, (
        "the retired check must not keep a REJECT fix entry")

    fingerprints = json.loads(
        (ROOT / "devkit" / "liveness_fingerprints.json").read_text("utf-8"))
    ids = {f["id"] for f in fingerprints["fingerprints"]}
    assert "battery-check-agenttype" not in ids, (
        "the retired check's liveness fingerprint must go with it")

    assert not hasattr(sinks, "check_agent_type"), (
        "the gates module must not keep the retired check face")


# ---------- pre_check e2e: the single worker is never agenttype-rejected --

def _paths(ws: Path) -> dict:
    return {
        'workspace': str(ws),
        'state': ws / 'analysis_state.txt',
        'register': ws / 'claim-register.yaml',
        'deps': ws / 'claim_deps.yaml',
        'task_spec': ws / 'task_spec.yaml',
    }


def _register(ws: Path, statement: str) -> Path:
    p = ws / 'claim-register.yaml'
    p.write_text(yaml.safe_dump(
        {'claims': [{'id': 'C-001', 'status': 'OPEN', 'statement': statement,
                     'promotion_attempts': 0,
                     'evidence_tier_attempted': 0}]},
        allow_unicode=True), encoding='utf-8')
    return p


def _healthy_ws(tmp_path: Path) -> Path:
    """A workspace every pre_check gate passes; the claim statement is
    specialist-shaped (issue #310's rejection case) and the dispatch names
    kunglao-worker."""
    from datetime import datetime, timedelta as _td, timezone as _tz
    ws = tmp_path
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    import event_loop
    event_loop.register_listener(ws, session='sg-t')
    now_dt = datetime.now(_tz.utc)
    now = now_dt.isoformat(timespec='seconds').replace('+00:00', 'Z')
    prev = (now_dt - _td(minutes=5)).isoformat(
        timespec='seconds').replace('+00:00', 'Z')
    (ws / 'runs' / '.heartbeat.json').write_text(
        json.dumps({'last_tick_ts': now, 'activity_ts': now,
                    'started_ts': prev, 'tick_history': [prev, now]}),
        encoding='utf-8')
    (ws / 'runs' / '.heartbeat.log').write_text(
        json.dumps({'ts': prev, 'actor': 'tick'}) + '\n'
        + json.dumps({'ts': now, 'actor': 'tick'}) + '\n', encoding='utf-8')
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal: strings\nsteps:\nfallback:\n', encoding='utf-8')
    (ws / 'analysis_state.txt').write_text(
        f'deadline_ts: {int(time.time()) + 3600}\n', encoding='utf-8')
    _register(ws, 'decompile and disassemble the main function')
    (ws / 'claim_deps.yaml').write_text('deps: {}\n', encoding='utf-8')
    (ws / 'task_spec.yaml').write_text(
        yaml.safe_dump({'constraints': {'vm_detonation': 'allowed'}}),
        encoding='utf-8')
    return ws


def _prompt() -> str:
    return ('{"kunglao_dispatch": {"version": 1, "claim": "C-001", '
            '"tier": 1, "tools": ["grep"], '
            '"method_family": "static-decompile", ' + V2 + '}},\n'
            'decompile and disassemble the main function\n'
            'facts-snapshot: 0 facts')


def _payload(agent: str, prompt: str, desc: str) -> dict:
    return {'tool_input': {'name': agent, 'description': desc, 'prompt': prompt}}


def test_pre_check_admits_the_single_worker_on_a_specialist_shaped_claim(
        tmp_path, capsys):
    """The #310 acceptance case, inverted by the topology retirement: a
    kunglao-worker dispatch for a ghidra-shaped claim (no agent-reasoning
    anywhere) passes — a dispatch SHALL never be rejected for choosing
    kunglao-worker."""
    ws = _healthy_ws(tmp_path)
    rc = pre_check(_payload('kunglao-worker', _prompt(), 'w-test dispatch'),
                   _paths(ws))
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    assert 'REJECT agenttype' not in captured.err


def test_pre_check_admits_the_single_worker_on_a_go_sample(tmp_path, capsys):
    """Feature-driven routing face, same contract: die.json language=Go on
    the workspace used to force go-symbols; kunglao-worker passes."""
    ws = _healthy_ws(tmp_path)
    (ws / 'runs' / 'feature-probe.json').write_text(
        json.dumps({'language': 'Go', 'machine': 'AMD64'}), encoding='utf-8')
    rc = pre_check(_payload('kunglao-worker', _prompt(), 'w-test dispatch'),
                   _paths(ws))
    captured = capsys.readouterr()
    assert rc == 0, captured.err
