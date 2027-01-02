#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mise.py — the deterministic mise snapshot ("what the scheduler sees").

Read-only, plain-JSON snapshot of the task-pipeline layer (issue 1323):
the backlog (open issues), the pipeline registry projection (slots,
trust-dial mode, active / queued / ready-now), the git worktrees with
their branch / base / dirty state, the recent dev-events log tail, a
recent history pieced from those events, and warnings from real
detections (dirty worktree, stale 0-byte index.lock, stale registry
rows, CI-red from the latest ci event).

Determinism: the snapshot carries NO wall-clock wall field — every
timestamp in it comes from a record. The builder takes an injectable
clock (default: now, UTC) used only to evaluate staleness; the same
inputs and clock render byte-identical JSON (canonical key order, sorted
lists). The backlog source is injectable: GhIssueSource degrades to an
explicit unavailable marker when gh is missing / offline / malformed;
OfflineBacklogSource is the deterministic offline face.

Read-only: no file, git ref or registry is written. CLI `--json` prints
the canonical JSON snapshot; the default prints a human-inspectable
report. Exit codes mirror the devkit family: 0 snapshot produced (warnings
are data) / 1 REFUSE (invalid pipeline registry record) / 2 unverifiable
(not a git worktree, unreadable registry, usage error).

Decision disclosure: backlog limit 100 (gh page), recent-events window 50,
stale threshold 12h (mirrors pipeline_registry / chain_acceptance).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_DEVKIT_DIR = Path(__file__).resolve().parent
if str(_DEVKIT_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVKIT_DIR))
from dev_events import (  # noqa: E402
    DevEventsLog,
    UnverifiableError as EventsUnverifiableError,
)
from pipeline_registry import (  # noqa: E402
    STALE_DEFAULT_HOURS,
    PipelineRegistry,
    RecordRefusedError,
    UnverifiableError,
)

SCHEMA = "dev-mise/1"
DEFAULT_RECENT_EVENTS = 50
DEFAULT_GH_LIMIT = 100
GIT_TIMEOUT_S = 30
GH_TIMEOUT_S = 15
CI_EVENT_TYPES = ("ci.red", "ci.green")

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


class BacklogSource:
    """Source of the backlog section; subclasses return a normalized dict."""

    source_name = "unavailable"

    def fetch(self) -> dict:
        raise NotImplementedError

    @classmethod
    def unavailable(cls, reason: str) -> dict:
        return {"available": False, "source": cls.source_name,
                "issues": [], "reason": reason}


class OfflineBacklogSource(BacklogSource):
    """Deterministic offline face: backlog explicitly marked unavailable."""

    source_name = "offline"

    def fetch(self) -> dict:
        return self.unavailable("offline mode (--offline)")


class GhIssueSource(BacklogSource):
    """Open issues through `gh issue list`; failures degrade explicitly."""

    source_name = "gh"

    def __init__(self, repo: Path, *, limit: int = DEFAULT_GH_LIMIT):
        self.repo = Path(repo)
        self.limit = limit

    def fetch(self) -> dict:
        argv = ["gh", "issue", "list", "--state", "open",
                "--limit", str(self.limit), "--json",
                "number,title,labels,updatedAt"]
        try:
            result = self._invoke(argv)
        except (OSError, subprocess.SubprocessError) as exc:
            return self.unavailable(f"gh issue list failed: {exc}")
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            head = detail.splitlines()[0][:120] if detail else "no output"
            return self.unavailable(
                f"gh issue list failed (rc={result.returncode}): {head}")
        return self._parse_issues(result.stdout)

    def _invoke(self, argv: list[str]):
        return subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=GH_TIMEOUT_S, cwd=self.repo)

    def _parse_issues(self, stdout: str) -> dict:
        try:
            rows = json.loads(stdout)
        except json.JSONDecodeError:
            return self.unavailable("gh returned malformed output")
        if not isinstance(rows, list):
            return self.unavailable("gh returned malformed output")
        issues: list[dict] = []
        for row in rows:
            if (not isinstance(row, dict)
                    or not isinstance(row.get("number"), int)
                    or not isinstance(row.get("title"), str)):
                return self.unavailable("gh returned malformed output")
            updated = row.get("updatedAt")
            issues.append({
                "number": row["number"],
                "title": row["title"],
                "labels": self._label_names(row.get("labels")),
                "updated_at": updated if isinstance(updated, str) else None,
            })
        issues.sort(key=lambda issue: issue["number"])
        return {"available": True, "source": self.source_name,
                "issues": issues}

    @staticmethod
    def _label_names(raw: object) -> list[str]:
        names: list[str] = []
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, dict) and isinstance(item.get("name"),
                                                         str):
                    names.append(item["name"])
        return sorted(names)


