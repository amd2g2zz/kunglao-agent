#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_rc6_f4a_route_skill_arms.py — rc6 F4a learnable orchestration.

K20 (O1) route-component arms:
  - route components (context_recipe, verification_mode, tool-chain
    recipe) are SAMPLED at chain-decision time from per-family
    posteriors, not hardcoded;
  - the posteriors move ONLY on settled credit rows (signed / A1);
  - the sampled tuple rides the dispatch envelope (v2 fields +
    propensities), the chain plan and the worker brief;
  - deterministic seed -> stable draw; distinct seeds/families -> varied
    tuples;
  - the 4-dim arm key's context_recipe dim no longer carries the
    tool-chain recipe id (namespace collision fixed).

K21 (O2) skill operations as learnable arms:
  - a skill use row is NOT verified at use time (pending);
  - the settled claim's outcome/credit attributes the outcome at
    settlement time (verified on positive settled outcome; failed /
    refuted uses feed the existing demotion);
  - skill operations (use_skill:<name> / refine_skill:<name> /
    author_skill / none) are sampled chain options whose per-skill
    Beta posterior is driven by settled outcomes;
  - the sampled skill arm is planned into the rollout and surfaces in
    the envelope + worker brief; failure reuse demotes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import decide_face  # noqa: E402
import dispatch_context  # noqa: E402
import settle_round_credit  # noqa: E402
import skill_cue_gate  # noqa: E402
from _dispatch_fixture import mint_one  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import recipe_arms  # noqa: E402
from rlvr import route_arms  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import scalar  # noqa: E402
from rlvr import skill_arms  # noqa: E402
from rlvr import skill_exemption  # noqa: E402
from rlvr import skill_store as store  # noqa: E402

FAM = "static-decompile"
SKILL = "probe-skill"
DID = "a1b2c3d4e5f6"


def _ws(tmp_path: Path, name: str = "ws") -> Path:
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    return ws


def _decision_ws(tmp_path: Path, name: str = "wsd") -> Path:
    """A workspace whose chain-decision faces are live (candidate
    support from intake + one dispatchable claim), mirroring the
    event-loop decision fixture."""
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "task_spec.yaml").write_text(
        "family: native-signature\nlane: binary\n"
        "verification_method: replay-evidence\n"
        "constraints:\n  dynamic_re: allowed\n"
        "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
        "    candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "PROVEN"},
            {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        ]}), encoding="utf-8")
    from rlvr import priors
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    return ws


def _envelope_meta(**over) -> dict:
    meta = {"version": 2, "method_family": FAM, "claim": "C-1",
            "tier": 1, "action_type": "dispatch",
            "context_recipe": "facts_snapshot",
            "verification_mode": "none", "control": "continue"}
    meta.update(over)
    return meta


def _dispatch(ws: Path, *, claim: str = "C-1", did: str = DID,
              meta: dict | None = None, tier: int = 1) -> dict:
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta=meta if meta is not None else _envelope_meta(),
        claim=claim, dispatch_id=did, tier=tier)
    assert out.get("appended") is True, out
    return out


# ============================================================ O1 (K20)

def test_o1_sampling_produces_non_constant_route_tuples(tmp_path):
    ws = _ws(tmp_path)
    tuples = set()
    seen = []
    for seed in range(24):
        route = route_arms.sample_route(ws, FAM, seed=seed)
        assert route["context_recipe"] in route_arms.CONTEXT_RECIPE_ARMS
        assert route["verification_mode"] in route_arms.VERIFICATION_ARMS
        assert 0.0 < route["context_recipe_propensity"] <= 1.0
        assert 0.0 < route["verification_propensity"] <= 1.0
        assert route["recipe_id"] in recipe_arms.arm_ids_for(FAM)
        assert 0.0 < route["recipe_propensity"] <= 1.0
        tuples.add((route["context_recipe"], route["verification_mode"],
                    route["recipe_id"]))
        seen.append(route)
    assert len(tuples) > 1, "route tuples must vary across draws"
    assert all(r["schema"] == route_arms.SCHEMA for r in seen)


