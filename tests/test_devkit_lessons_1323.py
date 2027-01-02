#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_lessons_1323.py — devkit/lessons.py contract.

Pins the repo-external lessons ledger (issue 1323): append-only ndjson at
~/.claude/kunglao-chains/lessons.ndjson (path overridable via --ledger or
the KUNGLAO_LESSONS_LEDGER switch), schema dev-lesson/1 rows {schema, ts,
pipeline, issue, kind, text, source}, the add / list CLI, schema-pinned
vocabularies (kind, source), the empty-text refusal (a closeout with no
lesson writes nothing), atomic append, and fail-loud boundaries.

The CLI is the public API (subprocess + exit codes 0 pass / 1 REFUSE /
2 unverifiable); parser edges run the module API against tmp ledgers —
the real ~/.claude ledger is never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
LESSONS = REPO_ROOT / "devkit" / "lessons.py"
LEDGER_ENV = "KUNGLAO_LESSONS_LEDGER"

sys.path.insert(0, str(REPO_ROOT / "devkit"))
import lessons  # noqa: E402

import runtime_switches as rs  # noqa: E402  # pytest.ini pythonpath = scripts

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2


def _run(*argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(LESSONS), *argv],
        capture_output=True, text=True, timeout=60, cwd=REPO_ROOT,
        errors="replace", env=full_env)


def _add(ledger: Path, **overrides: str) -> subprocess.CompletedProcess:
    fields = {
        "pipeline": "P1323",
        "issue": "1323",
        "kind": "process-gap",
        "source": "review",
        "text": "capture the lesson at closeout",
    }
    fields.update(overrides)
    argv = ["add", "--ledger", str(ledger)]
    for key, value in fields.items():
        argv += [f"--{key}", value]
    return _run(*argv)


