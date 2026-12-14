# -*- coding: utf-8 -*-
"""tests/test_rc6_f2_closure_triggers.py — rc6 fix wave card F2.

K3 — blind park artifact scan + phantom-stop handling:
  (a) the step window scans the explicit artifact surface (evidence/ +
      runs/ + scripts/) and keeps settlement_scorer.excluded_face as the
      single filter; housekeeping faces (logs, settlement machinery, the
      maker's plan) are never listed as raw artifacts; a worker writing
      only runs/verify-*.py + facts now parks its script and excludes
      facts/;
  (b) a stop whose agent_id does not match the pending launch's bound
      agent_id does not consume the launch or park for it; the real
      worker stop afterwards still parks.

K4 — the Stop completion gate blocks while a parked blind-settlement
input is still unsettled (pending_settlements non-empty), naming the
claim(s) and the exact kunglao-settler dispatch action; a ruled claim
passes and a workspace without settlement machinery fails open.

K5 — the control-plane cost breaker is role-aware: a tripped breaker
still rejects worker dispatches but exempts verifier-role dispatches
(redteam / settler / verdict-scorer) through the single-source
lib_kunglao predicate.

Fixtures are SYNTHETIC.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
HOOKS = ROOT / "hooks"
for _p in (str(ROOT), str(SCRIPTS), str(HOOKS), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _factories import write_claims_register, write_hook_state  # noqa: E402
from rlvr import settlement_wire as wire  # noqa: E402
from rlvr import launch_stash  # noqa: E402


# ===================================================================== K3 (a)

def _stamp(path: Path, epoch: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("synthetic\n", encoding="utf-8")
    os.utime(path, (epoch, epoch))


def test_step_window_scans_runs_scripts_evidence_and_excludes_housekeeping(
        tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    t0 = datetime(2026, 10, 24, 12, 0, 0, tzinfo=timezone.utc)
    inside = t0.timestamp() - 300
    outside = t0.timestamp() - 6000
    in_window = [
        "evidence/raw-step.bin",
        "runs/verify-C-004.py",
        "scripts/helper.py",
        "runs/action-step-C-004.jsonl",
        "runs/probes/probe.txt",
        "runs/dump-C-004.json",
    ]
    for rel in in_window:
        _stamp(ws / rel, inside)
    excluded = [
        "facts/F001.md",
        "notes/C-004.md",
        "runs/worker-status-C-004.md",
        "runs/verification-C-004.md",
        "runs/experience.jsonl",
        "evidence/verdict.json",
        "runs/logs/kunglao-2026-12-13.jsonl",
        "runs/settlement-input-C-004.json",
        "runs/settlement-verdict-C-004.json",
        "runs/settlement.jsonl",
        "runs/dispatch-launch-C-004.json",
        "runs/plan-C004.md",
        "runs/verify-redteam-C-004.md",
        "runs/event-loop-listener.log",
        "runs/planning-actions.jsonl",
        "runs/timeline.jsonl",
        "runs/terminal-delivery.json",
        "runs/round-verdict/round-1.json",
        "runs/orphan-archive/dispatch-launch-C-9.json",
        "runs/gate-rejections.jsonl",
        "runs/notes-due.yaml",
        "runs/zero-output-fingerprint.json",
        "runs/posterior/knowledge-store.jsonl",
        "runs/rollout-timer-wake.json",
        "runs/distill-trigger.json",
        "runs/strategy-log.jsonl",
        "runs/value-weights.yaml",
        "runs/dispatch-decisions/d-1.json",
        "runs/some-new-engine-state.json",
    ]
    for rel in excluded:
        _stamp(ws / rel, inside)
    _stamp(ws / "runs" / "verify-old.py", outside)
    arts = wire.step_window_artifacts(
        ws, "2026-10-24T11:00:00Z", until=t0)
    assert arts == sorted(in_window), arts


def test_round_closure_parks_runs_only_worker_artifacts(tmp_path):
    import round_closure
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    write_claims_register(ws, [{"id": "C-004", "status": "IN_PROGRESS"}])
    now = datetime.now(timezone.utc)
    ts = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    stamp = (now - timedelta(minutes=5)).timestamp()
    for rel in ("runs/verify-C-004.py", "facts/F001.md", "notes/C-004.md",
                "runs/logs/kunglao-x.jsonl",
                "runs/settlement-input-C-009.json"):
        _stamp(ws / rel, stamp)
    round_closure._blind_settlement_face(
        ws, wire, {"claim": "C-004", "ts": ts})
    doc = json.loads(
        (ws / "runs" / "settlement-input-C-004.json").read_text(
            encoding="utf-8"))
    paths = [a["path"] for a in doc["artifacts"]]
    assert paths == ["runs/verify-C-004.py"], paths


# ===================================================================== K3 (b)

def _paths(ws: Path) -> dict:
    return {
        "workspace": str(ws),
        "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }


def test_post_check_binds_agent_id_onto_launch_stash(tmp_path):
    import worker_budget_sinks as sinks
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "analysis_state.txt").write_text("[current_task]\n",
                                           encoding="utf-8")
    write_claims_register(ws, [{"id": "C-001", "status": "IN_PROGRESS"}])
    doc = launch_stash.record_launch(ws, "C-001", "dispatch",
                                     dispatch_id="disp-1")
    assert doc is not None
    payload = {
        "hook_event_name": "PostToolUse", "tool_name": "Agent",
        "cwd": str(ws), "session_id": "sess-1",
        "tool_input": {
            "name": "kunglao-worker", "description": "",
            "prompt": ('{"kunglao_dispatch": {"version": 1, '
                       '"claim": "C-001", "tier": 1, "tools": ["Read"], '
                       '"agent": "kunglao-worker"}}')},
        "tool_response": {"status": "async_launched",
                          "agentId": "agent-real-1"},
    }
    assert sinks.post_check(payload, _paths(ws)) == 0
    stash = json.loads(
        (ws / "runs" / "dispatch-launch-C-001.json").read_text(
            encoding="utf-8"))
    assert stash.get("agent_id") == "agent-real-1"


def test_record_agent_id_refuses_tampered_or_unsealed_stash(
        tmp_path, monkeypatch):
    """Sealed-channel guard: with the seal armed a missing or invalid
    seal is a loud refusal — record_agent_id must never re-sign a
    tampered row."""
    from rlvr import learning_seal as seal
    key = tmp_path / "learning.key"
    key.write_text("ab" * 32, encoding="utf-8")
    monkeypatch.setattr(seal, "KEY_PATH", key, raising=False)
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)

    # armed + unsealed (attacker stripped the seal), phi tampered
    p = ws / "runs" / "dispatch-launch-C-1.json"
    p.write_text(json.dumps({
        "schema": "dispatch-launch/1", "claim": "C-1",
        "ts": "2026-01-01T00:00:00Z", "phi": 999.0,
        "dispatch_id": "disp-1",
        "action_type": "dispatch", "attempt_id": "x"}), encoding="utf-8")
    assert launch_stash.record_agent_id(ws, "C-1", "agent-real") is None
    doc = json.loads(p.read_text(encoding="utf-8"))
    assert "seal" not in doc and "agent_id" not in doc
    assert doc["phi"] == 999.0
    assert launch_stash.current_dispatch_id(ws, "C-1") is None

    # valid sealed stash, then phi tampered -> refused, not re-signed
    assert launch_stash.record_launch(
        ws, "C-2", "dispatch", dispatch_id="disp-2") is not None
    p2 = ws / "runs" / "dispatch-launch-C-2.json"
    tampered = {**json.loads(p2.read_text(encoding="utf-8")), "phi": 999.0}
    p2.write_text(json.dumps(tampered), encoding="utf-8")
    assert launch_stash.record_agent_id(ws, "C-2", "agent-real") is None
    after = json.loads(p2.read_text(encoding="utf-8"))
    assert "agent_id" not in after and after["phi"] == 999.0
    assert launch_stash.current_dispatch_id(ws, "C-2") is None

    # intact sealed stash still binds (the refusal is tamper-specific)
    assert launch_stash.record_launch(
        ws, "C-3", "dispatch", dispatch_id="disp-3") is not None
    bound = launch_stash.record_agent_id(ws, "C-3", "agent-real")
    assert bound is not None and bound.get("agent_id") == "agent-real"
    assert launch_stash.current_dispatch_id(ws, "C-3") == "disp-3"


def test_post_check_does_not_bind_verifier_agent_id(tmp_path):
    """A verifier-role dispatch (no producer launch stash) must not bind
    its agentId onto a pending worker launch stash of the same claim."""
    import worker_budget_sinks as sinks
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "analysis_state.txt").write_text("[current_task]\n",
                                           encoding="utf-8")
    write_claims_register(ws, [{"id": "C-001", "status": "IN_PROGRESS"}])
    assert launch_stash.record_launch(
        ws, "C-001", "dispatch", dispatch_id="disp-1") is not None
    payload = {
        "hook_event_name": "PostToolUse", "tool_name": "Agent",
        "cwd": str(ws), "session_id": "sess-1",
        "tool_input": {
            "subagent_type": "kunglao-redteam", "name": "kunglao-redteam",
            "description": "",
            "prompt": ('{"kunglao_dispatch": {"version": 1, '
                       '"claim": "C-001", "tier": 1, "tools": ["Read"], '
                       '"agent": "kunglao-redteam"}}')},
        "tool_response": {"status": "async_launched",
                          "agentId": "verifier-real-1"},
    }
    assert sinks.post_check(payload, _paths(ws)) == 0
    stash = json.loads(
        (ws / "runs" / "dispatch-launch-C-001.json").read_text(
            encoding="utf-8"))
    assert not stash.get("agent_id"), stash


def test_parallel_pending_launches_route_stop_to_matching_newer_stash(
        tmp_path):
    """Two concurrent launch stashes: the newer stash's stop must select
    THAT stash (not the oldest) and park for it; the older stays pending
    for its own stop."""
    import round_closure
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    write_claims_register(ws, [{"id": "C-004", "status": "IN_PROGRESS"},
                               {"id": "C-005", "status": "IN_PROGRESS"}])
    assert launch_stash.record_launch(
        ws, "C-004", "dispatch", dispatch_id="d-4") is not None
    assert launch_stash.record_agent_id(ws, "C-004", "agent-a") is not None
    assert launch_stash.record_launch(
        ws, "C-005", "dispatch", dispatch_id="d-5") is not None
    assert launch_stash.record_agent_id(ws, "C-005", "agent-b") is not None
    now = datetime.now(timezone.utc)
    old_ts = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_ts = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for claim, ts in (("C-004", old_ts), ("C-005", new_ts)):
        p = ws / "runs" / f"dispatch-launch-{claim}.json"
        doc = json.loads(p.read_text(encoding="utf-8"))
        p.write_text(json.dumps({**doc, "ts": ts}), encoding="utf-8")
    stamp = (now - timedelta(minutes=5)).timestamp()
    _stamp(ws / "runs" / "verify-C-005.py", stamp)
    _stamp(ws / "runs" / "verify-C-004.py", stamp)

    rc = round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": "sess-1",
         "agent_id": "agent-b", "agent_type": "kunglao-worker"})
    assert rc == 0
    assert not (ws / "runs" / "dispatch-launch-C-005.json").exists()
    assert (ws / "runs" / "dispatch-launch-C-004.json").is_file(), (
        "the older launch must stay pending for its own stop")
    parked = json.loads(
        (ws / "runs" / "settlement-input-C-005.json").read_text(
            encoding="utf-8"))
    assert "runs/verify-C-005.py" in [
        a["path"] for a in parked["artifacts"]]
    assert not (ws / "runs" / "settlement-input-C-004.json").exists()

    rc = round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": "sess-1",
         "agent_id": "agent-a", "agent_type": "kunglao-worker"})
    assert rc == 0
    assert not (ws / "runs" / "dispatch-launch-C-004.json").exists()
    assert (ws / "runs" / "settlement-input-C-004.json").is_file()


def test_non_matching_stop_leaves_launch_and_real_stop_parks(tmp_path):
    import round_closure
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    write_claims_register(ws, [{"id": "C-004", "status": "IN_PROGRESS"}])
    launch = launch_stash.record_launch(
        ws, "C-004", "dispatch", dispatch_id="disp-1")
    assert launch is not None
    bound = launch_stash.record_agent_id(ws, "C-004", "worker-real")
    assert bound is not None and bound.get("agent_id") == "worker-real"
    # age the launch so the artifact lands inside the (launch, stop] window
    stash_path = ws / "runs" / "dispatch-launch-C-004.json"
    doc = json.loads(stash_path.read_text(encoding="utf-8"))
    old = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")
    stash_path.write_text(json.dumps({**doc, "ts": old}),
                          encoding="utf-8")
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()
    _stamp(ws / "runs" / "verify-C-004.py", stamp)
    _stamp(ws / "facts" / "F001.md", stamp)

    # phantom stop: different agent_id must not consume the launch / park
    rc = round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": "sess-1",
         "agent_id": "phantom-dispatch-disp-1",
         "agent_type": "kunglao-worker"})
    assert rc == 0
    assert stash_path.is_file(), "phantom stop must not consume the launch"
    assert not (ws / "runs" / "settlement-input-C-004.json").exists(), (
        "phantom stop must not park for a launch it does not own")

    # the real worker stop afterwards settles the launch and parks
    rc = round_closure.main_with_payload(
        {"cwd": str(ws), "session_id": "sess-1",
         "agent_id": "worker-real", "agent_type": "kunglao-worker"})
    assert rc == 0
    assert not stash_path.exists(), "the real stop consumes its launch"
    parked = json.loads(
        (ws / "runs" / "settlement-input-C-004.json").read_text(
            encoding="utf-8"))
    assert [a["path"] for a in parked["artifacts"]] == [
        "runs/verify-C-004.py"]


# ===================================================================== K4

def _load_shim():
    import importlib.util
    name = "completion_gate_hook_f2"
    mod = sys.modules.get(name)
    if mod is None:
        spec = importlib.util.spec_from_file_location(
            name, HOOKS / "completion_gate.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    return mod


def _gate_ws(tmp_path: Path, *, with_runs: bool = True) -> Path:
    ws = tmp_path / "ws"
    if with_runs:
        (ws / "runs").mkdir(parents=True)
    ws.mkdir(parents=True, exist_ok=True)
    write_claims_register(ws, [{"id": "C-302", "status": "PROVEN"}])
    write_hook_state(ws, active_hooks=["completion_gate"],
                     ts="2026-08-13T00:00:00Z", tier="none",
                     phase="IDLE", user_override={},
                     expires_minutes=30)
    oracle = {
        "task_text": "analyze the payload",
        "workspace_path": str(ws),
        "open_items": [{"id": "OC-1", "closed_by": "C-302"}],
    }
    (ws / "task-oracle.yaml").write_text(
        yaml.safe_dump(oracle, sort_keys=False), encoding="utf-8")
    return ws


def _park(ws: Path, claim: str = "C-302") -> None:
    art = ws / "evidence" / "raw-step.bin"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_bytes(b"raw-step-artifact-bytes")
    wire.park_blind_input(ws, claim, ["evidence/raw-step.bin"])


def _write_verdict(ws: Path, claim: str = "C-302") -> None:
    doc = {
        "schema": "settlement-verdict/1", "identity": "kunglao-settler",
        "claim": claim,
        "actions": [{"action_id": "step-1", "credit": 0.5,
                     "evidence": ["evidence/raw-step.bin"]}],
        "trajectory_credit": 0.5,
    }
    (ws / "runs" / f"settlement-verdict-{claim}.json").write_text(
        json.dumps(doc, sort_keys=True) + "\n", encoding="utf-8")


def test_stop_blocks_with_named_pending_settlement(tmp_path, capsys):
    shim = _load_shim()
    ws = _gate_ws(tmp_path)
    _park(ws)
    rc = shim.process_event({"cwd": str(ws)})
    out = capsys.readouterr().out
    decision = json.loads(out.strip().splitlines()[-1])
    assert rc == 9 and decision["decision"] == "block"
    reason = decision["reason"]
    for fragment in ("C-302", "kunglao-settler",
                     "runs/settlement-input-C-302.json"):
        assert fragment in reason, reason


def test_stop_passes_when_settlement_ruled(tmp_path, capsys):
    shim = _load_shim()
    ws = _gate_ws(tmp_path)
    _park(ws)
    _write_verdict(ws)
    rc = shim.process_event({"cwd": str(ws)})
    capsys.readouterr()
    assert rc == 0


def test_stop_fails_open_without_settlement_machinery(tmp_path, capsys):
    shim = _load_shim()
    ws = _gate_ws(tmp_path, with_runs=False)
    rc = shim.process_event({"cwd": str(ws)})
    capsys.readouterr()
    assert rc == 0
    # a corrupt parked doc degrades to "nothing pending" (loud skip)
    ws2 = _gate_ws(tmp_path / "b")
    (ws2 / "runs" / "settlement-input-C-302.json").write_text(
        "{not-json", encoding="utf-8")
    rc = shim.process_event({"cwd": str(ws2)})
    capsys.readouterr()
    assert rc == 0


def test_stop_fail_open_settlement_read_still_runs_later_gates(
        tmp_path, monkeypatch, capsys):
    """A failed settlement read fails open WITHOUT short-circuiting the
    later Stop gates (NOTES_FAKE / SUMMARY_FAKE / terminal settlement)."""
    shim = _load_shim()
    ws = _gate_ws(tmp_path)
    cg = shim._load_judge()
    monkeypatch.setattr(cg, "settlements_pending_stop_block",
                        lambda _ws: -1)
    import summary_discriminator
    monkeypatch.setattr(summary_discriminator, "check",
                        lambda *_a, **_k: {"ok": False,
                                           "violations": ["synthetic"]})
    rc = shim.process_event({"cwd": str(ws)})
    out = capsys.readouterr().out
    assert rc == 7, (rc, out)
    assert "SUMMARY_FAKE" in out


def test_stop_missing_settlement_helper_fails_open_continues(
        tmp_path, monkeypatch, capsys):
    """A partial deploy whose scripts/completion_gate.py lacks the helper
    (AttributeError at the call site) must fail open without skipping
    the later Stop gates."""
    shim = _load_shim()
    ws = _gate_ws(tmp_path)
    cg = shim._load_judge()
    monkeypatch.delattr(cg, "settlements_pending_stop_block")
    import summary_discriminator
    monkeypatch.setattr(summary_discriminator, "check",
                        lambda *_a, **_k: {"ok": False,
                                           "violations": ["synthetic"]})
    rc = shim.process_event({"cwd": str(ws)})
    out = capsys.readouterr().out
    assert rc == 7, (rc, out)
    assert "SUMMARY_FAKE" in out


# ===================================================================== K5

def _budget_ws(tmp_path: Path, *, tripped: bool) -> Path:
    import event_loop
    import cost_input_capture as cic
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "facts" / "_INDEX.md").write_text("# _INDEX\n", encoding="utf-8")
    (ws / "claim_deps.yaml").write_text("depends_on: {}\n",
                                        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(yaml.safe_dump({"claims": [{
        "id": "C-1", "status": "OPEN", "statement": "plain open question",
        "evidence_tier_attempted": 0, "promotion_attempts": 0,
    }]}), encoding="utf-8")
    event_loop.register_listener(ws, session="f2-cost-t")
    if tripped:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        (ws / cic.COCKPIT_RATIO_REL).write_text(json.dumps({
            "ts": now, "machine_input_tokens": 3000,
            "analysis_input_tokens": 400, "analysis_output_tokens": 600,
            "analysis_total_tokens": 1000, "ratio": 3.0, "alarm": True,
        }), encoding="utf-8")
    return ws


def _dispatch_prompt(agent: str, version: int = 1) -> str:
    extra = ('"action_type": "static_re", "context_recipe": "facts_snapshot", '
             '"verification_mode": "static", "control": "continue"')
    return ('{"kunglao_dispatch": {"version": %d, "claim": "C-1", '
            '"tier": 1, "tools": ["Read"], "agent": "%s", '
            '"method_family": "static-decompile", %s}}\n'
            'facts-snapshot: 1 facts' % (version, agent, extra))


def test_tripped_cost_breaker_rejects_worker_but_admits_verifier_roles(
        tmp_path, monkeypatch, capsys):
    import worker_budget_sinks as sinks
    monkeypatch.delenv("KUNGLAO_COST_BREAKER", raising=False)
    monkeypatch.delenv("KUNGLAO_COST_BREAKER_K", raising=False)
    ws = _budget_ws(tmp_path, tripped=True)
    paths = {
        "workspace": str(ws), "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }
    rc = sinks.pre_check({"tool_input": {
        "name": "kunglao-worker", "description": "",
        "prompt": _dispatch_prompt("kunglao-worker")}}, paths)
    err = capsys.readouterr().err
    assert rc == 2 and "REJECT costbreaker" in err, (rc, err)

    for payload in (
        {"tool_input": {"subagent_type": "kunglao-redteam",
                        "description": "",
                        "prompt": _dispatch_prompt("kunglao-redteam")}},
        {"tool_input": {"name": "kunglao-settler", "description": "",
                        "prompt": _dispatch_prompt("kunglao-settler")}},
    ):
        rc = sinks.pre_check(payload, paths)
        out = capsys.readouterr()
        assert rc == 0, (payload, rc, out.err)


def test_nontripped_breaker_worker_dispatch_unchanged(tmp_path, monkeypatch):
    import worker_budget_sinks as sinks
    monkeypatch.delenv("KUNGLAO_COST_BREAKER", raising=False)
    ws = _budget_ws(tmp_path, tripped=False)
    paths = {
        "workspace": str(ws), "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }
    rc = sinks.pre_check({"tool_input": {
        "name": "kunglao-worker", "description": "",
        "prompt": _dispatch_prompt("kunglao-worker")}}, paths)
    assert rc == 0
