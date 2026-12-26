# -*- coding: utf-8 -*-
"""rlvr/event_sources.py — Reactor watchers: the EventLooper's senses.

Owner ruling folded: the event-source wiring takes the libuv/Node watcher
abstraction — one watcher class per source, held INSIDE the EventLooper
via declarative ``loop.attach(watcher)``; a watcher emits raw events into
the loop queue only (single-thread ordered queue — no watcher threads and
no separate processes). New source = new watcher class (open-closed);
dst injects fake/faulty watchers for scenario control.

The five sources: FileDiffWatcher (mtime snapshot diff over runs/,
facts/, claim-register.yaml and notes/), RegistryWatcher (the registry
file feed — the former feeder in watcher form), SubagentWatcher (agent
lifecycle from the worker-status files), WorkerMsgWatcher (new
worker-status lines) and DeadlineWatcher (the .fired single-consume
deadline face). Each watcher rides the loop's backoff skeleton
(0.05s -> 1.0s) and delivers through the loop's log-first emit path
(ledger row before dispatch/wake).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

#: the watcher backoff skeleton (the former feeder cadence)
WATCHER_BACKOFF_INITIAL_S = 0.05
WATCHER_BACKOFF_FACTOR = 2.0
WATCHER_BACKOFF_MAX_S = 1.0
#: the worker-status file convention (the worker liveness protocol)
WORKER_STATUS_GLOB = "worker-status-*.md"
#: the deadline wake contract path (restart-rearm state + .fired guard)
DEADLINE_WAKE_REL = Path("runs") / "rollout-timer-wake.json"

#: event kinds emitted by the watchers (declared in scripts/event_loop.py)
FACT_APPENDED_KIND = "fact.appended"
CLAIM_MUTATED_KIND = "claim.mutated"
NOTE_APPENDED_KIND = "note.appended"
WORKER_REPORTED_KIND = "worker.reported"
AGENT_SPAWNED_KIND = "agent.spawned"
AGENT_COMPLETED_KIND = "agent.completed"
AGENT_FAILED_KIND = "agent.failed"
AGENT_STALLED_KIND = "agent.stalled"
REAP_WINDOW_KIND = "worker.reap-window"

#: the worker-status lifecycle tokens (the hooks lib is the parse owner)
AGENT_COMPLETED_STATUSES = frozenset({"done", "waiting"})
AGENT_FAILED_STATUSES = frozenset(
    {"failed", "blocked", "error", "dismissed", "unscheduled"})
#: the fallback stall threshold (seconds) when liveness_policy is absent
FALLBACK_STALL_SECONDS = 1200.0

#: runs/ paths that are loop-internal or owned by another watcher
_RUN_SKIP_NAMES = frozenset({
    ".event-loop.json", ".event-loop.json.tmp", ".event-loop.lock",
    ".handler-states.json", ".handler-states.json.tmp",
})
_REPORT_LINE_MAX = 400


@dataclass(frozen=True)
class SourceEvent:
    """One raw watcher emission. ``row`` marks a pre-logged registry row
    (the registry transport: already in the append-only ledger, so it is
    queued without a second ledger append); otherwise the kind+detail is
    emitted through the loop's log-first emit path."""
    kind: str
    detail: dict
    row: dict | None = None


