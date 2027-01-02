#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_pipeline_scheduler_1322.py — devkit/pipeline_scheduler.py contract.

Pins the task-pipeline layer (issue 1322): the repo-external pipeline
registry (schema dev-pipelines/1), slot cap, dependency readiness
(stacked pipelines satisfied by the parent branch head, not by merge),
duplicate worktree/branch refusal, stale-row reporting, and the
clean-environment rules (base ancestry vs origin tip, clean worktree,
stale 0-byte index.lock).

The tool is invoked as a subprocess: the CLI is the public API, asserted
via observable exit codes + output (unit_test_spec section 5 — no internals).

Exit codes: 0 clean / 1 REFUSE (invalid record) / 2 unverifiable /
3 STAGNANT.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEDULER = REPO_ROOT / "devkit" / "pipeline_scheduler.py"
REGISTRY_ENV = "KUNGLAO_PIPELINES_REGISTRY"

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2
RC_STAGNANT = 3

SAMPLE_SHA = "a" * 40
_UNSET = object()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ago_iso(hours: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


def _run(*argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(SCHEDULER), *argv],
        capture_output=True, text=True, timeout=120, cwd=REPO_ROOT,
        errors="replace", env=full_env)


def _git(repo: Path, *args: str) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args],
                       capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _commit_in(tree: Path, name: str, text: str = "change") -> str:
    (tree / name).write_text(text, encoding="utf-8")
    _git(tree, "add", name)
    _git(tree, "commit", "-qm", f"add {name}")
    return _git(tree, "rev-parse", "HEAD")


def _mk_repo(tmp: Path) -> tuple[Path, str]:
    """Minimal git repo whose refs/remotes/origin/dev resolves (no network)."""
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


def _new_branch_commit(repo: Path, branch: str, name: str) -> str:
    """A commit on a fresh branch (not an ancestor of origin/dev tip)."""
    current = _git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    _git(repo, "checkout", "-q", "-b", branch)
    sha = _commit_in(repo, name)
    _git(repo, "checkout", "-q", current)
    return sha


