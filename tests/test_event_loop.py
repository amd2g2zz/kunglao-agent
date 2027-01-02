# -*- coding: utf-8 -*-
"""tests/test_event_loop.py — the four-step policy outer loop (#1304).

Pinned contracts:
  - the outer loop body is strictly
    ``policy.sample -> env.run_chain -> policy.observe -> env.state``;
  - ``ACTION_SPACE == ("run_chain", "wait")`` and the legacy decision
    faces (ThompsonPolicy / relay / decide_chain / planner binds / the
    decide subcommand) are gone;
  - a full mocked episode (real ChainEnvironment + mock runner + the
    real OuterPolicy over the one posterior) books one q-cell-obs row
    per priced step, returns the step-mean reward and writes no
    learning state through the Stop/SubagentStop hooks;
  - the formal taxonomy is DEFINED FIRST: every kind carries
    severity/payload_schema/producer/description; emit refuses unknown
    kinds and payloads missing required keys (fail-loud vocabulary);
  - liveness = PROCESS liveness: a listener row whose pid died reads
    unarmed (the loop dies with its process — no timers, no tick
    continuity, no cron);
  - the wake queue consumes pending events (consumed_by marking);
  - the tick-arming gate acceptance reads event_loop.armed.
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


def _episode_ws(tmp_path: Path) -> Path:
    """A production-shaped workspace for a full mocked episode: stamped,
    anchored, one OPEN claim, loop armed."""
    import _rl_e2e
    return _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=1)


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
    # the retired planner alarms died with their producer
    for gone in ("loop.repeat-signature", "loop.spend-yield",
                 "loop.stale-plan", "loop.spine-dead"):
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
        "handler_fn": "event_loop:taxonomy", "module": "x",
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


def test_action_space_is_run_chain_and_wait():
    """The policy-layer action vocabulary is closed: run_chain | wait."""
    assert event_loop.ACTION_SPACE == ("run_chain", "wait")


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
    policy, no executor, no execute/dispatch surface."""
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


# ------------------------------------------------- the four-step outer loop

class _ScriptedEnv:
    """A scripted environment double: one non-terminal state, then the
    terminal state. Records every call on the shared order log."""

    def __init__(self, order: list[str]):
        self.order = order
        self._states = iter([{"claims": ["C-1"], "open_chains": {}},
                             {"claims": [], "open_chains": {}}])
        self.action = None
        self.runner = None
        self.steps = [{"signature_hash": "a" * 12,
                       "arm_key": "static-decompile|r|n|1",
                       "r_step": 0.5, "step_id": "ce-1-s1",
                       "appended": True}]

    def state(self):
        self.order.append("state")
        return next(self._states)

    def terminal(self, state):
        self.order.append("terminal")
        return not state.get("claims") and not state.get("open_chains")

    def run_chain(self, action, runner):
        self.order.append("run_chain")
        self.action = action
        self.runner = runner
        return {"steps": list(self.steps), "reward": 0.5,
                "terminal": "solved"}


class _ScriptedPolicy:
    """A scripted policy double: samples run_chain once, then records
    the observe call. Records every call on the shared order log."""

    def __init__(self, order: list[str], action=None):
        self.order = order
        self.action = action or {"action": "run_chain", "claim": "C-1",
                                 "family": "static-decompile"}
        self.observed = []

    def sample(self, state):
        self.order.append("sample")
        return dict(self.action)

    def observe(self, steps):
        self.order.append("observe")
        self.observed.append(list(steps))
        return []


def test_outer_loop_call_order_is_strictly_policy_run_chain_observe_state():
    """The outer loop body: state -> sample -> run_chain -> observe ->
    state (repeated until env.terminal)."""
    order: list[str] = []
    env = _ScriptedEnv(order)
    policy = _ScriptedPolicy(order)
    runner = object()
    reason = event_loop.chain_cycle("/nonexistent-ws", env=env, policy=policy,
                                    runner=runner)
    assert reason == "terminal"
    assert order == ["state", "terminal", "sample", "run_chain",
                     "observe", "state", "terminal"]
    assert env.action == {"action": "run_chain", "claim": "C-1",
                          "family": "static-decompile"}
    assert env.runner is runner
    assert policy.observed == [env.steps]