class Watcher:
    """Base class for one event source (libuv/Node watcher abstraction).

    A watcher is an internal component of the EventLooper: attach binds
    the loop's emit (log-first) and queue sinks; tick polls on the
    backoff skeleton and delivers raw events into the loop queue only.
    """
    name = "watcher"
    backoff_initial_s = WATCHER_BACKOFF_INITIAL_S
    backoff_factor = WATCHER_BACKOFF_FACTOR
    backoff_max_s = WATCHER_BACKOFF_MAX_S

    def __init__(self, ws: Path | str, *,
                 clock: Callable[[], float] | None = None):
        self.ws = Path(ws)
        self._clock = clock or time.monotonic
        self._emit: Callable[[str, dict], Any] | None = None
        self._enqueue: Callable[[dict], Any] | None = None
        self._backoff = float(self.backoff_initial_s)
        self._next_due = 0.0

    # -- attachment ------------------------------------------------------
    def bind(self, *, emit: Callable[[str, dict], Any] | None,
             enqueue: Callable[[dict], Any] | None) -> None:
        """Bind the loop's delivery sinks (both may be None in a pure
        poll-only use; tick refuses to deliver unbound)."""
        self._emit = emit
        self._enqueue = enqueue

    def due(self, now: float) -> bool:
        return float(now) >= self._next_due

    def delay(self, now: float) -> float:
        return max(0.0, self._next_due - float(now))

    # -- the poll contract ----------------------------------------------
    def poll(self, now: float) -> list[SourceEvent]:
        raise NotImplementedError

    def record(self, produced: int, now: float) -> None:
        """Advance the backoff skeleton: output resets the window, idle
        doubles the wait up to the ceiling."""
        if produced > 0:
            self._backoff = float(self.backoff_initial_s)
            self._next_due = float(now)
            return
        self._next_due = float(now) + self._backoff
        self._backoff = min(float(self.backoff_max_s),
                            self._backoff * float(self.backoff_factor))

    def fault(self, now: float) -> None:
        """A raising poll advances the backoff like an idle window (the
        loop records the handler.failed escalation event)."""
        self._next_due = float(now) + self._backoff
        self._backoff = min(float(self.backoff_max_s),
                            self._backoff * float(self.backoff_factor))

    def tick(self, now: float) -> int:
        """One poll turn when due: poll -> deliver -> record; returns the
        number of raw events produced."""
        if not self.due(now):
            return 0
        events = list(self.poll(now) or ())
        for event in events:
            self._deliver(event)
        self.record(len(events), now)
        return len(events)

    def _deliver(self, event: SourceEvent) -> None:
        if event.row is not None:
            if self._enqueue is None:
                raise RuntimeError(
                    f"watcher {self.name!r}: no loop queue sink bound "
                    "for a pre-logged row")
            self._enqueue(dict(event.row))
            return
        if self._emit is None:
            raise RuntimeError(
                f"watcher {self.name!r}: no loop emit sink bound")
        self._emit(event.kind, dict(event.detail))


