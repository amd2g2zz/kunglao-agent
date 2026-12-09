# -*- coding: utf-8 -*-
"""Group measurements through the real parked settlement path.

Issue 1064 — group-only settlement (S3): a verified group result records
one claim-level settlement, member posteriors stay untouched, a member's
individual credit joins its original dispatch once, and an interrupted
collection keeps what was observed without inventing an experience row
for the unexecuted prefix.
"""

import json

import pytest

import claims_store
from _common import sha256_file
from rlvr import learning_seal, ledger, q_cells, settlement_wire as wire
from test_blind_verdict_bank_1005 import (T0, _mint, _set_status,
                                          _verification, _ws)


@pytest.fixture(autouse=True)
def armed(tmp_path, monkeypatch):
    key = tmp_path / "group-learning.key"
    key.write_bytes(b"k" * 48)
    monkeypatch.setattr(learning_seal, "KEY_PATH", key)


def _park(ws, claim, artifacts):
    return wire.park_blind_input(ws, claim, artifacts)


def _verdict(ws, claim, parked, **faces):
    doc = {
        "schema": "settlement-verdict/1",
        "claim": claim,
        "identity": "kunglao-settler",
        "trajectory_credit": faces.pop("trajectory_credit", 1.0),
        "review_id": parked["doc"].get("review_id"),
    }
    doc.update(faces)
    wire.write_sealed_verdict(ws, claim, doc)
    return doc


def _group_verdict(ws, claim, parked, members, evidence):
    return _verdict(
        ws, claim, parked,
        actions=[],
        attribution={"scope": "group", "dispatch_ids": members,
                     "evidence": [evidence]},
    )


def _settle(ws, claim, **kw):
    return wire.settle_parked(ws, claim, now=T0, **kw)


@pytest.mark.parametrize("aggregate", [True, False])
def test_group_ruling_never_credits_the_last_member(tmp_path, aggregate):
    claim = "C-1"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    members = [_mint(ws, claim, family=f"m-{i}") for i in range(3)]
    evidence = "evidence/group-total.json"
    (ws / evidence).write_text(json.dumps({"matched": 14}))
    parked = _park(ws, claim, [evidence])
    if aggregate:
        _group_verdict(ws, claim, parked, members, evidence)
    else:
        _verdict(ws, claim, parked,
                 actions=[{"action_id": "group-of-three", "credit": 1,
                           "evidence": [evidence]}])
    _verification(ws, claim)

    for first in (True, False):
        res = _settle(ws, claim, oracle_verdict="pass",
                      has_reproducible_evidence=True)
        assert res["settled"] == (aggregate and first), res
        for did in members:
            assert wire.bank_confirmed_dispatch(ws, claim, did)
            assert q_cells.banked_mass(ws, did) == (0.0, 0.0, 0)

    if not aggregate:
        # An aggregate label re-labelled as an action is not individual
        # evidence: the refusal names its attribution reason.
        assert "attribution" in res["reason"]
        return

    saved = ledger.fold(ws, f"task/{claim}")["settlement"]
    assert saved["attribution"]["dispatch_ids"] == members
    assert saved["trajectory_actions"] == []
    # One claim-level task settlement (the row-counting readers count the
    # claim once), no member-kind rows yet.
    assert [r["rollout_id"] for r in ledger.settled(ws, kind="task")] == [
        f"task/{claim}"]

    # A later ruling still pointing at the group bytes cannot be re-read
    # as individual evidence for the first member.
    _verdict(ws, claim, parked,
             actions=[{"action_id": members[0], "credit": 1,
                       "evidence": [evidence]}])
    refused = _settle(ws, claim, oracle_verdict="pass")
    assert not refused["settled"]
    assert "attribution" in refused["reason"]
    assert q_cells.banked_mass(ws, members[0]) == (0.0, 0.0, 0)

    # A new evidence snapshot re-opens the assignment; the first member is
    # then credited once on its original dispatch, the others stay put.
    individual = "evidence/member-receipt.txt"
    (ws / individual).write_text("Independent measurement from the first agent.")
    late = _park(ws, claim, [evidence, individual])
    assert late["parked"], late
    assert wire.pending_settlements(ws) == [{"claim": claim,
                                             "path": late["path"]}]
    _verdict(ws, claim, late,
             actions=[{"action_id": members[0], "credit": 1,
                       "evidence": [individual]}])
    one = _settle(ws, claim, oracle_verdict="pass")
    assert one["q_cell_bank"]["dispatch_id"] == members[0]
    assert ledger.fold(ws, f"task/{claim}")["settlement"] == saved
    assert q_cells.banked_mass(ws, members[0]) == (1.0, 0.0, 1)
    assert all(q_cells.banked_mass(ws, d) == (0.0, 0.0, 0)
               for d in members[1:])


