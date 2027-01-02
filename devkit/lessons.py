#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lessons.py — the repo-external lessons ledger (issue 1323).

Append-only ndjson at ~/.claude/kunglao-chains/lessons.ndjson (path
overridable via --ledger or KUNGLAO_LESSONS_LEDGER; process records stay
outside the repository, spec section 6). One row per lesson, schema
dev-lesson/1: {schema, ts, pipeline, issue, kind, text, source}. The
vocabularies are closed: kind in KINDS, source in SOURCES; text must be
non-empty (a closeout with no lesson writes nothing — an append with no
text writes no row). Writes are atomic (temp file in the target
directory + os.replace); the orchestrator is the single writer at
closeout (atomic replace prevents torn lines, not concurrent-writer
lost updates). Reads are strict: a malformed or unknown-row row is
unverifiable (exit 2), never silently skipped.

The orchestrator appends 1-3 lines at pipeline closeout — no extra
agent. The rare distill pass (devkit/lessons_distill.py) reads the
ledger, prunes stale entries, and clusters repeated classes.

CLI:
  add --pipeline P --issue N --kind K --source S --text T [--ts TS] [--ledger PATH]
  list [--limit N] [--json] [--ledger PATH]

Exit codes mirror the devkit family: 0 pass / 1 REFUSE (invalid
kind/source/text/row) / 2 unverifiable (unreadable or malformed
ledger, write failure, usage error).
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
from typing import Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import runtime_switches  # noqa: E402

LESSON_SCHEMA = "dev-lesson/1"
KINDS = ("defect-caught", "process-gap", "idea")
SOURCES = ("review", "gate", "ci", "stall", "manual")
LEDGER_ENV = "KUNGLAO_LESSONS_LEDGER"
REQUIRED_FIELDS = ("schema", "ts", "pipeline", "issue", "kind", "text",
                   "source")
#: line-boundary characters `str.splitlines()` treats as separators; text
#: is a single-line field, so any of these would corrupt the ndjson line
#: framing (U+2028/U+2029 are valid JSON string content but split lines)
LINE_BREAKS = ("\n", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e",
               "\x85", "\u2028", "\u2029")

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2


class RecordRefusedError(RuntimeError):
    """The lesson input or row violates the record's contract."""


class UnverifiableError(RuntimeError):
    """The ledger could not be read or written (the check did not run)."""


def parse_ts(value: object) -> datetime | None:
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


class AtomicWriter:
    """Atomic text replacement: temp file in the target's directory."""

    @staticmethod
    def write(path: Path, text: str) -> None:
        target = Path(path)
        tmp_name: str | None = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=str(target.parent),
                    prefix=target.name + ".", suffix=".tmp",
                    delete=False) as handle:
                tmp_name = handle.name
                handle.write(text)
            os.replace(tmp_name, target)
        except OSError as exc:
            AtomicWriter._discard(tmp_name)
            raise UnverifiableError(
                f"write failed: {target}: {exc}") from exc

    @staticmethod
    def _discard(tmp_name: str | None) -> None:
        if tmp_name is None:
            return
        try:
            Path(tmp_name).unlink(missing_ok=True)
        except OSError as exc:
            print(f"lessons: could not remove temp file {tmp_name}: {exc}",
                  file=sys.stderr)


def _validate_pipeline(value: object, where: str = "") -> str:
    if (not isinstance(value, str) or not value.strip()
            or any(char.isspace() for char in value)):
        raise RecordRefusedError(
            f"{where}'pipeline' must be a non-empty string without "
            "whitespace")
    return value


def _validate_issue(value: object, where: str = "") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise RecordRefusedError(
            f"{where}'issue' must be a positive integer")
    return value


def _validate_kind(value: object, where: str = "") -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise RecordRefusedError(
            f"{where}'kind' {value!r} — must be one of {', '.join(KINDS)}")
    return value


def _validate_source(value: object, where: str = "") -> str:
    if not isinstance(value, str) or value not in SOURCES:
        raise RecordRefusedError(
            f"{where}'source' {value!r} — must be one of "
            f"{', '.join(SOURCES)}")
    return value


