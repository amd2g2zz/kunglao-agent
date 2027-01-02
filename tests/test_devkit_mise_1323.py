#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_mise_1323.py — registry trust dial/timestamps + mise snapshot.

Pins the high-ROI devkit additions of issue 1323:

  * trust dial — registry top-level mode (auto | supervised | manual,
    default supervised) readable/writable via pipeline_scheduler.py mode;
  * stage lifecycle timestamps — stage_started_at / completed_at on the
    pipeline record (transition rules, validation, stale-stage detection);
  * mise snapshot — devkit/mise.py deterministic read-only JSON view
    (backlog, pipelines, worktrees, recent_events, recent_history,
    warnings) with injectable backlog source and clock; no network in
    tests; byte-identical output for the same inputs.

CLI tests are subprocess-level (exit codes 0 pass / 1 REFUSE / 2
unverifiable / 3 STAGNANT); builder tests inject fakes for the backlog
source and the clock.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEDULER = REPO_ROOT / "devkit" / "pipeline_scheduler.py"
MISE = REPO_ROOT / "devkit" / "mise.py"
DEV_EVENTS = REPO_ROOT / "devkit" / "dev_events.py"
REGISTRY_ENV = "KUNGLAO_PIPELINES_REGISTRY"
LOG_ENV = "KUNGLAO_DEV_EVENTS_LOG"

sys.path.insert(0, str(REPO_ROOT / "devkit"))
import dev_events  # noqa: E402
import mise  # noqa: E402
import pipeline_registry  # noqa: E402

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2
RC_STAGNANT = 3

