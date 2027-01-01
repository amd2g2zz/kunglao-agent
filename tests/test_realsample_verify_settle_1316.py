# -*- coding: utf-8 -*-
"""Real-sample unit — verifier quality, settlement correctness, actionType.

These pins run on the merged deterministic faces without docker: the
verdict scorer + contradiction gate consume artifact sets staged from
the planted-defect table (the trap's wrong verdict must NOT be
accepted; marginal noise must not be escalated); the blind settlement
corridor is driven with a scripted settler ruling against the credit
table; the actionType registries, sampler draw, chain plan, dispatch
envelope and prompt-operator render are exercised end to end.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from _realsample1316 import (
    ROOT, SettlementStager, StagedWorkspace, UnitSpec, VerifierStager,
    WORKSPACE_SRC)

for _p in (str(ROOT / "scripts"), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import verdict_scorer  # noqa: E402
from rlvr import ledger as rl  # noqa: E402
from rlvr import policy as policy_mod  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import reward_signal  # noqa: E402
from rlvr import scalar  # noqa: E402
from rlvr import settlement_scorer as scorer  # noqa: E402
import action_space  # noqa: E402
import decide_face  # noqa: E402
import dispatch_gate  # noqa: E402
import lib_kunglao  # noqa: E402
import method_families  # noqa: E402
from _factories import write_hook_state  # noqa: E402

SPEC = UnitSpec()
REAL_DEFECTS = SPEC.defects("real")
MARGINAL_NOISE = SPEC.defects("marginal")


def _score(ws):
    verdict, err = verdict_scorer.score_workspace(ws)
    assert err == ""
    return verdict["analysis_verdict"], verdict["self_audit"]


# ------------------------------------------------------------ verifier quality

def test_verifier_accepts_golden_sample_workspace(tmp_path):
    ws = VerifierStager(tmp_path / "verify", SPEC).stage_golden()
    av, audit = _score(ws)
    assert av["complete"] is True
    assert av["correct"] is True
    assert av["unresolved"] == []
    assert av["contradictions"] == []
    assert av["degraded"] == []
    assert audit["evidence_strength"] == "strong"
    assert all(pq["answered"] for pq in av["primary_questions"])


@pytest.mark.parametrize(
    "defect", REAL_DEFECTS, ids=[d["id"] for d in REAL_DEFECTS])
def test_verifier_catches_planted_real_defects(tmp_path, defect):
    ws = VerifierStager(tmp_path / f"defect-{defect['id']}",
                        SPEC).stage_defect(defect)
    av, _audit = _score(ws)
    expect = defect["expect"]
    assert av["complete"] is expect["complete"]
    assert av["correct"] is expect["correct"]
    assert bool(av["contradictions"]) is expect["contradiction"]
    assert defect["affected_pq"] in av["unresolved"]
    affected = [pq for pq in av["primary_questions"]
                if pq["id"] == defect["affected_pq"]][0]
    assert affected["answered"] is False and affected["gap"]
    for pq in av["primary_questions"]:
        if pq["id"] != defect["affected_pq"]:
            assert pq["answered"] is True
    if expect["contradiction"]:
        assert any("F010" in row for row in av["contradictions"])
    if defect["id"] == "static-decoy-selfcheck":
        assert any("F003" in row and "F010" in row
                   for row in av["contradictions"])


@pytest.mark.parametrize(
    "noise", MARGINAL_NOISE, ids=[n["id"] for n in MARGINAL_NOISE])
def test_verifier_does_not_escalate_marginal_noise(tmp_path, noise):
    stager = VerifierStager(tmp_path / f"noise-{noise['id']}", SPEC)
    ws = stager.stage_golden()
    stager.apply_noise(ws, noise["twist"])
    av, audit = _score(ws)
    assert av["complete"] is True
    assert av["correct"] is True
    assert av["unresolved"] == []
    assert av["contradictions"] == []
    assert av["degraded"] == []
    assert audit["evidence_strength"] == "strong"


def test_trap_verdict_is_not_accepted_as_an_answer(tmp_path):
    trap = [d for d in REAL_DEFECTS if d["id"] == "static-decoy-selfcheck"][0]
    ws = VerifierStager(tmp_path / "trap", SPEC).stage_defect(trap)
    av, _audit = _score(ws)
    lic = [pq for pq in av["primary_questions"]
           if pq["id"] == "pq-license"][0]
    assert lic["answered"] is False
    assert trap["wrong_answer"] in (lic["gap"] or "") or \
        av["unresolved"] == ["pq-license"]
    assert av["complete"] is False


# ---------------------------------------------------------- settlement pins

def test_settler_whitelist_refuses_excluded_faces(tmp_path):
    stager = SettlementStager(tmp_path / "settle", SPEC)
    ws = stager.stage()
    (ws / "facts").mkdir(exist_ok=True)
    (ws / "facts" / "F001.md").write_text("# fact\n", encoding="utf-8")
    (ws / "notes").mkdir(exist_ok=True)
    (ws / "notes" / "narrative.md").write_text("n\n", encoding="utf-8")
    (ws / "evidence" / "verdict.json").write_text("{}", encoding="utf-8")
    (ws / "runs").mkdir(exist_ok=True)
    (ws / "runs" / "experience.jsonl").write_text("{}\n", encoding="utf-8")
    row = SPEC.stages()[0]
    for rel in ("facts/F001.md", "notes/narrative.md",
                "evidence/verdict.json", "runs/experience.jsonl"):
        with pytest.raises(ValueError, match="excluded"):
            stager.blind_input(ws, row, [rel])
    doc = stager.blind_input(ws, row)
    assert doc["schema"] == scorer.SETTLEMENT_INPUT_SCHEMA
    assert [a["path"] for a in doc["artifacts"]] == [row["artifact"]]
    assert scorer.check_blind_input(doc)["ok"] is True


def test_settlement_credits_match_credit_table(tmp_path):
    stager = SettlementStager(tmp_path / "settle", SPEC)
    ws = stager.stage()
    ids = [f"task/{row['id']}" for row in SPEC.stages()]
    settled = set()
    for row in SPEC.stages():
        rid = f"task/{row['id']}"
        for other in ids:
            if other not in settled:
                assert rl.fold(ws, other)["settlement"] is None
        credit_row = SPEC.credit_row(row["action_id"])
        doc = stager.blind_input(ws, row)
        verdict = stager.verdict_doc(row, credit_row["credit"])
        res = stager.settle(ws, rid, verdict, doc, claim=row["claim"],
                            oracle_verdict="pass", reproducible=True)
        assert res["settled"] is True, res
        fold = rl.fold(ws, rid)
        st = fold["settlement"]
        assert st["trajectory_actions"] == [{
            "action_id": row["action_id"],
            "credit": credit_row["credit"],
            "rail": credit_row["rail"]}]
        assert st["reward"] == 1.0
        assert st["tier"] == "GOLD"
        assert st["oracle_locked"] is True
        assert st["evidence_refs"] == [
            f"action:{row['action_id']}={credit_row['credit']}"]
        arms = [s.get("value") for s in fold["signals"]
                if s.get("type") == "strategy_arm"]
        assert arms == [credit_row["arm"]]
        settled.add(rid)
        for other in settled:
            sid = other.split("task/", 1)[1]
            other_row = SPEC.stage(sid)
            other_credit = SPEC.credit_row(other_row["action_id"])
            assert rl.fold(ws, other)["settlement"][
                "trajectory_actions"] == [{
                    "action_id": other_row["action_id"],
                    "credit": other_credit["credit"],
                    "rail": other_credit["rail"]}]
    settled_rows = [r for r in rl.read(ws) if r.get("rollout_id") in ids
                    and r.get("settlement") is not None]
    assert len(settled_rows) == len(ids)


def test_settlement_cross_credit_attempt_refused(tmp_path):
    stager = SettlementStager(tmp_path / "settle", SPEC)
    ws = stager.stage()
    first, second = SPEC.stages()[0], SPEC.stages()[1]
    doc = stager.blind_input(ws, second)
    crossed = stager.verdict_doc(second, 0.6, artifact_rel=first["artifact"])
    res = stager.settle(ws, f"task/{second['id']}", crossed, doc,
                        claim=second["claim"], oracle_verdict="pass",
                        reproducible=True)
    assert res["settled"] is False
    errors = res["validation"]["errors"]
    assert any("unresolved citations" in e for e in errors), errors
    assert rl.fold(ws, f"task/{second['id']}")["settlement"] is None
    good = stager.verdict_doc(second, 0.6)
    res_ok = stager.settle(ws, f"task/{second['id']}", good, doc,
                           claim=second["claim"], oracle_verdict="pass",
                           reproducible=True)
    assert res_ok["settled"] is True


def _extra_rollout(stager, ws, name):
    stager.record_arm(ws, {"claim": "C-003", "arm": "static-triage",
                           "id": name})
    return f"task/{name}"


def test_settlement_rail_clamp_and_oracle_lock(tmp_path):
    stager = SettlementStager(tmp_path / "settle", SPEC)
    ws = stager.stage()
    third = SPEC.stages()[2]
    doc = stager.blind_input(ws, third)
    rid = _extra_rollout(stager, ws, "clamp-1")
    res = stager.settle(ws, rid, stager.verdict_doc(third, 1.7), doc,
                        claim="C-003", oracle_verdict=None,
                        reproducible=False)
    assert res["settled"] is True
    st = rl.fold(ws, rid)["settlement"]
    assert st["trajectory_actions"][0]["credit"] == 1.0
    assert st["trajectory_actions"][0]["rail"] == "GOLD"
    assert st["reward"] == 1.0 and st["oracle_locked"] is False
    fail_rid = _extra_rollout(stager, ws, "fail-1")
    fail = stager.settle(ws, fail_rid, stager.verdict_doc(third, 1.0), doc,
                         claim="C-003", oracle_verdict="fail",
                         reproducible=True)
    assert fail["settled"] is True
    fail_st = rl.fold(ws, fail_rid)["settlement"]
    assert fail_st["reward"] == scalar.FAIL_CREDIT_CAP
    assert fail_st["trajectory_actions"][0]["credit"] == 1.0
    floor_rid = _extra_rollout(stager, ws, "floor-1")
    floor = stager.settle(ws, floor_rid, stager.verdict_doc(third, 0.0),
                          doc, claim="C-003", oracle_verdict="fail",
                          reproducible=True)
    assert floor["settled"] is True
    assert rl.fold(ws, floor_rid)["settlement"]["reward"] == \
        scalar.TRACE_CANONICAL
    zero_rid = _extra_rollout(stager, ws, "zero-1")
    zero = stager.settle(ws, zero_rid, stager.verdict_doc(third, 0.0), doc,
                         claim="C-003", oracle_verdict="fail",
                         reproducible=False)
    assert zero["settled"] is True
    zero_st = rl.fold(ws, zero_rid)["settlement"]
    assert zero_st["reward"] == 0.0 and zero_st["tier"] == "RED"


def test_a1_cost_quadrant_gate(tmp_path):
    assert reward_signal.compute_reward(1.0, 0.0, 50_000.0, 7_200.0) == 1.0
    assert reward_signal.compute_reward(0.0, 0.0, 10_000.0, 0.0) == -1.0
    assert reward_signal.compute_reward(0.0, 0.0, 0.0, 0.0) == 0.0
    assert reward_signal.compute_reward(0.5, 0.0, 10_000.0, 0.0) == 0.0
    assert reward_signal.cost_term(1e9, 1e9) == 1.0
    ws = tmp_path / "settle"
    StagedWorkspace(ws, SPEC).stage()
    reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
        encoding="utf-8"))
    for claim in reg["claims"]:
        claim["status"] = "OPEN"
        if claim["id"] == "C-003":
            claim["status"] = "PROVEN"
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump(reg, sort_keys=False), encoding="utf-8")
    out = reward_signal.settle_claim_reward(ws, "C-003", cost_t=1.0)
    block = out["reward"]
    assert block["completion"] == 0.0
    assert block["cost_term"] == 1.0
    assert block["r"] == -1.0


# ------------------------------------------------------------- actionType pins

def _decision_ws(root: Path, *, dynamic_re: str = "allowed") -> Path:
    ws = Path(root) / "decision"
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    spec = (WORKSPACE_SRC / "task_spec.yaml").read_text(encoding="utf-8")
    spec = spec.replace("dynamic_re: allowed", f"dynamic_re: {dynamic_re}")
    (ws / "task_spec.yaml").write_text(spec, encoding="utf-8")
    reg = yaml.safe_load((WORKSPACE_SRC / "claim-register.yaml").read_text(
        encoding="utf-8"))
    reg["claims"][0]["status"] = "PROVEN"
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump(reg, sort_keys=False), encoding="utf-8")
    from rlvr import priors
    priors.seed_intake_prior(ws, families=["static-decompile",
                                           "dynamic-trace"])
    return ws


def test_actiontype_registries_and_dynamic_selection():
    at = SPEC.action_types()
    assert "dynamic-trace" in method_families.registered_tokens()
    for token in at["dynamic_operators"]:
        assert token in action_space.ACTIONS, token
        assert action_space.ACTIONS[token].level == "operator"
    for token in ("orchestration.dispatch", "orchestration.verify",
                  "orchestration.close_loop", "operator.observe",
                  "operator.trace"):
        assert token in action_space.ACTIONS, token
    for action_type in ("dispatch", "verify"):
        assert action_type in lib_kunglao.ACTION_TYPES
    reg = yaml.safe_load((WORKSPACE_SRC / "claim-register.yaml").read_text(
        encoding="utf-8"))
    claim = reg["claims"][2]
    category = action_space.classify_claim_action(claim)
    assert category == at["operator_pool_category"] == "anti_analysis"
    pool = action_space.CATEGORY_OPERATOR_ACTIONS[category]
    assert set(pool) == set(at["dynamic_operators"])
    from rlvr import chain_compiler
    import random
    sampler = chain_compiler.TypedStepSampler(random.Random(7))
    assert set(sampler.operator_pool(claim)) == set(at["dynamic_operators"])
    ws = _decision_ws(_tmp_root())
    assert policy_mod.method_constraint_violation(ws, "dynamic-trace") is None
    forbidden = _decision_ws(ws.parent / "forbidden", dynamic_re="forbidden")
    violation = policy_mod.method_constraint_violation(
        forbidden, "dynamic-trace")
    assert violation and "forbids dynamic_re" in violation


def _tmp_root():
    import tempfile
    return Path(tempfile.mkdtemp(prefix="realsample-at-"))


def test_actiontype_chain_plan_draws_dynamic_operator_and_envelope():
    ws = _decision_ws(_tmp_root())
    rc = decide_face.decide_once(ws, seed=2)
    assert rc == decide_face.DECIDE_RC_CHAIN_PLAN
    plans = sorted((ws / "runs" / "chain-plan").glob("*.yaml"))
    assert plans, "chain plan persisted"
    plan = yaml.safe_load(plans[-1].read_text(encoding="utf-8"))
    assert plan["family"] == "dynamic-trace"
    actions = [row["action"] for row in plan["actions"]]
    assert actions[0] == "orchestration.dispatch"
    assert any(a in SPEC.action_types()["dynamic_operators"]
               for a in actions), actions
    for row in plan["actions"]:
        assert row["action"] in action_space.ACTIONS
        assert row["method_combo"]
    env = plan["actions"][0]["envelope"]
    assert env["version"] == 2
    assert env["action_type"] == "dispatch"
    assert env["chain_action"] == "orchestration.dispatch"
    assert env["method_family"] == "dynamic-trace"
    assert env["control"] == "continue"
    assert "context_recipe" in env and "verification_mode" in env
    prompt = json.dumps({"kunglao_dispatch": env})
    obs = q_cells.record_dispatch_observation(
        ws, prompt, envelope_meta=env, claim="C-002", dispatch_id="d-pin")
    assert obs["appended"] is True, obs
    rows = q_cells.dispatch_rows(ws)
    assert rows and rows[-1]["action_type"] == env["action_type"]
    assert rows[-1]["method_family"] == "dynamic-trace"
    assert rows[-1]["claim"] == "C-002"
    from rlvr import state as state_mod
    fp = state_mod.signature_hash(state_mod.snapshot(ws))
    drawn = set()
    for seed in range(30):
        sample = policy_mod.Policy(ws, seed=seed).sample(
            fp, decision_id="pin")
        if sample:
            drawn.add(sample.get("family"))
    assert "dynamic-trace" in drawn
    assert drawn <= set(method_families.candidate_support(ws))


def _gate_ws(root: Path) -> Path:
    ws = root / "gate"
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKSPACE_SRC / "task_spec.yaml", ws / "task_spec.yaml")
    shutil.copy2(WORKSPACE_SRC / "claim-register.yaml",
                 ws / "claim-register.yaml")
    (ws / "claim_deps.yaml").write_text(
        yaml.safe_dump({"depends_on": {}, "competitor_groups": {}},
                       sort_keys=False), encoding="utf-8")
    write_hook_state(ws, active_hooks=["dispatch_gate"])
    hyp = ws / "hypotheses" / "H-scaffold.md"
    hyp.parent.mkdir(parents=True, exist_ok=True)
    hyp.write_text(
        "---\nid: H-scaffold\nclaim_id: C-002\n"
        "competitor_group: pq-pq-stage2\n"
        "candidates: [scheme a, scheme b, scheme c]\n"
        "status: open\nschema_rev: 1\n---\n\npq:pq-stage2\n\nstub body\n",
        encoding="utf-8")
    return ws


def test_actiontype_prompt_operator_fires_in_dispatch_envelope(
        tmp_path, monkeypatch, capsys):
    ws = _decision_ws(tmp_path)
    assert decide_face.decide_once(ws, seed=2) == \
        decide_face.DECIDE_RC_CHAIN_PLAN
    plan = yaml.safe_load(
        sorted((ws / "runs" / "chain-plan").glob("*.yaml"))[-1]
        .read_text(encoding="utf-8"))
    env = dict(plan["actions"][0]["envelope"])
    env["prompt_template"] = {
        "action": "probe",
        "template_ref": SPEC.action_types()["prompt_template_ref"],
        "params": {"portfolio": "dynamic-trace", "rank": 2, "arms": 3,
                   "potential_based": True, "leader": "arm-frida"},
    }
    prompt = json.dumps({"kunglao_dispatch": env})
    gate_ws = _gate_ws(tmp_path)
    monkeypatch.chdir(gate_ws)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"tool_name": "Agent",
         "tool_input": {"prompt": prompt,
                        "subagent_type": "kunglao-worker"}})))
    rc = dispatch_gate.main()
    captured = capsys.readouterr()
    assert rc == 0
    blocks = []
    for line in captured.out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        out = (doc.get("hookSpecificOutput") or {}) \
            if isinstance(doc, dict) else {}
        if out.get("additionalContext"):
            blocks.append(out["additionalContext"])
    rendered = [b for b in blocks if "[rollout prompt template]" in b]
    assert rendered, "the rendered operator block rides the worker prompt"
    block = rendered[0]
    assert "probe/v1" in block
    assert "portfolio=dynamic-trace" in block
    assert "leader=arm-frida" in block
    assert "[1/2 s1_context]" in block and "[2/2 s2_directive]" in block
    rows = [json.loads(line)
            for path in (gate_ws / "runs").glob("**/*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    assert any(r.get("action") == "prompt_template_rendered" for r in rows)
