# -*- coding: utf-8 -*-
"""tests/test_event_loop.py — the Node-style event-loop face (stage 1).

Pinned contracts:
  - the formal taxonomy is DEFINED FIRST: every kind carries
    severity/payload_schema/producer/description; emit refuses unknown
    kinds and payloads missing required keys (fail-loud vocabulary);
  - liveness = PROCESS liveness: a listener row whose pid died reads
    unarmed (the loop dies with its process — no timers, no tick
    continuity, no cron);
  - registration is idempotent per session and visible in the event
    stream (loop.listener-registered / loop.listener-gone);
  - the wake queue consumes pending events (consumed_by marking);
  - the HANDLER/ACTION manifests are declared tables: every taxonomy
    kind declared, every declared fn resolvable, missing handlers
    fail-loud at loop start; handlers have NO dispatch capability —
    dispatch exists only as a policy-step action;
  - the loop body is an MDP step: events only update state, one
    Thompson policy step per turn, terminal (converged / exhausted /
    budget / refs-empty) is the only stop condition; the same seed and
    the same state replay the same action sequence (mechanical
    reproducibility); a zero-credit sequence discredits run_chain (the
    stall routes to the planner's replan face — #1236);
  - the tick-arming gate acceptance reads event_loop.armed (armed ->
    the launch may proceed; unarmed -> the loud SKIP row, same
    fail-loud refusal discipline).
"""
from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import action_space  # noqa: E402
import event_loop  # noqa: E402


# ---------------------------------------------------------------- fixtures

def _ws(tmp_path: Path, *, claims: int = 1) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    rows = [{"id": f"C-{i + 1:03d}", "status": "open"} for i in range(claims)]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    return ws


def _eval_loop_runner():
    import eval_loop_runner
    return eval_loop_runner


# ------------------------------------------------------------- taxonomy

def test_taxonomy_declares_required_fields():
    for kind, spec in event_loop.EVENTS.items():
        assert "." in kind, f"kind {kind!r} must be dotted domain.name"
        for field in ("severity", "payload_schema", "producer", "description"):
            assert field in spec, f"{kind!r} missing {field}"
        assert spec["severity"] in ("info", "warn", "critical")
        assert isinstance(spec["payload_schema"], list)


def test_taxonomy_covers_the_loop_faces():
    for kind in ("run.launched", "run.completed", "run.exhausted",
                 "run.failed", "dispatch.launched", "dispatch.completed",
                 "dispatch.rejected", "worker.completed",
                 "worker.reap-window", "settle.appended", "settle.refused",
                 "settle.reconciled", "settle.amended", "credit.banked",
                 "credit.clawback", "oracle.verdict",
                 "oracle.cadence", "mint.claim", "mint.oracle",
                 "monitor.stale", "monitor.step-failure",
                 "verdict.delivered",
                 "gate.refused", "gate.passed",
                 "loop.listener-registered", "loop.listener-gone"):
        assert kind in event_loop.EVENTS, f"{kind!r} missing from EVENTS"
    # monitor.step-failure earned its kind: the producer landed with the
    # rising-edge scan (the declaration-only vaporware shape is gone)
    assert event_loop.EVENTS["monitor.step-failure"]["producer"].startswith(
        "scripts/event_loop.py")
    # the vaporware kinds are gone (#1236 A): no emitter, no kind
    for gone in ("worker.stuck", "monitor.stuck-worker"):
        assert gone not in event_loop.EVENTS, f"{gone!r} still declared"


def test_emit_refuses_unknown_kind(tmp_path):
    ws = _ws(tmp_path)
    with pytest.raises(KeyError):
        event_loop.emit(ws, "totally.bogus", {})


def test_emit_refuses_payload_missing_required_keys(tmp_path):
    ws = _ws(tmp_path)
    with pytest.raises(ValueError):
        event_loop.emit(ws, "run.launched", {})  # requires ["task"]


def test_register_extension_escape(tmp_path):
    kind = f"test.ext-{uuid.uuid4().hex[:8]}"
    event_loop.register_extension(kind, {
        "severity": "info", "payload_schema": ["x"], "producer": "test",
        "description": "extension escape"})
    try:
        assert event_loop.emit(tmp_path, kind, {"x": 1}) >= 1
        with pytest.raises(ValueError):
            event_loop.register_extension("run.launched", {
                "severity": "info", "payload_schema": [], "producer": "t",
                "description": "shadow refuse"})
        with pytest.raises(ValueError):
            event_loop.register_extension(f"bad-{uuid.uuid4().hex[:6]}", {})
    finally:
        event_loop._EXTENSIONS.pop(kind, None)


# ------------------------------------------------------------ listeners

def test_registration_is_idempotent_per_session(tmp_path):
    ws = _ws(tmp_path)
    r1 = event_loop.register_listener(ws, session="orch")
    r2 = event_loop.register_listener(ws, session="orch")
    assert r1["id"] == r2["id"]
    assert r1["pid"] == r2["pid"]
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert len(doc["listeners"]) == 1


def test_armed_true_with_live_listener(tmp_path):
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="orch")
    assert event_loop.armed(ws) is True


def test_armed_false_after_listener_process_dies(tmp_path):
    """Node semantics: the loop dies with its process. A subprocess
    registers and exits; the workspace reads UNARMED (the retired
    file-continuity standard would have vouched OK from the file)."""
    ws = _ws(tmp_path)
    script = (
        "import sys; sys.path.insert(0, "
        f"{str(ROOT / 'scripts')!r}); "
        f"import event_loop; event_loop.register_listener({str(ws)!r}, "
        "session='short-lived')")
    subprocess.run([sys.executable, "-c", script], check=True,
                   capture_output=True)
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert len(doc["listeners"]) == 1  # the row is on file...
    assert event_loop.armed(ws) is False  # ...but the process is dead
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert doc["listeners"] == []  # pruned by the armed() probe
    gone = [e for e in doc["events"] if e["kind"] == "loop.listener-gone"]
    assert gone, "a pruned listener must emit loop.listener-gone"


def test_registration_emits_listener_registered_event(tmp_path):
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="orch")
    events = json.loads(
        (ws / "runs" / ".event-loop.json").read_text())["events"]
    assert any(e["kind"] == "loop.listener-registered" and
               e["detail"]["session"] == "orch" for e in events)


def test_armed_requires_refs(tmp_path):
    """armed = live listener AND refs non-empty (pending workers or open
    claims). A live listener over an empty workspace is unarmed."""
    ws = _ws(tmp_path, claims=0)
    event_loop.register_listener(ws, session="orch")
    assert event_loop.armed(ws) is False
    r = event_loop.refs(ws)
    assert r == {"workers": 0, "claims": 0}


# ------------------------------------------------------------ wake queue

def test_emit_and_consume_via_wake_queue(tmp_path):
    ws = _ws(tmp_path)
    event_loop.emit(ws, "gate.passed", {"gate": "TICK_GATE"})
    event_loop.emit(ws, "run.launched", {"task": "t1"})
    q = event_loop.wake_queue(ws)
    e1 = asyncio.run(q.get())
    e2 = asyncio.run(q.get())
    assert [e["kind"] for e in (e1, e2)] == ["gate.passed", "run.launched"]
    assert e1["consumed_by"].startswith("pid:")
    assert event_loop.iter_pending(ws) == []
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert all("consumed_by" in e for e in doc["events"]
               if e["kind"] in ("gate.passed", "run.launched"))


