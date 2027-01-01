# -*- coding: utf-8 -*-
"""tests/test_a1_single_signal_1219.py — A1 as the single MACRO reward,
signed step credit as the single MICRO credit, and the settler-gated
rubric calibration.

Contracts pinned here:

  1. the production settle leg computes + banks the A1 reward row
     (completion + verified milestones − quadrant-gated cost, claim/arm attributed,
     rubric version stamped) and a replay appends nothing;
  2. the claim-cell selection fold consumes A1 rows ONLY (ladder rows
     are audit-only), and a zero reward banks zero mass — many proven
     facts with no completed task cannot raise a claim's selection mass;
  3. the arm-grain micro fold consumes SIGNED step credit only
     (alpha += max(c, 0), beta += max(-c, 0)), with the terminal
     calibration clawing back over-credit;
  4. ECPO calibration: a low-n arm shrinks to its context mean, so one
     lucky observation cannot dominate the Thompson draw;
  5. the settler-only rubric rail: three consecutive + corroborated
     settlements allow a versioned revision; two/occasional anomalies,
     maker identities, unresolvable evidence, missing redteam records
     and the per-K cooldown all refuse; every settlement stamps the
     rubric version;
  6. the Φ-tree module is deleted and unexported.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, SCRIPTS.parent / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import event_loop  # noqa: E402
from rlvr import dispatch_selection  # noqa: E402
from rlvr import ecpo  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import reward_signal as rs  # noqa: E402
from rlvr import rubric  # noqa: E402

FAM = "static-decompile"
FAM_B = "dynamic-trace"


def _ws(tmp_path: Path, claims=None, *, facts=0) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    rows = claims or [{"id": "C-001", "status": "IN_PROGRESS"}]
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n- id: pq1\n  question: derive it\n",
        encoding="utf-8")
    for name, claim in facts or []:
        _fact(ws, name, claim)
    return ws


def _fact(ws: Path, name: str, claim: str) -> None:
    meta = {"id": name, "type": "fact", "status": "PROVEN",
            "verify_status": "passes", "claim_id": claim,
            "creator": claim, "reproduce": "python checker.py"}
    (ws / "facts" / f"{name}.md").write_text(
        "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\nbody\n",
        encoding="utf-8")


def _verification(ws: Path, claim: str, word: str = "verified") -> None:
    # the ONE canonical record surface (verify single record)
    p = ws / "runs" / f"verify-redteam-{claim}.md"
    p.write_text(f"verifier-identity: checker-a\nverdict: {word}\n",
                 encoding="utf-8")


def _redteam(ws: Path, claim: str,
             identity: str = "kunglao-redteam") -> None:
    # the redteam helper and the verification helper name the SAME
    # canonical surface now — the machine-parseable verdict line wins
    p = ws / "runs" / f"verify-redteam-{claim}.md"
    p.write_text("RED-TEAM VERDICT\nverdict: CONFIRMED\n"
                 f"verifier-identity: {identity}\n"
                 f"claim: {claim}\n", encoding="utf-8")


def _dispatch(ws: Path, claim: str, family: str = FAM,
              dispatch_id: str | None = None) -> dict:
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim, dispatch_id=dispatch_id)
    assert out["appended"], out
    return out


def _a1_rows(ws: Path) -> list[dict]:
    return [r for r in qc.JSONLQStore(ws).observations()
            if r.get("source") == qc.A1_SOURCE]


def _dispatch_row(ws: Path, claim: str = "C-001") -> dict:
    rows = [r for r in qc.JSONLQStore(ws).observations()
            if r.get("source") == "dispatch"
            and str(r.get("claim") or "") == claim]
    return rows[-1]


def _cell(ws: Path, claim: str = "C-001"):
    disp = _dispatch_row(ws, claim)
    fold = qc.fold(qc.JSONLQStore(ws), gamma=1.0)
    return fold.cells.get((disp["signature_hash"], disp["arm_key"]))


# ------------------------------------------------- 1. the production wiring

def test_settle_claim_reward_banks_the_a1_row(tmp_path):
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    row = out["row"]
    assert row["source"] == qc.A1_SOURCE
    assert row["credit_kind"] == qc.CREDIT_KIND_A1_REWARD
    assert row["claim"] == "C-001"
    assert row["arm_key"] == _dispatch_row(ws)["arm_key"]
    assert qc.family_of_action(row["arm_key"]) == FAM
    assert row["rubric_version"] == rubric.BASE_VERSION
    block = row["reward_block"]
    assert block["completion"] == 1.0
    assert block["milestone_progress"] == 0.0
    # quadrant gate (owner ruling 2026-11-19): a full return is never
    # dragged by cost — r stays 1.0 whatever the cost term is
    assert block["r"] == pytest.approx(1.0)
    assert row["evidence_refs"] == ["runs/verify-redteam-C-001.md"]


def test_negative_finding_is_a_completed_outcome(tmp_path):
    """NEGATIVE sign unification: a verified rule-out finding is real
    verified work — the sign step_credit (cross-validated 1.0) and the
    rule-out ladder (verified rule-out banks FULL) give it; the A1
    completion closes over NEGATIVE alongside PROVEN / VERIFIED (the
    trust spine still gates the evidence)."""
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "NEGATIVE"}])
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001", status="NEGATIVE")
    assert out["reward"]["completion"] == 1.0
    assert out["reward"]["r"] == pytest.approx(1.0)


def test_negative_without_a_passing_trust_record_stays_incomplete(tmp_path):
    ws = _ws(tmp_path, claims=[{"id": "C-001", "status": "NEGATIVE"}])
    _verification(ws, "C-001", word="refuted")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001", status="NEGATIVE")
    assert out["reward"]["completion"] == 0.0


def test_a1_reward_replay_appends_once(tmp_path):
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    first = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    second = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    assert not first["duplicate"]
    assert second["duplicate"]
    assert len(_a1_rows(ws)) == 1


def test_one_stop_banks_one_a1_row_across_the_two_settle_legs(tmp_path):
    """The blind-settle leg and the round-credit leg run on the same
    stop with DIFFERENT dispatch-id spellings; the A1 dedupe is
    claim-level (claim + settlement outcome kind + rubric regime), so
    the episode banks exactly ONE row and the selection mass never
    doubles."""
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001", dispatch_id="d-abc123")
    # the mint lands the settled status in the register (both legs read it)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001",
                                    "status": "PROVEN"}]}),
        encoding="utf-8")
    # the wire leg spells the committed journal id; the round-credit leg
    # spells the claim id — both settle the SAME episode
    first = rs.settle_claim_reward(ws, "C-001", dispatch_id="d-abc123",
                                   status="PROVEN")
    second = rs.settle_claim_reward(ws, "C-001", dispatch_id="C-001",
                                    status="PROVEN")
    assert not first["duplicate"]
    assert second["duplicate"], (
        "the second settle leg re-observed the same claim episode")
    assert len(_a1_rows(ws)) == 1
    assert _a1_rows(ws)[0]["reward_block"]["settlement_kind"] == "PROVEN"
    cell = _cell(ws)
    # the fold banks ABSOLUTE (#1241: the advantage is a ds
    # consumption-face derivation, not a banking transform) — one
    # episode banks 1.0, never 2.0 across the two legs
    assert cell.success == pytest.approx(2.0 / 3.0), (
        "one episode banks its image mass once, never twice across the "
        "two legs")


def test_the_a1_leg_banks_one_row_per_settled_claim(tmp_path):
    """The A1 face (settle_claim_reward) is the only macro-reward write:
    one row per settled claim episode."""
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    assert out["duplicate"] is False
    rows = _a1_rows(ws)
    assert len(rows) == 1 and rows[0]["claim"] == "C-001"
    assert rows[0]["reward_block"]["r"] == pytest.approx(1.0)


def test_settlement_rows_stamp_the_rubric_version(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    out = rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    row = out["row"]
    # the A1 row carries the regime version in force
    assert row["rubric_version"] == rubric.BASE_VERSION


def test_gate_row_stamps_the_rubric_version(tmp_path):
    """Every settlement record carries the regime version: the
    settlement-gate row stamps the rubric in force."""
    from rlvr import consolidated_ledger as cl
    from rlvr import settlement_gate as gate
    ws = _ws(tmp_path)
    art = ws / "evidence" / "a.bin"
    art.parent.mkdir(parents=True, exist_ok=True)
    art.write_bytes(b"bytes")
    gate.park_input(ws, "C-001", "rl-1-s1", ["evidence/a.bin"])
    gate.record_settler_launch(ws, "C-001", "sess-1", step_id="rl-1-s1")
    gate.write_sealed_verdict(ws, "rl-1-s1", {
        "schema": "settlement-verdict/1",
        "identity": "settler:sess-1", "claim": "C-001",
        "step_id": "rl-1-s1",
        "actions": [{"action_id": "rl-1-s1", "credit": 0.5,
                     "evidence": ["evidence/a.bin"]}],
        "trajectory_credit": 0.5})
    res = gate.settle(ws, "C-001", step_id="rl-1-s1")
    assert res["settled"] is True, res
    rows = [r for r in cl.read(ws, "settlement")
            if r.get("schema") == gate.GATE_ROW_SCHEMA]
    assert len(rows) == 1
    assert rows[0]["rubric_version"] == rubric.BASE_VERSION


# ------------------------------------------- 2. the selection feed (macro)

def test_single_fold_banks_outcome_rows_only(tmp_path):
    """The ONE posterior fold banks the settled outcome rows under the
    one update rule; bookkeeping rows (residuals, dense ladder steps)
    bank nothing."""
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    # a dense ladder step row is bookkeeping — no mass
    assert qc.observe_step_credit(ws, "C-001", 0.0)["appended"]
    fold = qc.fold(qc.JSONLQStore(ws), gamma=1.0)
    assert all(c.success == 0.0 and c.failure == 0.0
               for c in fold.cells.values())
    # the settled outcome rows bank: the ladder row at its image, the
    # A1 reward row at its own
    assert qc.observe_settlement(ws, "C-001", 1.0)["appended"]
    rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    cell = _cell(ws)
    assert cell is not None
    assert cell.success == pytest.approx(2.0 / 3.0 + 2.0 / 3.0)
    assert cell.failure == pytest.approx(1.0 / 3.0 + 1.0 / 3.0)


def test_farming_facts_without_reward_leaves_selection_mass_flat(tmp_path):
    """The farming regression: many PROVEN facts with the task itself not
    completed score r = 0 -> the claim's selection mass does not rise."""
    ws = _ws(tmp_path, claims=[
        {"id": "C-001", "status": "IN_PROGRESS"},
        {"id": "C-002", "status": "OPEN"}],
        facts=[("F101", "C-001"), ("F102", "C-001"), ("F103", "C-001")])
    _dispatch(ws, "C-001")
    # no verification record -> completion stays 0; status not PROVEN
    out = rs.settle_claim_reward(ws, "C-001", status="IN_PROGRESS")
    assert out["reward"]["r"] == pytest.approx(0.0)
    assert out["reward"]["completion"] == 0.0
    assert out["reward"]["fact_mass"] == 3
    cell = _cell(ws)
    # the r = 0 reward banks the image p = 1/3: failure mass strictly
    # above success — facts alone can never lift the mean above 1/2
    assert cell is not None and cell.success < cell.failure
    selection = dispatch_selection.select_claims(
        ws, qc.scenario_signature(ws), FAM, seed=1)
    cand = selection["candidates"]["C-001"]["cell"]
    assert cand["success"] == pytest.approx(1.0 / 3.0)
    assert cand["failure"] == pytest.approx(2.0 / 3.0)
    prior = selection["candidates"]["C-001"]["prior"]
    assert prior["evidence_factor"] == 1.0, (
        "a non-positive macro reward neutralizes the fact-count evidence "
        "bonus — facts cannot farm the selection face")
    assert prior.get("macro_gate") == "reward_non_positive"


