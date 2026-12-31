# -*- coding: utf-8 -*-
"""tests/test_crystallization_686.py — the settlement writes knowledge
back.

The read side is wired (the settlement wall read into the learner, the
broadcast into the cross-task answer face) and the write side rides the
q_cells faces. The faces under test:

  - ``crystallize_settlement`` — the failed step lands ONE attributed
    scenario-keyed negative step reward (credit -1, deduped per
    (claim, family)); the completed step with positive banked credit
    broadcasts the method with that credit (never the answer); honest
    gaps write nothing;
  - ``revoke_claim`` — an atomic rewrite that drops exactly the claim's
    derived broadcast rows from the knowledge family (the settlement
    negative is a q-cell log row outside the rewrite's reach);
  - the settle cage wires the write-back; the amendment flip revokes.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import crystallize  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr.posterior_bank import PosteriorBank  # noqa: E402

FAM = "upx-unpack"
TOOLS = ["upx", "strings"]


@pytest.fixture(autouse=True)
def _isolated_store(tmp_path, monkeypatch):
    # the store is workspace-local (cross-project off); a leaked env
    # override must never redirect it
    monkeypatch.delenv("KUNGLAO_POSTERIOR_STORE", raising=False)


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _usage(ws: Path, claim: str, family: str = FAM) -> None:
    """The dispatch observation row — the substrate resolve_method
    reads (the usage projection rides the same observation log)."""
    q_cells.append_observation(ws, "eeee00000000", family, None,
                               source="dispatch", claim=claim,
                               agent="analyst", tools=list(TOOLS),
                               arm_key_col=q_cells.arm_key(
                                   family, "facts_snapshot", "none", 0))


def _facts_index(ws: Path, claim: str, status: str = "PROVEN") -> None:
    facts = ws / "facts"
    facts.mkdir(parents=True, exist_ok=True)
    (facts / "_INDEX.md").write_text(
        f"F-001 | {status} | {claim} | synthetic conclusion\n",
        encoding="utf-8")


def _neg_rows(ws) -> list[dict]:
    """The negative-knowledge wall read: the settlement rows at negative
    credit attributed to a claim — the exact population the dedupe wall
    (``crystallize._negative_duplicate``) reads."""
    return [r for r in q_cells.settlement_rows(ws)
            if isinstance(r.get("credit"), (int, float))
            and float(r["credit"]) < 0.0
            and str(r.get("claim") or "")]


def _bank_rows(ws, claim: str) -> list[dict]:
    """The workspace's bank rows at one claim (the broadcast
    population)."""
    return [r for r in PosteriorBank(ws).load_rows()
            if str(r.get("claim") or "") == claim]


# ---- 1. the failed step lands an attributed dead end -----------------------

def test_blocked_step_records_attributed_negative(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    out = crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    assert out["negative"] is True
    rows = _neg_rows(ws)
    assert len(rows) == 1
    row = rows[0]
    assert row["method_family"] == FAM
    assert row["claim"] == "C-007"
    assert row["dispatch_id"] == "step-1"
    # the dead end rides the family arm (family_of_action(arm_key) is
    # the dedupe wall's family join)
    assert row["arm_key"] == FAM
    assert row["credit"] == -1.0
    assert row["credit_kind"] == q_cells.CREDIT_KIND_STEP_REWARD


def test_settlement_replay_is_idempotent(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    again = crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    assert again["negative"] is False
    assert again["reason"] == "duplicate"
    assert len(_neg_rows(ws)) == 1


def test_negative_dedupe_is_per_claim_and_family(tmp_path):
    """The replay wall is one negative per (claim, family): another
    claim's dead end in the same family dedupes nothing."""
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    _usage(ws, "C-010")
    out = crystallize.crystallize_settlement(
        ws, claim="C-010", step_id="step-2", outcome="blocked")
    assert out["negative"] is True
    assert len(_neg_rows(ws)) == 2


# ---- 2. the completed step broadcasts the method ---------------------

def test_completed_certified_step_broadcasts_method(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "PROVEN")
    out = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-9", outcome="completed",
        step_credit=0.8)
    assert out["broadcast"] is True
    rows = _bank_rows(ws, "C-003")
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "proven"
    assert row["method_family"] == FAM
    assert row["credit"] == pytest.approx(0.8)
    assert row["provenance"]["dispatch_id"] == "step-9"
    assert "answer" not in row


def test_broadcast_requires_banked_credit(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "PROVEN")
    out = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-9", outcome="completed",
        step_credit=None)
    assert out["broadcast"] is False
    assert _bank_rows(ws, "C-003") == []


