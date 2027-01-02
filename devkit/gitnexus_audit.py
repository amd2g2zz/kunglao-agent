#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gitnexus_audit.py — the GitNexus handoff and acceptance audit face.

Reads a diff (a merge-base range base...head or the staged index),
derives the changed Python symbols from the diff, asks the GitNexus CLI
for each symbol's upstream callers and affected processes, and emits a
blast-radius summary, risk level, behaviour-drift warnings and explicit
degradation verdicts.

Degradation is never silent: an absent runner or index yields
``unavailable``; an index behind the audited HEAD yields ``stale index``
with the safe re-index recommendation; a symbol absent from the index
yields a ``symbol_not_found`` warning. When the audited tree is a linked
worktree without its own index, the audit falls back to the main
checkout's index and keeps reporting staleness against the worktree HEAD.

The audit face is class-based and injectable: ``GitNexusAudit`` takes a
client exposing ``runner_present``, ``impact_probe`` and
``detect_changes_probe`` (the GitNexus CLI adapter). Unit tests inject
fixture clients; no CLI or network call is needed.

CLI:
    uv run python devkit/gitnexus_audit.py audit \\
        [--repo PATH] [--base REF] [--head REF] [--staged] \\
        [--index-root PATH] [--json]

Exit codes: 0 = audit produced (warnings and degradation are data);
2 = usage or unreadable diff input.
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

_GC_DIR = Path(__file__).resolve().parent / "gc"
if str(_GC_DIR) not in sys.path:
    sys.path.insert(0, str(_GC_DIR))

from gitnexus_client import (  # noqa: E402
    RISK_ORDER,
    SAFE_REINDEX,
    GitNexusClient,
)

SCHEMA = "gitnexus-audit/1"
VERDICTS = ("ok", "stale index", "unavailable")
MAX_PROBED_SYMBOLS = 25
GIT_TIMEOUT_S = 30
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
DETECT_RISK_MAP = {
    "NONE": "UNKNOWN", "UNKNOWN": "UNKNOWN", "LOW": "LOW",
    "MEDIUM": "MEDIUM", "HIGH": "HIGH", "CRITICAL": "CRITICAL",
}


def _is_py(path: str) -> bool:
    return str(path).endswith(".py")


class AuditInputError(ValueError):
    """The diff input (repo, base, head) cannot be resolved."""


@dataclass(frozen=True)
class FileChange:
    path: str
    old_path: str
    status: str


@dataclass(frozen=True)
class ChangedSymbol:
    name: str
    qualname: str
    file_path: str
    kind: str
    change: str
    start_line: int
    end_line: int

    @property
    def key(self) -> str:
        return f"{self.file_path}::{self.qualname}"


@dataclass(frozen=True)
class DiffSummary:
    mode: str
    base: str
    base_ref: str
    head: str
    new_rev: str
    changed_files: tuple[str, ...]
    file_changes: tuple[FileChange, ...]
    changed_symbols: tuple[ChangedSymbol, ...]
    notes: tuple[str, ...]


@dataclass(frozen=True)
class Definition:
    name: str
    qualname: str
    kind: str
    start_line: int
    end_line: int


