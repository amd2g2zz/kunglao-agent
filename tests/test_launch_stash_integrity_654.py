# -*- coding: utf-8 -*-
"""tests/test_launch_stash_integrity_654.py — launch-stash lifecycle.

The mechanical stash face: per-launch attempt ids, action-type-scoped
siblings, and the end-of-run orphan sweep (a stash with no committed
transition row for its (claim, action_type) is an orphan). The sweep
reads the frozen transition history and never writes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import consolidated_ledger, launch_stash  # noqa: E402


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _settle_row(claim: str, action_type: str = "dispatch") -> None:
    return {"schema": "transition/1", "dispatch_id": claim,
            "action_type": action_type, "ts": "2026-01-01T00:00:00Z"}


def test_record_launch_stamps_an_attempt_id(tmp_path) -> None:
    ws = _ws(tmp_path)
    doc = launch_stash.record_launch(ws, "C-1", "strings-first")
    assert doc is not None and len(doc["attempt_id"]) == 12


def test_typed_stashes_carry_independent_attempt_ids(tmp_path) -> None:
    ws = _ws(tmp_path)
    dispatch = launch_stash.record_launch(ws, "C-3", "strings-first")
    verify = launch_stash.record_launch(
        ws, "C-3", "verify", action_type="verify")
    assert dispatch is not None and verify is not None
    assert dispatch["attempt_id"] != verify["attempt_id"]
    assert (ws / "runs" / "dispatch-launch-C-3.json").is_file()
    assert (ws / "runs" / "dispatch-launch-C-3--verify.json").is_file()


def test_sweep_flags_orphan_with_one_warn(tmp_path, capsys) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(
        ws, "C-005", "x", action_type="verify") is not None
    orphans = launch_stash.sweep_orphan_launches(ws)
    assert [o["claim"] for o in orphans] == ["C-005"]
    assert "launch_stash.sweep_orphan_launches" in capsys.readouterr().err


def test_sweep_clean_when_the_pair_has_a_transition_row(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "C-1", "x") is not None
    assert consolidated_ledger.append(
        ws, "experience", _settle_row("C-1")) is True
    assert launch_stash.sweep_orphan_launches(ws) == []


def test_sweep_is_action_type_scoped(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert launch_stash.record_launch(ws, "C-1", "x") is not None
    assert launch_stash.record_launch(
        ws, "C-1", "verify", action_type="verify") is not None
    assert consolidated_ledger.append(
        ws, "experience", _settle_row("C-1")) is True
    orphans = launch_stash.sweep_orphan_launches(ws)
    assert [(o["claim"], o["action_type"]) for o in orphans] == [
        ("C-1", "verify")]


def test_sweep_reads_foreign_stash_from_the_filename(tmp_path) -> None:
    ws = _ws(tmp_path)
    doc = {"schema": "parked-envelope/1", "status": "PARKED",
           "wake": {"claim": "C-foreign"}}
    (ws / "runs" / "dispatch-launch-C-foreign.json").write_text(
        json.dumps(doc), encoding="utf-8")
    orphans = launch_stash.sweep_orphan_launches(ws)
    assert [o["claim"] for o in orphans] == ["C-foreign"]


def test_sweep_never_raises_on_a_broken_workspace(tmp_path) -> None:
    assert launch_stash.sweep_orphan_launches(tmp_path / "absent") == []