def test_o1_route_arms_vocabulary_matches_the_envelope_schema():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_hooks_lib_f4a", ROOT / "hooks" / "lib_kunglao.py")
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    assert tuple(route_arms.CONTEXT_RECIPE_ARMS) == tuple(lib.CONTEXT_RECIPES)
    assert set(route_arms.VERIFICATION_ARMS) <= set(lib.VERIFICATION_MODES)


def test_o1_deterministic_seed_gives_stable_route_draw(tmp_path):
    ws = _ws(tmp_path)
    first = route_arms.sample_route(ws, FAM, claim="C-1", seed=17)
    second = route_arms.sample_route(ws, FAM, claim="C-1", seed=17)
    assert first == second
    assert any(route_arms.sample_route(ws, FAM, claim="C-1", seed=s)
               != first for s in range(8))


def test_o1_seed_none_advances_the_continuous_decision_stream(tmp_path):
    """A seed-less route/skill draw advances the persisted continuous
    decision stream (two same-round decisions never replay); an explicit
    seed pins the draw and leaves the stream counter untouched."""
    from rlvr import dts_stream, skill_arms
    ws = _ws(tmp_path)
    before = dts_stream.DecisionStream(ws).load()["decisions"]
    route_arms.sample_route(ws, FAM)
    mid = dts_stream.DecisionStream(ws).load()["decisions"]
    assert mid == before + 1
    skill_arms.sample_skill_arm(ws)
    assert dts_stream.DecisionStream(ws).load()["decisions"] == mid + 1
    assert (route_arms.sample_route(ws, FAM, seed=17)
            == route_arms.sample_route(ws, FAM, seed=17))
    assert (skill_arms.sample_skill_arm(ws, seed=17)
            == skill_arms.sample_skill_arm(ws, seed=17))
    assert dts_stream.DecisionStream(ws).load()["decisions"] == mid + 1


def test_o1_route_posteriors_move_only_on_settled_credit(tmp_path):
    ws = _ws(tmp_path)
    before_v = route_arms.arm_weights(ws, FAM, "verification_mode")
    before_c = route_arms.arm_weights(ws, FAM, "context_recipe")

    # a dispatch row carries the arms but NO credit: the posterior stays put
    _dispatch(ws, meta=_envelope_meta(verification_mode="replay_probe",
                                      context_recipe="facts_snapshot"))
    mid_v = route_arms.arm_weights(ws, FAM, "verification_mode")
    mid_c = route_arms.arm_weights(ws, FAM, "context_recipe")
    assert mid_v == before_v
    assert mid_c == before_c
    assert route_arms.route_fold(ws) == {}

    # the settled credit of the dispatched row moves the posterior
    banked = qc.observe_settlement(ws, DID, 1.0)
    assert banked.get("matched") and banked.get("appended"), banked
    after_v = route_arms.arm_weights(ws, FAM, "verification_mode")
    after_c = route_arms.arm_weights(ws, FAM, "context_recipe")
    assert after_v["replay_probe"] > before_v["replay_probe"]
    assert after_c["facts_snapshot"] > before_c["facts_snapshot"]
    # the uncredited sibling arms did not move
    assert after_v["none"] == before_v["none"]
    assert after_c["minimal"] == before_c["minimal"]


def test_o1_a1_credit_also_moves_the_route_posterior(tmp_path):
    ws = _ws(tmp_path)
    _dispatch(ws, meta=_envelope_meta(verification_mode="replay_probe",
                                      context_recipe="minimal"))
    before = route_arms.arm_weights(ws, FAM, "verification_mode")
    reward = qc.observe_reward(
        ws, DID, {"completion": 1.0, "milestone_progress": 0.0,
                  "cost_term": 0.0, "r": 0.8}, rubric_version=1)
    assert reward.get("appended"), reward
    after = route_arms.arm_weights(ws, FAM, "verification_mode")
    assert after["replay_probe"] > before["replay_probe"]
    assert after["none"] == before["none"]


