# -*- coding: utf-8 -*-
"""Tests for hooks/worker_budget.py — Pre+Post ToolUse on Agent (DESIGN §11).

Hook enforces 5 dispatch gates + worker accounting:
  (a) <=3 concurrent workers
  (b) target claim promotion_attempts < 3
  (c) intended_tools subset of task_spec.constraints (vm)
  (d) now < deadline_ts (time budget)
  (e) tier gate (§8.5): tier=N needs all open claims at evidence_tier_attempted >= N-1

TDD RED phase. Functions take explicit paths so tests can use tmp_path.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))
from worker_budget import (  # noqa: E402
    parse_dispatch,
    tool_to_constraint,
    read_active_workers,
    register_worker,
    remove_worker,
    read_claim,
    check_workers_lt_3,
    check_promotion_attempts,
    check_tools_allowed,
    check_host_forbidden_tools,
    HOST_FORBIDDEN_TOOLS,
    check_deadline,
    check_tier_gate,
    scan_actual_tools,
    check_worker_plan,
    check_tool_first,
    pre_check,
    REJECT_FIXES,
)

import yaml


# ---------- helpers ----------

def _write_state(path: Path, workers=None, deadline=None):
    """Write an analysis_state.txt with optional active_workers segment + deadline."""
    lines = ['[current_task]', 'sample=488d2dd8', '[/current_task]', '']
    if deadline is not None:
        lines.append(f'deadline_ts: {deadline}')
        lines.append('')
    if workers:
        lines.append('[active_workers]')
        for w in workers:
            tools = ','.join(w.get('tools', []))
            lines.append(
                f"worker_id={w['worker_id']} | claim_id={w['claim_id']} | "
                f"dispatched_at={w.get('dispatched_at', 0)} | tier={w.get('tier', 1)} | "
                f"tools={tools}"
            )
        lines.append('[/active_workers]')
    path.write_text('\n'.join(lines), encoding='utf-8')


def _write_register(path: Path, claims):
    """Write claim-register.yaml with given claim list."""
    path.write_text(yaml.safe_dump({'claims': claims}, allow_unicode=True), encoding='utf-8')


def _write_task_spec(path: Path, constraints):
    """Write task_spec.yaml with given constraints."""
    path.write_text(yaml.safe_dump({'constraints': constraints}, allow_unicode=True), encoding='utf-8')


def _write_status(ws: Path, name: str, last_status: str, prior=None):
    """Write runs/worker-status-<name>.md whose LAST status: line is last_status.

    Issue #37: the gate counts workers from these files (single source of truth),
    mirroring convergence_check._scan_workers. `prior` is a list of earlier
    status strings to exercise the last-line-decides rule (worktree snapshots carry
    historical files). Creates ws/runs/ if needed.
    """
    runs = ws / 'runs'
    runs.mkdir(parents=True, exist_ok=True)
    lines = [f"# worker-status-{name}", ""]
    ts = 0
    if prior:
        for st in prior:
            lines.append(f"[2026-08-11T12:00:{ts:02d}Z] step | status: {st}")
            ts += 1
    lines.append(f"[2026-08-11T12:00:{ts:02d}Z] step | status: {last_status}")
    (runs / f"worker-status-{name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------- parse_dispatch ----------

def test_parse_dispatch_full():
    desc = ('{"kunglao_dispatch": {"version": 1, "claim": "C-007", '
            '"tier": 2, "tools": ["vmr-shell", "mcp__ghidra__*"]}} '
            'promotion')
    tier, tools, cid = parse_dispatch(desc)
    assert tier == 2
    assert tools == ['vmr-shell', 'mcp__ghidra__*']
    assert cid == 'C-007'


def test_parse_dispatch_t1():
    tier, tools, cid = parse_dispatch(
        '{"kunglao_dispatch": {"version": 1, "claim": "C-001", '
        '"tier": 1, "tools": ["grep", "xxd"]}} strings')
    assert tier == 1 and tools == ['grep', 'xxd'] and cid == 'C-001'


def test_parse_dispatch_no_claim():
    """The local bare-prefix edge (claim-LESS, init-worker class):
    tier+tools extract, cid stays None. The claim FORM of the same prefix
    is retired v0 and must parse to absent (next pin)."""
    tier, tools, cid = parse_dispatch('[T1 tools=grep] general triage')
    assert tier == 1 and tools == ['grep'] and cid is None


def test_parse_dispatch_v0_claim_form_rejected():
    """v0 retirement completed (compat-rot sweep 2026-09-29): the claim
    form of the legacy prefix parses to absent — it must not leak through
    the claim-LESS bare-prefix edge."""
    tier, tools, cid = parse_dispatch('[T2 tools=vmr-shell] claim C-007 x')
    assert (tier, tools, cid) == (0, [], None)


def test_parse_dispatch_malformed():
    tier, tools, cid = parse_dispatch('just a plain description')
    assert tier == 0 and tools == [] and cid is None


# ---------- tool_to_constraint ----------

def test_tool_to_constraint_vm():
    assert tool_to_constraint('vmr-shell') == 'vm_detonation'
    assert tool_to_constraint('rev-frida') == 'vm_detonation'


def test_tool_to_constraint_cti_removed():
    # VT tools no longer map to any constraint (B4-5: CTI/OSINT out of scope).
    assert tool_to_constraint('mcp__virustotal__get_file_report') is None
    assert tool_to_constraint('mcp__virustotal__search_vt') is None


def test_tool_to_constraint_no_constraint():
    assert tool_to_constraint('mcp__ghidra__connect_instance') is None
    assert tool_to_constraint('grep') is None


# ---------- active_workers IO ----------

def test_read_active_workers_empty(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p)
    assert read_active_workers(p) == []


def test_read_active_workers_entries(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p, workers=[{'worker_id': 'w1', 'claim_id': 'C-001', 'tier': 1, 'tools': ['grep']}])
    aw = read_active_workers(p)
    assert len(aw) == 1
    assert aw[0]['worker_id'] == 'w1'
    assert aw[0]['claim_id'] == 'C-001'
    assert aw[0]['tier'] == 1


def test_register_then_read(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p)
    register_worker(p, {'worker_id': 'w1', 'claim_id': 'C-001', 'dispatched_at': 123, 'tier': 1, 'tools': ['grep']})
    aw = read_active_workers(p)
    assert len(aw) == 1 and aw[0]['worker_id'] == 'w1'


def test_remove_worker(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p, workers=[
        {'worker_id': 'w1', 'claim_id': 'C-001', 'tier': 1, 'tools': []},
        {'worker_id': 'w2', 'claim_id': 'C-002', 'tier': 1, 'tools': []},
    ])
    removed = remove_worker(p, 'w1')
    assert removed is not None and removed['worker_id'] == 'w1'
    aw = read_active_workers(p)
    assert len(aw) == 1 and aw[0]['worker_id'] == 'w2'


def test_remove_worker_missing(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p)
    assert remove_worker(p, 'nonexistent') is None


# ---------- read_claim ----------

def test_read_claim_found(tmp_path):
    p = tmp_path / 'claim-register.yaml'
    _write_register(p, [
        {'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 0, 'status': 'OPEN'},
        {'id': 'C-002', 'promotion_attempts': 2, 'evidence_tier_attempted': 1, 'status': 'OPEN'},
    ])
    c = read_claim(p, 'C-002')
    assert c['promotion_attempts'] == 2 and c['evidence_tier_attempted'] == 1


def test_read_claim_missing(tmp_path):
    p = tmp_path / 'claim-register.yaml'
    _write_register(p, [{'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 0, 'status': 'OPEN'}])
    assert read_claim(p, 'C-999') is None


# ---------- checks ----------

def test_check_workers_lt_3_ok(tmp_path):
    """#37: gate counts status files (single source of truth), not the state cache."""
    ws = tmp_path / 'ws'
    _write_status(ws, 'w1', 'in-progress')
    _write_status(ws, 'w2', 'in-progress')
    ok, msg = check_workers_lt_3({'workspace': str(ws)})
    assert ok, msg


