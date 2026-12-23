#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""instruction_refs.py — retirement scan for the instruction surfaces.

skills/, agents/ and references/ teach an operator which scripts to run
and which capabilities exist. A pointer that resolves to nothing, or a
name the retirement registry marks deprecated, is a teaching defect: the
instruction outlives its subject.

Rules (mechanical, markdown-only):
  missing_script   a backticked scripts/ or hooks/ *.py path absent from
                   the scanned tree;
  deprecated_ref   a backticked *.py token whose module source declares
                   module-level DEPRECATED = True;
  retired_skill    a whole-token occurrence of a name in the skill
                   tombstone registry (devkit/skill-tombstones.jsonl,
                   one JSON row per line carrying a "skill" field).

A line carrying explicit absence wording ("never shipped", "removed
in", "retired", ...) states the absence on purpose and is not a defect.
The registry is optional: its absence is not a claim that no skill has
been retired, and the pointer rules still run.

CLI:
    uv run python devkit/instruction_refs.py [--repo PATH] [--json]
        [--tombstones FILE]
Exit codes: 0 = clean; 1 = findings; 2 = usage or unreadable registry.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

INSTRUCTION_DIRS = ("skills", "agents", "references")
CODE_ROOTS = ("scripts", "hooks", "experiments")
DEFAULT_TOMBSTONES_REL = Path("devkit") / "skill-tombstones.jsonl"

BACKTICK_RE = re.compile(r"`([^`\n]+)`")
SCRIPT_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])((?:scripts|hooks)/[A-Za-z0-9_./-]+\.py)")
PY_TOKEN_RE = re.compile(r"[A-Za-z0-9_./-]+\.py")
PLACEHOLDER_CHARS = frozenset("<>*{}$ ")
TOMBSTONE_RE = re.compile(
    r"never shipped|removed in|has been removed|was removed|retired"
    r"|deleted in|no longer exists|no longer shipped|historical mention",
    re.IGNORECASE)


def _declares_deprecated(tree: ast.Module) -> bool:
    """True when the module sets DEPRECATED = True at module level.

    Module-level assignments only: a prose line inside a docstring that
    merely spells the assignment must not register a deprecation.
    """
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "DEPRECATED"
                and isinstance(node.value, ast.Constant)
                and node.value.value is True):
            return True
    return False


def deprecated_modules(root: Path) -> dict[str, str]:
    """stem -> repository-relative path for every DEPRECATED module."""
    found: dict[str, str] = {}
    for base in CODE_ROOTS:
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            try:
                tree = ast.parse(
                    path.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            if _declares_deprecated(tree):
                found[path.stem] = path.relative_to(root).as_posix()
    return found


def _instruction_files(root: Path) -> list[Path]:
    files = set()
    for base in INSTRUCTION_DIRS:
        directory = root / base
        if directory.is_dir():
            files.update(p for p in directory.rglob("*.md") if p.is_file())
    return sorted(files)


def _inline_tokens(line: str) -> list[str]:
    return [token.strip() for token in BACKTICK_RE.findall(line)]


def _reference_paths(tokens: list[str]) -> list[str]:
    """scripts/ and hooks/ *.py paths named inside inline code."""
    out: list[str] = []
    for token in tokens:
        if any(ch in token for ch in PLACEHOLDER_CHARS):
            continue
        out.extend(m.group(1) for m in SCRIPT_PATH_RE.finditer(token))
    return out


def _python_tokens(tokens: list[str]) -> list[str]:
    """Every *.py token in inline code (path-qualified or bare)."""
    out: list[str] = []
    for token in tokens:
        if any(ch in token for ch in PLACEHOLDER_CHARS):
            continue
        out.extend(PY_TOKEN_RE.findall(token))
    return out


def load_tombstones(path: Path) -> list[str]:
    """Skill names from a JSONL tombstone registry (rows carry "skill")."""
    if not path.is_file():
        return []
    names: list[str] = []
    for lineno, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{path}:{lineno}: tombstone row is not JSON ({exc})") from exc
        if not isinstance(row, dict) or not isinstance(row.get("skill"), str):
            raise ValueError(
                f"{path}:{lineno}: tombstone row needs a string 'skill' "
                f"field")
        if row["skill"].strip():
            names.append(row["skill"].strip())
    return names


def _retired_hits(line: str, retired_skills: list[str]) -> list[str]:
    hits: list[str] = []
    for name in retired_skills:
        pattern = (r"(?<![A-Za-z0-9_-])" + re.escape(name)
                   + r"(?![A-Za-z0-9_-])")
        if re.search(pattern, line):
            hits.append(name)
    return hits


def _line_findings(line: str, root: Path, deprecated: dict[str, str],
                   retired_skills: list[str]) -> list[tuple[str, str, str]]:
    """(kind, token, detail) for one line; tombstone wording is intent."""
    if TOMBSTONE_RE.search(line):
        return []
    tokens = _inline_tokens(line)
    out: list[tuple[str, str, str]] = []
    for rel in _reference_paths(tokens):
        if not (root / rel).is_file():
            out.append(("missing_script", rel,
                        "referenced script does not exist in the tree"))
    for token in _python_tokens(tokens):
        stem = Path(token).stem
        if stem in deprecated:
            out.append(("deprecated_ref", stem,
                        f"module is marked DEPRECATED ({deprecated[stem]})"))
    for name in _retired_hits(line, retired_skills):
        out.append(("retired_skill", name,
                    "skill name is tombstoned"))
    return out


def scan(root: Path, retired_skills: "list[str] | None" = None,
         tombstones_path: Path | None = None) -> dict:
    """Run the three instruction rules over the tree at ``root``."""
    root = Path(root)
    deprecated = deprecated_modules(root)
    if retired_skills is None:
        registry = (Path(tombstones_path) if tombstones_path is not None
                    else root / DEFAULT_TOMBSTONES_REL)
        retired_skills = load_tombstones(registry)
    findings: set[str] = set()
    details: list[dict] = []
    files = _instruction_files(root)
    for path in files:
        rel = path.relative_to(root).as_posix()
        lines = path.read_text(
            encoding="utf-8", errors="replace").splitlines()
        for lineno, line in enumerate(lines, 1):
            for kind, token, reason in _line_findings(
                    line, root, deprecated, retired_skills):
                findings.add(f"{kind}:{rel}:{token}")
                details.append({"kind": kind, "file": rel, "line": lineno,
                                "token": token, "reason": reason})
    return {
        "ok": not findings,
        "findings": sorted(findings),
        "details": details,
        "scanned_files": len(files),
        "deprecated_modules": sorted(deprecated),
        "retired_skills": sorted(set(retired_skills)),
    }


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(
        description="retirement scan for skills/, agents/, references/")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--tombstones", type=Path, default=None,
                        help=f"JSONL registry (default: "
                             f"{DEFAULT_TOMBSTONES_REL})")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = scan(Path(args.repo).resolve(),
                      tombstones_path=args.tombstones)
    except (OSError, ValueError) as exc:
        print(f"instruction_refs: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for detail in result["details"]:
            print(f"{detail['kind'].upper()}: {detail['file']}:"
                  f"{detail['line']} {detail['token']} "
                  f"({detail['reason']})")
        verdict = "clean" if result["ok"] else "findings present"
        print(f"instruction_refs: {verdict}; "
              f"{result['scanned_files']} file(s), "
              f"{len(result['findings'])} finding(s)")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
