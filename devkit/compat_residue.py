#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compat_residue.py — shrink-only ratchet over backward-compat markers.

The repository never carries backward compatibility (owner ruling
2026-09-01). Behavior changes still leave old paths alive because
installers, aliases and fallbacks are not registered anywhere. This gate
counts a fixed, documented vocabulary of compat markers per file under
``scripts/`` + ``hooks/`` and fails any file that rises above its
recorded count. New files start at zero.

Vocabulary (module-level data, each pattern documented at the constant):
  * backcompat — prose mention of backward compatibility;
  * legacy_identifier — snake/camel identifiers such as
    ``_legacy_candidate_support``;
  * legacy_branch — prose naming a legacy branch/path/fallback;
  * deprecated_since — aliases annotated as deprecated since a version;
  * old_fallback — "fall back/fallback to the old ..." constructions;
  * old_path_marker — "old/previous/prior path|branch|behavior|logic";
  * compat_shim — a compatibility shim/layer/path/branch.

Ratchet: ``devkit/compat-baseline.json`` records the current counts.
A file above its recorded total fails; a new file with any marker fails
(baseline = 0); shrinking passes and asks for a deliberate re-record.
The pattern vocabulary is recorded in the baseline: changing it forces a
re-record instead of silently re-baselining.

CLI:
  uv run python devkit/compat_residue.py check [--root PATH]
  uv run python devkit/compat_residue.py --write [--root PATH]

Exit codes: 0 = pass; 1 = ratchet violation or unreadable baseline;
2 = usage.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SCOPES = ("scripts", "hooks")
BASELINE_REL = Path("devkit") / "compat-baseline.json"
BASELINE_SCHEMA = "compat-residue/1"
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__",
                       ".gitnexus", ".worktrees"})


@dataclass(frozen=True)
class CompatPattern:
    name: str
    description: str
    regex: re.Pattern[str]

    def count(self, text: str) -> int:
        return len(self.regex.findall(text))


COMPAT_PATTERNS: tuple[CompatPattern, ...] = (
    CompatPattern(
        "backcompat",
        "prose mention of backward/back compatibility",
        re.compile(r"(?i)\bback(?:ward)?[-_ ]?compat(?:ibility)?\b"),
    ),
    CompatPattern(
        "legacy_identifier",
        "identifier such as _legacy_candidate_support / LEGACY_STORE",
        re.compile(r"\b_?(?:legacy[A-Z_]\w*|Legacy\w+|LEGACY\w*)"),
    ),
    CompatPattern(
        "legacy_branch",
        "prose naming a legacy branch, path or fallback",
        re.compile(r"(?i)\blegacy\s+(?:branch|path|fallback|code path"
                   r"|behaviour|behavior)\b"),
    ),
    CompatPattern(
        "deprecated_since",
        "alias annotated as deprecated since a version",
        re.compile(r"(?i)\bdeprecated[ _-]since\b"),
    ),
    CompatPattern(
        "old_fallback",
        "fallback construction targeting the old/legacy/previous path",
        re.compile(r"(?i)\b(?:fall(?:s|ing)? back to|fallback to)\s+"
                   r"(?:the\s+)?(?:old|legacy|previous|prior)\b"),
    ),
    CompatPattern(
        "old_path_marker",
        "prose naming an old/previous/prior path, branch or behavior",
        re.compile(r"(?i)\b(?:old|previous|prior)[-_ ](?:code[-_ ]?path"
                   r"|behavior|behaviour|implementation|logic|path"
                   r"|branch)\b"),
    ),
    CompatPattern(
        "compat_shim",
        "a compatibility shim, layer, path or branch",
        re.compile(r"(?i)\bcompat(?:ibility)?\s+(?:shim|layer|path"
                   r"|branch)\b"),
    ),
)
PATTERN_NAMES = tuple(pattern.name for pattern in COMPAT_PATTERNS)


def _iter_py(root: Path) -> list[str]:
    out: list[str] = []
    for scope in SCOPES:
        base = root / scope
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                name for name in dirnames
                if name not in SKIP_DIRS and not name.startswith("."))
            for name in sorted(filenames):
                if name.endswith(".py"):
                    out.append(
                        Path(dirpath, name).relative_to(root).as_posix())
    return out


def scan(root: Path) -> tuple[dict[str, dict], list[str]]:
    """Per-file marker counts: {path: {total, matches}} + read notes."""
    counts: dict[str, dict] = {}
    notes: list[str] = []
    for rel in _iter_py(root):
        try:
            text = (root / rel).read_text(encoding="utf-8",
                                          errors="replace")
        except OSError as exc:
            notes.append(f"skip {rel}: {exc}")
            continue
        matches: dict[str, int] = {}
        for pattern in COMPAT_PATTERNS:
            found = pattern.count(text)
            if found:
                matches[pattern.name] = found
        if matches:
            counts[rel] = {"total": sum(matches.values()),
                           "matches": matches}
    return counts, notes


def _format_matches(info: dict) -> str:
    matches = info.get("matches") or {}
    return ", ".join(f"{name}={count}"
                     for name, count in sorted(matches.items())) or "?"


