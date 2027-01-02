#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_devkit_dev_events_1323.py — devkit/dev_events.py contract.

Pins the repo-external dev-events log (issue 1323): append-only ndjson at
~/.claude/kunglao-chains/events.ndjson (path overridable via --log or the
KUNGLAO_DEV_EVENTS_LOG switch), schema dev-event/1 rows {schema, ts, type,
payload}, emit/list/read CLI, retention cap trimming the oldest rows on
emit, and fail-loud boundaries (invalid type/payload refused, malformed
log unverifiable). Events are context, not commands.

The CLI is the public API (subprocess + exit codes 0 pass / 1 REFUSE /
2 unverifiable); bulk retention and parser edges run the module API.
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
DEV_EVENTS = REPO_ROOT / "devkit" / "dev_events.py"
LOG_ENV = "KUNGLAO_DEV_EVENTS_LOG"

sys.path.insert(0, str(REPO_ROOT / "devkit"))
import dev_events  # noqa: E402

import runtime_switches as rs  # noqa: E402  # pytest.ini pythonpath = scripts

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2


def _run(*argv: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        [sys.executable, str(DEV_EVENTS), *argv],
        capture_output=True, text=True, timeout=60, cwd=REPO_ROOT,
        errors="replace", env=full_env)


def _emit(log: Path, event_type: str = "probe.event",
          payload: dict | None = None) -> subprocess.CompletedProcess:
    argv = ["emit", event_type, "--log", str(log)]
    if payload is not None:
        argv += ["--payload", json.dumps(payload)]
    return _run(*argv)