def test_check_workers_lt_3_reject(tmp_path):
    """#37: 3 in-progress status files fill the cap regardless of the state cache."""
    ws = tmp_path / 'ws'
    for i in range(1, 4):
        _write_status(ws, f'w{i}', 'in-progress')
    ok, msg = check_workers_lt_3({'workspace': str(ws)})
    assert not ok and '3' in msg


def test_check_workers_lt_3_empty_state_cache(tmp_path):
    """#37: an empty [active_workers] cache must NOT fool the gate into over-allowing."""
    ws = tmp_path / 'ws'
    _write_status(ws, 'w1', 'in-progress')
    _write_state(ws / 'analysis_state.txt')  # no active_workers segment
    ok, msg = check_workers_lt_3({'workspace': str(ws)})
    assert ok  # 1 active via status file, < 3


def test_check_workers_lt_3_ignores_done(tmp_path):
    """#37: a status file whose last line is done does NOT occupy a slot."""
    ws = tmp_path / 'ws'
    _write_status(ws, 'w1', 'in-progress')
    _write_status(ws, 'w2', 'done')
    ok, msg = check_workers_lt_3({'workspace': str(ws)})
    assert ok


def test_check_workers_lt_3_last_status_line_decides(tmp_path):
    """#37: a file whose LAST status line is done is not active, even if an earlier
    line said in-progress (worktree snapshots carry historical files)."""
    ws = tmp_path / 'ws'
    _write_status(ws, 'w1', 'done', prior=['in-progress'])
    ok, msg = check_workers_lt_3({'workspace': str(ws)})
    assert ok  # last line done -> not counted -> 0 active


def test_check_workers_lt_3_missing_workspace_fails_open():
    """#37: no workspace key -> FAIL_OPEN (allow) — scan failure never blocks dispatch."""
    ok, msg = check_workers_lt_3({})
    assert ok and msg == ''


def test_check_promotion_attempts_ok(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [{'id': 'C-001', 'promotion_attempts': 2, 'evidence_tier_attempted': 0, 'status': 'OPEN'}])
    ok, _ = check_promotion_attempts(reg, 'C-001')
    assert ok


def test_check_promotion_attempts_reject(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [{'id': 'C-001', 'promotion_attempts': 3, 'evidence_tier_attempted': 0, 'status': 'OPEN'}])
    ok, msg = check_promotion_attempts(reg, 'C-001')
    assert not ok


def test_check_tools_allowed_ok(tmp_path):
    ts = tmp_path / 'task_spec.yaml'
    _write_task_spec(ts, {'vm_detonation': 'allowed'})
    ok, _ = check_tools_allowed(['mcp__ghidra__*', 'grep'], ts)
    assert ok


def test_check_tools_allowed_vm_forbidden(tmp_path):
    ts = tmp_path / 'task_spec.yaml'
    _write_task_spec(ts, {'vm_detonation': 'forbidden'})
    ok, msg = check_tools_allowed(['vmr-shell'], ts)
    assert not ok and 'vm' in msg.lower()


def test_check_deadline_ok(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p, deadline=int(time.time()) + 3600)
    ok, _ = check_deadline(p)
    assert ok


def test_check_deadline_expired(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p, deadline=int(time.time()) - 10)
    ok, msg = check_deadline(p)
    assert not ok


def test_check_deadline_none_ok(tmp_path):
    p = tmp_path / 'analysis_state.txt'
    _write_state(p)
    ok, _ = check_deadline(p)
    assert ok


# ---------- tier gate ----------

