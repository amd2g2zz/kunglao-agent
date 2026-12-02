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
    reproducibility); a zero-credit sequence shifts the posterior so
    sampling lands on the unstick arms;
  - the tick-arming gate acceptance reads event_loop.armed (armed ->
    the launch may proceed; unarmed -> the loud SKIP row, same
    fail-loud refusal discipline).
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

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
                 "dispatch.rejected", "worker.completed", "worker.stuck",
                 "worker.reap-window", "settle.appended", "settle.refused",
                 "settle.reconciled", "settle.amended", "credit.banked",
                 "credit.censored", "credit.clawback", "oracle.verdict",
                 "oracle.cadence", "mint.claim", "mint.oracle",
                 "monitor.stale", "monitor.step-failure",
                 "monitor.stuck-worker", "gate.refused", "gate.passed",
                 "loop.listener-registered", "loop.listener-gone"):
        assert kind in event_loop.EVENTS, f"{kind!r} missing from EVENTS"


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
               "detail": {"row": {"credit": 0.0}}})
    policy = event_loop.ThompsonPolicy(seed=3)
    obs = st.update({"kind": "settle.appended",
                     "detail": {"credit": 1.0}})
    policy.observe(*obs)
    snap = st.snapshot()
    assert "dispatch" in policy.legal(snap)


def test_zero_credit_sequence_shifts_sampling_to_unstick(tmp_path):
    policy = event_loop.ThompsonPolicy(seed=5)
    for _ in range(8):
        policy.observe("dispatch", 0.0)  # mechanically-settled failures
    state = {"dispatchable": 0, "workers_active": 1, "stall": 8}
    picks = [policy.sample(state) for _ in range(400)]
    unstick = sum(1 for a in picks if a in event_loop.UNSTICK_ARMS)
    assert unstick / 400 > 0.5, (
        "a zero-credit sequence must drive sampling toward the unstick arms")
    assert policy.posterior_mean("dispatch") < 0.2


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
    actions["dispatch"] = {"executor_fn": None, "module": "x",
                           "policy": "unexecuted"}
    errs = event_loop.validate_actions(actions)
    assert errs == []  # declared-unexecuted is a LEGAL manifest state
    ws = "/nonexistent-ws"
    st = event_loop.LoopState(Path(ws))
    with pytest.raises(RuntimeError):
        event_loop.execute(ws, "dispatch", st, {})


def test_default_executors_resolve():
    resolved = event_loop._resolve_action_executors(event_loop.ACTIONS)
    assert set(resolved) == set(event_loop.ACTION_SPACE)
    assert all(callable(f) for f in resolved.values())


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