class GitRunner:
    """Bounded, env-stripped git runner rooted at one repository."""

    def __init__(self, repo_root: Path, timeout: int = GIT_TIMEOUT_S) -> None:
        self.repo_root = Path(repo_root)
        self.timeout = timeout

    def run(self, *args: str) -> subprocess.CompletedProcess:
        env = {key: value for key, value in os.environ.items()
               if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
        try:
            return subprocess.run(
                ["git", "-C", str(self.repo_root), *args],
                capture_output=True, text=True, errors="replace",
                timeout=self.timeout, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            return subprocess.CompletedProcess(
                ["git", *args], 1, "", f"{type(exc).__name__}: {exc}")

    def stdout(self, *args: str) -> str:
        proc = self.run(*args)
        return proc.stdout.strip() if proc.returncode == 0 else ""


class IndexLocator:
    """Locate the GitNexus index root for a checkout or linked worktree.

    A linked worktree without its own ``.gitnexus`` falls back to the
    main checkout root derived from git's common directory; the second
    tuple element records whether the fallback was used.
    """

    META_RELS = (".gitnexus/meta.json", ".gitnexus/gitnexus.json")
    RUNNER_REL = ".gitnexus/run.cjs"

    def __init__(self, repo_root: Path, git: GitRunner | None = None) -> None:
        self.repo_root = Path(repo_root)
        self.git = git or GitRunner(self.repo_root)

    def locate(self) -> tuple[Path, bool]:
        if self._has_index(self.repo_root):
            return self.repo_root, False
        main = self._main_checkout_root()
        if main is not None and main != self.repo_root \
                and self._has_index(main):
            return main, True
        return self.repo_root, False

    def _has_index(self, root: Path) -> bool:
        rels = (*self.META_RELS, self.RUNNER_REL)
        return any((root / rel).is_file() for rel in rels)

    def _main_checkout_root(self) -> Path | None:
        common = self.git.stdout("rev-parse", "--git-common-dir")
        if not common:
            return None
        path = Path(common)
        if not path.is_absolute():
            path = (self.repo_root / path).resolve()
        return path.parent if path.name == ".git" else None


class IndexFreshnessProbe:
    """Compare index metadata in the index root with the audited HEAD."""

    def __init__(self, repo_root: Path, index_root: Path, fallback: bool,
                 git: GitRunner | None = None) -> None:
        self.repo_root = Path(repo_root)
        self.index_root = Path(index_root)
        self.fallback = fallback
        self.git = git or GitRunner(self.repo_root)

    def evaluate(self) -> dict:
        head = self.git.stdout("rev-parse", "HEAD")
        indexed, source = self._read_meta()
        base = {
            "indexed_commit": indexed, "head": head, "source": source,
            "behind": None, "index_root": str(self.index_root),
            "head_root": str(self.repo_root), "fallback": self.fallback,
        }
        if not source:
            return {**base, "status": "missing",
                    "label": "missing (no .gitnexus index metadata for this tree)"}
        if not indexed:
            return {**base, "status": "missing",
                    "label": f"missing ({source} carries no lastCommit)"}
        if not head:
            return {**base, "status": "unverifiable",
                    "label": f"unverifiable (no readable HEAD; {source})"}
        short = f"indexed {indexed[:12]}, HEAD {head[:12]}"
        if indexed == head:
            return {**base, "status": "fresh", "behind": 0,
                    "label": f"fresh ({short})"}
        known = self.git.run("cat-file", "-e", f"{indexed}^{{commit}}")
        if known.returncode != 0:
            return {**base, "status": "stale",
                    "label": f"stale ({short}, indexed commit not in this tree)"}
        ancestor = self.git.run("merge-base", "--is-ancestor", indexed, head)
        if ancestor.returncode != 0:
            return {**base, "status": "stale",
                    "label": f"stale ({short}, indexed commit not an ancestor)"}
        count = self.git.stdout("rev-list", "--count", f"{indexed}..{head}")
        behind = int(count) if count.isdigit() else None
        behind_txt = f", behind {behind}" if behind is not None else ""
        return {**base, "status": "stale", "behind": behind,
                "label": f"stale ({short}{behind_txt})"}

    def _read_meta(self) -> tuple[str, str]:
        for rel in IndexLocator.META_RELS:
            path = self.index_root / rel
            if not path.is_file():
                continue
            try:
                loaded = json.loads(
                    path.read_text(encoding="utf-8", errors="replace"))
            except (OSError, ValueError):
                return "", rel
            if not isinstance(loaded, dict):
                return "", rel
            return str(loaded.get("lastCommit") or "").strip().lower(), rel
        return "", ""


class SymbolExtractor:
    """Collect Python definitions from one AST (top-level + class methods)."""

    @staticmethod
    def collect(tree: ast.AST) -> list[Definition]:
        out: list[Definition] = []
        for node in getattr(tree, "body", []):
            SymbolExtractor._visit(node, "", out)
        return out

    @staticmethod
    def _span(node: ast.AST) -> tuple[int, int]:
        decorators = getattr(node, "decorator_list", []) or []
        start = min([node.lineno] + [dec.lineno for dec in decorators])
        return start, int(getattr(node, "end_lineno", None) or node.lineno)

    @staticmethod
    def _visit(node: ast.AST, prefix: str, out: list[Definition]) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qual = f"{prefix}.{node.name}" if prefix else node.name
            kind = "Method" if prefix else "Function"
            start, end = SymbolExtractor._span(node)
            out.append(Definition(node.name, qual, kind, start, end))
        elif isinstance(node, ast.ClassDef):
            qual = f"{prefix}.{node.name}" if prefix else node.name
            start, end = SymbolExtractor._span(node)
            out.append(Definition(node.name, qual, "Class", start, end))
            for child in node.body:
                SymbolExtractor._visit(child, qual, out)


def _diff_path(raw: str) -> str:
    text = raw.strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1]
    if text == "/dev/null":
        return ""
    if text.startswith("a/") or text.startswith("b/"):
        return text[2:]
    return text


def _overlaps(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(max(start, r_start) <= min(end, r_end)
               for r_start, r_end in ranges)


class DiffExtractor:
    """Derive changed files and changed Python symbols from a git diff."""

    def __init__(self, repo_root: Path, git: GitRunner | None = None) -> None:
        self.repo_root = Path(repo_root)
        self.git = git or GitRunner(self.repo_root)

    def extract(self, *, base: str | None = None, head: str = "HEAD",
                staged: bool = False) -> DiffSummary:
        self._require_repo()
        if staged:
            return self._extract_staged()
        return self._extract_range(base, head)

    def _require_repo(self) -> None:
        if not self.repo_root.is_dir():
            raise AuditInputError(f"repo root does not exist: {self.repo_root}")
        if self.git.stdout("rev-parse", "--is-inside-work-tree") != "true":
            raise AuditInputError(f"not a git work tree: {self.repo_root}")

    def _extract_staged(self) -> DiffSummary:
        head_sha = self.git.stdout("rev-parse", "HEAD")
        if not head_sha:
            raise AuditInputError("cannot resolve HEAD for the staged diff")
        changes = self._parse_name_status(
            self.git.stdout("diff", "--cached", "--name-status", "-M"))
        diff_text = self.git.stdout("diff", "--cached", "-U0", "--no-color")
        symbols, notes = self._changed_symbols(
            changes, diff_text, staged=True, base_rev=head_sha, head_rev="")
        return self._summary(
            mode="staged", base=head_sha, base_ref="HEAD", head="staged",
            new_rev="", changes=changes, symbols=symbols, notes=notes)

    def _extract_range(self, base: str | None, head: str) -> DiffSummary:
        head_sha = self.git.stdout("rev-parse", "--verify",
                                   f"{head}^{{commit}}")
        if not head_sha:
            raise AuditInputError(f"cannot resolve head ref {head!r}")
        base_ref = base or "origin/dev"
        base_commit = self.git.stdout("rev-parse", "--verify",
                                      f"{base_ref}^{{commit}}")
        if not base_commit:
            raise AuditInputError(
                f"cannot resolve base ref {base_ref!r} (pass --base)")
        merge_base = self.git.stdout(
            "merge-base", base_commit, head_sha) or base_commit
        changes = self._parse_name_status(
            self.git.stdout("diff", "--name-status", "-M",
                            merge_base, head_sha))
        diff_text = self.git.stdout("diff", "-U0", "--no-color",
                                    merge_base, head_sha)
        symbols, notes = self._changed_symbols(
            changes, diff_text, staged=False, base_rev=merge_base,
            head_rev=head_sha)
        return self._summary(
            mode="range", base=merge_base, base_ref=base_ref, head=head_sha,
            new_rev=head_sha, changes=changes, symbols=symbols, notes=notes)

    @staticmethod
    def _summary(*, mode: str, base: str, base_ref: str, head: str,
                 new_rev: str, changes: list[FileChange],
                 symbols: list[ChangedSymbol],
                 notes: list[str]) -> DiffSummary:
        ordered = sorted(
            symbols, key=lambda s: (s.file_path, s.start_line,
                                    s.qualname, s.change))
        return DiffSummary(
            mode=mode, base=base, base_ref=base_ref, head=head,
            new_rev=new_rev,
            changed_files=tuple(sorted(change.path for change in changes)),
            file_changes=tuple(changes),
            changed_symbols=tuple(ordered), notes=tuple(notes))

    @staticmethod
    def _parse_name_status(text: str) -> list[FileChange]:
        changes: list[FileChange] = []
        for line in (text or "").splitlines():
            parts = line.split("\t")
            if len(parts) < 2 or not parts[0]:
                continue
            status = parts[0][0].upper()
            if status in ("R", "C") and len(parts) >= 3:
                old_path, path = parts[1], parts[2]
            else:
                old_path = path = parts[1]
            changes.append(FileChange(path=path, old_path=old_path,
                                      status=status))
        return changes

    def _changed_symbols(self, changes: list[FileChange], diff_text: str,
                         *, staged: bool, base_rev: str,
                         head_rev: str) -> tuple[list[ChangedSymbol], list[str]]:
        hunk_map = self._parse_hunks(diff_text)
        symbols: list[ChangedSymbol] = []
        notes: list[str] = []
        for change in changes:
            if not (_is_py(change.path) or _is_py(change.old_path)):
                continue
            key = change.path if change.path in hunk_map else change.old_path
            old_ranges, new_ranges = hunk_map.get(key, ([], []))
            old_text = "" if change.status == "A" else self._blob(
                staged=staged, rev=base_rev, path=change.old_path, old=True)
            new_text = "" if change.status == "D" else self._blob(
                staged=staged, rev=head_rev, path=change.path, old=False)
            old_defs = self._defs(change.old_path, old_text, notes)
            new_defs = self._defs(change.path, new_text, notes)
            symbols.extend(self._diff_defs(
                change, old_defs, new_defs, old_ranges, new_ranges))
        return self._dedupe(symbols), notes

    @staticmethod
    def _diff_defs(change: FileChange, old_defs: list[Definition],
                   new_defs: list[Definition],
                   old_ranges: list[tuple[int, int]],
                   new_ranges: list[tuple[int, int]]) -> list[ChangedSymbol]:
        old_names = {item.qualname for item in old_defs}
        new_names = {item.qualname for item in new_defs}
        found: list[ChangedSymbol] = []
        for item in new_defs:
            if not _overlaps(item.start_line, item.end_line, new_ranges):
                continue
            kind = "modified" if item.qualname in old_names else "added"
            found.append(ChangedSymbol(
                item.name, item.qualname, change.path, item.kind, kind,
                item.start_line, item.end_line))
        for item in old_defs:
            if item.qualname in new_names:
                continue
            if not _overlaps(item.start_line, item.end_line, old_ranges):
                continue
            found.append(ChangedSymbol(
                item.name, item.qualname, change.old_path, item.kind,
                "removed", item.start_line, item.end_line))
        return found

    @staticmethod
    def _dedupe(symbols: list[ChangedSymbol]) -> list[ChangedSymbol]:
        seen: dict[tuple[str, str, str, str], ChangedSymbol] = {}
        for symbol in symbols:
            seen.setdefault(
                (symbol.file_path, symbol.qualname, symbol.kind,
                 symbol.change), symbol)
        return list(seen.values())

    @staticmethod
    def _defs(path: str, text: str, notes: list[str]) -> list[Definition]:
        if not text.strip():
            return []
        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError) as exc:
            notes.append(f"parse_error: {path}: {exc}")
            return []
        return SymbolExtractor.collect(tree)

    def _blob(self, *, staged: bool, rev: str, path: str, old: bool) -> str:
        if staged and not old:
            spec = f":{path}"
        else:
            spec = f"{rev}:{path}"
        proc = self.git.run("show", spec)
        return proc.stdout if proc.returncode == 0 else ""

    def read_new_blob(self, summary: DiffSummary, path: str) -> str:
        if summary.mode == "staged":
            spec = f":{path}"
        else:
            spec = f"{summary.new_rev}:{path}"
        proc = self.git.run("show", spec)
        return proc.stdout if proc.returncode == 0 else ""

    @staticmethod
    def _parse_hunks(diff_text: str) -> dict[str, tuple[list[tuple[int, int]],
                                                         list[tuple[int, int]]]]:
        per_file: dict[str, tuple[list[tuple[int, int]],
                                  list[tuple[int, int]]]] = {}
        state = {"old": "", "new": "", "key": ""}
        old_ranges: list[tuple[int, int]] = []
        new_ranges: list[tuple[int, int]] = []

        def flush() -> None:
            nonlocal old_ranges, new_ranges
            if state["key"] and (old_ranges or new_ranges):
                cur = per_file.get(state["key"], ([], []))
                cur[0].extend(old_ranges)
                cur[1].extend(new_ranges)
                per_file[state["key"]] = cur
            old_ranges, new_ranges = [], []

        for line in (diff_text or "").splitlines():
            if line.startswith("diff --git "):
                flush()
                state = {"old": "", "new": "", "key": ""}
            elif line.startswith("--- "):
                state["old"] = _diff_path(line[4:])
            elif line.startswith("+++ "):
                state["new"] = _diff_path(line[4:])
                state["key"] = state["new"] or state["old"]
            elif line.startswith("@@"):
                match = HUNK_RE.match(line)
                if not match:
                    continue
                old_start, old_count = int(match.group(1)), int(
                    match.group(2) or 1)
                new_start, new_count = int(match.group(3)), int(
                    match.group(4) or 1)
                if old_count > 0:
                    old_ranges.append(
                        (old_start, old_start + old_count - 1))
                if new_count > 0:
                    new_ranges.append(
                        (new_start, new_start + new_count - 1))
                else:
                    point = max(new_start, 1)
                    new_ranges.append((point, point))
        flush()
        return per_file


class GitNexusAudit:
    """The handoff/acceptance audit: diff -> blast radius -> report dict."""

    def __init__(self, repo_root: Path, *, client=None,
                 index_root: Path | None = None,
                 extractor: DiffExtractor | None = None,
                 git: GitRunner | None = None) -> None:
        self.repo_root = Path(repo_root)
        self.git = git or GitRunner(self.repo_root)
        self.extractor = extractor or DiffExtractor(self.repo_root, self.git)
        self._client = client
        self._index_root = Path(index_root) if index_root is not None \
            else None

    def run(self, *, base: str | None = None, head: str = "HEAD",
            staged: bool = False) -> dict:
        diff = self.extractor.extract(base=base, head=head, staged=staged)
        index_root, fallback = self._resolve_index_root()
        client = self._client or GitNexusClient(index_root)
        index = IndexFreshnessProbe(
            self.repo_root, index_root, fallback, self.git).evaluate()
        rec = GitNexusClient.reindex_recommendation(index)
        if rec:
            index["recommendation"] = rec
        runner_present = bool(getattr(client, "runner_present", lambda: True)())
        probed, warnings = self._probe_all(client, diff, runner_present,
                                           index_root)
        detect = self._detect_changes(client, diff, runner_present)
        verdict, reason = self._degradation(
            runner_present, index, probed, index_root)
        if verdict is not None:
            deg_rec = rec or (
                "restore the GitNexus runner via the safe reindex path: "
                + SAFE_REINDEX)
            degradation = {"kind": verdict, "reason": reason,
                           "recommendation": deg_rec}
            top_reason, top_rec = reason, deg_rec
        else:
            degradation = None
            top_reason, top_rec = "", ""
        summary = self._summary(diff, probed, warnings, detect)
        return {
            "schema": SCHEMA,
            "verdict": verdict or "ok",
            "reason": top_reason,
            "recommendation": top_rec,
            "repo": str(self.repo_root),
            "input": {"mode": diff.mode, "base": diff.base,
                      "base_ref": diff.base_ref, "head": diff.head},
            "index": index,
            "summary": summary,
            "blast_radius": [entry for _sym, entry in probed],
            "warnings": warnings,
            "detect_changes": detect,
            "degradation": degradation,
            "notes": list(diff.notes),
        }

    def _resolve_index_root(self) -> tuple[Path, bool]:
        if self._index_root is not None:
            exists = (self._index_root / ".gitnexus").is_dir()
            return self._index_root, self._index_root != self.repo_root \
                and exists
        return IndexLocator(self.repo_root, self.git).locate()

    def _probe_all(self, client, diff: DiffSummary, runner_present: bool,
                   index_root: Path) -> tuple[list[tuple[ChangedSymbol, dict]],
                                             list[dict]]:
        symbols = list(diff.changed_symbols)
        warnings: list[dict] = []
        if len(symbols) > MAX_PROBED_SYMBOLS:
            warnings.append({
                "kind": "probe_cap",
                "message": (f"changed symbols {len(symbols)} exceed cap "
                            f"{MAX_PROBED_SYMBOLS}; probing first "
                            f"{MAX_PROBED_SYMBOLS}"),
            })
            symbols = symbols[:MAX_PROBED_SYMBOLS]
        probed: list[tuple[ChangedSymbol, dict]] = []
        for symbol in symbols:
            if runner_present:
                entry = self._probe_one(client, symbol)
            else:
                entry = self._unavailable_entry(
                    symbol, f"no .gitnexus runner at {index_root}")
            probed.append((symbol, entry))
            warnings.extend(self._entry_warnings(symbol, entry))
        test_blobs = self._changed_test_blobs(diff)
        changed = set(diff.changed_files)
        warnings.extend(self._drift_warnings(probed, changed, test_blobs))
        warnings.sort(key=lambda item: (
            str(item.get("kind") or ""), str(item.get("symbol") or ""),
            str(item.get("caller_file") or ""), str(item.get("message") or "")))
        return probed, warnings

    @staticmethod
    def _base_entry(symbol: ChangedSymbol) -> dict:
        return {"symbol": symbol.name, "qualname": symbol.qualname,
                "file": symbol.file_path, "kind": symbol.kind,
                "change": symbol.change}

    @classmethod
    def _unavailable_entry(cls, symbol: ChangedSymbol,
                           reason: str) -> dict:
        return {**cls._base_entry(symbol), "verdict": "unavailable",
                "risk": "UNKNOWN", "direct_callers": [],
                "deeper_callers": 0, "processes": [], "impacted_count": 0,
                "reason": reason}

    def _probe_one(self, client, symbol: ChangedSymbol) -> dict:
        try:
            result = client.impact_probe(
                symbol.name, file_path=symbol.file_path, kind=symbol.kind)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError,
                KeyError) as exc:
            return self._unavailable_entry(
                symbol, f"{type(exc).__name__}: {exc}")
        if not isinstance(result, dict):
            return self._unavailable_entry(symbol, "client returned no mapping")
        verdict = str(result.get("verdict") or "unavailable")
        base = self._base_entry(symbol)
        if verdict == "ok":
            return {**base, "verdict": "ok",
                    "risk": str(result.get("risk") or "UNKNOWN").upper(),
                    "direct_callers": result.get("direct") or [],
                    "deeper_callers": int(result.get("deeper_count") or 0),
                    "processes": result.get("processes") or [],
                    "impacted_count": int(result.get("impacted_count") or 0),
                    "reason": ""}
        if verdict == "not-found":
            return {**base, "verdict": "not-found", "risk": "UNKNOWN",
                    "direct_callers": [], "deeper_callers": 0,
                    "processes": [], "impacted_count": 0,
                    "reason": str(result.get("reason") or "")}
        if verdict == "ambiguous":
            return {**base, "verdict": "ambiguous",
                    "risk": str(result.get("risk") or "UNKNOWN").upper(),
                    "direct_callers": [], "deeper_callers": 0,
                    "processes": [],
                    "impacted_count": int(result.get("max_impacted") or 0),
                    "reason": str(result.get("reason") or "")}
        return self._unavailable_entry(
            symbol, str(result.get("reason") or "impact probe unavailable"))

    @staticmethod
    def _entry_warnings(symbol: ChangedSymbol, entry: dict) -> list[dict]:
        verdict = entry.get("verdict")
        where = {"symbol": symbol.qualname, "symbol_file": symbol.file_path}
        if verdict == "not-found":
            return [{
                "kind": "symbol_not_found", **where,
                "message": (f"{symbol.qualname} not found in GitNexus index "
                            "(stale index or symbol removed)"),
            }]
        if verdict == "unavailable":
            return [{
                "kind": "probe_unavailable", **where,
                "message": str(entry.get("reason") or "impact probe unavailable"),
            }]
        if verdict == "ambiguous":
            return [{
                "kind": "symbol_ambiguous", **where,
                "message": str(entry.get("reason") or "ambiguous target"),
            }]
        return []

    def _changed_test_blobs(self, diff: DiffSummary) -> list[tuple[str, str]]:
        blobs: list[tuple[str, str]] = []
        for change in diff.file_changes:
            if change.status == "D":
                continue
            if not (change.path.startswith("tests/")
                    and change.path.endswith(".py")):
                continue
            text = self.extractor.read_new_blob(diff, change.path)
            if text:
                blobs.append((change.path, text))
        return blobs

    @staticmethod
    def _caller_covered(caller_file: str, caller_names: list[str],
                        entry: dict, changed_files: set[str],
                        test_blobs: list[tuple[str, str]]) -> bool:
        if caller_file in changed_files:
            return True
        caller_stem = Path(caller_file).stem
        symbol_stem = Path(str(entry.get("file") or "")).stem
        tokens = {name for name in [entry.get("symbol"),
                                    *caller_names] if name and len(name) >= 4}
        for token in (caller_stem, symbol_stem):
            if len(token) >= 4:
                tokens.add(token)
        for test_path, text in test_blobs:
            if len(caller_stem) >= 3 and caller_stem in Path(test_path).name:
                return True
            if any(token in text for token in tokens):
                return True
        return False

    def _drift_warnings(self, probed: list[tuple[ChangedSymbol, dict]],
                        changed_files: set[str],
                        test_blobs: list[tuple[str, str]]) -> list[dict]:
        warnings: list[dict] = []
        for _symbol, entry in probed:
            if entry.get("verdict") != "ok":
                continue
            by_file: dict[str, list[str]] = {}
            for caller in entry.get("direct_callers") or []:
                cfile = str(caller.get("file_path") or "")
                if cfile:
                    by_file.setdefault(cfile, []).append(
                        str(caller.get("name") or ""))
            for cfile, names in sorted(by_file.items()):
                if self._caller_covered(cfile, names, entry, changed_files,
                                        test_blobs):
                    continue
                warnings.append({
                    "kind": "caller_files_unchanged",
                    "symbol": entry["qualname"],
                    "symbol_file": entry["file"],
                    "caller_file": cfile,
                    "callers": sorted({name for name in names if name}),
                    "message": (f"caller file {cfile} and its tests are "
                                f"unchanged for changed symbol "
                                f"{entry['qualname']}"),
                })
        return warnings

    def _detect_changes(self, client, diff: DiffSummary,
                        runner_present: bool) -> dict:
        if not runner_present:
            return {"verdict": "unavailable",
                    "reason": "no .gitnexus runner available"}
        scope = "staged" if diff.mode == "staged" else "compare"
        base_ref = "" if diff.mode == "staged" else diff.base
        try:
            result = client.detect_changes_probe(
                scope=scope, base_ref=base_ref, cwd=self.repo_root)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError,
                KeyError) as exc:
            return {"verdict": "unavailable",
                    "reason": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            return {"verdict": "unavailable",
                    "reason": "client returned no mapping"}
        return result

    @staticmethod
    def _degradation(runner_present: bool, index: dict,
                     probed: list[tuple[ChangedSymbol, dict]],
                     index_root: Path) -> tuple[str | None, str]:
        if not runner_present:
            return "unavailable", f"no .gitnexus runner at {index_root}"
        if probed and all(entry.get("verdict") == "unavailable"
                          for _sym, entry in probed):
            reason = next((str(entry.get("reason"))
                           for _sym, entry in probed
                           if entry.get("reason")),
                          "impact probe unavailable")
            return "unavailable", reason
        status = index.get("status")
        if status in ("missing", "unverifiable"):
            return "unavailable", str(index.get("label") or status)
        if status == "stale":
            return "stale index", str(index.get("label") or status)
        return None, ""

    @staticmethod
    def _summary(diff: DiffSummary, probed: list[tuple[ChangedSymbol, dict]],
                 warnings: list[dict], detect: dict) -> dict:
        verdicts = [entry.get("verdict") for _sym, entry in probed]
        risks = [str(entry.get("risk") or "UNKNOWN")
                 for _sym, entry in probed
                 if entry.get("verdict") in ("ok", "ambiguous")]
        if detect.get("verdict") == "ok":
            risks.append(DETECT_RISK_MAP.get(
                str(detect.get("risk") or "UNKNOWN").upper(), "UNKNOWN"))
        process_keys: set[str] = set()
        for _sym, entry in probed:
            if entry.get("verdict") != "ok":
                continue
            for proc in entry.get("processes") or []:
                key = str(proc.get("id") or proc.get("name") or "")
                if key:
                    process_keys.add(key)
        detect_processes = (int(detect.get("affected_processes") or 0)
                            if detect.get("verdict") == "ok" else 0)
        affected_processes = max(len(process_keys), detect_processes)
        callers = sum(len(entry.get("direct_callers") or [])
                      for _sym, entry in probed
                      if entry.get("verdict") == "ok")
        return {
            "changed_files": len(diff.changed_files),
            "changed_symbols": len(diff.changed_symbols),
            "callers": callers,
            "affected_processes": affected_processes,
            "risk": GitNexusAudit._pick_risk(*risks),
            "warnings": len(warnings),
            "probes_ok": verdicts.count("ok"),
            "probes_not_found": verdicts.count("not-found"),
            "probes_unavailable": verdicts.count("unavailable"),
            "probes_ambiguous": verdicts.count("ambiguous"),
        }

    @staticmethod
    def _pick_risk(*risks: str) -> str:
        best = "UNKNOWN"
        for risk in risks:
            mapped = str(risk or "UNKNOWN").upper()
            if mapped not in RISK_ORDER:
                mapped = DETECT_RISK_MAP.get(mapped, "UNKNOWN")
            if RISK_ORDER.index(mapped) > RISK_ORDER.index(best):
                best = mapped
        return best


class ReceiptAuditBlock:
    """Validate and render the Gate 5 receipt's gitnexus_audit block."""

    def __init__(self, block: object) -> None:
        self.block = block

    def validate(self) -> tuple[bool, str]:
        if not isinstance(self.block, dict):
            return False, "gitnexus_audit must be a JSON object"
        verdict = self.block.get("verdict")
        if verdict not in VERDICTS:
            return False, (
                f"gitnexus_audit verdict {verdict!r} not in "
                f"{list(VERDICTS)}")
        if verdict == "unavailable" and not self._reason():
            return False, (
                "gitnexus_audit verdict 'unavailable' requires a "
                "non-empty reason")
        if verdict != "unavailable" \
                and not isinstance(self.block.get("summary"), dict):
            return False, (
                "gitnexus_audit requires a summary object for verdict "
                f"{verdict!r}")
        warnings = self.block.get("warnings")
        if warnings is not None and not isinstance(warnings, list):
            return False, "gitnexus_audit warnings must be an array"
        return True, ""

    def _reason(self) -> str:
        if not isinstance(self.block, dict):
            return ""
        reason = self.block.get("reason")
        if isinstance(reason, str) and reason.strip():
            return reason.strip()
        degradation = self.block.get("degradation")
        if isinstance(degradation, dict) \
                and isinstance(degradation.get("reason"), str):
            return degradation["reason"].strip()
        return ""

    def summary_line(self) -> str:
        if not isinstance(self.block, dict):
            return "verdict=invalid"
        verdict = self.block.get("verdict")
        if verdict == "unavailable":
            return f"verdict=unavailable reason={self._reason() or '<missing>'}"
        summary = self.block.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        parts = [f"verdict={verdict}"]
        for key in ("risk", "changed_files", "changed_symbols", "callers",
                    "affected_processes", "warnings"):
            if key in summary:
                parts.append(f"{key}={summary[key]}")
        return " ".join(parts)

    def warning_lines(self) -> list[str]:
        warnings = self.block.get("warnings") \
            if isinstance(self.block, dict) else None
        lines: list[str] = []
        for item in warnings or []:
            if isinstance(item, dict):
                kind = item.get("kind") or "warning"
                lines.append(f"[warn] {kind}: {item.get('message') or ''}")
            else:
                lines.append(f"[warn] {item}")
        return lines


class ReportRenderer:
    """Render an audit report dict as human-readable text."""

    def render(self, report: dict, *, verbose: bool = True) -> str:
        lines = [self._header(report)]
        index = report.get("index") or {}
        if index:
            layout = "fallback" if index.get("fallback") else "index"
            lines.append(f"  {layout}: {index.get('label')} "
                         f"[{index.get('index_root')}]")
        summary = report.get("summary") or {}
        if summary:
            lines.append(
                "  summary: "
                + " ".join(f"{key}={summary[key]}" for key in (
                    "changed_files", "changed_symbols", "callers",
                    "affected_processes", "risk", "warnings")
                    if key in summary))
        detect = report.get("detect_changes") or {}
        if detect:
            lines.append("  detect_changes: " + self._detect_line(detect))
        if verbose:
            for entry in report.get("blast_radius") or []:
                lines.append("  symbol " + self._entry_line(entry))
        for warning in report.get("warnings") or []:
            lines.append(
                f"  [warn] {warning.get('kind')}: "
                f"{warning.get('message') or ''}")
        rec = report.get("recommendation")
        if rec:
            lines.append(f"  recommendation: {rec}")
        return "\n".join(lines)

    @staticmethod
    def _header(report: dict) -> str:
        verdict = report.get("verdict") or "unknown"
        reason = report.get("reason")
        suffix = f" — {reason}" if reason else ""
        return f"gitnexus audit: verdict={verdict}{suffix}"

    @staticmethod
    def _detect_line(detect: dict) -> str:
        verdict = detect.get("verdict") or "unknown"
        if verdict != "ok":
            reason = detect.get("reason") or ""
            return f"verdict={verdict}" + (f" reason={reason}" if reason else "")
        return (f"verdict=ok files={detect.get('changed_files')} "
                f"symbols={detect.get('changed_symbols')} "
                f"processes={detect.get('affected_processes')} "
                f"risk={detect.get('risk')}")

    @staticmethod
    def _entry_line(entry: dict) -> str:
        verdict = entry.get("verdict") or "unknown"
        parts = [f"{entry.get('qualname')} ({entry.get('file')}):",
                 f"verdict={verdict}", f"risk={entry.get('risk')}"]
        if verdict == "ok":
            parts.append(f"callers={len(entry.get('direct_callers') or [])}")
            parts.append(f"processes={len(entry.get('processes') or [])}")
        elif entry.get("reason"):
            parts.append(f"reason={entry.get('reason')}")
        return " ".join(parts)


class AcceptanceAuditLeg:
    """Advisory acceptance face: audit the branch diff, print, never fail."""

    def __init__(self, repo_root: Path, *, base: str | None = None,
                 client=None) -> None:
        self.repo_root = Path(repo_root)
        self.base = base
        self.client = client

    def run(self, *, verbose: bool = True) -> dict:
        try:
            report = GitNexusAudit(
                self.repo_root, client=self.client).run(base=self.base)
        except (AuditInputError, OSError, subprocess.SubprocessError,
                ValueError, RuntimeError) as exc:
            reason = f"{type(exc).__name__}: {exc}"
            report = self._unavailable_report(reason)
        print(ReportRenderer().render(report, verbose=verbose))
        return report

    def _unavailable_report(self, reason: str) -> dict:
        return {
            "schema": SCHEMA, "verdict": "unavailable", "reason": reason,
            "recommendation": (
                "generate the index via the safe reindex path: "
                + SAFE_REINDEX),
            "repo": str(self.repo_root), "input": {}, "index": {},
            "summary": {}, "blast_radius": [], "warnings": [],
            "detect_changes": {"verdict": "unavailable", "reason": reason},
            "degradation": {"kind": "unavailable", "reason": reason,
                            "recommendation": SAFE_REINDEX},
            "notes": [],
        }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="GitNexus handoff/acceptance audit (diff -> blast radius)")
    parser.add_argument("command", nargs="?", default="audit",
                        choices=("audit",))
    parser.add_argument("--repo", default=".", help="repository root")
    parser.add_argument("--base", default=None,
                        help="base ref (merge-base range; default origin/dev)")
    parser.add_argument("--head", default="HEAD", help="head ref")
    parser.add_argument("--staged", action="store_true",
                        help="audit the staged diff instead of a range")
    parser.add_argument("--index-root", default=None,
                        help="explicit GitNexus index root override")
    parser.add_argument("--json", dest="as_json", action="store_true",
                        help="print the report as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    index_root = Path(args.index_root).resolve() \
        if args.index_root else None
    try:
        report = GitNexusAudit(repo, index_root=index_root).run(
            base=args.base, head=args.head, staged=args.staged)
    except AuditInputError as exc:
        print(f"gitnexus audit: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(ReportRenderer().render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