def _rows(ledger: Path) -> list[dict]:
    return [json.loads(line) for line in
            ledger.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------- add: row shape, append order, text ----------

def test_add_creates_schema_row(tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger)

    assert r.returncode == RC_PASS
    assert "APPENDED" in r.stdout
    (row,) = _rows(ledger)
    assert row["schema"] == "dev-lesson/1"
    assert row["pipeline"] == "P1323"
    assert row["issue"] == 1323
    assert row["kind"] == "process-gap"
    assert row["source"] == "review"
    assert row["text"] == "capture the lesson at closeout"
    parsed = datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert row["ts"].endswith("Z")


@pytest.mark.parametrize("kind", lessons.KINDS)
def test_add_accepts_every_declared_kind(kind, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, kind=kind)

    assert r.returncode == RC_PASS
    assert _rows(ledger)[0]["kind"] == kind


@pytest.mark.parametrize("source", lessons.SOURCES)
def test_add_accepts_every_declared_source(source, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, source=source)

    assert r.returncode == RC_PASS
    assert _rows(ledger)[0]["source"] == source


def test_add_appends_in_order_and_list_returns_them(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    assert _add(ledger, text="first lesson").returncode == RC_PASS
    assert _add(ledger, text="second lesson", source="ci").returncode == RC_PASS

    r = _run("list", "--ledger", str(ledger), "--json")

    assert r.returncode == RC_PASS
    rows = json.loads(r.stdout)
    assert [row["text"] for row in rows] == ["first lesson", "second lesson"]
    assert [row["source"] for row in rows] == ["review", "ci"]


def test_list_human_prints_fields(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    assert _add(ledger, text="human view lesson").returncode == RC_PASS

    r = _run("list", "--ledger", str(ledger))

    assert r.returncode == RC_PASS
    for token in ("process-gap", "review", "P1323", "1323",
                  "human view lesson"):
        assert token in r.stdout


def test_list_limit_returns_the_last_n(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    for i in range(3):
        assert _add(ledger, text=f"lesson {i}").returncode == RC_PASS

    r = _run("list", "--ledger", str(ledger), "--limit", "2", "--json")

    assert r.returncode == RC_PASS
    rows = json.loads(r.stdout)
    assert [row["text"] for row in rows] == ["lesson 1", "lesson 2"]


def test_list_missing_ledger_is_empty(tmp_path):
    ledger = tmp_path / "absent" / "lessons.ndjson"

    r = _run("list", "--ledger", str(ledger), "--json")

    assert r.returncode == RC_PASS
    assert json.loads(r.stdout) == []


def test_add_creates_missing_parent_directories(tmp_path):
    ledger = tmp_path / "nested" / "home" / "lessons.ndjson"

    r = _add(ledger)

    assert r.returncode == RC_PASS
    assert ledger.is_file()


def test_list_limit_zero_is_a_usage_error(tmp_path):
    r = _run("list", "--ledger", str(tmp_path / "lessons.ndjson"),
             "--limit", "0")

    assert r.returncode == RC_UNVERIFIABLE
    assert "limit" in r.stderr.lower()


# ---------- path resolution ----------

def test_default_ledger_path_lives_outside_the_repo(tmp_path, monkeypatch):
    monkeypatch.delenv(LEDGER_ENV, raising=False)

    default = lessons.LessonsLog.resolve_path(None)

    assert default == (Path.home() / ".claude" / "kunglao-chains"
                       / "lessons.ndjson")
    assert not str(default).startswith(str(REPO_ROOT))
    explicit = tmp_path / "explicit.ndjson"
    assert lessons.LessonsLog.resolve_path(str(explicit)) == explicit
    monkeypatch.setenv(LEDGER_ENV, str(tmp_path / "env.ndjson"))
    assert lessons.LessonsLog.resolve_path(None) == tmp_path / "env.ndjson"


def test_env_override_path_is_used_by_cli(tmp_path):
    ledger = tmp_path / "env-lessons.ndjson"

    r = _add_env(ledger, "env lesson")

    assert r.returncode == RC_PASS
    assert _rows(ledger)[0]["text"] == "env lesson"
    listed = _run("list", "--json", env={LEDGER_ENV: str(ledger)})
    assert [row["text"] for row in json.loads(listed.stdout)] == ["env lesson"]


def _add_env(ledger: Path, text: str) -> subprocess.CompletedProcess:
    return _run("add", "--pipeline", "P1", "--issue", "1",
                "--kind", "idea", "--source", "manual", "--text", text,
                env={LEDGER_ENV: str(ledger)})


def test_ledger_flag_overrides_env(tmp_path):
    env_ledger = tmp_path / "env.ndjson"
    flag_ledger = tmp_path / "flag.ndjson"

    r = _add(flag_ledger, text="via flag")
    assert r.returncode == RC_PASS
    r = _run("add", "--pipeline", "P1", "--issue", "1", "--kind", "idea",
             "--source", "manual", "--text", "flag wins",
             "--ledger", str(flag_ledger),
             env={LEDGER_ENV: str(env_ledger)})
    assert r.returncode == RC_PASS
    assert not env_ledger.exists()
    assert len(_rows(flag_ledger)) == 2


# ---------- refused inputs ----------

def test_add_refuses_empty_text_and_writes_nothing(tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    for empty in ("", "   ", "\t"):
        r = _add(ledger, text=empty)
        assert r.returncode == RC_REFUSE
        assert "text" in r.stdout.lower()
        assert not ledger.exists()


def test_add_without_text_writes_nothing(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    assert _add(ledger, text="existing lesson").returncode == RC_PASS

    r = _run("add", "--pipeline", "P1323", "--issue", "1323",
             "--kind", "process-gap", "--source", "review",
             "--ledger", str(ledger))

    assert r.returncode == RC_REFUSE
    assert "text" in r.stdout.lower()
    assert len(_rows(ledger)) == 1


def test_add_refuses_newline_in_text(tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, text="line one\nline two")

    assert r.returncode == RC_REFUSE
    assert not ledger.exists()


@pytest.mark.parametrize("separator",
                         ["\u2028", "\u2029", "\x85", "\x0b", "\x0c",
                          "\r", "\x1c", "\x1d", "\x1e"])
def test_add_refuses_line_separator_chars_in_text(separator, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, text=f"first{separator}second")

    assert r.returncode == RC_REFUSE
    assert "text" in r.stdout.lower()
    assert not ledger.exists()


@pytest.mark.parametrize("kind", ["", "defect", "defect caught", "IDEA"])
def test_add_refuses_unknown_kind(kind, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, kind=kind)

    assert r.returncode == RC_REFUSE
    assert "kind" in r.stdout.lower()
    assert not ledger.exists()


@pytest.mark.parametrize("source", ["", "chat", "Review", "pr"])
def test_add_refuses_unknown_source(source, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, source=source)

    assert r.returncode == RC_REFUSE
    assert "source" in r.stdout.lower()
    assert not ledger.exists()


@pytest.mark.parametrize("issue", ["0", "-3"])
def test_add_refuses_nonpositive_issue(issue, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, issue=issue)

    assert r.returncode == RC_REFUSE
    assert "issue" in r.stdout.lower()
    assert not ledger.exists()


@pytest.mark.parametrize("pipeline", ["", "has space"])
def test_add_refuses_blank_or_spaced_pipeline(pipeline, tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    r = _add(ledger, pipeline=pipeline)

    assert r.returncode == RC_REFUSE
    assert "pipeline" in r.stdout.lower()
    assert not ledger.exists()


def test_add_rejects_bad_values_through_api(tmp_path):
    log = lessons.LessonsLog(tmp_path / "lessons.ndjson")

    base = dict(pipeline="P1", issue=1, kind="idea", source="manual",
                text="a lesson")
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "ts": "2027-01-01T00:00:00"})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "ts": "garbage"})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "issue": True})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "text": "   "})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "text": "a\u2028b"})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "kind": "nope"})
    with pytest.raises(lessons.RecordRefusedError):
        log.append(**{**base, "source": "nope"})
    assert not (tmp_path / "lessons.ndjson").exists()


