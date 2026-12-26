# -*- coding: utf-8 -*-
"""tests/test_event_harness_r1a.py — the pure event-driven harness core.

Pins the R1a1 harness: the triple-declaration subscription table
(listened events, callback, per-handler state machine) with causal
preconditions, the declarative Router (event looper -> router ->
handler), the first-class handler state machines with restart-rearm
persistence, the three-tier exception escalation and ReAct takeover
(Reason -> Act -> Observe over retry / fix / degrade / negotiate /
escalate), and the cascade depth gate. Every handler is injectable at
the subscription boundary.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections import deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import event_harness as eh  # noqa: E402
from rlvr import event_looper as el  # noqa: E402


class _Bus:
    """An in-memory event bus implementation matching the registry
    contract: emit appends rows (with eid) and queues them; the driver
    feeds every queued row to the looper in order."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.pending: deque = deque()
        self._n = 0

    def emit(self, kind: str, detail: dict) -> None:
        self._n += 1
        row = {"ts": "2026-12-26T00:00:00Z", "kind": kind,
               "detail": dict(detail), "eid": f"e{self._n:05d}"}
        self.rows.append(row)
        self.pending.append(row)

    def events(self) -> list[dict]:
        return list(self.rows)

    def push(self, kind: str, detail: dict | None = None) -> dict:
        self.emit(kind, dict(detail or {}))
        return self.rows[-1]

    def kinds(self) -> list[str]:
        return [r["kind"] for r in self.rows]

    async def drive(self, looper: el.EventLooper, max_steps: int = 80):
        steps = 0
        while self.pending and steps < max_steps:
            event = self.pending.popleft()
            await looper.handle(event)
            steps += 1
        return steps


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _looper(ws: Path, table: eh.SubscriptionTable, bus: _Bus, **kw):
    return el.EventLooper(ws, table=table, emit=bus.emit,
                          events_reader=bus.events, **kw)


def _runtime(ws: Path, bus: _Bus, **kw):
    return el.HarnessRuntime(ws, emit=bus.emit,
                             events_reader=bus.events, **kw)


def _event(kind: str, detail: dict | None = None, eid: str = "x1") -> dict:
    return {"ts": "2026-12-26T00:00:00Z", "kind": kind,
            "detail": dict(detail or {}), "eid": eid}


# ----------------------------------------------------------- subscription table