class GitWorktreeProbe:
    """Read-only git queries used by the mise snapshot."""

    def __init__(self, repo: Path):
        self.repo = Path(repo)

    @staticmethod
    def _run(cwd: Path, *args: str, env: dict | None = None):
        return subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S,
            env=env)

    def validate(self) -> None:
        if not self.repo.is_dir():
            raise UnverifiableError(f"--repo {self.repo} is not a directory")
        try:
            result = self._run(self.repo, "rev-parse", "--git-dir")
        except (OSError, subprocess.SubprocessError) as exc:
            raise UnverifiableError(
                f"git failed in {self.repo}: {exc}") from exc
        if result.returncode != 0:
            raise UnverifiableError(
                f"--repo {self.repo} is not a git repository")

    def worktrees(self) -> list[dict]:
        try:
            result = self._run(self.repo, "worktree", "list", "--porcelain")
        except (OSError, subprocess.SubprocessError) as exc:
            raise UnverifiableError(
                f"git worktree list failed in {self.repo}: {exc}") from exc
        if result.returncode != 0:
            raise UnverifiableError(
                f"git worktree list failed in {self.repo}: "
                f"{result.stderr.strip()}")
        return self._parse_porcelain(result.stdout)

    @staticmethod
    def _parse_porcelain(text: str) -> list[dict]:
        entries: list[dict] = []
        current: dict = {}
        for line in text.splitlines():
            if not line.strip():
                if current:
                    entries.append(GitWorktreeProbe._finish(current))
                    current = {}
                continue
            key, _, value = line.partition(" ")
            if key == "worktree":
                current["path"] = value
            elif key == "HEAD":
                current["base"] = value
            elif key == "branch":
                current["branch"] = value.removeprefix("refs/heads/")
            elif key == "bare":
                current["bare"] = True
                current["branch"] = None
            elif key == "detached":
                current["branch"] = None
        if current:
            entries.append(GitWorktreeProbe._finish(current))
        return sorted(entries, key=lambda entry: entry["path"])

    @staticmethod
    def _finish(raw: dict) -> dict:
        return {"path": raw.get("path", ""), "branch": raw.get("branch"),
                "base": raw.get("base"), "bare": bool(raw.get("bare"))}

    def status_counts(self, path: str) -> tuple[bool | None, int | None]:
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        try:
            result = self._run(Path(path), "status", "--porcelain", env=env)
        except (OSError, subprocess.SubprocessError):
            return None, None
        if result.returncode != 0:
            return None, None
        changes = len(result.stdout.splitlines())
        return changes > 0, changes

    def index_lock(self, path: str) -> Path | None:
        try:
            result = self._run(
                Path(path), "rev-parse", "--git-path", "index.lock")
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode != 0:
            return None
        raw = result.stdout.strip()
        if not raw:
            return None
        lock = Path(raw)
        return lock if lock.is_absolute() else Path(path) / lock

    def branch_head(self, branch: str) -> str | None:
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            try:
                result = self._run(
                    self.repo, "rev-parse", "--verify", "--quiet",
                    f"{ref}^{{commit}}")
            except (OSError, subprocess.SubprocessError):
                return None
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.strip()
        return None


