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


