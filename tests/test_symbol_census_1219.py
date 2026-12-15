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


def test_dynamic_reference_shapes_count_without_string_noise(tmp_path):
    """Dynamic dispatch shapes count as references: getattr(obj, "name"),
    module:qualname handler strings, and registry literal string values.
    An unrelated same-name string label (warn op) must NOT count — it would
    mask the real orphan."""
    _write(tmp_path / "scripts" / "pkg" / "mod.py",
           "def getattr_fn():\n    return 1\n"
           "\n\n"
           "def registry_fn():\n    return 2\n"
           "\n\n"
           "def handler_fn_impl():\n    return 3\n"
           "\n\n"
           "def orphan_fn():\n    return 4\n")
    _write(tmp_path / "scripts" / "caller.py",
           "PROBES: list = [{'probe': 'registry_fn'}]\n"
           "\n\n"
           "def _go(obj):\n"
           "    getattr(obj, 'getattr_fn')\n"
           "    declare_handler('k', 'mod:handler_fn_impl', "
           "'scripts/pkg/mod.py')\n"
           "    warn('orphan_fn', 'unrelated label')\n")
    report = symbol_census.census(tmp_path)
    orphans = {o["symbol"] for o in report["orphans"]}
    assert orphans == {"orphan_fn"}, orphans


def test_same_name_unrelated_assignment_does_not_mask_orphan(tmp_path):
    """A same-name identifier only used as a Store target in another
    production file is not a reference to the symbol definition."""
    _write(tmp_path / "scripts" / "pkg" / "mod.py",
           "def shared_name():\n    return 1\n")
    _write(tmp_path / "scripts" / "other.py",
           "def _carry():\n"
           "    shared_name = 1\n")
    report = symbol_census.census(tmp_path)
    orphans = {o["symbol"] for o in report["orphans"]}
    assert "shared_name" in orphans, (
        "an unrelated same-name assignment must not mask the orphan")


def test_function_local_string_list_does_not_mask_orphan(tmp_path):
    """Container-string references are module-level registry shapes only:
    a function-local list of strings never wires a symbol."""
    _write(tmp_path / "scripts" / "pkg" / "mod.py",
           "def local_only():\n    return 1\n")
    _write(tmp_path / "scripts" / "caller.py",
           "def _build_labels():\n"
           "    labels = ['local_only']\n"
           "    return labels\n")
    report = symbol_census.census(tmp_path)
    orphans = {o["symbol"] for o in report["orphans"]}
    assert "local_only" in orphans, (
        "a function-local string container must not mask an orphan")


def test_module_level_container_string_counts_as_reference(tmp_path):
    """A module-level registry literal naming a symbol IS a reference."""
    _write(tmp_path / "scripts" / "pkg" / "mod.py",
           "def registry_fn():\n    return 1\n")
    _write(tmp_path / "scripts" / "caller.py",
           "REGISTRY = ['registry_fn']\n")
    report = symbol_census.census(tmp_path)
    orphans = {o["symbol"] for o in report["orphans"]}
    assert "registry_fn" not in orphans, (
        "a module-level registry string must count as a reference")


def test_census_ratchet_passes_at_baseline_and_fails_on_growth(tmp_path,
                                                               capsys):
    _write(tmp_path / "scripts" / "mod.py", "def orphan_a():\n    pass\n")
    base = tmp_path / "devkit" / ".symbol-census-baseline.txt"
    base.parent.mkdir(parents=True, exist_ok=True)
    base.write_text("1\n", encoding="utf-8")
    assert symbol_census.check(tmp_path) == 0
    _write(tmp_path / "scripts" / "mod2.py", "def orphan_b():\n    pass\n")
    assert symbol_census.check(tmp_path) == 1
    err = capsys.readouterr().err
    assert "orphan" in err.lower()
    # report-only pass when the count drops below the baseline
    base.write_text("5\n", encoding="utf-8")
    assert symbol_census.check(tmp_path) == 0


def test_census_ratchet_requires_a_baseline(tmp_path):
    _write(tmp_path / "scripts" / "mod.py", "def orphan_a():\n    pass\n")
    assert symbol_census.check(tmp_path) == 1


def test_repo_census_ratchet_is_green():
    assert symbol_census.check(ROOT) == 0


def test_quality_gate3_runs_the_symbol_census_ratchet():
    src = (ROOT / "devkit" / "quality_gates.py").read_text(encoding="utf-8")
    gate3 = src.split("def _gate3_engineering_quality", 1)[1]
    gate3 = gate3.split("def _gate4_test_effectiveness", 1)[0]
    assert "symbol_census" in gate3 and "symbol census" in gate3
