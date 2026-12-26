# -*- coding: utf-8 -*-
"""tests/test_typed_chain_r1b.py — rc7 R1b1 typed chain +
single-track envelope + per-step method combos.

Pinned contracts:

  * chain plan steps are drawn from the action_space.ACTIONS vocabulary
    (no hardcoded four-step lifecycle tuple, no natural-language step
    descriptions; orchestration.distill is choosable);
  * the method binding is per step: every step row carries its own
    method_combo (the chain no longer binds one family to every step);
  * the dispatch step's envelope is the SINGLE-TRACK envelope: the
    build_dispatch_context output embedded directly into the chain-plan
    dispatch step (fact_digest / trajectory_index / prior_notes present
    and bounded at the s0a constants 12 / 60 / 4);
  * read_targets (authoritative coordinates) and recall stay
    complementary — declaring read_targets never skips the recall-side
    blocks.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import action_space  # noqa: E402
import decide_face  # noqa: E402
from rlvr import chain_compiler  # noqa: E402
from rlvr import priors  # noqa: E402

_TASK_SPEC = (
    "family: native-signature\nlane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n  dynamic_re: allowed\n"
    "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
    "    candidates: [static-decompile, dynamic-trace]\n"
)


def _decision_ws(tmp_path: Path, *, facts: int = 0) -> Path:
    ws = tmp_path / "wsd"
    (ws / "runs").mkdir(parents=True)
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [
            {"id": "C-001", "status": "PROVEN"},
            {"id": "C-002", "status": "OPEN", "answers_question": "PQ1"},
        ]}), encoding="utf-8")
    priors.seed_intake_prior(ws, families=["static-decompile",
                                           "dynamic-trace"])
    if facts:
        (ws / "facts").mkdir(exist_ok=True)
        for i in range(facts):
            (ws / "facts" / f"F{i + 1:03d}.md").write_text(
                f"---\nid: F{i + 1:03d}\nclaim_id: C-002\n"
                f"status: PROVEN\n---\nbody {i}\n", encoding="utf-8")
    return ws


def _last_plan(ws: Path) -> dict:
    plans = sorted((ws / "runs" / "chain-plan").glob("*.yaml"))
    assert plans, "decide produced no chain plan"
    return yaml.safe_load(plans[-1].read_text(encoding="utf-8"))


def _decide(ws: Path, seed: int = 1) -> dict:
    rc = decide_face.decide_once(ws, seed=seed)
    assert rc == decide_face.DECIDE_RC_CHAIN_PLAN, rc
    return _last_plan(ws)


# ------------------------------------------------- typed actionType chain


class TestTypedChainSteps:
    def test_plan_steps_are_action_vocabulary_members(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = _decide(ws)
        assert plan["actions"]
        for row in plan["actions"]:
            assert row["action"] in action_space.ACTIONS, row
            assert row["action_level"] in ("operator", "orchestration",
                                           "policy", "strategic")
            assert "description" not in row, (
                "natural-language step descriptions are out of the plan")
            assert "expected_value" not in row
        assert plan["actions"][0]["action"] == "orchestration.dispatch"
        assert plan["actions"][-1]["action"] == "orchestration.close_loop"
        assert any(r["action"] == "orchestration.verify"
                   for r in plan["actions"])

    def test_step_sequence_depends_on_the_seed(self, tmp_path):
        acts = set()
        for seed in range(12):
            ws = _decision_ws(tmp_path / f"s{seed}")
            plan = _decide(ws, seed=seed)
            acts.add(tuple(r["action"] for r in plan["actions"]))
            assert [r["seq"] for r in plan["actions"]] == list(
                range(1, len(plan["actions"]) + 1))
            assert plan["actions"][0]["depends_on"] == []
            for i in range(1, len(plan["actions"])):
                assert plan["actions"][i]["depends_on"] == [i]
        assert len(acts) >= 2

    def test_same_seed_fresh_state_replays_the_typed_sequence(self, tmp_path):
        """The decision seed threads into the compile draw: two fresh
        workspaces with the same state and seed compile the same typed
        sequence (seed reproducibility)."""
        a = _decision_ws(tmp_path / "a")
        b = _decision_ws(tmp_path / "b")
        pa = _decide(a, seed=7)
        pb = _decide(b, seed=7)
        assert [r["action"] for r in pa["actions"]] == \
            [r["action"] for r in pb["actions"]]

    def test_distill_is_choosable(self, tmp_path):
        seen = set()
        for seed in range(32):
            ws = _decision_ws(tmp_path / f"d{seed}")
            plan = _decide(ws, seed=seed)
            seen |= {r["action"] for r in plan["actions"]}
        assert "orchestration.distill" in seen, (
            "distill must be selectable by the typed sequence draw")
        assert "orchestration.verify" in seen
        assert all(a in action_space.ACTIONS for a in seen)

    def test_the_hardcoded_lifecycle_tuple_is_gone(self):
        src = (ROOT / "scripts" / "decide_face.py").read_text(
            encoding="utf-8")
        assert "CHAIN_PLAN_STEPS" not in src
        assert "_STEP_DESCRIPTIONS" not in src
        assert "_route_envelope" not in src
        assert "_plan_actions" not in src


# ------------------------------------------- per-step method combos


class TestPerStepMethodCombos:
    def test_every_step_carries_its_own_method_combo(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = _decide(ws)
        assert plan["method_binding"] == "per-step"
        for row in plan["actions"]:
            assert isinstance(row["method_combo"], list)
            assert row["method_combo"], row
            assert all(isinstance(f, str) and f for f in row["method_combo"])
            assert "param_class" in row
        # the dispatch step keeps the decision's sampled family
        assert plan["actions"][0]["method_combo"] == [plan["family"]]

    def test_step_combos_can_differ_from_the_chain_family(self, tmp_path):
        """The chain-level single-family binding is dead: a later step's
        combo is its own draw from the candidate support (the decision
        family is the dispatch step's combo only)."""
        differing = False
        for seed in range(24):
            ws = _decision_ws(tmp_path / f"c{seed}")
            plan = _decide(ws, seed=seed)
            combos = [tuple(r["method_combo"]) for r in plan["actions"]]
            assert combos[0] == (plan["family"],)
            if any(c != combos[0] for c in combos[1:]):
                differing = True
                break
        assert differing, (
            "per-step combos are independent draws; a step's combo must "
            "not be locked to the chain family")

    def test_multi_family_combo_is_never_registered_as_a_family(
            self, tmp_path):
        import method_families
        ws = _decision_ws(tmp_path)
        before = set(method_families.registered_tokens(ws))
        for seed in range(8):
            _decide(ws, seed=seed)
        after = set(method_families.registered_tokens(ws))
        assert before == after, (
            "combos are anonymous until repeated success (skill-merge "
            "axiom) — a compile never registers a name")


# ------------------------------------------- envelope single-track


class TestEnvelopeSingleTrack:
    def test_dispatch_step_embeds_the_build_dispatch_context_trio(
            self, tmp_path):
        ws = _decision_ws(tmp_path, facts=14)
        plan = _decide(ws)
        dispatch = plan["actions"][0]
        env = dispatch["envelope"]
        assert env["version"] == 2
        assert env["action_type"] == "dispatch"
        assert env["control"] == "continue"
        assert env["claim"] == "C-002" == plan["claim"]
        assert env["tier"] == 1
        assert env["agent"] in ("kunglao-worker", "kunglao-redteam")
        assert env["chain_action"] == "orchestration.dispatch"
        # the s0a trio rides the envelope (build_dispatch_context output
        # embedded directly — the single track)
        assert "fact_digest" in env
        assert "trajectory_index" in env
        assert "prior_notes" in env
        assert "fact_snapshot" in env
        assert "priority_context" in env
        assert "signal_binding" in env
        assert len(env["fact_digest"]["digest"]) <= 12
        assert len(env["trajectory_index"]["rows"]) <= 60
        assert len(env["prior_notes"]["notes"]) <= 4
        assert env["fact_digest"]["count"] == 14

    def test_route_fields_ride_the_single_envelope(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = _decide(ws)
        env = plan["actions"][0]["envelope"]
        route = plan["route_arms"]
        assert env["context_recipe"] == route["context_recipe"]
        assert env["verification_mode"] == route["verification_mode"]
        assert env["recipe_id"] == route["recipe_id"]
        assert env["context_recipe_propensity"] == \
            route["context_recipe_propensity"]
        assert env["verification_propensity"] == \
            route["verification_propensity"]

    def test_skill_arm_rides_the_single_envelope(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = _decide(ws)
        arm = plan.get("skill_arm") or {}
        if arm.get("arm") not in (None, "", "none"):
            assert plan["actions"][0]["envelope"]["skill_arm"] == arm["arm"]


class TestReadTargetsRecallComplementarity:
    def test_read_targets_and_recall_blocks_coexist(self, tmp_path):
        ws = _decision_ws(tmp_path, facts=2)
        plan = _decide(ws)
        env = plan["actions"][0]["envelope"]
        # the fact coordinates feed the authoritative read_targets block
        targets = env.get("read_targets")
        assert isinstance(targets, list) and targets, targets
        paths = [str(t.get("path") or "") for t in targets]
        assert all(p.startswith("facts/") for p in paths)
        assert env.get("read_fallback")
        # the recall-side blocks stay (complementary, never skipped)
        assert "prior_notes" in env and "signal_binding" in env
        for forbidden in ("skip_recall", "recall_skipped"):
            assert forbidden not in env
        binding = env["signal_binding"]["prompt_fields"]
        assert any(str(r.get("path") or "").startswith("facts/")
                   for r in binding.get("read_targets") or [])

    def test_no_coordinates_uses_the_opt_out_declaration(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = _decide(ws)
        env = plan["actions"][0]["envelope"]
        assert isinstance(env.get("read_targets"), str)
        assert env["read_targets"].startswith("none (reasoning:")
        assert "prior_notes" in env


# --------------------------------------------- compiler edge branches


class _FixedRng:
    """A deterministic stand-in rng: a fixed length choice + index 0."""

    def __init__(self, length: int) -> None:
        self.length = int(length)

    def choice(self, seq):
        return self.length

    def randrange(self, n):
        return 0


class TestCompilerEdgeBranches:
    def test_operator_pool_follows_the_claim_category(self):
        s = chain_compiler.TypedStepSampler(random.Random(0))
        pool = s.operator_pool({"statement": "持久化 autorun 注册表"})
        assert pool == ["operator.observe", "operator.derive",
                        "orchestration.distill"]
        default = s.operator_pool({})
        assert default == ["operator.observe", "operator.derive",
                           "operator.search", "orchestration.distill"]
        assert all(a in action_space.ACTIONS for a in default)

    def test_sequence_length_arms(self):
        claim = {"statement": "持久化 autorun 注册表"}
        one = chain_compiler.TypedStepSampler(_FixedRng(1)).sequence(claim)
        two = chain_compiler.TypedStepSampler(_FixedRng(2)).sequence(claim)
        assert one == ["orchestration.dispatch", "operator.observe",
                       "orchestration.verify", "orchestration.close_loop"]
        assert two == ["orchestration.dispatch", "operator.observe",
                       "operator.derive", "orchestration.verify",
                       "orchestration.close_loop"]

    def test_param_class_per_action(self, tmp_path):
        ws = _decision_ws(tmp_path)
        cc = chain_compiler.ChainCompiler(ws)
        assert cc._param_class(chain_compiler.DISPATCH_ACTION,
                               None) == "facts_snapshot"
        assert cc._param_class(chain_compiler.DISPATCH_ACTION,
                               {"context_recipe": "rec"}) == "rec"
        assert cc._param_class(chain_compiler.DISTILL_ACTION,
                               None) == "distill-budget"
        assert cc._param_class(chain_compiler.VERIFY_ACTION,
                               None) == "default"
        assert cc._param_class("operator.observe", None) == "default"

    def test_public_plan_and_envelope_carry_no_posterior_numbers(
            self, tmp_path):
        """The axiom: the agent-facing plan and dispatch envelope state
        facts, never internal numeric quantities (no posterior mean,
        chain probability, expected value or alpha/beta numbers)."""
        ws = _decision_ws(tmp_path, facts=2)
        plan = _decide(ws)
        text = yaml.safe_dump(plan, allow_unicode=True, sort_keys=True)
        env_text = json.dumps(plan["actions"][0]["envelope"],
                              ensure_ascii=False, sort_keys=True)
        for token in ("posterior_mean", "chain_probability",
                      "expected_value", "α", "β"):
            assert token not in text, token
            assert token not in env_text, token
        assert isinstance(plan["value_model"]["reference_ranking"], list)
        assert "expected_value" not in plan
        assert "total_expected_value" not in plan

    def test_compile_rng_paths(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = {"decision_id": "dec-x", "claim": "C-002",
                "family": "static-decompile", "signature": "",
                "decision_context": {"schema": "decision-context/1",
                                     "posterior": {},
                                     "negative_knowledge": {},
                                     "dependencies": {},
                                     "evidence": {},
                                     "budget": {"fraction": 1.0}}}
        a = chain_compiler.ChainCompiler(
            ws, rng=random.Random(4)).compile(plan, "p.json")
        b = chain_compiler.ChainCompiler(
            ws, rng=random.Random(4)).compile(plan, "p.json")
        assert [r["action"] for r in a["actions"]] == \
            [r["action"] for r in b["actions"]]
        seeded = chain_compiler.ChainCompiler(ws).compile(
            {**plan, "decision_seed": 9}, "p.json")
        again = chain_compiler.ChainCompiler(ws).compile(
            {**plan, "decision_seed": 9}, "p.json")
        assert [r["action"] for r in seeded["actions"]] == \
            [r["action"] for r in again["actions"]]
        via_selection = chain_compiler.ChainCompiler(ws).compile(
            {**plan, "selection": {"seed": 9}}, "p.json")
        assert [r["action"] for r in via_selection["actions"]] == \
            [r["action"] for r in seeded["actions"]]
        hashed = chain_compiler.ChainCompiler(ws).compile(
            {**plan, "decision_id": "dec-y"}, "p.json")
        assert [r["action"] for r in hashed["actions"]]

    def test_family_support_fallback_and_empty(self, tmp_path):
        bare = tmp_path / "bare"
        (bare / "runs").mkdir(parents=True)
        cc = chain_compiler.ChainCompiler(bare)
        assert cc._family_support("alpha") == ["alpha"]
        assert cc._family_support("") == []

    def test_spec_unknown_action_refuses(self, tmp_path):
        cc = chain_compiler.ChainCompiler(_decision_ws(tmp_path))
        try:
            cc._spec("not.an.action")
        except ValueError as exc:
            assert "not an action_space.ACTIONS vocabulary member" in \
                str(exc)
        else:  # pragma: no cover — the refusal is the contract
            raise AssertionError("unknown action was accepted")

    def test_method_combo_sampler_fallback_and_empty(self):
        empty = chain_compiler.MethodComboSampler(random.Random(1), ())
        assert empty.draw("fam") == ("fam",)
        try:
            empty.draw("")
        except ValueError as exc:
            assert "no family support" in str(exc)
        else:  # pragma: no cover — the refusal is the contract
            raise AssertionError("empty support was accepted")
        full = chain_compiler.MethodComboSampler(
            random.Random(1), ("b", "a"))
        for _ in range(8):
            drawn = full.draw("fam")[0]
            assert drawn in {"a", "b"}

    def test_read_targets_filters_invalid_entries(self, tmp_path):
        ws = tmp_path / "ws"
        (ws / "facts").mkdir(parents=True)
        (ws / "facts" / "F001.md").write_text("line\n", encoding="utf-8")
        (ws / "facts" / "empty.md").write_text("", encoding="utf-8")
        (ws / "outside.md").write_text("x\n", encoding="utf-8")
        (ws / "facts" / "dir").mkdir()
        cc = chain_compiler.ChainCompiler(ws)
        targets, fallback = cc._read_targets({"signal_binding": {
            "prompt_fields": {"read_targets": [
                "not-a-dict", {"path": ""}, {"path": "missing.md"},
                {"path": "facts/empty.md"}, {"path": "facts/dir"},
                {"path": "../escape.md", "kind": "out"},
                {"path": "facts/F001.md", "kind": "fact"},
                {"path": " outside.md "},
            ]}}})
        assert fallback == chain_compiler.READ_FALLBACK
        assert targets == [
            {"path": "facts/F001.md", "lines": [1, 1], "why": "fact"},
            {"path": "outside.md", "lines": [1, 1]},
        ]
        none_t, none_f = cc._read_targets({"signal_binding": {
            "prompt_fields": {"read_targets": ["bad", {"path": ""}]}}})
        assert none_t == chain_compiler.READ_TARGETS_OPT_OUT
        assert none_f == ""

    def test_dispatch_envelope_route_and_skill_arm(self, tmp_path):
        ws = _decision_ws(tmp_path)
        plan = {"claim": "C-002", "family": "static-decompile",
                "decision_context": {"schema": "decision-context/1"}}
        env = chain_compiler.ChainCompiler(ws).dispatch_envelope(
            plan,
            route={"agent": "kunglao-redteam",
                   "context_recipe": "facts_bundle",
                   "verification_mode": "red_team",
                   "recipe_id": "rec-1",
                   "recipe_propensity": 0.25},
            skill_arm={"arm": "use_skill:x", "propensity": 0.4})
        assert env["version"] == 2
        assert env["action_type"] == "dispatch"
        assert env["control"] == "continue"
        assert env["agent"] == "kunglao-redteam"
        assert env["context_recipe"] == "facts_bundle"
        assert env["verification_mode"] == "red_team"
        assert env["recipe_id"] == "rec-1"
        assert env["recipe_propensity"] == 0.25
        assert env["skill_arm"] == "use_skill:x"
        assert env["skill_arm_propensity"] == 0.4
        assert env["method_family"] == "static-decompile"
        assert env["read_targets"] == chain_compiler.READ_TARGETS_OPT_OUT
        assert "read_fallback" not in env
        plain = chain_compiler.ChainCompiler(ws).dispatch_envelope(
            plan, skill_arm={"arm": "none"})
        assert plain["agent"] == chain_compiler.WORKER_AGENT
        assert "skill_arm" not in plain

    def test_compile_doc_route_and_skill_arm_echo(self, tmp_path):
        ws = _decision_ws(tmp_path)
        cc = chain_compiler.ChainCompiler(ws, rng=random.Random(2))
        plan = {"decision_id": "dec-r", "claim": "C-002",
                "family": "static-decompile", "signature": "s",
                "route_arms": {"context_recipe": "facts_snapshot"},
                "skill_arm": {"arm": "author_skill", "propensity": 0.5},
                "selection": {"reference_ranking": ["C-002", "C-001"]},
                "decision_context": {"schema": "decision-context/1"}}
        doc = cc.compile(plan, "pending.json")
        assert doc["route_arms"] == plan["route_arms"]
        assert doc["skill_arm"] == plan["skill_arm"]
        assert "total_expected_value" not in doc
        assert doc["value_model"]["reference_ranking"] == \
            ["C-002", "C-001"]
        assert doc["value_model"]["provenance"]
        assert "expected_value" not in doc["actions"][0]
        assert doc["actions"][0]["envelope"]["skill_arm"] == "author_skill"
        assert doc["actions"][0]["envelope"]["skill_arm_propensity"] == 0.5
        assert doc["actions"][0]["depends_on"] == []
        assert doc["actions"][-1]["depends_on"] == [len(doc["actions"]) - 1]