SAMPLE_SHA = "a" * 40
_UNSET = object()
FIXED_NOW = datetime(2027, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
OLD_TS = "2026-01-01T00:00:00Z"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago_iso(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _run(script: Path, *argv: str,
         env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(script), *argv],
        capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
        errors="replace", env=full_env)


def _sched(registry: Path, *argv: str) -> subprocess.CompletedProcess:
    return _run(SCHEDULER, "--registry", str(registry), *argv)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _mk_repo(tmp: Path) -> tuple[Path, str]:
    repo = tmp / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("dev", encoding="utf-8")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-qm", "initial")
    tip = _git(repo, "rev-parse", "HEAD")
    _git(repo, "update-ref", "refs/remotes/origin/dev", tip)
    return repo, tip


def _mk_worktree(repo: Path, path: Path, branch: str,
                 start: str = "HEAD") -> Path:
    _git(repo, "worktree", "add", "-q", "-b", branch, str(path), start)
    return path


def _pipeline(pid: str, *, status: str = "queued", agent: str | None = None,
              stage: str | None = None, branch: str | None = None,
              worktree: str | None = None, base: str = SAMPLE_SHA,
              depends_on: list[str] | None = None,
              updated_at: object = _UNSET,
              stage_started_at: object = _UNSET,
              completed_at: object = _UNSET, issue: int = 1323) -> dict:
    row = {
        "id": pid,
        "issue": issue,
        "branch": branch if branch is not None else f"feat/{pid.lower()}",
        "worktree": (worktree if worktree is not None
                     else str(REPO_ROOT / ".absent-worktrees" / pid)),
        "base": base,
        "depends_on": list(depends_on or []),
        "status": status,
        "stage": stage,
        "agent": agent,
        "updated_at": _now_iso() if updated_at is _UNSET else updated_at,
    }
    if stage_started_at is not _UNSET:
        row["stage_started_at"] = stage_started_at
    if completed_at is not _UNSET:
        row["completed_at"] = completed_at
    return row


def _write_registry(tmp: Path, pipelines: list[dict], *, slots: int = 3,
                    mode: object = _UNSET,
                    schema: str = "dev-pipelines/1") -> Path:
    path = tmp / "pipelines.json"
    doc: dict = {"schema": schema, "slots": slots, "pipelines": pipelines}
    if mode is not _UNSET:
        doc["mode"] = mode
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _row(path: Path, pid: str) -> dict:
    return next(p for p in _read(path)["pipelines"] if p["id"] == pid)


def _add_args(pid: str, tmp: Path) -> list[str]:
    return ["--id", pid, "--issue", "1323",
            "--branch", f"feat/{pid.lower()}",
            "--worktree", str(tmp / f"wt-{pid.lower()}"),
            "--base", SAMPLE_SHA]


# ===================================================== trust dial: mode

def test_registry_without_mode_defaults_to_supervised(tmp_path):
    registry = _write_registry(tmp_path, [])

    r = _sched(registry, "mode")

    assert r.returncode == RC_PASS
    assert "MODE supervised" in r.stdout


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_mode_set_persists_and_reads_back(mode, tmp_path):
    registry = _write_registry(tmp_path, [])

    r = _sched(registry, "mode", mode)

    assert r.returncode == RC_PASS
    assert f"MODE supervised -> {mode}" in r.stdout
    assert _read(registry)["mode"] == mode
    assert f"MODE {mode}" in _sched(registry, "mode").stdout


def test_mode_same_value_is_a_noop(tmp_path):
    registry = _write_registry(tmp_path, [], mode="supervised")

    r = _sched(registry, "mode", "supervised")

    assert r.returncode == RC_PASS
    assert r.stdout.strip() == "MODE supervised"


def test_mode_invalid_cli_value_refused(tmp_path):
    registry = _write_registry(tmp_path, [])

    r = _sched(registry, "mode", "yolo")

    assert r.returncode == RC_REFUSE
    assert "mode" in r.stdout
    assert "mode" not in _read(registry)


def test_mode_invalid_record_value_refused(tmp_path):
    registry = _write_registry(tmp_path, [], mode="yolo")

    r = _sched(registry, "check")

    assert r.returncode == RC_REFUSE
    assert "mode" in r.stdout


def test_add_with_mode_creates_registry_with_that_mode(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _run(SCHEDULER, "--registry", str(registry), "add",
             *_add_args("P1", tmp_path), "--mode", "auto")

    assert r.returncode == RC_PASS
    doc = _read(registry)
    assert doc["mode"] == "auto"
    row = doc["pipelines"][0]
    assert row["stage_started_at"] is None
    assert row["completed_at"] is None


def test_add_defaults_to_supervised_mode(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _run(SCHEDULER, "--registry", str(registry), "add",
             *_add_args("P1", tmp_path))

    assert r.returncode == RC_PASS
    assert _read(registry)["mode"] == "supervised"


def test_add_conflicting_mode_refuses(tmp_path):
    registry = tmp_path / "pipelines.json"
    assert _run(SCHEDULER, "--registry", str(registry), "add",
                *_add_args("P1", tmp_path), "--mode", "auto").returncode == RC_PASS

    r = _run(SCHEDULER, "--registry", str(registry), "add",
             *_add_args("P2", tmp_path), "--mode", "manual")

    assert r.returncode == RC_REFUSE
    assert "mode" in r.stdout
    assert len(_read(registry)["pipelines"]) == 1


def test_add_invalid_mode_refuses(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _run(SCHEDULER, "--registry", str(registry), "add",
             *_add_args("P1", tmp_path), "--mode", "yolo")

    assert r.returncode == RC_REFUSE
    assert "mode" in r.stdout
    assert not registry.exists()


# ===================================== stage lifecycle timestamps

def test_activation_stamps_stage_started_at(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "w1")),
    ])

    r = _sched(registry, "set-status", "P1", "active",
               "--stage", "s1", "--agent", "a1")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "active"
    parsed = datetime.fromisoformat(
        row["stage_started_at"].replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert row["completed_at"] is None


def test_same_stage_preserves_start_and_stage_change_restamps(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s1",
                  branch="feat/p1", worktree=str(tmp_path / "w1"),
                  updated_at=_ago_iso(2), stage_started_at=OLD_TS),
    ])

    r = _sched(registry, "set-status", "P1", "active",
               "--stage", "s1", "--agent", "a1")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["stage_started_at"] == OLD_TS
    assert row["updated_at"] != _ago_iso(2)

    r = _sched(registry, "set-status", "P1", "active",
               "--stage", "s2", "--agent", "a1")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["stage"] == "s2"
    assert row["stage_started_at"] != OLD_TS
    assert row["stage_started_at"].endswith("Z")


