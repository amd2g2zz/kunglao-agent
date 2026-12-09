#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""structure_audit.py — maintainability + reuse audit (Issue 1093 —).

Report-only, riding the existing Engineering Quality gate (Gate 3 of
devkit/quality_gates.py) — no new always-on mechanism: Gate 3 already runs
in the dev pre-commit set and in the release-check CI lane.

Two axes, both against the repo's own stated limits:
  * maintainability — files over FILES_MAX_LINES and functions over
    FUNCTION_MAX_LINES, ranked by multiple-of-limit. The coding standard
    states 200-400 lines typical / 800 max and functions < 50 lines; the
    800 ceiling is restated in openspec/archive/issue-450-env-manifest/
    design.md and the 50-line rule in openspec/archive/issue-455-target-
    alignment/tasks.md.
  * reuse — AST-normalised duplicate groups (identifier / comment /
    string-literal insensitive, bodies with >= 3 statements, scripts/ +
    hooks/), canonical-bypass ranked first: a group containing a helper
    from a shared module, a group whose duplicating file imports the
    shared module that exports the same helper name, or a function that
    redefines a shared module helper by name. The sys.path-preamble and
    workspace-builder boilerplate families are measured only — dedup is
    scheduled work, not this card's.

Ratchet: devkit/structure-baseline.json holds the existing violations.
`check` fails only on NEW debt — a new oversized file or function, a
baselined one that grew, a new duplicate group, an existing group that
gained a member, or a new canonical redefinition. Shrinking never fails;
burn-down re-records the baseline deliberately.

Axiom-pinned exclusions: devkit/structure-exclusions.yaml lists duplicate
groups whose collapsed difference (callee identity, determinism, a
fail-closed arm) is load-bearing. An excluded group is reported with its
reason and is not ranked as a merge candidate or baselined. Reviewer
recipe: add one entry with the group's FULL member set
(``path::qualname`` or ``path::Class.method``) and a non-empty reason
naming the axiom that pins the difference. A stale entry (no current
group with that member set) is reported as a note.

The normalised key erases identifiers but keeps statement order: callee-
identity and flag-identity differences collapse into one group (the
usual determinism / fail-closed divergence), while reordered bodies are
never merge candidates in the first place.

No design-pattern quality score: patterns are judged in review against
devkit/docs/unit_test_spec.md's four questions, not by a scanner.

CLI:
  uv run python devkit/structure_audit.py scan [--json] [--limit N]
  uv run python devkit/structure_audit.py check [--json]
  uv run python devkit/structure_audit.py record
Exit codes: scan/record 0; check 0 = pass / 1 = ratchet violation or
unreadable config; 2 = usage.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

# Canonical warn (#459): this devkit CLI has no scripts/ import surface by
# default, so bootstrap it for the exclusion-config warning face. A partial
# deploy degrades to the fail-open stderr lifeline.
_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
try:
    from kunglao_log import warn  # noqa: E402
except Exception:  # noqa: BLE001 — partial-deploy lifeline
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)


LEG = "structure_audit"
SCOPES = ("scripts", "hooks")
SHARED_MODULES = ("scripts/_common.py", "scripts/kunglao_log.py",
                  "tests/conftest.py")
FILES_MAX_LINES = 800
FUNCTION_MAX_LINES = 50
MIN_FUNCTION_STATEMENTS = 3
#: `main` is the conventional per-CLI entry point, not a reusable helper:
#: a name collision there is expected scaffolding, not a bypass.
GENERIC_HELPER_NAMES = frozenset({"main"})
BASELINE_REL = Path("devkit") / "structure-baseline.json"
EXCLUSIONS_REL = Path("devkit") / "structure-exclusions.yaml"
BASELINE_SCHEMA = "structure-baseline/1"
EXCLUSIONS_SCHEMA = "structure-exclusions/1"
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__",
                       ".gitnexus", ".worktrees"})
WORKSPACE_BUILDER_RE = re.compile(
    r"^\s*def\s+_?(?:ws_factory|make_ws|make_workspace|build_ws"
    r"|build_workspace|ws|workspace|mkws|mk_ws|new_ws)\s*\(",
    re.MULTILINE)


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        return body[1:]
    return body