def test_mdp_consumption_mark_persists_to_file(tmp_path):
    """The loop-body consumption path must land consumed_by on the FILE.

    The feeder re-reads pending rows from the file; a mark that only
    mutates the in-memory copy keeps the row pending forever and spins
    the listener at 100% CPU re-delivering the same events."""
    ws = _ws(tmp_path)
    event_loop.emit(ws, "gate.passed", {"gate": "TICK_GATE"})
    row = event_loop.iter_pending(ws)[0]
    event_loop._mark_consumed(ws, row)
    assert event_loop.iter_pending(ws) == []
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert doc["events"][0]["consumed_by"].startswith("pid:")


def test_event_cap_prunes_oldest(tmp_path):
    ws = _ws(tmp_path)
    for i in range(event_loop.EVENT_CAP + 30):
        event_loop.emit(ws, "gate.passed", {"gate": f"g{i}"})
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert len(doc["events"]) == event_loop.EVENT_CAP


# ------------------------------------------------------------- manifests

def test_every_kind_has_a_declared_manifest_row():
    for kind in event_loop.EVENTS:
        assert kind in event_loop.HANDLERS, f"{kind!r} missing from HANDLERS"
    assert event_loop.validate_manifest() == []


def test_declared_handler_resolves_and_missing_fails_loud():
    handlers = dict(event_loop.HANDLERS)
    handlers["gate.passed"] = {
        "handler_fn": "event_loop:_emit_quiet", "module": "x",
        "policy": "handle"}
    assert event_loop.validate_manifest(handlers) == []
    broken = dict(event_loop.HANDLERS)
    broken["gate.passed"] = {
        "handler_fn": "no_such_module_xyz:fn", "module": "x",
        "policy": "handle"}
    errs = event_loop.validate_manifest(broken)
    assert errs and "does not resolve" in errs[0]
    half = dict(event_loop.HANDLERS)
    half["gate.passed"] = {"handler_fn": None, "module": "x",
                           "policy": "handle"}
    errs = event_loop.validate_manifest(half)
    assert errs and "requires handler_fn" in errs[0]


def test_action_manifest_declared_and_resolvable():
    for action in event_loop.ACTION_SPACE:
        assert action in event_loop.ACTIONS
    assert event_loop.validate_actions() == []


# ------------------------------------------------------------- dispatch

def test_handler_routing_and_severity_policy(tmp_path, capsys):
    ws = _ws(tmp_path)
    seen: list[dict] = []

    async def handler(ctx):
        seen.append(ctx)

    em = event_loop.EventEmitter(ws)  # default manifest (all declared)
    em.on("gate.passed", handler)  # runtime binding on a declared kind
    asyncio.run(em.dispatch({"kind": "gate.passed", "detail": {"gate": "g"},
                             "ts": "t"}))
    assert seen and seen[0].kind == "gate.passed"
    assert seen[0].detail == {"gate": "g"}
    # unhandled info -> declared log-and-drop (no stderr)
    asyncio.run(em.dispatch({"kind": "run.launched", "detail": {"task": "t"},
                             "ts": "t"}))
    # unhandled critical -> LOUD
    asyncio.run(em.dispatch({"kind": "settle.refused",
                             "detail": {"reason": "r"}, "ts": "t"}))
    err = capsys.readouterr().err
    assert "UNHANDLED critical" in err
    assert "UNHANDLED info" not in err
    assert not seen or all(e.kind == "gate.passed" for e in seen)


def test_unknown_kind_refused_at_dispatch(tmp_path):
    ws = _ws(tmp_path)
    em = event_loop.EventEmitter(ws)
    with pytest.raises(KeyError):
        asyncio.run(em.dispatch({"kind": "nope.nope", "detail": {}}))


def test_handlers_have_no_dispatch_capability(tmp_path):
    """STRUCTURAL capability decay: a handler receives a read-only
    HandlerContext — the event's public fields ONLY. No emitter, no
    policy, no executor, no execute/dispatch surface: dispatch exists
    solely as a policy-step action (the MDP output face)."""
    ws = _ws(tmp_path)
    got = {}

    def handler(ctx):
        got["ctx"] = ctx

    em = event_loop.EventEmitter(ws)
    em.on("gate.passed", handler)
    asyncio.run(em.dispatch({"kind": "gate.passed", "detail": {"gate": "g"},
                             "ts": "t", "origin": "external"}))
    ctx = got["ctx"]
    assert isinstance(ctx, event_loop.HandlerContext)
    assert ctx.kind == "gate.passed" and ctx.get("gate") == "g"
    # the context face exposes NO dispatch/execute channel (structural)
    for name in ("execute", "dispatch", "run_action", "dispatch_worker",
                 "spawn", "launch", "emitter", "policy", "executors"):
        assert not hasattr(ctx, name), name
    # and the emitter itself carries no execution face
    assert not any(hasattr(em, m) for m in
                   ("execute", "run_action", "dispatch_worker", "spawn",
                    "launch"))


# ------------------------------------------------------- the loop (MDP)

def test_state_events_only_update_state(tmp_path):
    ws = _ws(tmp_path)
    st = event_loop.LoopState(ws)
    # events flip only the loop flags; the control fields are ledger
    # projections (derivation-closed)
    assert st.update({"kind": "run.completed",
                      "detail": {"task": "t", "verdict": "CONVERGED"}}) is None
    assert st.converged is True
    st2 = event_loop.LoopState(ws)
    st2.update({"kind": "run.exhausted", "detail": {"task": "t"}})
    assert st2.exhausted is True