def test_legacy_active_row_gets_stamped_on_next_active_status(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s1",
                  branch="feat/p1", worktree=str(tmp_path / "w1"),
                  updated_at=_ago_iso(1)),
    ])

    r = _sched(registry, "set-status", "P1", "active",
               "--stage", "s1", "--agent", "a1")

    assert r.returncode == RC_PASS
    assert _row(registry, "P1")["stage_started_at"].endswith("Z")


def test_queued_clears_stage_and_completed_timestamps(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="blocked", stage="s1",
                  branch="feat/p1", worktree=str(tmp_path / "w1"),
                  stage_started_at=OLD_TS),
    ])

    r = _sched(registry, "set-status", "P1", "queued")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["stage_started_at"] is None
    assert row["completed_at"] is None


def test_terminal_sets_completed_at_and_keeps_stage_start(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s2",
                  branch="feat/p1", worktree=str(tmp_path / "w1"),
                  stage_started_at=OLD_TS),
    ])

    r = _sched(registry, "set-status", "P1", "merged")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "merged"
    assert row["stage_started_at"] == OLD_TS
    assert row["completed_at"].endswith("Z")


def test_terminal_to_terminal_preserves_completed_at(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="merged", branch="feat/p1",
                  worktree=str(tmp_path / "w1"), completed_at=OLD_TS),
    ])

    r = _sched(registry, "set-status", "P1", "abandoned")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "abandoned"
    assert row["completed_at"] == OLD_TS


def test_reopen_from_terminal_clears_completed_at(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="merged", branch="feat/p1",
                  worktree=str(tmp_path / "w1"),
                  stage_started_at=OLD_TS, completed_at=OLD_TS),
    ])

    r = _sched(registry, "set-status", "P1", "active",
               "--stage", "s1", "--agent", "a1")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["completed_at"] is None
    assert row["stage_started_at"] != OLD_TS
    assert row["stage_started_at"].endswith("Z")


@pytest.mark.parametrize("row,needle", [
    (_pipeline("P1", status="active", agent="a1",
               stage_started_at="garbage"), "stage_started_at"),
    (_pipeline("P1", status="active", agent="a1",
               stage_started_at="2027-01-01T00:00:00"), "stage_started_at"),
    (_pipeline("P1", status="active", agent="a1",
               completed_at="2027-01-01T00:00:00Z"), "completed_at"),
    (_pipeline("P1", status="queued", stage_started_at=OLD_TS),
     "stage_started_at"),
    (_pipeline("P1", status="merged",
               completed_at="2027-01-01T00:00:00"), "completed_at"),
])
def test_invalid_timeline_fields_refuse(row, needle, tmp_path):
    registry = _write_registry(tmp_path, [row])

    r = _sched(registry, "check")

    assert r.returncode == RC_REFUSE
    assert needle in r.stdout


def test_legacy_rows_without_timeline_fields_read_clean(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s1",
                  branch="feat/p1", worktree=str(wt), base=tip),
        _pipeline("P2", status="merged", branch="feat/p2",
                  worktree=str(tmp_path / "wt-p2"), base=tip),
    ])

    r = _sched(registry, "check", "--repo", str(repo))

    assert r.returncode == RC_PASS


def test_stage_started_at_older_than_updated_at_reports_stagnant(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s2",
                  branch="feat/p1", worktree=str(wt), base=tip,
                  updated_at=_now_iso(), stage_started_at=_ago_iso(3)),
    ])

    r = _sched(registry, "check", "--repo", str(repo), "--stale-hours", "1")

    assert r.returncode == RC_STAGNANT
    assert "STAGNANT" in r.stdout
    assert "P1" in r.stdout
    assert "stage s2" in r.stdout


def test_fresh_stage_started_at_reads_clean(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s2",
                  branch="feat/p1", worktree=str(wt), base=tip,
                  updated_at=_now_iso(), stage_started_at=_now_iso()),
    ])

    r = _sched(registry, "check", "--repo", str(repo), "--stale-hours", "1")

    assert r.returncode == RC_PASS


# ===================================================== mise snapshot

class _FakeBacklog(mise.BacklogSource):
    source_name = "fake"

    def __init__(self, issues: list[dict]):
        self._issues = issues

    def fetch(self) -> dict:
        return {"available": True, "source": self.source_name,
                "issues": list(self._issues)}