class MiseSnapshotBuilder:
    """Builds the deterministic snapshot dict from injected inputs."""

    def __init__(self, *, repo: Path, registry_path: Path,
                 events_log_path: Path, backlog: BacklogSource,
                 now: datetime | None = None,
                 stale_hours: int = STALE_DEFAULT_HOURS,
                 recent_limit: int = DEFAULT_RECENT_EVENTS):
        self.repo = Path(repo)
        self.registry_path = Path(registry_path)
        self.events_log_path = Path(events_log_path)
        self.backlog = backlog
        clock = now if now is not None else datetime.now(timezone.utc)
        if clock.tzinfo is None:
            raise ValueError("now must be a timezone-aware datetime")
        self._now = clock
        self.stale_hours = stale_hours
        self.recent_limit = recent_limit
        self._probe = GitWorktreeProbe(self.repo)

    def build(self) -> dict:
        self._probe.validate()
        worktrees, warnings = self._worktrees()
        pipelines, pipeline_warnings = self._pipelines()
        events, history, event_warnings = self._events()
        warnings = [*warnings, *pipeline_warnings, *event_warnings]
        return {
            "schema": SCHEMA,
            "repo": str(self.repo.resolve()),
            "backlog": self._backlog_section(),
            "pipelines": pipelines,
            "worktrees": worktrees,
            "recent_events": events,
            "recent_history": history,
            "warnings": sorted(warnings),
        }

    def _backlog_section(self) -> dict:
        raw = self.backlog.fetch()
        if not isinstance(raw, dict) or not isinstance(
                raw.get("available"), bool):
            return BacklogSource.unavailable(
                "backlog source returned an invalid section")
        if not raw["available"]:
            return {
                "available": False,
                "source": str(raw.get("source") or "unavailable"),
                "issues": [],
                "reason": str(raw.get("reason") or "unavailable"),
            }
        issues = self._normalized_issues(raw.get("issues"))
        return {"available": True,
                "source": str(raw.get("source") or "unknown"),
                "issues": issues}

    @staticmethod
    def _normalized_issues(raw: object) -> list[dict]:
        issues: list[dict] = []
        for item in raw if isinstance(raw, list) else []:
            if (not isinstance(item, dict)
                    or not isinstance(item.get("number"), int)
                    or not isinstance(item.get("title"), str)):
                continue
            labels = item.get("labels")
            names = sorted(str(label)
                           for label in labels) if isinstance(
                labels, list) else []
            updated = item.get("updated_at")
            issues.append({
                "number": item["number"],
                "title": item["title"],
                "labels": names,
                "updated_at": updated if isinstance(updated, str) else None,
            })
        issues.sort(key=lambda issue: issue["number"])
        return issues

    def _worktrees(self) -> tuple[list[dict], list[str]]:
        entries: list[dict] = []
        warnings: list[str] = []
        for raw in self._probe.worktrees():
            path = raw["path"]
            if raw["bare"]:
                entries.append({"path": path, "branch": None,
                                "base": raw["base"], "bare": True,
                                "dirty": None, "changes": None})
                continue
            dirty, changes = self._probe.status_counts(path)
            if dirty is None:
                warnings.append(f"worktree status unreadable: {path}")
            elif dirty:
                warnings.append(
                    f"dirty worktree: {path} ({changes} uncommitted "
                    "change(s))")
            lock_warning = self._stale_lock_warning(path)
            if lock_warning is not None:
                warnings.append(lock_warning)
            entries.append({"path": path, "branch": raw["branch"],
                            "base": raw["base"], "bare": False,
                            "dirty": dirty, "changes": changes})
        return entries, warnings

    def _stale_lock_warning(self, path: str) -> str | None:
        lock = self._probe.index_lock(path)
        if lock is None:
            return None
        try:
            size = lock.stat().st_size
        except FileNotFoundError:
            return None
        except OSError as exc:
            return f"index.lock unreadable: {lock}: {exc}"
        if size == 0:
            return (f"stale index.lock: {lock} (0 bytes, no holder check)")
        return None

    def _pipelines(self) -> tuple[dict, list[str]]:
        empty = {"available": False, "mode": None, "slots": None,
                 "active": [], "queued": [], "ready_now": [], "rows": []}
        if not self.registry_path.exists():
            reason = f"no such registry: {self.registry_path}"
            return ({**empty, "reason": reason},
                    [f"pipeline registry unavailable: {reason}"])
        registry = PipelineRegistry.load(self.registry_path)
        findings = registry.check_findings(
            stale_hours=self.stale_hours, now=self._now)
        warnings = [f"registry {finding.severity}: {finding.text}"
                    for finding in findings]
        queued = registry.queued()
        section = {
            "available": True,
            "mode": registry.mode,
            "slots": registry.slots,
            "active": [pipeline.id for pipeline in registry.active()],
            "queued": [pipeline.id for pipeline in queued],
            "ready_now": [pipeline.id for pipeline in queued
                          if self._deps_ready(registry, pipeline)],
            "rows": [self._row(pipeline) for pipeline in registry.pipelines],
        }
        return section, warnings

    def _deps_ready(self, registry: PipelineRegistry,
                    pipeline) -> bool:
        for dep_id in pipeline.depends_on:
            parent = registry.find(dep_id)
            if parent is None or self._probe.branch_head(parent.branch) is None:
                return False
        return True

    @staticmethod
    def _row(pipeline) -> dict:
        return {
            "id": pipeline.id,
            "issue": pipeline.issue,
            "status": pipeline.status,
            "stage": pipeline.stage,
            "agent": pipeline.agent,
            "depends_on": list(pipeline.depends_on),
            "branch": pipeline.branch,
            "updated_at": pipeline.updated_at,
            "stage_started_at": pipeline.stage_started_at,
            "completed_at": pipeline.completed_at,
        }

    def _events(self) -> tuple[dict, dict, list[str]]:
        log = DevEventsLog(self.events_log_path)
        try:
            events = log.read()
        except EventsUnverifiableError as exc:
            section = {"available": False, "reason": str(exc),
                       "events": [], "total": 0}
            return (section, {"by_type": {}},
                    [f"dev-events log unavailable: {exc}"])
        recent = (events[-self.recent_limit:]
                  if self.recent_limit > 0 else ())
        section = {"available": True,
                   "events": [event.to_dict() for event in recent],
                   "total": len(events)}
        counts: dict[str, int] = {}
        for event in events:
            counts[event.type] = counts.get(event.type, 0) + 1
        history = {"by_type": {name: counts[name] for name in sorted(counts)}}
        return section, history, self._ci_warning(events)

    @staticmethod
    def _ci_warning(events: tuple) -> list[str]:
        latest_key = None
        latest_event = None
        for index, event in enumerate(events):
            if event.type not in CI_EVENT_TYPES:
                continue
            ts = _parse_ts(event.ts)
            if ts is None:
                continue
            key = (ts, index)
            if latest_key is None or key > latest_key:
                latest_key, latest_event = key, event
        if latest_event is not None and latest_event.type == "ci.red":
            return [f"CI red: latest ci event is ci.red at {latest_event.ts}"]
        return []