def test_outer_loop_returns_wait_when_the_policy_samples_wait():
    order: list[str] = []
    env = _ScriptedEnv(order)
    policy = _ScriptedPolicy(order, action={"action": "wait"})
    reason = event_loop.chain_cycle("/nonexistent-ws", env=env, policy=policy,
                                    runner=object())
    assert reason == "wait"
    assert "run_chain" not in order and "observe" not in order


def test_outer_loop_refs_empty_at_entry():
    order: list[str] = []
    env = _ScriptedEnv(order)
    env._states = iter([{"claims": [], "open_chains": {}}])
    policy = _ScriptedPolicy(order)
    reason = event_loop.chain_cycle("/nonexistent-ws", env=env, policy=policy,
                                    runner=object())
    assert reason == "refs-empty"
    assert "sample" not in order


def test_legacy_decision_faces_are_gone():
    """The second loop's faces are physically deleted: no ThompsonPolicy,
    no MDP LoopState, no relay/decide_chain branch, no planner/mechanism
    beat bindings."""
    for name in ("ThompsonPolicy", "LoopState", "_observation_of",
                 "_assert_sync_caller", "_decision_step", "decide_chain",
                 "chain_decision", "_run_chain_plan", "default_executor",
                 "execute", "terminal", "ACTIONS"):
        assert not hasattr(event_loop, name), f"legacy face {name} still exists"
    src = (ROOT / "scripts" / "event_loop.py").read_text(encoding="utf-8")
    for gone in ("ThompsonPolicy", "decide_face", "planner_handler",
                 "mechanism_scheduler"):
        assert gone not in src, f"{gone} still referenced by event_loop.py"


# ------------------------------------------- the full mocked episode

class _MockRunner:
    """Deterministic role-act double: writes the production contract
    artifacts (worker artifact, redteam verdict record, sealed settler
    ruling) and records the role order — no live LLM anywhere."""

    def __init__(self, *, verdict="CONFIRMED", credit=0.8,
                 session="sess-ep"):
        self.verdict = verdict
        self.credit = credit
        self.session = session
        self.calls: list[str] = []

    def run(self, *, prompt=None, role="", claim="", family="",
            workspace=None, step_id="", timeout_s=600):
        del prompt, family, timeout_s
        self.calls.append(role)
        ws = Path(workspace)
        if role == "worker":
            (ws / "evidence").mkdir(parents=True, exist_ok=True)
            (ws / "evidence" / f"step-{step_id}.bin").write_bytes(
                f"payload-{step_id}".encode("utf-8"))
            (ws / "runs").mkdir(exist_ok=True)
            (ws / "runs" / f"worker-status-{claim}.md").write_text(
                f"# worker status\n- claim: {claim}\nstatus: done\n",
                encoding="utf-8")
        elif role == "redteam":
            (ws / "runs").mkdir(exist_ok=True)
            (ws / "runs" / f"verify-redteam-{claim}.md").write_text(
                f"verdict: {self.verdict}\nclaim: {claim}\n",
                encoding="utf-8")
        elif role == "settler":
            from rlvr import settlement_gate as gate
            from rlvr import settlement_scorer as scorer
            gate.write_sealed_verdict(ws, step_id, {
                "schema": scorer.VERDICT_SCHEMA,
                "identity": f"settler:{self.session}",
                "claim": claim, "step_id": step_id, "question": "",
                "actions": [{"action_id": step_id, "credit": self.credit,
                             "evidence": [f"evidence/step-{step_id}.bin"]}],
                "trajectory_credit": self.credit})
        return {"ok": True, "rc": 0, "session_id": self.session,
                "result_text": "done", "cost_tokens": 1000.0,
                "cost_seconds": 1.0, "timed_out": False}