class TestSubscriptionTable:
    def test_subscription_declares_the_triple_and_validates(self) -> None:
        table = eh.SubscriptionTable(known_kinds=("work.item",))
        seen: list = []

        def cb(ctx):
            seen.append(ctx)

        sub = table.declare("worker", ("work.item",), cb,
                            state_machine=eh.StateMachineSpec())
        assert sub.handler_id == "worker"
        assert sub.events == ("work.item",)
        assert sub.callback is cb
        assert sub.state_machine.initial == eh.IDLE
        assert table.get("worker") is sub
        assert table.handler_ids() == ("worker",)
        assert table.subscriptions_for("work.item") == (sub,)
        assert table.subscriptions_for("other.kind") == ()
        assert table.kinds() == frozenset({"work.item"})
        assert table.validate() == []

    def test_subscription_table_refuses_duplicate_handler_declaration(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        with pytest.raises(ValueError, match="already declared"):
            table.declare("h", ("a.c",), lambda ctx: None)
        with pytest.raises(ValueError, match="non-empty"):
            table.declare("", ("a.c",), lambda ctx: None)

    def test_subscription_table_refuses_unknown_event_kind(self) -> None:
        table = eh.SubscriptionTable(known_kinds=("a.b",))
        table.declare("h", ("a.unknown",), lambda ctx: None)
        errors = table.validate()
        assert errors and "unknown event kind" in errors[0]
        assert "a.unknown" in errors[0]

    def test_subscription_table_refuses_empty_events_and_missing_callback(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h1", (), lambda ctx: None)
        table.declare("h2", ("a.b",), None)
        errors = "\n".join(table.validate())
        assert "declares no listened events" in errors
        assert "callback is required" in errors

    def test_subscription_table_validates_state_machine_spec(self) -> None:
        bad = eh.StateMachineSpec(initial="nowhere", states=eh.HANDLER_STATES,
                                  transitions=((eh.IDLE, ("nowhere",)),),
                                  stall_timeout_s=0.0)
        errors = bad.validate()
        joined = "\n".join(errors)
        assert "not declared" in joined
        assert "no transition row" in joined
        assert "stall_timeout_s" in joined
        assert eh.StateMachineSpec().validate() == []

    def test_subscription_table_validates_causal_preconditions(self) -> None:
        table = eh.SubscriptionTable(known_kinds=("a.b", "a.c"))
        table.declare("ok", ("a.b",), lambda ctx: None,
                      requires={"a.b": ("a.c",)})
        assert table.validate() == []
        table.declare("bad", ("a.b",), lambda ctx: None,
                      requires={"a.other": ("a.c",)})
        table.declare("bad2", ("a.b",), lambda ctx: None,
                      requires={"a.b": ("a.ghost",)})
        joined = "\n".join(table.validate())
        assert "unlistened event" in joined
        assert "unknown precondition kind" in joined

    def test_subscription_table_refuses_unresolved_callbacks(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), "no_such_module_xyz:fn",
                      error_callback="no_such_module_xyz:fix")
        errors = table.validate()
        assert len(errors) == 2
        assert all("does not resolve" in e for e in errors)
        assert "error_callback" in errors[1]

    def test_subscription_table_accepts_string_callback_reference(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), "rlvr.event_harness:_default_context")
        assert table.validate() == []

    def test_subscription_table_blind_spots_name_undeclared_kinds(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        assert table.blind_spots(("a.b", "a.c", "a.d")) == ("a.c", "a.d")

    def test_subscription_table_accepts_escalation_callbacks(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None,
                      error_callback=lambda ctx: True,
                      fix_callback=lambda ctx: None,
                      degrade_callback=lambda ctx: True,
                      negotiate_callback=lambda ctx: True)
        assert table.validate() == []

    def test_default_react_subscription_declares_exception_events(self, tmp_path):
        bus = _Bus()
        rt = _runtime(_ws(tmp_path), bus, known_kinds=tuple(
            eh.EXCEPTION_EVENT_KINDS))
        assert rt.table.validate() == []
        react = rt.table.get(eh.REACT_HANDLER_ID)
        assert react is not None
        assert set(react.events) == set(eh.EXCEPTION_EVENT_KINDS)
        assert react.callback == rt.react.handle


# ----------------------------------------------------------------- router

class TestRouter:
    def test_router_routes_only_declared_subscriptions(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        router = eh.Router(table)
        causal = eh.CausalContext()
        routes = router.route(_event("a.b"), causal)
        assert len(routes) == 1
        assert routes[0].subscription.handler_id == "h"
        assert routes[0].kind == "a.b"
        assert router.route(_event("undeclared.kind"), causal) == ()
        assert router.declared_routes() == {"a.b": ("h",)}

    def test_router_refuses_unmet_causal_precondition(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("verify", ("chain.delivered",), lambda ctx: None,
                      requires={"chain.delivered": ("chain.compiled",)})
        router = eh.Router(table)
        causal = eh.CausalContext()
        with pytest.raises(eh.CausalPreconditionError) as info:
            router.route(_event("chain.delivered"), causal)
        assert info.value.handler_id == "verify"
        assert info.value.missing == ("chain.compiled",)
        causal.observe(_event("chain.compiled", eid="c1"))
        routes = router.route(_event("chain.delivered"), causal)
        assert [r.subscription.handler_id for r in routes] == ["verify"]

    def test_causal_context_seeds_from_events_and_observes(self) -> None:
        causal = eh.CausalContext.from_events(
            [_event("chain.delivered"), _event("chain.compiled")])
        assert causal.has("chain.compiled") is True
        assert causal.has("chain.delivered") is True
        assert causal.has("missing.kind") is False
        causal.observe(_event("a.b"))
        assert causal.kinds() == frozenset(
            {"chain.compiled", "chain.delivered", "a.b"})


# --------------------------------------------------------- state machine

class TestHandlerStateMachine:
    def test_handler_state_machine_legal_transitions(self) -> None:
        sm = eh.HandlerStateMachine("h", eh.StateMachineSpec())
        assert sm.state == eh.IDLE
        assert sm.can(eh.RUNNING) is True
        assert sm.transition(eh.RUNNING, reason="event") == (eh.IDLE, eh.RUNNING)
        old, new = sm.transition(eh.FAILED, reason="error")
        assert (old, new) == (eh.RUNNING, eh.FAILED)
        assert sm.transition(eh.REACTING, reason="takeover") == (
            eh.FAILED, eh.REACTING)
        assert sm.transition(eh.RECOVERING, reason="act") == (
            eh.REACTING, eh.RECOVERING)
        assert sm.transition(eh.RUNNING, reason="retry") == (
            eh.RECOVERING, eh.RUNNING)
        assert sm.transition(eh.SUCCEEDED, reason="ok") == (
            eh.RUNNING, eh.SUCCEEDED)
        assert len(sm.history) == 6
        snap = sm.snapshot()
        assert snap["state"] == eh.SUCCEEDED and snap["reason"] == "ok"
        assert snap["escalated"] is False

    def test_handler_state_machine_refuses_illegal_transition(self) -> None:
        sm = eh.HandlerStateMachine("h", eh.StateMachineSpec())
        with pytest.raises(ValueError, match="illegal transition"):
            sm.transition(eh.SUCCEEDED)
        assert sm.state == eh.IDLE
        with pytest.raises(ValueError, match="unknown state"):
            sm.transition("bogus")

    def test_handler_state_machine_restore_roundtrip(self) -> None:
        sm = eh.HandlerStateMachine("h", eh.StateMachineSpec())
        sm.transition(eh.RUNNING)
        sm.transition(eh.FAILED, reason="boom")
        sm.escalated = True
        restored = eh.HandlerStateMachine.restore(
            "h", eh.StateMachineSpec(), sm.snapshot())
        assert restored.state == eh.FAILED
        assert restored.reason == "boom"
        assert restored.escalated is True
        bogus = eh.HandlerStateMachine.restore(
            "h", eh.StateMachineSpec(), {"state": "nonsense"})
        assert bogus.state == eh.IDLE


# -------------------------------------------------------------- event looper

class TestEventLooper:
    def test_event_looper_routes_event_and_drives_state_machine(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        seen: list = []

        def cb(ctx):
            seen.append((ctx.kind, ctx.detail))

        table.declare("worker", ("work.item",), cb)
        looper = _looper(ws, table, bus)
        asyncio.run(looper.handle(_event("work.item", {"n": 1})))
        assert seen == [("work.item", {"n": 1})]
        assert looper.states["worker"].state == eh.SUCCEEDED
        changes = [r["detail"] for r in bus.rows
                   if r["kind"] == "handler.state-changed"]
        assert [(c["from"], c["to"]) for c in changes] == [
            (eh.IDLE, eh.RUNNING), (eh.RUNNING, eh.SUCCEEDED)]
        assert all(c["handler"] == "worker" for c in changes)
        persisted = json.loads(
            (ws / eh.HANDLER_STATE_REL).read_text(encoding="utf-8"))
        assert persisted["schema"] == eh.HANDLER_STATE_SCHEMA
        assert persisted["handlers"]["worker"]["state"] == eh.SUCCEEDED

    def test_event_looper_never_runs_undeclared_handlers(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("declared", ("a.b",), lambda ctx: None)
        looper = _looper(ws, table, bus)
        asyncio.run(looper.handle(_event("undeclared.kind")))
        assert bus.rows == []
        assert looper.states == {"declared": looper.states["declared"]}

    def test_event_looper_dedupes_the_same_event_id(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        calls: list = []
        table.declare("h", ("a.b",), lambda ctx: calls.append(ctx.kind))
        looper = _looper(ws, table, bus)
        event = _event("a.b", {"n": 1}, eid="dup-1")
        asyncio.run(looper.handle(event))
        asyncio.run(looper.handle(dict(event)))
        assert calls == ["a.b"]

    def test_event_looper_emits_unexpected_state_on_reentrant_route(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        calls: list = []
        table.declare("h", ("a.b",), lambda ctx: calls.append(ctx.kind))
        looper = _looper(ws, table, bus)
        looper.states["h"].state = eh.RUNNING
        asyncio.run(looper.handle(_event("a.b")))
        assert calls == []
        assert "unexpected.state" in bus.kinds()
        row = next(r for r in bus.rows if r["kind"] == "unexpected.state")
        assert "already running" in row["detail"]["reason"]

    def test_event_looper_persists_and_restores_state_across_restart(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        first = _looper(ws, table, bus)
        asyncio.run(first.handle(_event("a.b")))
        assert first.states["h"].state == eh.SUCCEEDED
        second = _looper(ws, table, _Bus())
        second.bootstrap()
        assert second.states["h"].state == eh.SUCCEEDED

    def test_event_looper_restart_rearm_fails_interrupted_running_handler(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        store = eh._HandlerStateStore(ws)
        store.save({"h": {"state": eh.RUNNING, "reason": "in-flight",
                          "updated_ts": "", "escalated": False}})
        looper = _looper(ws, table, bus)
        looper.bootstrap()
        assert looper.states["h"].state == eh.FAILED
        assert "restart-rearm" in looper.states["h"].reason
        failed = [r["detail"] for r in bus.rows
                  if r["kind"] == "handler.failed"]
        assert failed and failed[0]["handler"] == "h"
        assert "restart-rearm" in failed[0]["reason"]

    def test_event_looper_bootstrap_validates_the_subscription_table(self, tmp_path):
        ws = _ws(tmp_path)
        table = eh.SubscriptionTable(known_kinds=("a.b",))
        table.declare("h", ("a.unknown",), lambda ctx: None)
        looper = _looper(ws, table, _Bus())
        with pytest.raises(ValueError, match="subscription table invalid"):
            looper.bootstrap()

    def test_causal_precondition_violation_emits_invariant_violated(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("verify", ("chain.delivered",), lambda ctx: None,
                      requires={"chain.delivered": ("chain.compiled",)})
        looper = _looper(ws, table, bus)
        asyncio.run(looper.handle(_event("chain.delivered", eid="d1")))
        assert "invariant.violated" in bus.kinds()
        row = next(r for r in bus.rows if r["kind"] == "invariant.violated")
        assert row["detail"]["invariant"] == "causal-precondition"
        assert looper.states["verify"].state == eh.IDLE


class TestExceptionEscalation:
    def test_handler_failure_without_error_callback_escalates_to_react(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        attempts = {"n": 0}

        def flaky(ctx):
            attempts["n"] += 1
            raise TimeoutError("slow")

        rt.table.declare("flaky", ("work.item",), flaky)
        asyncio.run(rt.handle(_event("work.item")))
        steps = asyncio.run(bus.drive(rt.looper))
        assert steps < 80
        assert attempts["n"] == 1 + eh.REACT_MAX_CYCLES
        assert rt.looper.states["flaky"].state == eh.FAILED
        assert rt.looper.states["flaky"].escalated is True
        failed = [r["detail"] for r in bus.rows
                  if r["kind"] == "handler.failed"]
        assert failed and failed[0]["handler"] == "flaky"
        react = [r["detail"] for r in bus.rows if r["kind"] == "handler.react"]
        phases = [(r["phase"], r["action"]) for r in react[:3]]
        assert phases == [("reason", "retry"), ("act", "retry"),
                          ("observe", "retry")]
        escalated = [r["detail"] for r in bus.rows
                     if r["kind"] == "handler.escalated"]
        assert escalated and escalated[0]["handler"] == "flaky"

    def test_error_callback_tier_handles_locally_without_react(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        calls: list = []

        def boom(ctx):
            raise ValueError("bad input")

        def local_fix(ctx):
            calls.append(ctx.get("handler"))
            return True

        rt.table.declare("h", ("work.item",), boom,
                         error_callback=local_fix)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert calls == ["h"]
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        assert "handler.failed" not in bus.kinds()
        assert "handler.react" not in bus.kinds()
        changes = [(r["detail"]["from"], r["detail"]["to"])
                   for r in bus.rows if r["kind"] == "handler.state-changed"]
        assert changes == [
            (eh.IDLE, eh.RUNNING), (eh.RUNNING, eh.FAILED),
            (eh.FAILED, eh.RECOVERING), (eh.RECOVERING, eh.SUCCEEDED)]

    def test_error_callback_decline_raises_upward_as_event(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)

        def boom(ctx):
            raise ValueError("nope")

        rt.table.declare("h", ("work.item",), boom,
                         error_callback=lambda ctx: False,
                         negotiate_callback=lambda ctx: True)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        failed = [r["detail"] for r in bus.rows
                  if r["kind"] == "handler.failed"]
        assert failed
        assert failed[0].get("phase") == "error-callback-unhandled"
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        actions = [r["detail"]["action"] for r in bus.rows
                   if r["kind"] == "handler.react" and
                   r["detail"]["phase"] == "act"]
        assert actions == ["negotiate"]

    def test_error_callback_raising_is_itself_an_event(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)

        def boom(ctx):
            raise ValueError("nope")

        def broken_fix(ctx):
            raise RuntimeError("fixer broke")

        rt.table.declare("h", ("work.item",), boom,
                         error_callback=broken_fix)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        failed = [r["detail"] for r in bus.rows
                  if r["kind"] == "handler.failed"]
        assert any("error callback failed" in f["reason"] for f in failed)
        assert rt.looper.states["h"].state == eh.FAILED
        assert rt.looper.states["h"].escalated is True

    def test_sync_handler_stall_timeout_emits_handler_stalled(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        gate = asyncio.Event()

        async def hang(ctx):
            await gate.wait()

        rt.table.declare(
            "slow", ("work.item",), hang,
            state_machine=eh.StateMachineSpec(stall_timeout_s=0.02))
        asyncio.run(rt.handle(_event("work.item")))
        stalled = [r["detail"] for r in bus.rows
                   if r["kind"] == "handler.stalled"]
        assert stalled and stalled[0]["handler"] == "slow"
        assert stalled[0]["running_s"] > 0
        assert rt.looper.states["slow"].state == eh.FAILED

    def test_check_stalls_flags_running_handler(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        looper = _looper(ws, table, bus, clock=lambda: 100.0)
        sm = looper.states["h"]
        sm.state = eh.RUNNING
        looper._running_since["h"] = 0.0
        assert looper.check_stalls(now=10.0) == []
        stalled = looper.check_stalls(now=1000.0)
        assert stalled == ["h"]
        assert sm.state == eh.FAILED
        assert "handler.stalled" in bus.kinds()

    def test_react_handler_failure_escalates_without_recursion(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()

        class BadReAct(eh.ReActHandler):
            async def handle(self, ctx):
                raise ValueError("react handler broke")

        rt = el.HarnessRuntime(ws, react=BadReAct(), emit=bus.emit,
                               events_reader=bus.events)
        rt.table.declare("h", ("work.item",), lambda ctx: (_ for _ in ()).throw(
            ValueError("boom")))
        asyncio.run(rt.handle(_event("work.item")))
        steps = asyncio.run(bus.drive(rt.looper))
        assert steps < 20
        escalated = [r["detail"] for r in bus.rows
                     if r["kind"] == "handler.escalated"]
        assert any(e["handler"] == eh.REACT_HANDLER_ID for e in escalated)
        assert sum(1 for r in bus.rows
                   if r["kind"] == "handler.failed") < 10


class TestReActActions:
    def test_react_action_vocabulary_is_five_classes(self) -> None:
        assert eh.REACT_ACTIONS == ("retry", "fix", "degrade", "negotiate",
                                    "escalate")
        assert eh.REACT_PREFERENCE == eh.REACT_ACTIONS

    def test_react_retry_recovers_transient_failure(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        calls = {"n": 0}

        def transient(ctx):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("transient")
            return "ok"

        rt.table.declare("h", ("work.item",), transient)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert calls["n"] == 2
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        assert rt.looper.states["h"].escalated is False
        actions = [r["detail"]["action"] for r in bus.rows
                   if r["kind"] == "handler.react"]
        assert set(actions) == {"retry"}
        assert "handler.escalated" not in bus.kinds()

    def test_react_degrade_path_recovers(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)

        def missing_tool(ctx):
            raise ValueError("tool missing")

        rt.table.declare("h", ("work.item",), missing_tool,
                         degrade_callback=lambda ctx: True)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        acts = [r["detail"]["action"] for r in bus.rows
                if r["kind"] == "handler.react" and
                r["detail"]["phase"] == "act"]
        assert acts == ["degrade"]

    def test_react_fix_corrects_input_and_retries(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        seen: list = []

        def needs_input(ctx):
            if "repair" not in ctx.detail:
                raise ValueError("missing input")
            seen.append(ctx.detail["repair"])
            return "ok"

        rt.table.declare("h", ("work.item",), needs_input,
                         fix_callback=lambda ctx: {"repair": "v2"})
        asyncio.run(rt.handle(_event("work.item", {"raw": 1})))
        asyncio.run(bus.drive(rt.looper))
        assert seen == ["v2"]
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        acts = [r["detail"]["action"] for r in bus.rows
                if r["kind"] == "handler.react" and
                r["detail"]["phase"] == "act"]
        assert acts == ["fix"]

    def test_react_negotiate_path_recovers(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)

        def boom(ctx):
            raise ValueError("budget exhausted")

        rt.table.declare("h", ("work.item",), boom,
                         negotiate_callback=lambda ctx: True)
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert rt.looper.states["h"].state == eh.SUCCEEDED
        acts = [r["detail"]["action"] for r in bus.rows
                if r["kind"] == "handler.react" and
                r["detail"]["phase"] == "act"]
        assert acts == ["negotiate"]

    def test_react_escalates_after_the_cycle_ceiling(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = el.HarnessRuntime(
            ws, emit=bus.emit, events_reader=bus.events,
            react=eh.ReActHandler(max_cycles=2, emit=bus.emit))
        rt.table.declare(
            "h", ("work.item",),
            lambda ctx: (_ for _ in ()).throw(TimeoutError("transient")))
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert rt.looper.states["h"].state == eh.FAILED
        assert rt.looper.states["h"].escalated is True
        react = [r["detail"] for r in bus.rows if r["kind"] == "handler.react"]
        cycles = {r["cycle"] for r in react}
        assert cycles == {1, 2}
        escalated = [r["detail"] for r in bus.rows
                     if r["kind"] == "handler.escalated"]
        assert escalated and escalated[0]["handler"] == "h"
        act_actions = [r["action"] for r in react if r["phase"] == "act"]
        assert act_actions == ["retry", "retry", "escalate"]

    def test_react_custom_reasoner_is_injected(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        seen: list = []

        def reasoner(ctx):
            seen.append((ctx.handler, ctx.cycle, ctx.error_type))
            return eh.ReActReason("escalate", "custom policy")

        rt = el.HarnessRuntime(
            ws, emit=bus.emit, events_reader=bus.events,
            react=eh.ReActHandler(reasoner=reasoner, emit=bus.emit))
        rt.table.declare("h", ("work.item",),
                         lambda ctx: (_ for _ in ()).throw(ValueError("x")))
        asyncio.run(rt.handle(_event("work.item")))
        asyncio.run(bus.drive(rt.looper))
        assert seen and seen[0][0] == "h" and seen[0][1] == 1
        assert seen[0][2] == "ValueError"


class TestCascadeGate:
    def test_cascade_within_depth_routes_normally(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        chain = {"n": 0}

        def ping(ctx):
            chain["n"] += 1
            if chain["n"] < 3:
                bus.emit("loop.ping", {"n": chain["n"]})

        rt.table.declare("ping", ("loop.ping",), ping)
        bus.push("loop.ping", {})
        asyncio.run(bus.drive(rt.looper))
        assert chain["n"] == 3
        assert "handler.failed" not in bus.kinds()

    def test_cascade_depth_gate_emits_handler_failed_and_react_escalates(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)

        def ping(ctx):
            bus.emit("loop.ping", {})

        rt.table.declare("ping", ("loop.ping",), ping)
        bus.push("loop.ping", {})
        steps = asyncio.run(bus.drive(rt.looper))
        assert steps < 100
        failed = [r["detail"] for r in bus.rows
                  if r["kind"] == "handler.failed"]
        assert any("cascade depth" in f["reason"] for f in failed)
        assert any(f["handler"] == eh.CASCADE_HANDLER_ID for f in failed)
        assert any(r["kind"] == "handler.escalated" for r in bus.rows)
        assert len([r for r in bus.rows if r["kind"] == "loop.ping"]) <= (
            eh.CASCADE_DEPTH_MAX + 2)

    def test_cascade_depth_constant_is_declared(self) -> None:
        assert isinstance(eh.CASCADE_DEPTH_MAX, int)
        assert eh.CASCADE_DEPTH_MAX > 0
        assert isinstance(eh.REACT_MAX_CYCLES, int)
        assert isinstance(eh.STALL_TIMEOUT_S, float)


class TestHarnessRuntime:
    def test_runtime_bootstrap_validates_and_exposes_looper(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = _runtime(ws, bus)
        rt.bootstrap()
        assert rt.looper.table is rt.table
        assert rt.looper.states[eh.REACT_HANDLER_ID].state == eh.IDLE

    def test_cli_register_and_unregister_are_removed(self, tmp_path):
        ws = _ws(tmp_path)
        script = str(SCRIPTS / "event_loop.py")
        for cmd in ("register", "unregister"):
            proc = subprocess.run(
                [sys.executable, script, str(ws), cmd, "--session", "s1"],
                capture_output=True, text=True, timeout=60)
            assert proc.returncode == 2
            assert "removed" in proc.stderr
            assert "listen" in proc.stderr
            assert "resident" in proc.stderr
        assert not (ws / "runs" / ".event-loop.json").exists()

    def test_cli_help_lists_query_inject_and_loop_entries(self, tmp_path):
        ws = _ws(tmp_path)
        script = str(SCRIPTS / "event_loop.py")
        proc = subprocess.run(
            [sys.executable, script, "--help"],
            capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0
        for word in ("emit", "armed", "status", "listen"):
            assert word in proc.stdout
        assert "register" not in proc.stdout.split("usage")[0]

    def test_event_loop_taxonomy_declares_the_harness_kinds(self) -> None:
        import event_loop
        expected = {
            "handler.state-changed": ["handler", "from", "to"],
            "handler.failed": ["handler", "reason"],
            "handler.stalled": ["handler", "running_s"],
            "handler.react": ["handler", "phase", "action"],
            "handler.escalated": ["handler", "reason"],
            "invariant.violated": ["invariant", "reason"],
            "unexpected.state": ["reason"],
        }
        for kind, schema in expected.items():
            spec = event_loop.EVENTS[kind]
            assert spec["payload_schema"] == schema
            assert spec["producer"] == "scripts/rlvr/event_harness.py"
            assert kind in event_loop.HANDLERS
            assert event_loop.HANDLERS[kind]["severity_policy"] == "info"


# ------------------------------------------------------- strict contract pins

class _FakeLooper:
    """Records react_act calls and returns the scripted results."""

    def __init__(self, results=None, available=None):
        self.calls: list[tuple] = []
        self.results = list(results or [])
        self.available = set(available or ())

    def action_available(self, handler, action):
        return action in self.available

    async def react_act(self, handler, action, ctx):
        self.calls.append((handler, action, ctx))
        if self.results:
            return self.results.pop(0)
        return eh.ReActActResult(False, "done")


class TestHarnessStrict:
    def test_now_z_is_utc(self) -> None:
        from datetime import datetime, timezone
        got = eh._now_z()
        parsed = datetime.strptime(got, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
        delta = abs((datetime.now(timezone.utc) - parsed).total_seconds())
        assert delta < 5.0

    def test_resolve_ref_paths(self, tmp_path) -> None:
        assert eh._resolve_ref(None) is None
        assert eh._resolve_ref(len) is len
        with pytest.raises(TypeError, match="callback reference must be"):
            eh._resolve_ref(3)
        with pytest.raises(TypeError, match="callback reference must be"):
            eh._resolve_ref("nocolon")
        with pytest.raises(ValueError, match="malformed"):
            eh._resolve_ref(":name")
        with pytest.raises(ModuleNotFoundError):
            eh._resolve_ref("no_such_mod_qx:fn")
        with pytest.raises(AttributeError):
            eh._resolve_ref("rlvr.event_harness:no_such_attr_qx")
        with pytest.raises(TypeError, match="not callable"):
            eh._resolve_ref("rlvr.event_harness:IDLE")
        ref = "rlvr.event_harness:_now_z"
        assert eh._resolve_ref(ref) is eh._now_z

    def test_error_classes_payloads(self) -> None:
        err = eh.HandlerStalledError("too slow", 3)
        assert str(err) == "too slow" and err.running_s == 3.0
        assert eh.HandlerStalledError("x").running_s == 0.0
        exc = eh.CausalPreconditionError("h", "a.b", ["c.d", "e.f"])
        assert exc.handler_id == "h" and exc.event_kind == "a.b"
        assert exc.missing == ("c.d", "e.f")
        assert str(exc) == ("handler 'h' cannot handle 'a.b': causal "
                            "precondition(s) ['c.d', 'e.f'] not observed")

    def test_state_machine_spec_validate_all_errors(self) -> None:
        spec = eh.StateMachineSpec(
            initial="ghost", states=(eh.IDLE, eh.RUNNING),
            transitions=((eh.RUNNING, ("ghost_target",)),),
            stall_timeout_s=-1)
        errors = spec.validate()
        assert "initial state 'ghost' not declared" in errors
        assert "state 'idle' has no transition row" in errors
        assert "state 'running' has no transition row" not in errors
        assert "transition source 'running' not declared" not in errors
        assert "transition target 'ghost_target' not declared" in errors
        assert "stall_timeout_s must be a positive number" in errors
        bad_src = eh.StateMachineSpec(
            initial=eh.IDLE, states=(eh.IDLE,),
            transitions=(("nowhere", (eh.IDLE,)),), stall_timeout_s=1)
        assert "transition source 'nowhere' not declared" in bad_src.validate()
        assert "stall_timeout_s must be a positive number" in (
            eh.StateMachineSpec(stall_timeout_s=0).validate())
        assert "stall_timeout_s must be a positive number" in (
            eh.StateMachineSpec(stall_timeout_s=True).validate())

    def test_handler_state_machine_defaults_and_ts(self) -> None:
        sm = eh.HandlerStateMachine("h")
        assert sm.handler_id == "h" and sm.spec.stall_timeout_s == 120.0
        assert sm.state == eh.IDLE and sm.reason == ""
        assert sm.updated_ts == "" and sm.escalated is False
        assert sm.history == []
        old, new = sm.transition(eh.RUNNING)
        assert (old, new) == (eh.IDLE, eh.RUNNING)
        assert sm.reason == ""
        assert len(sm.updated_ts) == 20 and sm.updated_ts.endswith("Z")
        sm.transition(eh.SUCCEEDED, reason="ok", ts="T1")
        assert (sm.reason, sm.updated_ts) == ("ok", "T1")
        assert sm.history[-1] == (eh.RUNNING, eh.SUCCEEDED, "ok")
        for i in range(80):
            sm.transition(eh.RUNNING, reason=f"r{i}")
            sm.transition(eh.SUCCEEDED, reason=f"s{i}")
        assert len(sm.history) == 64
        assert sm.can("succeeded") is False
        snap = sm.snapshot()
        assert snap == {"state": eh.SUCCEEDED, "reason": "s79",
                        "updated_ts": snap["updated_ts"], "escalated": False}
        sm.escalated = True
        assert sm.snapshot()["escalated"] is True

    def test_handler_state_machine_restore_edges(self) -> None:
        spec = eh.StateMachineSpec()
        sm = eh.HandlerStateMachine.restore("hid", spec, {})
        assert sm.handler_id == "hid" and sm.state == eh.IDLE
        assert sm.reason == "" and sm.updated_ts == ""
        assert sm.escalated is False
        sm2 = eh.HandlerStateMachine.restore("h", spec, {
            "state": "bogus", "reason": "why", "updated_ts": "T",
            "escalated": 1})
        assert sm2.state == eh.IDLE and sm2.reason == "why"
        assert sm2.updated_ts == "T" and sm2.escalated is True
        sm3 = eh.HandlerStateMachine.restore("h", None, {
            "state": eh.FAILED})
        assert sm3.spec.stall_timeout_s == 120.0 and sm3.state == eh.FAILED

    def test_table_declare_dedupe_and_surface(self) -> None:
        table = eh.SubscriptionTable()
        sub = table.declare(" h1 ", ("a.b", "a.b", "a.c"), len,
                            requires={"a.c": ["a.b"]},
                            error_callback=len, fix_callback=len,
                            degrade_callback=len, negotiate_callback=len)
        assert sub.handler_id == "h1"
        assert sub.events == ("a.b", "a.c")
        assert sub.requires == {"a.c": ("a.b",)}
        assert len(table) == 1
        assert list(table) == [sub]
        assert table.get("h1") is sub and table.get("nope") is None
        assert table.kinds() == frozenset({"a.b", "a.c"})
        assert table.validate() == []
        assert sub.error_callback is len and sub.fix_callback is len
        assert sub.degrade_callback is len and sub.negotiate_callback is len
        assert sub.state_machine.initial == eh.IDLE

    def test_table_validate_exact_messages(self) -> None:
        table = eh.SubscriptionTable(known_kinds=("a.b",))
        table.declare("h", ("", "a.b"), None,
                      requires={"a.b": ("", "a.zzz"), "a.qq": ()})
        errors = table.validate()
        assert "handler 'h': empty event kind" in errors
        assert "handler 'h': callback is required" in errors
        assert "handler 'h': precondition for unlistened event 'a.qq'" in errors
        assert "handler 'h': empty precondition kind for 'a.b'" in errors
        assert "handler 'h': unknown precondition kind 'a.zzz'" in errors
        table2 = eh.SubscriptionTable(known_kinds=("a.b",))
        table2.declare("k", ("a.b",), len,
                       error_callback="no_such_qx:fn",
                       fix_callback="no_such_qx:fn",
                       degrade_callback="no_such_qx:fn",
                       negotiate_callback="no_such_qx:fn")
        joined = "\n".join(table2.validate())
        for role in ("error_callback", "fix_callback", "degrade_callback",
                     "negotiate_callback"):
            assert f"handler 'k': {role} 'no_such_qx:fn' does not resolve" \
                in joined
        table3 = eh.SubscriptionTable(known_kinds=("a.b",))
        table3.declare("z", ("a.b",), len)
        assert table3.validate() == []

    def test_causal_context_edges(self) -> None:
        ctx = eh.CausalContext([None, "", "a.b"])
        assert ctx.kinds() == frozenset({"a.b"})
        ctx.observe({"kind": ""})
        ctx.observe({"detail": {}})
        assert ctx.kinds() == frozenset({"a.b"})
        ctx.observe({"kind": "c.d"})
        assert ctx.has("c.d") is True and ctx.has("zz") is False
        assert eh.CausalContext.from_events(
            [{"kind": "x"}, {"nope": 1}]).kinds() == frozenset({"x"})

    def test_router_multi_and_declared_routes(self) -> None:
        table = eh.SubscriptionTable()
        table.declare("one", ("a.b",), len)
        table.declare("two", ("a.b", "c.d"), len)
        router = eh.Router(table)
        routes = router.route(_event("a.b"), eh.CausalContext())
        assert [r.subscription.handler_id for r in routes] == ["one", "two"]
        assert all(r.kind == "a.b" for r in routes)
        assert router.declared_routes() == {"a.b": ("one", "two"),
                                            "c.d": ("two",)}

    def test_event_context_surface(self) -> None:
        ctx = eh.EventContext({"kind": "a.b", "detail": {"x": 1},
                               "ts": "T", "origin": "probe"})
        assert ctx.kind == "a.b" and ctx.detail == {"x": 1}
        assert ctx.ts == "T" and ctx.origin == "probe"
        assert ctx.get("x") == 1 and ctx.get("missing", 5) == 5
        assert ctx.to_dict() == {"kind": "a.b", "detail": {"x": 1},
                                 "ts": "T", "origin": "probe"}
        assert repr(ctx) == "EventContext(kind='a.b', ts='T')"
        bare = eh.EventContext({"detail": "not-a-dict"})
        assert bare.kind == "" and bare.ts == ""
        assert bare.origin == "external" and bare.detail == {}
        c = {"a": {"b": 1}}
        wrapped = eh.EventContext({"detail": c})
        wrapped.detail["a"]["b"] = 9
        assert c["a"]["b"] == 9  # shallow snapshot (same contract as the legacy context)

    def test_send_forwards_or_skips(self) -> None:
        seen = []
        eh._send(lambda k, d: seen.append((k, d)), "k", {"x": 1})
        assert seen == [("k", {"x": 1})]
        eh._send(None, "k", {})  # inert, never raises

    def test_state_store_edges(self, tmp_path) -> None:
        ws = tmp_path / "ws"
        store = eh._HandlerStateStore(ws)
        assert store.load() == {}
        (ws / "runs").mkdir(parents=True)
        store.path.write_text("not-json", encoding="utf-8")
        assert store.load() == {}
        store.path.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
        assert store.load() == {}
        store.path.write_text(json.dumps(
            {"schema": eh.HANDLER_STATE_SCHEMA, "handlers": []}),
            encoding="utf-8")
        assert store.load() == {}
        store.path.write_text(json.dumps(
            {"schema": eh.HANDLER_STATE_SCHEMA, "handlers": {
                "h": {"state": "idle"}, "bad": "x"}}), encoding="utf-8")
        assert store.load() == {"h": {"state": "idle"}}
        docs = []
        orig = eh._send

        def capture(k, d):
            docs.append((k, d))
        store.save({"h": {"state": "running"}, "j": {"state": "idle"}})
        saved = json.loads(store.path.read_text(encoding="utf-8"))
        assert saved == {"schema": eh.HANDLER_STATE_SCHEMA,
                         "handlers": {"h": {"state": "running"},
                                      "j": {"state": "idle"}}}
        assert store.path.with_name(store.path.name + ".tmp").exists() is False
        assert orig is eh._send and docs == []

    def test_state_store_save_failure_is_loud(self, tmp_path, monkeypatch,
                                               capsys) -> None:
        ws = tmp_path / "ws"
        store = eh._HandlerStateStore(ws)
        monkeypatch.setattr(eh.os, "replace",
                            lambda *_a: (_ for _ in ()).throw(
                                OSError("rename broke")))
        store.save({"h": {"state": "idle"}})
        assert "handler state save FAILED (OSError: rename broke)" in (
            capsys.readouterr().err)

    def test_react_reasoner_contract(self) -> None:
        rh = eh.ReActHandler()
        assert rh.max_cycles == 3 and rh._looper is None and rh._emit is None
        ctx = eh.ReActContext(handler="h", event_kind="handler.failed",
                              reason="r", cycle=1,
                              error_type="ValueError")
        verdict = rh.default_reason(ctx)
        assert verdict == eh.ReActReason(
            "escalate", "no non-terminal action available")
        assert rh._retryable(ctx) is False
        assert rh._retryable(eh.ReActContext(
            "h", "", "", 1, error_type="TimeoutError")) is True
        assert rh._retryable(eh.ReActContext(
            "h", "", "", 1, error_type="ConnectionError")) is True
        assert rh._retryable(eh.ReActContext(
            "h", "", "", 1, error_type="OSError")) is True
        assert rh._retryable(eh.ReActContext(
            "h", "", "", 1, error_type="HandlerStalledError")) is True
        assert rh._retryable(eh.ReActContext(
            "h", eh.HANDLER_STALLED_KIND, "", 1)) is True
        looper = _FakeLooper(available={"fix"})
        rh.attach(looper)
        assert rh._looper is looper
        assert rh.default_reason(ctx) == eh.ReActReason(
            "fix", "available action: fix")
        looper2 = _FakeLooper(available={"retry", "fix"})
        rh.attach(looper2)
        assert rh.default_reason(eh.ReActContext(
            "h", "", "", 1, error_type="TimeoutError")).action == "retry"
        assert rh.default_reason(ctx).action == "fix"
        assert rh.default_reason(eh.ReActContext(
            "h", "", "", 1, error_type="TimeoutError")).action == "retry"
        looper3 = _FakeLooper(available=set())
        rh.attach(looper3)
        assert rh.default_reason(ctx) == eh.ReActReason(
            "escalate", "no non-terminal action available")
        emitted = []
        rh2 = eh.ReActHandler(emit=lambda k, d: emitted.append((k, d)))
        rh2.emit_event("k", {"a": 1})
        assert emitted == [("k", {"a": 1})]
        rh2.emit_event("k2", {"b": 2})
        assert emitted[-1] == ("k2", {"b": 2})
        rh3 = eh.ReActHandler()
        rh3.emit_event("k", {})  # no emitter: inert

    def test_react_handle_cycle_shapes(self) -> None:
        class _Ctx:
            kind = "handler.failed"

            def __init__(self, detail):
                self.detail = detail

        async def run():
            looper = _FakeLooper(results=[eh.ReActActResult(True, "fixed")])
            rh = eh.ReActHandler(reasoner=lambda c: eh.ReActReason(
                "retry", f"try {c.cycle}"))
            emitted = []
            rh2_emit = emitted.append
            rh._emit = lambda k, d: rh2_emit((k, d))
            rh.attach(looper)
            out = await rh.handle(_Ctx({"handler": "h", "reason": "why",
                                        "error": "E", "error_type": "OSError"}))
            assert out == {"recovered": True, "action": "retry", "cycles": 1}
            assert looper.calls[0][0] == "h" and looper.calls[0][1] == "retry"
            call_ctx = looper.calls[0][2]
            assert call_ctx == eh.ReActContext(
                handler="h", event_kind="handler.failed", reason="why",
                cycle=1, error="E", error_type="OSError")
            assert emitted == [
                ("handler.react", {"handler": "h", "phase": "reason",
                                   "action": "retry", "reason": "try 1",
                                   "cycle": 1}),
                ("handler.react", {"handler": "h", "phase": "act",
                                   "action": "retry", "reason": "fixed",
                                   "cycle": 1}),
                ("handler.react", {"handler": "h", "phase": "observe",
                                   "action": "retry", "reason": "fixed",
                                   "cycle": 1, "recovered": True})]
            # invariant fallback reason + empty detail defaults
            looper2 = _FakeLooper(results=[eh.ReActActResult(True, "ok")])
            rh.attach(looper2)
            out2 = await rh.handle(_Ctx({"handler": "h",
                                         "invariant": "inv-x"}))
            assert out2["action"] == "retry" and out2["cycles"] == 1
            assert looper2.calls[0][2].reason == "inv-x"
            assert looper2.calls[0][2].error == ""
            assert looper2.calls[0][2].error_type == ""
            looper3 = _FakeLooper(results=[eh.ReActActResult(True, "ok")])
            rh.attach(looper3)
            out3 = await rh.handle(_Ctx({}))
            assert out3 == {"recovered": True, "action": "retry",
                            "cycles": 1}
        asyncio.run(run())

    def test_react_exhausted_exact(self) -> None:
        async def run():
            looper = _FakeLooper()
            rh = eh.ReActHandler()
            rh.attach(looper)
            emitted = []
            rh._emit = lambda k, d: emitted.append((k, d))
            out = await rh._exhausted("h", "why", "E", "ValueError", 0)
            assert out == {"recovered": False, "action": "escalate",
                           "cycles": 0}
            call_ctx = looper.calls[0][2]
            assert call_ctx.handler == "h" and call_ctx.cycle == 1
            assert call_ctx.event_kind == "" and call_ctx.reason == "why"
            assert call_ctx.error == "E"
            assert call_ctx.error_type == "ValueError"
            assert looper.calls[0][1] == "escalate"
            assert emitted[0] == ("handler.react", {
                "handler": "h", "phase": "reason", "action": "escalate",
                "reason": "reaction cycles exhausted", "cycle": 1})
            assert emitted[1] == ("handler.react", {
                "handler": "h", "phase": "act", "action": "escalate",
                "reason": "done", "cycle": 0})
            assert emitted[2] == ("handler.react", {
                "handler": "h", "phase": "observe", "action": "escalate",
                "reason": "done", "cycle": 0, "recovered": False})
            looper_none = eh.ReActHandler()
            out2 = await looper_none._exhausted("h", "r", "", "", 1)
            assert out2 == {"recovered": False, "action": "escalate",
                            "cycles": 1}
        asyncio.run(run())


class TestLooperStrict:
    def _make(self, ws, bus, table=None, **kw):
        table = table or eh.SubscriptionTable()
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events, **kw)
        return table, looper

    def test_emit_event_and_registry_reader(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table, looper = self._make(ws, bus)
        looper.emit_event("a.b", {"x": 1})
        assert bus.rows[-1]["kind"] == "a.b"
        assert el.EventLooper(ws, table=table).emit_event("a.b", {}) is None
        reg = ws / "runs" / ".event-loop.json"
        assert looper._read_registry() == []
        reg.write_text("{bad", encoding="utf-8")
        assert looper._read_registry() == []
        reg.write_text(json.dumps({"events": "x"}), encoding="utf-8")
        assert looper._read_registry() == []
        reg.write_text(json.dumps({"events": [{"eid": "e1", "kind": "k"},
                                              "junk"]}), encoding="utf-8")
        assert looper._read_registry() == [{"eid": "e1", "kind": "k"}]

    def test_causal_seeds_from_registry_events(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        (ws / "runs" / ".event-loop.json").write_text(json.dumps(
            {"events": [{"kind": "seeded.kind"}]}), encoding="utf-8")
        table = eh.SubscriptionTable()
        looper = el.EventLooper(ws, table=table)
        assert looper.causal.has("seeded.kind") is True
        assert looper.states == {}
        assert looper.store.path == ws / eh.HANDLER_STATE_REL

    def test_bootstrap_react_reset_and_takeover_resume(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare(eh.REACT_HANDLER_ID, eh.EXCEPTION_EVENT_KINDS,
                      lambda ctx: None)
        table.declare("h", ("a.b",), lambda ctx: None)
        store = eh._HandlerStateStore(ws)
        store.save({
            eh.REACT_HANDLER_ID: {"state": eh.RUNNING},
            "h": {"state": eh.REACTING},
        })
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events)
        looper.bootstrap()
        assert looper.states[eh.REACT_HANDLER_ID].state == eh.IDLE
        assert looper.states[eh.REACT_HANDLER_ID].reason == "restart-rearm"
        assert looper.states["h"].state == eh.FAILED
        assert looper.states["h"].reason == "restart-rearm:reacting"
        kinds = [r["kind"] for r in bus.rows]
        assert kinds.count("handler.failed") == 1
        failed = [r for r in bus.rows if r["kind"] == "handler.failed"][0]
        assert failed["detail"] == {
            "handler": "h",
            "reason": "restart-rearm: takeover interrupted (reacting)"}
        changes = [r["detail"] for r in bus.rows
                   if r["kind"] == "handler.state-changed"]
        assert {c["handler"] for c in changes} == {eh.REACT_HANDLER_ID, "h"}
        before = len(bus.rows)
        looper.bootstrap()  # idempotent
        assert len(bus.rows) == before

    def test_bootstrap_recovering_handler_rearms_as_failed(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        eh._HandlerStateStore(ws).save({"h": {"state": eh.RECOVERING}})
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events)
        looper.bootstrap()
        assert looper.states["h"].state == eh.FAILED
        assert looper.states["h"].reason == "restart-rearm:recovering"

    def test_default_context_factory_is_event_context(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        got = {}
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: got.setdefault("ctx", ctx))
        looper = self._make(ws, bus, table=table)[1]
        asyncio.run(looper.handle(_event("a.b", {"n": 1}, eid="e1")))
        assert isinstance(got["ctx"], eh.EventContext)
        assert got["ctx"].detail == {"n": 1}

    def test_state_for_creates_missing_state(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table, looper = self._make(ws, bus)
        sm = looper._state_for("ghost")
        assert sm.handler_id == "ghost" and sm.state == eh.IDLE
        assert sm.spec.stall_timeout_s == eh.STALL_TIMEOUT_S
        assert looper._state_for("ghost") is sm

    def test_handle_ignores_non_mapping_and_synthetic_ids(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        calls = []
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: calls.append(1))
        looper = self._make(ws, bus, table=table)[1]
        asyncio.run(looper.handle(["not-a-mapping"]))
        assert calls == []
        ev = {"kind": "a.b", "detail": {"x": 1}, "ts": "t"}
        asyncio.run(looper.handle(ev))
        asyncio.run(looper.handle(dict(ev)))
        assert calls == [1]
        assert el.EventLooper._synthetic_eid(ev).startswith("syn-")

    def test_emit_failure_tracks_root_depth(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table, looper = self._make(ws, bus)
        looper.emit_failure({"handler": "h", "reason": "r"})
        assert len(bus.rows) == 1
        eid = bus.rows[0]["eid"]
        assert looper._depth[eid] == 0 and looper._producer[eid] == "h"

    def test_error_callback_receives_error_context(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = el.HarnessRuntime(ws, emit=bus.emit, events_reader=bus.events)
        seen = {}

        def boom(ctx):
            raise ValueError("bad")

        def erc(ctx):
            seen.update(kind=ctx.kind, origin=ctx.origin, detail=ctx.detail)
            return True
        rt.table.declare("h", ("work.item",), boom, error_callback=erc)
        asyncio.run(rt.handle(_event("work.item", {"a": 1}, eid="x1")))
        asyncio.run(bus.drive(rt.looper))
        assert seen["kind"] == "work.item"
        assert seen["origin"] == "error-callback"
        assert seen["detail"] == {"handler": "h", "error": "ValueError: bad",
                                  "error_type": "ValueError"}
        assert rt.looper.states["h"].state == eh.SUCCEEDED

    def test_react_failed_escalates_without_loop(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        _, looper = self._make(ws, bus)
        looper._react_failed(el._InvokeResult(
            False, error="ValueError: broken", error_type="ValueError"))
        row = bus.rows[-1]
        assert row["kind"] == "handler.escalated"
        assert row["detail"] == {
            "handler": eh.REACT_HANDLER_ID,
            "reason": "ReAct handler failed: ValueError: broken",
            "event_type": "ValueError"}

    def test_check_stalls_multi_and_missing_timestamp(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("a", ("x.y",), lambda ctx: None,
                      state_machine=eh.StateMachineSpec(stall_timeout_s=10))
        table.declare("b", ("x.y",), lambda ctx: None,
                      state_machine=eh.StateMachineSpec(stall_timeout_s=50))
        looper = self._make(ws, bus, table=table, clock=lambda: 100.0)[1]
        looper.states["a"].state = eh.RUNNING
        looper.states["b"].state = eh.RUNNING
        looper._running_since["a"] = 95.0
        assert looper.check_stalls(now=100.0) == []
        assert looper.check_stalls(now=105.0) == ["a"]
        assert looper.states["a"].state == eh.FAILED
        assert bus.rows[-1]["detail"] == {"handler": "a", "running_s": 10.0}
        assert looper.check_stalls(now=1000.0) == []  # no timestamp for b
        looper._running_since["b"] = 900.0
        assert looper.check_stalls(now=1000.0) == ["b"]

    def test_action_available_matrix(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("plain", ("a.b",), lambda ctx: None)
        table.declare("full", ("a.b",), lambda ctx: None,
                      fix_callback=lambda c: None,
                      degrade_callback=lambda c: True,
                      negotiate_callback=lambda c: True)
        looper = self._make(ws, bus, table=table)[1]
        assert looper.action_available("x", "bogus") is False
        assert looper.action_available("x", "escalate") is True
        assert looper.action_available("plain", "retry") is True
        assert looper.action_available("plain", "fix") is False
        assert looper.action_available("plain", "degrade") is False
        assert looper.action_available("plain", "negotiate") is False
        assert looper.action_available("full", "fix") is True
        assert looper.action_available("full", "degrade") is True
        assert looper.action_available("full", "negotiate") is True
        assert looper.action_available("ghost", "retry") is False
        assert looper.action_available("ghost", "escalate") is True

    def test_react_act_edges(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None,
                      fix_callback=lambda c: None,
                      degrade_callback=lambda c: False,
                      negotiate_callback=lambda c: (_ for _ in ()).throw(
                          RuntimeError("neg broke")))
        looper = self._make(ws, bus, table=table)[1]
        res = asyncio.run(looper.react_act("h", "bogus",
                                           eh.ReActContext("h", "", "", 1)))
        assert res == eh.ReActActResult(
            False, "action 'bogus' unavailable for 'h'")
        looper.states["h"].state = eh.SUCCEEDED
        res2 = asyncio.run(looper.react_act(
            "h", "retry", eh.ReActContext("h", "", "", 1)))
        assert res2 == eh.ReActActResult(
            False, "handler 'h' in state 'succeeded' cannot enter the "
                   "ReAct takeover")
        looper.states["h"].state = eh.FAILED
        res3 = asyncio.run(looper.react_act(
            "h", "fix", eh.ReActContext("h", "", "", 1)))
        assert res3 == eh.ReActActResult(
            False, "fix declined or returned no correction mapping")
        assert looper.states["h"].state == eh.FAILED
        looper.states["h"].state = eh.FAILED
        res4 = asyncio.run(looper.react_act(
            "h", "degrade", eh.ReActContext("h", "", "", 1)))
        assert res4 == eh.ReActActResult(False, "degrade_callback declined")
        looper.states["h"].state = eh.FAILED
        res5 = asyncio.run(looper.react_act(
            "h", "negotiate", eh.ReActContext("h", "", "", 1)))
        assert res5 == eh.ReActActResult(
            False, "negotiate_callback failed: RuntimeError: neg broke")
        looper.states["h"].state = eh.FAILED
        res6 = asyncio.run(looper.react_act(
            "h", "retry", eh.ReActContext("h", "", "", 1)))
        assert res6 == eh.ReActActResult(
            True, "retry recovered the handler")
        assert looper.states["h"].state == eh.SUCCEEDED

    def test_react_act_fix_success_and_failure(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        seen = []

        def needs(ctx):
            if "fix" not in ctx.detail:
                raise ValueError("missing")
            seen.append(ctx.detail["fix"])

        table.declare("h", ("a.b",), needs,
                      fix_callback=lambda c: {"fix": "v"})
        rt = el.HarnessRuntime(ws, emit=bus.emit, events_reader=bus.events)
        rt.table = table
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events, react=rt.react)
        looper.states.setdefault("react", eh.HandlerStateMachine("react"))
        asyncio.run(looper.handle(_event("a.b", {"raw": 1}, eid="f1")))
        looper.states["h"].state = eh.FAILED
        res = asyncio.run(looper.react_act(
            "h", "fix", eh.ReActContext("h", "", "", 1)))
        assert res == eh.ReActActResult(
            True, "fix corrected the input and the handler recovered")
        assert seen == ["v"]
        assert looper.states["h"].state == eh.SUCCEEDED

    def test_react_escalate_transitions_and_persists(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()
        table.declare("h", ("a.b",), lambda ctx: None)
        table.declare("idle_h", ("a.b",), lambda ctx: None)
        looper = self._make(ws, bus, table=table)[1]
        looper.states["h"].state = eh.REACTING
        res = asyncio.run(looper.react_act(
            "h", "escalate", eh.ReActContext("h", "", "out of options", 1)))
        assert res == eh.ReActActResult(False, "escalated to a human")
        sm = looper.states["h"]
        assert sm.state == eh.FAILED and sm.escalated is True
        assert sm.reason == "react:escalate"
        assert bus.rows[-1]["kind"] == "handler.escalated"
        assert bus.rows[-1]["detail"] == {"handler": "h",
                                          "reason": "out of options"}
        persisted = eh._HandlerStateStore(ws).load()
        assert persisted["h"]["escalated"] is True
        # an idle handler (causal-precondition refusal) marks escalated
        # without an illegal transition
        res2 = asyncio.run(looper.react_act(
            "idle_h", "escalate", eh.ReActContext("idle_h", "", "r", 1)))
        assert res2 == eh.ReActActResult(False, "escalated to a human")
        assert looper.states["idle_h"].state == eh.IDLE
        assert looper.states["idle_h"].escalated is True
        # unknown handler (cascade pseudo-handler) only emits
        res3 = asyncio.run(looper.react_act(
            "cascade", "escalate", eh.ReActContext("cascade", "", "deep", 1)))
        assert res3 == eh.ReActActResult(False, "escalated to a human")
        assert bus.rows[-1]["detail"] == {"handler": "cascade",
                                          "reason": "deep"}

    def test_react_retry_failed_reason_and_fix_raise(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        table = eh.SubscriptionTable()

        def bad(ctx):
            raise ValueError("nope")

        def bad_fix(c):
            raise RuntimeError("fixer broke")
        table.declare("h", ("a.b",), bad, fix_callback=bad_fix)
        looper = self._make(ws, bus, table=table)[1]
        looper.states["h"].state = eh.FAILED
        res = asyncio.run(looper.react_act(
            "h", "retry", eh.ReActContext("h", "", "", 1)))
        assert res == eh.ReActActResult(False, "retry failed: ValueError: nope")
        looper.states["h"].state = eh.FAILED
        res2 = asyncio.run(looper.react_act(
            "h", "fix", eh.ReActContext("h", "", "", 1)))
        assert res2 == eh.ReActActResult(
            False, "fixer failed: RuntimeError: fixer broke")
        assert looper.states["h"].state == eh.FAILED

    def test_react_retry_without_last_event_uses_empty_context(self, tmp_path):
        ws = _ws(tmp_path)
        bus = _Bus()
        seen = []
        table = eh.SubscriptionTable()

        def cb(ctx):
            seen.append(ctx.kind)
        table.declare("h", ("a.b",), cb)
        looper = self._make(ws, bus, table=table)[1]
        looper.states["h"].state = eh.FAILED
        res = asyncio.run(looper.react_act(
            "h", "retry", eh.ReActContext("h", "", "", 1)))
        assert res.recovered is True and seen == [""]

    def test_runtime_react_emit_binding(self, tmp_path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        rt = el.HarnessRuntime(ws, emit=bus.emit, events_reader=bus.events)
        assert rt.react._emit == bus.emit
        own = []
        given = eh.ReActHandler(emit=lambda k, d: own.append((k, d)))
        el.HarnessRuntime(ws, emit=bus.emit, events_reader=bus.events,
                          react=given)
        assert given._emit is not None
        given.emit_event("k", {})
        assert own == [("k", {})]
        rt2 = el.HarnessRuntime(ws, events_reader=bus.events,
                                react=eh.ReActHandler())
        assert rt2.react._emit is None
        rt2.react.emit_event("k", {})  # inert without emitter