def render_json(doc: dict) -> str:
    """Canonical JSON rendering (sorted keys, fixed indent, trailing newline)."""
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _render_backlog(backlog: dict) -> list[str]:
    if not backlog.get("available"):
        return [f"backlog: unavailable — {backlog.get('reason', '')}"]
    lines = [f"backlog: {len(backlog['issues'])} open issue(s) "
             f"({backlog.get('source')})"]
    for issue in backlog["issues"]:
        labels = ",".join(issue.get("labels") or []) or "-"
        lines.append(f"  {issue['number']}  {issue['title']}  [{labels}]")
    return lines


def _render_pipelines(pipelines: dict) -> list[str]:
    if not pipelines.get("available"):
        return [f"pipelines: unavailable — {pipelines.get('reason', '')}"]
    lines = [f"pipelines: mode={pipelines['mode']} slots={pipelines['slots']} "
             f"active={len(pipelines['active'])} "
             f"queued={len(pipelines['queued'])} "
             f"ready={len(pipelines['ready_now'])}"]
    ready = set(pipelines["ready_now"])
    for row in pipelines["rows"]:
        marker = " READY" if row["id"] in ready else ""
        lines.append(
            f"  {row['id']}  {row['status']:9s} issue={row['issue']} "
            f"stage={row['stage'] or '-'} agent={row['agent'] or '-'} "
            f"branch={row['branch']}{marker}")
    return lines


