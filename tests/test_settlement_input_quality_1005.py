# -*- coding: utf-8 -*-
"""tests/test_settlement_input_quality_1005.py — the informed settlement
input carries the value question, a resolvable rules pin, and evidence.

The live audit found three defects on the production park path (the
audit's own pins carry over to the informed park):

  1. QUESTION — a caller that passed nothing parked ``question: ""``.
     The writer resolves the question itself (register
     ``answers_question`` through ``task_spec.primary_questions``), so
     omission cannot re-open the hole.
  2. RULES PIN — the doc pins the RESOLVED ABSOLUTE rules path (a
     slash-stripped normalized string was neither absolute nor
     ws-relative: the settler could not open the table).
  3. EMPTY WINDOW — a zero-artifact doc refuses at the builder AND the
     settlement gate (a zero-evidence ruling cannot settle).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS), str(ROOT / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from _factories import write_claims_register  # noqa: E402
import rlvr.settlement_scorer as scorer  # noqa: E402 — facade-neutral form
from rlvr import settlement_gate as gate  # noqa: E402

QUESTION = "Does the sample carry a second-stage loader?"
ARTIFACT = "evidence/raw-step.bin"
STEP = "rl-1-s1"


def _ws(tmp_path: Path, *, answers="q1", spec=None) -> Path:
    ws = tmp_path / ("ws-" + str(abs(hash(str(tmp_path))) % 10000))
    (ws / "evidence").mkdir(parents=True)
    (ws / ARTIFACT).write_bytes(b"raw-step-artifact-bytes")
    (ws / "runs").mkdir()
    claim = {"id": "C-1", "status": "IN_PROGRESS"}
    if answers is not None:
        claim["answers_question"] = answers
    write_claims_register(ws, [claim])
    if spec is not None:
        (ws / "task_spec.yaml").write_text(spec, encoding="utf-8")
    return ws


CANONICAL_SPEC = (
    "primary_questions:\n"
    "  - id: q1\n"
    f"    q: {QUESTION}\n"
    "    need: yes_no_with_evidence\n"
)


# ------------------------------------------------------- 1. the question

def test_claim_question_resolves_register_through_task_spec(tmp_path) -> None:
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    assert gate.claim_question(ws, "C-1") == QUESTION


def test_claim_question_supports_the_legacy_shapes(tmp_path) -> None:
    """The canonical parse accepts three shapes; the text lookup must
    not silently know only one of them."""
    legacy_list = _ws(tmp_path / "a", spec=(
        "primary_questions:\n  - q1: legacy one-key text\n"))
    assert gate.claim_question(legacy_list, "C-1") == "legacy one-key text"
    mapping = _ws(tmp_path / "b", spec=(
        "primary_questions:\n  q1: top-level mapping text\n"))
    assert gate.claim_question(mapping, "C-1") == "top-level mapping text"
    bare = _ws(tmp_path / "c", spec="primary_questions:\n  - q1\n")
    assert gate.claim_question(bare, "C-1") == "q1"


def test_claim_question_degrades_to_empty_never_guesses(tmp_path) -> None:
    assert gate.claim_question(_ws(tmp_path / "a"), "C-1") == ""
    assert gate.claim_question(
        _ws(tmp_path / "b", answers=None, spec=CANONICAL_SPEC), "C-1") == ""
    assert gate.claim_question(
        _ws(tmp_path / "c", answers="q9", spec=CANONICAL_SPEC), "C-1") == ""
    assert gate.claim_question(
        _ws(tmp_path / "d", spec=CANONICAL_SPEC), "C-404") == ""


def test_park_input_fills_the_question_by_default(tmp_path) -> None:
    """The production defect was a caller that passed nothing. The
    writer resolves the question itself, so a future caller cannot
    re-open the hole by omission."""
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    doc = gate.park_input(ws, "C-1", STEP, [ARTIFACT])["doc"]
    assert doc["question"] == QUESTION


def test_park_input_keeps_an_explicit_empty_question(tmp_path) -> None:
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    doc = gate.park_input(ws, "C-1", STEP, [ARTIFACT],
                          question="")["doc"]
    assert doc["question"] == ""


# ------------------------------------------------------ 2. the rules pin

def test_the_rules_pin_is_absolute_and_resolvable(tmp_path) -> None:
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    rules = tmp_path / "reward-rules.yaml"
    rules.write_text("rules: synthetic-settlement-rules\n", encoding="utf-8")
    doc = gate.park_input(ws, "C-1", STEP, [ARTIFACT],
                          rules_path=rules)["doc"]
    pinned = doc["rules"]["path"]
    assert os.path.isabs(pinned), (
        "the settler must be able to OPEN the table it rules under; a "
        f"slash-stripped host path is neither absolute nor ws-relative: "
        f"{pinned!r}")
    assert Path(pinned) == rules.resolve()
    assert scorer.check_input(doc)["ok"] is True


# -------------------------------------------------- 3. the empty window

def test_settler_input_refuses_an_empty_artifact_window(tmp_path) -> None:
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    with pytest.raises(ValueError, match="artifact"):
        scorer.informed_input(ws, claim="C-1", step_id=STEP,
                              artifact_paths=[])


def test_park_input_refuses_an_empty_artifact_window(tmp_path) -> None:
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    with pytest.raises(ValueError, match="artifact"):
        gate.park_input(ws, "C-1", STEP, [])


def test_a_zero_artifact_parked_doc_never_settles(tmp_path) -> None:
    """The trust wall, not just the writer: a hand-crafted doc with no
    pinned bytes must not settle."""
    ws = _ws(tmp_path, spec=CANONICAL_SPEC)
    parked = gate.park_input(ws, "C-1", STEP, [ARTIFACT])
    doc = json.loads((ws / parked["path"]).read_text(encoding="utf-8"))
    doc["artifacts"] = []
    (ws / parked["path"]).write_text(
        json.dumps(doc, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8")
    gate.record_settler_launch(ws, "C-1", "sess-1", step_id=STEP)
    verdict = {"schema": "settlement-verdict/1",
               "identity": "settler:sess-1", "claim": "C-1",
               "step_id": STEP,
               "actions": [{"action_id": STEP, "credit": 1.0,
                            "evidence": []}],
               "trajectory_credit": 1.0}
    gate.write_sealed_verdict(ws, STEP, verdict)
    (ws / "runs" / "verify-redteam-C-1.md").write_text(
        "verdict: CONFIRMED\nclaim: C-1\n", encoding="utf-8")
    res = gate.settle(ws, "C-1", step_id=STEP, oracle_verdict="pass")
    assert res["settled"] is False
    assert "artifact" in res["reason"]
