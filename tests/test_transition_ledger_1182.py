# -*- coding: utf-8 -*-
"""tests/test_transition_ledger_1182.py — the frozen-history read face.

The retired trajectory-credit module was the transition ledger's writer
and reader. The writer is gone (the layer is frozen); the read face moves
here for the history that already exists: sealed transition rows in the
consolidated experience family, plus the verdict-to-credit mapping the
readers use.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import consolidated_ledger, transition_ledger  # noqa: E402


def test_read_transitions_filters_by_schema(tmp_path) -> None:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    assert consolidated_ledger.append(
        ws, "experience",
        {"schema": "transition/1", "dispatch_id": "C-1"})
    assert consolidated_ledger.append(
        ws, "experience",
        {"schema": "q-cell-obs/1", "dispatch_id": "C-1"})
    rows = transition_ledger.read_transitions(ws)
    assert [r["schema"] for r in rows] == ["transition/1"]


def test_read_transitions_absent_is_empty(tmp_path) -> None:
    ws = tmp_path / "empty"
    ws.mkdir()
    assert transition_ledger.read_transitions(ws) == []


def test_verify_credit_mapping() -> None:
    assert transition_ledger.verify_credit("verified") == 1.0
    assert transition_ledger.verify_credit("CONFIRMED") == 1.0
    assert transition_ledger.verify_credit("refuted") == 0.0
    assert transition_ledger.verify_credit("unverified-with-gap") == 0.0
