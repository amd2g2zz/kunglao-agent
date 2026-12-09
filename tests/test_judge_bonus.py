# -*- coding: utf-8 -*-
"""tests/test_judge_bonus.py — the judge capped-bonus face (WP-R7 shape).

The superseding ruling's shape: reward is script-primary; the LLM judge
pays an EXTRA bonus only, capped, non-negative, on top of the untouched
ladder/step faces. Four pins the slice brief demands:

  1. citation wall  — a bonus doc citing an id that does not resolve to
     an existing fact/claim id refuses WHOLE (nothing banks, nothing
     emits); a grading without citations is F-class noise: loud + no bank.
  2. novelty dedup  — evidence ids already recorded by an earlier
     settlement force the bonus to 0 (repeating known conclusions earns
     nothing); novel refs keep the proposed bonus (clamped).
  3. cap + floor    — the proposed bonus clamps into [0, remaining
     per-claim budget]; the budget is the value ladder's own full-credit
     face; the fixed anchors ride the prompt as floor/ceiling rubric
     inputs and NEVER move the grade.
  4. oracle lock    — the bonus never pushes the terminal past the
     oracle anchor: banked bonus rows join the residual operand, so the
     claim-terminal calibration lands the cumulative mass on the ladder
     value exactly as the no-bonus endpoint.
Plus the saturation detector: N consecutive zero-Δ gradings on one
claim emit ONE saturated signal row (the growth loop's trigger; the
machine never mints itself).

All executor calls go through a deterministic stub (no network, no paid
call); timestamps are injected (no wall clock anywhere).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS,):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import judge_bonus as jb  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import scalar  # noqa: E402

FAM = "static-symbolic"
CLAIM = "C-001"
JUDGE = "judge-agent-1"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": CLAIM, "status": "OPEN"}]}),
        encoding="utf-8")
    return ws


def _fact(ws: Path, name: str) -> Path:
    meta = {"id": name, "type": "fact", "status": "PROVEN",
            "verify_status": "PROVEN", "claim_id": CLAIM}
    p = ws / "facts" / f"{name}.md"
    p.write_text(
        "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\nbody\n",
        encoding="utf-8")
    return p


def _settle_credit(ws: Path, aid: str) -> None:
    """One graded settlement crediting ``aid`` — built through the REAL
    write path (scalar.settle_round_credit -> ledger record/settle), so
    the row carries the production shape: the settlement block nested
    under the row's ``settlement`` key with ``credited`` inside it."""
    scalar.settle_round_credit(
        ws, [{"dispatch_id": CLAIM, "round": 1}],
        [{"id": aid, "creator": CLAIM, "status": "PROVEN",
          "verify_status": "passes", "cited_by_deliverable": True,
          "verified_deliverable_use": True, "answers_question": False,
          "oracle_backed_refutation": False}],
        [], now="2026-01-01T00:00:00Z")


def _dispatch(ws: Path, claim: str) -> dict:
    """The pending dispatch row the bonus bank matches (arm_key join)."""
    qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": FAM, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim)
    return next(r for r in qc.JSONLQStore(ws).observations()
                if r.get("source") == "dispatch")


def _cell(ws: Path, gamma: float = 1.0):
    """The dispatch-opened cell's counts under the given γ face."""
    disp = next(r for r in qc.JSONLQStore(ws).observations()
                if r.get("source") == "dispatch")
    view = qc.fold(qc.JSONLQStore(ws), gamma=gamma)
    return view.cells[(disp["signature_hash"], disp["arm_key"])]


def _stub_executor(bonus: float, refs: list[str] | None = None):
    """A deterministic executor stub returning one bonus doc (the
    playbook_distill seam posture: tests inject the stub; the default
    executor never runs in tests)."""
    doc = {
        "schema": jb.BONUS_DOC_SCHEMA,
        "claim": CLAIM,
        "judge": JUDGE,
        "evidence_refs": list(refs if refs is not None else ["F001"]),
        "delta_claim": "names the exact AES key schedule offset",
        "direction_target": "PQ-3 key-schedule stage",
        "proposed_bonus": bonus,
        "rubric_floor": 0.0,
        "rubric_ceiling": 1.0,
    }
    calls: list[str] = []

    def executor(prompt: str) -> str:
        calls.append(prompt)
        return json.dumps(doc)

    executor.calls = calls  # type: ignore[attr-defined]
    return executor