def test_completed_positive_credit_is_the_certification(tmp_path):
    """A completed settlement with positive step credit IS the
    certification — the facts index never gates the broadcast."""
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "OPEN")
    out = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-9", outcome="completed",
        step_credit=0.5)
    assert out["broadcast"] is True
    rows = _bank_rows(ws, "C-003")
    assert len(rows) == 1
    assert rows[0]["method_family"] == FAM
    assert rows[0]["credit"] == pytest.approx(0.5)


def test_no_usage_row_writes_nothing(tmp_path):
    ws = _ws(tmp_path)
    out = crystallize.crystallize_settlement(
        ws, claim="C-404", step_id="step-1", outcome="blocked")
    assert out["negative"] is False
    assert out["reason"] == "no-method"
    assert _neg_rows(ws) == []
    assert _bank_rows(ws, "C-404") == []


# ---- 3. revocation ----------------------------------------------------------

def test_revoke_claim_removes_only_claim_rows(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    _usage(ws, "C-008")
    crystallize.crystallize_settlement(
        ws, claim="C-008", step_id="step-2", outcome="blocked")
    _usage(ws, "C-003", family="static-recon")
    _facts_index(ws, "C-003", "PROVEN")
    crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-3", outcome="completed",
        step_credit=0.9)
    keep_neg = next(r for r in _neg_rows(ws) if r.get("claim") == "C-008")
    keep_bcast = _bank_rows(ws, "C-003")

    out = crystallize.revoke_claim(ws, "C-007")
    # the settlement negative is a q-cell log row OUTSIDE the rewrite's
    # reach — revoke removes only the derived knowledge-family rows
    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    remaining = {r.get("claim") for r in _neg_rows(ws)}
    assert remaining == {"C-007", "C-008"}
    assert keep_neg in _neg_rows(ws)
    assert _bank_rows(ws, "C-003") == keep_bcast

    out = crystallize.revoke_claim(ws, "C-003")
    assert out == {"negatives_removed": 0, "broadcasts_removed": 1}
    assert _bank_rows(ws, "C-003") == []
    assert {r.get("claim") for r in _neg_rows(ws)} == {"C-007", "C-008"}


def test_revoke_claim_no_rows_is_noop(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    neg_before = _neg_rows(ws)
    out = crystallize.revoke_claim(ws, "C-999")
    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    assert _neg_rows(ws) == neg_before


def test_revoke_claim_removes_the_broadcast(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "PROVEN")
    crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-1", outcome="completed",
        step_credit=0.8)
    assert len(_bank_rows(ws, "C-003")) == 1
    out = crystallize.revoke_claim(ws, "C-003")
    assert out["broadcasts_removed"] == 1
    assert out["negatives_removed"] == 0
    assert _bank_rows(ws, "C-003") == []


def test_store_stays_readable_after_a_revoke_and_an_append_when_its_last_line_has_no_newline(
        tmp_path):
    """A store whose last line carries no newline: after a revocation
    rewrote it, the next append glued the new row onto that line, and
    the read face lost BOTH rows (one unparseable line)."""
    from rlvr import consolidated_ledger as cl

    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    _facts_index(ws, "C-007", "PROVEN")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="completed",
        step_credit=0.8)
    path = cl.family_path(ws, "knowledge")
    survivor = {"schema": "feature-table/1", "key": "keep"}
    path.write_bytes(path.read_bytes() + json.dumps(survivor).encode())
    appended = {"schema": "feature-table/1", "key": "new"}

    assert crystallize.revoke_claim(ws, "C-007")["broadcasts_removed"] == 1
    assert cl.append(ws, "knowledge", appended)

    rows = [r for r in cl.read(ws, "knowledge")
            if str(r.get("schema") or "") != cl.REVOCATION_SCHEMA]
    assert rows == [survivor, appended]


def test_worker_outcome_reads_retry_suffixed_log(tmp_path):
    import round_closure as rc
    ws = _ws(tmp_path)
    runs = ws / "runs"
    # explicit mtimes: CI filesystems can land both writes in one mtime
    # tick, and "newest wins" must not depend on that granularity
    old = runs / "worker-status-C-011.md"
    old.write_text("status: done\n", encoding="utf-8")
    os.utime(old, (1_000_000, 1_000_000))
    new = runs / "worker-status-C-011-2.md"
    new.write_text("status: blocked\n", encoding="utf-8")
    os.utime(new, (2_000_000, 2_000_000))
    assert rc._worker_outcome(ws, {"claim": "C-011"}) == "blocked"


# ---- 4. the production wiring ----------------------------------------------