def _pipeline(pid: str, *, base: str = SAMPLE_SHA,
              branch: str | None = None, worktree: str | None = None,
              depends_on: list[str] | None = None, status: str = "queued",
              stage: str | None = None, agent: str | None = None,
              updated_at: object = _UNSET, issue: int = 1322) -> dict:
    return {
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


def _write_registry(tmp: Path, pipelines: list[dict], *, slots: int = 3,
                    schema: str = "dev-pipelines/1") -> Path:
    path = tmp / "pipelines.json"
    doc = {"schema": schema, "slots": slots, "pipelines": pipelines}
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _row(path: Path, pid: str) -> dict:
    doc = _read(path)
    return next(p for p in doc["pipelines"] if p["id"] == pid)


def _add(registry: Path, *argv: str) -> subprocess.CompletedProcess:
    return _run("--registry", str(registry), "add", *argv)


def _base_add_args(pid: str, tmp: Path) -> list[str]:
    return ["--id", pid, "--issue", "1322",
            "--branch", f"feat/{pid.lower()}",
            "--worktree", str(tmp / f"wt-{pid.lower()}"),
            "--base", SAMPLE_SHA]


# ---------- registry shape: dev-pipelines/1 ----------

@pytest.mark.parametrize("schema", [None, "dev-pipelines/9"])
def test_missing_or_unknown_schema_refuses(schema, tmp_path):
    doc = {"slots": 3, "pipelines": [_pipeline("P1")]}
    if schema is not None:
        doc["schema"] = schema
    path = tmp_path / "pipelines.json"
    path.write_text(json.dumps(doc), encoding="utf-8")

    r = _run("--registry", str(path), "check")

    assert r.returncode == RC_REFUSE
    assert "schema" in r.stdout


@pytest.mark.parametrize("slots", [None, 0, -1, "3"])
def test_missing_or_invalid_slots_refuses(slots, tmp_path):
    doc = {"schema": "dev-pipelines/1", "pipelines": []}
    if slots is not None:
        doc["slots"] = slots
    path = tmp_path / "pipelines.json"
    path.write_text(json.dumps(doc), encoding="utf-8")

    r = _run("--registry", str(path), "check")

    assert r.returncode == RC_REFUSE
    assert "slots" in r.stdout


def test_missing_registry_exits_unverifiable(tmp_path):
    r = _run("--registry", str(tmp_path / "nope.json"), "check")

    assert r.returncode == RC_UNVERIFIABLE


def test_non_json_registry_exits_unverifiable(tmp_path):
    path = tmp_path / "pipelines.json"
    path.write_text("{not json", encoding="utf-8")

    r = _run("--registry", str(path), "check")

    assert r.returncode == RC_UNVERIFIABLE


def test_non_utf8_registry_exits_unverifiable(tmp_path):
    path = tmp_path / "pipelines.json"
    path.write_bytes(b"\xff\xfe\x00not-utf8")

    r = _run("--registry", str(path), "check")

    assert r.returncode == RC_UNVERIFIABLE


def test_add_creates_registry_with_dev_pipelines_schema(tmp_path):
    registry = tmp_path / "pipelines.json"
    worktree = str(tmp_path / "wt-p1322")

    r = _add(registry, "--id", "P1322", "--issue", "1322",
             "--branch", "feat/p1322", "--worktree", worktree,
             "--base", SAMPLE_SHA)

    assert r.returncode == RC_PASS
    assert "ADDED P1322" in r.stdout
    doc = _read(registry)
    assert doc["schema"] == "dev-pipelines/1"
    assert doc["slots"] == 3
    (row,) = doc["pipelines"]
    assert row["id"] == "P1322"
    assert row["issue"] == 1322
    assert row["branch"] == "feat/p1322"
    assert row["worktree"] == worktree
    assert row["base"] == SAMPLE_SHA
    assert row["depends_on"] == []
    assert row["status"] == "queued"
    assert row["stage"] is None
    assert row["agent"] is None
    assert row["updated_at"].endswith("Z")


def test_add_with_depends_on_records_parent(tmp_path):
    registry = tmp_path / "pipelines.json"
    assert _add(registry, *_base_add_args("P1", tmp_path)).returncode == RC_PASS

    r = _add(registry, *_base_add_args("P2", tmp_path), "--depends-on", "P1")

    assert r.returncode == RC_PASS
    assert _row(registry, "P2")["depends_on"] == ["P1"]


def test_add_duplicate_id_refuses(tmp_path):
    registry = tmp_path / "pipelines.json"
    assert _add(registry, *_base_add_args("P1", tmp_path)).returncode == RC_PASS

    r = _add(registry, *_base_add_args("P1", tmp_path))

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout


def test_add_duplicate_live_branch_refuses(tmp_path):
    registry = tmp_path / "pipelines.json"
    assert _add(registry, *_base_add_args("P1", tmp_path)).returncode == RC_PASS

    r = _add(registry, "--id", "P2", "--issue", "2", "--branch", "feat/p1",
             "--worktree", str(tmp_path / "wt-p2"), "--base", SAMPLE_SHA)

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout and "branch" in r.stdout


def test_add_duplicate_live_worktree_refuses(tmp_path):
    registry = tmp_path / "pipelines.json"
    assert _add(registry, *_base_add_args("P1", tmp_path)).returncode == RC_PASS

    r = _add(registry, "--id", "P2", "--issue", "2", "--branch", "feat/p2",
             "--worktree", str(tmp_path / "wt-p1"), "--base", SAMPLE_SHA)

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout and "worktree" in r.stdout


def test_add_allows_branch_of_terminal_pipeline(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/shared", worktree=str(tmp_path / "w1"),
                  status="merged"),
    ])

    r = _add(registry, "--id", "P2", "--issue", "2", "--branch", "feat/shared",
             "--worktree", str(tmp_path / "w2"), "--base", SAMPLE_SHA)

    assert r.returncode == RC_PASS
    assert len(_read(registry)["pipelines"]) == 2


