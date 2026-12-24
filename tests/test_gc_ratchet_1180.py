# -*- coding: utf-8 -*-
"""Contract tests for the gc candidate-count ratchet.

The gc legs stay report-only; the ratchet makes their counts
gate-bearing. Fixtures inject counts so the comparison is tested without
running the expensive legs; one pin checks the committed baseline shape
and one pin checks the CI wiring.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GC = ROOT / "devkit" / "gc"


def _load_module(name: str, path: Path):
    """Load by path: the gc legs share module names with scripts/."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ratchet = _load_module("gc_ratchet_under_test", GC / "ratchet.py")

WORKFLOW = ROOT / ".github" / "workflows" / "release-check.yml"


def _baseline(legs: dict | None = None) -> dict:
    base = {"code": 10, "doc": 20, "spec": 0, "test": 5, "worktree": 0,
            "legacy": 40, "skillmd": 0, "outface": 250}
    if legs:
        base.update(legs)
    return {"schema": ratchet.SCHEMA, "legs": base}


def _write_baseline(root: Path, doc: dict) -> Path:
    path = root / ratchet.BASELINE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _counts(**legs) -> dict:
    base = {"code": 10, "doc": 20, "spec": 0, "test": 5, "worktree": 0,
            "legacy": 40, "skillmd": 0, "outface": 250}
    base.update(legs)
    return base


def test_candidate_count_increase_fails() -> None:
    violations, _notes = ratchet.compare(
        _counts(code=11), _baseline(), canonical_worktree=True)

    assert any("code" in v and "11" in v and "10" in v for v in violations), \
        violations


def test_candidate_count_decrease_passes() -> None:
    violations, notes = ratchet.compare(
        _counts(doc=12), _baseline(), canonical_worktree=True)

    assert violations == [], violations
    assert any("doc" in note for note in notes), notes


def test_equal_counts_pass() -> None:
    violations, _notes = ratchet.compare(
        _counts(), _baseline(), canonical_worktree=True)

    assert violations == [], violations


def test_check_fails_on_increase(tmp_path: Path, capsys) -> None:
    _write_baseline(tmp_path, _baseline())

    rc = ratchet.check(tmp_path, counts_fn=lambda _root: _counts(spec=1))

    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert rc == 1, text
    assert "spec" in text


def test_check_passes_on_equal_counts(tmp_path: Path, capsys) -> None:
    _write_baseline(tmp_path, _baseline())

    rc = ratchet.check(tmp_path, counts_fn=lambda _root: _counts())

    assert rc == 0, capsys.readouterr()


def test_missing_baseline_fails_closed(tmp_path: Path, capsys) -> None:
    rc = ratchet.check(tmp_path, counts_fn=lambda _root: _counts())

    captured = capsys.readouterr()
    assert rc == 1, captured
    assert "--write" in captured.err + captured.out


def test_check_never_rewrites_the_baseline(tmp_path: Path) -> None:
    path = _write_baseline(tmp_path, _baseline())
    before = path.read_bytes()

    ratchet.check(tmp_path, counts_fn=lambda _root: _counts(code=99))

    assert path.read_bytes() == before


def test_write_is_the_rebaseline_path(tmp_path: Path, capsys) -> None:
    path = tmp_path / ratchet.BASELINE_REL

    rc = ratchet.write(tmp_path, counts_fn=lambda _root: _counts(code=3))

    assert rc == 0, capsys.readouterr()
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["schema"] == ratchet.SCHEMA
    assert doc["legs"] == _counts(code=3)
    assert ratchet.check(tmp_path,
                         counts_fn=lambda _root: _counts(code=3)) == 0


def test_worktree_increase_is_environment_bound_off_ci() -> None:
    violations, _notes = ratchet.compare(
        _counts(worktree=3), _baseline(), canonical_worktree=False)

    assert violations == [], violations


def test_worktree_increase_fails_in_a_canonical_checkout() -> None:
    violations, _notes = ratchet.compare(
        _counts(worktree=3), _baseline(), canonical_worktree=True)

    assert any("worktree" in v for v in violations), violations


def test_ci_release_gate_runs_the_ratchet() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "devkit/gc/ratchet.py check" in text


def test_pr_ci_lint_hygiene_job_runs_the_ratchet() -> None:
    """The PR CI face: the ratchet step lives in the lint-hygiene job (the
    fast tier every PR runs) — the owner's trigger wiring, not just the
    release-train integration job."""
    text = WORKFLOW.read_text(encoding="utf-8")
    job = text.split("  lint-hygiene:", 1)[1].split("\n  docs-contract:", 1)[0]
    assert "devkit/gc/ratchet.py check" in job, job[-400:]


def test_new_leg_increase_fails() -> None:
    violations, _notes = ratchet.compare(
        _counts(outface=251), _baseline(), canonical_worktree=True)

    assert any("outface" in v for v in violations), violations


def test_new_report_only_legs_are_governed() -> None:
    for leg in ("legacy", "skillmd", "outface"):
        assert leg in ratchet.GOVERNED_LEGS, leg


def test_committed_baseline_covers_every_leg() -> None:
    path = ROOT / ratchet.BASELINE_REL
    doc = json.loads(path.read_text(encoding="utf-8"))

    assert doc["schema"] == ratchet.SCHEMA
    for leg in ratchet.LEGS:
        assert isinstance(doc["legs"].get(leg), int), (leg, doc["legs"])