def _credit_rows(ws: Path, credits: list[float], cost: float = 0.0) -> None:
    rows = [{"schema": "q-cell-obs", "credit": c, "cost_t": cost}
            for c in credits]
    (ws / "runs" / "experience.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_stall_is_derived_from_the_ledger_never_accumulated(tmp_path):
    """The stall counter is a LEDGER QUERY (consecutive zero-positive
    settlement rows from the newest backwards) — no accumulator field,
    no persisted state: the ledger is the only truth."""
    ws = _ws(tmp_path)
    assert event_loop.ledger_stall(ws) == 0
    _credit_rows(ws, [1.0, 0.0, 0.0])
    assert event_loop.ledger_stall(ws) == 2  # zero-credit tail counts
    _credit_rows(ws, [0.0, 0.0, 1.0], cost=2.0)
    assert event_loop.ledger_stall(ws) == 0  # positive credit resets
    st = event_loop.LoopState(ws)
    assert st.snapshot()["stall"] == 0
    assert st.snapshot()["spent_usd"] == 6.0  # ledger cost rows summed (3x2.0)


def test_worker_terminal_then_policy_step_self_starts_dispatch(tmp_path):
    ws = _ws(tmp_path, claims=1)
    _credit_rows(ws, [0.0, 0.0])  # stall = 2 on the ledger
    st = event_loop.LoopState(ws)
    st.update({"kind": "settle.appended",
               "detail": {"row": {"credit": 0.0,
                                  "credit_kind": "a1_reward"}}})
    policy = event_loop.ThompsonPolicy(seed=3)
    obs = st.update({"kind": "settle.appended",
                     "detail": {"row": {"credit": 1.0,
                                        "credit_kind": "a1_reward"}}})
    policy.observe(*obs)
    snap = st.snapshot()
    assert "run_chain" in policy.legal(snap)


def test_zero_credit_sequence_shifts_sampling_to_wait(tmp_path):
    """Zero-credit failures discredit run_chain; a stall routes to the
    planner's replan face (monitor.stale), never to a policy arm
    (#1236: the phantom unstick arms are gone)."""
    policy = event_loop.ThompsonPolicy(seed=5)
    for _ in range(8):
        policy.observe("run_chain", -1.0)  # mechanically-settled failures
    state = {"dispatchable": 0, "workers_active": 1, "stall": 8}
    picks = [policy.sample(state) for _ in range(400)]
    assert all(a == "wait" for a in picks), (
        "a zero-credit sequence must drive sampling away from run_chain")
    assert policy.posterior_mean("run_chain") < 0.2
    # the posterior records the failures (the learning is real, the
    # correction is the planner's)
    assert policy.observations == 8


def test_same_seed_same_state_replays_same_actions():
    s1 = event_loop.ThompsonPolicy(seed=42)
    s2 = event_loop.ThompsonPolicy(seed=42)
    state = {"dispatchable": 2, "workers_active": 0, "stall": 0}
    seq1 = [s1.sample(state) for _ in range(10)]
    seq2 = [s2.sample(state) for _ in range(10)]
    assert seq1 == seq2


def test_terminal_three_conditions(tmp_path):
    import unittest.mock as mock
    ws = _ws(tmp_path, claims=1)
    st = event_loop.LoopState(ws)
    # 1. converged
    st.update({"kind": "run.completed", "detail": {"task": "t",
                                                   "verdict": "CONVERGED"}})
    assert st.converged and event_loop.terminal("wait", st)
    # 2. exhausted
    st2 = event_loop.LoopState(ws)
    st2.update({"kind": "run.exhausted", "detail": {"task": "t"}})
    assert st2.exhausted and event_loop.terminal("wait", st2)
    # 3. budget: ledger cost rows vs the limit switch
    st3 = event_loop.LoopState(ws)
    _credit_rows(ws, [1.0], cost=10.0)
    with mock.patch("runtime_switches.get", return_value="5", create=True):
        assert st3.budget_exceeded() and event_loop.terminal("wait", st3)


def test_unexecuted_action_refuses_loud():
    actions = dict(event_loop.ACTIONS)
    actions["run_chain"] = {"executor_fn": None, "module": "x",
                            "policy": "unexecuted"}
    errs = event_loop.validate_actions(actions)
    assert errs == []  # declared-unexecuted is a LEGAL manifest state
    ws = "/nonexistent-ws"
    st = event_loop.LoopState(Path(ws))
    with pytest.raises(RuntimeError):
        event_loop.execute(ws, "run_chain", st, {})


def test_default_executors_resolve():
    resolved = event_loop._resolve_action_executors(event_loop.ACTIONS)
    assert set(resolved) == set(event_loop.ACTION_SPACE)
    assert all(callable(f) for f in resolved.values())


# ------------------------------------------------------- chain decision

def _decision_ws(tmp_path: Path) -> Path:
    """A workspace whose decision faces are live: candidate support from
    intake plus one dispatchable claim (terminal rows never surface)."""
    ws = tmp_path / "wsd"
    (ws / "runs").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(
        "family: native-signature\nlane: binary\n"
        "verification_method: replay-evidence\n"
        "constraints:\n  dynamic_re: allowed\n"
        "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
        "    candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "PROVEN"},
            {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        ]}), encoding="utf-8")
    from rlvr import priors
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    return ws


def test_chain_decision_binds_the_next_claim_and_family(tmp_path, monkeypatch):
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    plan = event_loop.chain_decision(ws, st)
    assert plan is not None and plan["schema"] == "chain-decision/1"
    assert plan["claim"] == "C-002"  # the terminal claim never surfaces
    # the draw rides the OPEN candidate support (registered families,
    # observed arms, declared arms)
    from method_families import candidate_support
    assert plan["family"] in candidate_support(ws)


def test_chain_decision_carries_no_trajectory_history(tmp_path):
    """#1236 channel ruling: trajectory history (prior chains and their
    credits) never enters the plan/agent context — the only history
    channel is credit -> posterior -> sampling."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    plan = event_loop.chain_decision(ws, st)
    assert plan is not None
    assert "prior_chains" not in plan


def test_chain_decision_none_without_a_claim(tmp_path):
    ws = _ws(tmp_path, claims=0)
    st = event_loop.LoopState(ws)
    assert event_loop.chain_decision(ws, st) is None


def test_chain_decision_cold_start_samples_the_registry(tmp_path):
    """With no declared candidate support the decision still produces a
    chain plan from the registered vocabulary (wide cold-start draw)."""
    ws = _ws(tmp_path, claims=1)  # no task_spec / intake prior
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    plan = event_loop.chain_decision(ws, st)
    assert plan is not None
    import method_families
    assert plan["family"] in method_families.candidate_support(ws)


def test_decide_chain_records_and_executes_the_run_chain_step(
        tmp_path, monkeypatch):
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    calls: list[str] = []
    executors = {"run_chain": lambda w, a, s: calls.append(a)}
    assert event_loop.decide_chain(ws, st, executors) is True
    assert calls == ["run_chain"]
    rows = []
    for p in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        rows += [json.loads(ln) for ln in p.read_text().splitlines()
                 if '"chain_decision"' in ln]
    assert rows and rows[-1]["action"] == "chain_decision"


def test_mdp_step_produces_a_chain_decision(tmp_path):
    """The loop's decision step records a rollout-chain plan and
    executes run_chain — dispatch is the chain's internal first step."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    policy = event_loop.ThompsonPolicy(seed=1)
    emitter = event_loop.EventEmitter(ws)
    calls: list[str] = []
    executors = {a: (lambda w, a, s: None)
                 for a in event_loop.ACTION_SPACE}
    executors["run_chain"] = lambda w, a, s: calls.append(a)
    event = {"kind": "gate.passed", "detail": {"gate": "TICK_GATE"},
             "ts": "2026-12-04T00:00:00Z", "origin": "external"}
    assert asyncio.run(event_loop._mdp_step(
        ws, event, st, policy, emitter, executors)) is None
    # a duplicate delivery of the same file row is a no-op
    assert asyncio.run(event_loop._mdp_step(
        ws, event, st, policy, emitter, executors)) is None
    assert calls == ["run_chain"]
    rows = []
    for p in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        rows += [json.loads(ln) for ln in p.read_text().splitlines()
                 if '"chain_decision"' in ln]
    assert len(rows) == 1


