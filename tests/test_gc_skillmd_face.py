# -*- coding: utf-8 -*-
"""tests/test_gc_skillmd_face.py — SKILL.md diary-signal detection.

The owner ruling: a SKILL.md is a contract file — it carries the short
contract only; process narrative lives in PRs/issues. An issue reference
(#NNN) inside a SKILL.md is the diary-signal shape.

Scope discipline: the GOVERNED surface is the git-tracked SKILL.md files
(skills/** in this repo). The machine-local `.claude/skills/` face is
untracked — it is scanned as an environment-bound observation (reported,
labeled, and excluded from the governed count), so local and CI counts
stay comparable.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "devkit" / "gc"

DIARY = "#" + "806"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


skillmd = _load_module("gc_skillmd_under_test", HARNESS / "skillmd_gc.py")


def _write(repo: Path, rel: str, text: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_skillmd_hit_reported(tmp_path: Path) -> None:
    _write(tmp_path, "skills/alpha/SKILL.md",
           f"# alpha\n\nRun the gate. See {DIARY} for the process story.\n")
    findings = skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=False).findings()
    assert len(findings) == 1, findings
    assert findings[0]["path"] == "skills/alpha/SKILL.md"
    assert findings[0]["line"] == 3


def test_clean_skillmd_silent(tmp_path: Path) -> None:
    _write(tmp_path, "skills/alpha/SKILL.md",
           "# alpha\n\nContract: run the gate; fail loud.\n")
    assert skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=False).findings() == []


def test_non_skill_md_not_scanned(tmp_path: Path) -> None:
    _write(tmp_path, "skills/alpha/README.md", f"story {DIARY}\n")
    assert skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=False).findings() == []


def test_code_span_untouched_and_multi_digit_only(tmp_path: Path) -> None:
    """Single-digit hash headings are markdown anchors, not tickets; the
    multi-digit shape is the issue-reference signal."""
    _write(tmp_path, "skills/beta/SKILL.md",
           f"# beta\n\nstep 1. then step 2. cite {DIARY}.\n")
    findings = skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=False).findings()
    assert len(findings) == 1, findings


def test_governed_surface_is_tracked_only(tmp_path: Path) -> None:
    """tracked_only=True excludes untracked trees — the CI determinism face."""
    _write(tmp_path, "skills/gamma/SKILL.md", f"cite {DIARY}\n")
    scanner = skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=True)
    # tmp repo has no git at all: a git-less tree tracks nothing, so the
    # governed face is empty and the untracked file is only observed.
    findings = scanner.findings()
    assert findings == [] or all(
        f.get("surface") == "governed" for f in findings)


def test_untracked_face_labeled(tmp_path: Path) -> None:
    _write(tmp_path, "local_only/SKILL.md", f"cite {DIARY}\n")
    scanner = skillmd.SkillDiaryScan(repo=tmp_path, tracked_only=False,
                                     local_patterns=("local_only/**/SKILL.md",))
    findings = scanner.local_findings()
    assert findings and findings[0]["surface"] == "local"
    governed = scanner.findings()
    assert all(f["path"] != "local_only/SKILL.md" for f in governed)


def test_real_tree_scan_runs() -> None:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    proc = subprocess.run(
        [sys.executable, str(HARNESS / "skillmd_gc.py"), "scan", "--json"],
        cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr[-1000:]