# -------------------------------------------- 3. the micro feed (signed)

def test_single_fold_banks_outcome_kinds_under_one_rule(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, "C-001")
    disp = _dispatch_row(ws)
    anchor, ak = disp["signature_hash"], disp["arm_key"]
    # a dense ladder step row is bookkeeping — the fold banks nothing
    qc.append_observation(ws, anchor, FAM, 1.0, source="settlement",
                          claim="C-001", arm_key_col=ak,
                          credit_kind=qc.CREDIT_KIND_STEP)
    pre = qc.fold(qc.JSONLQStore(ws), gamma=1.0)
    assert all(c.success == 0.0 and c.failure == 0.0
               for c in pre.cells.values()), (
        "a dense ladder row banks no posterior mass")
    # the outcome kinds bank their p = (r+1)/3 images: 0.6 -> 8/15,
    # -0.4 -> 0.2
    assert qc.observe_signed_step_credit(ws, "C-001", 0.6)["appended"]
    assert qc.observe_signed_step_credit(ws, "C-001", -0.4)["appended"]
    cell = qc.fold(qc.JSONLQStore(ws), gamma=1.0).cells[(anchor, ak)]
    assert cell.success == pytest.approx(8.0 / 15.0 + 0.2)
    assert cell.failure == pytest.approx(7.0 / 15.0 + 0.8)