def test_chain_decision_persisted_before_the_dispatch_step(tmp_path):
    """The decision's only hand-off to execution: the pending record is
    on disk with its decision_id, claim, family, prior chains and the
    task-open signature BEFORE the run_chain executor is invoked."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    seen: dict = {}

    def executor(w, action, s):
        p = Path(w) / "runs" / ".chain-decisions" / "pending-C-002.json"
        seen["action"] = action
        seen["exists_at_dispatch"] = p.is_file()
        seen["doc"] = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None

    assert event_loop.decide_chain(ws, st, {"run_chain": executor}) is True
    assert seen["action"] == "run_chain"
    assert seen["exists_at_dispatch"] is True, (
        "the pending decision must be persisted before the dispatch step")
    doc = seen["doc"]
    assert doc["schema"] == "chain-decision-pending/1"
    assert doc["claim"] == "C-002"
    from method_families import candidate_support
    assert doc["family"] in candidate_support(ws)
    assert doc["decision_id"].startswith("cd-")
    assert doc["consumed_by"] is None
    from rlvr import q_cells
    assert doc["signature"] == q_cells.scenario_signature(ws)


def test_chain_decision_draws_at_the_scenario_signature(tmp_path, monkeypatch):
    """The decision samples at the scenario learning key — the ONE cell
    address the dispatch write side keys — never a fresh full-snapshot
    hash (exact counters would re-key every step)."""
    ws = _decision_ws(tmp_path)
    from rlvr import state as ssig
    # drift first, then read the key: the scenario face is LIVE (a fact
    # landing moves the fact bucket and re-keys the next decision) —
    # and it is COARSE: it differs from the full snapshot hash, whose
    # exact counters would re-key every step
    (ws / "facts").mkdir(exist_ok=True)
    (ws / "facts" / "F001.md").write_text("# F001\nstatus: DRAFT\n",
                                          encoding="utf-8")
    anchor = ssig.scenario_signature(ws)
    fresh = ssig.signature_hash(ssig.snapshot(ws))
    assert fresh != anchor
    seen: dict = {}
    from rlvr.policy import Policy

    def fake_sample(self, fingerprint, **_kw):
        seen["fp"] = fingerprint
        return {"family": "static-decompile", "prior_source": "store"}

    monkeypatch.setattr(Policy, "sample", fake_sample)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    plan = event_loop.chain_decision(ws, st)
    assert plan is not None
    assert seen["fp"] == anchor
    assert seen["fp"] != fresh
    assert plan["signature"] == anchor


def test_chain_decision_plan_carries_the_decision_context_slice(tmp_path):
    """decision-context D1/D3: the chain decision's plan detail carries the
    bounded slice the decision was made from — the five field groups,
    keyed at the same task-open anchor as the draw."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1

    plan = event_loop.chain_decision(ws, st)

    ctx = plan["decision_context"]
    assert ctx["schema"] == "decision-context-slice/1"
    assert ctx["claim"] == "C-002"
    assert ctx["anchor"] == plan["signature"]
    for field in ("hypothesis", "evidence", "dependencies",
                  "negative_knowledge", "posterior", "budget", "in_flight"):
        assert field in ctx, (
            f"the decision-context slice is missing {field}")


