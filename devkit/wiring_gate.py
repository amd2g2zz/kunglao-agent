#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wiring_gate.py — wiring reachability for NEW public scripts/hooks symbols.

The gate reconciles the "built but never called" pathology mechanically:
every NEW public top-level function/class added to ``scripts/`` or
``hooks/`` relative to the diff base must have a caller chain reaching a
declared production entrypoint. Callers under ``tests/``,
``scripts/e2e/``, ``experiments/`` and ``scripts/mock_round_harness.py``
do not count — a mechanism exercised only by harnesses is not wired.

Diff base resolution (first match wins):
  * staged diff present (or ``--staged``): base = HEAD, current = index
    (the pre-commit posture);
  * ``--base REF``;
  * ``git merge-base origin/dev HEAD``.
When no base resolves the check is UNVERIFIABLE: the canonical ``warn()``
records the skip and the gate passes — never a silent pass (the warning
names the reason and the remedy). The base override is a CLI flag, not a
runtime switch: the semantics are devkit-only and do not belong in the
product switch registry.

Production entrypoints (declared):
  * ``scripts/event_loop.py``, ``scripts/kunglao-init.py``,
    ``scripts/decide_face.py``, ``scripts/settle_round_credit.py``;
  * every ``hooks/*.py`` file (hooks execute as scripts);
  * any other ``scripts/*.py`` file carrying an ``if __name__ ==
    "__main__"`` guard (a CLI face).

Runtime-dispatched surfaces (action maps, registry tables) have no static
caller. They ride ``devkit/wiring-allowlist.json``; every entry needs a
non-empty rationale and an issue reference. A malformed entry fails the
gate (an exemption ledger that cannot be audited is not an exemption).

CLI:
  uv run python devkit/wiring_gate.py check [--root PATH] [--base REF]
      [--staged] [--allowlist PATH]

Exit codes: 0 = pass (including the recorded unverifiable WARN);
1 = a new symbol is unwired or the allowlist is malformed; 2 = usage.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# Canonical warn (#459): devkit may import scripts/ (never the reverse), so
# the degrade notice goes through the ONE warn implementation. A partial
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


SCOPES = ("scripts", "hooks")
EXPLICIT_ENTRYPOINTS = frozenset({
    "scripts/event_loop.py",
    "scripts/kunglao-init.py",
    "scripts/decide_face.py",
    "scripts/settle_round_credit.py",
})
NON_PRODUCTION_PREFIXES = ("tests/", "scripts/e2e/", "experiments/")
NON_PRODUCTION_FILES = frozenset({"scripts/mock_round_harness.py"})
ALLOWLIST_REL = Path("devkit") / "wiring-allowlist.json"
ALLOWLIST_SCHEMA = "wiring-allowlist/1"
SKIP_DIRS = frozenset({".git", ".venv", "node_modules", "__pycache__",
                       ".gitnexus", ".worktrees"})
ISSUE_REF_RE = re.compile(r"#[0-9]+")


@dataclass(frozen=True)
class ChangedFile:
    status: str
    path: str
    old_path: str | None


@dataclass(frozen=True)
class DiffPlan:
    mode: str            # "staged" | "ref" | "unresolved"
    base: str            # commit-ish for ref mode; "HEAD" for staged mode
    changed: tuple[ChangedFile, ...]
    reason: str


@dataclass
class CallGraph:
    callers_by_name: dict[str, set[tuple[str, str]]]
    entry_files: set[str]


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True, text=True, timeout=120, errors="replace")


def _repo_root(start: Path | None = None) -> Path:
    start = (start or Path.cwd()).resolve()
    r = _git(start, "rev-parse", "--show-toplevel")
    if r.returncode == 0 and r.stdout.strip():
        return Path(r.stdout.strip())
    return start


def _in_scope(rel: str) -> bool:
    return (rel.endswith(".py")
            and any(rel.startswith(scope + "/") for scope in SCOPES))


def _is_production(rel: str) -> bool:
    if rel in NON_PRODUCTION_FILES:
        return False
    return not any(rel.startswith(prefix)
                   for prefix in NON_PRODUCTION_PREFIXES)


def _parse_name_status(text: str) -> list[ChangedFile]:
    changed: list[ChangedFile] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0][:1]
        if status in ("R", "C") and len(parts) >= 3:
            changed.append(ChangedFile(status, parts[2], parts[1]))
        elif len(parts) >= 2:
            changed.append(ChangedFile(status, parts[1], parts[1]))
    return changed


def resolve_diff(root: Path, base_ref: str | None = None,
                 staged: bool | None = None) -> DiffPlan:
    """Resolve the diff base and the changed-file list (see module doc)."""
    if staged is None:
        cached = _git(root, "diff", "--cached", "--name-status", "-M")
        staged = cached.returncode == 0 and bool(cached.stdout.strip())
    if staged:
        cached = _git(root, "diff", "--cached", "--name-status", "-M")
        if cached.returncode != 0:
            return DiffPlan("unresolved", "", (),
                            "git diff --cached failed (not a git tree?)")
        return DiffPlan("staged", "HEAD",
                        tuple(_parse_name_status(cached.stdout)), "")

    ref = (base_ref or "").strip()
    if ref:
        probe = _git(root, "rev-parse", "--verify", "--quiet",
                     ref + "^{commit}")
        if probe.returncode != 0:
            return DiffPlan("unresolved", "", (),
                            f"diff base {ref!r} does not resolve to a commit")
    else:
        merge_base = _git(root, "merge-base", "origin/dev", "HEAD")
        if merge_base.returncode != 0:
            return DiffPlan(
                "unresolved", "", (),
                "git merge-base origin/dev HEAD failed (origin/dev missing?)")
        ref = merge_base.stdout.strip()

    diff = _git(root, "diff", "--name-status", "-M", ref)
    if diff.returncode != 0:
        return DiffPlan("unresolved", "", (),
                        f"git diff {ref} failed: {diff.stderr.strip()}")
    changed = _parse_name_status(diff.stdout)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard")
    if untracked.returncode == 0:
        known = {c.path for c in changed}
        for path in untracked.stdout.splitlines():
            if path and path not in known:
                changed.append(ChangedFile("A", path, None))
    return DiffPlan("ref", ref, tuple(changed), "")


def _current_text(root: Path, plan: DiffPlan, rel: str) -> str | None:
    if plan.mode == "staged":
        r = _git(root, "show", ":" + rel)
        return r.stdout if r.returncode == 0 else None
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _base_text(root: Path, plan: DiffPlan,
               old_path: str | None) -> str | None:
    if not old_path:
        return None
    ref = plan.base
    if plan.mode == "staged":
        ref = "HEAD"
    r = _git(root, "show", f"{ref}:{old_path}")
    return r.stdout if r.returncode == 0 else None


def _top_level_public(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                found[node.name] = "function"
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                found[node.name] = "class"
    return found


def _has_main_guard(tree: ast.Module) -> bool:
    for node in tree.body:
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not isinstance(test, ast.Compare):
            continue
        left = test.left
        if not (isinstance(left, ast.Name) and left.id == "__name__"):
            continue
        for comparator in test.comparators:
            if (isinstance(comparator, ast.Constant)
                    and comparator.value == "__main__"):
                return True
    return False


def collect_new_symbols(root: Path, plan: DiffPlan
                        ) -> tuple[list[dict], list[str]]:
    """Public top-level names present now and absent from the base."""
    symbols: list[dict] = []
    notes: list[str] = []
    for change in plan.changed:
        if not _in_scope(change.path):
            continue
        current = _current_text(root, plan, change.path)
        if current is None:
            notes.append(f"skip {change.path}: current content unreadable")
            continue
        try:
            current_tree = ast.parse(current)
        except SyntaxError as exc:
            notes.append(f"skip {change.path}: {exc}")
            continue
        current_public = _top_level_public(current_tree)
        base_public: dict[str, str] = {}
        if change.status != "A":
            base = _base_text(root, plan, change.old_path)
            if base is not None:
                try:
                    base_public = _top_level_public(ast.parse(base))
                except SyntaxError:
                    notes.append(f"{change.path}: base version unparseable — "
                                 "treating every symbol as new")
        for name in sorted(set(current_public) - set(base_public)):
            symbols.append({"path": change.path, "name": name,
                            "kind": current_public[name]})
    return symbols, notes


def _import_aliases(tree: ast.Module) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name.rsplit(".", 1)[-1]
    return aliases


def _callee_name(func: ast.expr, aliases: dict[str, str]) -> str | None:
    if isinstance(func, ast.Name):
        return aliases.get(func.id, func.id)
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _collect_calls(node: ast.AST, caller: tuple[str, str],
                   graph: CallGraph, aliases: dict[str, str],
                   skip_defs: bool = False) -> None:
    for child in ast.iter_child_nodes(node):
        if skip_defs and isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(child, ast.Import):
            for alias in child.names:
                module = alias.name.rsplit(".", 1)[-1]
                graph.callers_by_name.setdefault(module, set()).add(caller)
        elif isinstance(child, ast.ImportFrom) and child.module:
            module = child.module.rsplit(".", 1)[-1]
            graph.callers_by_name.setdefault(module, set()).add(caller)
        if isinstance(child, ast.Call):
            name = _callee_name(child.func, aliases)
            if name:
                graph.callers_by_name.setdefault(name, set()).add(caller)
        _collect_calls(child, caller, graph, aliases, skip_defs=skip_defs)


def _scan_body(body: list[ast.stmt], prefix: str, rel: str,
               graph: CallGraph, aliases: dict[str, str]) -> None:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qualname = prefix + node.name
            _collect_calls(node, (rel, qualname), graph, aliases,
                           skip_defs=True)
            _scan_body(node.body, qualname + ".", rel, graph, aliases)
        elif isinstance(node, ast.ClassDef):
            qualname = prefix + node.name
            _scan_body(node.body, qualname + ".", rel, graph, aliases)
            _collect_calls(node, (rel, qualname), graph, aliases,
                           skip_defs=True)
        else:
            _collect_calls(node, (rel, "<module>"), graph, aliases)


def _iter_scope_files(root: Path) -> list[str]:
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
                if not name.endswith(".py"):
                    continue
                rel = Path(dirpath, name).relative_to(root).as_posix()
                if _is_production(rel):
                    out.append(rel)
    return out


def _graph_text(root: Path, plan: DiffPlan | None, rel: str) -> str | None:
    """The tree being judged: the index in staged mode, else the working tree."""
    if plan is not None and plan.mode == "staged":
        r = _git(root, "show", ":" + rel)
        if r.returncode == 0:
            return r.stdout
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def build_call_graph(root: Path, notes: list[str] | None = None,
                     plan: DiffPlan | None = None) -> CallGraph:
    graph = CallGraph(callers_by_name={}, entry_files=set())
    for rel in _iter_scope_files(root):
        text = _graph_text(root, plan, rel)
        if text is None:
            if notes is not None:
                notes.append(f"skip {rel}: unreadable")
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            if notes is not None:
                notes.append(f"skip {rel}: {exc}")
            continue
        is_entry = (rel in EXPLICIT_ENTRYPOINTS
                    or rel.startswith("hooks/")
                    or (rel.startswith("scripts/") and _has_main_guard(tree)))
        if is_entry:
            graph.entry_files.add(rel)
        _scan_body(tree.body, "", rel, graph, _import_aliases(tree))
    return graph


def _reaches_entry(name: str, graph: CallGraph) -> tuple[bool, list[str]]:
    direct = sorted(graph.callers_by_name.get(name, set()))
    seen: set[tuple[str, str]] = set()
    frontier = list(direct)
    while frontier:
        node = frontier.pop()
        if node in seen:
            continue
        seen.add(node)
        if node[0] in graph.entry_files:
            return True, sorted({rel for rel, _ in direct})
        qualname = node[1]
        if qualname == "<module>":
            caller_name = Path(node[0]).stem
        else:
            caller_name = qualname.rsplit(".", 1)[-1]
        for caller in graph.callers_by_name.get(caller_name, ()):
            if caller not in seen:
                frontier.append(caller)
    return False, sorted({rel for rel, _ in direct})


def load_allowlist(root: Path, path: str | None = None
                   ) -> tuple[dict[str, dict], list[str]]:
    target = Path(path) if path else root / ALLOWLIST_REL
    if not target.is_file():
        return {}, []
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, [f"allowlist unreadable: {exc}"]
    if not isinstance(doc, dict) or doc.get("schema") != ALLOWLIST_SCHEMA:
        return {}, [f"allowlist schema is not {ALLOWLIST_SCHEMA}"]
    entries = doc.get("entries")
    if not isinstance(entries, list):
        return {}, ["allowlist 'entries' must be a list"]
    allowed: dict[str, dict] = {}
    errors: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            errors.append(f"entry #{index}: not an object")
            continue
        symbol = entry.get("symbol")
        rationale = entry.get("rationale")
        issue = entry.get("issue")
        if not isinstance(symbol, str) or "::" not in symbol:
            errors.append(f"entry #{index}: symbol must be 'path::name'")
        elif not isinstance(rationale, str) or not rationale.strip():
            errors.append(f"entry {symbol!r}: a non-empty rationale is "
                          "required")
        elif not isinstance(issue, str) or not ISSUE_REF_RE.search(issue):
            errors.append(f"entry {symbol!r}: an issue reference is required")
        else:
            allowed[symbol] = entry
    return allowed, errors


def _report_symbols(symbols: list[dict], allowed: dict[str, dict],
                    graph: CallGraph) -> int:
    violations = 0
    for symbol in symbols:
        key = f"{symbol['path']}::{symbol['name']}"
        if key in allowed:
            entry = allowed[key]
            print(f"  [allow] {key} — {entry['rationale']} "
                  f"({entry['issue']})")
            continue
        ok, callers = _reaches_entry(symbol["name"], graph)
        if ok:
            print(f"  [ok] {key} — caller chain reaches a production "
                  "entrypoint")
        else:
            violations += 1
            caller_text = (", ".join(callers) if callers
                           else "no production caller")
            print(f"  [fail] {key} — no production caller chain "
                  f"({caller_text})", file=sys.stderr)
    return violations


def check(root: Path, base_ref: str | None = None,
          staged: bool | None = None, verbose: bool = True,
          allowlist_path: str | None = None) -> int:
    plan = resolve_diff(root, base_ref=base_ref, staged=staged)
    if plan.mode == "unresolved":
        warn("wiring_gate.diff_base",
             f"diff base unresolved ({plan.reason}) — check did not run; "
             "pass --base REF or fetch origin/dev")
        return 0
    notes: list[str] = []
    symbols, symbol_notes = collect_new_symbols(root, plan)
    notes.extend(symbol_notes)
    if verbose:
        shown = plan.base[:12] if plan.base else plan.base
        print(f"  [run] wiring gate: mode={plan.mode} base={shown} "
              f"changed={len(plan.changed)} file(s)")
    if not symbols:
        for note in notes:
            print(f"  [note] {note}", file=sys.stderr)
        if verbose:
            print("  [ok] wiring gate: no new public scripts/hooks symbols")
        return 0
    allowed, allowlist_errors = load_allowlist(root, allowlist_path)
    if allowlist_errors:
        for error in allowlist_errors:
            print(f"  [fail] wiring allowlist: {error}", file=sys.stderr)
        return 1
    graph = build_call_graph(root, notes, plan)
    violations = _report_symbols(symbols, allowed, graph)
    for note in notes:
        print(f"  [note] {note}", file=sys.stderr)
    if violations:
        print(f"  [fail] wiring gate: {violations} new public symbol(s) "
              "unwired — reach a production entrypoint, or add an "
              "allowlist entry with rationale + issue", file=sys.stderr)
        return 1
    print(f"  [ok] wiring gate: {len(symbols)} new public symbol(s), "
          "all wired")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wiring_gate",
        description=("new public scripts/hooks symbols must reach a "
                     "production entrypoint"))
    parser.add_argument("--root", type=Path, default=None,
                        help="repo root (default: git toplevel of cwd)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    check_parser = sub.add_parser("check", help="run the reachability gate")
    check_parser.add_argument("--root", type=Path,
                              default=argparse.SUPPRESS)
    check_parser.add_argument("--base", default=None,
                              help="diff base commit-ish (default: staged "
                                   "diff, then merge-base origin/dev HEAD)")
    check_parser.add_argument("--staged", action="store_true",
                              default=None,
                              help="force the staged-diff base")
    check_parser.add_argument("--allowlist", default=None,
                              help="allowlist path override")
    check_parser.add_argument("--quiet", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    root = args.root or _repo_root()
    if args.cmd == "check":
        return check(root, base_ref=args.base, staged=args.staged,
                     verbose=not args.quiet,
                     allowlist_path=args.allowlist)
    return 2


if __name__ == "__main__":
    sys.exit(main())
