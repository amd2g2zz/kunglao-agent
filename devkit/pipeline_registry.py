#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline_registry.py — the repo-external task-pipeline registry (issue 1322).

Reader/writer for ~/.claude/kunglao-chains/pipelines.json (schema
dev-pipelines/1), the process record of the task-pipeline layer
(devkit/docs/development-standard.md section 11). Process records stay
OUTSIDE the repository, same rule as the chain records (spec section 6).

A pipeline is one task: one issue, one branch, one worktree, one PR;
the serial handoff chain runs unchanged inside it. The registry stores
the concurrency cap (slots), the dependency edges (depends_on parent
pipeline ids) and the clean-environment anchor (base sha).

PipelineRegistry is reusable by other devkit gauges (e.g. a mise
snapshot): load() returns a validated immutable view (slots, pipelines,
find/live/active/queued queries); mutators return a new registry and
save() persists it. This module owns validation and the record-external
path resolution (default ~/.claude/kunglao-chains/pipelines.json, env
KUNGLAO_PIPELINES_REGISTRY overrides, declared in runtime_switches).

Contradiction rules (REFUSE): unique ids; queued rows carry no agent;
active rows carry an agent and a timezone-qualified updated_at;
depends_on references registered ids only, without self-reference or
cycles; the active count may not exceed slots; live pipelines
(queued/active/blocked) may not share a worktree or a branch.

Schema dev-pipelines/1 is extended compatibly (issue 1323): optional
stage_started_at / completed_at on each pipeline row (transition stamps:
stage_started_at marks when the current stage began, cleared on queued;
completed_at marks a terminal row), and the top-level trust dial `mode`
(auto | supervised | manual, default supervised; release/tag stays manual
regardless). Records written before those fields existed still load.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import runtime_switches  # noqa: E402

SCHEMA = "dev-pipelines/1"
VALID_STATUSES = ("queued", "active", "blocked", "merged", "abandoned")
TERMINAL_STATUSES = frozenset({"merged", "abandoned"})
VALID_MODES = ("auto", "supervised", "manual")
DEFAULT_MODE = "supervised"
DEFAULT_SLOTS = 3
STALE_DEFAULT_HOURS = 12
REGISTRY_ENV = "KUNGLAO_PIPELINES_REGISTRY"

_BASE_RE = re.compile(r"[0-9a-f]{7,40}")


class UnverifiableError(RuntimeError):
    """A required check could not run (missing registry, bad JSON, no origin)."""


