# -*- coding: utf-8 -*-
"""Sanctioned skill-usage recording on the PreToolUse cue gate.

The cue gate is the one production face that sees every Skill
invocation: after it admits a workspace skill it records exactly one
``skill-outcome/1`` row through the store's sanctioned writer. The claim
is resolved from the workspace's live chain decision or dispatch
context; the gate's own verdict is never changed by a recording fault.

Covered here:

  * one row per admitted invocation (skill, claim, workspace, session);
  * dispatch linkage when the launch stash names the running dispatch;
  * a denied invocation records nothing and still denies;
  * out-of-scope names (built-in / plugin / staged candidate) record
    nothing;
  * no live chain context records nothing and still allows;
  * an ambiguous context (two live claims) records nothing;
  * no production path writes a usage row outside the sanctioned writer.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
for _p in (str(REPO), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import skill_cue_gate  # noqa: E402
from rlvr import launch_stash  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import skill_store as store  # noqa: E402

SKILL = "probe-skill"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / ".claude" / "skills").mkdir(parents=True)
    (ws / "runs").mkdir()
    return ws


def _skill_md(cue_check: str | None = "true") -> str:
    lines = ["---", f"name: {SKILL}", "description: probe skill"]
    if cue_check is not None:
        lines += ["cue:", f"  check: {json.dumps(cue_check)}",
                  "  timeout: 5"]
    lines += ["---", "", "# probe skill", ""]
    return "\n".join(lines)


def _place(ws: Path, name: str = SKILL,
           cue_check: str | None = "true") -> Path:
    d = ws / ".claude" / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(_skill_md(cue_check), encoding="utf-8")
    return d


def _payload(ws: Path, skill: str = SKILL, **over) -> dict:
    p = {"hook_event_name": "PreToolUse", "tool_name": "Skill",
         "cwd": str(ws), "session_id": "sess-1",
         "tool_input": {"skill": skill}}
    p.update(over)
    return p


def _pending(ws: Path, claim: str, decision_id: str = "cd-1") -> None:
    res = rollout_chain.write_pending(
        ws, decision_id=decision_id, claim=claim,
        family="static_recovery")
    assert res["written"], res


# ------------------------------------------------------- one row per use
def test_admitted_use_records_one_row(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    _pending(ws, "C-1")

    rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
    assert rc == 0, (rc, err)

    rows = store.list_outcomes(ws, SKILL)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["schema"] == store.SCHEMA_OUTCOME, row
    assert row["skill"] == SKILL, row
    assert row["claim"] == "C-1", row
    assert row["workspace"] == str(ws.resolve()), row
    assert row["session_id"] == "sess-1", row
    assert row["verdict"] == store.OUTCOME_VERIFIED, row


def test_each_admitted_invocation_records_its_own_row(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    _pending(ws, "C-1")

    for _ in range(2):
        rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
        assert rc == 0, (rc, err)
    assert len(store.list_outcomes(ws, SKILL)) == 2


def test_usage_row_links_the_running_dispatch(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    launch_stash.record_launch(
        ws, "C-7", "dispatch", action_type="dispatch",
        dispatch_id="dispatch-777")

    rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
    assert rc == 0, (rc, err)
    rows = store.list_outcomes(ws, SKILL)
    assert len(rows) == 1, rows
    assert rows[0]["claim"] == "C-7", rows[0]
    assert rows[0]["dispatch_id"] == "dispatch-777", rows[0]


# ------------------------------------------------------- gating unchanged
def test_denied_invocation_records_nothing_and_still_denies(tmp_path):
    ws = _ws(tmp_path)
    _place(ws, cue_check="exit 7")
    _pending(ws, "C-1")

    rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
    assert rc == 2, (rc, err)
    assert "exit 7" in err, err
    assert store.list_outcomes(ws, SKILL) == []


def test_out_of_scope_skill_records_nothing(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    _pending(ws, "C-1")
    rc, err, _ctx = skill_cue_gate.evaluate(
        _payload(ws, skill="another-plugin:skill"))
    assert rc == 0, (rc, err)
    assert store.list_outcomes(ws, SKILL) == []


def test_no_live_chain_context_allows_without_a_row(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
    assert rc == 0, (rc, err)
    assert store.list_outcomes(ws, SKILL) == []


def test_ambiguous_location_context_records_nothing(tmp_path):
    ws = _ws(tmp_path)
    _place(ws)
    _pending(ws, "C-1", decision_id="cd-1")
    _pending(ws, "C-2", decision_id="cd-2")

    rc, err, _ctx = skill_cue_gate.evaluate(_payload(ws))
    assert rc == 0, (rc, err)
    assert store.list_outcomes(ws, SKILL) == []


# ------------------------------------------- the single sanctioned writer
def _production_sources() -> list[Path]:
    return sorted([p for p in (SCRIPTS).rglob("*.py") if p.is_file()]
                  + [p for p in (REPO / "hooks").glob("*.py")
                     if p.is_file()])


def test_no_production_path_records_outside_the_sanctioned_writer():
    sanctioned = {("scripts", "rlvr", "skill_store.py"),
                  ("scripts", "rlvr", "skill_usage.py")}
    offenders = []
    for path in _production_sources():
        if tuple(path.relative_to(REPO).parts) in sanctioned:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if "SCHEMA_OUTCOME" in text:
            offenders.append(str(path.relative_to(REPO)))
        if "record_outcome(" in text and "skill_store" in text:
            offenders.append(str(path.relative_to(REPO)))
    assert offenders == [], offenders


def test_only_the_usage_module_and_the_gate_use_the_use_writer():
    offenders = []
    for path in _production_sources():
        text = path.read_text(encoding="utf-8", errors="replace")
        if "record_use(" not in text:
            continue
        rel = str(path.relative_to(REPO))
        if rel not in ("scripts/rlvr/skill_usage.py",
                       "hooks/skill_cue_gate.py"):
            offenders.append(rel)
    assert offenders == [], offenders


def test_the_gate_calls_the_store_sanctioned_use_writer():
    text = (REPO / "hooks" / "skill_cue_gate.py").read_text(
        encoding="utf-8")
    assert "record_use(" in text
    assert "skill_usage" in text


def test_the_writer_resolves_claim_and_links_dispatch():
    text = (SCRIPTS / "rlvr" / "skill_usage.py").read_text(
        encoding="utf-8")
    assert "def record_use(" in text
    assert "def resolve_use_context(" in text
    assert '"dispatch_id"' in text
    assert "record_outcome(" in text