def _grading_rows(ws: Path) -> list[dict]:
    return cl.read(ws, "telemetry", schema_prefix=jb.GRADING_SCHEMA)


def _saturated_rows(ws: Path) -> list[dict]:
    return cl.read(ws, "telemetry", schema_prefix=jb.SATURATED_SCHEMA)


# ------------------------------------------------------------ the validator

def test_uncitable_ref_cites_nothing_refuses_whole_doc(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    doc = json.loads(_stub_executor(0.2)(""))
    doc["evidence_refs"] = ["F999"]

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001", CLAIM},
                                credited_ids=set(), budget_remaining=1.0)

    # Assert
    assert out["ok"] is False
    assert any("unresolved" in e for e in out["errors"])
    assert out["bonus"] == 0.0


def test_missing_citations_refuse_whole_doc(tmp_path):
    # Arrange
    doc = {"schema": jb.BONUS_DOC_SCHEMA, "claim": CLAIM, "judge": JUDGE,
           "evidence_refs": [], "proposed_bonus": 0.5}

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001"},
                                credited_ids=set(), budget_remaining=1.0)

    # Assert
    assert out["ok"] is False
    assert out["bonus"] == 0.0


def test_all_known_evidence_forces_zero_bonus(tmp_path):
    # Arrange — both cited ids were already recorded by an earlier
    # settlement (the banked set)
    doc = json.loads(_stub_executor(0.4, refs=["F001", "F002"])(""))
    credited = {"F001", "F002"}

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids=credited | {"F001"},
                                credited_ids=credited, budget_remaining=1.0)

    # Assert
    assert out["ok"] is True
    assert out["forced_zero"] is True
    assert out["bonus"] == 0.0


def test_novel_refs_keep_clamped_bonus(tmp_path):
    # Arrange — one cited id already banked, one genuinely novel
    doc = json.loads(_stub_executor(0.4, refs=["F001", "F002"])(""))
    credited = {"F001"}

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001", "F002"},
                                credited_ids=credited, budget_remaining=1.0)

    # Assert
    assert out["ok"] is True
    assert out["forced_zero"] is False
    assert out["novel_refs"] == ["F002"]
    assert out["bonus"] == pytest.approx(0.4)


def test_graded_settlement_credit_is_known_on_the_real_row_shape(tmp_path):
    # Arrange — a REAL graded settlement (the production write path:
    # settle_round_credit -> ledger record/settle) credits F001; the
    # workspace also carries fact F002 (fresh, never credited)
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _fact(ws, "F002")
    _dispatch(ws, CLAIM)
    _settle_credit(ws, "F001")

    # Act — the dedup set the grading face actually reads
    credited = jb.credited_evidence_ids(ws, CLAIM)

    # Assert — the credited id reaches the set THROUGH the nested
    # settlement block (the writer's shape); F002 stays unknown
    assert "F001" in credited
    assert "F002" not in credited


def test_graded_settlement_dedup_forces_zero_and_fresh_evidence_pays(tmp_path):
    # Arrange — a real settlement credited F001; the judge grades twice:
    # once citing the credited F001 (a known conclusion), once citing
    # the fresh F002
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _fact(ws, "F002")
    _dispatch(ws, CLAIM)
    _settle_credit(ws, "F001")

    # Act
    out_known = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                               executor=_stub_executor(0.4, refs=["F001"]),
                               now="2026-01-01T00:00:05Z")
    out_fresh = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                               executor=_stub_executor(0.3, refs=["F002"]),
                               now="2026-01-01T00:00:06Z")

    # Assert — the ruling's rule: an already-credited evidence id earns
    # 0; fresh evidence keeps its (clamped) bonus
    assert out_known["graded"] is True
    assert out_known["forced_zero"] is True
    assert out_known["bonus"] == 0.0
    assert out_known["banked"] is False
    assert out_fresh["graded"] is True
    assert out_fresh["bonus"] == pytest.approx(0.3)
    assert out_fresh["banked"] is True


