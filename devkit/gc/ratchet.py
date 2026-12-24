#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ratchet.py — the gc candidate-count rig (report-only legs, gate-bearing counts).

Every devkit/gc leg keeps its `scan` semantics: it writes, moves and
deletes nothing. This module runs each leg through its own CLI,
extracts the leg's candidate count, and compares it with a committed
shrink-only baseline (devkit/gc/baseline.json). A count above the
baseline fails; a count below it is reported and never auto-recorded.
`--write` is the only re-baseline path.

The count surface is canonical, not machine-local:
  * code/doc/spec/test are repository-content legs;
  * legacy/skillmd/outface are the rc7-s0gc report-only census faces
    (legacy census incl. the structural semgrep rule pack, SKILL.md
    diary signals over the git-tracked surface, runtime-output issue
    references); skillmd's governed count is tracked-files-only, so
    local and CI counts stay comparable;
  * spec_gc runs with an empty issue-state map, so its count covers the
    local rules only (the standalone leg still performs the gh-backed
    lifecycle check);
  * worktree_gc measures the live worktree farm, so its count is
    gate-bearing only in a single-worktree checkout (the CI shape) and
    is reported as environment-bound elsewhere.

The legs are subprocesses of the current interpreter: the same entry
points an operator or CI runs, with no shared-module path pollution.

CLI:
    uv run python devkit/gc/ratchet.py check
    uv run python devkit/gc/ratchet.py --write
Exit codes: check 0 = no increase / 1 = increase or unusable baseline;
--write 0 = baseline written.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

GC_DIR = Path(__file__).resolve().parent
LEGS = ("code", "doc", "spec", "test", "worktree",
        "legacy", "skillmd", "outface")
#: repository-content legs: an increase always fails
GOVERNED_LEGS = ("code", "doc", "spec", "test",
                 "legacy", "skillmd", "outface")
SCHEMA = "gc-baseline/1"
BASELINE_REL = Path("devkit") / "gc" / "baseline.json"
SPEC_CANDIDATE_PREFIXES = ("ARCHIVED", "SUSPECT", "DUPLICATE", "LIFECYCLE")
TEST_CANDIDATE_PREFIX = "CANDIDATE_DELETE:"
WORKTREE_CANDIDATE_PREFIX = "candidate:"
#: the legacy leg's semgrep face measures ~4min idle; the cap absorbs a
#: loaded dev machine (a flaky infra-red is worse than a slow check)
LEG_TIMEOUT = 1500
#: the count key each leg's JSON report carries (default: counts.total;
#: doc reports candidates; skillmd's governed face excludes local files)
JSON_COUNT_KEY = {"skillmd": "governed", "doc": "candidates"}


def _run_leg(root: Path, leg: str) -> subprocess.CompletedProcess:
    """Run one leg CLI inside ``root``."""
    if leg == "spec":
        with tempfile.TemporaryDirectory() as tmp:
            states = Path(tmp) / "issue-states.json"
            states.write_text("{}", encoding="utf-8")
            argv = [sys.executable, str(GC_DIR / "spec_gc.py"), "scan",
                    "--issue-states", str(states)]
            return subprocess.run(argv, cwd=str(root), capture_output=True,
                                  text=True, timeout=LEG_TIMEOUT)
    argv = {
        "code": [str(GC_DIR / "code_gc.py"), "scan", "--json"],
        "doc": [str(GC_DIR / "doc_gc.py"), "--json"],
        "legacy": [str(GC_DIR / "legacy_gc.py"), "scan", "--json"],
        "skillmd": [str(GC_DIR / "skillmd_gc.py"), "scan", "--json"],
        "outface": [str(GC_DIR / "outface_gc.py"), "scan", "--json"],
        "test": [str(GC_DIR / "test_gc.py"), "scan"],
        "worktree": [str(GC_DIR / "worktree_gc.py"), "scan"],
    }[leg]
    return subprocess.run([sys.executable, *argv], cwd=str(root),
                          capture_output=True, text=True, timeout=LEG_TIMEOUT)


def _leg_stdout(root: Path, leg: str) -> str:
    proc = _run_leg(root, leg)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else "no output"
        raise RuntimeError(f"{leg} leg exited {proc.returncode}: {tail}")
    return proc.stdout


def _json_count(text: str, leg: str) -> int:
    try:
        report = json.loads(text)
        counts = report["counts"]
        key = JSON_COUNT_KEY.get(leg, "total")
        return int(counts[key])
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            f"{leg} leg emitted no usable count: {exc}") from exc


def _count_lines(text: str, prefixes: "tuple[str, ...]") -> int:
    return sum(1 for line in text.splitlines()
               if line.lstrip().startswith(prefixes))


def _count_code(root: Path) -> int:
    return _json_count(_leg_stdout(root, "code"), "code")


def _count_doc(root: Path) -> int:
    return _json_count(_leg_stdout(root, "doc"), "doc")


def _count_spec(root: Path) -> int:
    return _count_lines(_leg_stdout(root, "spec"), SPEC_CANDIDATE_PREFIXES)


def _count_test(root: Path) -> int:
    return _count_lines(_leg_stdout(root, "test"), (TEST_CANDIDATE_PREFIX,))


def _count_worktree(root: Path) -> int:
    return _count_lines(_leg_stdout(root, "worktree"),
                        (WORKTREE_CANDIDATE_PREFIX,))


#: legacy/skillmd/outface report JSON counts — the shared JSON reader
def _count_json_leg(root: Path, leg: str) -> int:
    return _json_count(_leg_stdout(root, leg), leg)