#: Position/comment/annotation fields that never carry body shape.
_SKIP_FIELDS = frozenset({"lineno", "col_offset", "end_lineno",
                          "end_col_offset", "type_comment", "type_params",
                          "kind"})
#: Per-node fields erased rather than emitted (identity, not shape).
_ERASED_FIELDS = {
    ast.arg: frozenset({"annotation"}),
    ast.FunctionDef: frozenset({"returns", "decorator_list"}),
    ast.AsyncFunctionDef: frozenset({"returns", "decorator_list"}),
    ast.ClassDef: frozenset({"bases", "keywords", "decorator_list"}),
}
#: String-valued fields that are identifiers — normalised to placeholders.
_IDENT_FIELDS = {
    ast.Name: ("id",),
    ast.arg: ("arg",),
    ast.Attribute: ("attr",),
    ast.keyword: ("arg",),
    ast.alias: ("name", "asname"),
    ast.FunctionDef: ("name",),
    ast.AsyncFunctionDef: ("name",),
    ast.ClassDef: ("name",),
    ast.Global: ("names",),
    ast.Nonlocal: ("names",),
    ast.ExceptHandler: ("name",),
    ast.MatchAs: ("name",),
    ast.MatchStar: ("name",),
    ast.MatchMapping: ("rest",),
    ast.MatchClass: ("kwd_attrs",),
}
_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)


def _ident(value) -> str:
    if value is None:
        return "None"
    if isinstance(value, list):
        return "[" + ",".join("_" for _ in value) + "]"
    return "_"


def _normal_form(node) -> str:
    """Canonical string for a body: identifiers, string literals and
    comments erased; statement order, numeric constants and expression
    shape kept (a reordered body is a different structure)."""
    if isinstance(node, list):
        return "[" + ",".join(_normal_form(item) for item in node) + "]"
    if isinstance(node, ast.Constant):
        value = "_" if isinstance(node.value, (str, bytes)) else repr(
            node.value)
        return f"Constant({value})"
    if not isinstance(node, ast.AST):
        return repr(node)
    cls = type(node)
    erased = _ERASED_FIELDS.get(cls, frozenset())
    identifiers = _IDENT_FIELDS.get(cls, ())
    parts: list[str] = []
    for name, value in ast.iter_fields(node):
        if name in _SKIP_FIELDS or name in erased:
            continue
        if name in identifiers:
            parts.append(f"{name}={_ident(value)}")
        elif isinstance(node, _FUNC_NODES) and name == "body":
            parts.append(f"body={_normal_form(_strip_docstring(value))}")
        else:
            parts.append(f"{name}={_normal_form(value)}")
    if isinstance(node, _FUNC_NODES + (ast.ClassDef,)):
        parts.append(f"decorators={len(node.decorator_list)}")
    if isinstance(node, ast.ClassDef):
        parts.append(f"bases={len(node.bases)}")
    return cls.__name__ + "(" + ";".join(parts) + ")"


def _line_count(text: str) -> int:
    return text.count("\n") + (1 if text and not text.endswith("\n") else 0)


def _norm_name(name: str) -> str:
    return name.lstrip("_").lower()


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _iter_py(root: Path, subdirs: tuple[str, ...]) -> list[str]:
    """Prune VCS/dependency/hidden dirs DURING the walk (not after): a
    post-filter still pays `.venv` traversal on a warm checkout."""
    out: list[str] = []
    for sub in subdirs:
        base = root / sub if sub else root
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
    return list(dict.fromkeys(out))


def _module_facts(tree: ast.Module) -> tuple[list[tuple[str, ast.AST]],
                                             set[str]]:
    """One recursive walk: (qualname, node) pairs + imported module stems."""
    found: list[tuple[str, ast.AST]] = []
    modules: set[str] = set()

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                modules.update(name.name.rsplit(".", 1)[-1]
                               for name in child.names)
            elif isinstance(child, ast.ImportFrom) and child.module:
                modules.add(child.module.rsplit(".", 1)[-1])
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                qualname = prefix + child.name
                found.append((qualname, child))
                walk(child, qualname + ".")
            elif isinstance(child, ast.ClassDef):
                walk(child, prefix + child.name + ".")
            else:
                walk(child, prefix)

    walk(tree, "")
    return found, modules


