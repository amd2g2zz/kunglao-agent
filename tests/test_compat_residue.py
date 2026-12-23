# -*- coding: utf-8 -*-
"""tests/test_compat_residue.py — devkit/compat_residue.py contract.

The ratchet counts a fixed, documented vocabulary of backward-compat
markers per file under scripts/ + hooks/ and fails when a file rises
above its recorded count. New files start at zero.

Fixtures pin:
  * baseline seeding via the generator mode (--write) then a clean check;
  * a newly added legacy branch fails (the ratchet's negative shape);
  * a marker in a brand-new file fails;
  * shrinking passes with a re-record note;
  * identifier markers such as _legacy_candidate_support are counted
    (the issue's own fallback evidence);
  * the pattern vocabulary is data in the baseline; drift forces a
    deliberate re-record instead of a silent re-baseline.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
TOOL = REPO_ROOT / "devkit" / "compat_residue.py"


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args, "--root", str(root)],
        capture_output=True, text=True, timeout=120, cwd=str(root),
        errors="replace")


def _out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or "") + (r.stderr or "")


def _baseline_path(root: Path) -> Path:
    return root / "devkit" / "compat-baseline.json"


def test_write_seeds_the_baseline_and_check_is_clean(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", (
        "def dispatch(claim):\n"
        "    # backward compatibility: keep the previous ordering\n"
        "    return claim\n"
    ))
    _write(root, "scripts/clean.py", "def run():\n    return None\n")
    r = _run(root, "--write")
    assert r.returncode == 0, _out(r)
    doc = json.loads(_baseline_path(root).read_text(encoding="utf-8"))
    assert doc["schema"] == "compat-residue/1"
    assert doc["files"]["scripts/loop.py"]["total"] >= 1
    assert "scripts/clean.py" not in doc["files"]
    r = _run(root, "check")
    assert r.returncode == 0, _out(r)
    assert "[ok]" in _out(r)


def test_new_legacy_branch_fails_the_ratchet(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", "def dispatch(claim):\n    return claim\n")
    assert _run(root, "--write").returncode == 0
    _write(root, "scripts/loop.py", (
        "def dispatch(claim):\n"
        "    # backward compatibility: fallback to the old ordering\n"
        "    return claim\n"
    ))
    r = _run(root, "check")
    assert r.returncode == 1, _out(r)
    text = _out(r)
    assert "scripts/loop.py" in text
    assert "above baseline" in text


def test_new_file_starts_at_zero(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", "def dispatch(claim):\n    return claim\n")
    assert _run(root, "--write").returncode == 0
    _write(root, "hooks/new_hook.py", (
        "def fire():\n"
        "    # legacy branch kept for old callers\n"
        "    return None\n"
    ))
    r = _run(root, "check")
    assert r.returncode == 1, _out(r)
    assert "hooks/new_hook.py" in _out(r)


def test_shrinking_passes_with_a_re_record_note(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", (
        "def dispatch(claim):\n"
        "    # backward compatibility: old path\n"
        "    return claim\n"
    ))
    assert _run(root, "--write").returncode == 0
    _write(root, "scripts/loop.py", "def dispatch(claim):\n    return claim\n")
    r = _run(root, "check")
    assert r.returncode == 0, _out(r)
    assert "re-record" in _out(r)


def test_legacy_identifiers_are_counted(tmp_path: Path) -> None:
    """The issue's own residue shape: _legacy_candidate_support."""
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", (
        "def _legacy_candidate_support(history):\n"
        "    return history\n"
    ))
    r = _run(root, "--write")
    assert r.returncode == 0, _out(r)
    doc = json.loads(_baseline_path(root).read_text(encoding="utf-8"))
    assert doc["files"]["scripts/loop.py"]["matches"]["legacy_identifier"] >= 1


def test_vocabulary_is_documented_data_in_the_baseline(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", "def dispatch(claim):\n    return claim\n")
    assert _run(root, "--write").returncode == 0
    doc = json.loads(_baseline_path(root).read_text(encoding="utf-8"))
    assert isinstance(doc["patterns"], list) and doc["patterns"]
    assert all(isinstance(name, str) and name for name in doc["patterns"])


def test_pattern_vocabulary_drift_forces_a_re_record(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "scripts/loop.py", "def dispatch(claim):\n    return claim\n")
    assert _run(root, "--write").returncode == 0
    path = _baseline_path(root)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["patterns"] = [p for p in doc["patterns"] if p != "backcompat"]
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    r = _run(root, "check")
    assert r.returncode == 1, _out(r)
    assert "re-record" in _out(r)
