#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hygiene_battery.py — the local face of the CI lint-hygiene job.

The release-check ``lint-hygiene`` job runs a set of repo-owned,
deterministic, offline lint gates. The resident pre-commit battery used
to run only the devkit ratchets, so a commit could be green locally and
fail CI on a tracker reference in a new docstring or a new silent
``except ...: pass`` handler.

This module owns the single check registry for that lint surface and
runs each check as a subprocess through the current interpreter with
the repository root as cwd — the same entry points CI executes. Checks
are independent processes, so the battery executes them concurrently on
a small thread pool while reporting results strictly in registry order;
output stays grouped per check under its name label. A check that
cannot run (missing script, missing interpreter module, crash) FAILS
with its name; a skipped hygiene face is the defect this gate exists to
close.

``repo_root`` locates the lint scripts and the command cwd;
``scan_root`` names the tree the root-aware lints inspect. Both are the
repository root in production; fixtures and cross-checkout diagnosis can
separate them.

Usage (through the quality-gate runner):
    uv run python devkit/quality_gates.py 11
"""
from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Concurrent check subprocesses. Each check is an independent process,
#: so the pool only needs to cover the registry width without saturating
#: the host (the heavy faces — ruff, structural — are CPU-bound).
MAX_BATTERY_WORKERS = 4


@dataclass(frozen=True)
class Check:
    """One lint command: a stable name and an argv builder.

    The builder receives (repo_root, scan_root) and returns the argv.
    Checks that resolve their own repository from ``__file__`` ignore
    both; root-aware lints receive ``scan_root``.
    """

    name: str
    argv: Callable[[Path, Path], list[str]]


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one check subprocess, ready for ordered reporting.

    ``lines`` holds the merged stdout+stderr of the check, split into
    lines. ``spawn_error`` is set only when the check process could not
    be started at all (the check then counts as failed); ``exit_code``
    is the check's exit status otherwise.
    """

    name: str
    ok: bool
    lines: tuple[str, ...]
    exit_code: int | None = None
    spawn_error: str | None = None


def _python(root: Path, script: str, *args: str) -> list[str]:
    """Run a repo-owned entry script through the current interpreter.

    ``sys.executable`` is the interpreter already serving the runner (the
    uv project env), so the script's third-party imports resolve without
    PATH assumptions; cwd is the repository root so relative defaults
    resolve.
    """
    return [sys.executable, str(root / script), *args]


def _ruff(_root: Path, _scan_root: Path) -> list[str]:
    """Ruff rides the interpreter module so it resolves in the same env."""
    return [sys.executable, "-m", "ruff", "check", "scripts/", "hooks/",
            "tools/"]


#: The CI lint-hygiene command set, in workflow order. The parity test
#: derives the workflow's list and fails when a command has no entry
#: here, so the two surfaces cannot drift apart silently.
CHECKS: tuple[Check, ...] = (
    Check("release_check_selfcheck",
          lambda root, _scan: _python(root, "scripts/release_check_selfcheck.py")),
    Check("gc_ratchet",
          lambda root, _scan: _python(root, "devkit/gc/ratchet.py", "check")),
    Check("release_receipt",
          lambda root, _scan: _python(root, "scripts/release_receipt.py",
                                      "--check")),
    Check("global_rule_subset",
          lambda root, _scan: _python(root, "scripts/check_global_rule_subset.py")),
    Check("comment_hygiene",
          lambda root, scan: _python(root, "scripts/comment_hygiene_lint.py",
                                     "--root", str(scan))),
    Check("dep_surface",
          lambda root, scan: _python(root, "scripts/dep_surface_gate.py",
                                     "--surface", str(scan))),
    Check("invocation_hygiene",
          lambda root, scan: _python(root, "scripts/invocation_hygiene_lint.py",
                                     "--root", str(scan))),
    Check("silent_except",
          lambda root, scan: _python(root, "scripts/silent_except_lint.py",
                                     "--root", str(scan))),
    Check("broad_except",
          lambda root, scan: _python(root, "scripts/broad_except_lint.py",
                                     "--root", str(scan))),
    Check("ruff", _ruff),
    Check("formal_code",
          lambda root, _scan: _python(root, "scripts/formal_code_lint.py")),
    Check("structural",
          lambda root, scan: _python(root, "scripts/structural_check.py",
                                     str(scan))),
)


def check_names() -> tuple[str, ...]:
    """Registered check names, in run order."""
    return tuple(check.name for check in CHECKS)


def _selected(checks: Iterable[str] | None) -> Sequence[Check] | None:
    if checks is None:
        return CHECKS
    names = list(checks)
    by_name = {check.name: check for check in CHECKS}
    unknown = [name for name in names if name not in by_name]
    if unknown:
        print(f"  [fail] unknown hygiene check(s): {unknown} "
              f"(choose from {sorted(by_name)})", file=sys.stderr)
        return None
    return tuple(by_name[name] for name in names)


def _execute_check(check: Check, repo_root: Path, scan_root: Path) -> CheckResult:
    """Run one check subprocess on a worker thread.

    Never raises: a spawn failure becomes a failed CheckResult so the
    battery reports it by name instead of unwinding the pool.
    """
    try:
        result = subprocess.run(
            check.argv(repo_root, scan_root), cwd=repo_root,
            capture_output=True, text=True, errors="replace", check=False)
    except OSError as exc:
        return CheckResult(check.name, False, (), None, str(exc))
    output = ((result.stdout or "") + (result.stderr or "")).strip()
    return CheckResult(check.name, result.returncode == 0,
                       tuple(output.splitlines()), result.returncode)


def run_battery(repo_root: Path | None = None,
                scan_root: Path | None = None,
                checks: Iterable[str] | None = None,
                verbose: bool = True) -> int:
    """Run the hygiene checks concurrently; return 0 only when every
    selected check exits zero. Results are collected from the pool and
    reported in the selected (registry) order regardless of completion
    order, so the report is byte-comparable with the sequential face.
    ``checks`` names a subset for fixtures/diagnosis."""
    repo_root = Path(repo_root) if repo_root is not None else REPO_ROOT
    scan_root = Path(scan_root) if scan_root is not None else repo_root
    selected = _selected(checks)
    if selected is None:
        return 1
    with ThreadPoolExecutor(max_workers=MAX_BATTERY_WORKERS) as executor:
        futures = [
            (check, executor.submit(_execute_check, check, repo_root,
                                    scan_root))
            for check in selected
        ]
        results: list[CheckResult] = []
        for check, future in futures:
            try:
                results.append(future.result())
            except (RuntimeError, OSError) as exc:
                # _execute_check converts check-level failures, so a raise
                # here is a pool-level crash — fail the battery loud on it.
                results.append(CheckResult(
                    check.name, False,
                    (f"battery worker crashed: {exc!r}",), None))
    failed: list[str] = []
    for result in results:
        if result.spawn_error is not None:
            failed.append(result.name)
            print(f"  [fail] {result.name}: cannot run: {result.spawn_error}",
                  file=sys.stderr)
            continue
        if not result.ok:
            failed.append(result.name)
            print(f"  [fail] {result.name} (exit {result.exit_code})")
            for line in result.lines:
                print(f"    {line}")
            continue
        if verbose:
            summary = result.lines[-1] if result.lines else ""
            print(f"  [ok] {result.name}"
                  + (f": {summary}" if summary else ""))
    return 1 if failed else 0