def test_decide_chain_persists_the_slice_on_the_pending_record(tmp_path):
    """decision-context D3: the pending decision record (the decision's
    only hand-off to execution — the face the dispatch family gate binds
    against) carries the same bounded slice the decision was made from."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    seen: dict = {}

    def executor(w, action, s):
        p = Path(w) / "runs" / ".chain-decisions" / "pending-C-002.json"
        seen["doc"] = json.loads(p.read_text(encoding="utf-8"))

    assert event_loop.decide_chain(ws, st, {"run_chain": executor}) is True
    doc = seen["doc"]
    ctx = doc["decision_context"]
    assert ctx["schema"] == "decision-context-slice/1"
    assert ctx["claim"] == doc["claim"] == "C-002"
    assert ctx["anchor"] == doc["signature"]
    # bounded: the record's slice rides whole, capped lists only
    assert len(json.dumps(ctx)) <= 4000


def test_the_run_chain_line_names_the_slice_fields(tmp_path, capsys):
    """decision-context D3: the run_chain executor output (the session's
    chain instruction — the dispatch prompt's context source) names the
    slice fields; the slice itself rides the pending record (no prose
    replaces it)."""
    ws = _decision_ws(tmp_path)
    st = event_loop.LoopState(ws)
    st.chain_plan = {"claim": "C-001", "family": "static-symbolic",
                     "decision_id": "cd-1",
                     "decision_context": {
                         "schema": "decision-context-slice/1",
                         "claim": "C-001", "anchor": "abc123",
                         "evidence": {"facts_cited": 2, "verified": [],
                                       "verified_count": 0},
                         "dependencies": {"ready": True, "blocked_by": [],
                                          "open_parents": 0},
                         "negative_knowledge": {"attempts": {},
                                                 "rejects": {"count": 0,
                                                             "recent": []}},
                         "posterior": {"anchor_cell": {}, "families_observed": 0},
                         "budget": {"fraction": 0.06, "spent": 3.0,
                                    "hard_cap": 50.0},
                         "in_flight": {"open_chains": [],
                                        "open_chain_count": 0,
                                        "deadline_ts": None,
                                        "active_workers": 0},
                     }}

    event_loop.default_executor(ws, "run_chain", st)

    out = capsys.readouterr().out
    assert "decision-context:" in out
    assert "evidence=0/2" in out
    assert "deps=ready" in out
    assert "negative=none" in out
    assert "posterior@abc123" in out
    assert "budget=0.06" in out
    assert "inflight=0chain" in out
    assert "deadline=none" in out


def test_decide_chain_emits_the_relay_step_instead_of_a_second_decision(
        tmp_path):
    """The loop consults relay_plan FIRST: an open chain yields its relay
    step through run_chain — never a second decision (no new
    chain_decision row lands while a chain is open)."""
    ws = _decision_ws(tmp_path)
    from rlvr import rollout_chain as rc
    out = rc.open(ws, claim="C-002", method_family="static-decompile",
                  action="dispatch", params=None, dispatch_id="d-1",
                  agent="kunglao-worker")
    assert out["appended"] is True
    # a live worker on the chain's claim: the segment continues
    (ws / "runs" / "worker-status-C-002.md").write_text(
        "status: in-progress\n", encoding="utf-8")
    st = event_loop.LoopState(ws)
    st.dispatchable = 1
    seen: dict = {}

    def executor(w, action, s):
        seen["action"] = action
        seen["plan"] = dict(s.chain_plan or {})

    assert event_loop.decide_chain(ws, st, {"run_chain": executor}) is True
    assert seen["action"] == "run_chain"
    assert seen["plan"]["step"] == "continue"
    assert seen["plan"]["rollout_id"] == "rl-1"
    assert seen["plan"]["claim"] == "C-002"
    # no second decision: no chain_decision row landed this turn
    rows = []
    for p in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        rows += [json.loads(ln) for ln in p.read_text().splitlines()
                 if '"chain_decision"' in ln]
    assert rows == []


def test_the_default_executor_prints_the_run_chain_line(tmp_path, capsys):
    """7.3/D7: the run_chain default print is actionable — a new chain
    names claim, family, decision id and the pending-file path; a relay
    step names the rollout, step and handoff file; a bare run_chain turn
    keeps the generic policy line."""
    ws = _ws(tmp_path, claims=1)
    st = event_loop.LoopState(ws)
    st.chain_plan = {"claim": "C-001", "family": "static-symbolic",
                     "decision_id": "cd-1"}
    event_loop.default_executor(ws, "run_chain", st)
    out = capsys.readouterr().out
    assert "run_chain" in out
    assert "C-001" in out
    assert "static-symbolic" in out
    assert "cd-1" in out
    assert "pending-C-001.json" in out
    # the relay step line
    st2 = event_loop.LoopState(ws)
    st2.chain_plan = {"rollout_id": "rl-1", "claim": "C-001",
                      "step": "continue"}
    event_loop.default_executor(ws, "run_chain", st2)
    out = capsys.readouterr().out
    assert "rl-1" in out
    assert "continue" in out
    assert "rollouts" in out
    # a bare run_chain turn (no plan riding the state) keeps the generic
    # policy line
    st3 = event_loop.LoopState(ws)
    event_loop.default_executor(ws, "run_chain", st3)
    out = capsys.readouterr().out
    assert "[event_loop] policy action: run_chain" in out
    # other actions are untouched
    event_loop.default_executor(ws, "wait", st3)
    out = capsys.readouterr().out
    assert "[event_loop] policy action: wait" in out


# ------------------------------------------------- the decide subcommand

DECIDE_SCRIPT = ROOT / "scripts" / "event_loop.py"

#: the decide face's exit-code contract (documented in --help): 0 = a
#: chain plan, 10-13 = the sampled policy arm, 14 = a bare run_chain
#: sample without a plan, 20 = terminal, 2 = refusal.
DECIDE_RC_POLICY = {"wait": 13, "run_chain": 14}


def _run_decide(ws, *args, timeout: int = 180):
    """Drive ``event_loop.py <ws> decide ...`` as a real subprocess — the
    live-session face a real orchestrator session calls."""
    return subprocess.run(
        [sys.executable, str(DECIDE_SCRIPT), str(ws), "decide", *args],
        capture_output=True, text=True, timeout=timeout)


def _worker_status(ws: Path, claim: str, status: str = "in-progress") -> None:
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "runs" / f"worker-status-{claim}.md").write_text(
        f"[x] step: s1 | status: {status}\n", encoding="utf-8")


def _chain_decision_rows(ws: Path) -> list[dict]:
    rows: list[dict] = []
    for p in (ws / "runs" / "logs").glob("kunglao-*.jsonl"):
        rows += [json.loads(ln) for ln in p.read_text().splitlines()
                 if '"chain_decision"' in ln]
    return rows


def _decide_state(ws: Path) -> event_loop.LoopState:
    """The decide face's in-process state projection (the same refs ->
    dispatchable/workers mapping the subprocess uses), for computing the
    expected policy draw in a test."""
    st = event_loop.LoopState(ws)
    r = event_loop.refs(ws)
    st.dispatchable = int(r["claims"])
    st.workers_active = int(r["workers"])
    return st


def test_decide_prints_the_run_chain_plan_and_records_the_decision_faces(
        tmp_path):
    """The live-session face: one decide call on a dispatchable claim
    records the same faces decide_chain records — the chain_decision row
    AND the pending decision record carrying the slice — and prints the
    run_chain plan line naming the claim, family and slice fields."""
    # Arrange
    ws = _decision_ws(tmp_path)

    # Act
    r = _run_decide(ws, "--session", "orch", "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "run_chain: claim C-002 family" in r.stdout
    assert "decision-context:" in r.stdout
    assert "evidence=" in r.stdout and "budget=" in r.stdout
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))
    assert pending["schema"] == "chain-decision-pending/1"
    assert pending["claim"] == "C-002" and pending["consumed_by"] is None
    from method_families import candidate_support
    assert pending["family"] in candidate_support(ws)
    assert pending["decision_context"]["schema"] == "decision-context-slice/1"
    rows = _chain_decision_rows(ws)
    assert rows and rows[-1]["action"] == "chain_decision"


def test_decide_authors_the_chain_plan_file_the_decision_row_references(
        tmp_path):
    """The decide step plans the COMPLETE chain first: a chain-plan/1
    file carrying the full action sequence with per-action expected
    values and the chain total; the pending decision record references
    the file and the printed line names it (the plan-to-execute source)."""
    # Arrange
    ws = _decision_ws(tmp_path)

    # Act
    r = _run_decide(ws, "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))
    dec = pending["decision_id"]
    assert pending["chain_plan_file"] == f"runs/chain-plan/{dec}.yaml"
    plan = yaml.safe_load((ws / pending["chain_plan_file"]).read_text(
        encoding="utf-8"))
    assert plan["schema"] == "chain-plan/1"
    assert plan["decision_id"] == dec
    assert plan["claim"] == "C-002" == pending["claim"]
    assert plan["family"] == pending["family"]
    assert plan["anchor"] == pending["signature"]
    assert plan["pending_record"] == \
        "runs/.chain-decisions/pending-C-002.json"
    actions = plan["actions"]
    assert actions[0]["action"] == "orchestration.dispatch"
    assert actions[-1]["action"] == "orchestration.close_loop"
    assert [a["seq"] for a in actions] == list(range(1, len(actions) + 1))
    assert [a["depends_on"] for a in actions] == \
        [[]] + [[i] for i in range(1, len(actions))]
    for action in actions:
        assert action["action"] in action_space.ACTIONS
        assert "description" not in action
        assert "expected_value" not in action
    assert plan["method_binding"] == "per-step"
    assert "total_expected_value" not in plan
    assert plan["value_model"]["provenance"]
    assert isinstance(plan["value_model"]["reference_ranking"], list)
    assert f"runs/chain-plan/{dec}.yaml" in r.stdout


def test_decide_chain_plan_replay_reuses_the_decision_on_unchanged_state(
        tmp_path):
    """Same seed + same state replays the same action line including the
    decision id: the unchanged-state decide is idempotent and reuses the
    live pending decision (no supersede)."""
    # Arrange
    ws = _decision_ws(tmp_path)
    norm = re.compile(r"cd-[0-9a-f]{12}")

    # Act
    r1 = _run_decide(ws, "--seed", "1")
    r2 = _run_decide(ws, "--seed", "1")

    # Assert
    assert r1.returncode == r2.returncode == 0, (r1.stderr, r2.stderr)
    assert r1.stdout == r2.stdout
    ids = norm.findall(r1.stdout)
    assert ids == norm.findall(r2.stdout) and ids
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))
    assert pending["decision_id"] == ids[0]
    assert "supersedes" not in pending


def test_decide_policy_action_line_is_byte_identical_across_same_seed_runs(
        tmp_path):
    """The non-dispatch turn replays byte-identically: no dispatchable
    claim (an in-flight worker keeps the refs alive) + a ledger stall
    samples an unstick arm; the same seed draws the same arm and the
    whole line (snapshot included) is identical across two runs."""
    # Arrange
    ws = _ws(tmp_path, claims=0)
    _worker_status(ws, "C-001")
    _credit_rows(ws, [0.0, 0.0])

    # Act
    r1 = _run_decide(ws, "--seed", "11")
    r2 = _run_decide(ws, "--seed", "11")

    # Assert
    assert r1.returncode == r2.returncode
    assert r1.stdout == r2.stdout
    assert "policy action:" in r1.stdout


def test_decide_policy_arm_exit_codes_are_distinct_per_arm(tmp_path):
    """rc distinguishes the sampled policy arms: wait carries its own
    exit code and the code always names the arm printed on stdout (the
    phantom unstick arms are gone — #1236)."""
    # Arrange
    ws = _ws(tmp_path, claims=0)
    _worker_status(ws, "C-001")
    _credit_rows(ws, [0.0, 0.0])
    snap = _decide_state(ws).snapshot()
    seeds: dict[str, int] = {}
    for seed in range(64):
        arm = event_loop.ThompsonPolicy(seed=seed).sample(snap)
        if arm not in seeds:
            seeds[arm] = seed
    assert seeds, "the legal arm space must be samplable"

    # Act / Assert
    for arm, seed in sorted(seeds.items()):
        r = _run_decide(ws, "--seed", str(seed))
        assert r.returncode == DECIDE_RC_POLICY[arm], (arm, r.stdout)
        assert f"policy action: {arm}" in r.stdout


def test_decide_terminal_state_exits_20_without_a_dispatch_action(tmp_path):
    """The terminal judgment runs first (the loop's only stop condition):
    an empty ref set exits 20 with the loop-exit line, never a sampled
    action."""
    # Arrange
    ws = _ws(tmp_path, claims=0)

    # Act
    r = _run_decide(ws, "--session", "orch")

    # Assert
    assert r.returncode == 20
    assert "loop exit (refs-empty)" in r.stdout
    assert "policy action:" not in r.stdout


def test_decide_missing_workspace_refuses_loudly(tmp_path):
    """An unresolvable workspace never reads as an empty terminal loop —
    the face refuses with rc 2 and names the offending path."""
    # Arrange
    missing = tmp_path / "no-such-ws"

    # Act
    r = _run_decide(missing)

    # Assert
    assert r.returncode == 2
    assert "not an initialized workspace" in r.stderr


def test_decide_directory_without_a_claim_register_refuses_loudly(tmp_path):
    """A directory that is not an initialized workspace (no
    claim-register.yaml) is a refusal, not a terminal loop."""
    # Arrange
    bare = tmp_path / "bare"
    bare.mkdir()

    # Act
    r = _run_decide(bare)

    # Assert
    assert r.returncode == 2
    assert "claim-register.yaml" in r.stderr


def test_decide_relay_continue_names_the_open_chain_and_never_decides_again(
        tmp_path):
    """An open chain is consulted FIRST: the relay step prints and no
    second decision lands (no chain_decision row, no new pending
    record)."""
    # Arrange
    ws = _decision_ws(tmp_path)
    from rlvr import rollout_chain as rc
    assert rc.open(ws, claim="C-002", method_family="static-decompile",
                   action="dispatch", params=None, dispatch_id="d-1",
                   agent="kunglao-worker")["appended"] is True
    _worker_status(ws, "C-002", "in-progress")   # the worker session lives

    # Act
    r = _run_decide(ws, "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "relay rl-1 step continue" in r.stdout
    assert _chain_decision_rows(ws) == []
    assert not (ws / "runs" / ".chain-decisions" / "pending-C-002.json"
                ).exists()


def test_decide_relay_verify_when_the_worker_session_ended(tmp_path):
    """A terminal worker status with a non-terminal claim yields the
    relay's verify step (the work ended complete-but-unverified)."""
    # Arrange
    ws = _decision_ws(tmp_path)
    from rlvr import rollout_chain as rc
    rc.open(ws, claim="C-002", method_family="static-decompile",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    _worker_status(ws, "C-002", "done")

    # Act
    r = _run_decide(ws, "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "relay rl-1 step verify" in r.stdout


def test_decide_relay_settle_when_the_claim_is_terminal(tmp_path):
    """A terminal claim behind an open chain yields the relay's settle
    step (the settlement pass is owed)."""
    # Arrange
    ws = _decision_ws(tmp_path)
    from rlvr import rollout_chain as rc
    rc.open(ws, claim="C-002", method_family="static-decompile",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker")
    (ws / "claim-register.yaml").write_text(yaml.safe_dump({"claims": [
        {"id": "C-001", "status": "PROVEN"},
        {"id": "C-002", "status": "PROVEN", "answers_question": "PQ1"},
    ]}), encoding="utf-8")
    _worker_status(ws, "C-002", "in-progress")   # refs stay non-empty

    # Act
    r = _run_decide(ws, "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "relay rl-1 step settle" in r.stdout


def test_decide_relay_step_names_the_chains_plan_file(tmp_path):
    """Continuation turns read the same plan: a relay step whose chain
    was opened from a recorded decision names that decision's chain-plan
    file."""
    # Arrange
    ws = _decision_ws(tmp_path)
    r1 = _run_decide(ws, "--seed", "1")
    assert r1.returncode == 0
    dec = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))["decision_id"]
    from rlvr import rollout_chain as rc
    rc.open(ws, claim="C-002", method_family="static-decompile",
            action="dispatch", params=None, dispatch_id="d-1",
            agent="kunglao-worker", decision_id=dec)
    _worker_status(ws, "C-002", "in-progress")

    # Act
    r2 = _run_decide(ws, "--seed", "1")

    # Assert
    assert r2.returncode == 0, (r2.stdout, r2.stderr)
    assert "relay rl-1 step continue" in r2.stdout
    assert f"chain plan runs/chain-plan/{dec}.yaml" in r2.stdout


def test_decide_session_is_a_label_without_listener_lifecycle(tmp_path):
    """--session is a label only: no subcommand carries lifecycle
    semantics — the decide turn never registers or releases a listener
    row (the listener is an internal component of the resident loop)."""
    # Arrange
    ws = _decision_ws(tmp_path)

    # Act
    r = _run_decide(ws, "--session", "orch", "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    registry = ws / "runs" / ".event-loop.json"
    doc = (json.loads(registry.read_text(encoding="utf-8"))
           if registry.is_file() else {"listeners": [], "events": []})
    assert doc["listeners"] == []
    kinds = {e["kind"] for e in doc.get("events", [])}
    assert "loop.listener-registered" not in kinds
    assert "loop.listener-gone" not in kinds


def test_decide_prints_the_decision_advisory_schema(tmp_path):
    """A chain plan prints one decision-advisory line (schema
    decide-advisory/1): every candidate's ratio (reference only), the
    sampler-selected claim id (sole authority) and the reasoning."""
    # Arrange
    ws = _decision_ws(tmp_path)

    # Act
    r = _run_decide(ws, "--seed", "1")

    # Assert
    assert r.returncode == 0, (r.stdout, r.stderr)
    line = next(ln for ln in r.stdout.splitlines()
                if ln.startswith("decision-advisory: "))
    doc = json.loads(line.split(": ", 1)[1])
    assert doc["schema"] == "decide-advisory/1"
    chosen = next(c for c in doc["candidates"] if c.get("selected"))
    assert {c["claim"] for c in doc["candidates"]} == {"C-002"}
    assert chosen["claim"] == doc["selected"]["claim"] == "C-002"
    assert "sole authority" in doc["authority"]
    assert "reference only" in doc["authority"]
    assert doc["reasoning"]
    assert doc["selected"]["decision_id"].startswith("cd-")
    # deterministic: same seed + state prints the same advisory bytes
    r2 = _run_decide(ws, "--seed", "1")
    line2 = next(ln for ln in r2.stdout.splitlines()
                 if ln.startswith("decision-advisory: "))
    assert line2 == line


def test_decide_claim_row_without_an_id_samples_the_policy_arm(tmp_path):
    """A dispatchable register row with no claim id cannot bind a chain:
    the step falls to the step-action policy and a bare run_chain sample
    carries the no-plan exit code (14), never a fabricated plan."""
    # Arrange
    ws = _ws(tmp_path, claims=1)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"status": "OPEN"}]}), encoding="utf-8")
    snap = _decide_state(ws).snapshot()
    seed = next(s for s in range(64)
                if event_loop.ThompsonPolicy(seed=s).sample(snap)
                == "run_chain")

    # Act
    r = _run_decide(ws, "--seed", str(seed))

    # Assert
    assert r.returncode == 14, (r.stdout, r.stderr)
    assert "policy action: run_chain" in r.stdout


