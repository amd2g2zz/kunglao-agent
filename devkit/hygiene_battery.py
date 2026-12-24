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
the repository root as cwd — the same entry points CI executes. A check
that cannot run (missing script, missing interpreter module, crash)
FAILS with its name; a skipped hygiene face is the defect this gate
exists to close.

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
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Check:
    """One lint command: a stable name and an argv builder.

    The builder receives (repo_root, scan_root) and returns the argv.
    Checks that resolve their own repository from ``__file__`` ignore
    both; root-aware lints receive ``scan_root``.
    """

    name: str
    argv: Callable[[Path, Path], list[str]]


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


def run_battery(repo_root: Path | None = None,
                scan_root: Path | None = None,
                checks: Iterable[str] | None = None,
                verbose: bool = True) -> int:
    """Run the hygiene checks; return 0 only when every selected check
    exits zero. ``checks`` names a subset for fixtures/diagnosis."""
    repo_root = Path(repo_root) if repo_root is not None else REPO_ROOT
    scan_root = Path(scan_root) if scan_root is not None else repo_root
    selected = _selected(checks)
    if selected is None:
        return 1
    failed: list[str] = []
    for check in selected:
        try:
            result = subprocess.run(
                check.argv(repo_root, scan_root), cwd=repo_root,
                capture_output=True, text=True, errors="replace",
                check=False)
        except OSError as exc:
            print(f"  [fail] {check.name}: cannot run: {exc}",
                  file=sys.stderr)
            failed.append(check.name)
            continue
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if result.returncode != 0:
            failed.append(check.name)
            print(f"  [fail] {check.name} (exit {result.returncode})")
            for line in output.splitlines():
                print(f"    {line}")
            continue
        if verbose:
            summary = output.splitlines()[-1] if output else ""
            print(f"  [ok] {check.name}"
                  + (f": {summary}" if summary else ""))
    return 1 if failed else 0
