# -*- coding: utf-8 -*-
"""The skill-create capability: stage a candidate from a SKILL.md file.

The lifecycle contract names an authoring capability; this is its real
face. Staging only — the active tree is never written. Validation before
any directory is created: parseable frontmatter, the requested name,
non-empty description, and a valid executable cue.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "skill_create.py"
SKILL = "probe-skill"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _md(name: str = SKILL, cue: str | None = "true",
        description: str = "probe skill") -> str:
    lines = ["---", f"name: {name}", f"description: {description}"]
    if cue is not None:
        lines += ["cue:", f"  check: {json.dumps(cue)}", "  timeout: 5"]
    lines += ["---", "", "# probe skill", ""]
    return "\n".join(lines)


def _run(ws: Path, name: str, text: str, *extra: str):
    src = ws / "candidate.md"
    src.write_text(text, encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(ws), name,
         "--from", str(src), "--json", *extra],
        capture_output=True, text=True)


def _out(run: subprocess.CompletedProcess) -> dict:
    assert run.stdout.strip(), (run.returncode, run.stdout, run.stderr)
    return json.loads(run.stdout)


def test_valid_candidate_lands_in_staging_only(tmp_path):
    ws = _ws(tmp_path)
    run = _run(ws, SKILL, _md())
    assert run.returncode == 0, (run.stdout, run.stderr)
    out = _out(run)
    assert out["created"] is True, out
    staged = ws / ".claude" / "skill-staging" / SKILL / "SKILL.md"
    assert staged.is_file()
    assert not (ws / ".claude" / "skills" / SKILL).exists()


def test_missing_cue_is_refused_before_any_write(tmp_path):
    ws = _ws(tmp_path)
    run = _run(ws, SKILL, _md(cue=None))
    assert run.returncode == 2, (run.stdout, run.stderr)
    assert "cue" in run.stderr, run.stderr
    assert not (ws / ".claude" / "skill-staging").exists()


def test_name_mismatch_is_refused(tmp_path):
    ws = _ws(tmp_path)
    run = _run(ws, SKILL, _md(name="other-skill"))
    assert run.returncode == 2, (run.stdout, run.stderr)
    assert "name-mismatch" in run.stderr, run.stderr
    assert not (ws / ".claude" / "skill-staging").exists()


def test_missing_description_is_refused(tmp_path):
    ws = _ws(tmp_path)
    run = _run(ws, SKILL, _md(description=""))
    assert run.returncode == 2, (run.stdout, run.stderr)
    assert "description" in run.stderr, run.stderr


def test_active_name_collision_is_refused(tmp_path):
    ws = _ws(tmp_path)
    active = ws / ".claude" / "skills" / SKILL
    active.mkdir(parents=True)
    (active / "SKILL.md").write_text(_md(), encoding="utf-8")
    run = _run(ws, SKILL, _md())
    assert run.returncode == 2, (run.stdout, run.stderr)
    assert "already in use" in run.stderr, run.stderr
    assert not (ws / ".claude" / "skill-staging" / SKILL).exists()


def test_the_cli_is_registered_in_the_script_catalog():
    catalog = (REPO / "scripts" / "README.md").read_text(encoding="utf-8")
    assert "`skill_create.py`" in catalog


def test_the_cli_states_the_staging_only_contract():
    source = SCRIPT.read_text(encoding="utf-8")
    assert ".claude/skill-staging" in source
    assert ".claude/skills" in source
