#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workspace skill store: staging, admission, promotion and demotion.

A candidate lives under .claude/skill-staging/<name>/ and is invisible to
the active list; an admitted skill lives under .claude/skills/<name>/.
Promotion needs an executable cue that passes in the promoting workspace
and at least two independent settled chains in the SAME workspace,
deduplicated by claim (learning reads stay within the task; outcomes
recorded in another workspace are not admission evidence). Outcomes are
verified through the settled round_credit ledger via the existing
settled-credit accessor. Demotion moves an active skill back to staging
and appends a tombstone row naming the settled evidence.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import skill_store as store  # noqa: E402

FAMILY = "probe-skill"


# ------------------------------------------------------------------ helpers
def _ws(tmp_path: Path, name: str) -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    return ws


def _skill_md(cue_check: str | None = "true",
              timeout: float | str = 5) -> str:
    lines = ["---", f"name: {FAMILY}", "description: probe skill"]
    if cue_check is not None:
        lines += ["cue:", f"  check: {json.dumps(cue_check)}",
                  f"  timeout: {timeout}"]
    lines += ["---", "", "# probe skill", ""]
    return "\n".join(lines)


def _settle(ws: Path, claim: str, credited: bool = True) -> None:
    """One settled task row through the ledger (the admission accessor's
    settled-credit join reads it)."""
    from rlvr import learning_seal as _seal
    from rlvr import ledger as rl
    res0 = rl.record(ws, kind="task", anchor=claim, signals=[],
                     rollout_id=f"task/{claim}")
    assert res0.get("appended"), res0
    st = {"reward": 1.0 if credited else 0.0, "band": "TRAJECTORY",
          "rule_id": "trajectory/verifier-credit", "tier": "GOLD",
          "tier_reward": 1.0 if credited else 0.0,
          "verifier_credit": 1.0 if credited else 0.0,
          "evidence_refs": [f"evidence/{claim}.bin"],
          "settled_ts": "2026-12-01T00:00:00Z"}
    res = rl.settle(ws, f"task/{claim}", st, sign=_seal.sign_row)
    assert res.get("appended"), res


def _candidate(ws: Path, skill_md: str | None = None,
               cue_check: str | None = "true") -> None:
    res = store.create_candidate(
        ws, FAMILY, skill_md if skill_md is not None else _skill_md(cue_check))
    assert res["created"], res


def _same_workspace_evidence(store_ws: Path,
                             claims=("C-1", "C-2")) -> None:
    for claim in claims:
        _settle(store_ws, claim)
        rec = store.record_outcome(
            store_ws, FAMILY, claim=claim,
            verdict=store.OUTCOME_VERIFIED)
        assert rec["recorded"], rec


def _active_skill(tmp_path: Path) -> Path:
    store_ws = _ws(tmp_path, "store")
    _candidate(store_ws)
    _same_workspace_evidence(store_ws)
    res = store.promote(store_ws, FAMILY)
    assert res["promoted"], res
    return store_ws


