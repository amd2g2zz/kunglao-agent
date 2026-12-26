# -*- coding: utf-8 -*-
"""tests/test_seven_step_r1a2.py — the seven-step handler declaration
skeleton (R1a2) and its declaration-completeness validation.

The eight lifecycle handlers (dts_sample / subtask_resolve /
chain_compile / step_handoff / verify_dispatch / settle_gate /
env_update / state_transition) are declared on the SubscriptionTable
with listened events, a placeholder callback, a per-handler state
machine, causal preconditions and an error-callback face. The business
algorithms land in R1b/R1c/R2; the router refuses an incomplete table.
"""
from __future__ import annotations

import asyncio
import sys
from collections import deque
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_loop  # noqa: E402
from rlvr import event_harness as eh  # noqa: E402
from rlvr import event_looper as el  # noqa: E402
from rlvr import seven_step as ss  # noqa: E402


class _Bus:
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

    def kinds(self) -> list[str]:
        return [r["kind"] for r in self.rows]


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _event(kind: str, detail: dict | None = None, eid: str = "x1") -> dict:
    return {"ts": "2026-12-26T00:00:00Z", "kind": kind,
            "detail": dict(detail or {}), "eid": eid}


class TestSevenStepDeclarations:
    def test_eight_declarations_carry_the_declared_face(self) -> None:
        decls = ss.SevenStepDeclarations()
        items = decls.declarations()
        assert tuple(d.handler_id for d in items) == (
            "dts_sample", "subtask_resolve", "chain_compile",
            "step_handoff", "verify_dispatch", "settle_gate",
            "env_update", "state_transition")
        assert len(items) == 8
        for decl in items:
            assert decl.events
            assert all(kind in event_loop.EVENTS for kind in decl.events)
            assert callable(decl.callback)
            assert callable(decl.error_callback)
            assert isinstance(decl.state_machine, eh.StateMachineSpec)
            assert decl.state_machine.validate() == []
            assert isinstance(decl.requires, dict)
            for kind, prereqs in decl.requires.items():
                assert kind in decl.events
                assert prereqs
                assert all(p in event_loop.EVENTS for p in prereqs)

    def test_declared_lifecycle_edges_match_the_cascade(self) -> None:
        by_id = {d.handler_id: d for d in ss.SevenStepDeclarations().declarations()}
        assert by_id["dts_sample"].events == (
            "claims.changed", "worker.completed")
        assert by_id["dts_sample"].produces == ("claim.selected",)
        assert by_id["subtask_resolve"].events == ("claim.selected",)
        assert by_id["subtask_resolve"].produces == ("subtask.resolved",)
        assert by_id["chain_compile"].events == ("subtask.resolved",)
        assert by_id["chain_compile"].produces == ("chain.compiled",)
        assert by_id["step_handoff"].events == ("step.completed",)
        assert by_id["step_handoff"].produces == ("step.started",)
        assert by_id["verify_dispatch"].events == ("chain.delivered",)
        assert by_id["verify_dispatch"].produces == ("verify.verified",)
        assert by_id["settle_gate"].events == ("verify.verified",)
        assert by_id["settle_gate"].produces == ("settle.settled",)
        assert by_id["env_update"].events == ("settle.settled",)
        assert by_id["env_update"].produces == ("env.updated",)
        assert by_id["state_transition"].events == ("env.updated",)
        assert set(by_id["state_transition"].produces) == {
            "claims.changed", "loop.exit"}
        assert by_id["verify_dispatch"].requires == {
            "chain.delivered": ("chain.compiled",)}

    def test_placeholder_callbacks_are_inert(self) -> None:
        cb = ss.PlaceholderCallback("dts_sample")
        assert cb(None) is None
        assert cb.calls == [None] or len(cb.calls) == 1
        err = ss.PlaceholderErrorCallback("dts_sample")
        assert err(None) is False

    def test_declare_into_a_known_kinds_table_validates_clean(self) -> None:
        table = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        decls = ss.SevenStepDeclarations()
        declared = decls.declare_into(table)
        assert set(declared) == set(ss.SEVEN_STEP_HANDLERS)
        assert table.validate() == []
        assert decls.missing(table) == ()
        assert decls.validate_against(table) == []
        for hid in ss.SEVEN_STEP_HANDLERS:
            sub = table.get(hid)
            assert sub is not None and sub.callback is not None
            assert sub.error_callback is not None


