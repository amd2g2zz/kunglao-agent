# -*- coding: utf-8 -*-
"""rlvr/event_looper.py — the pure event-driven looper + harness runtime.

`EventLooper` consumes one event at a time, routes it through the Router
of rlvr.event_harness, drives each handler's state machine, invokes the
declared callback, emits the observability events, escalates failures
(the declared error callback first, then the ReAct subscription) and
gates event cascades by depth. It never executes handler business logic
itself — only routing, state-machine progression and observability.
`HarnessRuntime` is the assembled runtime wired into the resident loop.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .event_harness import (
    CASCADE_DEPTH_MAX,
    CASCADE_HANDLER_ID,
    EXCEPTION_EVENT_KINDS,
    FAILED,
    HANDLER_ESCALATED_KIND,
    HANDLER_FAILED_KIND,
    HANDLER_STALLED_KIND,
    HANDLER_STATE_CHANGED_KIND,
    IDLE,
    INVARIANT_VIOLATED_KIND,
    REACT_ACTIONS,
    REACT_HANDLER_ID,
    REACTING,
    RECOVERING,
    RUNNING,
    STALLED_ERROR_TYPE,
    STALL_TIMEOUT_S,
    SUCCEEDED,
    UNEXPECTED_STATE_KIND,
    CausalContext,
    CausalPreconditionError,
    HandlerStalledError,
    HandlerStateMachine,
    ReActActResult,
    ReActContext,
    ReActHandler,
    Route,
    Router,
    StateMachineSpec,
    Subscription,
    SubscriptionTable,
    _HandlerStateStore,
    _default_context,
    _now_z,
    _send,
)


@dataclass(frozen=True)
class _InvokeResult:
    """One callback invocation outcome (internal looper receipt)."""
    ok: bool
    error: str = ""
    error_type: str = ""


class EventLooper:
    """The pure event-driven looper: consumes one event at a time, routes
    it through the Router, drives each handler's state machine, invokes
    the declared callback, emits observability events, escalates failures
    (declared error callback first, then the ReAct subscription) and
    gates event cascades by depth. It never executes handler business
    logic itself — only routing, state-machine progression and
    observability."""

    def __init__(self, ws: Path | str, *, table: SubscriptionTable,
                 react: ReActHandler | None = None,
                 emit: Callable[[str, dict], Any] | None = None,
                 events_reader: Callable[[], list[dict]] | None = None,
                 context_factory: Callable[[dict], Any] | None = None,
                 clock: Callable[[], float] | None = None,
                 router: Router | None = None,
                 store: _HandlerStateStore | None = None,
                 causal: CausalContext | None = None,
                 queue_sink: Callable[[dict], Any] | None = None,
                 required_handlers: Iterable[str] | None = None):
        self.ws = Path(ws)
        self.table = table
        self.router = router or Router(
            table, required_handlers=required_handlers)
        self.react = react
        if react is not None:
            react.attach(self)
        self._emit_fn = emit
        self._queue_sink = queue_sink
        self._events_reader = events_reader or self._read_registry
        self._context_factory = context_factory or _default_context
        self._clock = clock or time.monotonic
        self.store = store or _HandlerStateStore(self.ws)
        self.causal = (causal if causal is not None
                       else CausalContext.from_events(self._events_reader()))
        self.states: dict[str, HandlerStateMachine] = {
            sub.handler_id: HandlerStateMachine(sub.handler_id,
                                                sub.state_machine)
            for sub in table}
        self.watchers: dict[str, Any] = {}
        self._depth: dict[str, int] = {}
        self._producer: dict[str, str] = {}
        self._processed: dict[str, int] = {}
        self._last_event: dict[str, dict] = {}
        self._running_since: dict[str, float] = {}
        self._started = False

    # -- public faces -----------------------------------------------------

    def emit_event(self, kind: str, detail: dict) -> None:
        _send(self._emit_fn, kind, detail)

    def emit_failure(self, detail: dict) -> None:
        """Emit one handler.failed row and track it as a fresh cascade
        root (used by the cascade depth gate)."""
        before = self._event_ids()
        self.emit_event(HANDLER_FAILED_KIND, detail)
        for eid in self._event_ids() - before:
            self._depth[eid] = 0
            self._producer[eid] = str(
                detail.get("handler") or CASCADE_HANDLER_ID)

    def _read_registry(self) -> list[dict]:
        path = self.ws / "runs" / ".event-loop.json"
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        events = doc.get("events") if isinstance(doc, dict) else None
        if not isinstance(events, list):
            return []
        return [dict(e) for e in events if isinstance(e, dict)]

    # -- the watcher rack (Reactor sources; loop-attached components) ------

    def attach(self, watcher: Any) -> Any:
        """Attach one Reactor watcher declaratively (held inside the
        loop; emits raw events into the loop queue only). Duplicate
        names and non-watcher objects refuse loudly."""
        name = str(getattr(watcher, "name", "") or "").strip()
        required = ("tick", "bind", "poll", "delay", "fault")
        if not name or not all(callable(getattr(watcher, attr, None))
                               for attr in required):
            raise TypeError(
                "watcher must carry name and callable tick/bind/poll/"
                "delay/fault (a rlvr.event_sources.Watcher)")
        if name in self.watchers:
            raise ValueError(
                f"watcher {name!r} is already attached — every source has "
                "exactly one watcher")
        watcher.bind(emit=self.emit_event, enqueue=self._queue_sink)
        self.watchers[name] = watcher
        return watcher

    def poll_watchers(self, now: float | None = None) -> int:
        """Drive every due watcher once; a raising watcher is isolated as
        a handler.failed event (the ReAct takeover observes it) and its
        backoff advances."""
        moment = float(self._clock() if now is None else now)
        total = 0
        for watcher in list(self.watchers.values()):
            try:
                total += int(watcher.tick(moment))
            except (KeyboardInterrupt, SystemExit, GeneratorExit,
                    asyncio.CancelledError):
                raise
            except BaseException as exc:  # noqa: BLE001 — watcher isolation
                self._watcher_fault(watcher, exc, moment)
        return total

    def next_watcher_delay(self, now: float | None = None) -> float:
        """Seconds until the earliest attached watcher is due (1.0 when
        no watcher is attached)."""
        if not self.watchers:
            return 1.0
        moment = float(self._clock() if now is None else now)
        return max(0.0, min(float(w.delay(moment))
                            for w in self.watchers.values()))

    def _watcher_fault(self, watcher: Any, exc: BaseException,
                       now: float) -> None:
        name = str(getattr(watcher, "name", "") or
                   type(watcher).__name__)
        watcher.fault(now)
        self.emit_event(HANDLER_FAILED_KIND, {
            "handler": f"watcher:{name}",
            "reason": f"{type(exc).__name__}: {exc}",
            "phase": "watcher-poll",
            "source": type(watcher).__name__,
        })

    def _event_ids(self) -> set[str]:
        return {str(e.get("eid") or "") for e in self._events_reader()
                if e.get("eid")}

    def bootstrap(self) -> None:
        """Loop start: validate the subscription table (including the
        router's required-handler completeness), restore persisted
        handler states (restart-rearm), re-enter the ReAct takeover for
        handlers interrupted mid-run, and prime the attached watchers
        (baseline snapshots + pending registry rows)."""
        if self._started:
            return
        errors = list(self.table.validate())
        errors.extend(self.router.validate_completeness())
        if errors:
            raise ValueError("subscription table invalid at loop start:\n  "
                             + "\n  ".join(errors))
        self._started = True
        for sub in self.table:
            self.states.setdefault(
                sub.handler_id,
                HandlerStateMachine(sub.handler_id, sub.state_machine))
        persisted = self.store.load()
        for hid, sm in self.states.items():
            doc = persisted.get(hid)
            if isinstance(doc, dict):
                restored = HandlerStateMachine.restore(hid, sm.spec, doc)
                sm.state = restored.state
                sm.reason = restored.reason
                sm.updated_ts = restored.updated_ts
                sm.escalated = restored.escalated
        for hid, sm in self.states.items():
            self._resume_persisted(hid, sm)
        self._persist()
        self.poll_watchers()

    def _resume_persisted(self, hid: str, sm: HandlerStateMachine) -> None:
        if hid == REACT_HANDLER_ID:
            if sm.state != IDLE:
                old = sm.state
                sm.state = IDLE
                sm.reason = "restart-rearm"
                sm.updated_ts = _now_z()
                self.emit_event(HANDLER_STATE_CHANGED_KIND, {
                    "handler": hid, "from": old, "to": IDLE,
                    "reason": "restart-rearm"})
            return
        if sm.state == RUNNING:
            self._transition(sm, FAILED, "restart-rearm")
            self.emit_event(HANDLER_FAILED_KIND, {
                "handler": hid,
                "reason": "restart-rearm: interrupted while running"})
        elif sm.state in (REACTING, RECOVERING):
            old = sm.state
            self._transition(sm, FAILED, f"restart-rearm:{old}")
            self.emit_event(HANDLER_FAILED_KIND, {
                "handler": hid,
                "reason": f"restart-rearm: takeover interrupted ({old})"})

    def _state_for(self, handler_id: str) -> HandlerStateMachine:
        sm = self.states.get(handler_id)
        if sm is None:
            sub = self.table.get(handler_id)
            spec = sub.state_machine if sub is not None else None
            sm = HandlerStateMachine(handler_id, spec)
            self.states[handler_id] = sm
        return sm

    def _transition(self, sm: HandlerStateMachine, target: str,
                    reason: str = "") -> None:
        old, new = sm.transition(target, reason=reason)
        self.emit_event(HANDLER_STATE_CHANGED_KIND, {
            "handler": sm.handler_id, "from": old, "to": new,
            "reason": reason})
        self._persist()

    def _persist(self) -> None:
        self.store.save({hid: sm.snapshot()
                         for hid, sm in self.states.items()})

    async def handle(self, event: Mapping[str, Any]) -> None:
        """Consume one event: dedupe, cascade gate, causal observation,
        route through the Router, then hand each route to its handler."""
        if not isinstance(event, Mapping):
            return
        eid = str(event.get("eid") or self._synthetic_eid(event))
        if self._seen_event(eid):
            return
        depth = int(self._depth.pop(eid, 0))
        if depth > CASCADE_DEPTH_MAX:
            self._cascade_gate(event, depth)
            return
        self.causal.observe(event)
        try:
            routes = self.router.route(event, self.causal)
        except CausalPreconditionError as exc:
            self.emit_event(INVARIANT_VIOLATED_KIND, {
                "invariant": "causal-precondition", "reason": str(exc),
                "handler": exc.handler_id})
            return
        for route in routes:
            await self._dispatch(route, event, depth)

    def _seen_event(self, eid: str) -> bool:
        if eid in self._processed:
            return True
        self._processed[eid] = 1
        if len(self._processed) > 4096:
            self._processed.pop(next(iter(self._processed)))
        return False

    @staticmethod
    def _synthetic_eid(event: Mapping[str, Any]) -> str:
        payload = json.dumps(
            [event.get("ts"), event.get("kind"), event.get("detail")],
            sort_keys=True, ensure_ascii=False, default=str)
        return "syn-" + str(abs(hash(payload)))

    def _cascade_gate(self, event: Mapping[str, Any], depth: int) -> None:
        producer = self._producer.get(str(event.get("eid") or ""),
                                      CASCADE_HANDLER_ID)
        self.emit_failure({
            "handler": CASCADE_HANDLER_ID,
            "reason": f"cascade depth {depth} exceeds ceiling "
                      f"{CASCADE_DEPTH_MAX}",
            "source_handler": producer, "depth": depth,
            "event_kind": str(event.get("kind") or "")})

    def _track_children(self, before: set[str], depth: int,
                        handler_id: str) -> None:
        for eid in self._event_ids() - before:
            self._depth[eid] = depth + 1
            self._producer[eid] = handler_id
        if len(self._depth) > 4096:
            for stale in list(self._depth)[:1024]:
                self._depth.pop(stale, None)
                self._producer.pop(stale, None)

    async def _dispatch(self, route: Route, event: Mapping[str, Any],
                        depth: int) -> None:
        sub = route.subscription
        sm = self._state_for(sub.handler_id)
        if sm.state == RUNNING:
            self.emit_event(UNEXPECTED_STATE_KIND, {
                "reason": f"handler {sub.handler_id!r} is already running",
                "handler": sub.handler_id, "event_kind": route.kind})
            return
        self._last_event[sub.handler_id] = dict(event)
        ctx = self._context_factory(dict(event))
        before = self._event_ids()
        try:
            result = await self._invoke(sub, ctx)
            if not result.ok:
                await self._escalate(sub, result, depth)
        finally:
            self._track_children(before, depth, sub.handler_id)

    async def _invoke(self, sub: Subscription, ctx: Any) -> _InvokeResult:
        sm = self._state_for(sub.handler_id)
        self._transition(sm, RUNNING, f"event:{getattr(ctx, 'kind', '')}")
        self._running_since[sub.handler_id] = float(self._clock())
        try:
            await self._call(sub.callback, ctx,
                             timeout=sub.state_machine.stall_timeout_s)
        except HandlerStalledError as exc:
            self._transition(sm, FAILED, "stalled")
            self.emit_event(HANDLER_STALLED_KIND, {
                "handler": sub.handler_id,
                "running_s": float(exc.running_s)})
            return _InvokeResult(False, error=str(exc),
                                 error_type=STALLED_ERROR_TYPE)
        except (KeyboardInterrupt, SystemExit, GeneratorExit,
                asyncio.CancelledError):
            raise
        except BaseException as exc:  # noqa: BLE001 — handler isolation cage
            self._transition(sm, FAILED, f"error:{type(exc).__name__}")
            return _InvokeResult(
                False, error=f"{type(exc).__name__}: {exc}",
                error_type=type(exc).__name__)
        finally:
            self._running_since.pop(sub.handler_id, None)
        self._transition(sm, SUCCEEDED, "callback-returned")
        return _InvokeResult(True)

    async def _call(self, callback: Any, ctx: Any, *,
                    timeout: float | None = None) -> Any:
        result = callback(ctx)
        if not inspect.isawaitable(result):
            return result
        if timeout is None or timeout <= 0:
            return await result
        return await self._await_bounded(result, timeout)

    async def _await_bounded(self, coro: Any, timeout: float) -> Any:
        task = asyncio.ensure_future(coro)
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout)
        except TimeoutError:
            if task.done():
                return task.result()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            raise HandlerStalledError(
                f"handler exceeded {timeout}s", running_s=timeout)

    async def _escalate(self, sub: Subscription, result: _InvokeResult,
                        depth: int) -> None:
        """Three-tier escalation: the declared error callback first; a
        decline or a raising error callback raises upward as an event;
        the ReAct subscription takes over from the handler.failed row."""
        if result.error_type == STALLED_ERROR_TYPE:
            return  # handler.stalled was already emitted -> ReAct
        hid = sub.handler_id
        if hid == REACT_HANDLER_ID:
            self._react_failed(result)
            return
        if sub.error_callback is not None:
            before = self._event_ids()
            handled = await self._run_error_callback(sub, result)
            self._track_children(before, depth, hid)
            if handled:
                return
            return
        before = self._event_ids()
        self.emit_event(HANDLER_FAILED_KIND, {
            "handler": hid, "reason": result.error,
            "error_type": result.error_type})
        self._track_children(before, depth, hid)

    async def _run_error_callback(self, sub: Subscription,
                                  result: _InvokeResult) -> bool:
        hid = sub.handler_id
        sm = self._state_for(hid)
        err_ctx = self._context_factory({
            "kind": str((self._last_event.get(hid) or {}).get("kind") or ""),
            "detail": {"handler": hid, "error": result.error,
                       "error_type": result.error_type},
            "ts": _now_z(), "origin": "error-callback"})
        try:
            handled = await self._call(sub.error_callback, err_ctx)
        except (KeyboardInterrupt, SystemExit, GeneratorExit,
                asyncio.CancelledError):
            raise
        except BaseException as exc:  # noqa: BLE001 — error-callback cage
            self.emit_event(HANDLER_FAILED_KIND, {
                "handler": hid,
                "reason": f"error callback failed: "
                          f"{type(exc).__name__}: {exc}",
                "phase": "error-callback"})
            return False
        if not handled:
            self.emit_event(HANDLER_FAILED_KIND, {
                "handler": hid, "reason": result.error,
                "error_type": result.error_type,
                "phase": "error-callback-unhandled"})
            return False
        if sm.state == FAILED:
            self._transition(sm, RECOVERING, "error-callback")
            self._transition(sm, SUCCEEDED, "error-callback")
        return True

    def _react_failed(self, result: _InvokeResult) -> None:
        self.emit_event(HANDLER_ESCALATED_KIND, {
            "handler": REACT_HANDLER_ID,
            "reason": f"ReAct handler failed: {result.error}",
            "event_type": result.error_type})

    def check_stalls(self, now: float | None = None) -> list[str]:
        """Event-driven stall probe (called on the loop's existing poll
        beat, never a timer): a handler running past its declared stall
        timeout emits handler.stalled and fails into the ReAct takeover."""
        moment = float(self._clock() if now is None else now)
        stalled: list[str] = []
        for hid, sm in self.states.items():
            if sm.state != RUNNING:
                continue
            started = self._running_since.get(hid)
            sub = self.table.get(hid)
            timeout = (sub.state_machine.stall_timeout_s if sub
                       else STALL_TIMEOUT_S)
            if started is None or moment - started < timeout:
                continue
            self._running_since.pop(hid, None)
            self._transition(sm, FAILED, "stalled")
            self.emit_event(HANDLER_STALLED_KIND, {
                "handler": hid, "running_s": round(moment - started, 3)})
            stalled.append(hid)
        return stalled

    # -- the ReAct action executors (the looper's privileged edge) --------

    def action_available(self, handler_id: str, action: str) -> bool:
        if action not in REACT_ACTIONS:
            return False
        if action == "escalate":
            return True
        sub = self.table.get(handler_id)
        if sub is None:
            return False
        if action == "retry":
            return sub.callback is not None
        attr = {"fix": "fix_callback", "degrade": "degrade_callback",
                "negotiate": "negotiate_callback"}.get(action)
        return bool(attr and getattr(sub, attr) is not None)

    async def react_act(self, handler_id: str, action: str,
                        ctx: ReActContext) -> ReActActResult:
        """Execute one ReAct action class against the failed handler."""
        if action == "escalate":
            return self._react_escalate(handler_id, ctx)
        if not self.action_available(handler_id, action):
            return ReActActResult(
                False, f"action {action!r} unavailable for {handler_id!r}")
        if handler_id not in self.states:
            return ReActActResult(
                False, f"handler {handler_id!r} is not declared")
        sm = self.states[handler_id]
        try:
            self._begin_react(sm)
        except ValueError as exc:
            return ReActActResult(False, str(exc))
        if action == "retry":
            return await self._react_retry(sm, handler_id)
        if action == "fix":
            return await self._react_fix(sm, handler_id, ctx)
        attr = ("degrade_callback" if action == "degrade"
                else "negotiate_callback")
        return await self._react_callback(sm, handler_id, attr, ctx)

    def _begin_react(self, sm: HandlerStateMachine) -> None:
        if sm.state not in (FAILED, REACTING):
            raise ValueError(
                f"handler {sm.handler_id!r} in state {sm.state!r} cannot "
                "enter the ReAct takeover")
        if sm.state == FAILED:
            self._transition(sm, REACTING, "react-takeover")
        self._transition(sm, RECOVERING, "react-act")

    async def _react_retry(self, sm: HandlerStateMachine,
                           handler_id: str) -> ReActActResult:
        sub = self.table.get(handler_id)
        event = self._last_event.get(handler_id) or {"kind": "", "detail": {}}
        result = await self._invoke(sub, self._context_factory(dict(event)))
        if result.ok:
            return ReActActResult(True, "retry recovered the handler")
        return ReActActResult(False, f"retry failed: {result.error}")

    async def _react_fix(self, sm: HandlerStateMachine, handler_id: str,
                         ctx: ReActContext) -> ReActActResult:
        sub = self.table.get(handler_id)
        try:
            corrections = await self._call(sub.fix_callback, ctx)
        except (KeyboardInterrupt, SystemExit, GeneratorExit,
                asyncio.CancelledError):
            raise
        except BaseException as exc:  # noqa: BLE001 — fixer isolation
            self._transition(sm, FAILED, "react:fix-error")
            return ReActActResult(
                False, f"fixer failed: {type(exc).__name__}: {exc}")
        if not isinstance(corrections, dict) or not corrections:
            self._transition(sm, FAILED, "react:fix-declined")
            return ReActActResult(False, "fix declined or returned no "
                                        "correction mapping")
        event = dict(self._last_event.get(handler_id)
                     or {"kind": "", "detail": {}})
        detail = dict(event.get("detail") or {})
        detail.update(corrections)
        event["detail"] = detail
        result = await self._invoke(sub, self._context_factory(event))
        if result.ok:
            return ReActActResult(True, "fix corrected the input and the "
                                        "handler recovered")
        return ReActActResult(False, f"fix retry failed: {result.error}")

    async def _react_callback(self, sm: HandlerStateMachine, handler_id: str,
                              attr: str, ctx: ReActContext
                              ) -> ReActActResult:
        sub = self.table.get(handler_id)
        callback = getattr(sub, attr)
        try:
            handled = await self._call(callback, ctx)
        except (KeyboardInterrupt, SystemExit, GeneratorExit,
                asyncio.CancelledError):
            raise
        except BaseException as exc:  # noqa: BLE001 — action isolation
            self._transition(sm, FAILED, f"react:{attr}-error")
            return ReActActResult(
                False, f"{attr} failed: {type(exc).__name__}: {exc}")
        if not handled:
            self._transition(sm, FAILED, f"react:{attr}-declined")
            return ReActActResult(False, f"{attr} declined")
        self._transition(sm, SUCCEEDED, f"react:{attr}")
        return ReActActResult(True, f"{attr} recovered the handler")

    def _react_escalate(self, handler_id: str, ctx: ReActContext
                        ) -> ReActActResult:
        sm = self.states.get(handler_id)
        if sm is not None:
            if sm.state in (REACTING, RECOVERING):
                self._transition(sm, FAILED, "react:escalate")
            sm.escalated = True
            self._persist()
        self.emit_event(HANDLER_ESCALATED_KIND, {"handler": handler_id,
                                           "reason": ctx.reason})
        return ReActActResult(False, "escalated to a human")


class HarnessRuntime:
    """The assembled pure event-driven harness for one workspace: the
    subscription table (declared handlers), the Router, the handler
    state store and the ReAct takeover wired into one EventLooper. The
    ReAct takeover is itself declared as a subscription (no implicit
    handler exists)."""

    def __init__(self, ws: Path | str, *,
                 known_kinds: Iterable[str] | None = None,
                 emit: Callable[[str, dict], Any] | None = None,
                 events_reader: Callable[[], list[dict]] | None = None,
                 context_factory: Callable[[dict], Any] | None = None,
                 clock: Callable[[], float] | None = None,
                 react: ReActHandler | None = None,
                 store: _HandlerStateStore | None = None,
                 queue_sink: Callable[[dict], Any] | None = None,
                 required_handlers: Iterable[str] | None = None) -> None:
        self.ws = Path(ws)
        self.table = SubscriptionTable(known_kinds=known_kinds)
        self.react = react if react is not None else ReActHandler(emit=emit)
        if getattr(self.react, "_emit", None) is None and emit is not None:
            self.react._emit = emit
        self.table.declare(
            REACT_HANDLER_ID, EXCEPTION_EVENT_KINDS, self.react.handle,
            state_machine=StateMachineSpec())
        self.looper = EventLooper(
            self.ws, table=self.table, react=self.react, emit=emit,
            events_reader=events_reader, context_factory=context_factory,
            clock=clock, store=store, queue_sink=queue_sink,
            required_handlers=required_handlers)

    def bootstrap(self) -> None:
        self.looper.bootstrap()

    async def handle(self, event: Mapping[str, Any]) -> None:
        await self.looper.handle(event)

    def check_stalls(self, now: float | None = None) -> list[str]:
        return self.looper.check_stalls(now)
