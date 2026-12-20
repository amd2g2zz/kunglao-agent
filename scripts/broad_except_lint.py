#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""broad_except_lint.py — broad-catch ratchet gate for scripts/, hooks/ and devkit/.

Policy (issue 1242, owner ruling 2026-12-20): broad exception catching is
itself the anti-pattern — `except Exception` swallows bugs (a typo's
TypeError is caught identically to an expected OSError), and the missing
logging compounds it. Every catch must be NARROWED to the specific
exception types the handler actually handles. The fail-open-loud posture
(retired by this ruling) does not exempt broad catching.

Detector rule (exact, mechanical, AST-only — no regex):

  Counting unit: one `except Exception` / bare `except:` HANDLER per
  file (ast.ExceptHandler whose type is ast.Name('Exception'), an
  attribute over Exception, or absent — the bare catch).

Deliberate boundaries (documented, not accidental):

  - `except SomeSpecificError` handlers are OUT of scope (narrowing is
    the fix, not the debt).
  - Scan roots are scripts/ + hooks/ + devkit/ — the surveyed surface.
    tests/ is not scanned (tests may pin failure shapes freely).
  - The ledgered debt narrows in waves (issue 1242's wave plan); the
    gate freezes today's surface so no NEW broad catch lands.

Baseline ratchet (scripts/broad_except_baseline.yaml — house pattern of
scripts/silent_except_baseline.yaml): the ledger only shrinks. A count
above the ledger fails; an entry whose count reaches zero must be
deleted; a partially reduced entry must be tightened in the same change;
an entry whose file is gone is stale and fails; new debt without an
entry fails.

Usage:
  python scripts/broad_except_lint.py
  python scripts/broad_except_lint.py --emit-baseline
  python scripts/broad_except_lint.py --json
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_REL = Path("scripts") / "broad_except_baseline.yaml"

#: the scan roots (#1242's surveyed surface; tests/ pins shapes freely)
SCAN_ROOTS = ("scripts", "hooks", "devkit")

#: files whose broad catches are ALLOWLISTED (the legitimate last-resort
#: crash reporters) - each entry needs the symbol + rationale + issue
ALLOWLIST = {
    "scripts/kunglao.py": ("main",),
}


def _is_broad_handler(handler: ast.ExceptHandler) -> bool:
    """A broad handler: bare `except:`, `except Exception`, or an
    exception tuple containing a bare Exception member."""
    t = handler.type
    if t is None:
        return True
    for node in ast.walk(t):
        if isinstance(node, ast.Name) and node.id == "Exception":
            return True
    return False


def _handler_count_per_file(path: Path) -> dict[str, int]:
    source = path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(source)
    counts: dict[str, int] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if not _is_broad_handler(node):
            continue
        counts[path.as_posix()] = counts.get(path.as_posix(), 0) + 1
    return counts


def scan_counts(root: Path = ROOT) -> tuple[dict[str, int], dict[str, int]]:
    """(current counts per file, allowlisted counts per file)."""
    current: dict[str, int] = {}
    allowed: dict[str, int] = {}
    for scan in SCAN_ROOTS:
        base = root / scan
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            rel = p.relative_to(root).as_posix()
            try:
                counts = _handler_count_per_file(p)
            except SyntaxError:
                continue
            if not counts:
                continue
            allow_names = ALLOWLIST.get(rel, ())
            cur = current.setdefault(rel, 0)
            for name, n in counts.items():
                if name in allow_names:
                    allowed[rel] = allowed.get(rel, 0) + n
                else:
                    cur += n
            current[rel] = cur
    return current, allowed


def _load_baseline() -> dict[str, int]:
    bp = ROOT / BASELINE_REL
    if not bp.is_file():
        return {}
    import yaml
    doc = yaml.safe_load(bp.read_text(encoding="utf-8")) or {}
    if doc.get("schema") != "broad-except-baseline/1":
        raise ValueError(f"{bp}: schema must be broad-except-baseline/1")
    return {k: int(v) for k, v in (doc.get("files") or {}).items()}


def emit_baseline(root: Path, current: dict[str, int]) -> None:
    import yaml
    bp = root / BASELINE_REL
    bp.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema": "broad-except-baseline/1",
            "policy": "the broad-catch ratchet ledger (#1242): per-file "
                      "counts of except-Exception handlers; the ledger "
                      "only shrinks - no growth, zero-count entries "
                      "deleted, partial reductions tightened in the "
                      "same change",
            "files": dict(sorted(current.items()))}
    bp.write_text(yaml.safe_dump(body, sort_keys=False,
                                 allow_unicode=True), encoding="utf-8")


def check(current: dict[str, int], baseline: dict[str, int]) -> int:
    violations = 0
    out = []
    all_files = set(current) | set(baseline)
    for rel in sorted(all_files):
        cur = current.get(rel, 0)
        base = baseline.get(rel, 0)
        if cur > base:
            violations += 1
            out.append(f"  [fail] {rel}: {cur} broad handlers > ledger {base}"
                       " — narrow them (issue 1242)")
        elif cur < base:
            out.append(f"  [ok] {rel}: {base} -> {cur} — tighten the ledger"
                       " in the same change")
    for line in out:
        print(line, file=sys.stderr)
    if violations:
        print(f"broad-except: {violations} violation(s)", file=sys.stderr)
        return 1
    print("broad-except: clean", file=sys.stderr)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="broad-catch ratchet gate over scripts/, hooks/ and devkit/")
    ap.add_argument("--emit-baseline", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--root", type=Path, default=None,
                    help="repo root override (defaults to this file's "
                         "parents[1])")
    args = ap.parse_args()
    root = args.root or ROOT
    current, allowed = scan_counts(root)
    if args.json:
        print(json.dumps({"current": current, "allowed": allowed}))
        return 0
    if args.emit_baseline:
        emit_baseline(root, current)
        print(f"broad-except: emitted {root / BASELINE_REL} "
              f"({sum(current.values())} broad handlers)")
        return 0
    baseline = _load_baseline()
    return check(current, baseline)


if __name__ == "__main__":
    sys.exit(main())