def test_add_refuses_unknown_dependency(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _add(registry, *_base_add_args("P1", tmp_path),
             "--depends-on", "P9")

    assert r.returncode == RC_REFUSE
    assert "depends_on" in r.stdout


def test_add_refuses_bad_base_sha(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _add(registry, "--id", "P1", "--issue", "1", "--branch", "feat/p1",
             "--worktree", str(tmp_path / "wt-p1"), "--base", "not-a-sha")

    assert r.returncode == RC_REFUSE
    assert "base" in r.stdout


def test_add_refuses_relative_worktree(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _add(registry, "--id", "P1", "--issue", "1", "--branch", "feat/p1",
             "--worktree", "relative/wt", "--base", SAMPLE_SHA)

    assert r.returncode == RC_REFUSE
    assert "worktree" in r.stdout


def test_add_refuses_conflicting_slots(tmp_path):
    registry = _write_registry(tmp_path, [], slots=3)

    r = _add(registry, *_base_add_args("P1", tmp_path), "--slots", "5")

    assert r.returncode == RC_REFUSE
    assert "slots" in r.stdout


def test_list_shows_registered_pipelines(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="t5-p1", stage="s1",
                  branch="feat/p1", worktree=str(tmp_path / "w1")),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "w2")),
    ])

    r = _run("--registry", str(registry), "list")

    assert r.returncode == RC_PASS
    assert "P1" in r.stdout and "active" in r.stdout
    assert "P2" in r.stdout and "queued" in r.stdout
    assert "feat/p1" in r.stdout


# ---------- slot cap ----------

def test_slots_reports_three_of_three_active(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(tmp_path / "w1")),
        _pipeline("P2", status="active", agent="a2", branch="feat/p2",
                  worktree=str(tmp_path / "w2")),
        _pipeline("P3", status="active", agent="a3", branch="feat/p3",
                  worktree=str(tmp_path / "w3")),
    ], slots=3)

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_PASS
    assert "SLOTS 3/3 active" in r.stdout
    assert "at cap" in r.stdout


def test_slots_reports_active_count_with_free_slots(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(tmp_path / "w1")),
        _pipeline("P2", status="active", agent="a2", branch="feat/p2",
                  worktree=str(tmp_path / "w2")),
        _pipeline("P3", branch="feat/p3", worktree=str(tmp_path / "w3")),
    ], slots=3)

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_PASS
    assert "SLOTS 2/3 active" in r.stdout
    assert "1 free" in r.stdout


def test_slots_over_cap_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline(f"P{i}", status="active", agent=f"a{i}",
                  branch=f"feat/p{i}", worktree=str(tmp_path / f"w{i}"))
        for i in range(4)
    ], slots=3)

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_REFUSE
    assert "cap" in r.stdout.lower()


def test_slots_refuses_duplicate_live_branch(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/shared",
                  worktree=str(tmp_path / "w1")),
        _pipeline("P2", branch="feat/shared", worktree=str(tmp_path / "w2")),
    ])

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout


def test_check_over_cap_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline(f"P{i}", status="active", agent=f"a{i}",
                  branch=f"feat/p{i}", worktree=str(tmp_path / f"w{i}"))
        for i in range(4)
    ], slots=3)

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "cap" in r.stdout.lower()


def test_set_status_refuses_activation_over_cap(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(tmp_path / "w1")),
        _pipeline("P2", status="active", agent="a2", branch="feat/p2",
                  worktree=str(tmp_path / "w2")),
        _pipeline("P3", status="active", agent="a3", branch="feat/p3",
                  worktree=str(tmp_path / "w3")),
        _pipeline("P4", branch="feat/p4", worktree=str(tmp_path / "w4")),
    ], slots=3)

    r = _run("--registry", str(registry), "set-status", "P4", "active",
             "--agent", "a4")

    assert r.returncode == RC_REFUSE
    assert "cap" in r.stdout.lower()
    assert _row(registry, "P4")["status"] == "queued"