class _FailingBacklog(mise.BacklogSource):
    source_name = "fake"

    def fetch(self) -> dict:
        return self.unavailable("source down")


def _builder(repo: Path, registry: Path, events_log: Path, *,
             backlog: mise.BacklogSource | None = None,
             now: datetime = FIXED_NOW, stale_hours: int = 12,
             recent_limit: int = 50) -> mise.MiseSnapshotBuilder:
    return mise.MiseSnapshotBuilder(
        repo=repo, registry_path=registry, events_log_path=events_log,
        backlog=backlog or _FakeBacklog([]), now=now,
        stale_hours=stale_hours, recent_limit=recent_limit)


def _fresh_ts() -> str:
    return _iso(FIXED_NOW - timedelta(hours=1))


def test_snapshot_shape_and_schema(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt), base=tip,
                  updated_at=_fresh_ts()),
    ])

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    assert doc["schema"] == "dev-mise/1"
    assert set(doc) == {"schema", "repo", "backlog", "pipelines",
                        "worktrees", "recent_events", "recent_history",
                        "warnings"}
    assert doc["repo"] == str(repo.resolve())


def test_snapshot_backlog_lists_open_issues_sorted(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])
    backlog = _FakeBacklog([
        {"number": 1323, "title": "second", "labels": ["zeta", "alpha"],
         "updated_at": "2027-01-01T00:00:00Z"},
        {"number": 1300, "title": "first", "labels": [], "updated_at": None},
    ])

    doc = _builder(repo, registry, tmp_path / "events.ndjson",
                   backlog=backlog).build()

    section = doc["backlog"]
    assert section["available"] is True
    assert section["source"] == "fake"
    assert [issue["number"] for issue in section["issues"]] == [1300, 1323]
    assert section["issues"][1]["labels"] == ["alpha", "zeta"]
    assert section["issues"][0]["updated_at"] is None


def test_snapshot_backlog_unavailable_marker_is_explicit(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])

    doc = _builder(repo, registry, tmp_path / "events.ndjson",
                   backlog=_FailingBacklog()).build()

    assert doc["backlog"] == {"available": False, "source": "fake",
                              "issues": [], "reason": "source down"}


def test_snapshot_backlog_invalid_section_is_unavailable(tmp_path):
    class _Broken(mise.BacklogSource):
        def fetch(self) -> dict:
            return {"available": "yes"}

    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])

    doc = _builder(repo, registry, tmp_path / "events.ndjson",
                   backlog=_Broken()).build()

    assert doc["backlog"]["available"] is False
    assert doc["backlog"]["issues"] == []


def test_gh_source_normalizes_and_sorts(tmp_path):
    payload = [
        {"number": 9, "title": "fix", "labels": [{"name": "bug"},
                                                 {"name": "area"}],
         "updatedAt": "2027-01-01T00:00:00Z"},
        {"number": 2, "title": "feat", "labels": [],
         "updatedAt": "2026-12-31T00:00:00Z"},
    ]
    calls: list[list[str]] = []

    class _Stub(mise.GhIssueSource):
        def _invoke(self, argv):
            calls.append(list(argv))
            return subprocess.CompletedProcess(
                argv, 0, stdout=json.dumps(payload), stderr="")

    out = _Stub(tmp_path, limit=7).fetch()

    assert out["available"] is True
    assert out["source"] == "gh"
    assert [issue["number"] for issue in out["issues"]] == [2, 9]
    assert out["issues"][1]["labels"] == ["area", "bug"]
    assert out["issues"][0]["updated_at"] == "2026-12-31T00:00:00Z"
    assert "--limit" in calls[0] and "7" in calls[0]
    assert "issue" in calls[0] and "list" in calls[0]


@pytest.mark.parametrize("result,needle", [
    (subprocess.CompletedProcess([], 1, stdout="", stderr="boom"), "boom"),
    (subprocess.CompletedProcess([], 0, stdout="{not json", stderr=""),
     "malformed"),
    (subprocess.CompletedProcess([], 0, stdout='{"a": 1}', stderr=""),
     "malformed"),
    (subprocess.CompletedProcess([], 0, stdout='[{"number": "x"}]',
                                 stderr=""), "malformed"),
])
def test_gh_source_degrades_on_bad_results(tmp_path, result, needle):
    class _Stub(mise.GhIssueSource):
        def _invoke(self, argv):
            return result

    out = _Stub(tmp_path).fetch()

    assert out["available"] is False
    assert out["issues"] == []
    assert needle in out["reason"]