def _validate_text(value: object, where: str = "") -> str:
    if not isinstance(value, str) or not value.strip():
        raise RecordRefusedError(
            f"{where}'text' must be a non-empty string")
    if any(sep in value for sep in LINE_BREAKS):
        raise RecordRefusedError(f"{where}'text' must be a single line")
    return value


@dataclass(frozen=True)
class Lesson:
    """One lesson row: ts + pipeline + issue + kind + text + source."""

    ts: str
    pipeline: str
    issue: int
    kind: str
    text: str
    source: str
    schema: str = LESSON_SCHEMA

    def to_dict(self) -> dict:
        return {
            "schema": self.schema,
            "ts": self.ts,
            "pipeline": self.pipeline,
            "issue": self.issue,
            "kind": self.kind,
            "text": self.text,
            "source": self.source,
        }

    @classmethod
    def build(cls, *, ts: str, pipeline: object, issue: object,
              kind: object, text: object, source: object) -> "Lesson":
        if parse_ts(ts) is None:
            raise RecordRefusedError(
                "'ts' must be a timezone-qualified ISO8601 timestamp")
        return cls(
            ts=ts,
            pipeline=_validate_pipeline(pipeline),
            issue=_validate_issue(issue),
            kind=_validate_kind(kind),
            text=_validate_text(text),
            source=_validate_source(source),
        )

    @classmethod
    def from_dict(cls, raw: object, index: int = 1) -> "Lesson":
        if not isinstance(raw, dict):
            raise RecordRefusedError(f"lesson #{index} is not an object")
        where = f"lesson #{index}: "
        missing = [field for field in REQUIRED_FIELDS if field not in raw]
        if missing:
            raise RecordRefusedError(
                f"{where}missing field(s): {', '.join(missing)}")
        extra = sorted(set(raw) - set(REQUIRED_FIELDS))
        if extra:
            raise RecordRefusedError(
                f"{where}unknown field(s): {', '.join(extra)}")
        schema = raw.get("schema")
        if schema != LESSON_SCHEMA:
            raise RecordRefusedError(
                f"{where}schema {schema!r} — the reader requires "
                f"{LESSON_SCHEMA!r}")
        ts = raw.get("ts")
        if parse_ts(ts) is None:
            raise RecordRefusedError(
                f"{where}'ts' must be a timezone-qualified ISO8601 "
                "timestamp")
        return cls(
            ts=ts,
            pipeline=_validate_pipeline(raw.get("pipeline"), where),
            issue=_validate_issue(raw.get("issue"), where),
            kind=_validate_kind(raw.get("kind"), where),
            text=_validate_text(raw.get("text"), where),
            source=_validate_source(raw.get("source"), where),
        )


class LessonsLog:
    """Reader/writer over the repo-external append-only lessons ledger."""

    def __init__(self, path: Path):
        self.path = Path(path).expanduser()

    @staticmethod
    def resolve_path(arg: str | None) -> Path:
        if arg:
            return Path(arg).expanduser()
        env = runtime_switches.get_str(LEDGER_ENV)
        if env:
            return Path(env).expanduser()
        return Path.home() / ".claude" / "kunglao-chains" / "lessons.ndjson"

    def read(self) -> tuple[Lesson, ...]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return ()
        except (OSError, UnicodeDecodeError) as exc:
            raise UnverifiableError(
                f"lessons ledger unreadable: {self.path}: {exc}") from exc
        return tuple(self._parse_lines(text))

    def _parse_lines(self, text: str) -> list[Lesson]:
        lessons: list[Lesson] = []
        for index, line in enumerate(text.split("\n"), start=1):
            if not line.strip():
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise UnverifiableError(
                    f"{self.path}:{index} is not valid JSON: {exc}") from exc
            try:
                lessons.append(Lesson.from_dict(raw, index))
            except RecordRefusedError as exc:
                raise UnverifiableError(f"{self.path}: {exc}") from exc
        return lessons

    def last(self, count: int) -> tuple[Lesson, ...]:
        lessons = self.read()
        if count <= 0:
            return ()
        return lessons[-count:]

    def append(self, *, pipeline: object, issue: object, kind: object,
               text: object, source: object, ts: str | None = None
               ) -> Lesson:
        if ts is None:
            ts = _now_iso()
        lesson = Lesson.build(ts=ts, pipeline=pipeline, issue=issue,
                              kind=kind, text=text, source=source)
        self.replace([*self.read(), lesson])
        return lesson

    def replace(self, lessons: Sequence[Lesson]) -> None:
        if not all(isinstance(lesson, Lesson) for lesson in lessons):
            raise RecordRefusedError(
                "replace requires Lesson rows")
        text = "".join(
            json.dumps(lesson.to_dict(), sort_keys=True, ensure_ascii=False)
            + "\n" for lesson in lessons)
        try:
            AtomicWriter.write(self.path, text)
        except UnverifiableError as exc:
            raise UnverifiableError(f"lessons ledger {exc}") from exc


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {text!r}")
    return value