def test_set_status_activates_within_cap(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "w1")),
    ])

    r = _run("--registry", str(registry), "set-status", "P1", "active",
             "--stage", "s1", "--agent", "t5-p1")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "active"
    assert row["stage"] == "s1"
    assert row["agent"] == "t5-p1"
    assert row["updated_at"].endswith("Z")


def test_set_status_active_requires_agent(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "w1")),
    ])

    r = _run("--registry", str(registry), "set-status", "P1", "active")

    assert r.returncode == RC_REFUSE
    assert "agent" in r.stdout
    assert _row(registry, "P1")["status"] == "queued"


def test_set_status_unknown_pipeline_refuses(tmp_path):
    registry = _write_registry(tmp_path, [_pipeline("P1")])

    r = _run("--registry", str(registry), "set-status", "P9", "active",
             "--agent", "a")

    assert r.returncode == RC_REFUSE
    assert "P9" in r.stdout


def test_set_status_unknown_status_refuses(tmp_path):
    registry = _write_registry(tmp_path, [_pipeline("P1")])

    r = _run("--registry", str(registry), "set-status", "P1", "done")

    assert r.returncode == RC_REFUSE
    assert "status" in r.stdout


def test_set_status_queued_clears_agent(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1",
                  branch="feat/p1", worktree=str(tmp_path / "w1")),
    ])

    r = _run("--registry", str(registry), "set-status", "P1", "queued")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "queued"
    assert row["agent"] is None


def test_set_status_blocked_without_agent_allowed(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "w1")),
    ])

    r = _run("--registry", str(registry), "set-status", "P1", "blocked")

    assert r.returncode == RC_PASS
    row = _row(registry, "P1")
    assert row["status"] == "blocked"
    assert row["agent"] is None


# ---------- dependency readiness ----------

def test_slots_marks_queued_without_deps_ready(tmp_path):
    registry = _write_registry(tmp_path, [_pipeline("P1")])

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_PASS
    assert "READY P1" in r.stdout


def test_slots_ready_when_parent_branch_head_exists(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    parent_wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(parent_wt), base=tip,
                  status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "READY P2" in r.stdout


def test_slots_waiting_when_parent_branch_head_missing(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "wt-p1"),
                  base=tip, status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "WAITING P2" in r.stdout
    assert "READY P2" not in r.stdout


def test_dependency_satisfied_by_parent_branch_even_when_parent_merged(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "wt-p1"),
                  base=tip, status="merged"),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "READY P2" in r.stdout


def test_merged_parent_without_branch_head_does_not_satisfy_dependency(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "wt-p1"),
                  base=tip, status="merged"),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "WAITING P2" in r.stdout


def test_dependency_ready_when_parent_branch_only_on_origin(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    _git(repo, "update-ref", "refs/remotes/origin/feat/p1", tip)
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "wt-p1"),
                  base=tip, status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  base=tip, depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "READY P2" in r.stdout


def test_slots_dep_readiness_without_repo_exits_unverifiable(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "wt-p1")),
        _pipeline("P2", branch="feat/p2", worktree=str(tmp_path / "wt-p2"),
                  depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "slots")

    assert r.returncode == RC_UNVERIFIABLE


# ---------- check: readiness report ----------

def test_check_reports_ready_for_queued_with_satisfied_deps(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt_p1 = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    wt_p2 = _mk_worktree(repo, tmp_path / "wt-p2", "feat/p2", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt_p1), base=tip,
                  status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(wt_p2), base=tip,
                  depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "READY" in r.stdout and "P2" in r.stdout


# ---------- contradictions ----------

def test_active_without_agent_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent=None),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "agent" in r.stdout