def test_check_tier_gate_t2_ok(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [
        {'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 1, 'status': 'OPEN'},
        {'id': 'C-002', 'promotion_attempts': 0, 'evidence_tier_attempted': 2, 'status': 'OPEN'},
    ])
    ok, _ = check_tier_gate(reg, 2)
    assert ok


def test_check_tier_gate_t2_reject(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [
        {'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 1, 'status': 'OPEN'},
        {'id': 'C-002', 'promotion_attempts': 0, 'evidence_tier_attempted': 0, 'status': 'OPEN'},
    ])
    ok, msg = check_tier_gate(reg, 2)
    assert not ok


def test_check_tier_gate_t1_always_ok(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [{'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 0, 'status': 'OPEN'}])
    ok, _ = check_tier_gate(reg, 1)
    assert ok


def test_check_tier_gate_ignores_terminal_claims(tmp_path):
    reg = tmp_path / 'claim-register.yaml'
    _write_register(reg, [
        {'id': 'C-001', 'promotion_attempts': 0, 'evidence_tier_attempted': 0, 'status': 'PROVEN'},
        {'id': 'C-002', 'promotion_attempts': 0, 'evidence_tier_attempted': 1, 'status': 'OPEN'},
    ])
    ok, _ = check_tier_gate(reg, 2)
    assert ok


# ---------- plan-to-execute gate (issue #239) ----------

def _min_paths(ws: Path) -> dict:
    """Minimal pre_check paths dict for a tmp workspace — all other gates
    fail-open on it (one OPEN seed claim / no state / no task_spec / 0
    active).

    The seed claim is what makes the approval point's dispatch
    transaction commit for real: the store's failure path now rolls the
    anchor and stash back, so a workspace with no claim would leave the
    plan-provenance gate nothing to cite.
    """
    ws.mkdir(parents=True, exist_ok=True)
    from _factories import write_claims_register
    write_claims_register(ws, [{"id": "C-001", "status": "OPEN",
                                "dispatch_count": 0}])
    import event_loop
    event_loop.register_listener(ws, session='min-t')  # armed for the gate
    return {
        'workspace': str(ws),
        'state': ws / 'analysis_state.txt',
        'register': ws / 'claim-register.yaml',
        'deps': ws / 'claim_deps.yaml',
        'task_spec': ws / 'task_spec.yaml',
    }


def _dispatch_payload(prompt: str, description: str = '') -> dict:
    return {
        'tool_input': {
            'name': 'w-test',
            'description': description,
            'prompt': prompt,
        },
    }


def test_check_worker_plan_first_dispatch_passes_without_plan(tmp_path):
    """Issue 239 v2 (owner ruling): a FIRST dispatch of a fresh claim — no plan
    file, no plan reference — PASSES. Dispatch carries intent, not a plan;
    planning is the worker's first act of execution (golden rule #3)."""
    ws = tmp_path / 'ws'
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert ok, msg
    assert 'first dispatch' in msg.lower()


def _seed_prior_dispatch(ws, ts='2026-09-10T01:00:00Z'):
    """One prior EXECUTED dispatch for C-001: anchor + step evidence."""
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    (ws / 'runs' / '.dispatch-anchor-C001.jsonl').write_text(
        json.dumps({'ts': ts, 'claim': 'C-001'}) + '\n', encoding='utf-8')
    from _factories import seed_execution_evidence
    seed_execution_evidence(ws, 'C-001')


def test_check_worker_plan_redispatch_without_plan_rejects(tmp_path):
    """Issue 239 v2: a RE-dispatch (prior approved dispatch) with no plan on disk
    and no plan reference is still REJECTED — plan-first gates the worker's
    execution loop (re-dispatch beyond the planning round)."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert not ok and 'plan' in msg.lower()
    assert 're-dispatch' in msg.lower()


def test_check_worker_plan_exists_accepts(tmp_path):
    """Issue 239 v2: a plan file on disk does not affect a FIRST dispatch (the
    gate no longer inspects plans at dispatch time for the planning round)."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal: decode strings\npreflight:\nsteps:\nfallback:\n', encoding='utf-8')
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert ok, msg


def test_check_worker_plan_empty_steps_rejects(tmp_path):
    """Issue 294 (updated for the issue 239 v2 contract): on a RE-dispatch, an empty-shell plan (every
    field label bare, no content) does NOT satisfy the gate — existence
    without content is the Swiss-army-test gap."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal:\npreflight:\nsteps:\nfallback:\n', encoding='utf-8')
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert not ok
    assert 'empty-shell' in msg.lower()


def test_check_worker_plan_partial_content_accepts(tmp_path):
    """#294: ONE filled field (goal has real text) is a real plan, not a
    shell — only an ALL-bare plan is rejected."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal: decode the xor-add layer\npreflight:\nsteps:\nfallback:\n',
        encoding='utf-8')
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert ok, msg


def test_check_worker_plan_bom_template_rejects(tmp_path):
    """Issue 294 H1 (updated for the issue 239 v2 contract): on a RE-dispatch, a UTF-8 BOM before
    `goal:` (PowerShell/Notepad utf8 output) must NOT turn an empty-shell
    template into 'content' — the byte-level bypass is closed by the
    utf-8-sig read + explicit lstrip."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    (ws / 'runs' / 'plan-C001-strings.md').write_bytes(
        '﻿goal:\npreflight:\nsteps:\nfallback:\n'.encode('utf-8'))
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert not ok
    assert 'empty-shell' in msg.lower()


def test_check_worker_plan_unreadable_fails_closed(tmp_path):
    """Issue 294 (updated for the issue 239 v2 contract), then re-pinned by
    #427 (declared semantic change per the #406 ruling — gate error =
    reject with recorded reason; this is the old fail-open pin UPDATED, not
    silently weakened): on a RE-dispatch, an unreadable plan (a directory
    shadowing the plan name) is a gate ERROR — REJECT with the OSError
    cause, because the worker cannot demonstrate its execution basis."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    (ws / 'runs' / 'plan-C001.md').mkdir()  # directory, not a file
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert not ok, msg
    assert 'unreadable' in msg
    assert 'IsADirectoryError' in msg  # the OSError cause is surfaced


def test_check_worker_plan_exact_name_accepts(tmp_path):
    """#239: plan-C001.md / plan-c001.md (claim only, no task suffix) also
    satisfies the gate — the real-world orchestrator plans are plan-c005.md."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-c001.md').write_text('goal: x\n', encoding='utf-8')
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001')
    assert ok, msg


def test_check_worker_plan_prompt_path_accepts(tmp_path):
    """Issue 239 v2: the in-prompt plan path is the RE-DISPATCH continuity leg —
    with a prior approved dispatch it passes even before the file exists."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    prompt = 'facts-snapshot: 1 facts; write runs/plan-C001-strings.md per golden rule #3'
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001', prompt)
    assert ok, msg


def test_check_worker_plan_prompt_wrong_claim_rejects(tmp_path):
    """Issue 239: a plan path for a DIFFERENT claim does not relax the re-dispatch."""
    ws = tmp_path / 'ws'
    _seed_prior_dispatch(ws)
    prompt = 'facts-snapshot: 1 facts; plan: runs/plan-C002-strings.md'
    ok, msg = check_worker_plan({'workspace': str(ws)}, 'C-001', prompt)
    assert not ok


def test_check_worker_plan_no_claim_accepts(tmp_path):
    """#239: a dispatch without a target claim cannot be plan-checked — allow."""
    ok, msg = check_worker_plan({'workspace': str(tmp_path / 'ws')}, None)
    assert ok


def test_check_worker_plan_missing_workspace_fails_open():
    """#239: no workspace key -> FAIL_OPEN (mirrors the other dispatch gates)."""
    ok, msg = check_worker_plan({}, 'C-001')
    assert ok and msg == ''


def _seed_live_heartbeat(ws):
    """A live heartbeat (2 adjacent ticks) — needed once the first dispatch's
    lifecycle linkage has created analysis_state.txt (the heartbeat gate
    fail-opens only while that file is absent)."""
    from datetime import datetime, timedelta, timezone
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    prev_dt = now_dt - timedelta(minutes=5)
    fmt = lambda dt: dt.isoformat(timespec='seconds').replace('+00:00', 'Z')
    (ws / 'runs' / '.heartbeat.json').write_text(json.dumps({
        'last_tick_ts': fmt(now_dt), 'activity_ts': fmt(now_dt),
        'started_ts': fmt(prev_dt),
        'tick_history': [fmt(prev_dt), fmt(now_dt)],
    }), encoding='utf-8')


def test_pre_check_accepts_first_dispatch_without_plan(tmp_path, capsys):
    """Issue 239 v2 e2e (replay of the field evidence): dispatching a FRESH claim C-001 — no
    plan file, no plan path in the prompt — passes the plan gate (dispatch
    carries intent, not a plan; the worker plans as its first act)."""
    ws = tmp_path / 'ws'
    payload = _dispatch_payload('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\nfacts-snapshot: 1 facts')
    rc = pre_check(payload, _min_paths(ws))
    assert rc == 0, capsys.readouterr().err


def test_pre_check_rejects_redispatch_without_plan(tmp_path, capsys):
    """Issue 239 v2 e2e: first dispatch approved (anchor stamped) -> a re-dispatch
    with no worker-authored plan in between is REJECTED by the plan gate."""
    ws = tmp_path / 'ws'
    payload = _dispatch_payload('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\nfacts-snapshot: 1 facts')
    paths = _min_paths(ws)
    assert pre_check(payload, paths) == 0, capsys.readouterr().err
    _seed_live_heartbeat(ws)
    # #690: the sync barrier — settle the approval point's step first
    # (the real loop: the dispatched worker completes -> SubagentStop
    # settles -> the re-dispatch attempt reaches the plan gate).
    from rlvr import step_grain as _sg690
    assert _sg690.settle_step(ws, 'sess-test') is not None
    # the loop stays armed across the settle (the listener lives with the
    # orchestrator session; the test pins the PLAN gate, not the gate order)
    import event_loop
    event_loop.register_listener(ws, session='min-t')
    # the second dispatch derives its tier from the attempt history
    rc = pre_check(_dispatch_payload(
        '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 2, '
        '"tools": ["grep"], "agent": "w-test"}}\nfacts-snapshot: 1 facts'),
        paths)
    captured = capsys.readouterr()
    assert rc == 2
    assert 'REJECT plan' in captured.err


def test_pre_check_accepts_dispatch_with_plan_file(tmp_path, capsys):
    """#239 e2e: plan file written first -> the dispatch passes the plan gate."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal: decode strings\nsteps:\nfallback:\n', encoding='utf-8')
    payload = _dispatch_payload('facts-snapshot: 1 facts')
    rc = pre_check(payload, _min_paths(ws))
    assert rc == 0, capsys.readouterr().err


def test_pre_check_accepts_plan_path_in_prompt(tmp_path, capsys):
    """#239 e2e timing relaxation: prompt referencing the plan path passes
    even when the file is not on disk yet."""
    ws = tmp_path / 'ws'
    payload = _dispatch_payload(
        'facts-snapshot: 1 facts; write runs/plan-C001-strings.md first, then execute')
    rc = pre_check(payload, _min_paths(ws))
    assert rc == 0, capsys.readouterr().err


# ---------- issue #294: tool-first gate ----------

def test_check_tool_first_no_keyword_match_accepts():
    """#294: dispatch text with no tools/_INDEX.yaml keyword hit passes silently
    (avoids false positives on unrelated claims)."""
    ok, msg = check_tool_first({}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\nstrings',
                               'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_keyword_match_without_marker_advisory():
    """#294 / H1: dispatch text matching a registered tool's
    category/capability keyword ('crypto' -> crypto-tool) with no
    `tool-catalog:` marker PROCEEDS (advisory-only since H1) — the demand
    text still names the tool + the marker escape hatch."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ndecode the crypto layer',
        'facts-snapshot: 1 facts')
    assert ok, msg
    assert 'crypto-tool' in msg
    assert 'tool-catalog' in msg


def test_check_tool_first_marker_present_accepts():
    """#294: a `tool-catalog: <name>` marker satisfies the gate even when the
    text matches a registered tool's keyword."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ndecode the crypto layer',
        'facts-snapshot: 1 facts; tool-catalog: crypto-tool')
    assert ok, msg


def test_check_tool_first_opt_out_with_reasoning_accepts():
    """#294: an explicit `tool-catalog: none (reasoning: ...)` opt-out passes —
    the worker is not forced to use a tool that genuinely doesn't apply."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ndecode the crypto layer',
        'facts-snapshot: 1 facts; tool-catalog: none (reasoning: custom scheme, no algorithm match)')
    assert ok, msg


def test_check_tool_first_diagnostic_marker_exempts():
    """#294: a one-off diagnostic marker exempts the dispatch (not every crypto
    mention is a full decode task worth cataloging a tool for)."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\n一次性诊断 crypto string layout',
        'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_stopword_no_false_positive():
    """#294 H2: generic category words ('static'/'pipeline'/'aux') must NOT
    trigger the gate — 'static overview of imports' is an adjective, not a
    disasm-constant-check dispatch."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\nstatic overview of imports',
        'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_category_dir_paths_no_false_positive():
    """#340 H2: dispatch text citing the REAL tool paths under
    tools/pipelines/ and tools/auxiliary/ (the post-#340 category dir names,
    which _load_tool_index_keywords now derives from _INDEX.yaml category ids)
    must NOT reject without a `tool-catalog:` marker — the path mention is
    where-to-run guidance, not a capability claim needing catalog citation.
    Regression: reviewer-verified that the category rename (aux→auxiliary,
    pipeline→pipelines) injected the un-stopworded keywords 'pipelines'/
    'auxiliary' and these very doc paths started REJECTing."""
    desc = ('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["python"]}}\nevidence registration via python tools/pipelines/build_evidence_index.py <ws> --write')
    ok, msg = check_tool_first({}, desc, 'facts-snapshot: 1 facts')
    assert ok, f"tools/pipelines/ path mention must not reject: {msg}"

    desc2 = ('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["python"]}}\ncold-start baseline via python tools/auxiliary/measure_cold_start.py <ws> --json')
    ok2, msg2 = check_tool_first({}, desc2, 'facts-snapshot: 1 facts')
    assert ok2, f"tools/auxiliary/ path mention must not reject: {msg2}"


def test_check_tool_first_operation_stopword_no_false_positive():
    """#294 H2: the 'decode' capability op is also routine prose — stopworded."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ndecode the string layout',
        'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_cjk_adjacent_keyword_still_matches():
    """#294: a keyword glued to CJK text (解码crypto层) must still match —
    ASCII-only boundaries, because Python's \b treats CJK chars as word chars
    and would silently bypass the gate. H1: match -> advisory, not reject."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\n解码crypto层',
        'facts-snapshot: 1 facts')
    assert ok
    assert 'crypto-tool' in msg