def _rows(log: Path) -> list[dict]:
    return [json.loads(line) for line in
            log.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------- emit: row shape, append order, payloads ----------

def test_emit_creates_schema_row(tmp_path):
    log = tmp_path / "events.ndjson"

    r = _emit(log, "pipeline.merged", {"pipeline": "P1", "issue": 1323})

    assert r.returncode == RC_PASS
    assert "EMITTED pipeline.merged" in r.stdout
    (row,) = _rows(log)
    assert row["schema"] == "dev-event/1"
    assert row["type"] == "pipeline.merged"
    assert row["payload"] == {"pipeline": "P1", "issue": 1323}
    parsed = datetime.fromisoformat(row["ts"].replace("Z", "+00:00"))
    assert parsed.tzinfo is not None
    assert row["ts"].endswith("Z")


def test_emit_without_payload_records_empty_object(tmp_path):
    log = tmp_path / "events.ndjson"

    r = _emit(log)

    assert r.returncode == RC_PASS
    (row,) = _rows(log)
    assert row["type"] == "probe.event"
    assert row["payload"] == {}


def test_emit_appends_in_order_and_list_returns_them(tmp_path):
    log = tmp_path / "events.ndjson"
    assert _emit(log, "pipeline.started", {"id": "P1"}).returncode == RC_PASS
    assert _emit(log, "ci.red", {"id": "P1"}).returncode == RC_PASS

    r = _run("list", "--log", str(log), "--json")

    assert r.returncode == RC_PASS
    rows = json.loads(r.stdout)
    assert [row["type"] for row in rows] == ["pipeline.started", "ci.red"]
    assert rows[0]["payload"] == {"id": "P1"}


def test_list_human_prints_type_and_payload(tmp_path):
    log = tmp_path / "events.ndjson"
    assert _emit(log, "ci.red", {"pipeline": "P9"}).returncode == RC_PASS

    r = _run("list", "--log", str(log))

    assert r.returncode == RC_PASS
    assert "ci.red" in r.stdout
    assert "P9" in r.stdout


def test_list_limit_returns_the_last_n(tmp_path):
    log = tmp_path / "events.ndjson"
    for i in range(3):
        assert _emit(log, f"probe.{i}", {"n": i}).returncode == RC_PASS

    r = _run("list", "--log", str(log), "--limit", "2", "--json")

    assert r.returncode == RC_PASS
    rows = json.loads(r.stdout)
    assert [row["payload"]["n"] for row in rows] == [1, 2]


def test_read_is_an_alias_for_list(tmp_path):
    log = tmp_path / "events.ndjson"
    assert _emit(log, "probe.event").returncode == RC_PASS

    r = _run("read", "--log", str(log), "--json")

    assert r.returncode == RC_PASS
    assert [row["type"] for row in json.loads(r.stdout)] == ["probe.event"]


def test_list_missing_log_is_empty(tmp_path):
    log = tmp_path / "absent" / "events.ndjson"

    r = _run("list", "--log", str(log), "--json")

    assert r.returncode == RC_PASS
    assert json.loads(r.stdout) == []


def test_emit_creates_missing_parent_directories(tmp_path):
    log = tmp_path / "nested" / "home" / "events.ndjson"

    r = _emit(log, "probe.event")

    assert r.returncode == RC_PASS
    assert log.is_file()


def test_list_limit_zero_is_a_usage_error(tmp_path):
    r = _run("list", "--log", str(tmp_path / "events.ndjson"), "--limit", "0")

    assert r.returncode == RC_UNVERIFIABLE
    assert "limit" in r.stderr.lower()


# ---------- retention cap ----------

def test_retention_cap_keeps_the_last_200_rows(tmp_path):
    log_path = tmp_path / "events.ndjson"
    log = dev_events.DevEventsLog(log_path)
    assert dev_events.RETENTION_LINES == 200

    for i in range(205):
        log.emit("probe.event", {"n": i}, ts="2027-01-01T00:00:00Z")

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 200
    events = log.read()
    assert len(events) == 200
    assert events[0].payload == {"n": 5}
    assert events[-1].payload == {"n": 204}
    assert [e.payload["n"] for e in log.last(3)] == [202, 203, 204]


# ---------- path resolution ----------

def test_default_log_path_lives_outside_the_repo(tmp_path, monkeypatch):
    monkeypatch.delenv(LOG_ENV, raising=False)

    default = dev_events.DevEventsLog.resolve_path(None)

    assert default == Path.home() / ".claude" / "kunglao-chains" / "events.ndjson"
    assert not str(default).startswith(str(REPO_ROOT))
    explicit = tmp_path / "explicit.ndjson"
    assert dev_events.DevEventsLog.resolve_path(str(explicit)) == explicit
    monkeypatch.setenv(LOG_ENV, str(tmp_path / "env.ndjson"))
    assert dev_events.DevEventsLog.resolve_path(None) == tmp_path / "env.ndjson"


def test_env_override_path_is_used_by_cli(tmp_path):
    log = tmp_path / "env-events.ndjson"

    r = _emit_env(log, {"n": 1})

    assert r.returncode == RC_PASS
    assert _rows(log)[0]["payload"] == {"n": 1}
    listed = _run("list", "--json", env={LOG_ENV: str(log)})
    assert [row["payload"]["n"] for row in json.loads(listed.stdout)] == [1]


def _emit_env(log: Path, payload: dict) -> subprocess.CompletedProcess:
    return _run("emit", "probe.event", "--payload", json.dumps(payload),
                env={LOG_ENV: str(log)})


def test_log_flag_overrides_env(tmp_path):
    env_log = tmp_path / "env.ndjson"
    flag_log = tmp_path / "flag.ndjson"

    r = _emit(flag_log, "probe.event", {"via": "flag"})
    assert r.returncode == RC_PASS
    r = _run("emit", "probe.event", "--log", str(flag_log),
             env={LOG_ENV: str(env_log)})
    assert r.returncode == RC_PASS
    assert not env_log.exists()
    assert len(_rows(flag_log)) == 2


# ---------- refused inputs ----------

def test_emit_refuses_invalid_payload_json(tmp_path):
    log = tmp_path / "events.ndjson"

    r = _run("emit", "probe.event", "--payload", "{not json",
             "--log", str(log))

    assert r.returncode == RC_REFUSE
    assert "payload" in r.stdout
    assert not log.exists()


def test_emit_refuses_non_object_payload(tmp_path):
    log = tmp_path / "events.ndjson"

    r = _run("emit", "probe.event", "--payload", "[1, 2]", "--log", str(log))

    assert r.returncode == RC_REFUSE
    assert "payload" in r.stdout


@pytest.mark.parametrize("event_type", ["", "has space", "tab\there"])
def test_emit_refuses_invalid_type(event_type, tmp_path):
    log = tmp_path / "events.ndjson"

    r = _emit(log, event_type)

    assert r.returncode == RC_REFUSE
    assert "type" in r.stdout


def test_emit_rejects_naive_timestamp_through_api(tmp_path):
    log = dev_events.DevEventsLog(tmp_path / "events.ndjson")

    with pytest.raises(dev_events.RecordRefusedError):
        log.emit("probe.event", {}, ts="2027-01-01T00:00:00")
    with pytest.raises(dev_events.RecordRefusedError):
        log.emit("probe.event", {}, ts="garbage")
    with pytest.raises(dev_events.RecordRefusedError):
        log.emit("probe.event", {"bad": object()})


def test_emit_refuses_non_object_payload_through_api(tmp_path):
    log = dev_events.DevEventsLog(tmp_path / "events.ndjson")

    with pytest.raises(dev_events.RecordRefusedError):
        log.emit("probe.event", ["not", "an", "object"])  # type: ignore[arg-type]


# ---------- unverifiable log boundaries ----------

def test_malformed_json_line_exits_unverifiable(tmp_path):
    log = tmp_path / "events.ndjson"
    log.write_text("not-json\n", encoding="utf-8")

    r = _run("list", "--log", str(log), "--json")

    assert r.returncode == RC_UNVERIFIABLE
    assert "dev_events" in r.stderr


@pytest.mark.parametrize("row", [
    {"schema": "dev-event/9", "ts": "2027-01-01T00:00:00Z",
     "type": "x", "payload": {}},
    {"schema": "dev-event/1", "ts": "2027-01-01T00:00:00",
     "type": "x", "payload": {}},
    {"schema": "dev-event/1", "ts": "2027-01-01T00:00:00Z",
     "type": "", "payload": {}},
    {"schema": "dev-event/1", "ts": "2027-01-01T00:00:00Z",
     "type": "x", "payload": "not-an-object"},
    {"schema": "dev-event/1", "ts": "2027-01-01T00:00:00Z",
     "type": "x"},
])
def test_invalid_log_row_exits_unverifiable(row, tmp_path):
    log = tmp_path / "events.ndjson"
    log.write_text(json.dumps(row) + "\n", encoding="utf-8")

    r = _run("list", "--log", str(log), "--json")

    assert r.returncode == RC_UNVERIFIABLE


def test_emit_on_malformed_log_exits_unverifiable(tmp_path):
    log = tmp_path / "events.ndjson"
    log.write_text("not-json\n", encoding="utf-8")

    r = _emit(log, "probe.event")

    assert r.returncode == RC_UNVERIFIABLE


def test_emit_unwritable_target_exits_unverifiable(tmp_path):
    log = tmp_path / "events.ndjson"
    log.mkdir()

    r = _emit(log, "probe.event")

    assert r.returncode == RC_UNVERIFIABLE
    assert [p.name for p in tmp_path.iterdir()] == ["events.ndjson"]


def test_emit_leaves_no_temp_files(tmp_path):
    log = tmp_path / "events.ndjson"

    assert _emit(log, "probe.event").returncode == RC_PASS

    assert [p.name for p in tmp_path.iterdir()] == ["events.ndjson"]


def test_non_utf8_log_exits_unverifiable(tmp_path):
    log = tmp_path / "events.ndjson"
    log.write_bytes(b"\xff\xfe\x00not-utf8")

    r = _run("list", "--log", str(log), "--json")

    assert r.returncode == RC_UNVERIFIABLE


# ---------- Event parser through the module API ----------

def test_event_roundtrip_and_field_validation():
    good = {"schema": "dev-event/1", "ts": "2027-01-01T00:00:00Z",
            "type": "ci.red", "payload": {"x": 1}}
    event = dev_events.Event.from_dict(good)
    assert event.to_dict() == good
    for bad in (None, [], "str", {},
                {**good, "schema": "dev-event/9"},
                {**good, "schema": None},
                {**good, "ts": "2027-01-01T00:00:00"},
                {**good, "type": "has space"},
                {**good, "payload": [1, 2]}):
        with pytest.raises(dev_events.RecordRefusedError):
            dev_events.Event.from_dict(bad)


def test_last_zero_and_missing_file(tmp_path):
    log = dev_events.DevEventsLog(tmp_path / "missing.ndjson")
    assert log.read() == ()
    assert log.last(5) == ()
    log.emit("probe.event", {"n": 1}, ts="2027-01-01T00:00:00Z")
    assert log.last(0) == ()
    assert len(log.last(5)) == 1


# ---------- env switch registration ----------

def test_env_switch_declared_and_documented():
    spec = rs.spec(LOG_ENV)
    assert spec.type == "str" and spec.direction == "ops"
    assert spec.owner == "devkit/dev_events.py"
    assert (REPO_ROOT / spec.owner).is_file()
    assert spec.doc.strip()
    doc = (REPO_ROOT / "docs" / "env-switches.md").read_text(encoding="utf-8")
    assert f"`{LOG_ENV}`" in doc


def test_help_lists_commands():
    r = _run("--help")

    assert r.returncode == RC_PASS
    for command in ("emit", "list", "read"):
        assert command in r.stdout
