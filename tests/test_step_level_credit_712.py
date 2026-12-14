# -*- coding: utf-8 -*-
"""tests/test_step_level_credit_712.py — step-level ladder credit (#712):
dense reward at step boundaries (TIPS/TRACE-style turn-level credit).

The card's four pins (issue acceptance):

  1. banked at SubagentStop — a step's credit lands in the Q-cell Beta at
     the step boundary, BEFORE claim-terminal (settle -> update -> decide
     now includes the learning update).
  2. O(step) learning — a 10-step rollout produces 10 credit observations
     (and 10 transitions), not 1 claim-terminal signal.
  3. claim-terminal calibration — the residual
     ``ladder_credit - sum(step_credit)`` corrects the cumulative Beta:
     over-credit is clawed back, under-credit is topped up, and the
     post-terminal endpoint equals the step-less (legacy) endpoint —
     dense credit changes the PATH, not the DESTINATION.
  4. evidence-quality weighted — cross-validated=1.0 / unverified=0.3 /
     refuted=0.0 (× source-reliability weight when provenance carries an
     Admiralty credibility letter), never a uniform per-step constant.

Plus the backward-compatibility acceptance: a claim that settles with NO
step credit banks the legacy settlement row byte-identically.

All window arithmetic is explicit (fixture timestamps, settle ``now=``
injection) — no wall-clock sleeps anywhere.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, SCRIPTS.parent / "tests", ROOT / "hooks"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from rlvr import launch_stash as ir  # noqa: E402
from rlvr import transition_ledger as tl  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import step_credit as step_credit_module  # noqa: E402
from rlvr import step_settle as sg  # noqa: E402

T0 = datetime(2026, 10, 15, 8, 0, 0, tzinfo=timezone.utc)
FAM = "static-symbolic"


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ws(tmp_path: Path, claims: list[dict]) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims}), encoding="utf-8")
    return ws


def _dispatch(ws: Path, claim: str) -> dict:
    """The pending dispatch row (credit=None) the settlement faces match."""
    return qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": FAM, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim=claim)


def _launch(ws: Path, claim: str, ts: datetime) -> None:
    """A launch stash stamped at the fixture time (the window's first
    boundary for step 1 — record_launch writes real-now, we rewrite ts)."""
    doc = ir.record_launch(ws, claim, "static-first")
    assert doc is not None
    p = ws / "runs" / f"dispatch-launch-{claim}.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    raw["ts"] = _ts(ts)
    p.write_text(json.dumps(raw), encoding="utf-8")


def _fact(ws: Path, name: str, *, status: str, verify_status: str,
          claim_id: str, creator: str | None = None,
          credibility: str | None = None,
          mtime: datetime | None = None) -> Path:
    meta = {
        "id": name,
        "type": "fact",
        "status": status,
        "verify_status": verify_status,
        "claim_id": claim_id,
        "creator": creator if creator is not None else claim_id,
    }
    if credibility:
        meta["provenance"] = [{"role": "sample_raw",
                               "path": "bins/x",
                               "content_sha256": "0" * 64,
                               "credibility": credibility}]
    path = ws / "facts" / f"{name}.md"
    path.write_text(
        "---\n" + yaml.safe_dump(meta, sort_keys=False) + "---\n\nbody\n",
        encoding="utf-8")
    if mtime is not None:
        epoch = mtime.timestamp()
        os.utime(path, (epoch, epoch))
    return path


def _step_rows(ws: Path) -> list[dict]:
    return [r for r in qc.JSONLQStore(ws).observations()
            if r.get("credit_kind") == qc.CREDIT_KIND_SIGNED_STEP]


def _calibration_rows(ws: Path) -> list[dict]:
    return [r for r in qc.JSONLQStore(ws).observations()
            if r.get("credit_kind") == qc.CREDIT_KIND_MICRO_CALIBRATION]


def _cell(ws: Path, gamma=1.0):
    """The dispatch-opened cell's counts on the MICRO feed (signed step
    credit + its terminal calibration rows)."""
    disp = next(r for r in qc.JSONLQStore(ws).observations()
                if r.get("source") == "dispatch")
    view = qc.micro_fold(qc.JSONLQStore(ws), gamma=gamma)
    return view.cells[(disp["signature_hash"], disp["arm_key"])]


# ---------------------------------------------- 1. banked at the stop --

def test_step_credit_banked_at_subagent_stop(tmp_path):
    """The signed micro credit banks at the step boundary: one
    ``signed_step`` observation in (-1, 1), attributed to the dispatch's
    arm, before any claim-terminal settlement."""
    from rlvr import ledger as rl
    ws = _ws(tmp_path, [{"id": "C-71", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-71")
    _launch(ws, "C-71", ts=T0)
    _fact(ws, "F710-proven", status="PROVEN", verify_status="passes",
          claim_id="C-71", mtime=T0 + timedelta(seconds=9))
    out = sg.settle_step(ws, "sess-a", now=T0 + timedelta(seconds=60))

    rows = _step_rows(ws)
    assert len(rows) == 1, "the signed step credit banks at the stop"
    credit = float(rows[0]["credit"])
    assert -1.0 < credit < 1.0 and credit > 0.0
    assert (out or {}).get("step_credit") == pytest.approx(credit)
    assert (out or {}).get("credit_banked") is True
    # NOT claim-terminal: no round-credit ledger settlement exists yet
    assert rl.fold(ws, "round_credit/C-71") is None


# ----------------------------------- 2. O(step) — ten steps, ten signals --

def test_ten_step_rollout_produces_ten_signals(tmp_path):
    """Ten subagent completions produce ten signed signals: the learning
    signal count is O(steps), never O(claims). Each banked step visibly
    moves the cell's success mass (gamma=1 read)."""
    from rlvr import ledger as rl
    ws = _ws(tmp_path, [{"id": "C-72", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-72")
    successes: list[float] = []
    for k in range(1, 11):
        step_now = T0 + timedelta(seconds=10 * k)
        _launch(ws, "C-72", ts=step_now - timedelta(seconds=5))
        _fact(ws, f"F72{k}-step", status="PROVEN", verify_status="passes",
              claim_id="C-72", mtime=step_now - timedelta(seconds=1))
        sg.settle_step(ws, "sess-b", now=step_now)
        successes.append(_cell(ws).success)

    assert len(_step_rows(ws)) == 10, (
        "every stop banks exactly one signed step observation")
    assert all(b > a for a, b in zip(successes, successes[1:])), successes
    assert len(tl.read_transitions(ws)) == 0, (
        "the frozen transition ledger stays empty")
    # still before claim-terminal — the dense signals are not one signal
    assert rl.fold(ws, "round_credit/C-72") is None


# ------------------------------- 3. claim-terminal residual correction --

def test_claim_terminal_calibration_corrects_cumulative_micro_beta(tmp_path):
    """The claim-terminal micro calibration lands the cumulative signed
    step mass on the terminal signed evidence endpoint (over-credit is
    clawed back) — dense credit changes the PATH, not the destination."""
    from rlvr import scalar
    from rlvr import step_credit as _sc
    ws = _ws(tmp_path, [{"id": "C-73", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-73")
    for k in range(1, 4):
        step_now = T0 + timedelta(seconds=10 * k)
        _launch(ws, "C-73", ts=step_now - timedelta(seconds=5))
        _fact(ws, f"F8{k}-s", status="PROVEN", verify_status="passes",
              claim_id="C-73", mtime=step_now - timedelta(seconds=1))
        sg.settle_step(ws, "sess-c", now=step_now)
    banked = _cell(ws).success
    assert banked > 0.5
    cited = {"id": "F81-s", "creator": "C-73", "status": "PROVEN",
             "verify_status": "passes", "reproduce": "python checker.py"}
    (ws / "runs" / "verification-C-73.md").write_text(
        "verifier-identity: checker-a\nverdict: verified\n",
        encoding="utf-8")
    endpoint = _sc.signed_claim_credit(
        ws, "C-73", _sc.settled_evidence(ws, "C-73"))
    res = scalar.settle_round_credit(
        ws, [{"dispatch_id": "C-73", "round": 1}], [cited], [])
    assert res["banked"] == ["C-73"]
    calibration = _calibration_rows(ws)
    assert calibration, "the over-credit must be clawed back"
    cell = _cell(ws)
    assert cell.success == pytest.approx(max(endpoint, 0.0), abs=1e-6)
    assert cell.failure == pytest.approx(max(-endpoint, 0.0), abs=1e-6)


def test_backward_compatible_settlement_without_step_credit(tmp_path):
    """A claim that settles with NO step credit (any claim settling
    before this change) takes the legacy face: no credit_kind column on
    the settlement row, and the folded endpoint is the pre-#712
    (L, 1-L)."""
    from rlvr import scalar
    ws = _ws(tmp_path, [{"id": "C-76", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-76")
    cited = {"id": "F86-cited", "creator": "C-76", "status": "PROVEN",
             "verify_status": "passes", "cited_by_deliverable": True, "verified_deliverable_use": True,
             "answers_question": False, "oracle_backed_refutation": False}
    res = scalar.settle_round_credit(
        ws, [{"dispatch_id": "C-76", "round": 1}], [cited], [])
    assert res["banked"] == ["C-76"]
    assert not _calibration_rows(ws), "no step rows -> no calibration row"
    rows = [r for r in qc.JSONLQStore(ws).observations()
            if r.get("source") == "settlement"]
    assert len(rows) == 1
    assert "credit_kind" not in rows[0], "legacy settlement row shape"
    assert rows[0]["credit"] == pytest.approx(1.0)
    cell = _cell(ws)
    assert cell is None or (cell.success == 0.0 and cell.failure == 0.0), (
        "no signed step row -> no micro mass and no calibration")


def test_terminal_endpoint_is_independent_of_step_count(tmp_path):
    """The path/destination invariant: the SAME claim outcome settles to
    the SAME cell endpoint whether it took three banked steps or none —
    calibration exists so dense credit never shifts the end state."""
    from rlvr import scalar
    cited = {"id": "F88-cited", "status": "PROVEN", "verify_status": "passes",
             "cited_by_deliverable": True, "verified_deliverable_use": True, "answers_question": False,
             "oracle_backed_refutation": False}

    # stepped: three provisional (0.3) steps then a full settlement
    ws = _ws(tmp_path / "stepped", [{"id": "C-77", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-77")
    (ws / "runs" / "verification-C-77.md").write_text(
        "verifier-identity: checker-a\nverdict: verified\n",
        encoding="utf-8")
    for k in range(1, 4):
        step_now = T0 + timedelta(seconds=10 * k)
        _launch(ws, "C-77", ts=step_now - timedelta(seconds=5))
        _fact(ws, f"F77{k}-s", status="OPEN", verify_status="pending",
              claim_id="C-77", mtime=step_now - timedelta(seconds=1))
        sg.settle_step(ws, "sess-d", now=step_now)
    scalar.settle_round_credit(
        ws, [{"dispatch_id": "C-77", "round": 1}],
        [dict(cited, creator="C-77")], [])

    # one-step twin: the SAME evidence endpoint, a different path
    ws2 = _ws(tmp_path / "plain", [{"id": "C-78", "status": "IN_PROGRESS"}])
    _dispatch(ws2, "C-78")
    (ws2 / "runs" / "verification-C-78.md").write_text(
        "verifier-identity: checker-a\nverdict: verified\n",
        encoding="utf-8")
    step_now = T0 + timedelta(seconds=10)
    _launch(ws2, "C-78", ts=step_now - timedelta(seconds=5))
    _fact(ws2, "F78-s", status="OPEN", verify_status="pending",
          claim_id="C-78", mtime=step_now - timedelta(seconds=1))
    sg.settle_step(ws2, "sess-d2", now=step_now)
    scalar.settle_round_credit(
        ws2, [{"dispatch_id": "C-78", "round": 1}],
        [dict(cited, creator="C-78")], [])

    a, b = _cell(ws), _cell(ws2)
    assert a is not None and b is not None
    assert a.success == pytest.approx(b.success)
    assert a.failure == pytest.approx(b.failure)


def test_calibration_never_claws_back_band_valued_steps(tmp_path):
    """D-678.4a × #712 (the independent-review finding): a step whose
    credit lands in the observation band (0, 0.05] adds NO fold mass, so
    the residual must not claw it back — the operand counts the fold's
    mass view only. A 0.05-credit step then a full ladder settles to
    the (1, 0) endpoint; the raw-sum operand would land (0.95, −0.95)."""
    from rlvr import scalar
    ws = _ws(tmp_path, [{"id": "C-81", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-81")
    _launch(ws, "C-81", ts=T0)
    # one band-valued evidence mix: unverified@F6 (0.15) + two refuted
    # (0.0) -> mean 0.05 — inside the information-option band
    _fact(ws, "F810-band", status="OPEN", verify_status="pending",
          claim_id="C-81", credibility="F6",
          mtime=T0 + timedelta(seconds=9))
    _fact(ws, "F811-ref", status="REFUTED", verify_status="passes",
          claim_id="C-81", mtime=T0 + timedelta(seconds=9))
    _fact(ws, "F812-ref", status="REFUTED", verify_status="passes",
          claim_id="C-81", mtime=T0 + timedelta(seconds=9))
    out = sg.settle_step(ws, "sess-f", now=T0 + timedelta(seconds=60))
    # the mixed window scores the NEGATIVE side (two reproduced
    # refutations outweigh one unverified item) — signed, in (-1, 1)
    assert (out or {}).get("step_credit") is not None
    assert _step_rows(ws), "the signed credit still banks"
    cited = {"id": "F813-cited", "creator": "C-81", "status": "PROVEN",
             "verify_status": "passes", "cited_by_deliverable": True, "verified_deliverable_use": True,
             "answers_question": False, "oracle_backed_refutation": False}
    (ws / "runs" / "verification-C-81.md").write_text(
        "verifier-identity: checker-a\nverdict: verified\n",
        encoding="utf-8")
    scalar.settle_round_credit(
        ws, [{"dispatch_id": "C-81", "round": 1}], [cited], [])
    cell = _cell(ws)
    # the calibration moves the cumulative onto the terminal endpoint
    # (the settled verification record) — never claws back phantom mass
    assert cell.success == pytest.approx(
        step_credit_module.signed_claim_credit(
            ws, "C-81", step_credit_module.settled_evidence(ws, "C-81")),
        abs=1e-6)
    assert cell.failure == pytest.approx(0.0, abs=1e-6)


# ------------------------------- 4. evidence-quality weighted (non-uniform) --

def test_step_credit_weighted_by_evidence_quality(tmp_path):
    """step_credit = f(evidence_quality, verification_status): the three
    anchors (cross-validated 1.0 / unverified 0.3 / refuted 0.0), the
    empty-evidence provisional floor, source-reliability weighting, and
    the claim+window scoping that keeps foreign/stale facts out."""
    from rlvr import step_credit as sc

    proven = {"status": "PROVEN", "verify_status": "passes"}
    pending = {"status": "OPEN", "verify_status": "pending"}
    refuted = {"status": "REFUTED", "verify_status": "passes"}

    assert sc.step_credit([proven]) == pytest.approx(1.0)
    assert sc.step_credit([pending]) == pytest.approx(0.3)
    assert sc.step_credit([refuted]) == pytest.approx(0.0)
    assert sc.step_credit([]) == pytest.approx(0.3), (
        "a step with no evidence banks the provisional floor, never 0")
    # non-uniform: mixes grade between the anchors
    assert sc.step_credit([proven, refuted]) == pytest.approx(0.5)
    assert sc.step_credit([proven, proven, pending]) == pytest.approx(
        (2.0 + 0.3) / 3)
    # source_reliability weighting (ICD-203 Admiralty letter, if available)
    b_credible = dict(proven, provenance=[{"credibility": "B2"}])
    assert sc.step_credit([b_credible]) == pytest.approx(0.9)
    f_credible = dict(proven, provenance=[{"credibility": "F6"}])
    assert sc.step_credit([f_credible]) == pytest.approx(0.5)
    # verification status dominates the letter
    assert sc.step_credit([dict(refuted,
                                provenance=[{"credibility": "A1"}])]
                          ) == pytest.approx(0.0)

    # window + claim scoping through the settle face
    ws = _ws(tmp_path, [{"id": "C-79", "status": "IN_PROGRESS"}])
    _dispatch(ws, "C-79")
    _launch(ws, "C-79", ts=T0)
    _fact(ws, "F790-mine", status="PROVEN", verify_status="passes",
          claim_id="C-79", mtime=T0 + timedelta(seconds=9))       # in
    _fact(ws, "F791-foreign", status="PROVEN", verify_status="passes",
          claim_id="C-999", mtime=T0 + timedelta(seconds=9))      # other claim
    _fact(ws, "F792-stale", status="PROVEN", verify_status="passes",
          claim_id="C-79", mtime=T0 - timedelta(seconds=60))      # before window
    items = sc.evidence_in_window(ws, claim="C-79", since_ts=_ts(T0),
                                  until=T0 + timedelta(seconds=60))
    assert [i["id"] for i in items] == ["F790-mine"]
    # the graded settle path is non-uniform across evidence classes
    ws2 = _ws(tmp_path / "graded", [{"id": "C-80", "status": "IN_PROGRESS"}])
    _dispatch(ws2, "C-80")
    _launch(ws2, "C-80", ts=T0)
    _fact(ws2, "F800-refuted", status="REFUTED", verify_status="passes",
          claim_id="C-80", mtime=T0 + timedelta(seconds=9))
    out = sg.settle_step(ws2, "sess-e", now=T0 + timedelta(seconds=60))
    # the graded settle path banks the SIGNED credit: a reproduced
    # refutation is negative evidence, never zero
    assert (out or {}).get("step_credit") is not None
    assert (out or {}).get("step_credit") < 0.0
    assert len(_step_rows(ws2)) == 1