def test_check_tool_first_keyword_inside_longer_word_ignored():
    """#294: 'crypto' inside 'cryptography' must NOT match (ASCII boundary
    rejects the trailing ASCII letter)."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\nuses cryptography library for hashing',
        'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_negated_diagnostic_not_exempt():
    """#294: 'not a one-off diagnostic' must NOT count as an exemption — the
    diagnostic marker is negation-aware. H1: non-exempt = advisory demand,
    the dispatch still proceeds."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\nnot a one-off diagnostic — decode the crypto layer',
        'facts-snapshot: 1 facts')
    assert ok
    assert 'crypto-tool' in msg


def test_check_tool_first_diagnostic_case_insensitive():
    """#294: 'One-off' (capitalised) is still an exemption."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\nOne-off diagnostic — inspect crypto section',
        'facts-snapshot: 1 facts')
    assert ok, msg


def test_check_tool_first_marker_case_insensitive():
    """#294: the `tool-catalog:` marker is recognised case-insensitively."""
    ok, msg = check_tool_first(
        {}, '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ndecode the crypto layer',
        'facts-snapshot: 1 facts; TOOL-CATALOG: crypto-tool')
    assert ok, msg


def test_pre_check_advisory_dispatch_matching_tool_without_marker(tmp_path, capsys):
    """#294 e2e / H1: a dispatch whose description matches a registered
    tool's keyword ('crypto') with no `tool-catalog:` marker PROCEEDS
    through the pre_check battery (tool-first is advisory-only) and leaves a
    toolfirst_advisory ledger row — the demotion is observable."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-C001-crypto.md').write_text(
        'goal: decode the crypto layer\nsteps: try known algorithms\nfallback: brute force\n',
        encoding='utf-8')
    payload = _dispatch_payload(
        '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, '
        '"tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\n'
        'facts-snapshot: 1 facts\ndecode the crypto layer')
    rc = pre_check(payload, _min_paths(ws))
    captured = capsys.readouterr()
    assert rc == 0, captured.err  # H1: advisory-only — dispatch proceeds
    ledger_rows = (ws / 'runs' / 'logs').glob('kunglao-*.jsonl')
    actions = [json.loads(ln).get('action')
               for p in ledger_rows
               for ln in p.read_text(encoding='utf-8').splitlines() if ln.strip()]
    assert 'toolfirst_advisory' in actions


def test_pre_check_accepts_dispatch_with_tool_catalog_marker(tmp_path, capsys):
    """#294 e2e: adding `tool-catalog: crypto-tool` to the prompt clears the
    tool-first gate for the same crypto-matching dispatch."""
    ws = tmp_path / 'ws'
    (ws / 'runs').mkdir(parents=True)
    (ws / 'runs' / 'plan-C001-crypto.md').write_text(
        'goal: decode the crypto layer\nsteps: try crypto-tool xor-add\nfallback: brute force\n',
        encoding='utf-8')
    payload = _dispatch_payload(
        '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, '
        '"tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\n'
        'facts-snapshot: 1 facts\ntool-catalog: crypto-tool\ndecode the crypto layer')
    rc = pre_check(payload, _min_paths(ws))
    assert rc == 0, capsys.readouterr().err


def test_check_tool_first_bool_face_is_documented_constant():
    """issue 380 P2 finding 3: post-H1 the bool face is a CONSTANT True for every
    evaluation mode — the tuple shape is kept only so the sink battery stays
    uniform with the enforcing gates; the demand payload lives in `reason`,
    and the docstring contracts the invariant (readers must not branch on
    ok)."""
    for desc, prompt in (
        ('decode the crypto layer', ''),
        ('decode the crypto layer', 'tool-catalog: wrong-tool'),
        ('plain unrelated prose', ''),
    ):
        ok, msg = check_tool_first({}, desc, prompt)
        assert ok is True, (desc, prompt, msg)
        assert msg
    assert 'constant' in (check_tool_first.__doc__ or '').lower()


# ---------- issue #270: every REJECT carries non-empty additionalContext ----------
# #235 fixed env_check_gate with corrective guidance; the 12 pre_check gates +
# snapshot + devreason REJECTed bare (stderr only). Now EVERY REJECT must also
# emit hookSpecificOutput.additionalContext (stdout JSON) with a concrete fix.
# REJECT semantics unchanged: exit 2, `REJECT <name>` on stderr.

REJECT_NAMES = [
    'workers', 'cap', 'tools', 'hostchan', 'deadline', 'tier',
    'tiercons',  # #680: envelope tier == action_tier(claim)
    'selfcap', 'heartbeat', 'drift', 'health', 'backtrack', 'zerooutput',
    'plan',
    'toolfirst', 'agenttype', 'snapshot', 'devreason', 'envfresh',
    'granularity',  # issue 241: claim granularity discipline
    'methodfamily',  # #432: method-family vocabulary gate
    'stepsettled',  # #690: settle->update->decide sync barrier
    'branchbudget',  # #690: the branch act budget (retries)
    'batteryreg',  # issue 805: the hook battery registration launch gate
    'envelope',  # P6 guards: tier wall/call/spend envelope TIMEOUT gate
    'readtargets',  # coordinates-first v2 gate: read_targets is required
]

# per-REJECT keyword that proves the guidance is concrete (names the mechanism),
# not boilerplate
REJECT_FIX_KEYWORDS = {
    'batteryreg': 'battery.yaml',  # issue 805: the registration face
    'workers': 'TaskStop',
    'cap': 'promotion_attempts',
    'tools': 'vm_detonation',
    'hostchan': 'connect_remote',
    'deadline': 'deadline_ts',
    'tier': 'evidence_tier',
    'tiercons': 'action_tier',  # #680: the derived-tier mechanism
    'selfcap': 'time_budget_minutes',
    'heartbeat': 'register',  # the executable repair word (both faces)
    'drift': 'plan_drift_detector',
    'health': 'convergence_health',
    'backtrack': 'backtrack',
    'zerooutput': 'failure_analysis',  # issue 256: tripped thrash circuit repair
    'plan': 'plan-C',
    'toolfirst': 'tool-catalog',
    'agenttype': 'agent-reasoning',
    'snapshot': 'facts-snapshot',
    'devreason': 'agent-reasoning',
    'envfresh': 'env_repair_l1',   # #475: L1 repair script must be named
    'granularity': 'claim_granularity.py',  # issue 241: the mint entrypoint
    'methodfamily': 'method_families.yaml',  # #432: the registry path
    'stepsettled': 'SubagentStop',  # #690: the settle face that lifts the barrier
    'branchbudget': 'branch_budget',  # #690: the exhausted budget names itself
    'envelope': 'envelope_timeout',  # P6 guards: the terminal row names the repair
    'readtargets': 'read_targets',  # coordinates-first v2 gate names the field
}


def test_reject_fixes_cover_all_reject_paths():
    """#270: every REJECT path has a non-empty additionalContext fix — no gate
    may REJECT bare. Set equality guards both directions (missing entry AND
    dead entry)."""
    assert set(REJECT_NAMES) == set(REJECT_FIXES), (
        f'missing/dead guidance: {set(REJECT_NAMES) ^ set(REJECT_FIXES)}')
    for name in REJECT_NAMES:
        ctx = REJECT_FIXES[name]['additionalContext']
        assert ctx and len(ctx.strip()) >= 30, f'REJECT {name}: guidance too thin'


def test_reject_fixes_are_actionable():
    """#270: each fix names its concrete repair mechanism (command / file /
    decision), never generic 'please fix it' phrasing."""
    for name, kw in REJECT_FIX_KEYWORDS.items():
        assert kw in REJECT_FIXES[name]['additionalContext'], \
            f'REJECT {name} fix must mention {kw!r}'


def _fresh_hb(ws: Path) -> None:
    """Arm the event loop (a LIVE listener in this process; the seeded
    open claim supplies refs) so the heartbeat gate passes unless a
    scenario explicitly removes it."""
    import event_loop
    event_loop.register_listener(ws, session='wb-t')
    from datetime import datetime, timedelta as _td, timezone as _tz
    now_dt = datetime.now(_tz.utc)
    now = now_dt.isoformat(timespec='seconds').replace('+00:00', 'Z')
    prev = (now_dt - _td(minutes=5)).isoformat(timespec='seconds').replace('+00:00', 'Z')
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    (ws / 'runs' / '.heartbeat.json').write_text(
        json.dumps({'last_tick_ts': now, 'activity_ts': now, 'started_ts': prev,
                    'tick_history': [prev, now]}), encoding='utf-8')


    # #830/#857: seed the durable tick sidecar with 2 spaced ticks -
    # the continuous-liveness gate reads this, not the JSON cache.
    (ws / 'runs' / '.heartbeat.log').parent.mkdir(parents=True, exist_ok=True)
    import json as _json
    with (ws / 'runs' / '.heartbeat.log').open('a', encoding='utf-8') as _f:
        _f.write(_json.dumps({'ts': prev, 'actor': 'tick'}) + '\n')
        _f.write(_json.dumps({'ts': now, 'actor': 'tick'}) + '\n')

def _healthy_ws(tmp_path) -> Path:
    """A workspace where EVERY pre_check gate passes; scenarios toggle one off."""
    ws = tmp_path
    (ws / 'runs').mkdir(parents=True, exist_ok=True)
    _fresh_hb(ws)
    (ws / 'runs' / 'plan-C001-strings.md').write_text(
        'goal: strings\nsteps:\nfallback:\n', encoding='utf-8')
    (ws / 'analysis_state.txt').write_text(
        f'deadline_ts: {int(time.time()) + 3600}\n', encoding='utf-8')
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 0,
         # #680: eta=0 so action_tier=min(0+1,3)=1 matches the default
         # tier-1 envelope (the old eta=1 default is exactly the mismatch
         # the tiercons gate now rejects).
         'evidence_tier_attempted': 0},
    ])
    (ws / 'claim_deps.yaml').write_text('deps: {}\n', encoding='utf-8')
    _write_task_spec(ws / 'task_spec.yaml', {'vm_detonation': 'allowed'})
    return ws


def _paths_for(ws: Path) -> dict:
    return {
        'workspace': str(ws),
        'state': ws / 'analysis_state.txt',
        'register': ws / 'claim-register.yaml',
        'deps': ws / 'claim_deps.yaml',
        'task_spec': ws / 'task_spec.yaml',
    }


def _budget_payload(prompt=None, desc=''):
    env = ('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, '
           '"tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}')
    if prompt is None:
        prompt = env + '\nfacts-snapshot: 1 facts'
    return {'tool_input': {'name': 'w-test', 'description': desc, 'prompt': prompt}}


def _assert_reject_guidance(capsys, rc: int, name: str, keyword: str) -> None:
    """REJECT semantics unchanged (exit 2 + stderr) AND stdout JSON carries
    non-empty hookSpecificOutput.additionalContext naming the concrete fix."""
    captured = capsys.readouterr()
    assert rc == 2, f'{name}: REJECT must stay exit 2'
    assert f'REJECT {name}' in captured.err, f'{name}: stderr summary missing'
    out = json.loads(captured.out)
    assert out['hookSpecificOutput']['hookEventName'] == 'PreToolUse'
    ctx = out['hookSpecificOutput']['additionalContext']
    assert ctx and len(ctx.strip()) >= 30, f'{name}: additionalContext must be non-empty'
    assert keyword in ctx, f'{name}: guidance must mention {keyword!r}'


def test_e2e_every_reject_emits_guidance(tmp_path, capsys, monkeypatch):
    """#270 e2e: each REJECT path (11 direct gates + snapshot + devreason) exits
    2, prints REJECT on stderr AND emits hookSpecificOutput.additionalContext
    (stdout JSON) with the concrete fix — mirroring dispatch_gate /
    env_check_gate injection. drift/health/backtrack (subprocess gates) are
    covered in test_e2e_subprocess_gates_reject_emits_guidance."""
    import worker_budget as wb
    import worker_budget_core
    import worker_budget_sinks
    from types import SimpleNamespace

    # subprocess gates deterministic: all pass (rc 0). #863: patch the OWNING
    # modules — the wb shim propagation was removed. _run_py is imported into
    # BOTH core and sinks; pre_check lives in sinks, so patch both faces.
    monkeypatch.setattr(worker_budget_core, '_run_py',
                        lambda args, cwd=None: SimpleNamespace(
                            returncode=0, stderr='', stdout=''))
    monkeypatch.setattr(worker_budget_sinks, '_run_py',
                        lambda args, cwd=None: SimpleNamespace(
                            returncode=0, stderr='', stdout=''))
    # priority deviation forced for the devreason scenario (other scenarios
    # reject before priority is consulted, so the patch is harmless).
    # issue 863: sinks binds check_priority BY NAME (from worker_budget_core
    # import ...), so patching only the core module is a dead force — the
    # scenario would silently ride the REAL Thompson ordering (which the
    # issue 251 round-seed contract intentionally reshuffled at cold start).
    # Same both-faces rule as _run_py above: patch the consuming face too.
    monkeypatch.setattr(worker_budget_core, 'check_priority',
                        lambda *a, **k: (True, 'ADVISORY: C-001 rank #2', True))
    monkeypatch.setattr(worker_budget_sinks, 'check_priority',
                        lambda *a, **k: (True, 'ADVISORY: C-001 rank #2', True))

    scenarios = []

    # 1 workers — 3 in-progress status files fill the cap
    ws = _healthy_ws(tmp_path / 'workers')
    for i in range(1, 4):
        _write_status(ws, f'w{i}', 'in-progress')
    scenarios.append(('workers', 'TaskStop',
                      lambda ws=ws: wb.pre_check(_budget_payload(), _paths_for(ws))))

    # 2 cap — per-claim promotion cost cap reached
    ws = _healthy_ws(tmp_path / 'cap')
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 3,
         'evidence_tier_attempted': 1}])
    scenarios.append(('cap', 'promotion_attempts',
                      lambda ws=ws: wb.pre_check(_budget_payload(), _paths_for(ws))))

    # 3 tools — vm tool dispatched while task_spec forbids vm_detonation
    ws = _healthy_ws(tmp_path / 'tools')
    _write_task_spec(ws / 'task_spec.yaml', {'vm_detonation': 'forbidden'})
    scenarios.append(('tools', 'vm_detonation',
                      lambda ws=ws: wb.pre_check(
                          _budget_payload(prompt='{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["vmr-shell"], "agent": "w-test"}}\nfacts-snapshot: 1 facts'),
                          _paths_for(ws))))

    # 4 hostchan — host-channel x64dbg tool (VM-only policy)
    ws = _healthy_ws(tmp_path / 'hostchan')
    scenarios.append(('hostchan', 'connect_remote',
                      lambda ws=ws: wb.pre_check(
                          _budget_payload(
                              prompt='{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["mcp__x64dbg__start_session"], "agent": "w-test"}}\nfacts-snapshot: 1 facts'),
                          _paths_for(ws))))

    # 5 deadline — time budget exhausted
    ws = _healthy_ws(tmp_path / 'deadline')
    (ws / 'analysis_state.txt').write_text(
        f'deadline_ts: {int(time.time()) - 10}\n', encoding='utf-8')
    scenarios.append(('deadline', 'deadline_ts',
                      lambda ws=ws: wb.pre_check(_budget_payload(), _paths_for(ws))))

    # 6 tier — tier-2 dispatch whose ENVELOPE matches the target's
    # action_tier (C-001 eta=1 -> 2) but ANOTHER open claim lags at eta=0:
    # the breadth-first ladder invariant (the #680 shape — envelope tier
    # mismatching the target's action_tier — is tiercons's job now).
    ws = _healthy_ws(tmp_path / 'tier')
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 1},
        {'id': 'C-002', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 0}])
    scenarios.append(('tier', 'evidence_tier',
                      lambda ws=ws: wb.pre_check(
                          _budget_payload(prompt='{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 2, "tools": ["grep"], "agent": "w-test"}}\nfacts-snapshot: 1 facts'),
                          _paths_for(ws))))

    # 7 selfcap — self-imposed time cap with no authorised budget
    ws = _healthy_ws(tmp_path / 'selfcap')
    scenarios.append(('selfcap', 'time_budget_minutes',
                      lambda ws=ws: wb.pre_check(
                          _budget_payload(
                              desc='{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"]}}\ncap it at 30 min'),
                          _paths_for(ws))))

    # 8 heartbeat — loop not armed (no live listener)
    ws = _healthy_ws(tmp_path / 'heartbeat')
    import event_loop
    event_loop.unregister_listener(ws, session='wb-t')
    scenarios.append(('heartbeat', 'register',
                      lambda ws=ws: wb.pre_check(_budget_payload(), _paths_for(ws))))

    # 9 plan — plan-first gate (issue 239 v2): a RE-DISPATCH beyond the planning
    # round without a plan reference (first dispatch is plan-free now)
    ws = _healthy_ws(tmp_path / 'plan')
    (ws / 'runs' / 'plan-C001-strings.md').unlink()
    (ws / 'runs' / '.dispatch-anchor-C001.jsonl').write_text(
        json.dumps({'ts': '2026-09-10T01:00:00Z', 'claim': 'C-001'}) + '\n',
        encoding='utf-8')
    from _factories import seed_execution_evidence
    seed_execution_evidence(ws, 'C-001')
    scenarios.append(('plan', 'plan-C',
                      lambda ws=ws: wb.pre_check(_budget_payload(), _paths_for(ws))))

    # 10 snapshot — dispatch prompt lacks the facts-snapshot marker
    ws = _healthy_ws(tmp_path / 'snapshot')
    scenarios.append(('snapshot', 'facts-snapshot',
                      lambda ws=ws: wb.pre_check(
                          _budget_payload(prompt='dispatch C-001 now'),
                          _paths_for(ws))))

    # 11 devreason — priority deviation without a reasoning field
    # (#680: etas=0 so action_tier=1 matches the tier-1 envelope; the
    # deviated flag is forced by the check_priority monkeypatch above, so
    # the register's ranking shape is irrelevant here).
    ws = _healthy_ws(tmp_path / 'devreason')
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 0},
        {'id': 'C-002', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 0},
    ])
    env_c002 = '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\nfacts-snapshot: 1 facts'
    scenarios.append(('devreason', 'agent-reasoning',
                      lambda ws=ws: wb.pre_check(_budget_payload(prompt=env_c002), _paths_for(ws))))

    # 12 agenttype — #310: claim statement recommends ghidra-light but the
    # dispatch sends kunglao-worker with no `agent-reasoning:` (specialist-first
    # as a mechanical gate; role agents and name-less payloads skip it)
    ws = _healthy_ws(tmp_path / 'agenttype')
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 0,  # #680: matches the tier-1 envelope
         'statement': 'decompile and disassemble the main function'}])
    payload = _budget_payload()
    payload['tool_input']['name'] = 'kunglao-worker'
    scenarios.append(('agenttype', 'agent-reasoning',
                      lambda ws=ws: wb.pre_check(payload, _paths_for(ws))))

    assert len(scenarios) == 12
    for name, keyword, run in scenarios:
        _assert_reject_guidance(capsys, run(), name, keyword)


def test_e2e_subprocess_gates_reject_emits_guidance(tmp_path, capsys, monkeypatch):
    """#270 e2e for the 3 subprocess-backed gates (drift / health / backtrack):
    each rejects with exit 2, stderr REJECT and non-empty additionalContext."""
    import worker_budget as wb
    import worker_budget_core
    from types import SimpleNamespace

    cases = [
        ('drift', 'plan_drift_detector.py', 1, 'plan_drift_detector'),
        ('health', 'convergence_health.py', 1, 'convergence_health'),
        ('backtrack', 'backtrack_gate.py', 1, 'backtrack'),
    ]
    for name, script, rc_val, keyword in cases:
        ws = _healthy_ws(tmp_path / name)
        # #863: patch the OWNING module — the wb shim propagation was
        # removed and the gates' _run_py resolves in core's globals.
        monkeypatch.setattr(
            worker_budget_core, '_run_py',
            lambda args, cwd=None, s=script, rv=rc_val: SimpleNamespace(
                returncode=rv if (args and Path(args[0]).name == s) else 0,
                stderr='fake', stdout=''))
        _assert_reject_guidance(capsys, wb.pre_check(_budget_payload(), _paths_for(ws)),
                                name, keyword)


def test_main_stdin_reject_emits_context_json(tmp_path):
    """#270 wired shape (mirrors env_check_gate.test_main_stdin_reject_end_to_end):
    JSON payload on stdin -> exit 2, stderr REJECT, stdout hookSpecificOutput
    JSON with non-empty additionalContext."""
    ws = _healthy_ws(tmp_path / 'sub')
    # issue 239 v2: force the plan REJECT on a RE-dispatch (prior approved
    # dispatch + no plan file + no in-prompt reference); a first dispatch
    # is plan-free now.
    (ws / 'runs' / 'plan-C001-strings.md').unlink()
    (ws / 'runs' / '.dispatch-anchor-C001.jsonl').write_text(
        json.dumps({'ts': '2026-09-10T01:00:00Z', 'claim': 'C-001'}) + '\n',
        encoding='utf-8')
    from _factories import seed_execution_evidence
    seed_execution_evidence(ws, 'C-001')
    payload = {
        'hook_event_name': 'PreToolUse',
        'cwd': str(ws),
        'tool_input': {'name': 'w-test',
                       'description': '',
                       'prompt': '{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 1, "tools": ["grep"], "agent": "w-test", "method_family": "static-decompile"}}\nfacts-snapshot: 1 facts'},
    }
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[1] / 'hooks'
                             / 'worker_budget.py')],
        input=json.dumps(payload), capture_output=True,
        encoding='utf-8', errors='replace',
        env={'PYTHONIOENCODING': 'utf-8', **os.environ},
        cwd=str(ws), timeout=60,
    )
    assert r.returncode == 2
    assert 'REJECT plan' in r.stderr
    out = json.loads(r.stdout)
    assert out['hookSpecificOutput']['hookEventName'] == 'PreToolUse'
    ctx = out['hookSpecificOutput']['additionalContext']
    assert ctx and 'plan-C' in ctx


# ---------- scan_actual_tools ----------

def test_scan_actual_tools_extracts_names():
    transcript = """
    dispatched: T2 worker
    called: vmr-shell restore-snapshot
    called: mcp__ghidra__connect_instance
    result: ok
    """
    tools = scan_actual_tools(transcript)
    assert 'vmr-shell' in tools
    assert 'mcp__ghidra__connect_instance' in tools


def test_scan_actual_tools_empty():
    assert scan_actual_tools('no tools here') == []


# ---------- #515 acceptance 2: mcp__* dispatch validation ----------

def test_mcp_vm_channel_names_pass_when_vm_allowed(tmp_path):
    """(a) VM-channel x64dbg names (connect_remote et al.) pass the
    intended_tools subset check when task_spec allows vm_detonation."""
    ts = tmp_path / 'task_spec.yaml'
    _write_task_spec(ts, {'vm_detonation': 'allowed'})
    ok, msg = check_tools_allowed(
        ['mcp__x64dbg__connect_remote', 'mcp__x64dbg__set_breakpoint',
         'mcp__x64dbg__read_memory'], ts)
    assert ok, msg


def test_mcp_vm_channel_names_reject_when_vm_forbidden(tmp_path):
    ts = tmp_path / 'task_spec.yaml'
    _write_task_spec(ts, {'vm_detonation': 'forbidden'})
    ok, msg = check_tools_allowed(['mcp__x64dbg__connect_remote'], ts)
    assert not ok and 'vm' in msg.lower()


def test_mcp_non_vm_family_passes_even_under_strictest_spec(tmp_path):
    """(c) pass path: non-VM mcp families (camoufox/gitnexus/...) map to
    no constraint — they pass regardless of vm_detonation."""
    ts = tmp_path / 'task_spec.yaml'
    _write_task_spec(ts, {'vm_detonation': 'forbidden'})
    ok, msg = check_tools_allowed(
        ['mcp__camoufox__*', 'mcp__gitnexus__build_graph', 'grep'], ts)
    assert ok, msg


def test_mcp_x64dbg_wildcard_maps_to_vm_constraint(tmp_path):
    """(c) prefix semantics: the wildcard form mcp__x64dbg__* still maps
    to vm_detonation (tool_to_constraint startswith) — forbidden spec
    rejects it, allowed spec passes it."""
    ts_forbidden = tmp_path / 'ts_forbidden.yaml'
    _write_task_spec(ts_forbidden, {'vm_detonation': 'forbidden'})
    ok, _ = check_tools_allowed(['mcp__x64dbg__*'], ts_forbidden)
    assert not ok
    ts_allowed = tmp_path / 'ts_allowed.yaml'
    _write_task_spec(ts_allowed, {'vm_detonation': 'allowed'})
    ok, msg = check_tools_allowed(['mcp__x64dbg__*'], ts_allowed)
    assert ok, msg


def test_host_forbidden_tuple_is_exactly_the_six_vm_only_names():
    """VM-ONLY contract zero-regression pin: the 6 host-channel names are
    unchanged (#515 hard constraint — names and REJECT semantics frozen)."""
    assert HOST_FORBIDDEN_TOOLS == (
        'mcp__x64dbg__start_session',
        'mcp__x64dbg__connect_to_session',
        'mcp__x64dbg__terminate_session',
        'mcp__x64dbg__connect_to_instance',
        'mcp__frida__spawn',
        'mcp__frida__attach',
    )


def test_host_forbidden_each_of_the_six_names_rejects():
    """(b) every HOST_FORBIDDEN_TOOLS entry REJECTs with the VM-path fix
    (connect_remote) in the message."""
    for bad in HOST_FORBIDDEN_TOOLS:
        ok, msg = check_host_forbidden_tools([bad])
        assert not ok, f'{bad} must be rejected'
        assert 'connect_remote' in msg


def test_host_forbidden_wildcard_covering_forbidden_rejects():
    """(c) wildcard/prefix form: an intended wildcard that COVERS a
    host-forbidden name (worker could legally pick it) rejects with the
    same semantics — mcp__frida__* covers spawn/attach, mcp__x64dbg__*
    covers all four x64dbg host channels."""
    for wildcard in ('mcp__frida__*', 'mcp__x64dbg__*'):
        ok, msg = check_host_forbidden_tools([wildcard])
        assert not ok, f'{wildcard} covers a host-forbidden name — must reject'
        assert 'connect_remote' in msg
        assert wildcard in msg


def test_host_forbidden_benign_wildcards_and_concrete_names_pass():
    """(c) negative: wildcards/families covering NO forbidden name pass —
    the coverage check must not become a blanket mcp ban."""
    ok, msg = check_host_forbidden_tools(
        ['mcp__camoufox__*', 'mcp__ghidra__*', 'mcp__x64dbg__connect_remote',
         'grep'])
    assert ok, msg


def test_host_forbidden_mixed_list_reports_every_offender():
    ok, msg = check_host_forbidden_tools(
        ['mcp__camoufox__*', 'mcp__frida__spawn', 'mcp__frida__attach'])
    assert not ok
    assert 'mcp__frida__spawn' in msg and 'mcp__frida__attach' in msg


def test_pre_check_mcp_vm_channel_dispatch_passes(tmp_path, capsys):
    """(a) at the hook level: a concrete VM-channel T3 dispatch passes
    every pre_check gate on a healthy workspace (tier-3 needs every open
    claim at evidence_tier_attempted >= 2). #680: the prompt envelope
    carries tier=3 — matching action_tier(C-001)=min(2+1,3)=3 (the old
    fixture declared tier=1 in the prompt and parked the T3 shape in the
    deprecated desc channel; the tiercons gate now flags that mismatch)."""
    ws = _healthy_ws(tmp_path)
    _write_register(ws / 'claim-register.yaml', [
        {'id': 'C-001', 'status': 'OPEN', 'promotion_attempts': 0,
         'evidence_tier_attempted': 2},
    ])
    payload = _budget_payload(
        prompt='{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 3, '
               '"tools": ["mcp__x64dbg__connect_remote", "mcp__x64dbg__read_memory"], '
               '"agent": "w-test", "method_family": "static-decompile"}}\n'
               'strings\nfacts-snapshot: 1 facts')
    rc = pre_check(payload, _paths_for(ws))
    assert rc == 0, capsys.readouterr().err


def test_pre_check_mcp_wildcard_covering_host_channels_rejects(tmp_path, capsys):
    """(c) at the hook level: the wildcard form mcp__frida__* is rejected
    by the hostchan gate (covers spawn/attach)."""
    ws = _healthy_ws(tmp_path)
    payload = _budget_payload('{"kunglao_dispatch": {"version": 1, "claim": "C-001", "tier": 3, "tools": ["mcp__frida__*"], "agent": "w-test"}}\nfacts-snapshot: 1 facts')
    rc = pre_check(payload, _paths_for(ws))
    assert rc == 2
    assert 'REJECT hostchan' in capsys.readouterr().err


# ---------- runner ----------

def _run():
    import inspect
    tests = [(k, v) for k, v in sorted(globals().items()) if k.startswith('test_')]
    passed = 0
    failed = []
    for name, t in tests:
        sig = inspect.signature(t)
        try:
            if 'tmp_path' in sig.parameters:
                import tempfile
                with tempfile.TemporaryDirectory() as td:
                    t(Path(td))
            elif not sig.parameters:
                t()
            else:
                # pytest-only fixtures (capsys/monkeypatch) — the legacy
                # standalone runner cannot provide them; run under pytest.
                print(f'  SKIP  {name}: needs pytest fixture(s) {list(sig.parameters)}')
                continue
            print(f'  PASS  {name}')
            passed += 1
        except Exception as e:
            print(f'  FAIL  {name}: {type(e).__name__}: {e}')
            failed.append(name)
    print(f'\n{passed}/{len(tests)} passed')
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(_run())