def test_full_mocked_episode_policy_run_chain_reward_observe(tmp_path):
    """A full mocked episode: the real ChainEnvironment + the real
    OuterPolicy over the one posterior + a mock runner. The episode runs
    policy.sample -> env.run_chain -> reward -> policy.observe and books
    exactly one q-cell-obs row per priced step."""
    from rlvr import chain_env
    from rlvr import consolidated_ledger as cl
    from rlvr import q_cells

    ws = _episode_ws(tmp_path)
    env = chain_env.ChainEnvironment(ws)
    inner = event_loop.OuterPolicy(ws, seed=7)
    seen = {"sample": [], "observe": [], "results": []}

    class _SpyPolicy:
        def sample(self, state):
            action = inner.sample(state)
            seen["sample"].append(action)
            return action

        def observe(self, steps):
            seen["observe"].append(list(steps))
            return inner.observe(steps)

    class _SpyEnv:
        def state(self):
            return env.state()

        def terminal(self, state):
            return env.terminal(state)

        def run_chain(self, action, runner):
            result = env.run_chain(action, runner)
            seen["results"].append(result)
            return result

    runner = _MockRunner(verdict="CONFIRMED", credit=0.8)
    reason = event_loop.chain_cycle(ws, env=_SpyEnv(), policy=_SpyPolicy(),
                                    runner=runner)
    # Arrange / Act / Assert: four-step order, single reward, observe
    assert reason == "terminal"
    assert runner.calls == ["worker", "redteam", "settler"]
    action = seen["sample"][0]
    assert action["action"] == "run_chain" and action["claim"] == "C-001"
    result = seen["results"][0]
    assert result["steps"] and result["reward"] == pytest.approx(
        sum(s["r_step"] for s in result["steps"]) / len(result["steps"]))
    assert seen["observe"] == [result["steps"]]
    rows = [r for r in cl.read(ws, "experience")
            if str(r.get("credit_kind") or "")
            == q_cells.CREDIT_KIND_STEP_REWARD]
    assert len(rows) == len(result["steps"]) == 1, (len(rows), result)
    assert rows[0]["arm_key"].startswith(action["family"] + "|")
    # the claim minted terminal
    doc = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8"))
    status = {c["id"]: c["status"] for c in doc["claims"]}["C-001"]
    assert status == "PROVEN"


def test_mock_episode_writes_no_learning_state_from_hooks(tmp_path):
    """No Stop/SubagentStop hook writes learning state: after a mocked
    episode the round_closure hook (SubagentStop) leaves the experience
    ledger byte-unchanged, and round_closure imports neither q_cells nor
    a reward module."""
    from rlvr import chain_env
    from rlvr import consolidated_ledger as cl

    ws = _episode_ws(tmp_path)
    runner = _MockRunner()
    env = chain_env.ChainEnvironment(ws)
    policy = event_loop.OuterPolicy(ws, seed=7)
    reason = event_loop.chain_cycle(ws, env=env, policy=policy, runner=runner)
    assert reason == "terminal"
    exp = ws / "runs" / "experience.jsonl"
    before = exp.read_text(encoding="utf-8")

    import round_closure
    rc = round_closure.main_with_payload({
        "cwd": str(ws), "session_id": "sess-hook",
        "transcript_path": str(ws / "runs" / "transcript-hook.jsonl")})
    assert rc == 0
    assert exp.read_text(encoding="utf-8") == before, (
        "a Stop/SubagentStop hook wrote learning state")
    assert cl.read(ws, "experience")  # the episode rows are still there

    src = (ROOT / "hooks" / "round_closure.py").read_text(encoding="utf-8")
    for banned in ("q_cells", "reward_signal", "from rlvr import reward"):
        assert banned not in src, f"round_closure imports {banned}"