def test_o1_settlement_and_a1_fold_once_per_dispatch(tmp_path):
    """One settlement episode produces both a settlement row and an A1
    reward row for the same dispatch; the route posterior folds the
    episode ONCE (settlement preferred, A1 the fallback)."""
    ws = _ws(tmp_path)
    _dispatch(ws, meta=_envelope_meta(verification_mode="replay_probe"))
    assert qc.observe_settlement(ws, DID, 1.0)["appended"]
    after_settle = route_arms.arm_weights(ws, FAM, "verification_mode")
    # production shape: the settlement row carries the real dispatch id,
    # the A1 leg keys on the CLAIM id (both name claim C-1)
    assert qc.observe_reward(
        ws, "C-1", {"completion": 1.0, "milestone_progress": 0.0,
                    "cost_term": 0.0, "r": 0.9}, rubric_version=1)["appended"]
    fold = route_arms.route_fold(ws)
    cell = fold[FAM]["verification_mode"]["replay_probe"]
    assert cell["rows"] == 1
    assert cell["success"] == pytest.approx(1.0)
    assert route_arms.arm_weights(ws, FAM, "verification_mode") \
        == after_settle


def test_o1_recipe_draw_is_agent_aware_matches_allow_tail(tmp_path):
    """The decision-time tool-recipe draw is agent-aware with the same
    identity the ALLOW tail reconciles (kunglao-worker by default):
    its propensity matches the tail's receipt and no spurious
    deviation is recorded when folds carry agent-split rows."""
    from rlvr import recipe_arms
    ws = _ws(tmp_path)
    arms = recipe_arms.arm_ids_for(FAM)
    by_other, by_worker = arms[0], arms[1]
    for i in range(4):
        qc.append_observation(
            ws, "sig000000000", FAM, 1.0, source="settlement",
            claim=f"A-{i}", dispatch_id=f"a{i:012d}", agent="other-agent",
            recipe_id=by_other, recipe_propensity=1.0,
            recipe_source="declared")
        qc.append_observation(
            ws, "sig000000000", FAM, 1.0, source="settlement",
            claim=f"B-{i}", dispatch_id=f"b{i:012d}",
            agent="kunglao-worker", recipe_id=by_worker,
            recipe_propensity=1.0, recipe_source="declared")
    agentless = recipe_arms.arm_weights(ws, FAM)
    aware = recipe_arms.arm_weights(ws, FAM, agent="kunglao-worker")
    assert agentless != aware

    route = route_arms.sample_route(ws, FAM, seed=7)
    assert route["agent"] == route_arms.WORKER_AGENT == "kunglao-worker"
    rid = route["recipe_id"]
    assert rid in aware
    expected = round(aware[rid] / sum(aware.values()), 6)
    assert route["recipe_propensity"] == expected
    assert expected != round(agentless[rid] / sum(agentless.values()), 6)

    envelope = {
        "version": 2, "method_family": FAM, "action_type": "dispatch",
        "context_recipe": route["context_recipe"],
        "verification_mode": route["verification_mode"],
        "recipe_id": rid, "agent": route["agent"], "tier": 1,
        "control": "continue",
    }
    view = recipe_arms.record_dispatch_recipe(
        ws, family=FAM, envelope_meta=envelope, agent=route["agent"])
    assert view["source"] == "sampled"
    assert view["deviates"] is False
    assert view["sampled_recipe"] == rid
    assert view["propensity"] == route["recipe_propensity"]


