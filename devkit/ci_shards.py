#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ci_shards.py — partition the integration tier into CI runner shards.

The release-check ``integration`` leg runs the non-fast tier on a single
runner. This tool lets that leg fan out into a runner matrix: it
collects the tier once with ``pytest --collect-only -q`` (unfiltered —
shards partition module FILES; the marker filter still applies inside
each shard at run time), groups the collected node ids by module file,
and deals the sorted file list round-robin into N shard manifests.

Stdlib only. Deterministic: the module list is the sorted unique set of
collected files, so re-running on the same tree yields identical
manifests. A manifest is one module path per line, suitable for
``pytest $(cat manifest)``.

Refuses to write when collection fails, when no modules are collected,
or when the shard count would leave an empty shard — an empty manifest
would silently widen its shard to the whole tier (pytest with no file
arguments collects the entire testpath).

Usage:
    uv run python devkit/ci_shards.py
    uv run python devkit/ci_shards.py --shards 3
    uv run python devkit/ci_shards.py --out-dir <dir>

Output: one ``ci-shard-<i>.txt`` manifest per shard under the output
directory (default: the tests root), plus a machine-readable JSON
summary on stdout (human chatter goes to stderr):

    {"shards": 3, "counts": [a, b, c]}
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_COLLECT_ARGS = ("--collect-only", "-q")
_MANIFEST_TEMPLATE = "ci-shard-{}.txt"
_DEFAULT_SHARDS = 3


class CollectError(RuntimeError):
    """pytest --collect-only failed; the tier cannot be partitioned."""


def _is_test_module(path: str) -> bool:
    """True for a file pytest would collect as a test module (the default
    ``python_files`` patterns)."""
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") or name.endswith("_test.py")


#: whole-tree surfaces that must never ride a shard: explicit arg files
#: bypass --ignore, and the tier census asserts over the FULL collection
#: (the aggregate job runs it once against a complete collect).
EXCLUDED_MODULES = frozenset({"tests/test_tier_census.py"})


def _module_files(collect_output: str, tests_root: str) -> tuple[str, ...]:
    """Extract unique test module file paths from ``--collect-only -q``.

    Node ids look like ``<tests_root>/test_mod.py::test_one`` (class and
    parametrize nodes add more segments); everything before the first
    ``::`` is the file. Non-file lines (summary banners, warnings) carry
    no ``::`` or no ``.py`` suffix and are skipped.
    """
    prefix = f"{tests_root}/"
    modules: set[str] = set()
    for line in collect_output.splitlines():
        line = line.strip()
        if "::" not in line:
            continue
        module = line.split("::", 1)[0]
        if not module.endswith(".py") or not module.startswith(prefix):
            continue
        if module in EXCLUDED_MODULES:
            # --ignore cannot drop explicitly-named arg files, so the
            # whole-tree surfaces this splitter must not hand out are
            # excluded here instead.
            continue
        if _is_test_module(module):
            modules.add(module)
    return tuple(sorted(modules))


@dataclass(frozen=True)
class ShardPlan:
    """Immutable round-robin assignment of module files to shards.

    Round-robin (``modules[index::shard_count]``) over the sorted module
    list keeps shard sizes within one file of each other and depends only
    on the module order, so the plan is stable across runs and machines.
    """

    shard_count: int
    modules: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.shard_count < 1:
            raise ValueError(
                f"shard count must be >= 1, got {self.shard_count}")
        if len(self.modules) < self.shard_count:
            raise ValueError(
                f"{len(self.modules)} collected module(s) cannot fill "
                f"{self.shard_count} shard(s) without leaving one empty")

    def shard(self, index: int) -> tuple[str, ...]:
        if not 0 <= index < self.shard_count:
            raise IndexError(f"shard index {index} out of range")
        return self.modules[index::self.shard_count]

    def counts(self) -> list[int]:
        return [len(self.shard(index)) for index in range(self.shard_count)]


class TierSharder:
    """Collects a pytest tier and writes round-robin shard manifests."""

    def __init__(self, repo_root: Path, tests_root: str = "tests",
                 shard_count: int = _DEFAULT_SHARDS) -> None:
        self.repo_root = Path(repo_root)
        self.tests_root = tests_root
        self.shard_count = shard_count

    def collect_modules(self) -> tuple[str, ...]:
        """Run pytest collection; return the sorted module file list."""
        if not (self.repo_root / self.tests_root).is_dir():
            raise CollectError(
                f"tests root not found: {self.repo_root / self.tests_root}")
        result = subprocess.run(
            [sys.executable, "-m", "pytest", *_COLLECT_ARGS, self.tests_root],
            cwd=self.repo_root, capture_output=True, text=True,
            errors="replace", check=False)
        if result.returncode != 0:
            raise CollectError(
                f"pytest --collect-only exited {result.returncode}; "
                f"stderr tail:\n{result.stderr[-2000:]}")
        modules = _module_files(result.stdout, self.tests_root)
        if not modules:
            raise CollectError(
                "collection produced no test module files; refusing to "
                "write empty shards")
        return modules

    def plan(self, modules: Sequence[str]) -> ShardPlan:
        return ShardPlan(shard_count=self.shard_count,
                         modules=tuple(sorted(set(modules))))

    def write(self, plan: ShardPlan, out_dir: Path) -> list[int]:
        """Write one manifest per shard; return per-shard module counts."""
        out_dir.mkdir(parents=True, exist_ok=True)
        for index in range(plan.shard_count):
            manifest = out_dir / _MANIFEST_TEMPLATE.format(index + 1)
            manifest.write_text(
                "".join(f"{module}\n" for module in plan.shard(index)),
                encoding="utf-8")
        return plan.counts()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Partition a pytest tier into CI shard manifests.")
    parser.add_argument("--shards", type=int, default=_DEFAULT_SHARDS,
                        help=f"shard count (default: {_DEFAULT_SHARDS})")
    parser.add_argument("--tests-root", default="tests",
                        help="pytest root to collect (default: tests)")
    parser.add_argument("--out-dir", default=None,
                        help="manifest output directory "
                             "(default: the tests root)")
    args = parser.parse_args(argv)

    sharder = TierSharder(REPO_ROOT, args.tests_root, args.shards)
    out_dir = (Path(args.out_dir) if args.out_dir is not None
               else sharder.repo_root / sharder.tests_root)
    try:
        plan = sharder.plan(sharder.collect_modules())
        counts = sharder.write(plan, out_dir)
    except (CollectError, ValueError, OSError) as exc:
        print(f"ci_shards: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"shards": plan.shard_count, "counts": counts}))
    for index in range(plan.shard_count):
        manifest = out_dir / _MANIFEST_TEMPLATE.format(index + 1)
        print(f"shard {index + 1}: {manifest} ({counts[index]} modules)",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