def test_settle_step_wires_the_writeback(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    from rlvr import step_settle
    (ws / "runs" / "dispatch-launch-1.json").write_text(
        json.dumps({"schema": "dispatch-launch/1", "claim": "C-007",
                    "action_type": "dispatch", "attempt_id": "a1",
                    "ts": "2026-10-17T00:00:00Z"}), encoding="utf-8")
    receipt = step_settle.settle_step(ws, "sess-1", outcome="blocked")
    assert receipt is not None
    expected_step = step_settle.step_id_for("sess-1", 0)
    # the crystallize-written population rides credit_kind step_reward —
    # the step boundary's own signed micro credit (a separate settlement
    # row) must never be mistaken for the attributed dead end
    rows = [r for r in _neg_rows(ws)
            if r.get("credit_kind") == q_cells.CREDIT_KIND_STEP_REWARD]
    assert len(rows) == 1
    assert rows[0]["dispatch_id"] == expected_step
    assert rows[0]["claim"] == "C-007"
    assert receipt.get("crystallized") is not None


# ---- 5. prior-inflation walls ----------------------------------------------

def test_second_certified_step_is_a_broadcast_duplicate(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "PROVEN")
    first = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-1", outcome="completed",
        step_credit=0.8)
    second = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-2", outcome="completed",
        step_credit=0.3)
    assert first["broadcast"] is True
    assert second["broadcast"] is False and second["reason"] == "duplicate"
    assert len(_bank_rows(ws, "C-003")) == 1


def test_zero_credit_broadcast_withheld(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-003")
    _facts_index(ws, "C-003", "PROVEN")
    out = crystallize.crystallize_settlement(
        ws, claim="C-003", step_id="step-1", outcome="completed",
        step_credit=0.0)
    assert out["broadcast"] is False and out["reason"] == "no-credit"
    assert PosteriorBank(ws).load_rows() == []


def test_revoke_empty_claim_is_inert(tmp_path):
    ws = _ws(tmp_path)
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    before = _neg_rows(ws)
    out = crystallize.revoke_claim(ws, "")
    assert out == {"negatives_removed": 0, "broadcasts_removed": 0}
    assert _neg_rows(ws) == before


# ---- 6. the production outcome derivation -----------------------------------

def test_worker_outcome_derives_from_status_log(tmp_path):
    import round_closure as rc
    ws = _ws(tmp_path)
    runs = ws / "runs"
    (runs / "worker-status-C-009.md").write_text(
        "status: running\nstatus: blocked\n", encoding="utf-8")
    assert rc._worker_outcome(ws, {"claim": "C-009"}) == "blocked"
    (runs / "worker-status-C-010.md").write_text(
        "status: done\n", encoding="utf-8")
    assert rc._worker_outcome(ws, {"claim": "C-010"}) == "completed"
    assert rc._worker_outcome(ws, {"claim": "C-404"}) == "completed"
    assert rc._worker_outcome(ws, None) == "completed"


def test_amendment_flip_revokes_derived_rows(tmp_path):
    import yaml
    import settle_round_credit as src
    ws = _ws(tmp_path)
    (ws / "claim-register.yaml").write_text(yaml.safe_dump(
        {"claims": [{"id": "C-007", "status": "REFUTED"}]}),
        encoding="utf-8")
    cdir = ws / "oracle" / "cases"
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "OC-1.yaml").write_text(yaml.safe_dump({
        "id": "OC-1", "channel": "probe", "target_pq": "PQ-1",
        "hypothesis_ref": "H-001",
        "update_map": {"red_up": ["H-002"]},
        "expected": [{"field": "probe", "value": "observed",
                      "evidence_refs": ["E-001"]}],
        "mutations": [{"kind": "omit", "target": "E-001"}],
    }), encoding="utf-8")
    src._apply_case_observations(ws, [("OC-1", "C-007", True)],
                                 source="fresh")
    _usage(ws, "C-007")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-1", outcome="blocked")
    assert len(_neg_rows(ws)) == 1
    # the revocable derived row: the settlement's broadcast
    _facts_index(ws, "C-007", "PROVEN")
    crystallize.crystallize_settlement(
        ws, claim="C-007", step_id="step-2", outcome="completed",
        step_credit=0.7)
    assert len(_bank_rows(ws, "C-007")) == 1

    out = src.reconcile_case_settlements(ws)
    assert out["case_amendments"] == 1
    # the flip revokes the derived knowledge-family row; the q-cell
    # settlement negative survives it (outside the rewrite's reach)
    assert _bank_rows(ws, "C-007") == []
    assert len(_neg_rows(ws)) == 1
    assert out.get("revoked_claims") == ["C-007"]
