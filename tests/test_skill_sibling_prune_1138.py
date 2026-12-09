#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Upgrade prune scope: a sibling <ws>/.claude/skills/<user-skill>/ is
never orphan material (issue 1138, task 1.2 — design D1's pin).

deployed_refresh._scan_orphans walks ONLY the parents of manifest
destinations. The skill tree's manifest coverage is
.claude/skills/kunglao-agent/** (deploy_manifest.SKILL_PACKAGE_DEST), so
.claude/skills itself is never a scan root and an operator-authored
sibling skill directory is outside the prune's reach. That is a
structural property of the CURRENT manifest, not a designed carve-out:
a future manifest dest landing DIRECTLY under .claude/skills/ would
widen the scan onto every operator skill. Three pins:

  1. the upgrade transaction's prune (deployed_refresh.prune_outright)
     leaves a sibling skill byte-untouched while still sweeping
     manifest-unknown junk INSIDE the covered kunglao-agent package
     tree — the control proving the scan ran (survival by scope, not by
     a disabled prune);
  2. the standalone refresh face (backup-then-remove) obeys the same
     scope;
  3. the tripwire: no manifest dest sits directly under .claude/skills
     — the moment one does, this goes red BEFORE the first operator
     skill is swept.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import deployed_refresh as dr  # noqa: E402
import deploy_manifest as dm  # noqa: E402

#: sibling bytes unique to this probe — never a newline-normalized
#: variant of any manifest source, so _scan_orphans' sha-known escape
#: hatch cannot be what spares it
SIBLING_SKILL_MD = (
    "---\n"
    "name: my-own-skill\n"
    "description: operator-authored local skill (1138 probe)\n"
    "---\n\n"
    "# my-own-skill\n\n1138-skill-crystallization sibling probe bytes\n"
)

#: manifest-unknown junk INSIDE the covered package tree — the prune's
#: real target in every scenario
COVERED_JUNK_MD = "# superseded scaffolding (1138 probe)\n"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """refresh()'s dep-gap detail probes the operator's framework env
    under $HOME — pin it to an empty fake so the fixture workspace is
    the only real thing this test reads."""
    home = tmp_path / "fake-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _write_sibling(ws: Path) -> Path:
    skill = ws / ".claude" / "skills" / "my-own-skill" / "SKILL.md"
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text(SIBLING_SKILL_MD, encoding="utf-8")
    return skill


def _write_covered_tree_with_junk(ws: Path) -> Path:
    """A minimal deployed-skill-package shape: a file AT a manifest
    dest (spared by the dest check — its bytes are irrelevant to the
    scan) plus manifest-unknown junk beside it."""
    pkg = ws / ".claude" / "skills" / "kunglao-agent"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "SKILL.md").write_text("# stale local router copy\n",
                                  encoding="utf-8")
    junk = pkg / "STALE-1138.md"
    junk.write_text(COVERED_JUNK_MD, encoding="utf-8")
    return junk


# --------------------------------------------------------------------------
# 1. the upgrade transaction's prune step
# --------------------------------------------------------------------------

def test_prune_outright_never_visits_sibling_skill_dir(tmp_path):
    # Arrange
    ws = tmp_path / "ws"
    ws.mkdir()
    sibling = _write_sibling(ws)
    junk = _write_covered_tree_with_junk(ws)

    # Act
    removed = dr.prune_outright(ws)

    # Assert
    assert sibling.read_text(encoding="utf-8") == SIBLING_SKILL_MD, \
        "the upgrade prune swept an operator-authored sibling skill"
    assert not junk.exists(), \
        "manifest-unknown junk inside the covered tree must still go"
    assert junk.relative_to(ws).as_posix() in removed, removed


# --------------------------------------------------------------------------
# 2. the standalone refresh face (backup-then-remove)
# --------------------------------------------------------------------------

def test_refresh_orphan_guard_never_visits_sibling_skill_dir(tmp_path):
    # Arrange
    ws = tmp_path / "ws"
    ws.mkdir()
    sibling = _write_sibling(ws)
    junk = _write_covered_tree_with_junk(ws)

    # Act
    detail = dr.refresh(ws)

    # Assert
    assert sibling.read_text(encoding="utf-8") == SIBLING_SKILL_MD, \
        f"the refresh orphan guard swept a sibling skill ({detail})"
    assert not junk.exists(), \
        "manifest-unknown junk inside the covered tree must be pruned"
    backup = (ws / "runs" / "deploy-backup-orphan" / "skills"
              / "kunglao-agent" / "STALE-1138.md")
    assert backup.is_file(), "junk must be backed up before removal"


# --------------------------------------------------------------------------
# 3. the scan-scope tripwire
# --------------------------------------------------------------------------

def test_no_manifest_dest_widens_the_scan_onto_sibling_skills():
    # Arrange
    dests = {e["dest"] for e in dm.build_entries()}

    # Act
    parents = {Path(dest).parent.as_posix() for dest in dests}

    # Assert
    assert ".claude/skills" not in parents, (
        "a manifest dest now sits directly under .claude/skills — "
        "_scan_orphans would rglob the whole sibling surface and sweep "
        "operator-authored skills on the next upgrade")
