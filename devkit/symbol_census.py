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
other production file's AST (load-context names, attributes, imports)
OR through a documented dynamic-dispatch string shape: getattr/hasattr/
setattr("name"), a "module:qualname" handler/action declaration, or a
string value inside a module-level registry/dispatch literal container
(``__all__`` excluded). Log labels such as ``warn("name", ...)`` are NOT
references. Remaining lexical limits: a same-name attribute access on an
unrelated object can still mask an orphan, and names built at runtime
(f-strings/concatenation) stay invisible.

RATCHET: ``check()`` compares the orphan count against
``devkit/.symbol-census-baseline.txt`` (shrink-only: count <= baseline
passes, growth fails; re-record with ``--record-baseline`` deliberately).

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
      [--record-baseline]
Exit codes: 0 = report complete (or --check with no NEW unallowlisted
symbols); 1 = --check found at least one unallowlisted orphan.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

SCOPES = ("scripts", "hooks")
NON_PRODUCTION_PREFIXES = ("tests/", "experiments/", "evals/",
                           "scripts/e2e/")
NON_PRODUCTION_FILES = frozenset({"scripts/mock_round_harness.py"})
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__",
                       ".gitnexus", ".worktrees"})
BASELINE_REL = Path("devkit") / ".symbol-census-baseline.txt"

ENTRY_POINT_NAMES = frozenset({"main", "cli", "run_cli",
                               "main_with_payload"})

ALLOWLIST_SCHEMA = "symbol-census/1"
_DYNAMIC_LOOKUP_CALLS = frozenset({"getattr", "hasattr", "setattr",
                                   "delattr"})
_DECLARE_CALLS = frozenset({"declare_handler", "declare_action"})
_QUALIFIED_RE = re.compile(r"^[A-Za-z_][\w.]*:([A-Za-z_][\w.]*)$")


def _bump_name(found: dict[str, int], name: str) -> None:
    found[name] = found.get(name, 0) + 1


def _bump_dynamic_str(found: dict[str, int], value: str) -> None:
    """A dynamic-dispatch string names either a plain symbol or a
    ``module:qualname`` handler (the top-level symbol is the qualname's
    root)."""
    match = _QUALIFIED_RE.match(value)
    if match:
        _bump_name(found, match.group(1).split(".")[0])
    elif value.isidentifier():
        _bump_name(found, value)


def _literal_strings(node: ast.AST):
    """String values inside a literal container (dict KEYS excluded)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for elt in node.elts:
            yield from _literal_strings(elt)
    elif isinstance(node, ast.Dict):
        for val in node.values:
            yield from _literal_strings(val)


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


def _bump_import_refs(found: dict[str, int], node: ast.AST) -> None:
    for alias in node.names:
        _bump_name(found, alias.name.split(".")[-1])
        if alias.asname:
            _bump_name(found, alias.asname)


def _bump_call_refs(found: dict[str, int], node: ast.Call) -> None:
    fname = node.func.id if isinstance(node.func, ast.Name) else None
    if fname not in _DYNAMIC_LOOKUP_CALLS and fname not in _DECLARE_CALLS:
        return
    if len(node.args) < 2:
        return
    arg = node.args[1]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        _bump_dynamic_str(found, arg.value)


def _bump_container_refs(found: dict[str, int], node: ast.AST) -> None:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return
    if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
        return
    if not isinstance(node.value, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return
    for value in _literal_strings(node.value):
        _bump_dynamic_str(found, value)


def _identifier_refs(tree: ast.AST) -> dict[str, int]:
    """Every identifier a production file mentions (imports, load-context
    names, attributes) plus the dynamic-dispatch string shapes, with
    occurrence counts."""
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                _bump_name(found, node.id)
        elif isinstance(node, ast.Attribute):
            _bump_name(found, node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            _bump_import_refs(found, node)
        elif isinstance(node, ast.Call):
            _bump_call_refs(found, node)
    if isinstance(tree, ast.Module):
        for stmt in tree.body:
            if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                _bump_container_refs(found, stmt)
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


def _load_baseline(root: Path) -> tuple[int | None, str]:
    path = root / BASELINE_REL
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, (
            f"no symbol census baseline at {BASELINE_REL} — record one: "
            f"uv run python devkit/symbol_census.py --record-baseline "
            f"({exc})")
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            try:
                return int(s), ""
            except ValueError:
                break
    return None, f"symbol census baseline malformed: {path}"


def check(root, verbose: bool = True) -> int:
    """Ratchet: orphan count <= baseline passes; growth fails. The
    baseline ledger lives at devkit/.symbol-census-baseline.txt."""
    root = Path(root).resolve()
    report = census(root)
    count = len(report["orphans"])
    baseline, error = _load_baseline(root)
    if baseline is None:
        print(f"  [fail] {error}", file=sys.stderr)
        return 1
    if verbose:
        print(f"  [observe] symbol census: {report['definitions']} public "
              f"symbols, {report['referenced']} referenced, "
              f"{report['allowlisted']} allowlisted, {count} orphan(s) "
              f"(baseline {baseline})")
    if count > baseline:
        print(f"  [fail] symbol census orphan count grew: {count} > "
              f"baseline {baseline} (+{count - baseline}) — wire or retire "
              "the new orphan(s), or re-record the baseline deliberately",
              file=sys.stderr)
        for entry in report["orphans"]:
            print(f"    [orphan] {entry['path']}::{entry['symbol']} "
                  f"({entry['kind']})", file=sys.stderr)
        return 1
    if count < baseline:
        print(f"  [note] symbol census orphans shrank: {count} < baseline "
              f"{baseline} — re-record the baseline to lock the shrink")
    print("  [ok] symbol census ratchet: orphan count within baseline")
    return 0


def record_baseline(root, verbose: bool = True) -> int:
    root = Path(root).resolve()
    report = census(root)
    count = len(report["orphans"])
    path = root / BASELINE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# symbol-census orphan-count baseline (ratchet: shrink-only).\n"
        "# recorded by `uv run python devkit/symbol_census.py "
        "--record-baseline`.\n"
        f"{count}\n", encoding="utf-8")
    if verbose:
        print(f"symbol census baseline recorded: {path} "
              f"({count} orphan(s))")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="devkit.symbol_census",
        description="list public scripts/hooks symbols with zero "
                    "production references (harness consumers excluded)")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 when unallowlisted orphans exist")
    ap.add_argument("--record-baseline", action="store_true",
                    help="write the ratchet baseline from the current count")
    args = ap.parse_args(argv)
    report = census(Path(args.root))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif not args.record_baseline:
        print(f"symbol census: {report['definitions']} public symbols; "
              f"{report['referenced']} referenced, "
              f"{report['allowlisted']} allowlisted, "
              f"{len(report['orphans'])} orphan(s)")
        for entry in report["orphans"]:
            print(f"  [orphan] {entry['path']}::{entry['symbol']} "
                  f"({entry['kind']})")
    if args.record_baseline:
        return record_baseline(Path(args.root), verbose=not args.json)
    if args.check and report["orphans"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
