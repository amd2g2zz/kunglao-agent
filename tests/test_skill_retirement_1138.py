#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""#1138 task 5.2 — retirement wiring on the settlement face.

A failed/refuted settled outcome for a chain that used a skill demotes
the skill back to staging and writes the tombstone row (spec
"Retirement SHALL be evidence-triggered"). The wiring rides the settle
pass's disposition loop (scripts/settle_round_credit.py — the same wire
that closes the chains); the store face is
rlvr.skill_store.demote_failed_uses. Fail-open: a store fault is one
canonical warn, never a settle-pass death.

RED anchors: no such face exists yet (the import below fails), and no
settlement demotes anything today.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
TESTS = REPO / "tests"
for _p in (str(SCRIPTS), str(TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _dispatch_fixture import mint_one  # noqa: E402
from rlvr import skill_store as store  # noqa: E402

FAMILY = "probe-skill"


# ------------------------------------------------------------------ helpers
def _ws(tmp_path: Path, name: str) -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "notes").mkdir()
    return ws


def _skill_md() -> str:
    return ("---\n"
            f"name: {FAMILY}\n"
            "description: probe skill\n"
            "cue:\n"
            "  check: \"true\"\n"
            "  timeout: 5\n"
            "---\n\n# probe skill\n")


def _active_skill(store_ws: Path, tmp_path: Path | None = None) -> None:
    """One admitted skill in store_ws's active set (two independent
    settled chains in the SAME workspace through the production
    settlement face)."""
    assert store.create_candidate(store_ws, FAMILY, _skill_md())["created"]
    for claim in ("C-1", "C-2"):
        _settle_row(store_ws, claim)
        assert store.record_outcome(
            store_ws, FAMILY, claim=claim,
            verdict=store.OUTCOME_VERIFIED)["recorded"]
    assert store.promote(store_ws, FAMILY)["promoted"]
    assert store.list_active(store_ws) == [FAMILY]


def _settle_row(ws: Path, claim: str) -> None:
    """One settled task row through the ledger (the store's evidence
    joins read it through the settled-credit accessor)."""
    from rlvr import learning_seal as _seal
    from rlvr import ledger as _rl
    _rl.record(ws, kind="task", anchor=claim, signals=[],
               rollout_id=f"task/{claim}")
    res = _rl.settle(ws, f"task/{claim}", {
        "reward": 1.0, "band": "TRAJECTORY", "rule_id": "trajectory",
        "tier": "GOLD", "verifier_credit": 1.0,
        "evidence_refs": [f"evidence/{claim}.bin"],
        "settled_ts": "2026-12-01T00:00:00Z"}, sign=_seal.sign_row)
    assert res.get("appended"), res


def _settle_claim(ws: Path, claim_id: str, status: str) -> dict:
    """Settle one terminal claim: the settled chain reference + the
    store's own disposition sweeps (the settle pass that hosted them
    retired with the ladder)."""
    mint_one(ws, {"id": claim_id, "status": status,
                  "answers_question": None})
    _settle_row(ws, claim_id)
    from rlvr import skill_store
    skill_store.settle_claim_skills(ws, claim_id, status)
    skill_store.promote_staged(ws)
    return {"settled": 1}


# ------------------------------------------------------------------ demotion
def test_a_refuted_settlement_demotes_the_used_skill(tmp_path):
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-9",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    _settle_claim(ws, "C-9", "REFUTED")

    assert store.list_active(ws) == [], "the skill must leave the active set"
    assert (ws / ".claude" / "skill-staging" / FAMILY
            / "SKILL.md").is_file(), "demotion returns it to staging"
    rows = store.tombstones(ws)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["schema"] == "skill-tombstone/1", row
    assert row["skill"] == FAMILY, row
    assert row["claim"] == "C-9", row
    assert row["verdict"] == store.OUTCOME_REFUTED, row
    assert row["credit_ref"] == "task/C-9", row
    assert row["workspace"] == str(ws.resolve()), row


def test_a_negative_settlement_demotes_the_used_skill(tmp_path):
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-8",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    _settle_claim(ws, "C-8", "NEGATIVE")

    assert store.list_active(ws) == []
    rows = store.tombstones(ws)
    assert len(rows) == 1 and rows[0]["verdict"] == store.OUTCOME_FAILED, rows


def test_a_passed_settlement_does_not_demote(tmp_path):
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-7",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    _settle_claim(ws, "C-7", "PROVEN")

    assert store.list_active(ws) == [FAMILY], "a passed outcome never retires"
    assert store.tombstones(ws) == []


def test_a_censored_settlement_does_not_demote(tmp_path):
    """DEFERRED is terminal but neither pass nor fail: no retirement
    (retirement is evidence-triggered, never rank)."""
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-6",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    _settle_claim(ws, "C-6", "DEFERRED")

    assert store.list_active(ws) == [FAMILY]
    assert store.tombstones(ws) == []


def test_a_failed_claim_without_a_used_skill_settles_clean(tmp_path):
    """No outcome row names the claim -> the settle pass runs clean and
    demotes nothing (retirement needs the use evidence, not just a
    failed settlement)."""
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-5",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    out = _settle_claim(ws, "C-9", "REFUTED")

    assert out.get("settled") == 1, out
    assert store.list_active(ws) == [FAMILY]
    assert store.tombstones(ws) == []


# ------------------------------------------------------------------ fail-open
def test_a_store_fault_never_kills_the_settle_pass(tmp_path, monkeypatch):
    """The retirement face is fail-open: a scan fault inside the store
    is one canonical warn; the settle pass completes its primary work
    and the next pass retries."""
    ws = _ws(tmp_path, "store")
    _active_skill(ws, tmp_path)
    assert store.record_outcome(
        ws, FAMILY, claim="C-9",
        verdict=store.OUTCOME_VERIFIED)["recorded"]

    def _boom(*_a, **_kw):
        raise RuntimeError("probe fault")

    monkeypatch.setattr(store, "list_active", _boom)

    out = _settle_claim(ws, "C-9", "REFUTED")

    assert out.get("settled") == 1, out
    # the demotion did not happen (the scan faulted) — never a half
    # state and never a crashed pass
    assert (ws / ".claude" / "skills" / FAMILY / "SKILL.md").is_file()
    assert not (ws / "runs" / "skill-tombstones.jsonl").exists()


def test_the_retirement_status_map_mirrors_the_chain_failed_set():
    """The store's retirement trigger must be exactly the chain
    disposition's FAILED set (drift here either over-retires on a
    non-failed terminal or misses a failed one)."""
    from rlvr import rollout_chain
    assert set(store._RETIREMENT_STATUS_MAP) == set(
        rollout_chain._FAILED_CLAIM_STATUSES)
    assert store._RETIREMENT_STATUS_MAP["REFUTED"] == store.OUTCOME_REFUTED
    assert (store._RETIREMENT_STATUS_MAP["NEGATIVE"]
            == store.OUTCOME_FAILED)
    assert store._RETIREMENT_STATUS_MAP["DEAD"] == store.OUTCOME_FAILED
