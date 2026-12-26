# -*- coding: utf-8 -*-
"""devkit/testsuites/source_probes.py — the R1a2 event-source probes.

Two result-level probes over the harness faces:

  * WatcherFaultProbe — injects a faulty watcher through the declarative
    ``loop.attach(watcher)`` and asserts the escalation chain
    handler.failed -> handler.react -> handler.escalated (the ReAct
    takeover observes a watcher fault).
  * DeclarationCompletenessProbe — builds a subscription table missing
    one seven-step handler and asserts the router/bootstrap completeness
    validation refuses it loudly (and the complete table starts).
"""
from __future__ import annotations

import asyncio
import sys
from collections import deque
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from devkit.testsuites.machinery import HarnessError  # noqa: E402
from rlvr import event_harness as eh  # noqa: E402
from rlvr import event_looper as el  # noqa: E402
from rlvr import event_sources as es  # noqa: E402
from rlvr import seven_step as ss  # noqa: E402
import event_loop  # noqa: E402


class _ProbeBus:
    """The minimal registry-contract bus for a probe run."""

    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.pending: deque = deque()
        self._n = 0

    def emit(self, kind: str, detail: dict) -> None:
        self._n += 1
        row = {"ts": "2026-12-26T00:00:00Z", "kind": kind,
               "detail": dict(detail), "eid": f"probe-{self._n:05d}"}
        self.rows.append(row)
        self.pending.append(row)

    def events(self) -> list[dict]:
        return list(self.rows)

    def kinds(self) -> list[str]:
        return [r["kind"] for r in self.rows]


class FaultyWatcher(es.Watcher):
    """A faulty injected watcher: poll raises (the dst fault seam)."""
    name = "faulty-sample"

    def poll(self, now: float) -> list:
        raise RuntimeError("injected watcher fault")


async def _drive(looper: el.EventLooper, bus: _ProbeBus,
                 limit: int = 64) -> None:
    steps = 0
    while bus.pending and steps < limit:
        row = bus.pending.popleft()
        await looper.handle(row)
        steps += 1


class WatcherFaultProbe:
    """Inject a faulty watcher -> handler.failed -> ReAct escalation."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def run(self) -> dict:
        ws = self.root / "watcher-fault-probe"
        (ws / "runs").mkdir(parents=True, exist_ok=True)
        bus = _ProbeBus()
        runtime = el.HarnessRuntime(ws, emit=bus.emit,
                                    events_reader=bus.events)
        runtime.looper.attach(FaultyWatcher(ws))
        runtime.bootstrap()
        asyncio.run(_drive(runtime.looper, bus))
        kinds = bus.kinds()
        missing = [kind for kind in (eh.HANDLER_FAILED_KIND,
                                     eh.HANDLER_REACT_KIND,
                                     eh.HANDLER_ESCALATED_KIND)
                   if kind not in kinds]
        if missing:
            raise HarnessError(
                f"watcher fault escalation missing {missing} "
                f"(event kinds: {kinds})")
        failed = next(r for r in bus.rows
                      if r["kind"] == eh.HANDLER_FAILED_KIND)
        if failed["detail"].get("handler") != "watcher:faulty-sample":
            raise HarnessError(
                f"handler.failed names {failed['detail'].get('handler')!r}, "
                "expected 'watcher:faulty-sample'")
        return {"events": kinds}


class DeclarationCompletenessProbe:
    """A table missing one seven-step handler must fail router start."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)

    def run(self, missing: str) -> dict:
        if missing not in ss.SEVEN_STEP_HANDLERS:
            raise HarnessError(
                f"unknown seven-step handler {missing!r} "
                f"(known: {list(ss.SEVEN_STEP_HANDLERS)})")
        ws = self.root / "declaration-completeness-probe"
        ws.mkdir(parents=True, exist_ok=True)
        table = self._partial_table(missing)
        router = eh.Router(table,
                           required_handlers=ss.SEVEN_STEP_HANDLERS)
        looper = el.EventLooper(ws, table=table, router=router, emit=None)
        try:
            looper.bootstrap()
        except ValueError as exc:
            if missing not in str(exc) or "required handler" not in str(exc):
                raise HarnessError(
                    f"completeness refusal did not name {missing!r}: {exc}")
        else:
            raise HarnessError(
                f"completeness validation accepted a table missing "
                f"{missing!r}")
        complete = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        ss.SevenStepDeclarations().declare_into(complete)
        ok_router = eh.Router(
            complete, required_handlers=ss.SEVEN_STEP_HANDLERS)
        ok_looper = el.EventLooper(
            ws, table=complete, router=ok_router, emit=None)
        ok_looper.bootstrap()
        return {"rejected": missing, "complete_started": True}

    @staticmethod
    def _partial_table(missing: str) -> eh.SubscriptionTable:
        table = eh.SubscriptionTable(known_kinds=tuple(event_loop.EVENTS))
        for decl in ss.SevenStepDeclarations().declarations():
            if decl.handler_id == missing:
                continue
            table.declare(
                decl.handler_id, decl.events, decl.callback,
                state_machine=decl.state_machine,
                requires=dict(decl.requires),
                error_callback=decl.error_callback)
        return table