def _function_key(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    body = _strip_docstring(list(fn.body))
    if len(body) < MIN_FUNCTION_STATEMENTS:
        return None
    return hashlib.sha256(_normal_form(body).encode("utf-8")).hexdigest()


def _scan_scope(root: Path) -> tuple[list[dict], list[dict], list[str]]:
    files: list[dict] = []
    records: list[dict] = []
    notes: list[str] = []
    for rel in _iter_py(root, SCOPES):
        text = _read(root / rel)
        if text is None:
            notes.append(f"skip {rel}: unreadable")
            continue
        files.append({"path": rel, "lines": _line_count(text)})
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            notes.append(f"skip {rel}: {exc}")
            continue
        found, imports = _module_facts(tree)
        for qualname, fn in found:
            records.append({
                "path": rel,
                "qualname": qualname,
                "name": qualname.rsplit(".", 1)[-1],
                "line": fn.lineno,
                "lines": (fn.end_lineno or fn.lineno) - fn.lineno + 1,
                "key": _function_key(fn),
                "imports": imports,
            })
    return files, records, notes


def _shared_helpers(root: Path) -> dict[str, tuple[str, str]]:
    helpers: dict[str, tuple[str, str]] = {}
    for rel in SHARED_MODULES:
        text = _read(root / rel)
        if text is None:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = _norm_name(node.name)
                if name in GENERIC_HELPER_NAMES:
                    continue
                helpers.setdefault(name, (rel, node.name))
    return helpers


def _maintainability(files: list[dict],
                     records: list[dict]) -> dict[str, list[dict]]:
    oversized_files = [
        {"path": f["path"], "lines": f["lines"], "limit": FILES_MAX_LINES,
         "multiple": round(f["lines"] / FILES_MAX_LINES, 3)}
        for f in files if f["lines"] > FILES_MAX_LINES]
    oversized_functions = [
        {"path": r["path"], "symbol": r["qualname"], "line": r["line"],
         "lines": r["lines"], "limit": FUNCTION_MAX_LINES,
         "multiple": round(r["lines"] / FUNCTION_MAX_LINES, 3)}
        for r in records if r["lines"] > FUNCTION_MAX_LINES]
    oversized_files.sort(key=lambda f: (-f["lines"], f["path"]))
    oversized_functions.sort(key=lambda f: (-f["lines"], f["path"],
                                            f["line"]))
    return {"files": oversized_files, "functions": oversized_functions}


def _canonical_reason(members: list[dict],
                      helpers: dict[str, tuple[str, str]]) -> str:
    for member in members:
        if member["path"] in SHARED_MODULES:
            return (f"group contains {member['name']} defined in shared "
                    f"module {member['path']}")
    for member in members:
        hit = helpers.get(_norm_name(member["name"]))
        if hit and Path(hit[0]).stem in member["imports"]:
            return (f"{member['path']} redefines {hit[1]} from {hit[0]} "
                    f"(shared module already imported)")
    return ""


def _redefinitions(records: list[dict],
                   helpers: dict[str, tuple[str, str]],
                   covered: set[str]) -> list[dict]:
    out: list[dict] = []
    for record in records:
        if record["path"] in SHARED_MODULES:
            continue
        location = f"{record['path']}::{record['qualname']}"
        if location in covered:
            continue
        hit = helpers.get(_norm_name(record["name"]))
        if not hit:
            continue
        reason = f"redefines {hit[1]} from {hit[0]}"
        if Path(hit[0]).stem in record["imports"]:
            reason += " (shared module already imported)"
        out.append({"kind": "redefinition", "members": [location],
                    "canonical_bypass": True, "reason": reason,
                    "name": hit[1]})
    return out


def _reuse(records: list[dict], helpers: dict[str, tuple[str, str]],
           exclusions: list[dict]) -> dict:
    by_key: dict[str, list[dict]] = {}
    for record in records:
        if record["key"]:
            by_key.setdefault(record["key"], []).append(record)
    excluded_by_set = {frozenset(e["members"]): e for e in exclusions}
    ranked: list[dict] = []
    excluded: list[dict] = []
    covered: set[str] = set()
    all_sets: set[frozenset[str]] = set()
    for members in by_key.values():
        if len(members) < 2:
            continue
        locations = sorted(f"{m['path']}::{m['qualname']}" for m in members)
        key = frozenset(locations)
        all_sets.add(key)
        covered.update(locations)
        entry = {"kind": "duplicate_group", "members": locations,
                 "canonical_bypass": False, "reason": ""}
        reason = _canonical_reason(members, helpers)
        if reason:
            entry["canonical_bypass"] = True
            entry["reason"] = reason
        hit = excluded_by_set.get(key)
        if hit:
            excluded.append({"kind": "duplicate_group", "members": locations,
                             "canonical_bypass": entry["canonical_bypass"],
                             "id": hit["id"], "reason": hit["reason"]})
        else:
            ranked.append(entry)
    ranked.extend(_redefinitions(records, helpers, covered))
    ranked = _rank(ranked)
    stale = sorted(e["id"] for e in exclusions
                   if frozenset(e["members"]) not in all_sets)
    return {"ranked": ranked, "excluded": excluded, "stale_exclusions": stale}


def _rank(entries: list[dict]) -> list[dict]:
    groups = [e for e in entries
              if e["kind"] == "duplicate_group" and e["canonical_bypass"]]
    redefs = [e for e in entries if e["kind"] == "redefinition"]
    plain = [e for e in entries
             if e["kind"] == "duplicate_group" and not e["canonical_bypass"]]
    groups.sort(key=lambda e: (-len(e["members"]), e["members"]))
    redefs.sort(key=lambda e: e["members"])
    plain.sort(key=lambda e: (-len(e["members"]), e["members"]))
    return groups + redefs + plain


def _boilerplate(root: Path) -> dict:
    preamble = 0
    for rel in _iter_py(root, ("",)):
        text = _read(root / rel)
        if text and "sys.path.insert" in text:
            preamble += 1
    builders = 0
    for rel in _iter_py(root, ("tests",)):
        text = _read(root / rel)
        if text and WORKSPACE_BUILDER_RE.search(text):
            builders += 1
    return {"sys_path_preamble_files": preamble,
            "workspace_builder_files": builders,
            "note": "measurement only — dedup is scheduled work"}


def _load_exclusions(root: Path) -> tuple[list[dict], list[str]]:
    path = root / EXCLUSIONS_REL
    if not path.is_file():
        return [], []
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        return [], [f"exclusions unreadable: {exc}"]
    if not isinstance(doc, dict) or doc.get("schema") != EXCLUSIONS_SCHEMA:
        return [], [f"exclusions schema is not {EXCLUSIONS_SCHEMA}"]
    entries: list[dict] = []
    errors: list[str] = []
    for index, entry in enumerate(doc.get("exclusions") or []):
        if not isinstance(entry, dict):
            errors.append(f"exclusion #{index}: not a mapping")
            continue
        ident = str(entry.get("id") or f"exclusion-{index}")
        members = entry.get("members")
        reason = entry.get("reason")
        if (not isinstance(members, list) or len(members) < 2
                or not all(isinstance(m, str) and "::" in m
                           for m in members)):
            errors.append(f"exclusion {ident!r}: members must list >=2 "
                          "path::qualname entries")
            continue
        if not isinstance(reason, str) or not reason.strip():
            errors.append(f"exclusion {ident!r}: a non-empty axiom reason "
                          "is required")
            continue
        entries.append({"id": ident, "members": sorted(members),
                        "reason": reason.strip()})
    return entries, errors


def _analyze(root: Path) -> dict:
    files, records, notes = _scan_scope(root)
    exclusions, exclusion_errors = _load_exclusions(root)
    maintainability = _maintainability(files, records)
    reuse = _reuse(records, _shared_helpers(root), exclusions)
    notes.extend(f"stale exclusion: {ident}" for ident in
                 reuse["stale_exclusions"])
    counts = {
        "files_measured": len(files),
        "functions_measured": len(records),
        "functions_keyed": sum(1 for r in records if r["key"]),
        "files_over_limit": len(maintainability["files"]),
        "functions_over_limit": len(maintainability["functions"]),
        "duplicate_groups": sum(1 for e in reuse["ranked"]
                                if e["kind"] == "duplicate_group"),
        "canonical_bypass_groups": sum(
            1 for e in reuse["ranked"] if e["kind"] == "duplicate_group"
            and e["canonical_bypass"]),
        "redefinitions": sum(1 for e in reuse["ranked"]
                             if e["kind"] == "redefinition"),
        "excluded_groups": len(reuse["excluded"]),
    }
    return {
        "leg": LEG,
        "scopes": list(SCOPES),
        "limits": {"file_lines": FILES_MAX_LINES,
                   "function_lines": FUNCTION_MAX_LINES},
        "counts": counts,
        "maintainability": maintainability,
        "reuse": reuse,
        "boilerplate": _boilerplate(root),
        "notes": notes,
        "exclusion_errors": exclusion_errors,
    }


def _load_baseline(root: Path) -> tuple[dict | None, str]:
    path = root / BASELINE_REL
    if not path.is_file():
        return None, (f"no structure baseline at {BASELINE_REL} — record "
                      "one: uv run python devkit/structure_audit.py record")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"structure baseline unreadable: {exc}"
    if not isinstance(doc, dict) or doc.get("schema") != BASELINE_SCHEMA:
        return None, f"structure baseline schema is not {BASELINE_SCHEMA}"
    return doc, ""


def _ratchet_maintainability(report: dict, baseline: dict,
                             violations: list[dict],
                             notes: list[str]) -> None:
    recorded_files = baseline.get("maintainability", {}).get("files", {})
    for item in report["maintainability"]["files"]:
        recorded = recorded_files.get(item["path"])
        if recorded is None:
            violations.append({"kind": "new_oversized_file", "detail": (
                f"NEW oversized file: {item['path']} is {item['lines']} "
                f"lines ({item['multiple']}x the {item['limit']} limit)")})
        elif item["lines"] > recorded:
            violations.append({"kind": "grew_oversized_file", "detail": (
                f"GREW oversized file: {item['path']} is {item['lines']} "
                f"lines (baseline {recorded})")})
        elif item["lines"] < recorded:
            notes.append(f"shrunk: {item['path']} {recorded}->{item['lines']} "
                         "lines — re-record the baseline")
    current_files = {item["path"]
                     for item in report["maintainability"]["files"]}
    for path in sorted(set(recorded_files) - current_files):
        notes.append(f"baseline entry no longer over the limit: {path} — "
                     "re-record the baseline")
    recorded_fns = baseline.get("maintainability", {}).get("functions", {})
    for item in report["maintainability"]["functions"]:
        location = f"{item['path']}::{item['symbol']}"
        recorded = recorded_fns.get(location)
        if recorded is None:
            violations.append({"kind": "new_oversized_function", "detail": (
                f"NEW oversized function: {location} is {item['lines']} "
                f"lines ({item['multiple']}x the {item['limit']} limit)")})
        elif item["lines"] > recorded:
            violations.append({"kind": "grew_oversized_function", "detail": (
                f"GREW oversized function: {location} is {item['lines']} "
                f"lines (baseline {recorded})")})
        elif item["lines"] < recorded:
            notes.append(f"shrunk: {location} {recorded}->{item['lines']} "
                         "lines — re-record the baseline")
    current_fns = {f"{item['path']}::{item['symbol']}"
                   for item in report["maintainability"]["functions"]}
    for location in sorted(set(recorded_fns) - current_fns):
        notes.append(f"baseline entry no longer over the limit: {location} "
                     "— re-record the baseline")


def _ratchet_reuse(report: dict, baseline: dict, violations: list[dict],
                   notes: list[str]) -> None:
    reuse = baseline.get("reuse", {})
    baseline_groups = [set(group) for group in
                       reuse.get("duplicate_groups", [])]
    for entry in report["reuse"]["ranked"]:
        if entry["kind"] != "duplicate_group":
            continue
        current = set(entry["members"])
        if any(current <= known for known in baseline_groups):
            continue
        grown_from = [known for known in baseline_groups if known < current]
        if grown_from:
            known = max(grown_from, key=len)
            added = sorted(current - known)
            violations.append({"kind": "duplicate_group_grew", "detail": (
                "DUPLICATE group gained members: "
                + ", ".join(added))})
        else:
            violations.append({"kind": "new_duplicate_group", "detail": (
                "NEW duplicate group: " + ", ".join(sorted(current)))})
    current_groups = [set(e["members"]) for e in report["reuse"]["ranked"]
                      if e["kind"] == "duplicate_group"]
    for known in baseline_groups:
        if not any(current <= known for current in current_groups):
            notes.append("baseline duplicate group no longer detected ("
                         + ", ".join(sorted(known))
                         + ") — re-record the baseline")
    known_redefs = set(reuse.get("redefinitions", []))
    current_redefs = {member for entry in report["reuse"]["ranked"]
                      if entry["kind"] == "redefinition"
                      for member in entry["members"]}
    for location in sorted(current_redefs - known_redefs):
        violations.append({"kind": "new_redefinition", "detail": (
            f"NEW canonical redefinition: {location}")})
    for location in sorted(known_redefs - current_redefs):
        notes.append(f"baseline redefinition no longer detected: {location} "
                     "— re-record the baseline")


def _ratchet(report: dict, baseline: dict) -> tuple[list[dict], list[str]]:
    violations: list[dict] = []
    notes: list[str] = []
    _ratchet_maintainability(report, baseline, violations, notes)
    _ratchet_reuse(report, baseline, violations, notes)
    return violations, notes


def _baseline_doc(report: dict) -> dict:
    return {
        "schema": BASELINE_SCHEMA,
        "policy": ("ratchet: a violation absent from this ledger, or above "
                   "its recorded measure, fails; shrinking is reported but "
                   "never fails; re-record deliberately after burn-down"),
        "limits": {"file_lines": FILES_MAX_LINES,
                   "function_lines": FUNCTION_MAX_LINES},
        "maintainability": {
            "files": {item["path"]: item["lines"]
                      for item in report["maintainability"]["files"]},
            "functions": {
                f"{item['path']}::{item['symbol']}": item["lines"]
                for item in report["maintainability"]["functions"]},
        },
        "reuse": {
            "duplicate_groups": [
                sorted(entry["members"])
                for entry in report["reuse"]["ranked"]
                if entry["kind"] == "duplicate_group"],
            "redefinitions": sorted(
                member for entry in report["reuse"]["ranked"]
                if entry["kind"] == "redefinition"
                for member in entry["members"]),
        },
    }


def _print_ranked(report: dict, limit: int) -> None:
    maintainability = report["maintainability"]
    print("  maintainability (ranked by multiple-of-limit):")
    for item in maintainability["files"][:limit or None]:
        print(f"    FILE {item['multiple']}x {item['lines']} lines "
              f"{item['path']}")
    for item in maintainability["functions"][:limit or None]:
        print(f"    FUNC {item['multiple']}x {item['lines']} lines "
              f"{item['path']}::{item['symbol']}")
    print("  reuse (canonical-bypass first, then redefinitions, then "
          "plain duplicates):")
    for entry in report["reuse"]["ranked"][:limit or None]:
        tag = ("CANONICAL " if entry["canonical_bypass"] else "DUPLICATE ")
        if entry["kind"] == "redefinition":
            tag = "REDEFINE "
        reason = f" — {entry['reason']}" if entry["reason"] else ""
        print(f"    {tag}{', '.join(entry['members'])}{reason}")
    for entry in report["reuse"]["excluded"]:
        print(f"    EXCLUDED {', '.join(entry['members'])} — {entry['reason']}")
    boiler = report["boilerplate"]
    print(f"  boilerplate (measurement only): sys.path preamble "
          f"{boiler['sys_path_preamble_files']} files; workspace builders "
          f"{boiler['workspace_builder_files']} test files")


def _print_summary(report: dict) -> None:
    counts = report["counts"]
    print(f"  [observe] maintainability: {counts['files_over_limit']} files "
          f"> {FILES_MAX_LINES}, {counts['functions_over_limit']} functions "
          f"> {FUNCTION_MAX_LINES} (of {counts['files_measured']} files / "
          f"{counts['functions_measured']} functions)")
    print(f"  [observe] reuse: {counts['duplicate_groups']} duplicate groups "
          f"({counts['canonical_bypass_groups']} canonical-bypass), "
          f"{counts['redefinitions']} canonical redefinitions, "
          f"{counts['excluded_groups']} axiom-pinned exclusion(s)")


def _emit_notes(notes: list[str]) -> None:
    for note in notes:
        print(f"  [note] {note}", file=sys.stderr)


def scan(root: Path, as_json: bool = False, limit: int = 10) -> int:
    report = _analyze(root)
    for error in report["exclusion_errors"]:
        warn("structure_audit.exclusions", error)
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        _emit_notes(report["notes"])
        return 0
    print(f"structure audit: repo={root} scopes={','.join(SCOPES)}")
    _print_summary(report)
    _print_ranked(report, limit)
    _emit_notes(report["notes"])
    print("summary: report-only — nothing written, no score")
    return 0


def check(root: Path, verbose: bool = True, as_json: bool = False) -> int:
    report = _analyze(root)
    if report["exclusion_errors"]:
        for error in report["exclusion_errors"]:
            print(f"  [fail] {error}", file=sys.stderr)
        return 1
    baseline, error = _load_baseline(root)
    if error:
        print(f"  [fail] {error}", file=sys.stderr)
        return 1
    violations, notes = _ratchet(report, baseline)
    if as_json:
        payload = dict(report)
        payload["ratchet"] = {
            "status": "fail" if violations else "pass",
            "violations": violations,
            "notes": notes,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 1 if violations else 0
    if verbose:
        _print_summary(report)
        _print_ranked(report, 5)
    for violation in violations:
        print(f"  [fail] {violation['detail']}")
    for note in notes:
        print(f"  [note] {note}")
    if violations:
        print(f"  [fail] structure ratchet: {len(violations)} new "
              "violation(s) — fix them, or re-record deliberately if the "
              "debt is accepted")
        return 1
    print("  [ok] structure ratchet: no new violations beyond the baseline")
    return 0


def record(root: Path) -> int:
    report = _analyze(root)
    if report["exclusion_errors"]:
        for error in report["exclusion_errors"]:
            print(f"  [fail] {error}", file=sys.stderr)
        return 1
    path = root / BASELINE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_baseline_doc(report), indent=2, sort_keys=True,
                   ensure_ascii=False) + "\n", encoding="utf-8")
    counts = report["counts"]
    print(f"structure baseline recorded: {path} "
          f"({counts['files_over_limit']} files, "
          f"{counts['functions_over_limit']} functions, "
          f"{counts['duplicate_groups']} duplicate groups, "
          f"{counts['redefinitions']} redefinitions)")
    return 0


