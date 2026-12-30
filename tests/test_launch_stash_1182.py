# -*- coding: utf-8 -*-
"""tests/test_launch_stash_1182.py — the mechanical dispatch-launch stash.

The successor face extracted from the retired trajectory-credit module:
one stash doc per (claim, action_type), the single-token path wall, the
attempt-id stamp, the current-dispatch read, and the end-of-run orphan
sweep (which reads the frozen transition history read-only).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import launch_stash  # noqa: E402


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def test_record_launch_stamps_schema_and_attempt_id(tmp_path) -> None:
    ws = _ws(tmp_path)
    doc = launch_stash.record_launch(ws, "C-1", "strings-first", phi=0.25)
    assert doc is not None
    assert doc["schema"] == launch_stash.LAUNCH_SCHEMA
    assert doc["claim"] == "C-1"
    assert doc["a"] == "strings-first"
    assert doc["phi"] == 0.25
    assert len(doc["attempt_id"]) == 12
    on_disk = json.loads(
        launch_stash.launch_path(ws, "C-1", "dispatch")
        .read_text(encoding="utf-8"))
    assert on_disk["schema"] == launch_stash.LAUNCH_SCHEMA


def test_typed_action_gets_its_own_stash(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(
        ws, "C-2", "x", action_type="verify") is not None
    assert not (ws / "runs" / "dispatch-launch-C-2.json").exists()
    typed = ws / "runs" / "dispatch-launch-C-2--verify.json"
    assert typed.is_file()


def test_path_wall_refuses_traversal_tokens(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "x/../../evil", "a") is None
    assert launch_stash.record_launch(
        ws, "C-1", "a", action_type="/abs") is None
    assert not (ws / "victim.json").exists()


def test_current_dispatch_id_reads_the_stash(tmp_path) -> None:
    ws = _ws(tmp_path)
    doc = launch_stash.record_launch(
        ws, "C-3", "a", dispatch_id="disp-9")
    assert doc is not None
    assert launch_stash.current_dispatch_id(ws, "C-3") == "disp-9"
    assert launch_stash.current_dispatch_id(ws, "C-404") is None


