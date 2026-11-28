# -*- coding: utf-8 -*-
"""tests/test_verify_transitions_550.py — verify/red-team acts entered
the transition ledger (#550: action_type=verify produced (s,a,r,s')
rows).

FROZEN (#1105, owner ruling 2026-11-28): the transition ledger no
longer records — the trajectory-credit layer refuses service. The pins
below are updated to the freeze: the MECHANICAL stash scoping (a verify
act's launch stash never clobbers a pending dispatch stash for the same
claim — action-type-scoped paths) survives untouched, and the frozen
close refuses every settle (None, no row, stash intact). The credit
mapping helper (verify_credit) survives as the pure function it always
was; its wiring rode only the frozen close.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import incremental_reward as ir  # noqa: E402


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _rows(ws: Path) -> list[dict]:
    # #721: the production read face — the consolidated experience file
    # plus the legacy archive (never a direct path read)
    return ir.read_transitions(ws)


# ------------------------------------------------------ 1. stash scoping

def test_verify_stash_never_clobbers_the_dispatch_stash(tmp_path):
    """The mechanical scoping survives the freeze (#1105): two distinct
    stash files; the dispatch one is the legacy path. The frozen close
    refuses and consumes NOTHING — both stashes stay intact."""
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-1", "static-decompile")
    ir.record_launch(ws, "C-1", "verify", action_type="verify")
    assert (ws / "runs" / "dispatch-launch-C-1.json").is_file()
    assert (ws / "runs" / "dispatch-launch-C-1--verify.json").is_file()
    row_d = ir.append_transition(ws, "C-1", "TIMEOUT", r_settle=0.5)
    assert row_d is None, "the frozen close refuses every settle"
    # a refusal consumes nothing — both stashes stay
    assert (ws / "runs" / "dispatch-launch-C-1.json").is_file()
    assert (ws / "runs" / "dispatch-launch-C-1--verify.json").is_file()
    assert _rows(ws) == []


def test_verify_settle_consumes_only_the_verify_stash(tmp_path):
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-1", "static-decompile")
    ir.record_launch(ws, "C-1", "verify:redteam",
                     action_type="verify", variant="redteam")
    row = ir.append_transition(ws, "C-1", "DISPATCHED", r_settle=1.0,
                               action_type="verify", variant="redteam")
    assert row is None, "the frozen close refuses the verify settle too"
    # nothing consumed: both stashes stay pending (the mechanical
    # consume moved to the settle face — rlvr.step_grain.settle_step)
    assert (ws / "runs" / "dispatch-launch-C-1.json").is_file()
    assert (ws / "runs" / "dispatch-launch-C-1--verify.json").is_file()


# --------------------------------------------------------- 2. row shape

def test_dispatch_rows_gain_only_the_additive_column(tmp_path):
    """#1105: no rows are produced at all — the frozen ledger stays
    empty; the mechanical launch face keeps recording the stash."""
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-2", "static-decompile", propensity=0.42)
    assert (ws / "runs" / "dispatch-launch-C-2.json").is_file()
    assert ir.append_transition(
        ws, "C-2", "DISPATCHED", r_settle=1.0) is None
    assert _rows(ws) == []


def test_verify_row_carries_the_full_ledger_contract(tmp_path):
    """#1105: the ledger contract is history-only — the read face stays,
    no new verify rows are ever produced."""
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-3", "verify", action_type="verify")
    assert ir.append_transition(
        ws, "C-3", "TIMEOUT", status="verify",
        facts=2, seconds=1800.0, r_settle=0.0,
        action_type="verify", variant="verify") is None
    assert _rows(ws) == []


# ------------------------------------------------------------ 3. credit

def test_verifier_verdict_credit_mapping(tmp_path):
    """The credit mapping helper is a pure function and survives the
    freeze (its wiring rode only the frozen close)."""
    assert ir.verify_credit("verified") == 1.0
    assert ir.verify_credit("CONFIRMED") == 1.0
    assert ir.verify_credit("refuted") == 0.0
    assert ir.verify_credit("REFUTED") == 0.0
    assert ir.verify_credit("UNVERIFIED-WITH-GAP") == 0.0
    assert ir.verify_credit("TIMEOUT") == 0.0
    assert ir.verify_credit("") == 0.0
    # the frozen close banks nothing, whatever the verdict
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-4", "verify", action_type="verify")
    assert ir.append_transition(
        ws, "C-4", "DISPATCHED", r_settle=1.0,
        action_type="verify", variant="verify") is None
    assert _rows(ws) == []


# ------------------------------------------------------- 4. back-compat

def test_untyped_faces_keep_the_legacy_paths(tmp_path):
    """The mechanical untyped stash path is byte-identical; the frozen
    close refuses and leaves the stash for the mechanical settle face."""
    ws = _ws(tmp_path)
    ir.record_launch(ws, "C-5", "static-decompile")
    assert (ws / "runs" / "dispatch-launch-C-5.json").is_file()
    assert ir.append_transition(
        ws, "C-5", "DISPATCHED", r_settle=1.0) is None
    assert (ws / "runs" / "dispatch-launch-C-5.json").is_file()


def test_typed_settle_without_stash_is_a_silent_none(tmp_path):
    ws = _ws(tmp_path)
    assert ir.append_transition(
        ws, "C-6", "TIMEOUT", action_type="verify") is None
    assert _rows(ws) == []