# ------------------------------------------------------- candidate staging
def test_candidate_is_not_active_and_not_listed(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    staged = ws / ".claude" / "skill-staging" / FAMILY
    assert (staged / "SKILL.md").is_file()
    assert not (ws / ".claude" / "skills" / FAMILY).exists()
    assert store.list_candidates(ws) == [FAMILY]
    assert store.list_active(ws) == []


# --------------------------------------------------------- promotion gate
def test_promotion_without_cue_is_refused(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws, _skill_md(cue_check=None))
    _same_workspace_evidence(ws)
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"].startswith("cue"), res
    assert (ws / ".claude" / "skill-staging" / FAMILY
            / "SKILL.md").is_file()
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


def test_failing_cue_blocks_promotion(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws, _skill_md(cue_check="false"))
    _same_workspace_evidence(ws)
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"].startswith("cue"), res
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


@pytest.mark.parametrize("skill_md,reason", [
    ("no frontmatter at all\n", "no-frontmatter"),
    ("---\nname: probe-skill\ndescription: probe\n---\n", "cue-missing"),
    (_skill_md(cue_check="true", timeout="soon"), "cue-timeout-invalid"),
])
def test_unevaluable_cue_is_not_a_pass(tmp_path, skill_md, reason):
    ws = _ws(tmp_path, "store")
    _candidate(ws, skill_md)
    res = store.evaluate_cue(ws, FAMILY)
    assert res["ok"] is False, res
    assert res["reason"] == reason, res


def test_promotion_with_one_outcome_fails(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    _settle(ws, "C-1")
    store.record_outcome(ws, FAMILY, claim="C-1",
                             verdict=store.OUTCOME_VERIFIED)
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert res["outcomes"] == 1, res
    assert res["claims"] == ["C-1"], res
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


def test_two_rows_for_one_claim_count_once(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    _settle(ws, "C-1")
    for _ in range(2):
        rec = store.record_outcome(ws, FAMILY, claim="C-1",
                             verdict=store.OUTCOME_VERIFIED)
        assert rec["recorded"], rec
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert res["outcomes"] == 1, res


def test_cross_workspace_evidence_is_not_admission(tmp_path):
    ws = _ws(tmp_path, "store")
    other = _ws(tmp_path, "other")
    _candidate(ws)
    _settle(other, "C-1")
    _settle(other, "C-2")
    for claim in ("C-1", "C-2"):
        rec = store.record_outcome(ws, FAMILY, claim=claim,
                                   outcome_ws=other,
                                   verdict=store.OUTCOME_VERIFIED)
        assert rec["recorded"], rec
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


def test_unsettled_outcome_is_not_evidence(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    _settle(ws, "C-1")
    for claim in ("C-1", "C-2"):
        # C-2 is recorded but not settled: the outcome log is the claim,
        # the settled ledger is the evidence
        rec = store.record_outcome(ws, FAMILY, claim=claim,
                                   verdict=store.OUTCOME_VERIFIED)
        assert rec["recorded"], rec
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    # the outcome log alone is not evidence: the settled ledger decides
    _settle(ws, "C-2")
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is True, res


def test_two_independent_outcomes_promote(tmp_path):
    ws = _active_skill(tmp_path)
    active = ws / ".claude" / "skills" / FAMILY
    assert (active / "SKILL.md").is_file()
    assert not (ws / ".claude" / "skill-staging" / FAMILY).exists()
    assert store.list_active(ws) == [FAMILY]
    assert store.list_candidates(ws) == []


# --------------------------------------------------------------- demotion
def test_demotion_returns_to_staging_and_writes_tombstone(tmp_path):
    ws = _active_skill(tmp_path)
    _settle(ws, "C-9", credited=False)
    res = store.demote(ws, FAMILY, claim="C-9",
                       verdict=store.OUTCOME_REFUTED, reason="probe refuted")
    assert res["demoted"] is True, res
    assert res["tombstone"] is True, res
    assert not (ws / ".claude" / "skills" / FAMILY).exists()
    assert (ws / ".claude" / "skill-staging" / FAMILY
            / "SKILL.md").is_file()
    rows = store.tombstones(ws)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["schema"] == "skill-tombstone/1", row
    assert row["skill"] == FAMILY, row
    assert row["claim"] == "C-9", row
    assert row["verdict"] == store.OUTCOME_REFUTED, row
    assert row["workspace"] == str(ws.resolve()), row
    assert row["credit_ref"] == "task/C-9", row


def test_demotion_refuses_cross_workspace_evidence(tmp_path):
    ws = _active_skill(tmp_path)
    other = _ws(tmp_path, "other")
    _settle(other, "C-9", credited=False)
    res = store.demote(ws, FAMILY, claim="C-9", outcome_ws=other,
                       verdict=store.OUTCOME_REFUTED)
    assert res["demoted"] is False, res
    assert res["reason"] == "out-of-scope-workspace", res
    assert (ws / ".claude" / "skills" / FAMILY / "SKILL.md").is_file()
    assert store.tombstones(ws) == []


def test_demotion_requires_settled_evidence(tmp_path):
    ws = _active_skill(tmp_path)
    res = store.demote(ws, FAMILY, claim="C-unsettled",
                       verdict=store.OUTCOME_FAILED)
    assert res["demoted"] is False, res
    assert res["reason"] == "unsettled-outcome", res
    assert (ws / ".claude" / "skills" / FAMILY / "SKILL.md").is_file()
    assert store.tombstones(ws) == []


# ----------------------------------------------------------- input bounds
@pytest.mark.parametrize("bad", ["", "..", "a/b", "../escape", ".hidden",
                                 "-lead"])
def test_invalid_names_refused_loudly(tmp_path, bad):
    ws = _ws(tmp_path, "store")
    with pytest.raises(ValueError):
        store.create_candidate(ws, bad, _skill_md())


def test_no_rank_top_k_or_capacity_path(tmp_path):
    suspects = [name for name in dir(store)
                if re.search(r"top_?k|rank|capacity|quota|evict|cull|budget",
                             name, re.IGNORECASE)]
    assert suspects == [], suspects
    ws = _ws(tmp_path, "store")
    _settle(ws, "C-1")
    _settle(ws, "C-2")
    for skill in ("skill-a", "skill-b", "skill-c"):
        assert store.create_candidate(ws, skill, _skill_md())["created"]
        for i in range(2):
            assert store.record_outcome(
                ws, skill, claim=f"C-{i + 1}",
                verdict=store.OUTCOME_VERIFIED)["recorded"]
        res = store.promote(ws, skill)
        assert res["promoted"] is True, (skill, res)
    assert store.list_active(ws) == ["skill-a", "skill-b", "skill-c"]