def test_queued_with_agent_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="queued", agent="t5-p1"),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "agent" in r.stdout


@pytest.mark.parametrize("status", ["working", "done", ""])
def test_unknown_status_refuses(status, tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status=status, agent=None),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "status" in r.stdout


def test_dependency_cycle_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", depends_on=["P2"]),
        _pipeline("P2", depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "cycle" in r.stdout.lower()


def test_self_dependency_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "depends_on" in r.stdout


def test_unknown_dependency_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", depends_on=["P9"]),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "depends_on" in r.stdout


def test_duplicate_worktree_among_live_refuses(tmp_path):
    shared = str(tmp_path / "w-shared")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=shared),
        _pipeline("P2", branch="feat/p2", worktree=shared),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout and "worktree" in r.stdout


def test_duplicate_branch_among_live_refuses(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/shared",
                  worktree=str(tmp_path / "w1")),
        _pipeline("P2", branch="feat/shared", worktree=str(tmp_path / "w2")),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "duplicate" in r.stdout and "branch" in r.stdout


def test_duplicate_branch_with_terminal_pipeline_allowed(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p2", "feat/shared")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/shared", worktree=str(tmp_path / "w1"),
                  base=tip, status="merged"),
        _pipeline("P2", branch="feat/shared", worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS


@pytest.mark.parametrize("updated_at", [None, "2026-01-01T00:00:00",
                                        "not-a-timestamp"])
def test_invalid_updated_at_refuses(updated_at, tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", updated_at=updated_at),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE
    assert "updated_at" in r.stdout


@pytest.mark.parametrize("field,value", [
    ("issue", "abc"), ("branch", ""), ("base", "xyz"), ("worktree", "rel/x"),
    ("depends_on", "P2"), ("id", ""),
])
def test_malformed_pipeline_field_refuses(field, value, tmp_path):
    row = _pipeline("P1")
    row[field] = value
    registry = _write_registry(tmp_path, [row])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_REFUSE


# ---------- stale rows ----------

def test_stale_active_row_reports_stagnant(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=tip, updated_at=_ago_iso(3)),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo),
             "--stale-hours", "1")

    assert r.returncode == RC_STAGNANT
    assert "STAGNANT" in r.stdout
    assert "P1" in r.stdout


def test_fresh_active_row_reads_clean(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=tip, updated_at=_now_iso()),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo),
             "--stale-hours", "12")

    assert r.returncode == RC_PASS


# ---------- cleanliness: base ancestry ----------

def test_base_behind_origin_dev_reports_distance(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    _commit_in(repo, "advance-1.txt")
    _commit_in(repo, "advance-2.txt")
    _git(repo, "update-ref", "refs/remotes/origin/dev", "HEAD")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "behind" in r.stdout
    assert "2" in r.stdout
    assert "origin/dev" in r.stdout


def test_base_at_origin_tip_reads_clean(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "0 commit" in r.stdout


def test_base_not_ancestor_of_origin_dev_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    side = _new_branch_commit(repo, "side", "side.txt")
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=side),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "ancestor" in r.stdout
    assert side in r.stdout


def test_base_unknown_commit_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base="b" * 40),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "base" in r.stdout


def test_stacked_base_ancestor_of_parent_head_reports_behind(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt_p1 = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    wt_p2 = _mk_worktree(repo, tmp_path / "wt-p2", "feat/p2", "feat/p1")
    _commit_in(wt_p1, "p1-continue.txt")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt_p1), base=tip,
                  status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(wt_p2), base=tip,
                  depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "behind" in r.stdout


def test_stacked_base_not_ancestor_of_parent_head_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    side = _new_branch_commit(repo, "side", "side.txt")
    wt_p1 = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    wt_p2 = _mk_worktree(repo, tmp_path / "wt-p2", "feat/p2", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt_p1), base=tip,
                  status="active", agent="t5-p1"),
        _pipeline("P2", branch="feat/p2", worktree=str(wt_p2), base=side,
                  depends_on=["P1"]),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "ancestor" in r.stdout