def test_gh_source_degrades_on_spawn_error(tmp_path):
    class _Stub(mise.GhIssueSource):
        def _invoke(self, argv):
            raise OSError("no gh binary")

    out = _Stub(tmp_path).fetch()

    assert out["available"] is False
    assert "no gh binary" in out["reason"]


def test_gh_source_missing_binary_is_unavailable(tmp_path, monkeypatch):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))

    out = mise.GhIssueSource(tmp_path).fetch()

    assert out["available"] is False
    assert out["issues"] == []
    assert out["reason"]


def test_snapshot_pipelines_summary_and_ready_now(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt1 = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s1",
                  branch="feat/p1", worktree=str(wt1), base=tip,
                  updated_at=_fresh_ts(), stage_started_at=_fresh_ts()),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, updated_at=_fresh_ts()),
        _pipeline("P3", branch="feat/p3", worktree=str(tmp_path / "wt-p3"),
                  base=tip, depends_on=["P1"], updated_at=_fresh_ts()),
        _pipeline("P5", branch="feat/p5", worktree=str(tmp_path / "wt-p5"),
                  base=tip, updated_at=_fresh_ts()),
        _pipeline("P4", branch="feat/p4", worktree=str(tmp_path / "wt-p4"),
                  base=tip, depends_on=["P5"], updated_at=_fresh_ts()),
    ], slots=3, mode="auto")

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    section = doc["pipelines"]
    assert section["available"] is True
    assert section["slots"] == 3
    assert section["mode"] == "auto"
    assert section["active"] == ["P1"]
    assert section["queued"] == ["P2", "P3", "P5", "P4"]
    assert section["ready_now"] == ["P2", "P3", "P5"]
    rows = {row["id"]: row for row in section["rows"]}
    assert rows["P1"]["stage"] == "s1"
    assert rows["P1"]["stage_started_at"] == _fresh_ts()
    assert rows["P1"]["completed_at"] is None
    assert rows["P4"]["depends_on"] == ["P5"]


