# -*- coding: utf-8 -*-
"""tests/test_dispatch_authority_r1b2.py — dispatch authority sinks to the
event looper (rc7 r1b2a).

Pins:
  - ``ACTION_SPACE = ("run_chain", "verify", "settle", "wait")`` and
    state-gated legality: verify is legal when a worker-finished claim
    awaits verification, settle when a verified claim awaits settlement,
    run_chain whenever a dispatchable claim exists (no slot cap — the
    Claude Code subagent mechanism owns concurrency);
  - relay steps are LOOP ACTIONS: a relay step maps to its action
    (continue -> run_chain, verify -> verify, settle -> settle) and the
    loop emits the dispatch event for each role;
  - the loop dispatch corridor: the red-team envelope is built from
    ``verifier_dispatch_view`` (blind slice — no priority_context /
    sibling surfaces), malformed envelopes and blind-context leaks are
    refused with a ``dispatch.rejected`` event;
  - settlement observation arm attribution extends to verify / settle
    through the row's ``action_type``;
  - the slot concept is retired: no ``KUNGLAO_DISPATCH_SLOTS``, no
    free_slots / worker_cap output, no slot-capacity refusal face, no
    slot monitor;
  - worker contract: executes the compiled plan, no chain continuation;
  - the thompson-policy state file is lock-guarded and merges concurrent
    observations.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import decide_face  # noqa: E402
import event_loop  # noqa: E402
from rlvr import loop_dispatch  # noqa: E402
from rlvr import rollout_chain as rc  # noqa: E402


# ---------------------------------------------------------------- fixtures

def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "OPEN", "family": "static-decompile"},
        ]}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "lane: malware\nprimary_questions:\n- id: pq-1\n  q: what\n",
        encoding="utf-8")
    return ws


def _open_chain(ws: Path, claim: str = "C-001") -> str:
    out = rc.open(ws, claim=claim, method_family="static-decompile",
                  action="dispatch", params=None, dispatch_id="d-1",
                  agent="kunglao-worker")
    assert out["appended"] is True, out
    return str(out["chain_id"])


def _worker_status(ws: Path, claim: str, word: str) -> None:
    (ws / "runs" / f"worker-status-{claim}.md").write_text(
        f"# worker\n\nstatus: {word}\n", encoding="utf-8")


def _set_claim_status(ws: Path, claim: str, status: str) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": claim, "status": status, "family": "static-decompile"},
        ]}), encoding="utf-8")


def _events(ws: Path) -> list[dict]:
    path = ws / "runs" / ".event-loop.json"
    if not path.is_file():
        return []
    doc = json.loads(path.read_text(encoding="utf-8"))
    return list(doc.get("events") or [])


def _log_rows(ws: Path) -> list[dict]:
    rows: list[dict] = []
    for p in sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl")):
        rows += [json.loads(ln) for ln in p.read_text(encoding="utf-8")
                 .splitlines() if ln.strip()]
    return rows


# -------------------------------------------- action space + legality

def test_action_space_carries_the_four_lifecycle_arms():
    assert event_loop.ACTION_SPACE == ("run_chain", "verify", "settle",
                                       "wait")
    assert set(event_loop.ACTIONS) == set(event_loop.ACTION_SPACE)


def test_legal_is_state_gated_without_slots():
    policy = event_loop.ThompsonPolicy(seed=1)
    assert policy.legal({"dispatchable": 0}) == ["wait"]
    # a dispatchable claim makes run_chain legal even with many workers
    # active — no slot capacity is consulted
    legal = policy.legal({"dispatchable": 1, "workers_active": 9})
    assert "run_chain" in legal and "wait" in legal
    assert "verify" not in legal and "settle" not in legal
    assert "verify" in policy.legal({"dispatchable": 0,
                                     "verify_ready": True})
    assert "settle" in policy.legal({"dispatchable": 0,
                                     "settle_ready": True})


def test_snapshot_exposes_the_relay_state_and_ready_flags(tmp_path):
    ws = _ws(tmp_path)
    _open_chain(ws)
    _worker_status(ws, "C-001", "in-progress")
    snap = event_loop.LoopState(ws).snapshot()
    assert snap["relay_step"] == "continue"
    assert snap["verify_ready"] is False and snap["settle_ready"] is False
    _worker_status(ws, "C-001", "done")
    snap = event_loop.LoopState(ws).snapshot()
    assert snap["relay_step"] == "verify" and snap["verify_ready"] is True
    _set_claim_status(ws, "C-001", "PROVEN")
    snap = event_loop.LoopState(ws).snapshot()
    assert snap["relay_step"] == "settle" and snap["settle_ready"] is True


# ------------------------------------------------------- role rotation

def test_role_rotation_by_loop(tmp_path):
    """worker finished -> loop's next action is verify (redteam dispatch);
    verification recorded -> loop's next action is settle (settler
    dispatch). Dispatch events carry the role identity and the loop actor."""
    ws = _ws(tmp_path)
    _open_chain(ws)
    _worker_status(ws, "C-001", "done")
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    executors = event_loop._resolve_action_executors(event_loop.ACTIONS)

    assert event_loop._decision_step(ws, state, policy, executors) is None
    launches = [e for e in _events(ws)
                if e.get("kind") == "dispatch.launched"]
    assert launches, "the loop must emit the verify dispatch event"
    detail = launches[-1]["detail"]
    assert detail["agent"] == "kunglao-redteam"
    assert detail["action_type"] == "verify"
    rows = [r for r in _log_rows(ws)
            if r.get("actor") == "event_loop" and r.get("action") == "dispatch"]
    assert any("kunglao-redteam" in json.dumps(r, ensure_ascii=False)
               for r in rows)

    # verification recorded (claim terminal) -> the relay action is settle
    _set_claim_status(ws, "C-001", "PROVEN")
    assert event_loop._decision_step(ws, state, policy, executors) is None
    launches = [e for e in _events(ws)
                if e.get("kind") == "dispatch.launched"]
    assert len(launches) >= 2
    detail = launches[-1]["detail"]
    assert detail["agent"] == "kunglao-settler"
    assert detail["action_type"] == "settle"


def test_relay_continue_stays_run_chain(tmp_path):
    ws = _ws(tmp_path)
    _open_chain(ws)
    _worker_status(ws, "C-001", "in-progress")
    state = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    executors = event_loop._resolve_action_executors(event_loop.ACTIONS)
    assert event_loop._decision_step(ws, state, policy, executors) is None
    launches = [e for e in _events(ws)
                if e.get("kind") == "dispatch.launched"]
    assert launches and launches[-1]["detail"]["agent"] == "kunglao-worker"
    assert launches[-1]["detail"]["action_type"] == "dispatch"


# ------------------------------------------------- loop dispatch corridor

def test_redteam_envelope_uses_verifier_dispatch_view(tmp_path):
    ws = _ws(tmp_path)
    _open_chain(ws)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.verifier("C-001")
    env = attempt.envelope
    assert env["agent"] == "kunglao-redteam"
    assert env["action_type"] == "verify"
    import dispatch_context
    view = dispatch_context.verifier_dispatch_view(ws, "C-001")
    assert env["blind_slice"] == view
    blob = json.dumps(env, ensure_ascii=False)
    assert "priority_context" not in env
    assert "sibling_claims" not in env
    assert "priority_context" not in blob
    assert attempt.blind is True


def test_worker_envelope_is_the_single_track_compiled_envelope(tmp_path):
    ws = _ws(tmp_path)
    plan = {
        "decision_id": "cd-1", "claim": "C-001",
        "family": "static-decompile", "signature": "sig",
        "selection": {"candidates": {}, "reference_ranking": ["C-001"]},
        "decision_context": {"schema": "decision-context-slice/1"},
    }
    attempt = loop_dispatch.LoopDispatcher(ws).worker(plan)
    env = attempt.envelope
    assert env["agent"] == "kunglao-worker"
    assert env["action_type"] == "dispatch"
    assert env["claim"] == "C-001"
    assert "read_targets" in env
    assert attempt.blind is False


def test_corridor_refuses_malformed_read_targets(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.verifier("C-001")
    broken_env = {k: v for k, v in attempt.envelope.items()
                  if k != "read_targets"}
    broken = loop_dispatch.DispatchAttempt(
        role=attempt.role, claim=attempt.claim, agent=attempt.agent,
        action_type=attempt.action_type, envelope=broken_env,
        prompt=json.dumps({"kunglao_dispatch": broken_env}),
        source=attempt.source, blind=True)
    receipt = dispatcher.dispatch(broken)
    assert receipt["dispatched"] is False
    assert "read_targets" in receipt["reason"]
    kinds = [e.get("kind") for e in _events(ws)]
    assert "dispatch.launched" not in kinds
    assert "dispatch.rejected" in kinds


def test_corridor_refuses_blind_context_leak(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.verifier("C-001")
    leaked_env = dict(attempt.envelope)
    leaked_env["priority_context"] = {"top": "C-001"}
    leaked = loop_dispatch.DispatchAttempt(
        role=attempt.role, claim=attempt.claim, agent=attempt.agent,
        action_type=attempt.action_type, envelope=leaked_env,
        prompt=json.dumps({"kunglao_dispatch": leaked_env}),
        source=attempt.source, blind=True)
    receipt = dispatcher.dispatch(leaked)
    assert receipt["dispatched"] is False


def test_corridor_admits_the_verifier_envelope(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    receipt = dispatcher.dispatch(dispatcher.verifier("C-001"))
    assert receipt["dispatched"] is True
    kinds = [e.get("kind") for e in _events(ws)]
    assert "dispatch.launched" in kinds


# ------------------------------------------- observation arm attribution

def test_observation_attribution_extends_to_verify_and_settle():
    obs = event_loop._observation_of("settle.appended", {
        "row": {"credit": 1.0, "credit_kind": "a1_reward",
                "method_family": "static-decompile", "action_type": "verify"}})
    assert obs == ("verify", 1.0)
    obs = event_loop._observation_of("settle.appended", {
        "row": {"credit": -0.5, "credit_kind": "signed_step",
                "method_family": "static-decompile", "action_type": "settle"}})
    assert obs == ("settle", -0.5)
    obs = event_loop._observation_of("settle.appended", {
        "row": {"credit": 0.5, "credit_kind": "a1_reward",
                "method_family": "static-decompile", "action_type": "dispatch"}})
    assert obs == ("run_chain", 0.5)
    obs = event_loop._observation_of("credit.clawback", {
        "arm": "verify", "credit": -0.25})
    assert obs == ("verify", -0.25)


def test_settlement_receipt_carries_action_type(tmp_path):
    from rlvr import settlement_feed as sf
    row = {"claim": "C-001", "credit": 0.5, "credit_kind": "a1_reward",
           "method_family": "static-decompile", "action_type": "verify"}
    receipt = sf._receipt(row)
    assert receipt.get("action_type") == "verify"


# ---------------------------------------------------- decide face relay

def test_decide_relay_verify_and_settle_arms_have_distinct_rc(tmp_path):
    ws = _ws(tmp_path)
    _open_chain(ws)
    _worker_status(ws, "C-001", "done")
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "event_loop.py"),
         str(ws), "decide", "--seed", "1"],
        capture_output=True, text=True, timeout=180)
    assert r.returncode == 15, (r.stdout, r.stderr)
    assert "verify" in r.stdout
    _set_claim_status(ws, "C-001", "PROVEN")
    _worker_status(ws, "C-001", "in-progress")  # refs stay non-empty
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "event_loop.py"),
         str(ws), "decide", "--seed", "1"],
        capture_output=True, text=True, timeout=180)
    assert r.returncode == 16, (r.stdout, r.stderr)
    assert "settle" in r.stdout


# ------------------------------------------------------- slot retirement

def test_slot_switch_and_capacity_face_are_gone():
    import runtime_switches
    assert "KUNGLAO_DISPATCH_SLOTS" not in runtime_switches.SWITCHES
    import worker_budget_gates
    import worker_budget_sinks
    assert not hasattr(worker_budget_gates, "check_workers_lt_3")
    assert not hasattr(worker_budget_gates, "MAX_WORKERS")
    assert "workers" not in worker_budget_sinks.REJECT_FIXES
    assert not (ROOT / "scripts" / "slot_monitor.py").exists()


def test_no_slot_semantics_in_the_state_machine_and_dispatch():
    cc = (ROOT / "scripts" / "convergence_check.py").read_text(
        encoding="utf-8")
    for token in ("free_slots", "WORK_AND_FREE_SLOT",
                  "PARTIALS_AND_FREE_SLOT", "WORK_NO_FREE_SLOT",
                  "WORKER_CAP", "worker_cap"):
        assert token not in cc, f"slot residue in convergence_check: {token}"
    el = (ROOT / "scripts" / "event_loop.py").read_text(encoding="utf-8")
    assert "KUNGLAO_DISPATCH_SLOTS" not in el
    assert "free_slots" not in el


def test_three_active_workers_no_longer_saturate_dispatch(tmp_path):
    import convergence_check as cc
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-1", "status": "OPEN", "answers_question": "pq-1"}]}),
        encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n- id: pq-1\n  q: x\n", encoding="utf-8")
    for i in range(3):
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / f"worker-status-w{i}.md").write_text(
            "[00:00] step | status: in-progress\n", encoding="utf-8")
    out = cc.decide(ws)
    assert out["decision"] == "DISPATCH", out
    assert "free_slots" not in out and "worker_cap" not in out


def test_verify_stale_fires_with_workers_active(tmp_path):
    import convergence_check as cc
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": []}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n- id: pq-1\n  q: x\n", encoding="utf-8")
    (ws / "facts").mkdir()
    (ws / "facts" / "_INDEX.md").write_text(
        "# facts\nF001 | PARTIAL | C-1 | needs verification\n",
        encoding="utf-8")
    (ws / "facts" / "F001-x.md").write_text(
        "---\nid: F001-x\ncreated: 2020-01-01\n---\nbody\n",
        encoding="utf-8")
    for i in range(3):
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / f"worker-status-w{i}.md").write_text(
            "[00:00] step | status: in-progress\n", encoding="utf-8")
    out = cc.decide(ws)
    assert out["decision"] == "DISPATCH_VERIFIER", out


# --------------------------------------------------------- worker contract

def test_worker_contract_executes_the_compiled_plan_without_continuation():
    text = (ROOT / "agents" / "kunglao-worker.md").read_text(
        encoding="utf-8")
    low = text.lower()
    assert "close one chain" not in low
    assert "read the relay handoff" not in low
    assert "relay handoff" not in low
    assert "compiled plan" in low or "compiled product" in low

def test_worker_contract_excludes_verifier_control_plane_sources():
    text = (ROOT / "agents" / "kunglao-worker.md").read_text(
        encoding="utf-8")
    low = text.lower()
    assert "kunglao-verify.py" in low
    assert "verifier" in low and "exclude" in low or "never read" in low


# -------------------------------------------------- policy state locking

def test_policy_state_file_is_lock_guarded_and_merges(tmp_path):
    ws = _ws(tmp_path)
    store = decide_face.PolicyStateFile(ws)
    with store.locked() as acquired:
        assert acquired is True
        # a second acquisition inside the held lock refuses to acquire
        assert store.try_lock(timeout=0.05) is None
    p1 = event_loop.ThompsonPolicy(seed=1)
    p1._decide_seen = []
    p2 = event_loop.ThompsonPolicy(seed=2)
    p2._decide_seen = []
    decide_face.PolicyStateFile(ws).save(p1, [])
    # a stale in-memory policy observing one credit must merge with the
    # file, never clobber the stored posterior
    p1.observe("run_chain", 1.0)
    decide_face.PolicyStateFile(ws).save(p1, [])
    decide_face.observe_and_persist(ws, p2, ("verify", 1.0))
    loaded, _seen = decide_face.PolicyStateFile(ws).load(seed=None)
    assert loaded.observations == 2
    assert loaded.alpha["run_chain"] > 1.0
    assert loaded.alpha["verify"] > 1.0


# ------------------------------------------------ corridor edge branches

def _attempt_from(dispatcher, env, *, role="verifier", claim="C-001",
                  blind=True):
    return loop_dispatch.DispatchAttempt(
        role=role, claim=claim, agent=str(env.get("agent") or ""),
        action_type=str(env.get("action_type") or ""),
        envelope=env, prompt=json.dumps({"kunglao_dispatch": env}),
        source="test", blind=blind)


def test_corridor_refuses_unparseable_envelope(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = loop_dispatch.DispatchAttempt(
        role="verifier", claim="C-001", agent="kunglao-redteam",
        action_type="verify", envelope={}, prompt="not a dispatch envelope",
        source="test", blind=True)
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is False
    assert "unparseable" in receipt["reason"]


def test_corridor_refuses_claim_mismatch(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    base = dispatcher.verifier("C-002")
    mismatched = loop_dispatch.DispatchAttempt(
        role="verifier", claim="C-001", agent=base.agent,
        action_type=base.action_type, envelope=base.envelope,
        prompt=base.prompt, source="test", blind=True)
    receipt = dispatcher.dispatch(mismatched)
    assert receipt["dispatched"] is False
    assert "claim" in receipt["reason"]


def test_corridor_refuses_forbidden_mcp_tool(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    env = dict(dispatcher.verifier("C-001").envelope)
    env["tools"] = ["mcp__external__tool"]
    receipt = dispatcher.dispatch(
        _attempt_from(dispatcher, env))
    assert receipt["dispatched"] is False
    assert "mcp_prefix" in receipt["reason"]


def test_corridor_refuses_verifier_blind_slice_tamper(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    env = dict(dispatcher.verifier("C-001").envelope)
    env["blind_slice"] = {"claim_id": "C-001", "tampered": True}
    receipt = dispatcher.dispatch(_attempt_from(dispatcher, env))
    assert receipt["dispatched"] is False
    assert "blind_slice" in receipt["reason"]


def test_worker_envelope_from_compiled_plan_doc_and_file(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    inner = {"version": 2, "claim": "C-001", "tier": 1,
             "action_type": "dispatch", "agent": "kunglao-worker",
             "context_recipe": "facts_snapshot",
             "verification_mode": "none", "control": "continue",
             "method_family": "static-decompile",
             "read_targets": loop_dispatch.BLIND_READ_TARGETS_OPT_OUT}
    doc = {"actions": [{"seq": 1, "envelope": inner}]}
    got = dispatcher.worker(doc)
    assert got.envelope["claim"] == "C-001"
    assert got.agent == "kunglao-worker"
    # the chain-plan file path (decision id only)
    plan_dir = ws / "runs" / "chain-plan"
    plan_dir.mkdir(parents=True)
    (plan_dir / "cd-filed.yaml").write_text(
        yaml.safe_dump({"actions": [{"seq": 1, "envelope": inner}]}),
        encoding="utf-8")
    got2 = dispatcher.worker({"claim": "C-001", "decision_id": "cd-filed"})
    assert got2.envelope["claim"] == "C-001"
    assert got2.new_chain is True


def test_worker_transaction_commits_the_claim_and_opens_the_chain(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.worker(
        {"claim": "C-001", "family": "static-decompile",
         "decision_id": "cd-1"})
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is True
    assert receipt["dispatch_id"]
    reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8"))
    assert reg["claims"][0]["status"] == "IN_PROGRESS"
    ledger = (ws / "runs" / "dispatch-ledger.jsonl").read_text(
        encoding="utf-8")
    assert "C-001" in ledger
    chains = rc.chains(ws, status="open")
    assert chains and chains[0]["claim"] == "C-001"
    assert chains[0].get("decision_id") == "cd-1"
    from rlvr import q_cells
    rows = q_cells.JSONLQStore(ws).observations()
    pending = [r for r in rows if r.get("source") == "dispatch"
               and r.get("claim") == "C-001"]
    assert pending and pending[-1].get("action_type") == "dispatch"


def test_transaction_refuses_a_missing_claim(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.worker(
        {"claim": "C-404", "family": "static-decompile"})
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is False
    assert "dispatch transaction refused" in receipt["reason"]
    kinds = [e.get("kind") for e in _events(ws)]
    assert "dispatch.launched" not in kinds
    assert "dispatch.rejected" in kinds


def test_relay_continue_plan_opens_no_second_chain(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    first = dispatcher.worker({"claim": "C-001",
                               "family": "static-decompile",
                               "decision_id": "cd-1"})
    assert dispatcher.dispatch(first)["dispatched"] is True
    assert len(rc.chains(ws, status="open")) == 1
    relay_plan = {"rollout_id": "rl-1", "claim": "C-001",
                  "family": "static-decompile", "step": "continue"}
    second = dispatcher.worker(relay_plan)
    assert second.new_chain is False
    dispatcher.dispatch(second)  # claim is IN_PROGRESS -> transaction refuses
    assert len(rc.chains(ws, status="open")) == 1


# -------------------------------------------- envelope shape + defaults

def test_worker_envelope_fills_v2_defaults_from_a_sparse_plan(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    got = dispatcher.worker(
        {"claim": "C-001",
         "actions": [{"seq": 1, "envelope": {"claim": "C-001"}}]})
    env = got.envelope
    assert env["version"] == 2 and env["claim"] == "C-001"
    assert env["tier"] == 1
    assert env["action_type"] == "dispatch"
    assert env["agent"] == "kunglao-worker"
    assert env["context_recipe"] == "facts_snapshot"
    assert env["verification_mode"] == "none"
    assert env["control"] == "continue"
    assert got.role == "worker" and got.source == "chain-plan"
    assert got.blind is False and got.new_chain is True
    assert got.claim == "C-001"
    assert json.loads(got.prompt) == {"kunglao_dispatch": env}
    # the plan claim wins when the envelope carries a different one
    got3 = dispatcher.worker(
        {"claim": "C-002", "actions": [{"envelope": {"claim": "C-999"}}]})
    assert got3.claim == "C-002"
    # no plan claim -> the envelope claim is the claim
    got2 = dispatcher.worker(
        {"actions": [{"seq": 1, "envelope": {"claim": "C-009"}}]})
    assert got2.claim == "C-009" and got2.envelope["claim"] == "C-009"


def test_verifier_and_settler_envelopes_carry_the_full_v2_tuple(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    v = dispatcher.verifier("C-001", "static-decompile")
    s = dispatcher.settler("C-001", "static-decompile")
    rows = ((v, "verifier", "verify", "kunglao-redteam", "red_team"),
            (s, "settler", "settle", "kunglao-settler", "none"))
    for attempt, role, action_type, agent, mode in rows:
        env = attempt.envelope
        assert env["version"] == 2
        assert env["claim"] == "C-001"
        assert env["tier"] == 1
        assert env["action_type"] == action_type
        assert env["agent"] == agent
        assert env["context_recipe"] == "facts_snapshot"
        assert env["verification_mode"] == mode
        assert env["control"] == "continue"
        assert env["method_family"] == "static-decompile"
        assert str(env["read_targets"]).startswith("none (reasoning:")
        assert attempt.role == role
        assert attempt.agent == agent
        assert attempt.action_type == action_type
        assert attempt.family == "static-decompile"
        assert attempt.blind is True
        assert json.loads(attempt.prompt) == {"kunglao_dispatch": env}
    # without a family the key is absent
    assert "method_family" not in dispatcher.verifier("C-001").envelope
    assert "method_family" not in dispatcher.settler("C-001").envelope


def test_corridor_refuses_envelope_not_a_mapping(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = loop_dispatch.DispatchAttempt(
        role="worker", claim="C-001", agent="kunglao-worker",
        action_type="dispatch", envelope=None, prompt="", source="test",
        blind=False)
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is False
    assert "not a mapping" in receipt["reason"]


def test_corridor_refuses_when_hooks_lib_unavailable(tmp_path, monkeypatch):
    import _hooks_path
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)

    def _boom():
        raise ImportError("hooks lib gone")

    monkeypatch.setattr(_hooks_path, "load_hooks_lib", _boom)
    verdict = dispatcher.gate.check(dispatcher.verifier("C-001"))
    assert verdict.ok is False
    assert "hooks lib unavailable" in verdict.reason


# -------------------------------------------- transaction observability

def test_worker_dispatch_pins_transaction_ledger_chain_and_observation(
        tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.worker({"claim": "C-001",
                                 "family": "static-decompile",
                                 "decision_id": "cd-1"})
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is True
    assert receipt["reason"] is None
    assert receipt["role"] == "worker"
    assert receipt["agent"] == "kunglao-worker"
    assert receipt["action_type"] == "dispatch"
    did = receipt["dispatch_id"]
    assert did
    lines = (ws / "runs" / "dispatch-ledger.jsonl").read_text(
        encoding="utf-8").splitlines()
    rows = [json.loads(ln) for ln in lines if ln.strip()]
    assert [r["state"] for r in rows] == ["dispatched", "committed"]
    assert all(r["claim"] == "C-001" for r in rows)
    assert all(r["actor"] == "event_loop" for r in rows)
    assert all(r["dispatch_id"] == did for r in rows)
    launched = [e for e in _events(ws)
                if e.get("kind") == "dispatch.launched"][-1]
    assert launched["detail"] == {
        "task": "C-001", "agent": "kunglao-worker",
        "action_type": "dispatch", "role": "worker", "blind": False,
        "source": "chain-plan"}
    chain = rc.chains(ws, status="open")[0]
    assert chain["claim"] == "C-001"
    assert chain["family"] == "static-decompile"
    assert chain["agent"] == "kunglao-worker"
    assert chain.get("decision_id") == "cd-1"
    from rlvr import q_cells
    obs_rows = q_cells.JSONLQStore(ws).observations()
    obs = [r for r in obs_rows if r.get("source") == "dispatch"][-1]
    assert obs["claim"] == "C-001"
    assert obs["agent"] == "kunglao-worker"
    assert obs["action_type"] == "dispatch"
    assert obs["method_family"] == "static-decompile"
    assert obs["dispatch_id"] == did


def test_verifier_and_settler_dispatch_land_role_observations(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    v = dispatcher.verifier("C-001", "static-decompile")
    rv = dispatcher.dispatch(v)
    assert rv["dispatched"] is True and rv["role"] == "verifier"
    s = dispatcher.settler("C-001", "static-decompile")
    rs = dispatcher.dispatch(s)
    assert rs["dispatched"] is True and rs["role"] == "settler"
    lines = (ws / "runs" / "dispatch-ledger.jsonl").read_text(
        encoding="utf-8").splitlines()
    rows = [json.loads(ln) for ln in lines if ln.strip()]
    assert [r["state"] for r in rows] == ["dispatched", "verifier",
                                          "dispatched", "verifier"]
    from rlvr import q_cells
    obs_rows = q_cells.JSONLQStore(ws).observations()
    by_kind = {r.get("action_type"): r for r in obs_rows
               if r.get("source") == "dispatch"}
    assert by_kind["verify"]["agent"] == "kunglao-redteam"
    assert by_kind["settle"]["agent"] == "kunglao-settler"
    assert by_kind["verify"]["method_family"] == "static-decompile"
    # the claim register is untouched by a verifier-role dispatch
    reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8"))
    assert reg["claims"][0]["status"] == "OPEN"


def test_worker_without_family_opens_no_chain(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.worker(
        {"claim": "C-001",
         "actions": [{"envelope": {
             "claim": "C-001",
             "read_targets": loop_dispatch.BLIND_READ_TARGETS_OPT_OUT}}]})
    assert attempt.family == ""
    receipt = dispatcher.dispatch(attempt)
    assert receipt["dispatched"] is True
    assert rc.chains(ws) == []


def test_invalid_chain_plan_file_falls_back_to_the_compiler(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    plan_dir = ws / "runs" / "chain-plan"
    plan_dir.mkdir(parents=True)
    (plan_dir / "cd-bad.yaml").write_text("::not: [yaml", encoding="utf-8")
    got = dispatcher.worker({"claim": "C-001", "family": "static-decompile",
                             "decision_id": "cd-bad"})
    assert got.envelope["claim"] == "C-001"
    (plan_dir / "cd-list.yaml").write_text("- just\n- a list\n",
                                           encoding="utf-8")
    got2 = dispatcher.worker({"claim": "C-001",
                              "family": "static-decompile",
                              "decision_id": "cd-list"})
    assert got2.envelope["claim"] == "C-001"


def test_refuse_event_detail_carries_the_role_identity(tmp_path):
    ws = _ws(tmp_path)
    dispatcher = loop_dispatch.LoopDispatcher(ws)
    attempt = dispatcher.verifier("C-001")
    broken_env = {k: v for k, v in attempt.envelope.items()
                  if k != "read_targets"}
    broken = loop_dispatch.DispatchAttempt(
        role="verifier", claim="C-001", agent=attempt.agent,
        action_type=attempt.action_type, envelope=broken_env,
        prompt=json.dumps({"kunglao_dispatch": broken_env}),
        source="verifier_dispatch_view", blind=True)
    receipt = dispatcher.dispatch(broken)
    assert receipt["dispatched"] is False
    rejected = [e for e in _events(ws)
                if e.get("kind") == "dispatch.rejected"][-1]
    detail = rejected["detail"]
    assert detail["task"] == "C-001"
    assert detail["agent"] == "kunglao-redteam"
    assert detail["action_type"] == "verify"
    assert detail["role"] == "verifier"
    assert detail["reason"] == receipt["reason"]