class FileDiffWatcher(Watcher):
    """mtime snapshot diff over runs/ + facts/ + claim-register.yaml +
    notes/ -> fact.appended / claim.mutated / note.appended /
    worker.reported (runs/ diffs). The first poll is the baseline (old
    files are never replayed); loop-internal and worker-status paths are
    skipped so the watcher never feeds on its own ledger."""
    name = "file-diff"

    def __init__(self, ws: Path | str, *,
                 clock: Callable[[], float] | None = None,
                 include_runs: bool = True):
        super().__init__(ws, clock=clock)
        self.include_runs = bool(include_runs)
        self._snapshot: dict[str, tuple[int, int]] | None = None

    def scan(self) -> dict[str, tuple[int, int]]:
        """The current mtime/size snapshot keyed by workspace-relative path."""
        snap: dict[str, tuple[int, int]] = {}
        for rel, path in self._iter_files():
            try:
                st = path.stat()
            except OSError:
                continue
            snap[rel] = (int(st.st_mtime_ns), int(st.st_size))
        return snap

    def _iter_files(self):
        yield from self._walk_tree("facts")
        yield from self._walk_tree("notes")
        claim = self.ws / "claim-register.yaml"
        if claim.is_file():
            yield "claim-register.yaml", claim
        if self.include_runs:
            yield from self._walk_runs()

    def _walk_tree(self, top: str):
        base = self.ws / top
        if not base.is_dir():
            return
        for p in sorted(base.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                yield p.relative_to(self.ws).as_posix(), p

    def _walk_runs(self):
        runs = self.ws / "runs"
        if not runs.is_dir():
            return
        for p in sorted(runs.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(self.ws).as_posix()
            if self._skip_run(rel, p.name):
                continue
            yield rel, p

    @staticmethod
    def _skip_run(rel: str, name: str) -> bool:
        if name in _RUN_SKIP_NAMES:
            return True
        if name.startswith("worker-status-"):
            return True  # WorkerMsgWatcher / SubagentWatcher own these
        if name.startswith("rollout-timer-wake.json"):
            return True  # DeadlineWatcher owns the wake contract
        if rel.startswith("runs/logs/"):
            return True
        return "__pycache__" in rel.split("/")

    @staticmethod
    def kind_for(rel: str) -> str | None:
        """The event kind for a changed workspace-relative path."""
        if rel == "claim-register.yaml":
            return CLAIM_MUTATED_KIND
        if rel.startswith("facts/"):
            return FACT_APPENDED_KIND
        if rel.startswith("notes/"):
            return NOTE_APPENDED_KIND
        if rel.startswith("runs/"):
            return WORKER_REPORTED_KIND
        return None

    def poll(self, now: float) -> list[SourceEvent]:
        current = self.scan()
        if self._snapshot is None:
            self._snapshot = current
            return []
        changed = sorted(
            rel for rel, sig in current.items()
            if self._snapshot.get(rel) != sig)
        self._snapshot = current
        events: list[SourceEvent] = []
        for rel in changed:
            kind = self.kind_for(rel)
            if kind is None:
                continue
            detail = ({"worker": rel} if kind == WORKER_REPORTED_KIND
                      else {"path": rel})
            events.append(SourceEvent(kind, detail))
        return events


class RegistryWatcher(Watcher):
    """The registry file feed (the former feeder in watcher form):
    unconsumed rows of runs/.event-loop.json are queued with their
    existing ledger row (no second append)."""
    name = "registry"

    def poll(self, now: float) -> list[SourceEvent]:
        import event_loop  # lazy: the shared registry read face
        return [
            SourceEvent(
                kind=str(row.get("kind") or ""),
                detail=dict(row.get("detail") or {}),
                row=dict(row))
            for row in event_loop.iter_pending(self.ws)
        ]


class WorkerMsgWatcher(Watcher):
    """The msg source: a NEW line appended to a worker-status file emits
    one worker.reported event (first poll baselines existing lines)."""
    name = "worker-msg"

    def __init__(self, ws: Path | str, *,
                 clock: Callable[[], float] | None = None):
        super().__init__(ws, clock=clock)
        self._line_counts: dict[str, int] | None = None

    def _status_files(self) -> list[Path]:
        runs = self.ws / "runs"
        if not runs.is_dir():
            return []
        return sorted(runs.glob(WORKER_STATUS_GLOB))

    @staticmethod
    def _lines(path: Path) -> list[str] | None:
        try:
            return path.read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None

    def poll(self, now: float) -> list[SourceEvent]:
        files = self._status_files()
        if self._line_counts is None:
            self._line_counts = {
                p.name: len(self._lines(p) or []) for p in files}
            return []
        events: list[SourceEvent] = []
        current: set[str] = set()
        for p in files:
            lines = self._lines(p)
            if lines is None:
                continue
            current.add(p.name)
            prev = int(self._line_counts.get(p.name, 0))
            if len(lines) < prev:
                prev = len(lines)  # rewritten/truncated: baseline from here
            for idx in range(prev, len(lines)):
                text = lines[idx].strip()
                if not text:
                    continue
                events.append(SourceEvent(WORKER_REPORTED_KIND, {
                    "worker": p.stem, "line": text[:_REPORT_LINE_MAX],
                    "line_no": idx + 1}))
            self._line_counts[p.name] = len(lines)
        for gone in list(self._line_counts):
            if gone not in current:
                self._line_counts.pop(gone, None)
        return events


def _is_active_status(status: str | None) -> bool:
    return (status not in AGENT_COMPLETED_STATUSES
            and status not in AGENT_FAILED_STATUSES)


class SubagentWatcher(Watcher):
    """The subagent lifecycle source: worker-status files are the state;
    new file -> agent.spawned, done/waiting -> agent.completed,
    failed/blocked/error/dismissed/unscheduled -> agent.failed, and an
    active file silent past the stall threshold -> agent.stalled once
    per stall episode."""
    name = "subagent"

    def __init__(self, ws: Path | str, *,
                 clock: Callable[[], float] | None = None,
                 stall_seconds: float | None = None):
        super().__init__(ws, clock=clock)
        self._stall_seconds = stall_seconds
        self._parser: Callable[[str], str | None] | None = None
        self._agents: dict[str, tuple[str | None, bool]] | None = None

    def _stall_limit(self) -> float:
        if self._stall_seconds is not None:
            return float(self._stall_seconds)
        try:
            from liveness_policy import STUCK_MINUTES
            return float(STUCK_MINUTES) * 60.0
        except (ImportError, OSError, ValueError, TypeError,
                AttributeError):
            return FALLBACK_STALL_SECONDS

    def _parse_status(self, text: str) -> str | None:
        if self._parser is None:
            from _hooks_path import load_hooks_lib
            self._parser = load_hooks_lib().parse_worker_status
        return self._parser(text)

    def _observations(self) -> list[tuple[str, str | None, float]]:
        runs = self.ws / "runs"
        if not runs.is_dir():
            return []
        out: list[tuple[str, str | None, float]] = []
        for p in sorted(runs.glob(WORKER_STATUS_GLOB)):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
                mtime = p.stat().st_mtime
            except OSError:
                continue
            out.append((p.stem, self._parse_status(text), mtime))
        return out

    @staticmethod
    def _terminal_event(stem: str, status: str | None,
                        events: list[SourceEvent]) -> None:
        if status in AGENT_COMPLETED_STATUSES:
            events.append(SourceEvent(AGENT_COMPLETED_KIND, {
                "agent": stem, "status": str(status)}))
        elif status in AGENT_FAILED_STATUSES:
            events.append(SourceEvent(AGENT_FAILED_KIND, {
                "agent": stem, "reason": str(status)}))

    def _transitions(self, stem: str, status: str | None,
                     prev: tuple[str | None, bool] | None,
                     events: list[SourceEvent]) -> bool:
        if prev is None:
            events.append(SourceEvent(AGENT_SPAWNED_KIND, {
                "agent": stem, "status": status or ""}))
            self._terminal_event(stem, status, events)
            return True
        prev_status = prev[0]
        if status == prev_status:
            return False
        if (status in AGENT_COMPLETED_STATUSES
                and prev_status not in AGENT_COMPLETED_STATUSES):
            events.append(SourceEvent(AGENT_COMPLETED_KIND, {
                "agent": stem, "status": str(status)}))
        elif status in AGENT_FAILED_STATUSES:
            events.append(SourceEvent(AGENT_FAILED_KIND, {
                "agent": stem, "reason": str(status)}))
        elif _is_active_status(status) and not _is_active_status(prev_status):
            events.append(SourceEvent(AGENT_SPAWNED_KIND, {
                "agent": stem, "status": status or ""}))
        return True

    @staticmethod
    def _stall_check(stem: str, status: str | None, mtime: float,
                     wall: float, limit: float, stalled: bool,
                     events: list[SourceEvent]) -> bool:
        if not _is_active_status(status):
            return False
        if stalled:
            return True
        age = max(0.0, wall - mtime)
        if age <= limit:
            return False
        events.append(SourceEvent(AGENT_STALLED_KIND, {
            "agent": stem, "silent_minutes": int(age // 60)}))
        return True

    def poll(self, now: float) -> list[SourceEvent]:
        observations = self._observations()
        if self._agents is None:
            self._agents = {
                stem: (status, False) for stem, status, _m in observations}
            return []
        events: list[SourceEvent] = []
        wall = time.time()
        limit = self._stall_limit()
        new_state: dict[str, tuple[str | None, bool]] = {}
        for stem, status, mtime in observations:
            prev = self._agents.get(stem)
            stalled = bool(prev[1]) if prev is not None else False
            if self._transitions(stem, status, prev, events):
                stalled = False
            stalled = self._stall_check(
                stem, status, mtime, wall, limit, stalled, events)
            new_state[stem] = (status, stalled)
        self._agents = new_state
        return events


class DeadlineWatcher(Watcher):
    """The deadline source: a due runs/rollout-timer-wake.json fires the
    host settle face once and renames to .fired (the single-consume /
    restart-rearm guard), emitting worker.reap-window."""
    name = "deadline"

    def fire_once(self) -> dict | None:
        """Fire a live wake contract once (any deadline) and return the
        reap-window detail; absent/already-fired -> None."""
        p_wake = self.ws / DEADLINE_WAKE_REL
        if not p_wake.is_file():
            return None
        try:
            wake = json.loads(p_wake.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(wake, dict):
            return None
        rid = str(wake.get("rollout_id") or "")
        from rlvr.rollout_timer_host import deadline_fire_face
        deadline_fire_face(self.ws, rid)
        os.replace(p_wake, p_wake.with_name(p_wake.name + ".fired"))
        return {"window": f"rollout:{rid} deadline reached"}

    def poll(self, now: float) -> list[SourceEvent]:
        import event_loop  # lazy: the due-deadline read face
        if event_loop.timer_wake_due(self.ws) is None:
            return []
        detail = self.fire_once()
        if detail is None:
            return []
        return [SourceEvent(REAP_WINDOW_KIND, detail)]


def default_watchers(ws: Path | str) -> tuple[Watcher, ...]:
    """The five declared event sources (attach order)."""
    ws = Path(ws)
    return (
        FileDiffWatcher(ws),
        RegistryWatcher(ws),
        SubagentWatcher(ws),
        WorkerMsgWatcher(ws),
        DeadlineWatcher(ws),
    )