def test_snapshot_pipelines_unavailable_when_registry_missing(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    missing = tmp_path / "no-registry.json"

    doc = _builder(repo, missing, tmp_path / "events.ndjson").build()

    section = doc["pipelines"]
    assert section["available"] is False
    assert section["slots"] is None
    assert section["mode"] is None
    assert section["active"] == [] and section["queued"] == []
    assert section["ready_now"] == [] and section["rows"] == []
    assert "no such registry" in section["reason"]
    assert any("pipeline registry unavailable" in warning
               for warning in doc["warnings"])


def test_snapshot_pipelines_invalid_registry_raises(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [], schema="dev-pipelines/9")

    with pytest.raises(pipeline_registry.RecordRefusedError):
        _builder(repo, registry, tmp_path / "events.ndjson").build()


def test_snapshot_worktrees_branch_base_and_dirty(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    (wt / "wip.txt").write_text("dirty", encoding="utf-8")
    registry = _write_registry(tmp_path, [])

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    worktrees = doc["worktrees"]
    assert len(worktrees) == 2
    by_path = {Path(entry["path"]).resolve(): entry for entry in worktrees}
    linked = by_path[wt.resolve()]
    assert linked["branch"] == "feat/p1"
    assert linked["base"] == tip
    assert linked["dirty"] is True
    assert linked["changes"] == 1
    main = by_path[repo.resolve()]
    assert main["branch"] is not None
    assert main["base"] == tip
    assert main["dirty"] is False
    assert main["changes"] == 0


def test_snapshot_warns_dirty_worktree(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    (wt / "wip.txt").write_text("dirty", encoding="utf-8")
    registry = _write_registry(tmp_path, [])

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    assert any("dirty worktree" in warning and "wt-p1" in warning
               for warning in doc["warnings"])


def test_snapshot_bare_worktree_skips_probe_and_warning(tmp_path):
    bare = tmp_path / "bare.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    registry = _write_registry(tmp_path, [])

    doc = _builder(bare, registry, tmp_path / "events.ndjson").build()

    (entry,) = doc["worktrees"]
    assert entry["bare"] is True
    assert entry["branch"] is None
    assert entry["dirty"] is None and entry["changes"] is None
    assert not any("status unreadable" in warning
                   for warning in doc["warnings"])
    assert "branch=bare" in mise.render_text(doc)


def test_snapshot_warns_stale_zero_byte_index_lock(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    lock = Path(_git(wt, "rev-parse", "--git-path", "index.lock"))
    if not lock.is_absolute():
        lock = wt / lock
    lock.write_bytes(b"")
    registry = _write_registry(tmp_path, [])

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    assert any("stale index.lock" in warning and "0 bytes" in warning
               for warning in doc["warnings"])

    lock.write_bytes(b"busy")
    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()
    assert not any("index.lock" in warning for warning in doc["warnings"])


def test_snapshot_recent_events_and_history(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])
    log = dev_events.DevEventsLog(tmp_path / "events.ndjson")
    for i in range(60):
        event_type = "ci.red" if i % 2 == 0 else "pipeline.event"
        log.emit(event_type, {"i": i},
                 ts=f"2027-01-01T00:00:{i:02d}Z")

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    section = doc["recent_events"]
    assert section["available"] is True
    assert section["total"] == 60
    assert len(section["events"]) == 50
    assert section["events"][0]["payload"] == {"i": 10}
    assert section["events"][-1]["payload"] == {"i": 59}
    assert doc["recent_history"]["by_type"] == {"ci.red": 30,
                                                "pipeline.event": 30}

    small = _builder(repo, registry, tmp_path / "events.ndjson",
                     recent_limit=5).build()
    assert [e["payload"]["i"] for e in small["recent_events"]["events"]] == [
        55, 56, 57, 58, 59]


def test_snapshot_recent_events_malformed_log_marked_unavailable(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])
    log = tmp_path / "events.ndjson"
    log.write_text("garbage\n", encoding="utf-8")

    doc = _builder(repo, registry, log).build()

    assert doc["recent_events"]["available"] is False
    assert doc["recent_events"]["events"] == []
    assert doc["recent_events"]["reason"]
    assert doc["recent_history"] == {"by_type": {}}
    assert any("dev-events log unavailable" in warning
               for warning in doc["warnings"])


def test_snapshot_ci_red_warning_from_latest_ci_event(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])
    log_path = tmp_path / "events.ndjson"
    log = dev_events.DevEventsLog(log_path)
    log.emit("ci.red", {"pipeline": "P1"}, ts="2027-01-01T01:00:00Z")
    log.emit("ci.green", {"pipeline": "P1"}, ts="2027-01-01T02:00:00Z")

    doc = _builder(repo, registry, log_path).build()
    assert not any("CI red" in warning for warning in doc["warnings"])

    log.emit("ci.red", {"pipeline": "P2"}, ts="2027-01-01T03:00:00Z")
    doc = _builder(repo, registry, log_path).build()
    assert any("CI red" in warning and "2027-01-01T03:00:00Z" in warning
               for warning in doc["warnings"])


def test_snapshot_stale_registry_row_uses_injected_clock(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    stamp = "2027-01-02T00:00:00Z"
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", stage="s1",
                  branch="feat/p1", worktree=str(wt), base=tip,
                  updated_at=stamp, stage_started_at=stamp),
    ])

    early = _builder(repo, registry, tmp_path / "events.ndjson",
                     now=datetime(2027, 1, 2, 6, 0, 0,
                                  tzinfo=timezone.utc)).build()
    assert not any("STAGNANT" in warning for warning in early["warnings"])

    late = _builder(repo, registry, tmp_path / "events.ndjson",
                    now=datetime(2027, 1, 3, 6, 0, 0,
                                 tzinfo=timezone.utc)).build()
    assert any("STAGNANT" in warning and "P1" in warning
               for warning in late["warnings"])


def test_snapshot_warns_registry_cap_finding(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(tmp_path / "w1"), updated_at=_fresh_ts()),
        _pipeline("P2", status="active", agent="a2", branch="feat/p2",
                  worktree=str(tmp_path / "w2"), updated_at=_fresh_ts()),
    ], slots=1)

    doc = _builder(repo, registry, tmp_path / "events.ndjson").build()

    assert any("exceed the slots cap" in warning
               for warning in doc["warnings"])


