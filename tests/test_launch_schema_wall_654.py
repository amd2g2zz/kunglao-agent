# -*- coding: utf-8 -*-
"""tests/test_launch_schema_wall_654.py — the launch-stash schema wall.

``record_launch`` stamps ``dispatch-launch/1`` and the settle/barrier
reader treats a status-bearing or foreign-schema doc parked in the
namespace as NOT launch state (the 1-F3 wall): such a doc is skipped,
never consumed, never guessed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import launch_stash, step_settle  # noqa: E402


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _write_stash(ws: Path, doc: dict, name: str = "dispatch-launch-C-4.json"):
    (ws / "runs" / name).write_text(json.dumps(doc), encoding="utf-8")


def test_record_launch_stamps_schema(tmp_path) -> None:
    ws = _ws(tmp_path)
    doc = launch_stash.record_launch(ws, "C-1", "static", phi=0.25)
    assert doc["schema"] == launch_stash.LAUNCH_SCHEMA
    on_disk = json.loads(
        launch_stash.launch_path(ws, "C-1", "dispatch")
        .read_text(encoding="utf-8"))
    assert on_disk["schema"] == launch_stash.LAUNCH_SCHEMA


def test_parked_envelope_is_not_launch_state(tmp_path) -> None:
    ws = _ws(tmp_path)
    _write_stash(ws, {"schema": "parked-envelope/1", "status": "PARKED",
                      "claim": "C-4", "wake": {}})
    assert step_settle.pending_step(ws) is None


def test_foreign_schema_is_not_launch_state(tmp_path) -> None:
    ws = _ws(tmp_path)
    _write_stash(ws, {"schema": "foreign/2", "claim": "C-4"})
    assert step_settle.pending_step(ws) is None


def test_legacy_schemaless_stash_is_launch_state(tmp_path) -> None:
    ws = _ws(tmp_path)
    _write_stash(ws, {"claim": "C-4", "ts": "2026-01-01T00:00:00Z",
                      "action_type": "dispatch", "attempt_id": ""})
    pending = step_settle.pending_step(ws)
    assert pending is not None and pending["claim"] == "C-4"