def load_baseline(root: Path, path: str | None = None
                  ) -> tuple[dict | None, str]:
    target = Path(path) if path else root / BASELINE_REL
    if not target.is_file():
        return None, (f"no compat baseline at {BASELINE_REL} — record one: "
                      "uv run python devkit/compat_residue.py --write")
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"compat baseline unreadable: {exc}"
    if not isinstance(doc, dict) or doc.get("schema") != BASELINE_SCHEMA:
        return None, f"compat baseline schema is not {BASELINE_SCHEMA}"
    return doc, ""


def ratchet(counts: dict[str, dict], baseline: dict
            ) -> tuple[list[str], list[str]]:
    violations: list[str] = []
    notes: list[str] = []
    recorded_patterns = baseline.get("patterns")
    if recorded_patterns != list(PATTERN_NAMES):
        violations.append(
            "pattern vocabulary changed since the baseline was recorded — "
            "re-record deliberately (uv run python devkit/compat_residue.py "
            "--write)")
        return violations, notes
    recorded = baseline.get("files")
    if not isinstance(recorded, dict):
        return ["baseline 'files' must be an object"], notes
    for path, info in sorted(counts.items()):
        total = int(info.get("total", 0))
        entry = recorded.get(path)
        if entry is None:
            violations.append(
                f"NEW compat residue: {path} is above baseline "
                f"({total} > 0: {_format_matches(info)})")
            continue
        if not isinstance(entry, dict) or not isinstance(
                entry.get("total"), int):
            violations.append(f"baseline entry malformed for {path}")
            continue
        if total > entry["total"]:
            violations.append(
                f"{path} is above baseline ({total} > {entry['total']}: "
                f"{_format_matches(info)})")
        elif total < entry["total"]:
            notes.append(f"shrunk: {path} {entry['total']}->{total} — "
                         "re-record the baseline")
    for path in sorted(set(recorded) - set(counts)):
        notes.append(f"baseline entry has no markers any more: {path} — "
                     "re-record the baseline")
    return violations, notes


def baseline_doc(counts: dict[str, dict]) -> dict:
    return {
        "schema": BASELINE_SCHEMA,
        "policy": ("shrink-only ratchet: a file above its recorded count "
                   "fails; new files start at zero; re-record deliberately "
                   "after burn-down"),
        "patterns": list(PATTERN_NAMES),
        "files": counts,
    }


def scan_report(root: Path, verbose: bool = True) -> int:
    counts, notes = scan(root)
    if verbose:
        total = sum(info["total"] for info in counts.values())
        print(f"  [observe] compat residue: {len(counts)} file(s), "
              f"{total} marker(s) under {', '.join(SCOPES)}")
        for path, info in sorted(counts.items()):
            print(f"    {info['total']:4d} {path} ({_format_matches(info)})")
    for note in notes:
        print(f"  [note] {note}", file=sys.stderr)
    return 0


def check(root: Path, verbose: bool = True) -> int:
    counts, notes = scan(root)
    baseline, error = load_baseline(root)
    if error:
        print(f"  [fail] {error}", file=sys.stderr)
        return 1
    if baseline is None:  # defensive: load_baseline returns doc xor error
        print("  [fail] compat baseline unavailable", file=sys.stderr)
        return 1
    violations, ratchet_notes = ratchet(counts, baseline)
    if verbose:
        total = sum(info["total"] for info in counts.values())
        print(f"  [observe] compat residue: {len(counts)} file(s), "
              f"{total} marker(s) under {', '.join(SCOPES)}")
    for violation in violations:
        print(f"  [fail] {violation}", file=sys.stderr)
    for note in notes + ratchet_notes:
        print(f"  [note] {note}")
    if violations:
        print(f"  [fail] compat ratchet: {len(violations)} violation(s) — "
              "remove the compat marker (this repo carries no backward "
              "compatibility), or re-record deliberately if the debt is "
              "accepted", file=sys.stderr)
        return 1
    print("  [ok] compat ratchet: no file above the baseline")
    return 0


def write_baseline(root: Path) -> int:
    counts, notes = scan(root)
    path = root / BASELINE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(baseline_doc(counts), indent=2,
                               sort_keys=True, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    total = sum(info["total"] for info in counts.values())
    for note in notes:
        print(f"  [note] {note}", file=sys.stderr)
    print(f"compat baseline recorded: {path} ({len(counts)} file(s), "
          f"{total} marker(s))")
    return 0


def _repo_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    r = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return Path(r.stdout.strip())
    return start


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="compat_residue",
        description=("shrink-only ratchet over backward-compat markers "
                     "in scripts/ and hooks/"))
    parser.add_argument("cmd", nargs="?", choices=("scan", "check"),
                        default="check")
    parser.add_argument("--root", type=Path, default=None,
                        help="repo root (default: git toplevel of cwd)")
    parser.add_argument("--write", action="store_true",
                        help="record the current counts as the baseline")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root = args.root or _repo_root()
    if args.write:
        return write_baseline(root)
    if args.cmd == "scan":
        return scan_report(root)
    return check(root)


if __name__ == "__main__":
    sys.exit(main())