def test_origin_dev_missing_exits_unverifiable(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    _git(repo, "update-ref", "-d", "refs/remotes/origin/dev")
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1", branch="feat/p1",
                  worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_UNVERIFIABLE


def test_check_without_repo_exits_unverifiable_when_live(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1"),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_UNVERIFIABLE


def test_check_repo_not_git_exits_unverifiable(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1"),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(plain))

    assert r.returncode == RC_UNVERIFIABLE


def test_check_terminal_only_registry_needs_no_repo(tmp_path):
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="merged"),
        _pipeline("P2", status="abandoned"),
    ])

    r = _run("--registry", str(registry), "check")

    assert r.returncode == RC_PASS


# ---------- cleanliness: worktree and lock ----------

def test_worktree_missing_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(tmp_path / "missing"),
                  base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "worktree" in r.stdout


def test_queued_dirty_worktree_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    (wt / "uncommitted.txt").write_text("x", encoding="utf-8")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "clean" in r.stdout


def test_active_dirty_worktree_with_agent_allowed(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    (wt / "wip.txt").write_text("x", encoding="utf-8")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="t5-p1", branch="feat/p1",
                  worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_PASS
    assert "uncommitted" in r.stdout


def test_worktree_not_a_git_checkout_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    plain = tmp_path / "plain-dir"
    plain.mkdir()
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(plain), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "worktree" in r.stdout


def test_worktree_subdirectory_of_repo_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    sub = repo / "sub"
    sub.mkdir()
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(sub), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "worktree" in r.stdout


def test_missing_git_exits_unverifiable(tmp_path):
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    registry = _write_registry(tmp_path, [
        _pipeline("P1", status="active", agent="a1"),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(tmp_path),
             env={"PATH": str(empty_bin)})

    assert r.returncode == RC_UNVERIFIABLE


def test_non_positive_stale_hours_is_a_usage_error(tmp_path):
    registry = _write_registry(tmp_path, [])

    r = _run("--registry", str(registry), "check", "--stale-hours", "0")

    assert r.returncode == RC_UNVERIFIABLE
    assert "stale-hours" in r.stderr


@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof unavailable")
def test_stale_zero_byte_index_lock_refuses(tmp_path):
    repo, tip = _mk_repo(tmp_path)
    wt = _mk_worktree(repo, tmp_path / "wt-p1", "feat/p1")
    lock = Path(_git(wt, "rev-parse", "--git-path", "index.lock"))
    if not lock.is_absolute():
        lock = wt / lock
    lock.write_bytes(b"")
    registry = _write_registry(tmp_path, [
        _pipeline("P1", branch="feat/p1", worktree=str(wt), base=tip),
    ])

    r = _run("--registry", str(registry), "check", "--repo", str(repo))

    assert r.returncode == RC_REFUSE
    assert "index.lock" in r.stdout
    assert "stale" in r.stdout.lower()


# ---------- registry path override / CLI ----------

def test_registry_env_override(tmp_path):
    registry = tmp_path / "env-registry.json"

    r = _run("add", *_base_add_args("P1", tmp_path),
             env={REGISTRY_ENV: str(registry)})

    assert r.returncode == RC_PASS
    assert registry.exists()
    assert _row(registry, "P1")["status"] == "queued"


def test_registry_flag_accepted_after_subcommand(tmp_path):
    registry = tmp_path / "pipelines.json"

    r = _run("add", *_base_add_args("P1", tmp_path),
             "--registry", str(registry))

    assert r.returncode == RC_PASS
    assert _row(registry, "P1")["status"] == "queued"


def test_help_exits_zero():
    r = _run("--help")

    assert r.returncode == RC_PASS
    for command in ("add", "set-status", "list", "slots", "check"):
        assert command in r.stdout