def _render_worktrees(worktrees: list[dict]) -> list[str]:
    lines = [f"worktrees: {len(worktrees)}"]
    for entry in worktrees:
        base = (entry.get("base") or "-")[:12]
        if entry.get("bare"):
            lines.append(f"  {entry['path']}  branch=bare base={base} "
                         "dirty=- changes=-")
            continue
        if entry["dirty"] is None:
            dirty = "unknown"
        else:
            dirty = "yes" if entry["dirty"] else "no"
        lines.append(
            f"  {entry['path']}  branch={entry.get('branch') or 'detached'} "
            f"base={base} dirty={dirty} changes={entry.get('changes')}")
    return lines


def _render_events(section: dict, history: dict) -> list[str]:
    if not section.get("available"):
        lines = [f"recent_events: unavailable — {section.get('reason', '')}"]
    else:
        lines = [f"recent_events: {len(section['events'])} of "
                 f"{section.get('total', 0)}"]
        for event in section["events"]:
            payload = json.dumps(event["payload"], sort_keys=True)
            lines.append(f"  {event['ts']}  {event['type']}  {payload}")
    by_type = history.get("by_type") or {}
    summary = ", ".join(f"{key}={value}"
                        for key, value in sorted(by_type.items())) or "-"
    lines.append(f"recent_history: {summary}")
    return lines


def render_text(doc: dict) -> str:
    """Human-inspectable rendering of the snapshot."""
    lines = [f"MISE {doc['repo']}"]
    lines.extend(_render_backlog(doc["backlog"]))
    lines.extend(_render_pipelines(doc["pipelines"]))
    lines.extend(_render_worktrees(doc["worktrees"]))
    lines.extend(_render_events(doc["recent_events"], doc["recent_history"]))
    warnings = doc["warnings"]
    lines.append(f"warnings: {len(warnings)}")
    for warning in warnings:
        lines.append(f"  - {warning}")
    return "\n".join(lines) + "\n"


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {text!r}")
    return value


class MiseCli:
    """argparse front end for the mise snapshot."""

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="mise.py",
            description=(
                "Deterministic read-only mise snapshot (issue 1323): what "
                "the task-pipeline scheduler sees — backlog, pipelines, "
                "worktrees, recent events/history, warnings. Exit: 0 "
                "snapshot / 1 REFUSE (invalid registry) / 2 unverifiable."))
        parser.add_argument("--repo", default=".",
                            help="git clone/worktree to inspect (default: cwd)")
        parser.add_argument("--registry", default=None,
                            help="pipeline registry path override "
                                 "(env KUNGLAO_PIPELINES_REGISTRY)")
        parser.add_argument("--events", default=None,
                            help="dev-events log path override "
                                 "(env KUNGLAO_DEV_EVENTS_LOG)")
        parser.add_argument("--stale-hours", type=_positive_int,
                            default=STALE_DEFAULT_HOURS,
                            help="registry rows older than this many hours "
                                 f"warn STAGNANT (default "
                                 f"{STALE_DEFAULT_HOURS})")
        parser.add_argument("--recent", type=_positive_int,
                            default=DEFAULT_RECENT_EVENTS,
                            help="recent_events tail size "
                                 f"(default {DEFAULT_RECENT_EVENTS})")
        parser.add_argument("--offline", action="store_true",
                            help="skip GitHub issue lookup; backlog is "
                                 "marked unavailable")
        parser.add_argument("--json", action="store_true", dest="as_json",
                            help="emit canonical JSON instead of text")
        return parser

    def run(self, argv: list[str] | None = None) -> int:
        args = self.build_parser().parse_args(argv)
        repo = Path(args.repo)
        backlog = (OfflineBacklogSource() if args.offline
                   else GhIssueSource(repo))
        try:
            doc = MiseSnapshotBuilder(
                repo=repo,
                registry_path=PipelineRegistry.resolve_path(args.registry),
                events_log_path=DevEventsLog.resolve_path(args.events),
                backlog=backlog,
                stale_hours=args.stale_hours,
                recent_limit=args.recent,
            ).build()
        except UnverifiableError as exc:
            print(f"mise: {exc}", file=sys.stderr)
            return RC_UNVERIFIABLE
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            return RC_REFUSE
        if args.as_json:
            print(render_json(doc), end="")
        else:
            print(render_text(doc), end="")
        return RC_PASS


def main(argv: list[str] | None = None) -> int:
    return MiseCli().run(argv)


if __name__ == "__main__":
    sys.exit(main())
