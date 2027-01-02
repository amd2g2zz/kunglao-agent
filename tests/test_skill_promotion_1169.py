# -*- coding: utf-8 -*-
"""Skill promotion and demotion wiring.

Promotion is evidence-gated and workspace-scoped: the candidate's cue
passes and at least two independent settled chains in the SAME workspace
support it (learning reads stay inside the task; cross-workspace rows
are not admission evidence). Sensitive candidates are held for owner
approval. The settle pass runs the executor; a failed/refuted settled
use demotes the active skill with a tombstone and resets its evidence.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
TESTS = REPO / "tests"
for _p in (str(SCRIPTS), str(TESTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import skill_cue_gate  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import skill_store as store  # noqa: E402

SKILL = "probe-skill"


def _ws(tmp_path: Path, name: str = "ws") -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "notes").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": []}), encoding="utf-8")
    return ws


def _skill_md(extra: list[str] | None = None) -> str:
    lines = ["---", f"name: {SKILL}", "description: probe skill",
             "cue:", '  check: "true"', "  timeout: 5"]
    if extra:
        lines += extra
    lines += ["---", "", "# probe skill", ""]
    return "\n".join(lines)


def _candidate(ws: Path, extra: list[str] | None = None) -> None:
    res = store.create_candidate(ws, SKILL, _skill_md(extra))
    assert res["created"], res


def _settle_positive(ws: Path, claim: str) -> None:
    """One settled task row (the admission accessor's settled-credit
    join reads it) + the store's own disposition sweep."""
    from rlvr import ledger as rl
    from rlvr import learning_seal as _seal
    from rlvr import skill_store
    rl.record(ws, kind="task", anchor=claim, signals=[],
              rollout_id=f"task/{claim}")
    res = rl.settle(ws, f"task/{claim}", {
        "reward": 1.0, "band": "TRAJECTORY",
        "rule_id": "trajectory/verifier-credit", "tier": "GOLD",
        "tier_reward": 1.0, "verifier_credit": 1.0,
        "evidence_refs": [f"evidence/{claim}.bin"],
        "settled_ts": "2026-12-01T00:00:00Z"}, sign=_seal.sign_row)
    assert res.get("appended") or res.get("duplicate"), res
    skill_store.settle_claim_skills(ws, claim, "PROVEN")


def _sweep(ws: Path, claim: str) -> list[dict]:
    """The settled-use attribution + the promotion sweep (the store's
    own faces; the settle pass that hosted them retired)."""
    from rlvr import skill_store
    _settle_positive(ws, claim)
    return skill_store.promote_staged(ws)


def _settle_negative(ws: Path, claim: str) -> None:
    """The failed settlement: the settled chain reference + the sweep."""
    from rlvr import ledger as rl
    from rlvr import learning_seal as _seal
    from rlvr import skill_store
    rl.record(ws, kind="task", anchor=claim, signals=[],
              rollout_id=f"task/{claim}")
    rl.settle(ws, f"task/{claim}", {
        "reward": 0.0, "band": "TRAJECTORY",
        "rule_id": "trajectory/verifier-credit", "tier": "RED",
        "tier_reward": 0.0, "verifier_credit": 0.0,
        "evidence_refs": [f"evidence/{claim}.bin"],
        "settled_ts": "2026-12-01T00:00:00Z"}, sign=_seal.sign_row)
    skill_store.settle_claim_skills(ws, claim, "FAILED")
    skill_store.promote_staged(ws)


def _record(ws: Path, claim: str, outcome_ws: Path | None = None) -> None:
    res = store.record_outcome(ws, SKILL, claim=claim,
                               outcome_ws=outcome_ws,
                               verdict=store.OUTCOME_VERIFIED)
    assert res["recorded"], res


def _evidence(ws: Path, claims: tuple[str, ...] = ("C-1", "C-2")) -> None:
    for claim in claims:
        _settle_positive(ws, claim)
        _record(ws, claim)


