#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev_events.py — the repo-external dev-events log (issue 1323).

Append-only ndjson at ~/.claude/kunglao-chains/events.ndjson (path
overridable via --log or KUNGLAO_DEV_EVENTS_LOG; process records stay
outside the repository, spec section 6). One row per event, schema
dev-event/1: {schema, ts, type, payload}. Events are context, not
commands: nothing in devkit executes a log row.

Retention: at most RETENTION_LINES (200) rows — emit appends and trims
the oldest rows in the same atomic replace. Reads are strict: a malformed
or unknown-schema row is unverifiable (exit 2), never silently skipped.

CLI:
  emit <type> [--payload JSON] [--log PATH]   append one event
  list [--limit N] [--json] [--log PATH]      list events (alias: read)

Exit codes mirror the devkit family: 0 pass / 1 REFUSE (invalid
type/payload/row) / 2 unverifiable (unreadable or malformed log, write
failure, usage error).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import runtime_switches  # noqa: E402

EVENT_SCHEMA = "dev-event/1"
RETENTION_LINES = 200
LOG_ENV = "KUNGLAO_DEV_EVENTS_LOG"

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2


class RecordRefusedError(RuntimeError):
    """The event input or row violates the record's contract."""


class UnverifiableError(RuntimeError):
    """The log could not be read or written (the check did not run)."""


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
class Event:
    """One dev-event row: ts + type + JSON-object payload."""

    ts: str
    type: str
    payload: dict
    schema: str = EVENT_SCHEMA

    def to_dict(self) -> dict:
        return {
            "schema": self.schema,
            "ts": self.ts,
            "type": self.type,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_dict(cls, raw: object, index: int = 1) -> "Event":
        if not isinstance(raw, dict):
            raise RecordRefusedError(f"event #{index} is not an object")
        schema = raw.get("schema")
        if schema != EVENT_SCHEMA:
            raise RecordRefusedError(
                f"event #{index}: schema {schema!r} — the reader requires "
                f"{EVENT_SCHEMA!r}")
        ts = raw.get("ts")
        if _parse_ts(ts) is None:
            raise RecordRefusedError(
                f"event #{index}: 'ts' must be a timezone-qualified ISO8601 "
                "timestamp")
        event_type = cls._validated_type(raw.get("type"), index)
        payload = raw.get("payload")
        if not isinstance(payload, dict):
            raise RecordRefusedError(
                f"event #{index}: 'payload' must be a JSON object")
        return cls(ts=ts, type=event_type, payload=payload)

    @staticmethod
    def _validated_type(value: object, index: int | None = None) -> str:
        where = f"event #{index}: " if index is not None else ""
        if (not isinstance(value, str) or not value.strip()
                or any(char.isspace() for char in value)):
            raise RecordRefusedError(
                f"{where}'type' must be a non-empty string without "
                "whitespace")
        return value


class DevEventsLog:
    """Reader/writer over the append-only repo-external events log."""

    def __init__(self, path: Path):
        self.path = Path(path).expanduser()

    @staticmethod
    def resolve_path(arg: str | None) -> Path:
        if arg:
            return Path(arg).expanduser()
        env = runtime_switches.get_str(LOG_ENV)
        if env:
            return Path(env).expanduser()
        return Path.home() / ".claude" / "kunglao-chains" / "events.ndjson"

    def read(self) -> tuple[Event, ...]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ()
        except (OSError, UnicodeDecodeError) as exc:
            raise UnverifiableError(
                f"dev-events log unreadable: {self.path}: {exc}") from exc
        return tuple(self._parse_lines(text))

    def _parse_lines(self, text: str) -> list[Event]:
        events: list[Event] = []
        for index, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise UnverifiableError(
                    f"{self.path}:{index} is not valid JSON: {exc}") from exc
            try:
                events.append(Event.from_dict(raw, index))
            except RecordRefusedError as exc:
                raise UnverifiableError(f"{self.path}: {exc}") from exc
        return events

    def last(self, count: int) -> tuple[Event, ...]:
        events = self.read()
        if count <= 0:
            return ()
        return events[-count:]

    def emit(self, event_type: str, payload: dict | None = None, *,
             ts: str | None = None) -> Event:
        event_type = Event._validated_type(event_type)
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise RecordRefusedError("'payload' must be a JSON object")
        try:
            json.dumps(payload, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise RecordRefusedError(
                f"'payload' is not JSON-serializable: {exc}") from exc
        if ts is None:
            ts = _now_iso()
        elif _parse_ts(ts) is None:
            raise RecordRefusedError(
                "'ts' must be a timezone-qualified ISO8601 timestamp")
        event = Event(ts=ts, type=event_type, payload=dict(payload))
        events = [*self.read(), event]
        self._write(events[-RETENTION_LINES:])
        return event

    def _write(self, events: list[Event]) -> None:
        text = "".join(
            json.dumps(event.to_dict(), sort_keys=True, ensure_ascii=False)
            + "\n" for event in events)
        tmp_name: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=str(self.path.parent),
                    prefix=self.path.name + ".", suffix=".tmp",
                    delete=False) as handle:
                tmp_name = handle.name
                handle.write(text)
            os.replace(tmp_name, self.path)
        except OSError as exc:
            self._discard_temp(tmp_name)
            raise UnverifiableError(
                f"dev-events log write failed: {self.path}: {exc}") from exc

    @staticmethod
    def _discard_temp(tmp_name: str | None) -> None:
        if tmp_name is None:
            return
        try:
            Path(tmp_name).unlink(missing_ok=True)
        except OSError as exc:
            print(f"dev_events: could not remove temp file {tmp_name}: {exc}",
                  file=sys.stderr)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {text!r}")
    return value


class DevEventsCli:
    """argparse front end for the dev-events log."""

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="dev_events.py",
            description=(
                "Repo-external dev-events log (issue 1323): append-only "
                "ndjson at ~/.claude/kunglao-chains/events.ndjson "
                f"(env {LOG_ENV} overrides). Exit: 0 pass / 1 REFUSE / "
                "2 unverifiable."))
        shared = argparse.ArgumentParser(add_help=False)
        shared.add_argument("--log", default=argparse.SUPPRESS,
                            help="events log path override")
        sub = parser.add_subparsers(dest="action", required=True)
        emit = sub.add_parser("emit", parents=[shared],
                              help="append one event")
        emit.add_argument("type")
        emit.add_argument("--payload", default=None,
                          help="JSON object payload (default {})")
        listing = sub.add_parser("list", aliases=["read"], parents=[shared],
                                 help="list events, oldest first")
        listing.add_argument("--limit", type=_positive_int, default=None,
                             help="show only the last N events")
        listing.add_argument("--json", action="store_true", dest="as_json",
                             help="machine-readable JSON array output")
        parser.add_argument("--log", default=None,
                            help="events log path override")
        return parser

    def run(self, argv: list[str] | None = None) -> int:
        args = self.build_parser().parse_args(argv)
        action = "list" if args.action == "read" else args.action
        handler = getattr(self, "_cmd_" + action)
        try:
            return handler(args)
        except UnverifiableError as exc:
            print(f"dev_events: {exc}", file=sys.stderr)
            return RC_UNVERIFIABLE
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            return RC_REFUSE

    @staticmethod
    def _parse_payload(text: str | None) -> dict:
        if text is None:
            return {}
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise RecordRefusedError(
                f"--payload is not valid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise RecordRefusedError("--payload must be a JSON object")
        return value

    def _cmd_emit(self, args: argparse.Namespace) -> int:
        log = DevEventsLog(DevEventsLog.resolve_path(args.log))
        payload = self._parse_payload(args.payload)
        event = log.emit(args.type, payload)
        print(f"EMITTED {event.type} at {event.ts}")
        return RC_PASS

    def _cmd_list(self, args: argparse.Namespace) -> int:
        log = DevEventsLog(DevEventsLog.resolve_path(args.log))
        events = log.read()
        if args.limit is not None:
            events = events[-args.limit:]
        if args.as_json:
            print(json.dumps([event.to_dict() for event in events],
                             sort_keys=True, indent=2))
            return RC_PASS
        if not events:
            print("no events recorded")
            return RC_PASS
        for event in events:
            print(f"{event.ts}  {event.type}  "
                  f"{json.dumps(event.payload, sort_keys=True)}")
        return RC_PASS


def main(argv: list[str] | None = None) -> int:
    return DevEventsCli().run(argv)


if __name__ == "__main__":
    sys.exit(main())
