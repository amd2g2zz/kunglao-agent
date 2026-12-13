# -*- coding: utf-8 -*-
"""tests/test_symbol_census_1219.py — the devkit zero-reference census.

Pinned: a public symbol wired by no production face is listed; a
symbol called from a production file is not; a harness-only consumer
(tests/, experiments/, scripts/e2e/) does NOT count as production; the
wiring allowlist (the runtime-dispatched exemption ledger) is honored.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from devkit import symbol_census  # noqa: E402


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_census_lists_only_zero_production_reference_symbols(tmp_path):
    _write(tmp_path / "scripts" / "pkg" / "mod.py",
           "from typing import Protocol\n"
           "\n\n"
           "def used_fn():\n    return 1\n"
           "\n\n"
           "def orphan_fn():\n    return 2\n"
           "\n\n"
           "def allowlisted_fn():\n    return 3\n"
           "\n\n"
           "class Shape(Protocol):\n"
           "    def run(self): ...\n")
    _write(tmp_path / "scripts" / "user.py",
           "from pkg.mod import used_fn\n"
           "\n\n"
           "def go():\n    return used_fn()\n")
    # a harness-only consumer must NOT count as production
    _write(tmp_path / "tests" / "test_mod.py",
           "from pkg.mod import orphan_fn\n\norphan_fn()\n")
    _write(tmp_path / "devkit" / "wiring-allowlist.json",
           json.dumps({"schema": "wiring-allowlist/1", "entries": [
               {"symbol": "scripts/pkg/mod.py::allowlisted_fn",
                "rationale": "runtime-dispatched face",
                "issue": "#1219"}]}))
    report = symbol_census.census(tmp_path)
    orphans = {o["symbol"] for o in report["orphans"]}
    assert "orphan_fn" in orphans
    assert "used_fn" not in orphans
    assert "allowlisted_fn" not in orphans
    assert "Shape" not in orphans   # typing protocol seam
    assert report["schema"] == symbol_census.ALLOWLIST_SCHEMA
    assert any(a["symbol"] == "allowlisted_fn"
               for a in report["allowlist"])


def test_census_check_mode_exits_nonzero_on_orphans(tmp_path):
    _write(tmp_path / "scripts" / "mod.py", "def orphan_fn():\n    pass\n")
    assert symbol_census.main(["--root", str(tmp_path), "--check"]) == 1
    _write(tmp_path / "scripts" / "user.py",
           "def _use():\n    return orphan_fn()\n")
    assert symbol_census.main(["--root", str(tmp_path), "--check"]) == 0