# ------------------------------------------------------------ promotion
def test_two_same_workspace_settled_outcomes_promote(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    _evidence(ws)
    res = store.promote(ws, SKILL)
    assert res["promoted"] is True, res
    assert res["claims"] == ["C-1", "C-2"], res
    assert (ws / ".claude" / "skills" / SKILL / "SKILL.md").is_file()
    assert store.list_candidates(ws) == []


def test_one_outcome_is_not_enough(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    _evidence(ws, ("C-1",))
    res = store.promote(ws, SKILL)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert res["outcomes"] == 1, res
    assert not (ws / ".claude" / "skills" / SKILL).exists()


def test_two_rows_for_one_claim_count_once(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    _settle_positive(ws, "C-1")
    _record(ws, "C-1")
    _record(ws, "C-1")
    res = store.promote(ws, SKILL)
    assert res["promoted"] is False, res
    assert res["outcomes"] == 1, res


def test_cross_workspace_evidence_is_not_admission(tmp_path):
    ws = _ws(tmp_path, "store")
    other = _ws(tmp_path, "other")
    _candidate(ws)
    for claim in ("C-1", "C-2"):
        _settle_positive(other, claim)
        _record(ws, claim, outcome_ws=other)
    res = store.promote(ws, SKILL)
    assert res["promoted"] is False, res
    assert res["reason"] == "insufficient-evidence", res
    assert not (ws / ".claude" / "skills" / SKILL).exists()


def test_unsettled_use_is_not_evidence(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    _settle_positive(ws, "C-1")
    _record(ws, "C-1")
    _record(ws, "C-2")  # no settled ledger row for C-2
    res = store.promote(ws, SKILL)
    assert res["promoted"] is False, res
    assert res["outcomes"] == 1, res


def test_settle_pass_promotes_the_eligible_candidate(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    _evidence(ws)
    out = []
    for claim in ("C-1", "C-2"):
        out.extend(_sweep(ws, claim))
    promoted = [r for r in out if r.get("promoted")]
    assert [r["skill"] for r in promoted] == [SKILL], out
    assert store.list_active(ws) == [SKILL]


# ------------------------------------------------------------ sensitivity
def test_sensitive_candidate_is_held_for_owner_approval(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws, extra=["sensitive: true"])
    _evidence(ws)
    out = _sweep(ws, "C-1")
    held = [r for r in out
            if r.get("skill") == SKILL]
    assert held and held[0]["reason"] == "owner-approval-required", out
    assert (ws / ".claude" / "skill-staging" / SKILL / "SKILL.md").is_file()
    assert store.list_active(ws) == []


def test_a_declared_privileged_category_is_held(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws, extra=["sensitive: [credential]"])
    _evidence(ws)
    res = store.promote(ws, SKILL)
    assert res["promoted"] is False, res
    assert res["reason"] == "owner-approval-required", res
    assert res["categories"] == ["credential"], res


def test_recorded_owner_approval_unlocks_the_sensitive_candidate(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws, extra=[
        "sensitive: [credential]",
        "owner_approval: owner-approved for the probe skill"])
    _evidence(ws)
    res = store.promote(ws, SKILL)
    assert res["promoted"] is True, res


# ------------------------------------------------------------ demotion
def _active_skill(ws: Path) -> None:
    _candidate(ws)
    _evidence(ws)
    assert store.promote(ws, SKILL)["promoted"]


def _use_via_gate(ws: Path, claim: str) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": claim, "status": "OPEN"}]}),
        encoding="utf-8")
    res = rollout_chain.write_pending(
        ws, decision_id=f"cd-{claim}", claim=claim, family="static_recovery")
    assert res["written"], res
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Skill",
               "cwd": str(ws), "session_id": "sess-9",
               "tool_input": {"skill": SKILL}}
    rc, err, _ctx = skill_cue_gate.evaluate(payload)
    assert rc == 0, (rc, err)
    assert any(row["claim"] == claim
               for row in store.list_outcomes(ws, SKILL)), \
        "the admitted use must leave a usage row"


def _settle_refuted(ws: Path, claim: str) -> dict:
    """The refuted settlement: the settled chain reference (the
    disposition reads it) + the store's own sweeps."""
    from rlvr import ledger as rl
    from rlvr import learning_seal as _seal
    from rlvr import skill_store
    rl.record(ws, kind="task", anchor=claim, signals=[],
              rollout_id=f"task/{claim}")
    rl.settle(ws, f"task/{claim}", {
        "reward": 0.0, "band": "TRAJECTORY",
        "rule_id": "trajectory/verifier-credit", "tier": "RED",
        "tier_reward": 0.0, "verifier_credit": 0.0,
        "evidence_refs": [f"evidence/{claim}.bin"],
        "settled_ts": "2026-12-01T00:00:00Z"}, sign=_seal.sign_row)
    skill_store.settle_claim_skills(ws, claim, "REFUTED")
    return skill_store.promote_staged(ws)


def test_a_refuted_settled_use_demotes_with_a_tombstone(tmp_path):
    ws = _ws(tmp_path)
    _active_skill(ws)
    _use_via_gate(ws, "C-9")

    out = _settle_refuted(ws, "C-9")

    assert store.list_active(ws) == [], "the used skill must leave the active set"
    assert (ws / ".claude" / "skill-staging" / SKILL
            / "SKILL.md").is_file()
    rows = store.tombstones(ws)
    assert len(rows) == 1, rows
    assert rows[0]["skill"] == SKILL, rows[0]
    assert rows[0]["claim"] == "C-9", rows[0]
    assert rows[0]["verdict"] == store.OUTCOME_REFUTED, rows[0]
    assert rows[0]["workspace"] == str(ws.resolve()), rows[0]
    # the same pass must not re-admit the just-demoted candidate on its
    # pre-demotion evidence
    assert store.list_active(ws) == [], out


def test_promotion_after_demotion_needs_fresh_evidence(tmp_path):
    ws = _ws(tmp_path)
    _active_skill(ws)
    _settle_negative(ws, "C-3")
    res = store.demote(ws, SKILL, claim="C-3",
                       verdict=store.OUTCOME_FAILED, reason="probe failed")
    assert res["demoted"] is True, res
    assert store.list_candidates(ws) == [SKILL]

    promotions = store.promote_staged(ws)
    assert promotions == [] or all(not p.get("promoted")
                                   for p in promotions), promotions
    assert store.list_active(ws) == []

    # fresh evidence recorded after the tombstone re-earns admission
    _settle_positive(ws, "C-4")
    _record(ws, "C-4")
    _settle_positive(ws, "C-5")
    _record(ws, "C-5")
    later = store.promote_staged(ws)
    assert any(p.get("promoted") for p in later), later
    assert store.list_active(ws) == [SKILL]


def test_promotion_does_not_exist_without_evidence(tmp_path):
    ws = _ws(tmp_path)
    _candidate(ws)
    assert store.promote_staged(ws) == []
    assert store.list_active(ws) == []


def test_promotion_has_no_rank_top_k_or_capacity(tmp_path):
    ws = _ws(tmp_path)
    _settle_positive(ws, "C-1")
    _settle_positive(ws, "C-2")
    for name in ("skill-a", "skill-b", "skill-c"):
        assert store.create_candidate(
            ws, name, _skill_md().replace(SKILL, name))["created"]
        for claim in ("C-1", "C-2"):
            rec = store.record_outcome(
                ws, name, claim=claim, verdict=store.OUTCOME_VERIFIED)
            assert rec["recorded"], rec
    promotions = store.promote_staged(ws)
    assert all(p["promoted"] for p in promotions), promotions
    assert store.list_active(ws) == ["skill-a", "skill-b", "skill-c"]