def test_member_credit_and_repeat_interleaving(tmp_path):
    claim = "C-2"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    members = [_mint(ws, claim, family=f"m-{i}") for i in range(2)]
    refs = []
    for i in range(2):
        path = f"evidence/member-{i}.txt"
        (ws / path).write_text(f"measured member {i}")
        refs.append(path)
    parked = _park(ws, claim, refs)
    _verification(ws, claim)

    for repeat in range(2):
        for i, did in enumerate(members):
            _verdict(ws, claim, parked,
                     actions=[{"action_id": did, "credit": float(i),
                               "evidence": [refs[i]]}])
            res = _settle(ws, claim, oracle_verdict="pass")
            assert res["settled"] is (repeat == 0)
            assert q_cells.banked_mass(ws, did) == (float(i), 1.0 - i, 1)

    # Member credit is a component row, never a second task rollout.
    member_rows = [r for r in ledger.read(ws)
                   if r["rollout_id"].startswith(f"task/{claim}/member/")]
    assert member_rows and {r["kind"] for r in member_rows} == {
        "member_credit"}
    assert ledger.settled(ws, kind="task") == []


def test_later_new_dispatch_can_receive_separate_evidence(tmp_path):
    claim = "C-7"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    a, b = [_mint(ws, claim, family=f"m-{i}") for i in range(2)]
    group_evidence = "evidence/group.txt"
    (ws / group_evidence).write_text("Combined A and B match.")
    first = _park(ws, claim, [group_evidence])
    _group_verdict(ws, claim, first, [a, b], group_evidence)
    _verification(ws, claim)
    assert _settle(ws, claim, oracle_verdict="pass")["settled"]

    c = _mint(ws, claim, family="third")
    assert not _park(ws, claim, [group_evidence])["parked"]
    own = "evidence/third.txt"
    (ws / own).write_text("Independently verified third observation.")
    later = _park(ws, claim, [group_evidence, own])
    assert later["parked"] and wire.pending_settlements(ws)
    _verdict(ws, claim, later,
             actions=[{"action_id": c, "credit": 1,
                       "evidence": [group_evidence]}])
    assert not _settle(ws, claim, oracle_verdict="pass")["settled"]
    _verdict(ws, claim, later,
             actions=[{"action_id": c, "credit": 1, "evidence": [own]}])
    out = _settle(ws, claim, oracle_verdict="pass")
    assert out["q_cell_bank"]["dispatch_id"] == c
    assert [q_cells.banked_mass(ws, did)
            for did in (a, b, c)] == [(0, 0, 0), (0, 0, 0), (1, 0, 1)]


def test_single_dispatch_with_own_id_preserves_oracle_cap(tmp_path):
    claim = "C-9"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    did = _mint(ws, claim)
    ref = "evidence/negative.txt"
    (ws / ref).write_text("Measured result is outside the goal.")
    parked = _park(ws, claim, [ref])
    _verdict(ws, claim, parked,
             trajectory_credit=1,
             actions=[{"action_id": did, "credit": 1, "evidence": [ref]}])
    out = _settle(ws, claim, oracle_verdict="fail")
    assert out["settled"] and out["settlement"]["reward"] <= 0.05
    assert q_cells.banked_mass(ws, did)[0] <= 0.05


def test_interrupted_collection_keeps_the_observed_prefix_only(tmp_path):
    claim = "C-4"
    unstarted = "C-4-next"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    a, b = [_mint(ws, claim, family=f"m-{i}") for i in range(2)]
    prefix = "evidence/prefix-measurement.json"
    (ws / prefix).write_text(json.dumps({"measured": [0, 1]}))
    parked = _park(ws, claim, [prefix])
    _group_verdict(ws, claim, parked, [a, b], prefix)
    _verification(ws, claim)
    assert _settle(ws, claim, oracle_verdict="pass")["settled"]

    saved = ledger.fold(ws, f"task/{claim}")["settlement"]
    assert saved["group_evidence_hashes"] == {
        prefix: sha256_file(ws / prefix)}  # observed bytes retained
    assert saved["attribution"]["dispatch_ids"] == [a, b]
    # The unknown member keeps its prior mass and gets no experience from
    # the group outcome.
    assert q_cells.banked_mass(ws, b) == (0.0, 0.0, 0)
    assert not [r for r in ledger.read(ws)
                if r["rollout_id"] == f"task/{claim}/member/{b}"]
    dispatch_ids = {r.get("dispatch_id") for r in q_cells.dispatch_rows(ws)}
    assert {a, b} <= dispatch_ids
    # The unstarted proposal contributes no execution experience at all.
    assert unstarted not in dispatch_ids
    assert not [r for r in ledger.read(ws) if r.get("anchor") == unstarted]