class TestSevenStepCompleteness:
    def _table_without(self, missing: str) -> eh.SubscriptionTable:
        table = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        decls = ss.SevenStepDeclarations()
        for decl in decls.declarations():
            if decl.handler_id == missing:
                continue
            table.declare(decl.handler_id, decl.events, decl.callback,
                          state_machine=decl.state_machine,
                          requires=dict(decl.requires),
                          error_callback=decl.error_callback)
        return table

    def test_router_completeness_rejects_a_missing_declaration(
            self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        table = self._table_without("env_update")
        decls = ss.SevenStepDeclarations()
        assert decls.missing(table) == ("env_update",)
        errors = decls.validate_against(table)
        assert errors and "env_update" in errors[0]
        router = eh.Router(
            table, required_handlers=ss.SEVEN_STEP_HANDLERS)
        assert any("env_update" in err
                   for err in router.validate_completeness())
        looper = el.EventLooper(ws, table=table, router=router,
                                emit=_Bus().emit)
        with pytest.raises(ValueError, match="env_update") as exc:
            looper.bootstrap()
        assert "required handler" in str(exc.value)

    def test_complete_declaration_table_passes_router_start(
            self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        table = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        ss.SevenStepDeclarations().declare_into(table)
        router = eh.Router(
            table, required_handlers=ss.SEVEN_STEP_HANDLERS)
        assert router.validate_completeness() == []
        bus = _Bus()
        looper = el.EventLooper(ws, table=table, router=router,
                                emit=bus.emit, events_reader=bus.events)
        looper.bootstrap()
        assert all(lid in looper.states for lid in ss.SEVEN_STEP_HANDLERS)

    def test_harness_runtime_required_handlers_is_optional(self,
                                                             tmp_path: Path):
        ws = _ws(tmp_path)
        bus = _Bus()
        ok = el.HarnessRuntime(ws, emit=bus.emit,
                               events_reader=bus.events)
        ok.bootstrap()  # no completeness requirement declared -> green
        strict = el.HarnessRuntime(
            ws, emit=bus.emit, events_reader=bus.events,
            required_handlers=ss.SEVEN_STEP_HANDLERS)
        with pytest.raises(ValueError, match="dts_sample"):
            strict.bootstrap()


class TestSevenStepRuntime:
    def _looper(self, ws: Path, bus: _Bus, decls: ss.SevenStepDeclarations
                ) -> el.EventLooper:
        table = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        decls.declare_into(table)
        router = eh.Router(
            table, required_handlers=ss.SEVEN_STEP_HANDLERS)
        looper = el.EventLooper(ws, table=table, router=router,
                                emit=bus.emit, events_reader=bus.events)
        looper.bootstrap()
        return looper

    def test_placeholder_handler_runs_through_the_state_machine(
            self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        calls: list[str] = []

        def record(ctx):
            calls.append(ctx.kind)

        decls = ss.SevenStepDeclarations(
            callbacks={"dts_sample": record})
        looper = self._looper(ws, bus, decls)
        asyncio.run(looper.handle(_event("worker.completed",
                                         {"worker": "w-1"}, eid="e1")))
        assert calls == ["worker.completed"]
        assert looper.states["dts_sample"].state == eh.SUCCEEDED
        # the placeholder performs no business algorithm: no produced event
        assert "claim.selected" not in bus.kinds()

    def test_causal_precondition_gates_verify_dispatch(
            self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        bus = _Bus()
        looper = self._looper(ws, bus, ss.SevenStepDeclarations())
        asyncio.run(looper.handle(_event(
            "chain.delivered", {"claim": "C-1", "chain": "ch-1"}, eid="d1")))
        assert "invariant.violated" in bus.kinds()
        violation = next(r for r in bus.rows
                         if r["kind"] == "invariant.violated")
        assert violation["detail"]["handler"] == "verify_dispatch"
        assert looper.states["verify_dispatch"].state == eh.IDLE
        asyncio.run(looper.handle(_event(
            "chain.compiled", {"claim": "C-1", "chain": "ch-1"}, eid="c1")))
        asyncio.run(looper.handle(_event(
            "chain.delivered", {"claim": "C-1", "chain": "ch-1"}, eid="d2")))
        assert looper.states["verify_dispatch"].state == eh.SUCCEEDED
        assert sum(1 for r in bus.rows
                   if r["kind"] == "invariant.violated") == 1

    def test_production_build_harness_declares_steps_and_watchers(
            self, tmp_path: Path) -> None:
        ws = _ws(tmp_path)
        queue: asyncio.Queue = asyncio.Queue()
        looper = event_loop._build_harness(ws,
                                           queue_sink=queue.put_nowait)
        assert looper.router.required_handlers == ss.SEVEN_STEP_HANDLERS
        for hid in ss.SEVEN_STEP_HANDLERS:
            assert looper.table.get(hid) is not None
        assert looper.table.get(eh.REACT_HANDLER_ID) is not None
        assert set(looper.watchers) == {
            "file-diff", "registry", "subagent", "worker-msg", "deadline"}
        looper.bootstrap()  # the complete declaration set passes router start