class LessonsCli:
    """argparse front end for the lessons ledger."""

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="lessons.py",
            description=(
                "Repo-external lessons ledger (issue 1323): append-only "
                "ndjson at ~/.claude/kunglao-chains/lessons.ndjson "
                f"(env {LEDGER_ENV} overrides). Exit: 0 pass / 1 REFUSE / "
                "2 unverifiable."))
        shared = argparse.ArgumentParser(add_help=False)
        shared.add_argument("--ledger", default=argparse.SUPPRESS,
                            help="lessons ledger path override")
        sub = parser.add_subparsers(dest="action", required=True)
        add = sub.add_parser("add", parents=[shared],
                             help="append one lesson")
        add.add_argument("--pipeline", default=None)
        add.add_argument("--issue", type=int, default=None)
        add.add_argument("--kind", default=None)
        add.add_argument("--source", default=None)
        add.add_argument("--text", default=None)
        add.add_argument("--ts", default=None)
        listing = sub.add_parser("list", parents=[shared],
                                 help="list lessons, oldest first")
        listing.add_argument("--limit", type=_positive_int, default=None,
                             help="show only the last N lessons")
        listing.add_argument("--json", action="store_true", dest="as_json",
                             help="machine-readable JSON array output")
        parser.add_argument("--ledger", default=None,
                            help="lessons ledger path override")
        return parser

    def run(self, argv: list[str] | None = None) -> int:
        args = self.build_parser().parse_args(argv)
        handler = getattr(self, "_cmd_" + args.action)
        try:
            return handler(args)
        except UnverifiableError as exc:
            print(f"lessons: {exc}", file=sys.stderr)
            return RC_UNVERIFIABLE
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            return RC_REFUSE

    def _cmd_add(self, args: argparse.Namespace) -> int:
        log = LessonsLog(LessonsLog.resolve_path(args.ledger))
        lesson = log.append(
            pipeline=args.pipeline, issue=args.issue, kind=args.kind,
            text=args.text, source=args.source, ts=args.ts)
        print(f"APPENDED {lesson.kind} [{lesson.pipeline} #{lesson.issue}] "
              f"at {lesson.ts}")
        return RC_PASS

    def _cmd_list(self, args: argparse.Namespace) -> int:
        log = LessonsLog(LessonsLog.resolve_path(args.ledger))
        rows = log.read()
        if args.limit is not None:
            rows = rows[-args.limit:]
        if args.as_json:
            print(json.dumps([row.to_dict() for row in rows],
                             sort_keys=True, indent=2))
            return RC_PASS
        if not rows:
            print("no lessons recorded")
            return RC_PASS
        for row in rows:
            print(f"{row.ts}  {row.kind}  {row.source}  {row.pipeline}  "
                  f"#{row.issue}  {row.text}")
        return RC_PASS


def main(argv: list[str] | None = None) -> int:
    return LessonsCli().run(argv)


if __name__ == "__main__":
    sys.exit(main())
