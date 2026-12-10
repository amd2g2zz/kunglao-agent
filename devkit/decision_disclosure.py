#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""decision_disclosure.py — mandatory disclosure of discretionary policy.

A segment handoff states what was built, but not which policy choices were
made *beyond the spec*. An ordering ("first dispatchable claim"), a
threshold, a priority or a policy constant that enters as an
implementation detail becomes a de-facto contract once tests pin it. The
disclosure section makes those choices visible and forces each one to
name its sanction.

Every segment handoff must carry:

    ## Decisions beyond the spec

    - <discretionary choice>: <sanction>

or, when there are none:

    ## Decisions beyond the spec

    none — <reason>

A sanction is an owner ruling, an owner decision, an issue reference
(``issue <number>``), an issue clause, or a spec clause. The section may
not be empty; a bullet without a sanction fails acceptance.

Wiring: ``devkit/chain_acceptance.py check`` refuses a chain record whose
accepted segment has no disclosure. Enforcement starts at
``DISCLOSURE_EFFECTIVE_TS``; accepted segments dated before it are not
re-checked (older chains keep the shape they were written under). An
accepted segment without a usable ``updated_at`` cannot be dated and is
enforced.

CLI (standalone text check):
  uv run python devkit/decision_disclosure.py check-handoff PATH

Exit codes: 0 = the section is present and well formed; 1 = violation.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

SECTION_TITLE = "Decisions beyond the spec"
DISCLOSURE_EFFECTIVE_TS = "2026-12-11T00:00:00Z"

_SECTION_RE = re.compile(
    r"^##\s+decisions beyond the spec\s*$", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,2}\s+")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|[0-9]+[.)])\s+")
_NONE_RE = re.compile(r"^\s*none\s*(?:—|–|--|-)\s*\S", re.IGNORECASE)
_SANCTION_RE = re.compile(
    r"(?i)\b(?:owner ruling|owner decision|issue #[0-9]+|issue clause"
    r"|spec clause)\b")


def section_body(text: str) -> list[str] | None:
    """Lines under the disclosure heading, or None when it is missing."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if _SECTION_RE.match(line.strip()):
            start = index + 1
            break
    if start is None:
        return None
    body: list[str] = []
    for line in lines[start:]:
        if _HEADING_RE.match(line):
            break
        body.append(line)
    return body


def section_problems(text: str) -> list[str]:
    """Human-readable problems with one handoff's disclosure section."""
    body = section_body(text)
    if body is None:
        return [f"missing mandatory section '## {SECTION_TITLE}'"]
    content = [line for line in body if line.strip()]
    if not content:
        return [f"'## {SECTION_TITLE}' is empty — write entries or "
                "'none — <reason>'"]
    if _NONE_RE.match(content[0]):
        return []
    if not any(_BULLET_RE.match(line) for line in content):
        return ["entries must be a bullet list, or 'none — <reason>'"]
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in content:
        if _BULLET_RE.match(line):
            current = [line]
            blocks.append(current)
        elif current is not None:
            current.append(line)
    problems: list[str] = []
    for block in blocks:
        joined = " ".join(part.strip() for part in block)
        if not _SANCTION_RE.search(joined):
            problems.append(
                f"unsanctioned discretionary choice: {joined[:120]!r} — "
                "name the sanction (owner ruling / issue reference / "
                "issue clause / spec clause)")
    return problems


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _effective() -> datetime:
    return datetime.fromisoformat(
        DISCLOSURE_EFFECTIVE_TS.replace("Z", "+00:00"))


def handoff_path(chain_dir: Path, segment: dict) -> Path:
    """``<chain-dir>/<segment-id>/handoff.md`` unless the row overrides it."""
    override = segment.get("handoff")
    if isinstance(override, str) and override.strip():
        return chain_dir / override
    seg_id = segment.get("id")
    name = str(seg_id) if seg_id else "_"
    return chain_dir / name / "handoff.md"


def check_record(record: dict, chain_dir: Path) -> list[str]:
    """Disclosure problems for every enforceable accepted segment."""
    problems: list[str] = []
    segments = record.get("segments")
    if not isinstance(segments, list):
        return problems
    effective = _effective()
    for index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict):
            continue
        if segment.get("status") != "accepted":
            continue
        accepted_at = _parse_ts(segment.get("updated_at"))
        if accepted_at is not None and accepted_at < effective:
            continue
        seg_id = segment.get("id") or f"#{index}"
        path = handoff_path(chain_dir, segment)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            problems.append(
                f"seg[{seg_id}]: accepted without a readable handoff at "
                f"{path} — it must carry '## {SECTION_TITLE}'")
            continue
        for problem in section_problems(text):
            problems.append(f"seg[{seg_id}]: {problem}")
    return problems


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="decision_disclosure",
        description=("validate the '## Decisions beyond the spec' section "
                     "of a segment handoff"))
    sub = parser.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("check-handoff", help="check one handoff file")
    check.add_argument("handoff", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd != "check-handoff":
        return 2
    try:
        text = args.handoff.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"decision_disclosure: cannot read {args.handoff}: {exc}",
              file=sys.stderr)
        return 1
    problems = section_problems(text)
    for problem in problems:
        print(f"  [fail] {problem}", file=sys.stderr)
    if problems:
        return 1
    print("  [ok] decisions beyond the spec disclosed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