def _repo_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    result = subprocess.run(
        ["git", "-C", str(start), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True)
    if result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip())
    return start


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="structure_audit",
        description="maintainability + reuse audit (report-only)")
    parser.add_argument("--root", type=Path, default=None,
                        help="repo root (default: git toplevel of cwd)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    # --root is accepted on either side of the subcommand (SUPPRESS keeps
    # the subparser default from clobbering a pre-subcommand value).
    scan_parser = sub.add_parser("scan", help="report both axes; writes nothing")
    scan_parser.add_argument("--root", type=Path, default=argparse.SUPPRESS)
    scan_parser.add_argument("--json", action="store_true", dest="as_json")
    scan_parser.add_argument("--limit", type=int, default=10,
                             help="ranked rows per axis (0 = all)")
    check_parser = sub.add_parser(
        "check", help="ratchet: fail on new violations only")
    check_parser.add_argument("--root", type=Path, default=argparse.SUPPRESS)
    check_parser.add_argument("--json", action="store_true", dest="as_json")
    record_parser = sub.add_parser(
        "record", help="rewrite the structure baseline ledger")
    record_parser.add_argument("--root", type=Path, default=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root = args.root or _repo_root()
    if args.cmd == "scan":
        return scan(root, args.as_json, args.limit)
    if args.cmd == "check":
        return check(root, verbose=not args.as_json, as_json=args.as_json)
    if args.cmd == "record":
        return record(root)
    return 2


if __name__ == "__main__":
    sys.exit(main())