def test_multi_producer_park_refuses_without_the_learning_key(
        tmp_path, monkeypatch):
    claim = "C-5"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    _mint(ws, claim, family="m-0")
    _mint(ws, claim, family="m-1")
    ref = "evidence/group.txt"
    (ws / ref).write_text("two producers")
    monkeypatch.setattr(learning_seal, "KEY_PATH",
                        tmp_path / "missing-learning.key")

    with pytest.raises(ValueError, match="requires a valid host seal"):
        wire.park_blind_input(ws, claim, [ref])

    # The single-dispatch face keeps its legacy unsigned shape.
    single = "C-6"
    ws2 = _ws(tmp_path / "single", [{"id": single, "status": "OPEN"}])
    _mint(ws2, single)
    (ws2 / ref).write_text("one producer")
    out = wire.park_blind_input(ws2, single, [ref])
    assert out["parked"] is True
    assert "review_id" not in out["doc"]


def _dispatch_only(ws, claim, family):
    """One committed dispatch whose q-cell observation has NOT been
    recorded yet — the execution callback still owns that row."""
    _set_status(ws, claim, "OPEN")
    began = claims_store.begin_dispatch(
        ws, claim, "hook:worker_budget", tier=1, prompt="fixture",
        agent="w-test", method_family=family)
    assert began.ok, claim
    assert claims_store.commit_dispatch(ws, claim).ok, claim
    assert claims_store.confirm_dispatch(ws, claim), claim
    return str(began.journal_id)


def test_deferred_member_credit_banks_once_after_the_callback(tmp_path):
    claim = "C-8"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    a = _dispatch_only(ws, claim, "m-a")
    b = _dispatch_only(ws, claim, "m-b")
    ref_a = "evidence/member-a.txt"
    (ws / ref_a).write_text("member a measured")
    ref_b = "evidence/member-b.txt"
    (ws / ref_b).write_text("member b measured")
    parked = _park(ws, claim, [ref_a, ref_b])
    _verification(ws, claim)
    decisions = ws / q_cells.DISPATCH_DECISION_REL
    decisions.mkdir(parents=True, exist_ok=True)
    (decisions / f"{a}-toolcall.json").write_text("{}", encoding="utf-8")

    _verdict(ws, claim, parked,
             actions=[{"action_id": a, "credit": 0.8, "evidence": [ref_a]}])
    first = _settle(ws, claim, oracle_verdict="pass")
    assert first["settled"]
    assert first["q_cell_bank"]["reason"] == "execution-unconfirmed"
    assert q_cells.banked_mass(ws, a) == (0.0, 0.0, 0)

    # The execution callback records the dispatch observation, then
    # reconciles the deferred credit.
    q_cells.record_dispatch_observation(
        ws, "fixture envelope", envelope_meta={"method_family": "m-a"},
        claim=claim, agent="w-test", dispatch_id=a)
    assert wire.bank_confirmed_dispatch(ws, claim, a)
    assert q_cells.banked_mass(ws, a) == (0.8, 0.2, 1)
    assert wire.bank_confirmed_dispatch(ws, claim, a)
    assert q_cells.banked_mass(ws, a) == (0.8, 0.2, 1)
    assert q_cells.banked_mass(ws, b) == (0.0, 0.0, 0)


def test_member_credit_follows_the_verified_member_under_a_failed_oracle(
        tmp_path):
    claim = "C-10"
    ws = _ws(tmp_path, [{"id": claim, "status": "OPEN"}])
    a, _b = [_mint(ws, claim, family=f"m-{i}") for i in range(2)]
    ref = "evidence/member-a.txt"
    (ws / ref).write_text("member a verified independently")
    other = "evidence/member-b.txt"
    (ws / other).write_text("member b measured")
    parked = _park(ws, claim, [ref, other])
    _verification(ws, claim)
    _verdict(ws, claim, parked,
             actions=[{"action_id": a, "credit": 1.0, "evidence": [ref]}])
    out = _settle(ws, claim, oracle_verdict="fail",
                  has_reproducible_evidence=True)
    assert out["settled"]
    # The task reward stays oracle-locked ...
    assert out["settlement"]["reward"] <= 0.05
    # ... while the member posterior consumes its verified member credit
    # (the S3 design decision; see the openspec design.md).
    assert q_cells.banked_mass(ws, a) == (1.0, 0.0, 1)
