#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""symbol_census.py — the zero-production-reference census (devkit).

The recurring pathology this census surfaces: a public function/class
that lives in scripts/ or hooks/ (or a subpackage) and is referenced by
NO production face. Harness consumers do not count — occurrences under
tests/, experiments/, evals/, scripts/e2e/ and
scripts/mock_round_harness.py are excluded from the reference scan (a
mechanism exercised only by harnesses is not wired).

SCOPE: every ``.py`` file under ``scripts/`` and ``hooks/``
(recursively); public TOP-LEVEL functions/classes (a leading underscore
is private). A symbol is referenced when its identifier appears in any
other production file's AST (imports, names, attributes).

ALLOWLIST (documented here, per the card):
  * OS/plugin-invoked entry points — ``main``, ``cli``, ``run_cli``,
    ``main_with_payload`` — are called by the harness by path, never by
    a production caller;
  * ``Protocol`` subclasses are structural typing seams (no runtime
    caller by design);
  * symbols recorded in ``devkit/wiring-allowlist.json`` (the existing
    runtime-dispatched exemption ledger) are honored with its rationale.

CLI:
  uv run python devkit/symbol_census.py [--root PATH] [--json] [--check]
Exit codes: 0 = report complete (or --check with no NEW unallowlisted
symbols); 1 = --check found at least one unallowlisted orphan.
"""
from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

SCOPES = ("scripts", "hooks")
NON_PRODUCTION_PREFIXES = ("tests/", "experiments/", "evals/",
                           "scripts/e2e/")
NON_PRODUCTION_FILES = frozenset({"scripts/mock_round_harness.py"})
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__",
                       ".gitnexus", ".worktrees"})

ENTRY_POINT_NAMES = frozenset({"main", "cli", "run_cli",
                               "main_with_payload"})

ALLOWLIST_SCHEMA = "symbol-census/1"


def _iter_files(root: Path, sub: str):
    base = root / sub
    if not base.is_dir():
        return
    for path in sorted(base.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if SKIP_DIRS.intersection(Path(rel).parts):
            continue
        yield rel, path


def _is_production(rel: str) -> bool:
    if rel in NON_PRODUCTION_FILES:
        return False
    return not any(rel.startswith(p) for p in NON_PRODUCTION_PREFIXES)


def _top_level_public(tree: ast.Module) -> list[tuple[str, str]]:
    """(name, kind) for the module's public top-level defs/classes."""
    out: list[tuple[str, str]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            name = node.name
            if name.startswith("_"):
                continue
            out.append((name, "function"))
        elif isinstance(node, ast.ClassDef):
            name = node.name
            if name.startswith("_"):
                continue
            out.append((name, "class"))
    return out


def _is_protocol(tree: ast.Module, name: str) -> bool:
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            for base in node.bases:
                token = (base.id if isinstance(base, ast.Name)
                         else base.attr if isinstance(base, ast.Attribute)
                         else "")
                if token == "Protocol":
                    return True
    return False


def _identifier_refs(tree: ast.AST) -> dict[str, int]:
    """Every identifier a production file mentions (imports, names,
    attributes) with its occurrence count — the count lets the definer's
    own file distinguish the definition itself (one occurrence) from a
    real intra-module call (two or more)."""
    found: dict[str, int] = {}

    def _bump(name: str) -> None:
        found[name] = found.get(name, 0) + 1

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            _bump(node.id)
        elif isinstance(node, ast.Attribute):
            _bump(node.attr)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                _bump(alias.name.split(".")[-1])
                if alias.asname:
                    _bump(alias.asname)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                _bump(alias.name)
                if alias.asname:
                    _bump(alias.asname)
    return found


def _wiring_allowlist(root: Path) -> dict[str, str]:
    path = root / "devkit" / "wiring-allowlist.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for entry in doc.get("entries") or []:
        if isinstance(entry, dict) and isinstance(entry.get("symbol"), str):
            out[entry["symbol"]] = str(entry.get("rationale") or "")
    return out


def _collect(root: Path) -> tuple[list[dict], dict[str, dict[str, int]]]:
    """Every public top-level definition and the per-file identifier
    counts of the production scope."""
    definitions: list[dict] = []
    refs_by_file: dict[str, dict[str, int]] = {}
    for sub in SCOPES:
        for rel, path in _iter_files(root, sub):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8",
                                                errors="replace"))
            except (OSError, SyntaxError):
                continue
            if _is_production(rel):
                refs_by_file[rel] = _identifier_refs(tree)
            for name, kind in _top_level_public(tree):
                if name in ENTRY_POINT_NAMES:
                    definitions.append({"symbol": name, "path": rel,
                                        "kind": kind,
                                        "allowlisted": "entry-point face"})
                elif kind == "class" and _is_protocol(tree, name):
                    definitions.append({"symbol": name, "path": rel,
                                        "kind": kind,
                                        "allowlisted": "typing protocol"})
                else:
                    definitions.append({"symbol": name, "path": rel,
                                        "kind": kind,
                                        "allowlisted": None})
    return definitions, refs_by_file


def census(root) -> dict:
    """The full census report: every public top-level symbol with the
    production files that reference its identifier (allowlisted entries
    carry the reason inline). Deterministic ordering."""
    root = Path(root).resolve()
    definitions, refs_by_file = _collect(root)
    wiring = _wiring_allowlist(root)
    orphans: list[dict] = []
    allowed: list[dict] = []
    referenced = 0
    for entry in definitions:
        if entry["allowlisted"]:
            allowed.append(entry)
            continue
        key = f"{entry['path']}::{entry['symbol']}"
        if key in wiring:
            allowed.append({**entry, "allowlisted":
                            f"wiring-allowlist: {wiring[key]}"})
            continue
        users = sorted(
            rel for rel, counts in refs_by_file.items()
            if rel != entry["path"] and counts.get(entry["symbol"], 0) > 0)
        # a def statement does not contribute a Name occurrence, so any
        # in-file occurrence is a real intra-module reference
        own = refs_by_file.get(entry["path"], {}).get(entry["symbol"], 0)
        if users or own > 0:
            referenced += 1
            if users:
                entry["referenced_by"] = users
        else:
            orphans.append(entry)
    return {"schema": ALLOWLIST_SCHEMA,
            "root": str(root),
            "scanned_scope": list(SCOPES),
            "definitions": len(definitions),
            "referenced": referenced,
            "allowlisted": len(allowed),
            "orphans": sorted(orphans, key=lambda e: (e["path"],
                                                      e["symbol"])),
            "allowlist": sorted(allowed, key=lambda e: (e["path"],
                                                        e["symbol"]))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="devkit.symbol_census",
        description="list public scripts/hooks symbols with zero "
                    "production references (harness consumers excluded)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when unallowlisted orphans exist")
    args = ap.parse_args(argv)
    report = census(Path(args.root))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"symbol census: {report['definitions']} public symbols; "
              f"{report['referenced']} referenced, "
              f"{report['allowlisted']} allowlisted, "
              f"{len(report['orphans'])} orphan(s)")
        for entry in report["orphans"]:
            print(f"  [orphan] {entry['path']}::{entry['symbol']} "
                  f"({entry['kind']})")
    if args.check and report["orphans"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