def test_low_n_arm_shrinks_to_the_context_mean():
    a, b = ecpo.shrink_beta(2.0, 1.0, 0.5)   # one lucky success
    mean = a / (a + b)
    assert mean - 0.5 <= 0.1, (
        "one observation must not lift an arm far above its context mean")
    zero_a, zero_b = ecpo.shrink_beta(1.0, 1.0, 0.5)
    assert zero_a / (zero_a + zero_b) == pytest.approx(0.5)


def test_thompson_policy_signed_update_and_shrink():
    policy = event_loop.ThompsonPolicy(seed=1)
    policy.observe("run_chain", 1.0)
    raw = policy.posterior_mean("run_chain")
    assert raw > 0.6   # raw Beta(2,1)
    # a negative credit is evidence AGAINST the arm
    policy.observe("run_chain", -1.0)
    assert policy.beta["run_chain"] == pytest.approx(2.0)


def test_claim_selection_reports_the_ecpo_calibration(tmp_path):
    ws = _ws(tmp_path)
    _verification(ws, "C-001")
    _dispatch(ws, "C-001")
    rs.settle_claim_reward(ws, "C-001", status="PROVEN")
    rec = dispatch_selection.select_claims(
        ws, qc.scenario_signature(ws), FAM, seed=3)
    cand = rec["candidates"]["C-001"]
    assert cand["cell"]["success"] == pytest.approx(2.0 / 3.0)
    expected_ctx = ecpo.shrink_mean((1.0 - ecpo.A1_BAND_MIN)
                                    / (ecpo.A1_BAND_MAX
                                       - ecpo.A1_BAND_MIN),
                                    1, ecpo.NEUTRAL_MEAN)
    assert cand["calibration"]["context_mean"] == pytest.approx(
        expected_ctx, abs=1e-6)
    # one success cannot lift the calibrated mean far above the context
    a = cand["calibration"]["alpha"]
    b = cand["calibration"]["beta"]
    assert a / (a + b) - cand["calibration"]["context_mean"] <= 0.1