def test_o1_macro_stagnation_is_an_escalation_prior_not_a_rule(tmp_path):
    """The old deterministic escalation becomes a prior: a stagnant macro
    reward biases the verification draw toward replay_probe while the
    posterior can still overcome it."""
    ws = _ws(tmp_path)
    hot = route_arms.sample_route(ws, FAM, claim="C-1", seed=3)
    weights = hot["verification_mode_weights"]
    # no reward: the base prior still has replay_probe positive (samplable)
    assert weights["replay_probe"] > 0.0
    # a settled negative macro reward boosts the replay_probe prior
    _dispatch(ws, meta=_envelope_meta(verification_mode="none"))
    qc.observe_reward(
        ws, DID, {"completion": 0.0, "milestone_progress": 0.0,
                  "cost_term": 0.0, "r": -0.2}, rubric_version=1)
    stale = route_arms.sample_route(ws, FAM, claim="C-1", seed=3)
    assert stale["verification_mode_weights"]["replay_probe"] > \
        weights["replay_probe"] * 0.99
    # escalation is a prior, never a permanent override: the sampled
    # draw stays a draw over both legal arms, and settled failures on
    # replay_probe let the posterior overturn the escalated prior
    assert stale["verification_mode"] in route_arms.VERIFICATION_ARMS
    ws2 = _ws(tmp_path, "ws2")
    for i in range(12):
        qc.append_observation(
            ws2, "sig000000000", FAM, 0.0, source="settlement",
            claim=f"W-{i}", dispatch_id=f"w{i:012d}",
            arm_key_col=qc.arm_key(FAM, "facts_snapshot",
                                   "replay_probe", 1),
            credit_kind=qc.CREDIT_KIND_SIGNED_STEP)
    qc.append_observation(
        ws2, "sig000000000", "otherfam", -0.2, source=qc.A1_SOURCE,
        claim="C-1", dispatch_id="x" * 12,
        arm_key_col=qc.arm_key("otherfam", "facts_snapshot", "none", 1),
        credit_kind=qc.CREDIT_KIND_A1_REWARD)
    overturned = route_arms.sample_route(ws2, FAM, claim="C-1", seed=3)
    assert overturned["verification_mode_weights"]["none"] > \
        overturned["verification_mode_weights"]["replay_probe"]


def test_o1_settlement_keeps_context_recipe_distinct_from_recipe_id(
        tmp_path):
    """The 4-dim arm key's recipe dim is the dispatch context_recipe
    (CONTEXT_RECIPES), never the tool-chain recipe_id (recipe_arms
    namespace)."""
    ws = _ws(tmp_path)
    meta = _envelope_meta(context_recipe="facts_anti_hints",
                          verification_mode="replay_probe", tier=2,
                          recipe_id="custom:manual")
    _dispatch(ws, meta=meta, tier=2)
    row = qc.JSONLQStore(ws).observations()[-1]
    assert row["arm_key"] == f"{FAM}|facts_anti_hints|replay_probe|2"
    assert row["recipe_id"] == "custom:manual"
    assert row["recipe_source"] == "declared"
    assert isinstance(row["context_recipe_propensity"], float)
    assert isinstance(row["verification_propensity"], float)

    assert qc.observe_settlement(ws, DID, 0.8).get("appended")
    settlement = [r for r in qc.JSONLQStore(ws).observations()
                  if r.get("source") == "settlement"][-1]
    assert settlement["arm_key"] == row["arm_key"]
    parts = settlement["arm_key"].split("|")
    assert parts[1] == "facts_anti_hints"
    assert parts[1] != settlement["recipe_id"]
    assert settlement["recipe_id"] == "custom:manual"
    # the route fold reads the separated context/verification dims
    fold = route_arms.route_fold(ws)
    assert fold[FAM]["context_recipe"]["facts_anti_hints"]["rows"] == 1
    assert fold[FAM]["verification_mode"]["replay_probe"]["rows"] == 1


