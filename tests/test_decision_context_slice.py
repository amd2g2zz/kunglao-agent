# -*- coding: utf-8 -*-
"""tests/test_decision_context_slice.py — O(c), the decision-context slice.

Spec: openspec/changes/decision-context-slice/ — the bounded environment
state a chain decision reads (D1: five fields, nothing else; D2: every field
read-through from an existing store, no second store; D3: decision and
worker read one state; D4: the anchor dimension table explicit and pinned;
D5: verified-delta only — worker self-assessment is never an input).

Fixtures are SYNTHETIC workspaces (privacy rule) built through the public
faces only — chain rows through rollout_chain.open/close (sealed by the
store), observations through q_cells.append_observation, rejects through
dispatch_reject.append_reject — because the learner faces refuse unsealed
rows (a hand-forged row would read back empty, not as evidence).
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import decision_context as dctx  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import rollout_chain as rc  # noqa: E402
from rlvr import state as ssig  # noqa: E402
import cost_gate  # noqa: E402
from rlvr.dispatch_reject import (  # noqa: E402
    append_reject as append_reject_row,
    build_reject_row,
)


# ------------------------------------------------------------- fixtures

def _register(ws: Path, claims: list[dict]) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims}), encoding="utf-8")


def _deps(ws: Path, depends_on: dict[str, list[str]]) -> None:
    (ws / "claim_deps.yaml").write_text(
        yaml.safe_dump({"depends_on": depends_on}), encoding="utf-8")


def _fact(ws: Path, fid: str, claim_id: str, status: str,
          create_id: str | None = None) -> None:
    """A grammar-clean fact (the migrated ICD-203 shape) citing claim_id —
    certified for non-terminal statuses, register-backed-certified for
    PROVEN/VERIFIED when the cited claim is PROVEN."""
    confidence = "high" if status in ("PROVEN", "VERIFIED", "REFUTED") \
        else "medium"
    sha = hashlib.sha256(f"{fid}:{status}:{claim_id}".encode()).hexdigest()
    p = ws / "facts" / f"{fid}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        f"---\nid: {fid}-fact\ntype: fact\ntitle: {fid}\n"
        f"created: 2026-12-10\nlast_reviewed: 2026-12-10\n"
        f"boundary_type: confirmed\npromotion_gate:\n"
        f"provenance:\n  - role: public_doc\n"
        f"    path: facts/{fid}.md\n    content_sha256: {sha}\n"
        f"    credibility: B2\nclaim: claim statement\n"
        f"reproduce: cmd\nexpected: out\nverified: pending\n"
        f"claim_id: {claim_id}\nsource: public-osint\n"
        f"confidence: {confidence}\n"
        f"status: {status}\ncreator: {create_id or 'd-1'}\n"
        f"---\n\n# {fid}\nbody\n", encoding="utf-8")


def _hypothesis(ws: Path, hid: str, claim_id: str,
                status: str = "open") -> None:
    (ws / "hypotheses").mkdir(parents=True, exist_ok=True)
    (ws / "hypotheses" / f"{hid}.md").write_text(
        f"---\nid: {hid}\nclaim_id: {claim_id}\n"
        f"competitor_group: cg-{hid}\ncandidates: [A, B]\n"
        f"status: {status}\nschema_rev: 2\n"
        f"---\n\n# {hid}\nmotivation\n", encoding="utf-8")


def _chain(ws: Path, claim: str, family: str, dispatch_id: str,
           terminal: str, ts: str) -> str:
    """Open + close one chain through the public faces (sealed rows);
    returns the minted chain id (rl-<n> off the open-row count)."""
    out = rc.open(ws, claim=claim, method_family=family, action="dispatch",
                  params=None, dispatch_id=dispatch_id, agent="w",
                  ts=ts, decision_id=None)
    assert out.get("appended") is True, out
    cid = out["chain_id"]
    assert rc.close(ws, cid, terminal, ts=ts)
    return cid


def _ws(tmp_path: Path) -> Path:
    """The synthetic decision workspace: C-001 PROVEN, C-002 OPEN (the
    candidate), C-003 OPEN depending on C-002 (blocked), C-004 OPEN
    depending on C-001 (ready)."""
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    _register(ws, [
        {"id": "C-001", "status": "PROVEN", "answers_question": "PQ1"},
        {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        {"id": "C-003", "status": "OPEN"},
        {"id": "C-004", "status": "OPEN"},
    ])
    _deps(ws, {"C-003": ["C-002"], "C-004": ["C-001"]})
    (ws / "runs").mkdir(parents=True)
    return ws


def _observation(ws: Path, signature: str, family: str, credit: float,
                  ts: str, claim: str, dispatch_id: str) -> None:
    """One A1 macro reward observation at (signature, family) — the
    slice posterior's CURRENT feed (the legacy settlement row shape is
    not a reader here anymore). A 0.0 fixture credit means pure failure
    mass on the current face."""
    signed = -1.0 if credit == 0.0 else credit
    q_cells.append_observation(
        ws, signature, family, signed, source=q_cells.A1_SOURCE,
        claim=claim, agent="w", dispatch_id=dispatch_id, ts=ts,
        credit_kind=q_cells.CREDIT_KIND_A1_REWARD,
        reward_block={"completion": max(signed, 0.0),
                      "milestone_progress": 0.0, "cost_term": 0.0,
                      "r": signed},
        rubric_version=1,
        arm_key_col=f"{family}|facts_snapshot|none|0")


# --------------------------------------------- D1 field 1: hypothesis

def test_build_slice_lists_the_claims_open_hypotheses(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    _hypothesis(ws, "H-001", "C-002")
    _hypothesis(ws, "H-002", "C-002")
    _hypothesis(ws, "H-003", "C-004")       # another claim's hypothesis
    _hypothesis(ws, "H-004", "C-002", status="refuted")  # terminal

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    open_ids = [h["id"] for h in slice_doc["hypothesis"]["open"]]
    assert open_ids == ["H-001", "H-002"]
    assert slice_doc["hypothesis"]["open_count"] == 2


def test_build_slice_hypotheses_list_is_bounded(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    total = dctx.HYPOTHESES_CAP + 3
    for i in range(total):
        _hypothesis(ws, f"H-{i:03d}", "C-002")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert len(slice_doc["hypothesis"]["open"]) == dctx.HYPOTHESES_CAP
    assert slice_doc["hypothesis"]["open_count"] == total


# --------------------------------------------- D1 field 2: evidence strength

def test_build_slice_evidence_counts_verified_facts_citing_the_claim(tmp_path):
    # Arrange — two certified INFERRED facts cite C-002 (present, not
    # verified); one certified VERIFIED fact cites C-001 (register-backed
    # PROVEN — the only certified-terminal shape)
    ws = _ws(tmp_path)
    _fact(ws, "F001", "C-002", "INFERRED")
    _fact(ws, "F002", "C-002", "INFERRED")
    _fact(ws, "F003", "C-001", "VERIFIED")

    # Act
    slice_c2 = dctx.build_slice(ws, "C-002")
    slice_c1 = dctx.build_slice(ws, "C-001")

    # Assert
    assert slice_c2["evidence"] == {"facts_cited": 2, "verified": [],
                                    "verified_count": 0}
    assert slice_c1["evidence"]["verified_count"] == 1
    assert slice_c1["evidence"]["verified"] == ["F003"]


def test_build_slice_evidence_verified_list_is_bounded(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    total = dctx.EVIDENCE_CAP + 2
    for i in range(total):
        _fact(ws, f"F{i:03d}", "C-002", "VERIFIED")

    # Act — C-002 must be PROVEN for its cited facts to certify terminal
    _register(ws, [
        {"id": "C-002", "status": "PROVEN"},
    ])
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert len(slice_doc["evidence"]["verified"]) == dctx.EVIDENCE_CAP
    assert slice_doc["evidence"]["verified_count"] == total


# ------------------------------------------ D1 field 3: dependency closure

def test_build_slice_marks_dependencies_ready_when_parents_terminal(tmp_path):
    # Arrange
    ws = _ws(tmp_path)  # C-004 depends_on C-001 (PROVEN)

    # Act
    slice_doc = dctx.build_slice(ws, "C-004")

    # Assert
    assert slice_doc["dependencies"]["ready"] is True
    assert slice_doc["dependencies"]["blocked_by"] == []


def test_build_slice_lists_the_unmet_dependencies_for_a_blocked_claim(tmp_path):
    # Arrange — C-003 depends_on C-002 (OPEN: not terminal)
    ws = _ws(tmp_path)

    # Act
    slice_doc = dctx.build_slice(ws, "C-003")

    # Assert
    assert slice_doc["dependencies"]["ready"] is False
    assert slice_doc["dependencies"]["blocked_by"] == ["C-002"]
    assert slice_doc["dependencies"]["open_parents"] == 1


def test_build_slice_blocks_when_a_parent_left_the_register(tmp_path):
    # Arrange — the dep edge names a parent the register no longer has
    ws = _ws(tmp_path)
    _register(ws, [{"id": "C-003", "status": "OPEN"}])
    _deps(ws, {"C-003": ["C-999"]})

    # Act
    slice_doc = dctx.build_slice(ws, "C-003")

    # Assert — readiness is verified, never assumed: an absent parent
    # cannot be shown terminal, so the closure stays blocked
    assert slice_doc["dependencies"]["ready"] is False
    assert slice_doc["dependencies"]["blocked_by"] == ["C-999"]


def test_build_slice_blocked_by_list_is_bounded(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    parents = [f"C-{i:03d}" for i in range(100, 100 + dctx.DEPS_CAP + 5)]
    _register(ws, [{"id": "C-003", "status": "OPEN"}]
              + [{"id": p, "status": "OPEN"} for p in parents])
    _deps(ws, {"C-003": parents})

    # Act
    slice_doc = dctx.build_slice(ws, "C-003")

    # Assert
    assert len(slice_doc["dependencies"]["blocked_by"]) == dctx.DEPS_CAP


# --------------------------------------------- D1 field 4: negative knowledge

def test_build_slice_carries_recent_settled_attempts_per_family(tmp_path):
    # Arrange — a claim with 2 failed attempts of one family and 1
    # solved attempt of another (the spec's bounded factual face)
    ws = _ws(tmp_path)
    _chain(ws, "C-002", "static-decompile", "d-1", "failed",
           "2026-12-10T01:00:00Z")
    _chain(ws, "C-002", "static-decompile", "d-2", "failed",
           "2026-12-10T02:00:00Z")
    _chain(ws, "C-002", "dynamic-trace", "d-3", "solved",
           "2026-12-10T03:00:00Z")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    attempts = slice_doc["negative_knowledge"]["attempts"]
    assert attempts["static-decompile"]["count"] == 2
    assert attempts["static-decompile"]["recent"] == [
        {"chain_id": "rl-2", "dispatch_id": "d-2", "outcome": "failed",
         "ts": "2026-12-10T02:00:00Z"},
        {"chain_id": "rl-1", "dispatch_id": "d-1", "outcome": "failed",
         "ts": "2026-12-10T01:00:00Z"}]
    assert attempts["dynamic-trace"]["count"] == 1
    assert attempts["dynamic-trace"]["recent"][0]["outcome"] == "solved"


def test_build_slice_attempts_recent_list_is_bounded(tmp_path):
    # Arrange — one family with more settled failures than the cap
    ws = _ws(tmp_path)
    total = dctx.NEG_ATTEMPTS_CAP + 1
    for i in range(total):
        _chain(ws, "C-002", "static-decompile", f"d-{i}", "failed",
               f"2026-12-10T0{i}:00:00Z")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert — the most recent N attempts with dispatch ids plus the
    # aggregate count, and nothing beyond that
    entry = slice_doc["negative_knowledge"]["attempts"]["static-decompile"]
    assert len(entry["recent"]) == dctx.NEG_ATTEMPTS_CAP
    assert entry["count"] == total
    assert entry["recent"][0]["dispatch_id"] == f"d-{total - 1}"
    assert entry["recent"][-1]["dispatch_id"] == f"d-{total - dctx.NEG_ATTEMPTS_CAP}"


def test_build_slice_counts_dispatch_rejects_as_refusals(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    row1 = build_reject_row(claim="C-002", reason="worker_budget.snapshot",
                            ts="2026-12-10T01:00:00Z")
    row2 = build_reject_row(claim="C-002", reason="worker_budget.max_retries",
                            ts="2026-12-10T02:00:00Z")
    append_reject_row(ws, row1)
    append_reject_row(ws, row2)

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    rejects = slice_doc["negative_knowledge"]["rejects"]
    assert rejects["count"] == 2
    assert [r["reason"] for r in rejects["recent"]] == [
        "worker_budget.max_retries", "worker_budget.snapshot"]
    assert rejects["recent"][0]["ts"] == "2026-12-10T02:00:00Z"


# ------------------------------------------- D1 field 5: posterior at anchor

def test_build_slice_posterior_reads_the_anchor_cell_families(tmp_path):
    # Arrange — one settled failure observation AT the anchor (appended
    # LAST: the fold discounts earlier observations, so the anchor row
    # carries its full weight) and one at a different signature (not the
    # anchor's cell)
    ws = _ws(tmp_path)
    anchor = q_cells.task_open_signature(ws)
    _observation(ws, "0123456789ab", "dynamic-trace", 1.0,
                 "2026-12-10T01:00:00Z", "C-002", "d-2")
    _observation(ws, anchor, "static-decompile", 0.0,
                 "2026-12-10T02:00:00Z", "C-002", "d-1")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert — the posterior names the families observed AT the anchor
    # cell only, with their discounted masses (a 0.0 settled credit
    # banks pure failure mass)
    cells = slice_doc["posterior"]["anchor_cell"]
    assert set(cells) == {"static-decompile"}
    assert cells["static-decompile"] == {"success": 0.0, "failure": 1.0,
                                         "n_pending": 0}
    assert slice_doc["posterior"]["families_observed"] == 1


def test_build_slice_posterior_family_list_is_bounded(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    anchor = q_cells.task_open_signature(ws)
    total = dctx.POSTERIOR_CAP + 1
    for i in range(total):
        _observation(ws, anchor, f"family-{i:02d}", 0.0,
                     "2026-12-10T01:00:00Z", "C-002", f"d-{i}")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert len(slice_doc["posterior"]["anchor_cell"]) == dctx.POSTERIOR_CAP
    assert slice_doc["posterior"]["families_observed"] == total


# ---------------------------------------------- D1 field 6: budget / in-flight

def test_build_slice_budget_reads_cost_and_deadline(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    cost_gate.append_event(ws, 3.0, "hook")
    (ws / "analysis_state.txt").write_text(
        "deadline_ts: 1999999999\n", encoding="utf-8")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert slice_doc["budget"] == {"fraction": 0.06, "spent": 3.0,
                                   "hard_cap": 50.0}
    assert slice_doc["in_flight"]["deadline_ts"] == 1999999999


def test_build_slice_budget_absent_cost_face_is_zero(tmp_path):
    # Arrange — no cost rows, no deadline line
    ws = _ws(tmp_path)

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert slice_doc["budget"] == {"fraction": 0.0, "spent": 0.0,
                                   "hard_cap": 50.0}
    assert slice_doc["in_flight"]["deadline_ts"] is None


def test_build_slice_in_flight_reads_open_chains_and_workers(tmp_path):
    # Arrange — one open chain on the claim, one closed chain, one
    # in-progress worker and one delivered (terminal) worker status
    ws = _ws(tmp_path)
    rc.open(ws, claim="C-002", method_family="static-decompile",
            action="dispatch", params=None, dispatch_id="d-9", agent="w1",
            decision_id=None)
    rc.open(ws, claim="C-001", method_family="dynamic-trace",
            action="dispatch", params=None, dispatch_id="d-8", agent="w2",
            decision_id=None)
    assert rc.close(ws, "rl-1", "failed")
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "runs" / "worker-status-w1.md").write_text(
        "status: in-progress\n", encoding="utf-8")
    (ws / "runs" / "worker-status-w2.md").write_text(
        "status: done\n", encoding="utf-8")

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert slice_doc["in_flight"]["open_chain_count"] == 1
    assert slice_doc["in_flight"]["open_chains"] == [
        {"chain_id": "rl-2", "claim": "C-001",
         "family": "dynamic-trace"}]
    assert slice_doc["in_flight"]["active_workers"] == 1


def test_build_slice_in_flight_open_chain_list_is_bounded(tmp_path):
    # Arrange — more open chains than the cap (an unbounded in-flight list
    # is a stall vector)
    ws = _ws(tmp_path)
    total = dctx.OPEN_CHAINS_CAP + 2
    for i in range(total):
        rc.open(ws, claim="C-002", method_family="static-decompile",
                action="dispatch", params=None, dispatch_id=f"d-{i}",
                agent=f"w{i}", decision_id=None)

    # Act
    slice_doc = dctx.build_slice(ws, "C-002")

    # Assert
    assert len(slice_doc["in_flight"]["open_chains"]) == dctx.OPEN_CHAINS_CAP
    assert slice_doc["in_flight"]["open_chain_count"] == total


# ------------------------------------------------------ D2: read-through only

def test_build_slice_is_a_pure_read_of_the_existing_stores(tmp_path):
    # Arrange
    ws = _ws(tmp_path)
    _hypothesis(ws, "H-001", "C-002")
    _chain(ws, "C-002", "static-decompile", "d-1", "failed",
           "2026-12-10T01:00:00Z")

    # Act — two reads of one unchanged workspace
    first = dctx.build_slice(ws, "C-002")
    second = dctx.build_slice(ws, "C-002")

    # Assert — read-through, no second store: the same inputs read the
    # same slice twice
    assert first == second
    assert first["schema"] == dctx.SLICE_SCHEMA
    assert first["claim"] == "C-002"
    assert first["anchor"] == q_cells.task_open_signature(ws)


# ------------------------------------------------ input boundary: refuse loudly

@pytest.mark.parametrize("bad", ["", "  ", "claim-2", "C-2", "c-002",
                                 "C-002; rm -rf", None])
def test_build_slice_refuses_invalid_claim_names_loudly(tmp_path, bad):
    # Arrange
    ws = _ws(tmp_path)

    # Act / Assert — an invalid claim name never yields a silent empty
    # slice (the slice is a state contract, not a default)
    with pytest.raises(ValueError):
        dctx.build_slice(ws, bad)


# --------------------------------------------- D4: the anchor dimension table

def test_anchor_dimension_table_matches_the_signature_face(tmp_path):
    # Arrange — the ACTUAL serialized signature vs an independent
    # reconstruction from the snapshot's own faces (never a call into
    # signature_str — that would be a mirror, not a pin)
    ws = _ws(tmp_path)
    snap = ssig.snapshot(ws)

    # Act — the reconstruction the documented table names, in the
    # table's order, from the snapshot's faces
    chain = snap.get("chain")
    tokens = (snap.get("probe") or {}).get("tokens") or []
    belief = snap.get("belief") or {}
    reconstruction: list[tuple[str, str]] = [
        ("fc", str((snap.get("facts") or {}).get("bucket", 0))),
        ("fv", str((snap.get("facts") or {}).get("verified", 0))),
        ("cp", str((snap.get("claims") or {}).get("pattern") or "-")),
        ("bg", str((snap.get("budget") or {}).get("bucket", 0))),
        ("ch", "-" if not chain else f"{chain['k']}/{chain['n']}"),
        ("ph", str(snap.get("phase") or "-")),
        ("ob", str((snap.get("obstacles") or {}).get("kinds") or "-")),
        ("pf", ",".join(str(t) for t in sorted(tokens)) or "-"),
        ("bf", "u" if belief.get("declared_unknown") else "-"),
        ("sd", "-"),
    ]
    expected = ssig.SCHEMA + "".join(
        f"|{name}={value}" for name, value in reconstruction)
    actual = ssig.signature_str(snap)

    # Assert — adding/removing/reordering a hashed dimension changes
    # one of the two sides and this pin fails naming the drift; changing
    # the hashed dimensions is a design change (it re-keys every cell)
    documented = [name for name, _ in dctx.ANCHOR_DIMENSIONS]
    assert documented == ["schema"] + [name for name, _ in reconstruction], (
        f"the documented anchor table {documented} no longer matches the "
        f"reconstructed dimension face "
        f"{['schema'] + [name for name, _ in reconstruction]}")
    assert actual == expected, (
        f"the signature face serialized {actual!r} but the documented "
        f"table builds {expected!r} — a hashed dimension changed; "
        "changing them is a design change (re-keys every cell)")


def test_signature_moves_when_a_hashed_dimension_moves(tmp_path):
    # Arrange — one baseline snapshot, then three dimension moves
    ws = _ws(tmp_path)
    _fact(ws, "F001", "C-001", "INFERRED")
    base = ssig.signature_str(ssig.snapshot(ws))

    # Act / Assert — a fact landing moves fc/fv (count + verified)
    _fact(ws, "F002", "C-001", "VERIFIED")
    after_facts = ssig.signature_str(ssig.snapshot(ws))
    assert after_facts != base, (
        f"a verified fact landed but fc/fv did not move: "
        f"{base!r} -> {after_facts!r}")

    # a claim flipping terminal moves cp
    _register(ws, [
        {"id": "C-001", "status": "PROVEN", "answers_question": "PQ1"},
        {"id": "C-002", "status": "PROVEN", "answers_question": "PQ1"},
        {"id": "C-003", "status": "OPEN"},
        {"id": "C-004", "status": "OPEN"}])
    after_claim = ssig.signature_str(ssig.snapshot(ws))
    assert after_claim != after_facts, (
        f"a claim flipped terminal but cp did not move: "
        f"{after_facts!r} -> {after_claim!r}")

    # spend landing moves bg (the budget fraction bucket)
    cost_gate.append_event(ws, 40.0, "hook")
    after_cost = ssig.signature_str(ssig.snapshot(ws))
    assert after_cost != after_claim, (
        f"spend was recorded but bg did not move: "
        f"{after_claim!r} -> {after_cost!r}")