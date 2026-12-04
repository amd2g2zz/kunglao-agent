#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_upgrade_rc4_heartbeat_retire.py — the 0.1.6-rc4 migration.

Pins the heartbeat-topology retirement sweep (owner catch 2026-12-04:
the #1129/#1130 demolition changed workspace-facing runtime surfaces,
so rc3 -> rc4 is NOT a pure re-stamp and the upgrade script must carry
a version-specific repair):

  1. the MIGRATIONS registry carries ("0.1.6-rc4", ...) ranked between
     0.1.4 and 0.1.6 (rcN keys sort below the plain release);
  2. an rc3-origin plan replays the rc4 entry — not just the carry tail;
  3. the retire item is REPORT-ONLY on the runs/ faces: a frozen
     runs/.heartbeat.json is detected and warned, never deleted (the
     iron-rule dir is byte-invariant under this item);
  4. a clean workspace reports clean; an unreadable crontab never
     crashes the item.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

UPGRADE_PATH = SCRIPTS / "kunglao_upgrade.py"


def _load_upgrade():
    spec = importlib.util.spec_from_file_location("kunglao_upgrade_rc4",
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


class TestRegistry:
    def test_rc4_entry_sits_between_014_and_016(self, up):
        names = [v for v, _fn in up.MIGRATIONS]
        assert "0.1.6-rc4" in names
        assert names.index("0.1.4") < names.index("0.1.6-rc4") \
            < names.index("0.1.6"), names

    def test_rc4_rank_sorts_below_the_plain_release(self, up):
        assert up._vkey("0.1.6-rc4") < up._vkey("0.1.6")
        assert up._vkey("0.1.4") < up._vkey("0.1.6-rc4")

    def test_rc3_origin_replays_the_rc4_entry(self, up, tmp_path):
        plan = up._plan_migrations(up._vkey("0.1.6-rc3"), "0.1.6-rc4")
        planned = [v for v, _fn in plan]
        assert "0.1.6-rc4" in planned, planned
        assert "0.1.6-rc4" == planned[-1], planned  # carry tail after it


class TestRetireReport:
    def test_frozen_state_detected_report_only_never_deleted(
            self, up, tmp_path):
        ws = tmp_path / "ws"
        (ws / "runs").mkdir(parents=True)
        frozen = ws / "runs" / ".heartbeat.json"
        frozen.write_text('{"last_tick_ts": "2026-11-01T00:00:00Z"}',
                          encoding="utf-8")

        line = up._item_heartbeat_retire_report(ws, dry=False)

        assert "findings" in line, line
        assert frozen.exists(), "the iron-rule dir was mutated"
        assert frozen.read_text(encoding="utf-8") == \
            '{"last_tick_ts": "2026-11-01T00:00:00Z"}'

    def test_clean_workspace_reports_clean(self, up, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        line = up._item_heartbeat_retire_report(ws, dry=False)
        assert line == "heartbeat_retire_report(clean)", line

    def test_dry_form(self, up, tmp_path):
        assert up._item_heartbeat_retire_report(tmp_path, dry=True) == \
            "heartbeat_retire_report(dry)"

    def test_unreadable_crontab_never_crashes(self, up, tmp_path,
                                              monkeypatch):
        import subprocess as sp

        def boom(*a, **k):
            raise sp.SubprocessError("no crontab for this host face")

        monkeypatch.setattr(sp, "run", boom)
        ws = tmp_path / "ws"
        ws.mkdir()
        line = up._item_heartbeat_retire_report(ws, dry=False)
        assert line == "heartbeat_retire_report(clean)", line

    def test_migration_list_leads_with_the_retire_report(self, up,
                                                         tmp_path):
        items = up.migrate_to_0_1_6_rc4(tmp_path, dry=True)
        assert items[0] == "heartbeat_retire_report(dry)", items
        assert len(items) >= 8, items
