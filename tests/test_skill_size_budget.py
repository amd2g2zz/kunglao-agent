# -*- coding: utf-8 -*-
"""Skill text budget — a hard 40 KiB cap on every shipped skill entry file.

Loading a skill alone must not burn the session's context before any work
starts. The cap is a shrink-only ratchet: a skill may get smaller, never
larger than 40,960 bytes (40 KiB), and long-form narrative belongs in
``references/`` behind one-line pointers instead of the always-loaded
``SKILL.md``.

The pin is deliberately mechanical: byte size on disk, every
``skills/*/SKILL.md`` file, no exemptions.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"

#: hard cap, inclusive (40 KiB)
SKILL_CAP_BYTES = 40_960


def _skill_files() -> list[Path]:
    return sorted(SKILLS.glob("*/SKILL.md"))


def test_cap_covers_the_shipped_skill_surface() -> None:
    """Sanity: the glob actually reaches the shipped skill entry files."""
    rels = [p.relative_to(ROOT).as_posix() for p in _skill_files()]
    assert "skills/kunglao-agent/SKILL.md" in rels
    for rel in ("skills/init/SKILL.md", "skills/analysis/SKILL.md",
                "skills/resume/SKILL.md", "skills/upgrade/SKILL.md",
                "skills/help/SKILL.md"):
        assert rel in rels, f"skill entry file not covered by the cap: {rel}"


def test_every_skill_entry_file_is_under_the_cap() -> None:
    """Every skills/*/SKILL.md is <= 40,960 bytes."""
    over = {
        p.relative_to(ROOT).as_posix(): p.stat().st_size
        for p in _skill_files()
        if p.stat().st_size > SKILL_CAP_BYTES
    }
    assert not over, (
        f"skill entry files over the {SKILL_CAP_BYTES}-byte cap: {over}; "
        "move long-form narrative into references/ behind one-line pointers"
    )