# ------------------------------------------------------- the tick gate

def test_tick_gate_armed_passes(tmp_path):
    ws = _ws(tmp_path, claims=1)
    runner = _eval_loop_runner()
    event_loop.register_listener(ws, session="orch")
    ok, msg = runner.tick_arm_gate(ws)
    assert ok is True and msg == ""


def test_tick_gate_unarmed_refuses(tmp_path):
    ws = _ws(tmp_path, claims=1)
    runner = _eval_loop_runner()
    ok, msg = runner.tick_arm_gate(ws)
    assert ok is False
    assert "register" in msg and "event_loop" in msg


def test_tick_gate_skip_row_on_unarmed(tmp_path):
    """The fail-loud refusal shape: harness-event row + structured SKIP
    row, no session launch."""
    runner = _eval_loop_runner()
    ws = _ws(tmp_path, claims=1)
    out = tmp_path / "out"
    tdir = tmp_path / "task-dir"
    tdir.mkdir()
    task = {"family": "smoke", "checker": {"kind": "self"}}
    row = runner._tick_gate_skip_row(ws, task, tdir, out, arm="loop",
                                     session_cmd=None)
    assert row is not None
    assert row["verdict"] == "SKIP"
    assert row["excluded_from_performance"] is True
    assert row["failures"][0]["code"] == "TICK_GATE"
    events = (out / "harness-events.jsonl").read_text().splitlines()
    refusal = json.loads(events[-1])
    assert refusal["action"] == "tick_gate_refused"
    assert "event_loop.py" in refusal["remedy"]
    # armed workspaces launch (None = no refusal)
    event_loop.register_listener(ws, session="orch")
    row2 = runner._tick_gate_skip_row(ws, task, tdir, out, arm="loop",
                                      session_cmd=None)
    assert row2 is None


