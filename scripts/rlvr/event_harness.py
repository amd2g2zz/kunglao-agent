# -*- coding: utf-8 -*-
"""rlvr/event_harness.py — the pure event-driven harness core.

The event loop is ONE resident process mounted on the Claude Code shell
background; the listener is an internal component of the loop, and the
handler surface is a DECLARATIVE subscription table. This module is the
harness core the later handlers register on:

  * SubscriptionTable — the triple declaration (listened events,
    callback, per-handler state machine) plus the optional causal
    preconditions and the escalation callbacks (error / fix / degrade /
    negotiate). Every handler is declared; unknown kinds, duplicate ids,
    malformed state machines and unresolved callbacks refuse at
    validation time.
  * Router — the declarative route table: event looper -> router ->
    handler. Only declared subscriptions are routable (no implicit
    handler); a causal precondition is checked against the observed
    event kinds and an unmet precondition raises (fail loud, never a
    silent drop).
  * HandlerStateMachine — the loop-driven state machine (idle -> running
    -> succeeded / failed -> reacting -> recovering); every transition is
    an observable event; states persist across loop restarts.
  * ReActHandler — the looper takeover for exception events: Reason ->
    Act -> Observe cycles over the five action classes (retry / fix /
    degrade / negotiate / escalate) until the failed handler recovers or
    the escalation ends the loop.
The EventLooper and the assembled HarnessRuntime live in
rlvr.event_looper.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

#: event kinds this module emits (declared in scripts/event_loop.py EVENTS)
HANDLER_STATE_CHANGED_KIND = "handler.state-changed"
HANDLER_FAILED_KIND = "handler.failed"
HANDLER_STALLED_KIND = "handler.stalled"
HANDLER_REACT_KIND = "handler.react"
HANDLER_ESCALATED_KIND = "handler.escalated"
INVARIANT_VIOLATED_KIND = "invariant.violated"
UNEXPECTED_STATE_KIND = "unexpected.state"

#: the exception-event kinds the ReAct handler subscribes to
EXCEPTION_EVENT_KINDS = (
    HANDLER_FAILED_KIND, HANDLER_STALLED_KIND,
    INVARIANT_VIOLATED_KIND, UNEXPECTED_STATE_KIND,
)

#: handler state-machine vocabulary
IDLE = "idle"
RUNNING = "running"
SUCCEEDED = "succeeded"
FAILED = "failed"
REACTING = "reacting"
RECOVERING = "recovering"
HANDLER_STATES = (IDLE, RUNNING, SUCCEEDED, FAILED, REACTING, RECOVERING)

#: legal transitions (the loop-side state machine; one declaration)
TRANSITIONS: dict[str, tuple[str, ...]] = {
    IDLE: (RUNNING,),
    RUNNING: (SUCCEEDED, FAILED),
    SUCCEEDED: (RUNNING,),
    FAILED: (RUNNING, REACTING, RECOVERING),
    REACTING: (RECOVERING, FAILED),
    RECOVERING: (RUNNING, SUCCEEDED, FAILED),
}

#: the ReAct action vocabulary (five classes) and the default preference
REACT_ACTIONS = ("retry", "fix", "degrade", "negotiate", "escalate")
REACT_PREFERENCE = ("retry", "fix", "degrade", "negotiate", "escalate")
#: transient error classes a retry may clear
TRANSIENT_ERRORS = (TimeoutError, ConnectionError, OSError)
#: ReAct cycle ceiling per exception event
REACT_MAX_CYCLES = 3
#: running-handler stall timeout (seconds) -> handler.stalled -> ReAct
STALL_TIMEOUT_S = 120.0
#: event-cascade depth ceiling (deeper cascades -> handler.failed -> ReAct)
CASCADE_DEPTH_MAX = 8
#: handler state persistence across loop restarts (restart-rearm)
HANDLER_STATE_SCHEMA = "handler-states/1"
HANDLER_STATE_REL = Path("runs") / ".handler-states.json"
#: the subscription-table handler id of the ReAct takeover itself
REACT_HANDLER_ID = "react"
#: the pseudo-handler id the cascade depth gate escalates as
CASCADE_HANDLER_ID = "cascade"
#: the event kind a running handler that exceeded its stall timeout stalls
STALLED_ERROR_TYPE = "HandlerStalledError"


def _now_z() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _send(emit: Callable[[str, dict], Any] | None, kind: str,
          detail: dict) -> None:
    """Forward one observability event to the injected emitter (None is a
    silent-inert test seam, never a swallowed fault)."""
    if emit is not None:
        emit(kind, detail)


def _resolve_ref(ref: Any) -> Any:
    """Resolve a callback reference: a callable passes through; a
    'module:qualname' string imports and walks the attribute."""
    if ref is None or callable(ref):
        return ref
    if not isinstance(ref, str) or ":" not in ref:
        raise TypeError(f"callback reference must be callable or "
                        f"'module:qualname', got {ref!r}")
    module_name, _, attrs = ref.rpartition(":")
    if not module_name or not attrs:
        raise ValueError(f"callback reference {ref!r} is malformed")
    import importlib
    obj: Any = importlib.import_module(module_name)
    for part in attrs.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"callback reference {ref!r} is not callable")
    return obj


class HandlerStalledError(TimeoutError):
    """A handler callback exceeded its declared running stall timeout."""

    def __init__(self, reason: str, running_s: float = 0.0):
        super().__init__(reason)
        self.running_s = float(running_s)


class CausalPreconditionError(RuntimeError):
    """A subscription's causal prerequisite was not observed — the route
    refuses loudly (never a silent drop)."""

    def __init__(self, handler_id: str, event_kind: str,
                 missing: Iterable[str]):
        self.handler_id = str(handler_id)
        self.event_kind = str(event_kind)
        self.missing = tuple(str(m) for m in missing)
        super().__init__(
            f"handler {self.handler_id!r} cannot handle {self.event_kind!r}: "
            f"causal precondition(s) {list(self.missing)} not observed")


@dataclass(frozen=True)
class StateMachineSpec:
    """The per-handler state-machine declaration (the third leg of the
    subscription triple): initial state, state set, legal transitions and
    the running stall timeout."""
    initial: str = IDLE
    states: tuple[str, ...] = HANDLER_STATES
    transitions: tuple[tuple[str, tuple[str, ...]], ...] = tuple(
        TRANSITIONS.items())
    stall_timeout_s: float = STALL_TIMEOUT_S

    def transition_map(self) -> dict[str, tuple[str, ...]]:
        return dict(self.transitions)

    def validate(self) -> list[str]:
        """Every state/transition/stall declaration must be well-formed."""
        errors: list[str] = []
        if self.initial not in self.states:
            errors.append(f"initial state {self.initial!r} not declared")
        for state in self.states:
            if state not in self.transition_map():
                errors.append(f"state {state!r} has no transition row")
        for source, targets in self.transitions:
            if source not in self.states:
                errors.append(f"transition source {source!r} not declared")
            for target in targets:
                if target not in self.states:
                    errors.append(
                        f"transition target {target!r} not declared")
        if not isinstance(self.stall_timeout_s, (int, float)) \
                or isinstance(self.stall_timeout_s, bool) \
                or self.stall_timeout_s <= 0:
            errors.append("stall_timeout_s must be a positive number")
        return errors


class HandlerStateMachine:
    """One handler's live state machine (driven by the looper only).

    The looper owns progression and observability; a handler callback
    never mutates its own state. An illegal edge refuses loudly."""

    def __init__(self, handler_id: str, spec: StateMachineSpec | None = None):
        self.handler_id = str(handler_id)
        self.spec = spec or StateMachineSpec()
        self.state = self.spec.initial
        self.reason = ""
        self.updated_ts = ""
        self.escalated = False
        self.history: list[tuple[str, str, str]] = []

    def can(self, target: str) -> bool:
        """Whether the declared transition table allows state -> target."""
        return target in self.spec.transition_map().get(self.state, ())

    def transition(self, target: str, *, reason: str = "",
                   ts: str = "") -> tuple[str, str]:
        """Apply one legal transition; returns (from, to). An unknown
        state or an illegal edge raises ValueError (fail loud)."""
        if target not in self.spec.states:
            raise ValueError(
                f"handler {self.handler_id!r}: unknown state {target!r}")
        if not self.can(target):
            raise ValueError(
                f"handler {self.handler_id!r}: illegal transition "
                f"{self.state!r} -> {target!r}")
        old = self.state
        self.state = target
        self.reason = str(reason)
        self.updated_ts = str(ts) or _now_z()
        self.history.append((old, target, self.reason))
        if len(self.history) > 64:
            self.history = self.history[-64:]
        return old, target

    def snapshot(self) -> dict:
        return {"state": self.state, "reason": self.reason,
                "updated_ts": self.updated_ts,
                "escalated": bool(self.escalated)}

    @classmethod
    def restore(cls, handler_id: str, spec: StateMachineSpec | None,
                doc: Mapping[str, Any]) -> "HandlerStateMachine":
        """Rebuild a persisted handler state (unknown states fall back
        to the declared initial state)."""
        sm = cls(handler_id, spec)
        state = str(doc.get("state") or "")
        if state in sm.spec.states:
            sm.state = state
        sm.reason = str(doc.get("reason") or "")
        sm.updated_ts = str(doc.get("updated_ts") or "")
        sm.escalated = bool(doc.get("escalated"))
        return sm


@dataclass(frozen=True)
class Subscription:
    """One declared handler subscription: the triple declaration
    (listened events, callback, per-handler state machine) plus the
    optional causal preconditions and the escalation callbacks."""
    handler_id: str
    events: tuple[str, ...]
    callback: Any
    state_machine: StateMachineSpec = field(default_factory=StateMachineSpec)
    requires: dict[str, tuple[str, ...]] = field(default_factory=dict)
    error_callback: Any = None
    fix_callback: Any = None
    degrade_callback: Any = None
    negotiate_callback: Any = None


class SubscriptionTable:
    """The declarative subscription table: every handler is declared
    here as (listened events, callback, state machine); no implicit
    handler exists. Validation refuses unknown event kinds, duplicate
    ids, malformed state machines, malformed causal preconditions and
    unresolved callbacks."""

    def __init__(self, known_kinds: Iterable[str] | None = None):
        self._known: frozenset[str] | None = (
            frozenset(known_kinds) if known_kinds is not None else None)
        self._subscriptions: dict[str, Subscription] = {}

    def declare(self, handler_id: str, events: Iterable[str], callback: Any,
                *, state_machine: StateMachineSpec | None = None,
                requires: Mapping[str, Iterable[str]] | None = None,
                error_callback: Any = None, fix_callback: Any = None,
                degrade_callback: Any = None,
                negotiate_callback: Any = None) -> Subscription:
        """Declare one handler (the triple + optional extras); duplicate
        ids and empty ids refuse loudly."""
        hid = str(handler_id or "").strip()
        if not hid:
            raise ValueError("subscription handler_id must be non-empty")
        if hid in self._subscriptions:
            raise ValueError(f"handler {hid!r} is already declared — "
                             "every handler has exactly one declaration")
        sub = Subscription(
            handler_id=hid,
            events=tuple(dict.fromkeys(str(e) for e in events)),
            callback=callback,
            state_machine=state_machine or StateMachineSpec(),
            requires={str(k): tuple(str(v) for v in vs)
                      for k, vs in (requires or {}).items()},
            error_callback=error_callback, fix_callback=fix_callback,
            degrade_callback=degrade_callback,
            negotiate_callback=negotiate_callback)
        self._subscriptions[hid] = sub
        return sub

    def validate(self) -> list[str]:
        """Every declared subscription must be complete and resolvable."""
        errors: list[str] = []
        for sub in self._subscriptions.values():
            errors.extend(self._validate_one(sub))
        return errors

    def _validate_one(self, sub: Subscription) -> list[str]:
        hid = sub.handler_id
        out: list[str] = []
        if not sub.events:
            out.append(f"handler {hid!r}: declares no listened events")
        for kind in sub.events:
            if not kind:
                out.append(f"handler {hid!r}: empty event kind")
            elif self._known is not None and kind not in self._known:
                out.append(f"handler {hid!r}: unknown event kind {kind!r}")
        out.extend(f"handler {hid!r}: {err}"
                   for err in sub.state_machine.validate())
        out.extend(self._validate_requires(sub))
        out.extend(self._validate_callbacks(sub))
        return out

    def _validate_requires(self, sub: Subscription) -> list[str]:
        out: list[str] = []
        hid = sub.handler_id
        for kind, prereqs in sub.requires.items():
            if kind not in sub.events:
                out.append(f"handler {hid!r}: precondition for unlistened "
                           f"event {kind!r}")
            for prereq in prereqs:
                if not prereq:
                    out.append(f"handler {hid!r}: empty precondition kind "
                               f"for {kind!r}")
                elif self._known is not None and prereq not in self._known:
                    out.append(f"handler {hid!r}: unknown precondition "
                               f"kind {prereq!r}")
        return out

    def _validate_callbacks(self, sub: Subscription) -> list[str]:
        out: list[str] = []
        hid = sub.handler_id
        if sub.callback is None:
            out.append(f"handler {hid!r}: callback is required")
        roles = (("callback", sub.callback),
                 ("error_callback", sub.error_callback),
                 ("fix_callback", sub.fix_callback),
                 ("degrade_callback", sub.degrade_callback),
                 ("negotiate_callback", sub.negotiate_callback))
        for role, ref in roles:
            if ref is None:
                continue
            try:
                _resolve_ref(ref)
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError) as exc:
                out.append(f"handler {hid!r}: {role} {ref!r} does not "
                           f"resolve ({type(exc).__name__}: {exc})")
        return out

    def get(self, handler_id: str) -> Subscription | None:
        return self._subscriptions.get(str(handler_id))

    def subscriptions_for(self, kind: str) -> tuple[Subscription, ...]:
        """Subscriptions listening to one event kind (declaration order)."""
        return tuple(s for s in self._subscriptions.values()
                     if kind in s.events)

    def handler_ids(self) -> tuple[str, ...]:
        return tuple(self._subscriptions)

    def kinds(self) -> frozenset[str]:
        return frozenset(k for s in self._subscriptions.values()
                         for k in s.events)

    def blind_spots(self, kinds: Iterable[str]) -> tuple[str, ...]:
        """Declared kinds no subscription listens to (a visible blind
        spot the validation face names, never a silent one)."""
        covered = self.kinds()
        return tuple(sorted(k for k in kinds if k not in covered))

    def __len__(self) -> int:
        return len(self._subscriptions)

    def __iter__(self):
        return iter(self._subscriptions.values())


class CausalContext:
    """The observed causal state: the event kinds the stream has carried
    so far (seeded from the registry, updated as events are consumed).
    The causal-precondition face of the subscription table reads ONLY
    this — never a policy rule."""

    def __init__(self, kinds: Iterable[str] = ()):
        self._seen: set[str] = {str(k) for k in kinds if k}

    @classmethod
    def from_events(cls, events: Iterable[Mapping[str, Any]]
                    ) -> "CausalContext":
        ctx = cls()
        for event in events:
            ctx.observe(event)
        return ctx

    def observe(self, event: Mapping[str, Any]) -> None:
        kind = str(event.get("kind") or "")
        if kind:
            self._seen.add(kind)

    def has(self, kind: str) -> bool:
        return str(kind) in self._seen

    def kinds(self) -> frozenset[str]:
        return frozenset(self._seen)


@dataclass(frozen=True)
class Route:
    """One resolved route: the looper hands the route to the handler's
    state machine and callback."""
    subscription: Subscription
    kind: str


class Router:
    """The declarative route table: event looper -> router -> handler.
    Only subscriptions declared in the table are routable (no implicit
    handler); an unmet causal precondition raises loudly. An optional
    required-handler list is the declaration-completeness check the loop
    start enforces (a missing declaration is a red start)."""

    def __init__(self, table: SubscriptionTable, *,
                 required_handlers: Iterable[str] | None = None):
        self.table = table
        req = tuple(str(h or "").strip()
                    for h in (required_handlers or ()))
        if any(not h for h in req):
            raise ValueError("required_handlers must be non-empty ids")
        self.required_handlers = tuple(dict.fromkeys(req))

    def validate_completeness(self) -> list[str]:
        """Errors naming required handlers with no declaration in the
        subscription table (empty = the table covers every requirement)."""
        errors: list[str] = []
        for hid in self.required_handlers:
            if self.table.get(hid) is None:
                errors.append(
                    f"required handler {hid!r} has no declaration in the "
                    "subscription table")
        return errors

    def route(self, event: Mapping[str, Any], causal: CausalContext
              ) -> tuple[Route, ...]:
        """Resolve every subscription for the event's kind, checking its
        causal preconditions against the causal context."""
        kind = str(event.get("kind") or "")
        out: list[Route] = []
        for sub in self.table.subscriptions_for(kind):
            missing = [req for req in sub.requires.get(kind, ())
                       if not causal.has(req)]
            if missing:
                raise CausalPreconditionError(sub.handler_id, kind, missing)
            out.append(Route(subscription=sub, kind=kind))
        return tuple(out)

    def declared_routes(self) -> dict[str, tuple[str, ...]]:
        """kind -> declared handler ids (the route-table snapshot)."""
        routes: dict[str, list[str]] = {}
        for sub in self.table:
            for kind in sub.events:
                routes.setdefault(kind, []).append(sub.handler_id)
        return {kind: tuple(ids) for kind, ids in routes.items()}


class _HandlerStateStore:
    """Atomic persistence of handler states across loop restarts
    (restart-rearm): runs/.handler-states.json, schema handler-states/1."""

    def __init__(self, ws: Path | str):
        self.path = Path(ws) / HANDLER_STATE_REL

    def load(self) -> dict[str, dict]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(doc, dict) \
                or doc.get("schema") != HANDLER_STATE_SCHEMA:
            return {}
        handlers = doc.get("handlers")
        if not isinstance(handlers, dict):
            return {}
        return {str(k): dict(v) for k, v in handlers.items()
                if isinstance(v, dict)}

    def save(self, handlers: Mapping[str, Mapping[str, Any]]) -> None:
        doc = {"schema": HANDLER_STATE_SCHEMA,
               "handlers": {str(k): dict(v) for k, v in handlers.items()}}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False,
                                      sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            print(f"[event_harness] handler state save FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)


class EventContext:
    """Read-only event context handed to subscription callbacks (the
    capability-decay face: the event's public fields only — no emitter,
    no looper, no dispatch surface)."""

    __slots__ = ("_event",)

    def __init__(self, event: Mapping[str, Any]):
        self._event = dict(event)

    @property
    def kind(self) -> str:
        return str(self._event.get("kind") or "")

    @property
    def detail(self) -> dict:
        detail = self._event.get("detail")
        return dict(detail) if isinstance(detail, dict) else {}

    @property
    def ts(self) -> str:
        return str(self._event.get("ts") or "")

    @property
    def origin(self) -> str:
        return str(self._event.get("origin") or "external")

    def get(self, key: str, default: Any = None) -> Any:
        return self.detail.get(key, default)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "detail": self.detail, "ts": self.ts,
                "origin": self.origin}

    def __repr__(self) -> str:  # noqa: D105 — compact debug face
        return f"EventContext(kind={self.kind!r}, ts={self.ts!r})"


def _default_context(event: Mapping[str, Any]) -> EventContext:
    return EventContext(event)


@dataclass(frozen=True)
class ReActContext:
    """The Reason-stage input: what failed and which cycle this is."""
    handler: str
    event_kind: str
    reason: str
    cycle: int
    error: str = ""
    error_type: str = ""


@dataclass(frozen=True)
class ReActReason:
    """The Reason-stage verdict: one action class + its justification."""
    action: str
    reason: str


@dataclass(frozen=True)
class ReActActResult:
    """The Act/Observe verdict: whether the handler recovered."""
    recovered: bool
    reason: str


class ReActHandler:
    """The looper takeover for exception events: a subscribed handler
    that runs Reason -> Act -> Observe cycles over the five action
    classes until the failed handler recovers or escalation ends the
    loop. The looper executes the actions; this class owns the cycle
    policy and the observability events."""

    def __init__(self, *, max_cycles: int | None = None,
                 reasoner: Callable[[ReActContext], ReActReason] | None = None,
                 emit: Callable[[str, dict], Any] | None = None):
        self.max_cycles = (REACT_MAX_CYCLES if max_cycles is None
                           else max(1, int(max_cycles)))
        self.reasoner = reasoner or self.default_reason
        self._emit = emit
        self._looper: Any = None

    def attach(self, looper: Any) -> None:
        self._looper = looper

    def emit_event(self, kind: str, detail: dict) -> None:
        _send(self._emit, kind, detail)

    def default_reason(self, ctx: ReActContext) -> ReActReason:
        """The mechanical default reasoner: the first available action in
        REACT_PREFERENCE; retry only clears a transient error class."""
        looper = self._looper
        for action in REACT_PREFERENCE:
            if action == "retry" and not self._retryable(ctx):
                continue
            if action == "escalate" or (
                    looper is not None and looper.action_available(
                        ctx.handler, action)):
                reason = (f"available action: {action}" if action != "escalate"
                          else "no non-terminal action available")
                return ReActReason(action, reason)
        return ReActReason("escalate", "no action available")

    @staticmethod
    def _retryable(ctx: ReActContext) -> bool:
        if ctx.event_kind == HANDLER_STALLED_KIND:
            return True
        transient = {err.__name__ for err in TRANSIENT_ERRORS}
        return ctx.error_type in transient or ctx.error_type == STALLED_ERROR_TYPE

    async def handle(self, ctx: Any) -> dict:
        """The subscription callback: run bounded Reason -> Act ->
        Observe cycles for one exception event."""
        detail = ctx.detail
        handler = str(detail.get("handler") or "")
        reason = str(detail.get("reason") or detail.get("invariant")
                     or ctx.kind)
        error = str(detail.get("error") or "")
        error_type = str(detail.get("error_type") or "")
        cycle = 0
        while cycle < self.max_cycles:
            cycle += 1
            react_ctx = ReActContext(
                handler=handler, event_kind=ctx.kind, reason=reason,
                cycle=cycle, error=error, error_type=error_type)
            decision = self.reasoner(react_ctx)
            self._phase(handler, "reason", decision.action,
                        decision.reason, cycle)
            result = await self._act(handler, decision.action, react_ctx,
                                     cycle)
            self._phase(handler, "observe", decision.action, result.reason,
                        cycle, recovered=result.recovered)
            if result.recovered or decision.action == "escalate":
                return {"recovered": result.recovered,
                        "action": decision.action, "cycles": cycle}
        return await self._exhausted(handler, reason, error, error_type,
                                     cycle)

    async def _exhausted(self, handler: str, reason: str, error: str,
                         error_type: str, cycle: int) -> dict:
        react_ctx = ReActContext(
            handler=handler, event_kind="", reason=reason,
            cycle=max(cycle, 1), error=error, error_type=error_type)
        self._phase(handler, "reason", "escalate",
                    "reaction cycles exhausted", max(cycle, 1))
        result = await self._act(handler, "escalate", react_ctx, cycle)
        self._phase(handler, "observe", "escalate", result.reason, cycle,
                    recovered=False)
        return {"recovered": False, "action": "escalate", "cycles": cycle}

    async def _act(self, handler: str, action: str, ctx: ReActContext,
                   cycle: int) -> ReActActResult:
        looper = self._looper
        if looper is None:
            return ReActActResult(False, "no looper attached")
        result = await looper.react_act(handler, action, ctx)
        self._phase(handler, "act", action, result.reason, cycle)
        return result

    def _phase(self, handler: str, phase: str, action: str, reason: str,
               cycle: int, *, recovered: bool | None = None) -> None:
        detail = {"handler": handler, "phase": phase, "action": action,
                  "reason": reason, "cycle": cycle}
        if recovered is not None:
            detail["recovered"] = bool(recovered)
        self.emit_event(HANDLER_REACT_KIND, detail)


