# -*- coding: utf-8 -*-
"""tests/test_event_sources_r1a2.py — R1a2 event-source watchers.

Pins the Reactor watcher abstraction (one watcher class per source, held
inside the EventLooper via declarative ``loop.attach(watcher)``), the
log-first emit constraint (the append-only ledger row lands BEFORE the
dispatch/wake), and the EVENT_NO_PRODUCER dispositions of the four
reconciled kinds (credit.censored / loop.handler-completed /
run.completed / run.exhausted) plus the two frozen oracle kinds.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_loop  # noqa: E402
from rlvr import event_harness as eh  # noqa: E402
from rlvr import event_looper as el  # noqa: E402
from rlvr import event_sources as es  # noqa: E402


class _Bus:
    """In-memory event bus matching the registry contract: emit appends
    a row and queues it; the driver feeds every row to the looper."""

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

    def enqueue(self, row: dict) -> None:
        self.pending.append(dict(row))

    def events(self) -> list[dict]:
        return list(self.rows)

    def kinds(self) -> list[str]:
        return [r["kind"] for r in self.rows]

    async def drive(self, looper: el.EventLooper, max_steps: int = 80):
        steps = 0
        while self.pending and steps < max_steps:
            row = self.pending.popleft()
            await looper.handle(row)
            steps += 1
        return steps


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ------------------------------------------------------- FileDiffWatcher

class TestFileDiffWatcher:
    def test_baseline_then_fact_notes_claim_events(self, tmp_path: Path):
        ws = _ws(tmp_path)
        _write(ws / "facts" / "F000.md", "seed fact\n")
        _write(ws / "claim-register.yaml", "claims: []\n")
        watcher = es.FileDiffWatcher(ws)
        assert watcher.poll(0.0) == []  # baseline: no replay of old files
        _write(ws / "facts" / "F001.md", "new fact\n")
        events = watcher.poll(1.0)
        assert [(e.kind, e.detail.get("path")) for e in events] == [
            (es.FACT_APPENDED_KIND, "facts/F001.md")]
        assert watcher.poll(2.0) == []  # snapshot advanced
        _write(ws / "notes" / "n1.md", "note body\n")
        _write(ws / "claim-register.yaml", "claims:\n  - id: C-1\n")
        kinds = {(e.kind, e.detail.get("path")) for e in watcher.poll(3.0)}
        assert (es.NOTE_APPENDED_KIND, "notes/n1.md") in kinds
        assert (es.CLAIM_MUTATED_KIND, "claim-register.yaml") in kinds

    def test_changed_file_emits_again(self, tmp_path: Path):
        ws = _ws(tmp_path)
        watcher = es.FileDiffWatcher(ws)
        watcher.poll(0.0)
        p = _write(ws / "facts" / "F002.md", "first\n")
        assert len(watcher.poll(1.0)) == 1
        p.write_text("second body longer\n", encoding="utf-8")
        os.utime(p, (time.time() + 5, time.time() + 5))
        again = watcher.poll(2.0)
        assert [e.kind for e in again] == [es.FACT_APPENDED_KIND]

    def test_runs_diff_emits_worker_reported_and_skips_internal(self,
                                                               tmp_path: Path):
        ws = _ws(tmp_path)
        watcher = es.FileDiffWatcher(ws)
        watcher.poll(0.0)
        _write(ws / "runs" / "rollout-1.json", "{}\n")
        events = watcher.poll(1.0)
        assert [(e.kind, e.detail.get("worker")) for e in events] == [
            (es.WORKER_REPORTED_KIND, "runs/rollout-1.json")]
        _write(ws / "runs" / ".event-loop.json", "{}")
        _write(ws / "runs" / ".handler-states.json", "{}")
        _write(ws / "runs" / "worker-status-C-1.md", "status: in-progress\n")
        _write(ws / "runs" / "rollout-timer-wake.json", "{}")
        _write(ws / "runs" / "logs" / "kunglao.jsonl", "{}\n")
        assert watcher.poll(2.0) == []


# ------------------------------------------------------ RegistryWatcher

class TestRegistryWatcher:
    def test_registry_pending_rows_feed_the_queue_once_logged(self,
                                                               tmp_path: Path):
        ws = _ws(tmp_path)
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = None
        try:
            event_loop.emit(ws, "gate.passed", {"gate": "g-1"})
        finally:
            event_loop._LOOP_QUEUE = old
        bus = _Bus()
        table = eh.SubscriptionTable()
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events,
                                queue_sink=bus.enqueue)
        looper.attach(es.RegistryWatcher(ws))
        assert looper.poll_watchers(now=100.0) == 1
        assert bus.pending and bus.pending[0]["kind"] == "gate.passed"
        assert bus.rows == []  # already-logged row: no ledger re-append

    def test_consumed_registry_rows_are_not_refed(self, tmp_path: Path):
        ws = _ws(tmp_path)
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = None
        try:
            event_loop.emit(ws, "gate.passed", {"gate": "g-2"})
            event_loop.consume(ws)
        finally:
            event_loop._LOOP_QUEUE = old
        watcher = es.RegistryWatcher(ws)
        assert watcher.poll(0.0) == []


# ----------------------------------------------------- WorkerMsgWatcher

class TestWorkerMsgWatcher:
    def test_worker_status_new_lines_emit_worker_reported(self,
                                                           tmp_path: Path):
        ws = _ws(tmp_path)
        p = _write(ws / "runs" / "worker-status-C-1.md",
                   "[t0] step: one | status: in-progress\n")
        bus = _Bus()
        table = eh.SubscriptionTable()
        looper = el.EventLooper(ws, table=table, emit=bus.emit,
                                events_reader=bus.events)
        looper.attach(es.WorkerMsgWatcher(ws))
        looper.poll_watchers(now=10.0)  # baseline: existing line silent
        assert bus.rows == []
        with p.open("a", encoding="utf-8") as fh:
            fh.write("[t1] step: two | status: in-progress\n")
            fh.write("[t2] step: done | status: done\n")
        count = looper.poll_watchers(now=20.0)
        assert count == 2
        reported = [r for r in bus.rows if r["kind"] == es.WORKER_REPORTED_KIND]
        assert len(reported) == 2
        assert all(r["detail"]["worker"] == "worker-status-C-1"
                   for r in reported)
        assert "step: two" in reported[0]["detail"]["line"]
        assert "status: done" in reported[1]["detail"]["line"]

    def test_new_worker_status_file_reports_all_lines(self, tmp_path: Path):
        ws = _ws(tmp_path)
        watcher = es.WorkerMsgWatcher(ws)
        assert watcher.poll(0.0) == []
        _write(ws / "runs" / "worker-status-C-2.md",
               "[t0] step: start | status: in-progress\n")
        events = watcher.poll(1.0)
        assert len(events) == 1
        assert events[0].kind == es.WORKER_REPORTED_KIND
        assert events[0].detail["worker"] == "worker-status-C-2"


# -------------------------------------------- SubagentWatcher lifecycle

class TestSubagentWatcher:
    def test_agent_lifecycle_spawned_then_completed(self, tmp_path: Path):
        ws = _ws(tmp_path)
        bus = _Bus()
        looper = el.EventLooper(ws, table=eh.SubscriptionTable(),
                                emit=bus.emit, events_reader=bus.events)
        looper.attach(es.SubagentWatcher(ws))
        looper.poll_watchers(now=10.0)  # baseline
        assert bus.rows == []
        p = _write(ws / "runs" / "worker-status-C-9.md",
                   "[t0] step: start | status: in-progress\n")
        looper.poll_watchers(now=20.0)
        assert [r["kind"] for r in bus.rows] == [es.AGENT_SPAWNED_KIND]
        assert bus.rows[0]["detail"]["agent"] == "worker-status-C-9"
        with p.open("a", encoding="utf-8") as fh:
            fh.write("[t1] step: finish | status: done\n")
        looper.poll_watchers(now=30.0)
        assert bus.rows[-1]["kind"] == es.AGENT_COMPLETED_KIND
        assert bus.rows[-1]["detail"]["agent"] == "worker-status-C-9"

    def test_agent_failed_status_maps_to_agent_failed(self, tmp_path: Path):
        ws = _ws(tmp_path)
        watcher = es.SubagentWatcher(ws)
        watcher.poll(0.0)
        _write(ws / "runs" / "worker-status-C-3.md",
               "[t0] step: start | status: in-progress\n")
        spawned = watcher.poll(1.0)
        assert [e.kind for e in spawned] == [es.AGENT_SPAWNED_KIND]
        _write(ws / "runs" / "worker-status-C-3.md",
               "[t0] step: start | status: in-progress\n"
               "[t1] step: dead | status: blocked\n")
        events = watcher.poll(2.0)
        assert [(e.kind, e.detail["agent"], e.detail["reason"])
                for e in events] == [
            (es.AGENT_FAILED_KIND, "worker-status-C-3", "blocked")]

    def test_agent_stalled_after_stall_threshold_once(self, tmp_path: Path):
        ws = _ws(tmp_path)
        p = _write(ws / "runs" / "worker-status-C-4.md",
                   "[t0] step: start | status: in-progress\n")
        watcher = es.SubagentWatcher(ws, stall_seconds=60.0)
        assert watcher.poll(0.0) == []  # baseline
        old = time.time() - 600
        os.utime(p, (old, old))
        stalled = watcher.poll(1.0)
        assert [e.kind for e in stalled] == [es.AGENT_STALLED_KIND]
        assert stalled[0].detail["agent"] == "worker-status-C-4"
        assert stalled[0].detail["silent_minutes"] >= 10
        assert watcher.poll(2.0) == []  # reported once per stall episode


# -------------------------------------------------------- DeadlineWatcher

class TestDeadlineWatcher:
    def test_due_deadline_fires_once_and_renames_fired(self, tmp_path: Path):
        ws = _ws(tmp_path)
        event_loop.dispatch_deadline_arm(ws, "R-77", "2020-01-01T00:00:00Z")
        watcher = es.DeadlineWatcher(ws)
        events = watcher.poll(0.0)
        assert [e.kind for e in events] == [es.REAP_WINDOW_KIND]
        assert "R-77" in events[0].detail["window"]
        assert not (ws / "runs" / "rollout-timer-wake.json").exists()
        assert (ws / "runs" / "rollout-timer-wake.json.fired").exists()
        assert watcher.poll(1.0) == []

    def test_future_deadline_waits(self, tmp_path: Path):
        ws = _ws(tmp_path)
        event_loop.dispatch_deadline_arm(ws, "R-78")
        watcher = es.DeadlineWatcher(ws)
        assert watcher.poll(0.0) == []
        assert (ws / "runs" / "rollout-timer-wake.json").exists()


# ---------------------------------------------- attachment + backoff

class _CountingWatcher(es.Watcher):
    name = "counting"

    def __init__(self, ws: Path, *, outputs: int = 0):
        super().__init__(ws)
        self.outputs = outputs
        self.polls = 0

    def poll(self, now: float) -> list:
        self.polls += 1
        return [es.SourceEvent("gate.passed", {"gate": f"g{self.polls}"})
                for _ in range(self.outputs)]


class _FaultyWatcher(es.Watcher):
    name = "faulty-source"

    def __init__(self, ws: Path):
        super().__init__(ws)
        self.polls = 0

    def poll(self, now: float) -> list:
        self.polls += 1
        raise RuntimeError("injected watcher fault")


class TestWatcherAttachment:
    def test_attach_is_declarative_and_refuses_duplicate_or_fake(
            self, tmp_path: Path):
        ws = _ws(tmp_path)
        looper = el.EventLooper(ws, table=eh.SubscriptionTable(),
                                emit=_Bus().emit)
        watcher = _CountingWatcher(ws)
        assert looper.attach(watcher) is watcher
        assert looper.watchers["counting"] is watcher
        with pytest.raises(ValueError, match="already attached"):
            looper.attach(_CountingWatcher(ws))
        with pytest.raises(TypeError, match="watcher"):
            looper.attach(object())

    def test_backoff_skeleton_skips_until_due_and_resets_on_output(
            self, tmp_path: Path):
        ws = _ws(tmp_path)
        bus = _Bus()
        looper = el.EventLooper(ws, table=eh.SubscriptionTable(),
                                emit=bus.emit)
        watcher = _CountingWatcher(ws, outputs=0)
        looper.attach(watcher)
        assert looper.poll_watchers(now=10.0) == 0
        assert watcher.polls == 1
        assert looper.poll_watchers(now=10.01) == 0
        assert watcher.polls == 1  # within the 0.05s backoff window
        looper.poll_watchers(now=10.06)
        assert watcher.polls == 2
        assert es.WATCHER_BACKOFF_INITIAL_S == 0.05
        assert es.WATCHER_BACKOFF_MAX_S == 1.0
        # output resets the backoff: due again on the next tick
        producer = _CountingWatcher(ws, outputs=1)
        producer.name = "counting-producer"
        looper.attach(producer)
        assert looper.poll_watchers(now=20.0) == 1
        assert producer.polls == 1
        looper.poll_watchers(now=20.0)
        assert producer.polls == 2

    def test_watcher_fault_emits_handler_failed_and_react_takes_over(
            self, tmp_path: Path):
        ws = _ws(tmp_path)
        bus = _Bus()
        runtime = el.HarnessRuntime(ws, emit=bus.emit,
                                    events_reader=bus.events)
        watcher = _FaultyWatcher(ws)
        runtime.looper.attach(watcher)
        runtime.bootstrap()  # primes watchers: the fault is caught + logged
        assert watcher.polls == 1
        failed = [r for r in bus.rows if r["kind"] == eh.HANDLER_FAILED_KIND]
        assert failed, bus.kinds()
        assert failed[0]["detail"]["handler"] == "watcher:faulty-source"
        assert "injected watcher fault" in failed[0]["detail"]["reason"]
        asyncio.run(bus.drive(runtime.looper))
        kinds = bus.kinds()
        assert eh.HANDLER_ESCALATED_KIND in kinds
        assert eh.HANDLER_REACT_KIND in kinds
        # the fault advanced the backoff: an immediate re-poll is skipped
        runtime.looper.poll_watchers()
        assert watcher.polls == 1

    def test_next_watcher_delay_reports_the_due_window(self,
                                                        tmp_path: Path):
        ws = _ws(tmp_path)
        looper = el.EventLooper(ws, table=eh.SubscriptionTable(),
                                emit=_Bus().emit)
        assert looper.next_watcher_delay(now=0.0) == 1.0
        looper.attach(_CountingWatcher(ws))
        looper.poll_watchers(now=0.0)  # due now, no output -> next = 0.05
        assert looper.next_watcher_delay(now=0.0) == pytest.approx(0.05)


# ------------------------------------------------------- log-first emit

class _LedgerProbe:
    """A loop-queue wake probe that asserts the append-only registry row
    already exists on disk at wake time (log-first)."""

    def __init__(self, ws: Path) -> None:
        self.ws = ws
        self.rows: list[dict] = []

    def put_nowait(self, row: dict) -> None:
        doc = json.loads(
            (self.ws / "runs" / ".event-loop.json").read_text(
                encoding="utf-8"))
        eids = {e.get("eid") for e in doc.get("events", [])}
        assert row.get("eid") in eids, (
            "log-first violated: wake arrived before the ledger row")
        self.rows.append(dict(row))


class TestLogFirstEmit:
    def test_emit_appends_the_ledger_before_waking_the_queue(
            self, tmp_path: Path):
        ws = _ws(tmp_path)
        probe = _LedgerProbe(ws)
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = probe
        try:
            event_loop.emit(ws, es.FACT_APPENDED_KIND,
                            {"path": "facts/F001.md"})
        finally:
            event_loop._LOOP_QUEUE = old
        assert len(probe.rows) == 1
        assert probe.rows[0]["kind"] == es.FACT_APPENDED_KIND

    def test_looper_observability_events_are_log_first(self,
                                                        tmp_path: Path):
        ws = _ws(tmp_path)
        probe = _LedgerProbe(ws)
        table = eh.SubscriptionTable()
        table.declare("h", ("gate.passed",), lambda ctx: None)
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = probe
        try:
            looper = el.EventLooper(
                ws, table=table,
                emit=lambda kind, detail: event_loop.emit(ws, kind, detail))
            looper.bootstrap()
            asyncio.run(looper.handle({
                "ts": "2026-12-26T00:00:00Z", "kind": "gate.passed",
                "detail": {"gate": "g"}, "eid": "e-log-first"}))
        finally:
            event_loop._LOOP_QUEUE = old
        assert probe.rows, "state transitions must wake the queue"
        assert all(r["kind"] == eh.HANDLER_STATE_CHANGED_KIND
                   for r in probe.rows)

    def test_watcher_event_emission_is_log_first(self, tmp_path: Path):
        ws = _ws(tmp_path)
        probe = _LedgerProbe(ws)
        table = eh.SubscriptionTable()
        looper = el.EventLooper(
            ws, table=table,
            emit=lambda kind, detail: event_loop.emit(ws, kind, detail))
        looper.attach(es.FileDiffWatcher(ws))
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = probe
        try:
            looper.poll_watchers(now=1000.0)  # baseline
            _write(ws / "facts" / "F009.md", "body\n")
            looper.poll_watchers(now=1000.1)
        finally:
            event_loop._LOOP_QUEUE = old
        assert [r["kind"] for r in probe.rows] == [es.FACT_APPENDED_KIND]


# ------------------------------------ taxonomy + EVENT_NO_PRODUCER pin

class TestEventSourceTaxonomy:
    WATCHER_KINDS = (
        "fact.appended", "claim.mutated", "note.appended",
        "worker.reported", "agent.spawned", "agent.completed",
        "agent.failed", "agent.stalled",
    )
    CASCADE_KINDS = (
        "claims.changed", "claim.selected", "subtask.resolved",
        "chain.compiled", "chain.delivered", "step.completed",
        "step.started", "verify.verified", "settle.settled",
        "env.updated", "loop.exit",
    )

    def test_watcher_and_cascade_kinds_are_declared(self) -> None:
        for kind in self.WATCHER_KINDS + self.CASCADE_KINDS:
            assert kind in event_loop.EVENTS, kind
            spec = event_loop.EVENTS[kind]
            assert spec["payload_schema"]
            assert spec["description"] and spec["producer"]
            assert kind in event_loop.HANDLERS
            assert event_loop.HANDLERS[kind]["policy"] == event_loop.UNHANDLED
        assert event_loop.validate_manifest() == []
        for kind in self.WATCHER_KINDS:
            assert event_loop.EVENTS[kind]["producer"] == (
                "scripts/rlvr/event_sources.py")
        for kind in self.CASCADE_KINDS:
            assert event_loop.EVENTS[kind]["producer"] == (
                "scripts/event_loop.py (event watcher)")

    def test_event_source_no_producer_dispositions(self,
                                                    tmp_path: Path) -> None:
        # credit.censored: declaration cut (prod no longer censors credit).
        assert "credit.censored" not in event_loop.EVENTS
        # oracle.cadence / oracle.verdict: frozen for the R2 oracle arming.
        assert "oracle.cadence" in event_loop.EVENTS
        assert "oracle.verdict" in event_loop.EVENTS
        ws = _ws(tmp_path)
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = None
        try:
            handlers = dict(event_loop.HANDLERS)
            handlers["gate.passed"] = {
                "handler_fn": "event_loop:default_executor",
                "module": "scripts/event_loop.py", "policy": "handle",
                "level": "offloaded", "budget_s": 5.0}
            emitter = event_loop.EventEmitter(ws, handlers=handlers)
            emitter.on("gate.passed", lambda ctx: None)
            asyncio.run(emitter.dispatch({
                "kind": "gate.passed", "detail": {"gate": "g"},
                "ts": "t"}))
            kinds = [e["kind"] for e in event_loop._read(ws)["events"]]
            assert "loop.handler-completed" in kinds
            import eval_loop_runner as runner
            lifecycle = runner.RunLifecycleEvents(ws)
            lifecycle.terminal("task-1", status="exhausted", verdict="")
            lifecycle.terminal("task-2", status="done",
                               verdict="CONVERGED")
            kinds = [e["kind"] for e in event_loop._read(ws)["events"]]
            assert "run.exhausted" in kinds
            assert "run.completed" in kinds
        finally:
            event_loop._LOOP_QUEUE = old


# --------------------------------------------- loop-side integration

class TestWatcherLoopIntegration:
    def test_idle_fact_write_is_consumed_within_a_backoff_window(
            self, tmp_path: Path):
        """The feeder diff acceptance: a facts write during idle emits
        fact.appended through the log-first registry and the loop's
        watcher beat delivers it to the queue."""
        ws = _ws(tmp_path)
        _write(ws / "claim-register.yaml",
               yaml.safe_dump({"claims": [{"id": "C-1",
                                           "status": "OPEN"}]}))
        queue: asyncio.Queue = asyncio.Queue()
        old = event_loop._LOOP_QUEUE
        event_loop._LOOP_QUEUE = queue
        try:
            looper = event_loop._build_harness(ws,
                                               queue_sink=queue.put_nowait)
            looper.bootstrap()
            _write(ws / "facts" / "F100.md", "delivered fact\n")

            async def scenario():
                beat = asyncio.create_task(
                    event_loop._watcher_beat(looper, asyncio.Event()))
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=3.0)
                finally:
                    beat.cancel()
                return event

            event = asyncio.run(scenario())
        finally:
            event_loop._LOOP_QUEUE = old
        assert event["kind"] == es.FACT_APPENDED_KIND
        assert event["detail"] == {"path": "facts/F100.md"}
        registry = event_loop._read(ws)["events"]
        assert any(e.get("kind") == es.FACT_APPENDED_KIND
                   and e.get("eid") == event.get("eid") for e in registry)