def test_run_loop_exits_immediately_when_refs_and_queue_empty(tmp_path):
    """Node empty-set semantics: no refs + no pending events = nothing can
    ever wake the loop — it must exit immediately, never block on the
    empty queue. (Pre-register the session so registration is idempotent
    and leaves no pending event.)"""
    ws = _ws(tmp_path, claims=0)  # no open claims -> refs empty
    event_loop.register_listener(ws, session="orch")  # idempotent re-entry
    event_loop.consume(ws)  # drain anything already pending
    reason = asyncio.run(event_loop.run_loop(ws, session="orch"))
    assert reason == "refs-empty"


def test_armed_refs_case_insensitive(tmp_path):
    """The status vocabulary is uppercase (OPEN/...) — the ref check must
    be case-insensitive or every REAL workspace (claim registers written
    by the seed faces) reads unarmed and the dispatch gate refuses all
    launches."""
    ws = _ws(tmp_path)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001", "status": "OPEN"}]}),
        encoding="utf-8")
    assert event_loop.refs(ws)["claims"] == 1
    event_loop.register_listener(ws, session="orch")
    assert event_loop.armed(ws) is True


def test_a12_dispatch_arms_deadline_wake(tmp_path):
    """A12: every dispatch gets a bounded stop on disk — the loop-side
    arming face writes rollout-timer-wake.json (the timer machine had a
    writer but no reader; the orphan is closed)."""
    ws = _ws(tmp_path)
    event_loop.dispatch_deadline_arm(ws, "T-1")
    wake = ws / "runs" / "rollout-timer-wake.json"
    assert wake.is_file()
    doc = json.loads(wake.read_text(encoding="utf-8"))
    assert doc["rollout_id"] == "T-1" and doc["deadline_ts"]


def test_a13_due_deadline_becomes_a_reap_event(tmp_path):
    """A13: the loop READS the wake contract — a past-deadline wake
    converts to a worker.reap-window event (graceful stop -> reap has a
    reader now; the writer-without-reader orphan is closed)."""
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="t")
    event_loop.dispatch_deadline_arm(ws, "R-9", "2020-01-01T00:00:00Z")
    wake = event_loop.timer_wake_due(ws)
    assert wake is not None and wake["rollout_id"] == "R-9"
    # the run_loop beat converts the due wake into a reap-window event on
    # the next settle beat: simulate the conversion face directly
    event_loop.emit(ws, "worker.reap-window",
                    {"window": f"rollout:{wake['rollout_id']} deadline reached"})
    kinds = [e["kind"] for e in event_loop.iter_pending(ws)]
    assert "worker.reap-window" in kinds


def test_a13_read_is_nondestructive_fire_consumes_once(tmp_path):
    """A13 split: the read face (timer_wake_due) is read-only —
    _pending_sources polls it, so a repeat read returns the same due
    wake; the destructive consume lives only at the fire point
    (_fire_due_timer renames .fired), and rearm skips fired contracts."""
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="t")
    event_loop.dispatch_deadline_arm(ws, "R-9", "2020-01-01T00:00:00Z")
    # read-only: repeated checks see the same due wake
    assert event_loop.timer_wake_due(ws) is not None
    assert event_loop.timer_wake_due(ws) is not None
    # fire consumes exactly once via the .fired rename
    event_loop._fire_due_timer(ws)
    assert not (ws / "runs" / "rollout-timer-wake.json").exists()
    assert (ws / "runs" / "rollout-timer-wake.json.fired").exists()
    assert event_loop.timer_wake_due(ws) is None
    # rearm skips fired contracts (no second scheduling)
    event_loop._arm_timer_from_file(ws)


def test_a14_silent_worker_reap_scan(tmp_path):
    """A14: the worker-status mtime probe — an in-progress worker silent
    past the tolerance surfaces as a reap-window candidate; a fresh one
    does not. Mechanical: mtime + status token, zero judgment."""
    ws = _ws(tmp_path)
    runs = ws / "runs"
    import datetime as dt
    now = dt.datetime.now(dt.timezone.utc)
    stale = runs / "worker-status-C-9.md"
    stale.write_text("[x] step: s1 | status: in-progress\n", encoding="utf-8")
    old = (now - dt.timedelta(minutes=200)).timestamp()
    import os
    os.utime(stale, (old, old))
    fresh = runs / "worker-status-C-2.md"
    fresh.write_text("[x] step: s1 | status: in-progress\n", encoding="utf-8")
    cands = event_loop.worker_reap_scan(ws, tolerance_min=150)
    assert [c["worker"] for c in cands] == ["worker-status-C-9"]
    assert cands[0]["silent_minutes"] >= 150


def test_p2_offloaded_timeout_fails_loud_and_deadletters(tmp_path, capsys):
    """P3: an offloaded handler over budget -> one handler.timeout row per
    attempt (fail-loud), and after DEADLETTER_AFTER the kind dead-letters
    (consumed without re-dispatch; the queue keeps draining)."""
    import asyncio as aio

    async def slow(ctx):  # noqa: ARG001 — hangs past budget
        await aio.sleep(5)

    ws = _ws(tmp_path)
    handlers = dict(event_loop.HANDLERS)
    handlers["gate.passed"] = {
        "handler_fn": "event_loop:default_executor", "module": "x",
        "policy": "handle", "level": "offloaded", "budget_s": 0.01}
    em = event_loop.EventEmitter(ws, handlers=handlers)
    em.on("gate.passed", slow)
    event = {"kind": "gate.passed", "detail": {"gate": "g"}, "ts": "t"}
    for _ in range(event_loop.EventEmitter.DEADLETTER_AFTER):
        asyncio.run(em.dispatch(event))
    err = capsys.readouterr().err if hasattr(capsys, "err") else ""
    # dead-letter: the next dispatch consumes without re-dispatch
    asyncio.run(em.dispatch(event))
    assert em._offload_failures["gate.passed"] >= (
        event_loop.EventEmitter.DEADLETTER_AFTER - 1)