class RecordRefusedError(RuntimeError):
    """The registry or the requested change violates the record's contract."""


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_ts(value: object) -> datetime | None:
    """Aware ISO8601 timestamp, or None (missing / naive / garbage)."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Finding:
    severity: str  # INFO / REFUSE / STAGNANT
    text: str

    def __str__(self) -> str:
        return f"{self.severity:8s} {self.text}"


@dataclass(frozen=True)
class Pipeline:
    id: str
    issue: int
    branch: str
    worktree: str
    base: str
    depends_on: tuple[str, ...] = ()
    status: str = "queued"
    stage: str | None = None
    agent: str | None = None
    updated_at: str = ""
    stage_started_at: str | None = None
    completed_at: str | None = None

    @property
    def is_live(self) -> bool:
        return self.status not in TERMINAL_STATUSES

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "issue": self.issue,
            "branch": self.branch,
            "worktree": self.worktree,
            "base": self.base,
            "depends_on": list(self.depends_on),
            "status": self.status,
            "stage": self.stage,
            "agent": self.agent,
            "updated_at": self.updated_at,
            "stage_started_at": self.stage_started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def queued(cls, *, id: str, issue: int, branch: str, worktree: str,
               base: str, depends_on: tuple[str, ...] = ()) -> "Pipeline":
        return cls.from_dict({
            "id": id,
            "issue": issue,
            "branch": branch,
            "worktree": worktree,
            "base": base,
            "depends_on": list(depends_on),
            "status": "queued",
            "stage": None,
            "agent": None,
            "updated_at": _now_iso(),
            "stage_started_at": None,
            "completed_at": None,
        })

    @classmethod
    def from_dict(cls, raw: object, index: int = 1) -> "Pipeline":
        """Validate one pipeline row; raise RecordRefusedError on violation."""
        if not isinstance(raw, dict):
            raise RecordRefusedError(f"pipeline #{index} is not an object")
        pid = cls._validated_id(raw, index)
        status, stage, agent = cls._validated_status(raw, pid)
        stage_started_at, completed_at = cls._validated_timeline(
            raw, status, pid)
        return cls(
            id=pid,
            issue=cls._validated_issue(raw, pid),
            branch=cls._validated_branch(raw, pid),
            worktree=cls._validated_worktree(raw, pid),
            base=cls._validated_base(raw, pid),
            depends_on=cls._validated_depends_on(raw, pid),
            status=status,
            stage=stage,
            agent=agent,
            updated_at=cls._validated_updated_at(raw, pid),
            stage_started_at=stage_started_at,
            completed_at=completed_at,
        )

    @staticmethod
    def _validated_id(raw: dict, index: int) -> str:
        pid = raw.get("id")
        if not isinstance(pid, str) or not pid.strip():
            raise RecordRefusedError(
                f"pipeline #{index}: 'id' must be a non-empty string")
        return pid

    @staticmethod
    def _validated_issue(raw: dict, pid: str) -> int:
        issue = raw.get("issue")
        if not _is_int(issue) or issue < 1:
            raise RecordRefusedError(
                f"{pid}: 'issue' must be a positive integer")
        return issue

    @staticmethod
    def _validated_branch(raw: dict, pid: str) -> str:
        branch = raw.get("branch")
        if (not isinstance(branch, str) or not branch.strip()
                or any(char.isspace() for char in branch)):
            raise RecordRefusedError(
                f"{pid}: 'branch' must be a non-empty branch name without "
                "spaces")
        return branch

    @staticmethod
    def _validated_worktree(raw: dict, pid: str) -> str:
        worktree = raw.get("worktree")
        if (not isinstance(worktree, str) or not worktree.strip()
                or not Path(worktree).is_absolute()):
            raise RecordRefusedError(
                f"{pid}: 'worktree' must be an absolute path")
        return worktree

    @staticmethod
    def _validated_base(raw: dict, pid: str) -> str:
        base = raw.get("base")
        if not isinstance(base, str) or not _BASE_RE.fullmatch(base):
            raise RecordRefusedError(
                f"{pid}: 'base' must be a 7-40 character lowercase hex sha")
        return base

    @staticmethod
    def _validated_depends_on(raw: dict, pid: str) -> tuple[str, ...]:
        depends_on = raw.get("depends_on")
        if (not isinstance(depends_on, list)
                or not all(isinstance(dep, str) and dep
                           for dep in depends_on)):
            raise RecordRefusedError(
                f"{pid}: 'depends_on' must be a list of pipeline ids")
        return tuple(depends_on)

    @classmethod
    def _validated_status(cls, raw: dict,
                          pid: str) -> tuple[str, str | None, str | None]:
        status = raw.get("status")
        if status not in VALID_STATUSES:
            raise RecordRefusedError(
                f"{pid}: status {status!r} — must be one of "
                f"{', '.join(VALID_STATUSES)}")
        stage = cls._optional_text(raw, "stage", pid)
        agent = cls._optional_text(raw, "agent", pid)
        if status == "queued" and agent is not None:
            raise RecordRefusedError(
                f"{pid}: queued row has agent {agent!r} — owner/status "
                "contradiction (the record lags the fact if work is in "
                "flight)")
        if status == "active" and agent is None:
            raise RecordRefusedError(
                f"{pid}: active row without an agent — who is doing the work?")
        return status, stage, agent

    @staticmethod
    def _optional_text(raw: dict, key: str, pid: str) -> str | None:
        value = raw.get(key)
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise RecordRefusedError(
                f"{pid}: '{key}' must be a non-empty string or null")
        return value

    @staticmethod
    def _validated_updated_at(raw: dict, pid: str) -> str:
        updated_at = raw.get("updated_at")
        if _parse_ts(updated_at) is None:
            raise RecordRefusedError(
                f"{pid}: 'updated_at' must be a timezone-qualified ISO8601 "
                "timestamp")
        return updated_at

    @classmethod
    def _validated_timeline(cls, raw: dict, status: str,
                            pid: str) -> tuple[str | None, str | None]:
        stage_started_at = cls._optional_ts(raw, "stage_started_at", pid)
        completed_at = cls._optional_ts(raw, "completed_at", pid)
        if status == "queued" and stage_started_at is not None:
            raise RecordRefusedError(
                f"{pid}: queued row carries stage_started_at — queued has no "
                "active stage")
        if status not in TERMINAL_STATUSES and completed_at is not None:
            raise RecordRefusedError(
                f"{pid}: completed_at is only valid on a terminal row "
                "(merged/abandoned)")
        return stage_started_at, completed_at

    @staticmethod
    def _optional_ts(raw: dict, key: str, pid: str) -> str | None:
        value = raw.get(key)
        if value is None:
            return None
        if _parse_ts(value) is None:
            raise RecordRefusedError(
                f"{pid}: '{key}' must be a timezone-qualified ISO8601 "
                "timestamp or null")
        return value


class PipelineRegistry:
    """Validated view over the repo-external pipeline registry (dev-pipelines/1).

    Reusable by later consumers (e.g. a mise snapshot): load() returns an
    immutable view (slots, pipelines, find/live/active/queued queries);
    mutators return a new registry and save() persists it.
    """

    def __init__(self, path: Path, slots: int,
                 pipelines: tuple[Pipeline, ...],
                 mode: str = DEFAULT_MODE):
        self.path = path
        self.slots = slots
        self.pipelines = pipelines
        self.mode = self.validate_mode(mode)

    @staticmethod
    def resolve_path(arg: str | None) -> Path:
        if arg:
            return Path(arg).expanduser()
        env = runtime_switches.get_str(REGISTRY_ENV)
        if env:
            return Path(env).expanduser()
        return Path.home() / ".claude" / "kunglao-chains" / "pipelines.json"

    @classmethod
    def new(cls, path: Path, slots: int = DEFAULT_SLOTS,
            mode: str = DEFAULT_MODE) -> "PipelineRegistry":
        cls._validate_slots(slots)
        return cls(path, slots, (), mode=mode)

    @staticmethod
    def _validate_slots(slots: object) -> None:
        if not _is_int(slots) or slots < 1:
            raise RecordRefusedError(
                f"slots must be a positive integer, got {slots!r}")

    @staticmethod
    def validate_mode(mode: object) -> str:
        """The trust dial value, or RecordRefusedError for anything else."""
        if not isinstance(mode, str) or mode not in VALID_MODES:
            raise RecordRefusedError(
                f"mode {mode!r} — must be one of {', '.join(VALID_MODES)}")
        return mode

    @classmethod
    def load(cls, path: Path) -> "PipelineRegistry":
        return cls.from_document(path, cls._read_document(path))

    @classmethod
    def from_document(cls, path: Path, doc: dict) -> "PipelineRegistry":
        schema = doc.get("schema")
        if schema != SCHEMA:
            raise RecordRefusedError(
                f"schema {schema!r} — the reader requires {SCHEMA!r} "
                "(the registry cannot vouch for another shape)")
        slots = doc.get("slots")
        cls._validate_slots(slots)
        mode = cls.validate_mode(doc.get("mode", DEFAULT_MODE))
        rows = doc.get("pipelines")
        if not isinstance(rows, list):
            raise RecordRefusedError("'pipelines' must be a list")
        pipelines = tuple(
            Pipeline.from_dict(row, index)
            for index, row in enumerate(rows, start=1))
        registry = cls(path, slots, pipelines, mode=mode)
        registry._validate_graph()
        return registry

    @staticmethod
    def _read_document(path: Path) -> dict:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:
            raise UnverifiableError(f"no such registry: {path}") from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise UnverifiableError(
                f"registry unreadable: {path}: {exc}") from exc
        try:
            doc = json.loads(text)
        except json.JSONDecodeError as exc:
            raise UnverifiableError(
                f"{path} is not valid JSON: {exc}") from exc
        if not isinstance(doc, dict):
            raise UnverifiableError(f"{path} is not a JSON object")
        return doc

    def _validate_graph(self) -> None:
        ids = [p.id for p in self.pipelines]
        duplicates = sorted({pid for pid in ids if ids.count(pid) > 1})
        if duplicates:
            raise RecordRefusedError(
                f"duplicate pipeline id(s): {', '.join(duplicates)}")
        known = set(ids)
        for pipeline in self.pipelines:
            for dep in pipeline.depends_on:
                if dep == pipeline.id:
                    raise RecordRefusedError(
                        f"{pipeline.id}: depends_on references itself")
                if dep not in known:
                    raise RecordRefusedError(
                        f"{pipeline.id}: depends_on unknown pipeline {dep!r}")
        self._reject_cycles()

    def _reject_cycles(self) -> None:
        graph = {p.id: p.depends_on for p in self.pipelines}
        state: dict[str, int] = {}

        def visit(pid: str, trail: list[str]) -> None:
            if state.get(pid) == 1:
                cycle = " -> ".join([*trail[trail.index(pid):], pid])
                raise RecordRefusedError(f"dependency cycle: {cycle}")
            if state.get(pid) == 2:
                return
            state[pid] = 1
            for dep in graph.get(pid, ()):
                visit(dep, [*trail, pid])
            state[pid] = 2

        for pid in sorted(graph):
            visit(pid, [])

    def find(self, pipeline_id: str) -> Pipeline | None:
        return next((p for p in self.pipelines if p.id == pipeline_id), None)

    def live(self) -> tuple[Pipeline, ...]:
        return tuple(p for p in self.pipelines if p.is_live)

    def active(self) -> tuple[Pipeline, ...]:
        return tuple(p for p in self.pipelines if p.status == "active")

    def queued(self) -> tuple[Pipeline, ...]:
        return tuple(p for p in self.pipelines if p.status == "queued")

    def with_pipeline(self, pipeline: Pipeline) -> "PipelineRegistry":
        return PipelineRegistry(
            self.path, self.slots, self.pipelines + (pipeline,),
            mode=self.mode)

    def replacing(self, pipeline: Pipeline) -> "PipelineRegistry":
        rows = tuple(pipeline if p.id == pipeline.id else p
                     for p in self.pipelines)
        return PipelineRegistry(self.path, self.slots, rows, mode=self.mode)

    def with_mode(self, mode: str) -> "PipelineRegistry":
        return PipelineRegistry(
            self.path, self.slots, self.pipelines,
            mode=self.validate_mode(mode))

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "slots": self.slots,
            "mode": self.mode,
            "pipelines": [p.to_dict() for p in self.pipelines],
        }

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            raise UnverifiableError(
                f"registry write failed: {self.path}: {exc}") from exc

    @staticmethod
    def _duplicate_conflicts(first: Pipeline,
                             second: Pipeline) -> list[Finding]:
        out: list[Finding] = []
        if Path(first.worktree) == Path(second.worktree):
            out.append(Finding(
                "REFUSE",
                f"{first.id} and {second.id}: duplicate live worktree "
                f"{first.worktree}"))
        if first.branch == second.branch:
            out.append(Finding(
                "REFUSE",
                f"{first.id} and {second.id}: duplicate live branch "
                f"{first.branch}"))
        return out

    def validate_addition(self, pipeline: Pipeline) -> None:
        if self.find(pipeline.id) is not None:
            raise RecordRefusedError(
                f"duplicate pipeline id {pipeline.id!r}")
        for dep in pipeline.depends_on:
            if dep == pipeline.id:
                raise RecordRefusedError(
                    f"{pipeline.id}: depends_on references itself")
            if self.find(dep) is None:
                raise RecordRefusedError(
                    f"{pipeline.id}: depends_on unknown pipeline {dep!r}")
        self._reject_live_collision(pipeline)

    def _reject_live_collision(self, pipeline: Pipeline) -> None:
        if not pipeline.is_live:
            return
        for other in self.live():
            if other.id == pipeline.id:
                continue
            if other.branch == pipeline.branch:
                raise RecordRefusedError(
                    f"{pipeline.id}: duplicate live branch "
                    f"{pipeline.branch!r} (already owned by {other.id})")
            if Path(other.worktree) == Path(pipeline.worktree):
                raise RecordRefusedError(
                    f"{pipeline.id}: duplicate live worktree "
                    f"{pipeline.worktree!r} (already owned by {other.id})")

    def advance_status(self, current: Pipeline, status: str, *,
                       stage: str | None = None,
                       agent: str | None = None) -> Pipeline:
        if status not in VALID_STATUSES:
            raise RecordRefusedError(
                f"status {status!r} — must be one of "
                f"{', '.join(VALID_STATUSES)}")
        if status == "queued":
            next_stage, next_agent = None, None
        else:
            next_stage = stage if stage is not None else current.stage
            next_agent = agent if agent is not None else current.agent
        now = _now_iso()
        updated = Pipeline.from_dict(replace(
            current, status=status, stage=next_stage, agent=next_agent,
            updated_at=now,
            stage_started_at=self._next_stage_started_at(
                current, status, next_stage, now),
            completed_at=self._next_completed_at(current, status, now),
        ).to_dict())
        if status == "active" and current.status != "active":
            actives = [p.id for p in self.active() if p.id != current.id]
            if len(actives) >= self.slots:
                raise RecordRefusedError(
                    f"slot cap {self.slots} reached — active pipelines: "
                    f"{', '.join(actives)}")
        self._reject_live_collision(updated)
        return updated

    @staticmethod
    def _next_stage_started_at(current: Pipeline, status: str,
                               next_stage: str | None,
                               now: str) -> str | None:
        if status == "queued":
            return None
        if status != "active":
            return current.stage_started_at
        if (current.status != "active" or next_stage != current.stage
                or current.stage_started_at is None):
            return now
        return current.stage_started_at

    @staticmethod
    def _next_completed_at(current: Pipeline, status: str,
                           now: str) -> str | None:
        if status not in TERMINAL_STATUSES:
            return None
        if current.status in TERMINAL_STATUSES and current.completed_at:
            return current.completed_at
        return now

    def check_findings(
            self, *, stale_hours: int = STALE_DEFAULT_HOURS,
            now: datetime | None = None) -> list[Finding]:
        """Record-level consistency: cap, duplicate live workspace, staleness."""
        findings: list[Finding] = []
        active = self.active()
        if len(active) > self.slots:
            findings.append(Finding(
                "REFUSE",
                f"active pipelines {len(active)} exceed the slots cap "
                f"{self.slots}: {', '.join(p.id for p in active)}"))
        live = self.live()
        for index, first in enumerate(live):
            for second in live[index + 1:]:
                findings.extend(self._duplicate_conflicts(first, second))
        findings.extend(self._stale_findings(active, stale_hours, now))
        return findings

    @staticmethod
    def _stale_findings(active: tuple[Pipeline, ...], stale_hours: int,
                        now: datetime | None = None) -> list[Finding]:
        clock = now if now is not None else datetime.now(timezone.utc)
        out: list[Finding] = []
        for pipeline in active:
            stamp = pipeline.stage_started_at or pipeline.updated_at
            ts = _parse_ts(stamp)
            if ts is not None and clock - ts > timedelta(hours=stale_hours):
                what = (f"stage {pipeline.stage or '-'} active since "
                        f"{pipeline.stage_started_at}"
                        if pipeline.stage_started_at else
                        f"still active since {pipeline.updated_at}")
                out.append(Finding(
                    "STAGNANT",
                    f"{pipeline.id}: {what}, older than the {stale_hours}h "
                    "threshold — the pipeline may be stalled"))
        return out