def test_proposed_above_remaining_budget_clamps(tmp_path):
    # Arrange
    doc = json.loads(_stub_executor(0.9, refs=["F001"])(""))

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001"},
                                credited_ids=set(), budget_remaining=0.25)

    # Assert
    assert out["ok"] is True
    assert out["clamped"] is True
    assert out["bonus"] == pytest.approx(0.25)


def test_negative_proposal_clamps_to_floor_zero(tmp_path):
    # Arrange — the judge never punishes: a negative proposal is the
    # floor's job, not the judge's
    doc = json.loads(_stub_executor(-0.5, refs=["F001"])(""))

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001"},
                                credited_ids=set(), budget_remaining=1.0)

    # Assert
    assert out["ok"] is True
    assert out["clamped"] is True
    assert out["bonus"] == 0.0


def test_rubric_anchors_never_move_the_grade(tmp_path):
    # Arrange — two docs identical except the echoed anchors
    doc_a = json.loads(_stub_executor(0.4, refs=["F001"])(""))
    doc_b = dict(doc_a, rubric_floor=0.9, rubric_ceiling=0.95)

    # Act
    out_a = jb.validate_bonus_doc(doc_a, resolvable_ids={"F001"},
                                  credited_ids=set(), budget_remaining=1.0)
    out_b = jb.validate_bonus_doc(doc_b, resolvable_ids={"F001"},
                                  credited_ids=set(), budget_remaining=1.0)

    # Assert
    assert out_a["bonus"] == out_b["bonus"] == pytest.approx(0.4)


def test_missing_anchor_echo_is_a_shape_fault(tmp_path):
    # Arrange
    doc = json.loads(_stub_executor(0.4, refs=["F001"])(""))
    del doc["rubric_ceiling"]

    # Act
    out = jb.validate_bonus_doc(doc, resolvable_ids={"F001"},
                                credited_ids=set(), budget_remaining=1.0)

    # Assert
    assert out["ok"] is False
    assert any("rubric_ceiling" in e for e in out["errors"])


# --------------------------------------------------------- the grading face

def test_executor_fault_banks_nothing_and_warns(tmp_path, capsys):
    # Arrange
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _dispatch(ws, CLAIM)

    def broken_executor(prompt: str) -> str:
        raise jb.JudgeExecutorError("boom")

    # Act
    out = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                         executor=broken_executor, now="2026-01-01T00:00:00Z")

    # Assert — fail-closed: no bonus, no bank, no saturation row, and
    # the fault is LOUD (one warn on stderr)
    assert out["graded"] is False
    assert out["banked"] is False
    assert out["bonus"] == 0.0
    assert out["calls"] == 1
    assert _grading_rows(ws) == []
    assert _saturated_rows(ws) == []
    err = capsys.readouterr().err
    assert "WARN" in err or "judge_bonus" in err


def test_grade_banks_bonus_through_arm_key_join(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    dispatch = _dispatch(ws, CLAIM)
    executor = _stub_executor(0.3, refs=["F001"])

    # Act
    out = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                         executor=executor, now="2026-01-01T00:00:00Z")

    # Assert — the bonus banks as a judge_bonus credit_kind row keyed on
    # the dispatch's arm_key
    assert out["graded"] is True
    assert out["banked"] is True
    assert out["bonus"] == pytest.approx(0.3)
    rows = [r for r in qc.JSONLQStore(ws).observations()
            if r.get("credit_kind") == qc.CREDIT_KIND_JUDGE_BONUS]
    assert len(rows) == 1
    row = rows[0]
    assert row["arm_key"] == dispatch["arm_key"]
    assert row["claim"] == CLAIM
    # the maker-checker face: the judge identity rides the row
    assert JUDGE in str(row.get("reason") or "")