# ---------- unverifiable ledger boundaries ----------

def test_malformed_json_line_exits_unverifiable(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.write_text("not-json\n", encoding="utf-8")

    r = _run("list", "--ledger", str(ledger), "--json")

    assert r.returncode == RC_UNVERIFIABLE
    assert "lessons" in r.stderr


@pytest.mark.parametrize("row", [
    {"schema": "dev-lesson/9", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "idea", "text": "x",
     "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00",
     "pipeline": "P1", "issue": 1, "kind": "idea", "text": "x",
     "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "bogus", "text": "x",
     "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "idea", "text": "x",
     "source": "bogus"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "idea", "text": " ",
     "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": "1", "kind": "idea", "text": "x",
     "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "idea", "source": "manual"},
    {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
     "pipeline": "P1", "issue": 1, "kind": "idea", "text": "x",
     "source": "manual", "extra": 1},
])
def test_invalid_ledger_row_exits_unverifiable(row, tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")

    r = _run("list", "--ledger", str(ledger), "--json")

    assert r.returncode == RC_UNVERIFIABLE


def test_add_on_malformed_ledger_exits_unverifiable(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.write_text("not-json\n", encoding="utf-8")

    r = _add(ledger)

    assert r.returncode == RC_UNVERIFIABLE
    assert ledger.read_text(encoding="utf-8") == "not-json\n"


def test_add_unwritable_target_exits_unverifiable(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.mkdir()

    r = _add(ledger)

    assert r.returncode == RC_UNVERIFIABLE
    assert [p.name for p in tmp_path.iterdir()] == ["lessons.ndjson"]


def test_add_leaves_no_temp_files(tmp_path):
    ledger = tmp_path / "lessons.ndjson"

    assert _add(ledger).returncode == RC_PASS

    assert [p.name for p in tmp_path.iterdir()] == ["lessons.ndjson"]


def test_non_utf8_ledger_exits_unverifiable(tmp_path):
    ledger = tmp_path / "lessons.ndjson"
    ledger.write_bytes(b"\xff\xfe\x00not-utf8")

    r = _run("list", "--ledger", str(ledger), "--json")

    assert r.returncode == RC_UNVERIFIABLE


# ---------- Lesson parser through the module API ----------

def test_lesson_roundtrip_and_field_validation():
    good = {"schema": "dev-lesson/1", "ts": "2027-01-01T00:00:00Z",
            "pipeline": "P1", "issue": 1323, "kind": "defect-caught",
            "text": "a real lesson", "source": "gate"}
    lesson = lessons.Lesson.from_dict(good)
    assert lesson.to_dict() == good
    for bad in (None, [], "str", {},
                {**good, "schema": "dev-lesson/9"},
                {**good, "schema": None},
                {**good, "ts": "2027-01-01T00:00:00"},
                {**good, "pipeline": ""},
                {**good, "pipeline": "has space"},
                {**good, "issue": 0},
                {**good, "issue": True},
                {**good, "kind": "bogus"},
                {**good, "text": ""},
                {**good, "source": "bogus"},
                {**good, "extra": True}):
        with pytest.raises(lessons.RecordRefusedError):
            lessons.Lesson.from_dict(bad)


def test_last_zero_and_missing_file(tmp_path):
    log = lessons.LessonsLog(tmp_path / "missing.ndjson")
    assert log.read() == ()
    assert log.last(5) == ()
    log.append(pipeline="P1", issue=1, kind="idea", source="manual",
               text="one", ts="2027-01-01T00:00:00Z")
    assert log.last(0) == ()
    assert len(log.last(5)) == 1


# ---------- env switch registration ----------

def test_env_switch_declared_and_documented():
    spec = rs.spec(LEDGER_ENV)
    assert spec.type == "str" and spec.direction == "ops"
    assert spec.owner == "devkit/lessons.py"
    assert (REPO_ROOT / spec.owner).is_file()
    assert spec.doc.strip()
    doc = (REPO_ROOT / "docs" / "env-switches.md").read_text(encoding="utf-8")
    assert f"`{LEDGER_ENV}`" in doc


def test_help_lists_commands():
    r = _run("--help")

    assert r.returncode == RC_PASS
    for command in ("add", "list"):
        assert command in r.stdout