def test_o1_envelope_and_worker_brief_carry_the_sampled_route(tmp_path):
    ws = _decision_ws(tmp_path)
    seed = None
    route = None
    pending = None
    for candidate in range(40):
        rc = decide_face.decide_once(ws, seed=candidate)
        assert rc == decide_face.DECIDE_RC_CHAIN_PLAN, rc
        doc = json.loads(
            (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
            .read_text(encoding="utf-8"))
        r = doc.get("route_arms") or {}
        if r.get("verification_mode") == "replay_probe" or \
                r.get("context_recipe") != "facts_snapshot":
            seed, route, pending = candidate, r, doc
            break
    assert seed is not None, "no seed sampled a non-default route tuple"

    expected = route_arms.sample_route(
        ws, pending["family"], claim="C-002", seed=seed)
    assert expected == route, "sampled route must replay under the seed"

    plan = yaml.safe_load(
        (ws / pending["chain_plan_file"]).read_text(encoding="utf-8"))
    assert plan["route_arms"] == route
    dispatch_action = plan["actions"][0]
    env = dispatch_action["envelope"]
    assert env["context_recipe"] == route["context_recipe"]
    assert env["verification_mode"] == route["verification_mode"]
    assert env["recipe_id"] == route["recipe_id"]
    assert env["agent"] == route["agent"] == "kunglao-worker"
    assert env["context_recipe_propensity"] == \
        route["context_recipe_propensity"]
    assert env["verification_propensity"] == \
        route["verification_propensity"]
    assert env["recipe_propensity"] == route["recipe_propensity"]
    assert dispatch_action["action"] == "orchestration.dispatch"
    assert dispatch_action["param_class"] == route["context_recipe"]
    assert dispatch_action["action_level"] == "orchestration"

    # the pending record's signal binding carries the route into the
    # worker brief (F3b K11 dispatch_context path)
    binding = pending["prompt_binding"]
    fields = binding["prompt_fields"]
    assert fields["context_recipe"] == route["context_recipe"]
    assert fields["verification_mode"] == route["verification_mode"]
    assert fields["recipe_id"] == route["recipe_id"]
    assert fields["verification_propensity"] == \
        route["verification_propensity"]
    block = dispatch_context.worker_brief_inject(
        ws, "C-002", family=pending["family"])
    assert block, "the bound decision must render a worker brief"
    start = block.index("```json") + len("```json")
    end = block.index("```", start)
    injected = json.loads(block[start:end])
    assert injected["signal_binding"]["prompt_fields"]["context_recipe"] \
        == route["context_recipe"]
    assert injected["signal_binding"]["prompt_fields"]["verification_mode"] \
        == route["verification_mode"]


# ============================================================ O2 (K21)

def _active_skill(ws: Path, name: str = SKILL) -> Path:
    d = ws / ".claude" / "skills" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        "---\n"
        f"name: {name}\n"
        "description: probe skill\n"
        "cue:\n"
        '  check: "true"\n'
        "  timeout: 5\n"
        "---\n\n# probe skill\n", encoding="utf-8")
    return d


def _skill_payload(ws: Path, skill: str = SKILL) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Skill",
            "cwd": str(ws), "session_id": "sess-f4a",
            "tool_input": {"skill": skill}}


def _positive_artifact(claim: str) -> dict:
    return {"id": f"F-{claim}", "creator": claim, "status": "PROVEN",
            "verify_status": "passes", "cited_by_deliverable": True,
            "verified_deliverable_use": True, "answers_question": False,
            "oracle_backed_refutation": False}


def _settle_positive(ws: Path, claim: str) -> None:
    res = scalar.settle_round_credit(
        ws, [{"dispatch_id": claim, "round": 1}],
        [_positive_artifact(claim)], [])
    assert res["settled"] == 1, res


def test_o2_use_row_is_pending_not_verified_at_use_time(tmp_path):
    ws = _ws(tmp_path)
    _active_skill(ws)
    assert rollout_chain.write_pending(
        ws, decision_id="cd-1", claim="C-1",
        family="static_decompile")["written"]
    rc, err, _ctx = skill_cue_gate.evaluate(_skill_payload(ws))
    assert rc == 0, (rc, err)
    rows = store.list_outcomes(ws, SKILL)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["verdict"] == store.OUTCOME_PENDING
    assert row["verdict"] != store.OUTCOME_VERIFIED
    assert row["claim"] == "C-1"
    assert row["workspace"] == str(ws.resolve())
    # an un-attributed use is not admission evidence
    assert store.verified_outcomes(ws, SKILL) == []


