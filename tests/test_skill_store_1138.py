#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Workspace skill store: staging, admission, promotion and demotion.

A candidate lives under .claude/skill-staging/<name>/ and is invisible to
the active list; an admitted skill lives under .claude/skills/<name>/.
Promotion needs an executable cue that passes in the promoting workspace
and at least two independent verified outcomes deduplicated by workspace;
outcomes are verified through the settled round_credit ledger via the
existing settled-credit accessor. Demotion moves an active skill back to
staging and appends a tombstone row naming the settled evidence.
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

from rlvr import scalar  # noqa: E402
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
    """Write one settled round_credit row through the production
    settlement face (the ledger the admission accessor reads)."""
    artifact = {"id": f"F-{claim}", "creator": claim, "status": "PROVEN",
                "verify_status": "passes", "cited_by_deliverable": True,
                "verified_deliverable_use": True, "answers_question": False,
                "oracle_backed_refutation": False}
    res = scalar.settle_round_credit(
        ws, [{"dispatch_id": claim, "round": 1}],
        [artifact] if credited else [], [])
    assert res["settled"] == 1, res


def _candidate(ws: Path, skill_md: str | None = None,
               cue_check: str | None = "true") -> None:
    res = store.create_candidate(
        ws, FAMILY, skill_md if skill_md is not None else _skill_md(cue_check))
    assert res["created"], res


def _two_workspace_evidence(store_ws: Path, tmp_path: Path) -> list[Path]:
    out = []
    for claim, name in (("C-1", "ws-b"), ("C-2", "ws-c")):
        ows = _ws(tmp_path, name)
        _settle(ows, claim)
        rec = store.record_outcome(store_ws, FAMILY, claim=claim,
                                   outcome_ws=ows)
        assert rec["recorded"], rec
        out.append(ows)
    return out


def _active_skill(tmp_path: Path) -> Path:
    store_ws = _ws(tmp_path, "store")
    _candidate(store_ws)
    _two_workspace_evidence(store_ws, tmp_path)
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
    _two_workspace_evidence(ws, tmp_path)
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"].startswith("cue"), res
    assert (ws / ".claude" / "skill-staging" / FAMILY
            / "SKILL.md").is_file()
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


def test_failing_cue_blocks_promotion(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws, _skill_md(cue_check="false"))
    _two_workspace_evidence(ws, tmp_path)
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
    ows = _ws(tmp_path, "ws-b")
    _settle(ows, "C-1")
    store.record_outcome(ws, FAMILY, claim="C-1", outcome_ws=ows)
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert not (ws / ".claude" / "skills" / FAMILY).exists()


def test_two_outcomes_from_one_workspace_count_once(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    ows = _ws(tmp_path, "ws-b")
    _settle(ows, "C-1")
    _settle(ows, "C-2")
    for claim in ("C-1", "C-2"):
        rec = store.record_outcome(ws, FAMILY, claim=claim, outcome_ws=ows)
        assert rec["recorded"], rec
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert res["outcomes"] == 2, res
    assert res["workspaces"] == [str(ows.resolve())], res


def test_unsettled_outcome_is_not_evidence(tmp_path):
    ws = _ws(tmp_path, "store")
    _candidate(ws)
    ows_b = _ws(tmp_path, "ws-b")
    ows_c = _ws(tmp_path, "ws-c")
    _settle(ows_b, "C-1")
    for claim, ows in (("C-1", ows_b), ("C-2", ows_c)):
        # C-2 is recorded but not settled: the outcome log is the claim,
        # the settled ledger is the evidence
        rec = store.record_outcome(ws, FAMILY, claim=claim, outcome_ws=ows)
        assert rec["recorded"], rec
    res = store.promote(ws, FAMILY)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    # the outcome log alone is not evidence: the settled ledger decides
    _settle(ows_c, "C-2")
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
    ows = _ws(tmp_path, "ws-fail")
    _settle(ows, "C-9", credited=False)
    res = store.demote(ws, FAMILY, claim="C-9", outcome_ws=ows,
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
    assert row["workspace"] == str(ows.resolve()), row
    assert row["credit_ref"] == "round_credit/C-9", row


def test_demotion_requires_settled_evidence(tmp_path):
    ws = _active_skill(tmp_path)
    ows = _ws(tmp_path, "ws-fail")
    res = store.demote(ws, FAMILY, claim="C-unsettled", outcome_ws=ows,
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
    evidence = []
    for claim, name in (("C-1", "ws-b"), ("C-2", "ws-c")):
        ows = _ws(tmp_path, name)
        _settle(ows, claim)
        evidence.append(ows)
    for skill in ("skill-a", "skill-b", "skill-c"):
        assert store.create_candidate(ws, skill, _skill_md())["created"]
        for i, ows in enumerate(evidence):
            assert store.record_outcome(ws, skill, claim=f"C-{i + 1}",
                                        outcome_ws=ows)["recorded"]
        res = store.promote(ws, skill)
        assert res["promoted"] is True, (skill, res)
    assert store.list_active(ws) == ["skill-a", "skill-b", "skill-c"]