def test_grade_budget_spends_across_gradings(tmp_path):
    # Arrange — two gradings on one claim: the second clamps to what is
    # left of the per-claim budget
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _fact(ws, "F002")
    _dispatch(ws, CLAIM)

    # Act
    out1 = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                          executor=_stub_executor(0.6, refs=["F001"]),
                          now="2026-01-01T00:00:00Z")
    out2 = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                          executor=_stub_executor(0.6, refs=["F002"]),
                          now="2026-01-01T00:00:05Z")

    # Assert
    assert out1["bonus"] == pytest.approx(0.6)
    assert out2["bonus"] == pytest.approx(1.0 - 0.6)
    assert jb.JUDGE_BONUS_BUDGET == pytest.approx(scalar.ROUND_CREDIT_FULL)


def test_grade_repeat_citation_forces_zero_and_goes_unbanked(tmp_path):
    # Arrange — the first grading banks F001's bonus; the second grades
    # the SAME citation again (repeating a known conclusion)
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _dispatch(ws, CLAIM)
    first = _stub_executor(0.4, refs=["F001"])

    # Act
    out1 = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE, executor=first,
                          now="2026-01-01T00:00:00Z")
    out2 = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                          executor=_stub_executor(0.4, refs=["F001"]),
                          now="2026-01-01T00:00:05Z")

    # Assert — the dedup set is the BANKED bonus rows' evidence ids:
    # once the bonus banked, the same citation earns nothing again
    assert out1["banked"] is True
    assert out2["graded"] is True
    assert out2["forced_zero"] is True
    assert out2["bonus"] == 0.0
    assert out2["banked"] is False


def test_grade_without_citations_is_loud_and_banks_nothing(tmp_path, capsys):
    # Arrange — the mock fault face: a judge grading without citations is
    # F-class noise; the validator refuses it and the grading is loud
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _dispatch(ws, CLAIM)
    doc = json.loads(_stub_executor(0.5, refs=["F001"])(""))
    doc["evidence_refs"] = []

    def citationless(prompt: str) -> str:
        return json.dumps(doc)

    # Act
    out = jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                         executor=citationless,
                         now="2026-01-01T00:00:00Z")

    # Assert
    assert out["graded"] is False
    assert out["banked"] is False
    assert qc.JSONLQStore(ws).observations()[-1].get(
        "credit_kind") != qc.CREDIT_KIND_JUDGE_BONUS
    assert "judge_bonus" in capsys.readouterr().err  # the loud posture


# ------------------------------------------------- the saturation detector

def test_three_consecutive_zero_delta_rounds_emit_one_saturated_row(tmp_path):
    # Arrange — one paying grading, then three repeat-citation zero-Δ
    # rounds in a row (the ruling's worked example: three consecutive
    # repeated verdicts)
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _dispatch(ws, CLAIM)
    for i in range(jb.SATURATION_ROUNDS + 1):
        jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                       executor=_stub_executor(0.4, refs=["F001"]),
                       now=f"2026-01-01T00:00:{i:02d}Z")

    # Act
    rows = _saturated_rows(ws)

    # Assert — ONE saturated signal row for the episode, at the streak
    # length the policy pins
    assert len(rows) == 1
    assert rows[0]["claim"] == CLAIM
    assert rows[0]["streak"] == jb.SATURATION_ROUNDS


def test_saturation_episode_resets_after_positive_bonus(tmp_path):
    # Arrange — two zero-Δ rounds would not fire; a novel round resets
    # the streak; a single trailing zero never fires
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _fact(ws, "F002")
    _dispatch(ws, CLAIM)
    jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                   executor=_stub_executor(0.4, refs=["F001"]),
                   now="2026-01-01T00:00:00Z")
    jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                   executor=_stub_executor(0.4, refs=["F001"]),
                   now="2026-01-01T00:00:01Z")
    jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                   executor=_stub_executor(0.3, refs=["F002"]),
                   now="2026-01-01T00:00:02Z")
    jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                   executor=_stub_executor(0.2, refs=["F002"]),
                   now="2026-01-01T00:00:03Z")

    # Act
    rows = _saturated_rows(ws)

    # Assert — no streak ever reached the trigger: the longest zero run
    # (between the two paying rounds) is a single round
    assert rows == []