def test_o2_settlement_attributes_the_earned_outcome(tmp_path):
    ws = _ws(tmp_path)
    _skill_md = ("---\n" f"name: {SKILL}\n"
                 "description: probe skill\n"
                 "cue:\n  check: \"true\"\n  timeout: 5\n"
                 "---\n\n# probe skill\n")
    assert store.create_candidate(ws, SKILL, _skill_md)["created"]
    assert store.record_outcome(
        ws, SKILL, claim="C-1", verdict=store.OUTCOME_PENDING)["recorded"]
    _settle_positive(ws, "C-1")
    # settled credit alone is not enough: the outcome is attributed at
    # settlement time, never stamped at use time
    assert store.verified_outcomes(ws, SKILL) == []
    res = store.attribute_claim_outcomes(ws, "C-1", "PROVEN")
    assert res and res[0].get("recorded"), res
    rows = store.list_outcomes(ws, SKILL)
    attributed = [r for r in rows if r.get("attributed")]
    assert len(attributed) == 1, rows
    assert attributed[0]["verdict"] == store.OUTCOME_VERIFIED
    assert attributed[0]["claim"] == "C-1"
    verified = store.verified_outcomes(ws, SKILL)
    assert [v["claim"] for v in verified] == ["C-1"]
    # idempotent: a second attribution pass appends nothing
    assert store.attribute_claim_outcomes(ws, "C-1", "PROVEN") == []
    assert len([r for r in store.list_outcomes(ws, SKILL)
                if r.get("attributed")]) == 1


