# -*- coding: utf-8 -*-
"""Contract tests for the instruction-surface retirement scan.

The scan binds instruction markdown (skills, agents, references) to the
tree it describes: a pointer must resolve, a deprecated module must not
be taught, and a retired skill name must be gone. Fixtures build tiny
trees; the offending shapes live only in string payloads so this file's
own comments and docstrings stay clean for the formal-content lints.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEVKIT = ROOT / "devkit"


def _load_module(name: str, path: Path):
    """Load by path: devkit module names must not join the shared path."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ir = _load_module("instruction_refs_under_test",
                  DEVKIT / "instruction_refs.py")
gb = _load_module("governance_binding_under_test",
                  DEVKIT / "governance_binding.py")


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _scan(root: Path, **kwargs):
    return ir.scan(root, **kwargs)


def test_missing_script_in_skill_fails(tmp_path: Path) -> None:
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRun `scripts/ghost_tool.py` before dispatch.\n")

    result = _scan(tmp_path)

    assert result["ok"] is False, result
    assert "missing_script:skills/probe/SKILL.md:scripts/ghost_tool.py" \
        in result["findings"], result


def test_existing_script_pointer_passes(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/live_tool.py", "VALUE = 1\n")
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRun `scripts/live_tool.py` before dispatch.\n")

    result = _scan(tmp_path)

    assert result["ok"] is True, result


def test_explicit_tombstone_wording_passes(tmp_path: Path) -> None:
    _write(tmp_path, "references/contracts/probe.md",
           "The `scripts/old_freshness.py` design never shipped; the "
           "register timestamp carries the role.\n")

    result = _scan(tmp_path)

    assert result["ok"] is True, result


def test_placeholder_paths_are_not_claims(tmp_path: Path) -> None:
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRun `scripts/<name>.py` after editing.\n")

    result = _scan(tmp_path)

    assert result["ok"] is True, result


def test_deprecated_module_reference_fails(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/old_face.py", "DEPRECATED = True\n")
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRank with `scripts/old_face.py` first.\n")

    result = _scan(tmp_path)

    assert result["ok"] is False, result
    assert "deprecated_ref:skills/probe/SKILL.md:old_face" \
        in result["findings"], result


def test_retired_skill_name_fails(tmp_path: Path) -> None:
    _write(tmp_path, "references/orchestration/probe.md",
           "Use probe-skill for the procedure.\n")

    result = _scan(tmp_path, retired_skills=["probe-skill"])

    assert result["ok"] is False, result
    assert "retired_skill:references/orchestration/probe.md:probe-skill" \
        in result["findings"], result


def test_retired_skill_substring_does_not_match(tmp_path: Path) -> None:
    _write(tmp_path, "references/orchestration/probe.md",
           "Use probe-skill-extra for the procedure.\n")

    result = _scan(tmp_path, retired_skills=["probe-skill"])

    assert result["ok"] is True, result


def test_agents_and_references_are_scanned(tmp_path: Path) -> None:
    _write(tmp_path, "agents/worker.md", "Call `hooks/ghost_hook.py`.\n")
    _write(tmp_path, "references/manual.md", "Call `scripts/ghost.py`.\n")

    result = _scan(tmp_path)

    keys = set(result["findings"])
    assert "missing_script:agents/worker.md:hooks/ghost_hook.py" in keys, result
    assert "missing_script:references/manual.md:scripts/ghost.py" in keys, result


def test_tombstone_registry_is_read_when_present(tmp_path: Path) -> None:
    _write(tmp_path, "references/manual.md", "Use probe-skill now.\n")
    _write(tmp_path, "devkit/skill-tombstones.jsonl",
           json.dumps({"schema": "skill-tombstone/1", "skill": "probe-skill"})
           + "\n")

    result = _scan(tmp_path)

    assert result["ok"] is False, result
    assert "retired_skill:references/manual.md:probe-skill" \
        in result["findings"], result


def test_clean_tree_passes(tmp_path: Path) -> None:
    _write(tmp_path, "scripts/live_tool.py", "VALUE = 1\n")
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRun `scripts/live_tool.py`.\n")
    _write(tmp_path, "references/manual.md",
           "The `scripts/gone.py` design never shipped.\n")

    result = _scan(tmp_path)

    assert result["ok"] is True, result


def test_real_repo_instruction_surface_is_clean() -> None:
    result = ir.scan(ROOT)

    assert result["ok"] is True, result["findings"]


def test_gate8_runs_the_instruction_sub_check() -> None:
    assert "instructions" in gb.CHECKS

    violations = gb.check_instruction_refs(ROOT, verbose=False)

    assert violations == [], violations


def test_gate8_fails_a_ghost_pointer_fixture(tmp_path: Path) -> None:
    _write(tmp_path, "skills/probe/SKILL.md",
           "# probe\n\nRun `scripts/ghost_tool.py`.\n")

    violations = gb.check_instruction_refs(tmp_path, verbose=False)

    assert any("missing_script" in v for v in violations), violations
    assert gb.check(["instructions"], root=tmp_path, verbose=False) == 1