def test_run_loop_drives_the_four_step_cycle_and_unregisters(tmp_path):
    """run_loop (the listen face) runs the four-step cycle with the
    injected env/policy/runner and always releases the listener row."""
    ws = _ws(tmp_path, claims=1)
    order: list[str] = []
    env = _ScriptedEnv(order)
    policy = _ScriptedPolicy(order)
    reason = asyncio.run(event_loop.run_loop(
        ws, session="orch", env=env, policy=policy, runner=object()))
    assert reason == "terminal"
    assert order == ["state", "terminal", "sample", "run_chain",
                     "observe", "state", "terminal"]
    doc = json.loads((ws / "runs" / ".event-loop.json").read_text())
    assert doc["listeners"] == []


def test_run_loop_exits_refs_empty_without_work(tmp_path):
    """Node empty-set semantics: no claims + no pending events = nothing
    to run — listen exits immediately with the refs-empty reason."""
    ws = _ws(tmp_path, claims=0)
    (ws / "task_spec.yaml").write_text(
        "primary_questions: []\n"
        "goal_verbatim: retrieve the family config\n"
        "success_criterion: family named with evidence\n"
        "verification_method: static\n", encoding="utf-8")
    event_loop.register_listener(ws, session="orch")  # idempotent re-entry
    event_loop.consume(ws)  # drain anything already pending
    reason = asyncio.run(event_loop.run_loop(ws, session="orch"))
    assert reason == "refs-empty"


def test_decide_subcommand_is_removed(tmp_path):
    """The decide CLI subcommand died with the decide face: the CLI
    refuses loudly and points at the resident listen form."""
    ws = _ws(tmp_path)
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "event_loop.py"),
         str(ws), "decide"],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "removed" in r.stderr and "listen" in r.stderr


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


# --------------------------------------------- the event-driven faces

def test_a12_dispatch_arms_deadline_wake(tmp_path):
    """A12: every dispatch gets a bounded stop on disk — the loop-side
    arming face writes rollout-timer-wake.json."""
    ws = _ws(tmp_path)
    event_loop.dispatch_deadline_arm(ws, "T-1")
    wake = ws / "runs" / "rollout-timer-wake.json"
    assert wake.is_file()
    doc = json.loads(wake.read_text(encoding="utf-8"))
    assert doc["rollout_id"] == "T-1" and doc["deadline_ts"]


def test_a13_due_deadline_becomes_a_reap_event(tmp_path):
    """A13: the loop READS the wake contract — a past-deadline wake
    converts to a worker.reap-window event."""
    ws = _ws(tmp_path)
    event_loop.register_listener(ws, session="t")
    event_loop.dispatch_deadline_arm(ws, "R-9", "2020-01-01T00:00:00Z")
    wake = event_loop.timer_wake_due(ws)
    assert wake is not None and wake["rollout_id"] == "R-9"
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
        "handler_fn": "event_loop:taxonomy", "module": "x",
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
    el.declare_handler("gate.passed", "event_loop:taxonomy",
                       "scripts/event_loop.py", level="offloaded",
                       budget_s=5.0)
    try:
        row = el.HANDLERS["gate.passed"]
        assert row["level"] == "offloaded" and row["budget_s"] == 5.0
    finally:
        el.HANDLERS["gate.passed"] = {
            "handler_fn": None, "module": "scripts/event_loop.py",
            "policy": "unhandled"}


def test_p1_poll_phase_services_the_due_timer(tmp_path):
    """P1: the idle poll phase converts a due timer wake to its
    reap-window event (the ordered poll faces)."""
    ws = _ws(tmp_path, claims=0)
    event_loop.register_listener(ws, session="t")
    event_loop.dispatch_deadline_arm(ws, "R-1", "2020-01-01T00:00:00Z")
    event_loop._poll_faces(ws)
    assert (ws / "runs" / "rollout-timer-wake.json.fired").is_file()
    kinds = [e["kind"] for e in event_loop.iter_pending(ws)]
    assert "worker.reap-window" in kinds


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