COUNT_FNS = {
    "code": _count_code,
    "doc": _count_doc,
    "spec": _count_spec,
    "test": _count_test,
    "worktree": _count_worktree,
    "legacy": lambda root: _count_json_leg(root, "legacy"),
    "skillmd": lambda root: _count_json_leg(root, "skillmd"),
    "outface": lambda root: _count_json_leg(root, "outface"),
}


def collect(root: Path) -> dict:
    """Current candidate count for every leg."""
    counts: dict[str, int] = {}
    for leg in LEGS:
        try:
            counts[leg] = COUNT_FNS[leg](root)
        except RuntimeError:
            raise
        except (OSError, subprocess.SubprocessError) as exc:
            # name the failing leg
            raise RuntimeError(
                f"{leg} leg scan failed: {type(exc).__name__}: {exc}") from exc
    return counts


def worktree_farm_size(root: Path) -> int:
    """Number of worktrees registered for this repository checkout."""
    proc = subprocess.run(["git", "-C", str(root), "worktree", "list",
                           "--porcelain"], capture_output=True, text=True)
    if proc.returncode != 0:
        return 0
    return sum(1 for line in proc.stdout.splitlines()
               if line.startswith("worktree "))


def compare(counts: dict, baseline: dict,
            canonical_worktree: bool) -> "tuple[list[str], list[str]]":
    """(violations, notes) for current counts against a baseline document."""
    recorded = baseline.get("legs") if isinstance(baseline, dict) else None
    if not isinstance(recorded, dict):
        return (["baseline carries no legs object"], [])
    violations: list[str] = []
    notes: list[str] = []
    for leg in GOVERNED_LEGS:
        limit = recorded.get(leg)
        if not isinstance(limit, int):
            violations.append(f"baseline has no count for {leg}")
            continue
        current = int(counts.get(leg, 0))
        if current > limit:
            violations.append(
                f"{leg} candidates increased: {current} > {limit}")
        elif current < limit:
            notes.append(
                f"{leg} candidates shrank: {current} < {limit} "
                f"(re-record with --write when ready)")
    worktree = int(counts.get("worktree", 0))
    limit = recorded.get("worktree")
    if not isinstance(limit, int):
        violations.append("baseline has no count for worktree")
    elif canonical_worktree and worktree > limit:
        violations.append(
            f"worktree candidates increased: {worktree} > {limit}")
    elif canonical_worktree and worktree < limit:
        notes.append(
            f"worktree candidates shrank: {worktree} < {limit} "
            f"(re-record with --write when ready)")
    elif not canonical_worktree and worktree != limit:
        notes.append(
            f"worktree candidates {worktree} vs baseline {limit} — "
            f"environment-bound, not judged in a multi-worktree checkout")
    return violations, notes


def _load(root: Path, baseline_path: Path | None) -> "tuple[dict | None, str]":
    path = Path(baseline_path) if baseline_path is not None \
        else root / BASELINE_REL
    if not path.is_file():
        return None, (f"no gc baseline at {path} — record it with --write")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"gc baseline unreadable: {exc}"
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return None, f"gc baseline schema is not {SCHEMA}"
    return doc, ""


def _print_counts(counts: dict, baseline: dict | None) -> None:
    recorded = baseline.get("legs", {}) if isinstance(baseline, dict) else {}
    print("gc candidate counts (current / baseline):")
    for leg in LEGS:
        limit = recorded.get(leg)
        shown = "?" if not isinstance(limit, int) else str(limit)
        print(f"  {leg:9s} {int(counts.get(leg, 0)):6d} / {shown}")


def check(root: Path, baseline_path: Path | None = None,
          counts_fn=None, canonical_worktree: bool | None = None) -> int:
    """Exit 0 when no governed count increased; 1 otherwise."""
    baseline, error = _load(root, baseline_path)
    if baseline is None:
        print(f"gc-ratchet: {error}", file=sys.stderr)
        return 1
    counts = (counts_fn or collect)(root)
    canonical = (canonical_worktree if canonical_worktree is not None
                 else worktree_farm_size(root) <= 1)
    violations, notes = compare(counts, baseline, canonical)
    _print_counts(counts, baseline)
    for note in notes:
        print(f"  note: {note}")
    if violations:
        for violation in violations:
            print(f"  [fail] {violation}")
        print("FAIL gc ratchet: candidate count increased over the baseline")
        return 1
    print("gc-ratchet: no candidate count above the baseline")
    return 0


def write(root: Path, baseline_path: Path | None = None,
          counts_fn=None) -> int:
    """The only re-baseline path: record the current counts."""
    path = Path(baseline_path) if baseline_path is not None \
        else root / BASELINE_REL
    counts = (counts_fn or collect)(root)
    doc = {
        "schema": SCHEMA,
        "legs": {leg: int(counts.get(leg, 0)) for leg in LEGS},
        "note": ("Shrink-only: a leg's candidate count may not exceed its "
                 "recorded value. Re-record only with --write."),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"gc-ratchet: wrote {path}")
    for leg in LEGS:
        print(f"  {leg:9s} {doc['legs'][leg]}")
    return 0


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(
        description="gc candidate-count ratchet (shrink-only)")
    parser.add_argument("command", nargs="?", choices=("check",),
                        default="check")
    parser.add_argument("--write", action="store_true",
                        help="re-record the baseline (the only such path)")
    parser.add_argument("--repo", default=".",
                        help="repository root (default: cwd)")
    args = parser.parse_args(argv)
    root = Path(args.repo).resolve()
    if args.write:
        return write(root)
    return check(root)


if __name__ == "__main__":
    sys.exit(main())