def test_snapshot_byte_identical_and_no_wall_clock(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="merged", branch="feat/p1", worktree=str(wt),
                  base=tip, updated_at=_fresh_ts(), completed_at=_fresh_ts()),
    ], mode="auto")
    log = dev_events.DevEventsLog(tmp_path / "events.ndjson")
    log.emit("pipeline.merged", {"pipeline": "P1"},
             ts="2027-01-02T10:00:00Z")
    backlog = _FakeBacklog([
        {"number": 2, "title": "b", "labels": [], "updated_at": None},
        {"number": 1, "title": "a", "labels": ["x"], "updated_at": None},
    ])

    first = _builder(repo, registry, tmp_path / "events.ndjson",
                     backlog=backlog).build()
    second = _builder(repo, registry, tmp_path / "events.ndjson",
                      backlog=backlog).build()
    rendered = mise.render_json(first)

    assert rendered == mise.render_json(second)
    assert _iso(FIXED_NOW) not in rendered
    assert "generated" not in rendered.lower()
    assert json.loads(rendered)["schema"] == "dev-mise/1"


def test_snapshot_naive_clock_rejected(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [])

    with pytest.raises(ValueError):
        _builder(repo, registry, tmp_path / "events.ndjson",
                 now=datetime(2027, 1, 2, 12, 0, 0))


# ---------------------------------------------- mise CLI + integration

def _cli_fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="merged", branch="feat/p1", worktree=str(wt),
                  base=tip, updated_at=_now_iso(),
                  completed_at=_now_iso()),
    ], mode="supervised")
    log_path = tmp_path / "events.ndjson"
    dev_events.DevEventsLog(log_path).emit(
        "pipeline.merged", {"pipeline": "P1"}, ts=_now_iso())
    return repo, registry, log_path


def test_cli_json_snapshot_is_deterministic_and_read_only(tmp_path):
    repo, registry, log_path = _cli_fixture(tmp_path)
    argv = ["--repo", str(repo), "--registry", str(registry),
            "--events", str(log_path), "--offline", "--json"]

    before = (
        hashlib.sha256(registry.read_bytes()).hexdigest(),
        hashlib.sha256(log_path.read_bytes()).hexdigest(),
        _git(repo, "status", "--porcelain"),
        _git(tmp_path / "wt-p1", "status", "--porcelain"),
    )
    first = _run(MISE, *argv)
    second = _run(MISE, *argv)
    after = (
        hashlib.sha256(registry.read_bytes()).hexdigest(),
        hashlib.sha256(log_path.read_bytes()).hexdigest(),
        _git(repo, "status", "--porcelain"),
        _git(tmp_path / "wt-p1", "status", "--porcelain"),
    )

    assert first.returncode == RC_PASS
    assert first.stdout == second.stdout
    assert before == after
    doc = json.loads(first.stdout)
    assert doc["schema"] == "dev-mise/1"
    assert doc["backlog"]["available"] is False
    assert doc["backlog"]["issues"] == []
    assert doc["backlog"]["reason"]
    assert doc["pipelines"]["available"] is True
    assert doc["pipelines"]["mode"] == "supervised"
    assert doc["recent_events"]["available"] is True
    assert doc["recent_events"]["events"][0]["type"] == "pipeline.merged"
    assert doc["recent_history"]["by_type"] == {"pipeline.merged": 1}
    assert len(doc["worktrees"]) == 2
    assert doc["warnings"] == []


def test_cli_human_output_is_inspectable(tmp_path):
    repo, registry, log_path = _cli_fixture(tmp_path)

    r = _run(MISE, "--repo", str(repo), "--registry", str(registry),
             "--events", str(log_path), "--offline")

    assert r.returncode == RC_PASS
    for needle in ("MISE", "backlog", "pipelines", "worktrees",
                   "recent_events", "recent_history", "warnings", "P1",
                   "pipeline.merged", "wt-p1"):
        assert needle in r.stdout


def test_cli_invalid_registry_exits_refuse(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [], schema="dev-pipelines/9")

    r = _run(MISE, "--repo", str(repo), "--registry", str(registry),
             "--events", str(tmp_path / "events.ndjson"), "--offline")

    assert r.returncode == RC_REFUSE
    assert "REFUSE" in r.stdout and "schema" in r.stdout