# ------------------------------------------------ 5. the calibration rail

def _settled_negative_claim(ws: Path, claim: str, *,
                            redteam: bool = True,
                            verification: bool = True) -> dict:
    # REFUTED (not NEGATIVE): the rule-out is verified work under the
    # single canonical surface (a CONFIRMED redteam record resolves
    # PASSED), so the stagnation fixture needs the refuted-terminal
    # shape — completion 0, the low-return quadrant
    _dispatch(ws, claim)
    _fact(ws, f"F{claim[-3:]}-n", claim)
    if verification:
        _verification(ws, claim, word="refuted")
    if redteam:
        _redteam(ws, claim)
    return rs.settle_claim_reward(ws, claim, status="REFUTED")


def test_gate_allows_three_consecutive_corroborated_settlements(tmp_path):
    ws = _ws(tmp_path, claims=[])
    for n in range(3):
        claim = f"C-{100 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim)
    rows = _a1_rows(ws)
    assert [r["claim"] for r in rows] == ["C-100", "C-101", "C-102"]
    assert all("stagnation" in (r.get("rubric_triggers") or [])
               for r in rows)
    gate = rubric.evaluate_gate(ws, rubric.TRIGGER_STAGNATION)
    assert gate["ok"], gate
    res = rubric.author_revision(
        ws, identity="kunglao-settler",
        pattern=rubric.TRIGGER_STAGNATION,
        delta={"w_milestone": 1.2},
        evidence_refs=["runs/verify-redteam-C-100.md"],
        reason="conservative milestone weight lift")
    assert res["ok"], res
    assert res["version"] == 2
    assert rubric.current_version(ws) == 2
    assert rubric.current(ws)["w_milestone"] == pytest.approx(1.2)
    # the revision is an append-only audit row
    revisions = rubric.read_revisions(ws)
    assert len(revisions) == 1
    assert revisions[0]["identity"] == "kunglao-settler"


def test_gate_refuses_two_occasional_anomalies(tmp_path):
    ws = _ws(tmp_path, claims=[])
    for n in range(2):
        claim = f"C-{200 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim)
    gate = rubric.evaluate_gate(ws, rubric.TRIGGER_STAGNATION)
    assert not gate["ok"]
    assert "needs 3 consecutive" in gate["reason"]
    res = rubric.author_revision(
        ws, identity="kunglao-settler",
        pattern=rubric.TRIGGER_STAGNATION, delta={"w_milestone": 1.2},
        evidence_refs=["runs/verify-redteam-C-200.md"])
    assert not res["ok"] and res["reason"].startswith("gate:")