def test_o2_positive_settlement_pass_attributes_pending_use(
        tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    _active_skill(ws)
    assert rollout_chain.write_pending(
        ws, decision_id="cd-1", claim="C-1",
        family="static_decompile")["written"]
    rc, err, _ctx = skill_cue_gate.evaluate(_skill_payload(ws))
    assert rc == 0, (rc, err)
    mint_one(ws, {"id": "C-1", "status": "PROVEN",
                  "answers_question": None})
    monkeypatch.setattr(
        scalar, "fact_artifacts",
        lambda ws, cited_ids=None: [_positive_artifact("C-1")])
    out = settle_round_credit.run(ws)
    assert out.get("settled") == 1, out
    rows = store.list_outcomes(ws, SKILL)
    assert any(r.get("verdict") == store.OUTCOME_VERIFIED
               and r.get("attributed") for r in rows), rows
    assert [v["claim"] for v in store.verified_outcomes(ws, SKILL)] == ["C-1"]


def test_o2_failed_reuse_demotes_and_records_the_failed_outcome(tmp_path):
    ws = _ws(tmp_path)
    _skill_md = ("---\n" f"name: {SKILL}\n"
                 "description: probe skill\n"
                 "cue:\n  check: \"true\"\n  timeout: 5\n"
                 "---\n\n# probe skill\n")
    assert store.create_candidate(ws, SKILL, _skill_md)["created"]
    # make the skill ACTIVE through the evidence-gated promotion path
    for claim in ("C-1", "C-2"):
        _settle_positive(ws, claim)
        assert store.record_outcome(
            ws, SKILL, claim=claim,
            verdict=store.OUTCOME_VERIFIED)["recorded"]
    assert store.promote(ws, SKILL)["promoted"] is True

    assert rollout_chain.write_pending(
        ws, decision_id="cd-9", claim="C-9",
        family="static_decompile")["written"]
    rc, err, _ctx = skill_cue_gate.evaluate(_skill_payload(ws))
    assert rc == 0, (rc, err)
    mint_one(ws, {"id": "C-9", "status": "REFUTED",
                  "answers_question": None})
    settle_round_credit.run(ws)

    assert store.list_active(ws) == []
    staged = ws / ".claude" / "skill-staging" / SKILL / "SKILL.md"
    assert staged.is_file()
    rows = store.list_outcomes(ws, SKILL)
    assert any(r.get("claim") == "C-9"
               and r.get("verdict") == store.OUTCOME_REFUTED
               and r.get("attributed") for r in rows), rows
    tombs = store.tombstones(ws)
    assert tombs and tombs[-1]["claim"] == "C-9"
    assert tombs[-1]["verdict"] == store.OUTCOME_REFUTED


def test_o2_skill_arms_are_learnable_candidates_with_posteriors(
        tmp_path):
    ws = _ws(tmp_path)
    _active_skill(ws)
    weights = skill_arms.arm_weights(ws)
    assert "use_skill:" + SKILL in weights
    assert "refine_skill:" + SKILL in weights
    assert "author_skill" in weights
    assert "none" in weights
    assert all(w > 0.0 for w in weights.values())

    use_arm = "use_skill:" + SKILL
    seed = next(s for s in range(64)
                if skill_arms.sample_skill_arm(ws, seed=s)["arm"]
                == use_arm)
    draw = skill_arms.sample_skill_arm(ws, seed=seed)
    assert draw["arm"] == use_arm
    assert 0.0 < draw["propensity"] <= 1.0
    assert draw == skill_arms.sample_skill_arm(ws, seed=seed), \
        "deterministic seed -> stable draw"

    # a settled attributed success lifts the per-skill posterior...
    assert store.record_outcome(
        ws, SKILL, claim="C-1", verdict=store.OUTCOME_VERIFIED,
        attributed=True)["recorded"]
    lifted = skill_arms.arm_weights(ws)
    assert lifted[use_arm] > weights[use_arm]

    # ...while a settled attributed failure depresses it
    assert store.record_outcome(
        ws, SKILL, claim="C-2", verdict=store.OUTCOME_FAILED,
        attributed=True)["recorded"]
    dropped = skill_arms.arm_weights(ws)
    assert dropped[use_arm] < lifted[use_arm]


def test_o2_skill_posterior_ignores_unattributed_barrier_foreign(
        tmp_path):
    """Only THIS workspace's attributed settled outcomes move the
    posterior: an un-attributed legacy verified row, a foreign-workspace
    row and a demotion barrier row (which carries a verdict but is not
    an outcome row) are all ignored."""
    ws = _ws(tmp_path)
    _active_skill(ws)
    use_arm = "use_skill:" + SKILL
    base = skill_arms.arm_weights(ws)[use_arm]

    # legacy un-attributed verified row on an unsettled claim
    assert store.record_outcome(
        ws, SKILL, claim="C-1", verdict=store.OUTCOME_VERIFIED)["recorded"]
    assert skill_arms.arm_weights(ws)[use_arm] == base
    assert store.outcome_counts(ws, SKILL) == (0.0, 0.0)

    # attributed row recorded for a different workspace
    other = _ws(tmp_path, "other")
    assert store.record_outcome(
        ws, SKILL, claim="C-2", outcome_ws=other,
        verdict=store.OUTCOME_VERIFIED, attributed=True)["recorded"]
    assert skill_arms.arm_weights(ws)[use_arm] == base
    assert store.outcome_counts(ws, SKILL) == (0.0, 0.0)

    # one attributed failure + the demotion barrier it triggers count once
    assert store.record_outcome(
        ws, SKILL, claim="C-3", verdict=store.OUTCOME_REFUTED,
        attributed=True)["recorded"]
    _settle_positive(ws, "C-3")
    assert store.demote(ws, SKILL, claim="C-3",
                        verdict=store.OUTCOME_REFUTED)["demoted"]
    assert store.outcome_counts(ws, SKILL) == (0.0, 1.0)
    assert any(r.get("schema") == store.SCHEMA_DEMOTION
               for r in store.list_outcomes(ws, SKILL))


def test_o2_unsettled_failure_does_not_attribute(tmp_path):
    """A failure status without a settled claim writes no attributed
    outcome (the use stays pending so a later real settlement can still
    attribute it)."""
    ws = _ws(tmp_path)
    _active_skill(ws)
    assert store.record_outcome(
        ws, SKILL, claim="C-9", verdict=store.OUTCOME_PENDING)["recorded"]
    assert store.attribute_claim_outcomes(ws, "C-9", "REFUTED") == []
    assert not [r for r in store.list_outcomes(ws, SKILL)
                if r.get("attributed")]


def test_o2_settled_failed_claim_attributes_and_demotes(tmp_path):
    """The failure path requires a settled claim too: once settled, the
    pending use earns the refuted outcome and the demotion fires."""
    ws = _ws(tmp_path)
    assert store.create_candidate(
        ws, SKILL, "---\n" f"name: {SKILL}\n"
        "description: probe skill\n"
        "cue:\n  check: \"true\"\n  timeout: 5\n"
        "---\n\n# probe skill\n")["created"]
    assert store.record_outcome(
        ws, SKILL, claim="C-9", verdict=store.OUTCOME_PENDING)["recorded"]
    assert store.record_outcome(
        ws, SKILL, claim="C-1", verdict=store.OUTCOME_VERIFIED,
        attributed=True)["recorded"]
    assert store.record_outcome(
        ws, SKILL, claim="C-2", verdict=store.OUTCOME_VERIFIED,
        attributed=True)["recorded"]
    _settle_positive(ws, "C-1")
    _settle_positive(ws, "C-2")
    assert store.promote(ws, SKILL)["promoted"] is True
    scalar.settle_round_credit(
        ws, [{"dispatch_id": "C-9", "round": 1}], [], [])
    res = store.attribute_claim_outcomes(ws, "C-9", "REFUTED")
    assert res and res[0].get("recorded")
    demoted = store.demote_failed_uses(ws, "C-9", "REFUTED")
    assert demoted and demoted[0]["demoted"]
    assert store.outcome_counts(ws, SKILL) == (2.0, 1.0)


def test_o2_product_skill_is_not_a_candidate_arm(tmp_path):
    """The deployed product package root is exempted by the SAME
    structure-keyed predicate the cue gate uses; it never appears as a
    learnable skill-arm candidate (while a same-named plain dir still
    does)."""
    ws = _ws(tmp_path)
    root = ws / ".claude" / "skills" / "kunglao-agent"
    (root / "skills").mkdir(parents=True)
    (root / "SKILL.md").write_text("# product router\n", encoding="utf-8")
    (root / "skills" / "subcommands.yaml").write_text(
        "subcommands: []\n", encoding="utf-8")
    assert skill_exemption.is_exempt_skill(ws, "kunglao-agent") is True
    weights = skill_arms.arm_weights(ws)
    assert set(weights) == {"none", "author_skill"}
    assert not [k for k in weights if "kunglao-agent" in k]

    # structure-keyed, not name-only: a same-named dir without the
    # package subtree is not exempt and stays a learnable candidate
    ws2 = _ws(tmp_path, "ws2")
    _active_skill(ws2, "kunglao-agent")
    assert skill_exemption.is_exempt_skill(ws2, "kunglao-agent") is False
    assert "use_skill:kunglao-agent" in skill_arms.arm_weights(ws2)


def test_o2_decision_samples_and_records_skill_arm_into_plan_and_brief(
        tmp_path):
    ws = _decision_ws(tmp_path)
    _active_skill(ws)
    use_arm = "use_skill:" + SKILL
    seed = next(s for s in range(128)
                if skill_arms.sample_skill_arm(ws, seed=s)["arm"]
                == use_arm)
    rc = decide_face.decide_once(ws, seed=seed)
    assert rc == decide_face.DECIDE_RC_CHAIN_PLAN, rc
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-002.json")
        .read_text(encoding="utf-8"))
    arm = pending["skill_arm"]
    assert arm["arm"] == use_arm
    assert 0.0 < arm["propensity"] <= 1.0
    plan = yaml.safe_load(
        (ws / pending["chain_plan_file"]).read_text(encoding="utf-8"))
    assert plan["skill_arm"]["arm"] == use_arm
    assert plan["actions"][0]["envelope"]["skill_arm"] == use_arm
    assert plan["actions"][0]["action"] == "orchestration.dispatch"
    assert plan["actions"][0]["method_combo"] == [plan["family"]]
    fields = pending["prompt_binding"]["prompt_fields"]
    assert fields["skill_arm"] == use_arm
    assert fields["skill_arm_propensity"] == arm["propensity"]
    block = dispatch_context.worker_brief_inject(
        ws, "C-002", family=pending["family"])
    assert block and use_arm in block, \
        "the planned skill arm must reach the worker brief"


def test_o2_plan_skill_arm_is_sampled_not_a_static_choice(tmp_path):
    ws = _decision_ws(tmp_path)
    _active_skill(ws)
    arms = {skill_arms.sample_skill_arm(ws, seed=s)["arm"]
            for s in range(64)}
    assert {"none", "author_skill"} <= arms
    assert "use_skill:" + SKILL in arms