def test_cli_corrupt_registry_exits_unverifiable(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    registry = tmp_path / "pipelines.json"
    registry.write_text("{not json", encoding="utf-8")

    r = _run(MISE, "--repo", str(repo), "--registry", str(registry),
             "--events", str(tmp_path / "events.ndjson"), "--offline")

    assert r.returncode == RC_UNVERIFIABLE
    assert "mise:" in r.stderr


def test_cli_missing_registry_snapshot_still_emitted(tmp_path):
    repo, _ = _mk_repo(tmp_path)

    r = _run(MISE, "--repo", str(repo),
             "--registry", str(tmp_path / "absent.json"),
             "--events", str(tmp_path / "events.ndjson"),
             "--offline", "--json")

    assert r.returncode == RC_PASS
    doc = json.loads(r.stdout)
    assert doc["pipelines"]["available"] is False


@pytest.mark.parametrize("repo_kind", ["plain_dir", "missing_dir"])
def test_cli_bad_repo_exits_unverifiable(tmp_path, repo_kind):
    if repo_kind == "plain_dir":
        repo = tmp_path / "plain"
        repo.mkdir()
    else:
        repo = tmp_path / "missing"

    r = _run(MISE, "--repo", str(repo),
             "--registry", str(tmp_path / "pipelines.json"),
             "--events", str(tmp_path / "events.ndjson"), "--offline")

    assert r.returncode == RC_UNVERIFIABLE
    assert "mise:" in r.stderr


@pytest.mark.parametrize("flag,value", [("--stale-hours", "0"),
                                        ("--recent", "0")])
def test_cli_non_positive_bounds_are_usage_errors(tmp_path, flag, value):
    repo, _ = _mk_repo(tmp_path)

    r = _run(MISE, "--repo", str(repo), flag, value, "--offline")

    assert r.returncode == RC_UNVERIFIABLE
    assert flag.lstrip("-") in r.stderr


def test_cli_reads_events_emitted_by_dev_events(tmp_path):
    repo, _ = _mk_repo(tmp_path)
    log_path = tmp_path / "events.ndjson"
    emitted = _run(DEV_EVENTS, "emit", "pipeline.merged", "--payload",
                   json.dumps({"pipeline": "P7"}), "--log", str(log_path))
    assert emitted.returncode == RC_PASS

    r = _run(MISE, "--repo", str(repo),
             "--registry", str(tmp_path / "absent.json"),
             "--events", str(log_path), "--offline", "--json")

    assert r.returncode == RC_PASS
    doc = json.loads(r.stdout)
    assert doc["recent_events"]["events"][0]["payload"] == {"pipeline": "P7"}
    assert doc["recent_history"]["by_type"] == {"pipeline.merged": 1}


def test_cli_env_switches_select_registry_and_events(tmp_path):
    repo, registry, log_path = _cli_fixture(tmp_path)

    r = _run(MISE, "--repo", str(repo), "--offline", "--json",
             env={REGISTRY_ENV: str(registry), LOG_ENV: str(log_path)})

    assert r.returncode == RC_PASS
    doc = json.loads(r.stdout)
    assert doc["pipelines"]["available"] is True
    assert doc["recent_events"]["events"][0]["type"] == "pipeline.merged"


def test_cli_flags_override_env_switches(tmp_path):
    repo, registry, log_path = _cli_fixture(tmp_path)

    r = _run(MISE, "--repo", str(repo), "--registry", str(registry),
             "--events", str(log_path), "--offline", "--json",
             env={REGISTRY_ENV: str(tmp_path / "wrong.json"),
                  LOG_ENV: str(tmp_path / "wrong.ndjson")})

    assert r.returncode == RC_PASS
    doc = json.loads(r.stdout)
    assert doc["pipelines"]["available"] is True
    assert doc["recent_events"]["events"]


def test_cli_help_lists_snapshot_options():
    r = _run(MISE, "--help")

    assert r.returncode == RC_PASS
    for needle in ("--json", "--registry", "--events", "--offline",
                   "--repo", "--stale-hours", "--recent"):
        assert needle in r.stdout
