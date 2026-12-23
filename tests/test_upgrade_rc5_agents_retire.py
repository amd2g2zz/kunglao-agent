#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_upgrade_rc5_agents_retire.py — the rc5 retire sweep.

Pins the specialist-agent retirement sweep (the 1135 single-worker
topology moved the five analysis specialists byte-identical to
references/methods/ playbooks):

  1. THE ORPHAN PRUNE DOES NOT COVER the five deployed agent files —
     each IS a recognizable manifest-source byte-variant (the
     relocated playbook), so the deployed_refresh double-confirm rule
     leaves it in place; the behavioral gap is pinned here against the
     real manifest + the real playbook bytes (the sweep is the fix);
  2. the sweep removes EXACTLY the five retired agents from
     <ws>/.claude/agents/ — core agents, user-authored agents and
     everything outside the agents dir survive untouched;
  3. a manifest-DECLARED name is never removed (a future release may
     re-add one; the transaction deploys it in step 3, seconds before
     the carry tail runs);
  4. clean workspace reports clean; dry reports dry; a second run
     over an already-swept workspace is a noop (idempotent);
  5. the sweep rides the universal carry tail (rc origins rank to
     base, so rc-keyed registry entries would skip the very rc origins
     they target — the rc4 retire report's lesson, first PR-1134 CI
     run) — an rc4 -> rc5 plan replays it.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

UPGRADE_PATH = SCRIPTS / "kunglao_upgrade.py"


def _load_upgrade():
    spec = importlib.util.spec_from_file_location("kunglao_upgrade_rc5",
                                                  UPGRADE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "fake-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KUNGLAO_UPGRADE_NO_UV_SYNC", "1")
    return home


@pytest.fixture
def up():
    return _load_upgrade()


@pytest.fixture
def retired_ws(tmp_path):
    """A deployed rc4-shaped agents dir: the five retired specialists
    (real rc4 bytes) + one surviving core agent."""
    ws = tmp_path / "ws"
    agents = ws / ".claude" / "agents"
    agents.mkdir(parents=True)
    for name in _load_upgrade().RETIRED_AGENTS:
        shutil.copy2(REPO / "references" / "methods" / name,
                     agents / name)
    shutil.copy2(REPO / "agents" / "kunglao-worker.md",
                 agents / "kunglao-worker.md")
    return ws


class TestPruneGap:
    def test_relocated_bytes_survive_the_orphan_prune(self, retired_ws):
        """The defect the sweep exists for, pinned behaviorally: the
        five deployed agent files are byte-variants of manifest
        sources (the playbooks), so prune_outright removes nothing."""
        import deployed_refresh as dr
        removed = dr.prune_outright(retired_ws)
        survivors = {p.name for p in (retired_ws / ".claude" / "agents")
                     .glob("*.md")}
        assert removed == [], removed
        expected = set(_load_upgrade().RETIRED_AGENTS) \
            | {"kunglao-worker.md"}
        assert survivors == expected, survivors


class TestSweep:
    def test_removes_exactly_the_five_retired(self, up, retired_ws):
        agents = retired_ws / ".claude" / "agents"
        (agents / "user-authored.md").write_text(
            "user content\n", encoding="utf-8")

        line = up._item_retired_agents_sweep(retired_ws, dry=False)

        assert line.startswith("retired_agents_sweep(removed="), line
        for name in up.RETIRED_AGENTS:
            assert not (agents / name).exists(), name
        assert (agents / "kunglao-worker.md").exists(), \
            "a core agent was removed"
        assert (agents / "user-authored.md").exists(), \
            "a user-authored agent was removed"

    def test_clean_workspace_reports_clean(self, up, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        line = up._item_retired_agents_sweep(ws, dry=False)
        assert line == "retired_agents_sweep(clean)", line

    def test_dry_form(self, up, tmp_path):
        line = up._item_retired_agents_sweep(tmp_path / "ws", dry=True)
        assert line == "retired_agents_sweep(dry)", line

    def test_idempotent_second_run_is_clean(self, up, retired_ws):
        first = up._item_retired_agents_sweep(retired_ws, dry=False)
        assert first.startswith("retired_agents_sweep(removed="), first
        second = up._item_retired_agents_sweep(retired_ws, dry=False)
        assert second == "retired_agents_sweep(clean)", second

    def test_manifest_declared_name_is_never_removed(
            self, up, retired_ws, monkeypatch):
        """A future release re-adding one of the names to the manifest
        re-deploys it in transaction step 3 — the sweep must not delete
        the fresh copy."""
        import deploy_manifest
        real = deploy_manifest.build_entries
        def patched():
            entries = real()
            return entries + [{
                "src": "agents/floss-filter.md",
                "dest": ".claude/agents/floss-filter.md",
                "kind": "asset",
                "sha256": "0" * 64}]
        monkeypatch.setattr(deploy_manifest, "build_entries", patched)

        line = up._item_retired_agents_sweep(retired_ws, dry=False)
        agents = retired_ws / ".claude" / "agents"
        assert line.startswith("retired_agents_sweep(removed="), line
        assert "floss-filter" not in line, line  # skipped, not removed
        assert (agents / "floss-filter.md").exists(), \
            "a manifest-declared agent was removed"
        for name in up.RETIRED_AGENTS:
            if name == "floss-filter.md":
                continue
            assert not (agents / name).exists(), name


class TestCarryTail:
    def test_carry_tails_carry_the_sweep(self, up, tmp_path):
        tail = up._carry_tail(tmp_path, dry=True)
        assert "retired_agents_sweep(dry)" in tail, tail
        # the rc4 heartbeat retire report is gone (#1235): the sweep is
        # the tail's first item now
        assert tail[0] == "retired_agents_sweep(dry)", tail

    def test_rc4_to_rc5_plan_is_carry_only_and_sweeps(self, up, tmp_path):
        plan = up._plan_migrations(up._vkey("0.1.6-rc4"), "0.1.6-rc5")
        assert len(plan) == 1, plan  # the registry contributes nothing
        version, fn = plan[0]
        assert version == "0.1.6-rc5"
        items = fn(tmp_path, dry=True)
        assert "retired_agents_sweep(dry)" in items, items