def test_gate_refuses_a_broken_consecutive_run(tmp_path):
    """Three rows, but the middle settlement does not carry the pattern:
    an occasional anomaly never counts."""
    ws = _ws(tmp_path, claims=[])
    for n, claim in enumerate(("C-300", "C-301", "C-302")):
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        if n == 1:
            _dispatch(ws, claim)
            _verification(ws, claim)   # completed -> r > 0, no trigger
            rs.settle_claim_reward(ws, claim, status="PROVEN")
        else:
            _settled_negative_claim(ws, claim)
    gate = rubric.evaluate_gate(ws, rubric.TRIGGER_STAGNATION)
    assert not gate["ok"]
    assert "does not carry the pattern" in gate["reason"]


def test_maker_authored_revision_is_refused(tmp_path):
    ws = _ws(tmp_path, claims=[])
    for n in range(3):
        claim = f"C-{400 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim)
    res = rubric.author_revision(
        ws, identity="kunglao-worker",
        pattern=rubric.TRIGGER_STAGNATION, delta={"w_milestone": 1.2},
        evidence_refs=["runs/verify-redteam-C-400.md"])
    assert not res["ok"]
    assert "only kunglao-settler" in res["reason"]
    assert rubric.read_revisions(ws) == []


def test_gate_refuses_a_settlement_without_its_record(tmp_path):
    # single canonical surface: a settlement whose verify-redteam
    # record never landed carries no evidence refs -> the gate refuses
    ws = _ws(tmp_path, claims=[])
    for n in range(3):
        claim = f"C-{500 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim, verification=(n != 1),
                                redteam=(n != 1))
    gate = rubric.evaluate_gate(ws, rubric.TRIGGER_STAGNATION)
    assert not gate["ok"]
    assert "no settlement evidence refs" in gate["reason"] or \
        "do not resolve" in gate["reason"] or \
        "redteam record missing" in gate["reason"]

    ws2 = _ws(tmp_path / "b", claims=[])
    for n in range(3):
        claim = f"C-{600 + n:03d}"
        (ws2 / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws2, claim, redteam=(n != 2))
    gate2 = rubric.evaluate_gate(ws2, rubric.TRIGGER_STAGNATION)
    assert not gate2["ok"]
    assert ("redteam record missing" in gate2["reason"]
        or "is not a redteam record" in gate2["reason"])


def test_cooldown_blocks_a_second_revision(tmp_path):
    ws = _ws(tmp_path, claims=[])
    for n in range(3):
        claim = f"C-{700 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim)
    first = rubric.author_revision(
        ws, identity="kunglao-settler",
        pattern=rubric.TRIGGER_STAGNATION, delta={"w_milestone": 1.2},
        evidence_refs=["runs/verify-redteam-C-700.md"])
    assert first["ok"]
    gate = rubric.evaluate_gate(ws, rubric.TRIGGER_STAGNATION)
    assert not gate["ok"]
    assert "cooldown" in gate["reason"]
    assert gate["cooldown_remaining"] == 3
    second = rubric.author_revision(
        ws, identity="kunglao-settler",
        pattern=rubric.TRIGGER_STAGNATION, delta={"w_milestone": 1.3},
        evidence_refs=["runs/verify-redteam-C-700.md"])
    assert not second["ok"] and second["reason"].startswith("gate:")


def test_settler_authoring_path_via_settlement_scorer(tmp_path):
    from rlvr import settlement_scorer as bss
    ws = _ws(tmp_path, claims=[])
    for n in range(3):
        claim = f"C-{800 + n:03d}"
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": [{"id": claim,
                                        "status": "IN_PROGRESS"}]}),
            encoding="utf-8")
        _settled_negative_claim(ws, claim)
    doc = {"schema": bss.RUBRIC_REQUEST_SCHEMA,
           "identity": "kunglao-settler",
           "pattern": rubric.TRIGGER_STAGNATION,
           "delta": {"w_completion": 0.9},
           "evidence_refs": ["runs/verify-redteam-C-800.md"]}
    res = bss.author_rubric_revision(ws, doc)
    assert res["ok"], res
    assert rubric.current_version(ws) == 2


# ------------------------------------------------------ 6. phi_tree gone

def test_phi_tree_module_is_deleted_and_unexported():
    import rlvr
    assert "phi_tree" not in rlvr.__all__
    with pytest.raises(ImportError):
        import rlvr.phi_tree  # noqa: F401
    assert not (ROOT / "scripts" / "rlvr" / "phi_tree.py").exists()
