# -*- coding: utf-8 -*-
"""tests/test_gc_outface_face.py — the runtime-output #NNN detection face.

The owner ruling: formal code's RUNTIME OUTPUT carries no diary signal —
issue references inside print/raise/warn/emit strings and argparse
description/help text are process narration, not mechanism description
(the reason field of a refusal names the mechanism, never the ticket).

Calibration: the 2026-12-24 rough sweep found 93 such sites; this face
must be at least as sensitive as that sweep on the same surface, and it
must hit the sweep's named exemplar (the refusal reason in
scripts/rlvr/learning_seal.py) which the grep-shaped sweep reported.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "devkit" / "gc"

DIARY = "#" + "460"  # the marker shape, assembled (production trees are clean)


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


outface = _load_module("gc_outface_under_test", HARNESS / "outface_gc.py")


def _write(repo: Path, rel: str, text: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _lines(repo: Path) -> list[tuple[str, int, str]]:
    return [(f["path"], f["line"], f["face"])
            for f in outface.OutputFaceScan(repo).findings()]


def test_print_face_hit(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/a.py", f'print("dispatch recorded ({DIARY})")\n')
    assert any(face == "output_call" for _, _, face in _lines(tmp_path))


def test_raise_face_hit(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/b.py",
           f'verdict_requires = "{DIARY}"\n'
           f'raise ValueError("verdict requires identity ({DIARY})")\n')
    assert any(face == "raise" for _, _, face in _lines(tmp_path))


def test_argparse_description_and_help_hit(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/c.py",
           'import argparse\n'
           'ap = argparse.ArgumentParser(description="' + DIARY + ' loop arm")\n'
           'ap.add_argument("--x", help="reuse a pre-armed ws (' + DIARY + ')")\n')
    faces = {face for _, _, face in _lines(tmp_path)}
    assert faces == {"argparse"}, faces


def test_message_slot_faces_hit(tmp_path: Path) -> None:
    """detail/reason kwargs, (ok, reason) tuple returns and message-named
    assignments are output faces even without a print at the same line."""
    _write(tmp_path, "scripts/d.py",
           f'def check():\n'
           f'    return False, (f"rows never fold, {DIARY} R2a")\n')
    _write(tmp_path, "scripts/e.py",
           f'def gate():\n'
           f'    return False, "demoted (no block, {DIARY})"\n')
    _write(tmp_path, "scripts/f.py",
           f'def w():\n'
           f'    warn(f"tool observed in envelope", detail="v1 ({DIARY})")\n')
    hits = _lines(tmp_path)
    assert any(face == "message_slot" for _, _, face in hits), hits
    assert len(hits) == 3, hits


def test_negative_schema_stamps_and_comments_clean(tmp_path: Path) -> None:
    """Schema stamps ('posterior-store/1'), guard literals ('== "1"'),
    comments and docstrings are NOT runtime output — never counted."""
    _write(tmp_path, "scripts/g.py",
           'SCHEMA = "posterior-store/1"\n'
           'def ok(row):\n'
           '    return row.get("v") == "1"\n'
           '# issue 234 noted in a comment - lint territory, not output\n'
           'def doc():\n'
           '    """Narrates the design (see tracker for the ticket)."""\n'
           '    return SCHEMA\n')
    assert _lines(tmp_path) == []


def test_docstring_in_output_call_counts(tmp_path: Path) -> None:
    """A string passed AS the output payload is output, whatever its syntax
    (bare constant vs f-string parts both count)."""
    _write(tmp_path, "scripts/h.py", f'print(f"milestones ({DIARY}): done")\n')
    assert len(_lines(tmp_path)) == 1


def test_real_tree_calibration_at_least_rough_sweep() -> None:
    """At least as sensitive as the 93-site rough sweep on scripts/hooks/devkit."""
    findings = outface.OutputFaceScan(ROOT).findings()
    assert len(findings) >= 93, len(findings)


def test_real_tree_named_exemplar_hit() -> None:
    """learning_seal's refusal reason (the sweep's cited case) must hit."""
    findings = outface.OutputFaceScan(ROOT).findings()
    hit = [f for f in findings
           if f["path"] == "scripts/rlvr/learning_seal.py" and f["face"] == "message_slot"]
    assert hit, "the refusal-reason exemplar is missed"


def test_cli_json_contract(tmp_path: Path) -> None:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    repo = tmp_path
    _write(repo, "scripts/a.py", f'print("x {DIARY}")\n')
    proc = subprocess.run(
        [sys.executable, str(HARNESS / "outface_gc.py"), "scan", "--json"],
        cwd=str(repo), capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr[-1000:]
    doc = json.loads(proc.stdout)
    assert doc["leg"] == "outface_gc"
    assert doc["counts"]["total"] == 1