def test_saturated_signal_never_mints_a_claim(tmp_path):
    # Arrange — drive one claim deep into saturation
    ws = _ws(tmp_path)
    _fact(ws, "F001")
    _dispatch(ws, CLAIM)
    for i in range(jb.SATURATION_ROUNDS + 2):
        jb.grade_bonus(ws, CLAIM, "C-001", judge=JUDGE,
                       executor=_stub_executor(0.4, refs=["F001"]),
                       now=f"2026-01-01T00:00:{i:02d}Z")

    # Act
    rows = _saturated_rows(ws)
    reg = yaml.safe_load((ws / "claim-register.yaml").read_text("utf-8"))

    # Assert — the machine emitted the signal only; nothing minted, no
    # new claim exists, the register is untouched
    assert len(rows) == 1  # one signal per saturation episode
    assert len(reg["claims"]) == 1


# ------------------------------------------------------- the banking faces

def test_banked_mass_skips_bonus_rows_so_terminal_bank_survives(tmp_path):
    # Arrange — a claim with banked bonus mass must still look
    # banked-massless to the terminal round-credit face, or the
    # terminal bank (and the residual calibration) is pre-empted
    ws = _ws(tmp_path)
    _dispatch(ws, CLAIM)
    qc.observe_judge_bonus(ws, CLAIM, 0.5)

    # Act
    mass = qc.banked_mass(ws, CLAIM)

    # Assert
    assert mass is not None
    assert mass[0] == 0.0 and mass[1] == 0.0 and mass[2] == 0


def test_step_credit_totals_include_bonus_in_residual_operand(tmp_path):
    # Arrange — one step credit (0.3) and one bonus (0.4): the residual
    # operand must see both, or the terminal would land past the ladder
    ws = _ws(tmp_path)
    _dispatch(ws, CLAIM)
    qc.observe_step_credit(ws, CLAIM, 0.3)
    qc.observe_judge_bonus(ws, CLAIM, 0.4)

    # Act
    total, n = qc.step_credit_totals(ws, CLAIM)

    # Assert
    assert total == pytest.approx(0.7)
    assert n == 2


def test_bonus_cannot_push_terminal_past_oracle_anchor(tmp_path):
    # Arrange — the full residual shape: one dense step (0.3) and one
    # capped bonus (0.4) banked mid-rollout, then the claim-terminal
    # calibration over a ladder value of 1.0
    ws = _ws(tmp_path)
    dispatch = _dispatch(ws, CLAIM)
    qc.observe_step_credit(ws, CLAIM, 0.3)
    qc.observe_judge_bonus(ws, CLAIM, 0.4)

    # Act — the terminal residual: ladder − Σ(step + bonus)
    step_sum, step_n = qc.step_credit_totals(ws, CLAIM)
    delta_s, delta_f = scalar._calibration_delta(
        1.0, step_sum, step_n, band_ceil=qc.OBSERVATION_BAND_CEIL)
    qc.observe_step_calibration(ws, CLAIM, delta_s,
                                failure_delta=delta_f,
                                reason="terminal-calibration")

    # Assert — the FOLDED endpoint lands EXACTLY on the oracle-anchored
    # ladder value: success 1.0, failure 0.0 — identical to the
    # step-less/bonus-less endpoint (the path never shifts the
    # destination); the residual did the clawback
    cell = _cell(ws)
    assert cell.success == pytest.approx(1.0)
    assert cell.failure == pytest.approx(0.0)
    assert delta_s == pytest.approx(1.0 - 0.7)  # negative = the clawback


def test_unmatched_bonus_is_the_honest_gap(tmp_path):
    # Arrange — no dispatch row: the bonus cannot key an arm
    ws = _ws(tmp_path)

    # Act
    out = qc.observe_judge_bonus(ws, "C-404", 0.5)

    # Assert — the honest gap: nothing banked, never a fabricated cell
    assert out["matched"] is False
    assert out["appended"] is False
    assert out["credit_kind"] == qc.CREDIT_KIND_JUDGE_BONUS


if __name__ == "__main__":
    pytest.main([__file__])