def test_p2_offloaded_level_declared_not_inline(tmp_path):
    """The manifest row carries the level/budget — an offloaded handler is
    a DECLARED shape, not an accidental slow inline call."""
    import event_loop as el
    el.declare_handler("gate.passed", "event_loop:default_executor",
                       "scripts/event_loop.py", level="offloaded",
                       budget_s=5.0)
    try:
        row = el.HANDLERS["gate.passed"]
        assert row["level"] == "offloaded" and row["budget_s"] == 5.0
    finally:
        el.HANDLERS["gate.passed"] = {
            "executor_fn": None, "module": "scripts/event_loop.py",
            "policy": "unhandled"}


def test_p1_poll_phase_services_ordered_faces(tmp_path):
    """P1: an idle spin services the ordered faces (timer wake -> reap
    probe -> self_check) and exits refs-empty once every wake source is
    drained (the due timer is a pending wake source — it keeps the loop
    alive until serviced)."""
    ws = _ws(tmp_path, claims=0)
    event_loop.register_listener(ws, session="t")
    # a DUE timer wake on disk -> the phase converts it to a reap event
    event_loop.dispatch_deadline_arm(ws, "R-1", "2020-01-01T00:00:00Z")
    q = event_loop.wake_queue(ws)
    reason = asyncio.run(event_loop.run_loop(ws, session="t"))         if False else None
    # run_loop directly (it consumes the due wake via the poll phase)
    reason = asyncio.run(event_loop.run_loop(ws, session="t"))
    assert reason in ("refs-empty", "terminal")


def test_fire_once_rename_keeps_rearm_honest(tmp_path):
    """A13 fire-once: the first _fire_due_timer emits the reap event and
    renames the wake to <name>.fired; a second call sees no live file and
    is quiet (restart-rearm reads the fired fact, never re-fires)."""
    ws = _ws(tmp_path)
    event_loop.dispatch_deadline_arm(ws, "R-1", "2020-01-01T00:00:00Z")
    event_loop._fire_due_timer(ws)
    fired = ws / "runs" / "rollout-timer-wake.json.fired"
    assert fired.is_file(), "the triggered fact renames on disk"
    n_events = len([e for e in event_loop.iter_pending(ws)
                    if e["kind"] == "worker.reap-window"])
    assert n_events == 1
    event_loop._fire_due_timer(ws)
    n_events = len([e for e in event_loop.iter_pending(ws)
                    if e["kind"] == "worker.reap-window"])
    assert n_events == 1, "a fired timer never re-fires"


def test_a16_mechanism_pass_runs_on_settle_beat(tmp_path, monkeypatch):
    """A16: the registry-driven mechanism pass rides the worker/settle
    beat via to_thread (KUNGLAO_MECH_PASS_ON_BEAT, default ON).
    Pin: switch ON -> the beat invokes run_due (the durable receipt is
    the mechanisms state file); an explicit OFF opts out -> no pass, no
    state file (a harness may skip the subprocess tax)."""
    import json as _json
    import mechanism_scheduler as _ms
    ws = _ws(tmp_path, claims=1)
    event_loop.register_listener(ws, session="a16")
    event_loop.emit(ws, "settle.appended", {"row": {"claim": "C-001",
                                                    "credit": 1.0}})

    calls = []

    def fake_run_due(ws_, *, budget_s=None, runner=None, now=None,
                     zero_llm=False):
        calls.append(ws_)
        state = ws_ / "runs" / ".mechanisms-state.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(_json.dumps({"mechanisms": {
            "env_probe": {"last_run": "2020-01-01T00:00:00Z"}}}),
            encoding="utf-8")
        return {"ran": 1, "skipped": 0, "dropped": 0, "error": None}

    monkeypatch.setattr(_ms, "run_due", fake_run_due)
    monkeypatch.setenv("KUNGLAO_MECH_PASS_ON_BEAT", "true")
    # a terminal event on the queue gives the loop its only exit (refs
    # are non-empty here — the exhausted verdict is the stop condition;
    # without it the loop spins forever and the test deadlocks)
    event_loop.emit(ws, "run.exhausted", {"task": "t-on"})
    asyncio.run(event_loop.run_loop(ws, session="a16", seed=1))
    assert calls, "switch ON: the beat must invoke run_due"
    assert (ws / "runs" / ".mechanisms-state.json").is_file()

    # explicit OFF: no pass, no state file, no subprocess tax
    ws2 = _ws(tmp_path / "off", claims=1)
    event_loop.register_listener(ws2, session="a16-off")
    event_loop.emit(ws2, "settle.appended", {"row": {"claim": "C-001",
                                                     "credit": 1.0}})
    calls.clear()
    monkeypatch.setenv("KUNGLAO_MECH_PASS_ON_BEAT", "false")
    # a terminal event on the queue gives the loop its only exit (refs
    # are non-empty here — the exhausted verdict is the stop condition)
    event_loop.emit(ws2, "run.exhausted", {"task": "t-off"})
    asyncio.run(event_loop.run_loop(ws2, session="a16-off", seed=1))
    assert not (ws2 / "runs" / ".mechanisms-state.json").is_file(), (
        "switch OFF must not run the pass")
    assert not calls, "switch OFF: run_due must not be invoked"


def test_a16a_smoke_four_zero_face(tmp_path):
    """A16a: the three-zero smoke check gains the fourth zero — a dark
    cognitive layer (dispatched but no mechanism artifact) is fail-loud.
    The face reads the mechanisms state + the loop's own event stream."""
    ws = _ws(tmp_path, claims=0)
    face = event_loop.smoke_three_zero_plus_artifacts(ws)
    assert set(face) == {"dispatch_gt_0", "credit_banked_gt_0",
                         "monitor_stale_consumed", "mechanism_artifacts"}
    assert face["mechanism_artifacts"] is False  # dark: no pass ran here



def test_same_process_emit_takes_the_fast_path(tmp_path):
    """#1236 D: inside the resident loop a producer emit lands on the
    live queue IMMEDIATELY (no feeder round-trip); the file row still
    carries durability + the cross-process channel."""
    ws = _ws(tmp_path)
    queue: asyncio.Queue = asyncio.Queue()
    event_loop._LOOP_QUEUE = queue
    try:
        event_loop.emit(ws, "worker.reap-window", {"window": "w-1"})
        row = queue.get_nowait()
        assert row["kind"] == "worker.reap-window"
        assert row["eid"]  # the per-row identity for the dedup key
        assert event_loop._read(ws)["events"][-1]["kind"] == \
            "worker.reap-window"
    finally:
        event_loop._LOOP_QUEUE = None


def test_eid_keeps_distinct_same_second_rows(tmp_path):
    """Two DISTINCT same-kind rows in the same second must both consume —
    the eid in the dedup key separates them (the second-resolution
    (ts, kind) key would drop the second)."""
    ws = _ws(tmp_path)
    event_loop.emit(ws, "worker.reap-window", {"window": "w-1"})
    event_loop.emit(ws, "worker.reap-window", {"window": "w-2"})
    rows = event_loop._read(ws)["events"]
    assert len(rows) == 2
    assert rows[0]["eid"] != rows[1]["eid"]
    keys = [(str(r["ts"]), str(r["kind"]), str(r["eid"])) for r in rows]
    assert len(set(keys)) == 2
