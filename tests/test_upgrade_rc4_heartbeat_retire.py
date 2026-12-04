#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_upgrade_rc4_heartbeat_retire.py — the rc4 retire report.

Pins the heartbeat-topology retirement face (owner catch 2026-12-04:
the #1129/#1130 demolition changed workspace-facing runtime surfaces,
so an rc3 workspace upgrading past rc4 must be told about the retired
faces):

  1. the retire report rides the UNIVERSAL CARRY TAIL (not a registry
     entry — rc origins rank to base, so an rc-keyed entry would skip
     the very rc origins it targets; first CI run of PR #1134 caught
     exactly that shape);
  2. an rc3 -> rc4 plan is carry-tail-only and the tail's head IS the
     retire report;
  3. REPORT-ONLY on the runs/ faces: a frozen runs/.heartbeat.json is
     detected and warned, never deleted (iron-rule dir byte-invariant);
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


class TestRegistryAndTail:
    def test_registry_carries_no_rc_entries(self, up):
        names = [v for v, _fn in up.MIGRATIONS]
        assert names == ["0.1.3", "0.1.4", "0.1.6"], names

    def test_carry_tails_head_is_the_retire_report(self, up, tmp_path):
        tail = up._carry_tail(tmp_path, dry=True)
        assert tail[0] == "heartbeat_retire_report(dry)", tail
        assert any(i.startswith("template_stamp_refresh")
                   for i in tail), tail

    def test_rc3_to_rc4_plan_is_carry_only_and_reports(self, up,
                                                       tmp_path):
        plan = up._plan_migrations(up._vkey("0.1.6-rc3"), "0.1.6-rc4")
        assert len(plan) == 1, plan  # the registry contributes nothing
        version, fn = plan[0]
        assert version == "0.1.6-rc4"
        items = fn(tmp_path, dry=True)
        assert items[0] == "heartbeat_retire_report(dry)", items

    def test_pre_rc4_origin_also_gets_the_report(self, up, tmp_path):
        plan = up._plan_migrations(up._vkey("0.1.5"), "0.1.6-rc4")
        versions = [v for v, _fn in plan]
        assert versions == ["0.1.6", "0.1.6-rc4"], versions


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
