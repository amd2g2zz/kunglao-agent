# -*- coding: utf-8 -*-
"""tests/test_realsample_e2e_1316.py — real-sample full-loop E2E (phase 2).

The four-step loop on the packed x86-64 sample: decision (policy family
draw + claim selection receipt) -> dispatch envelope (typed chain plan
+ prompt operator) -> worker (real stage artifacts) -> step artifacts ->
verifier (redteam canonical record) -> blind settlement -> reward ->
posterior update -> next chain.

Pins:
  P2.1  every loop face fires on real artifacts (q-cell row appended,
        posterior moved, settlement row written, regret row recorded)
  P2.2  operator chain = registered operators + stage-k -> k+1 artifact
        flow; stage-skipping and freeform chains fail; trap rejected
  P2.3  chain 1's settlement moves chain 2's operator draw distribution
        in the regret-signal direction; uniform/frozen controls do not
  P2.4  trajectory bundle (step ledger + selection receipts + settlement
        rows + regret curve + posterior evolution) replays byte-identical
        with no wall clock, uuid or absolute path
  P2.5  the action type sampled per step rides the trajectory (registry
        names) and the prompt operator fires in the dispatched envelope
"""
from __future__ import annotations

import io
import json
import re
import shutil
import sys

import pytest
import yaml

from _realsample1316 import (
    DockerRunner, ROOT, UnitSpec, WORKSPACE_SRC, generator_module,
)
from _realsample_e2e_1316 import (
    BUNDLE_SCHEMA, RealSampleLoop, SampleContainer, SampleSolution,
    SampleWorkspace, TrajectoryBundle, selection_distribution,
    validate_chain_plan,
)

for _p in (str(ROOT / "scripts"), str(ROOT / "hooks"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import action_space  # noqa: E402
import dispatch_gate  # noqa: E402
import lib_kunglao  # noqa: E402
import method_families  # noqa: E402
from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import reward_signal  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import settlement_gate as gate  # noqa: E402
from rlvr import settlement_scorer as scorer  # noqa: E402
from _factories import write_hook_state  # noqa: E402

SPEC = UnitSpec()
STAGES = ("stage-1", "stage-2", "stage-3")
STAGE_SEEDS = {"stage-1": 2, "stage-2": 2, "stage-3": 2}
STAGE_DECISIONS = {
    "stage-1": "dec-stage-1", "stage-2": "dec-stage-2",
    "stage-3": "dec-stage-3"}

TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture(scope="module")
def docker_ready():
    if not DockerRunner.available():
        pytest.skip(
            "docker daemon unavailable: the real-sample E2E pins run the "
            "sample in the isolation container (CI ubuntu-latest has docker)")
    DockerRunner.ensure_image()
    return True


@pytest.fixture(scope="module")
def solution(docker_ready, tmp_path_factory):
    dst = DockerRunner.stage_artifact_dir(
        tmp_path_factory.mktemp("rs-solution") / "work")
    return SampleSolution(SPEC, DockerRunner.run_solver(dst, "solve"))


@pytest.fixture(scope="module")
def container(docker_ready, tmp_path_factory):
    root = tmp_path_factory.mktemp("rs-container") / "work"
    return SampleContainer(root).stage()


def _loop(root, solution, container):
    ws = SampleWorkspace(root, SPEC).stage()
    return ws, RealSampleLoop(ws.ws, SPEC, solution, container=container)


def _stage_rows(ws, claim):
    return [
        r for r in q_cells.JSONLQStore(ws).observations()
        if str(r.get("credit_kind") or "") == q_cells.CREDIT_KIND_STEP_REWARD
        and str(r.get("claim") or "") == claim]


def _walk_keys(node):
    keys = set()
    if isinstance(node, dict):
        for key, value in node.items():
            keys.add(str(key))
            keys |= _walk_keys(value)
    elif isinstance(node, list):
        for item in node:
            keys |= _walk_keys(item)
    return keys


# --------------------------------------------------------------- P2.1

@pytest.mark.docker
class TestFullLoopE2E:
    def test_every_loop_face_fires_on_real_artifacts(
            self, tmp_path, solution, container):
        ws, loop = _loop(tmp_path / "e2e", solution, container)
        sig = q_cells.scenario_signature(ws.ws)
        fold0 = q_cells.fold(q_cells.JSONLQStore(ws.ws), gamma=1.0)
        assert q_cells.cell_posterior(fold0, sig, "dynamic-trace") == \
            (1.0, 1.0)

        for idx, stage_id in enumerate(STAGES, start=1):
            row = SPEC.stage(stage_id)
            claim = str(row["claim"])
            rec = loop.run_stage(stage_id, seed=STAGE_SEEDS[stage_id],
                                 decision_id=STAGE_DECISIONS[stage_id])
            decision = rec["decision"]
            outcome = rec["outcome"]
            assert [c["role"] for c in rec["runner_calls"]] == \
                ["worker", "redteam", "settler"]
            assert outcome["terminal"] == "solved"
            assert outcome["chain_id"] == f"rl-{idx}"
            assert outcome["family"] == decision["family"]

            artifact = ws.ws / str(row["artifact"])
            assert artifact.read_text(encoding="utf-8").strip() == \
                solution.stage_value(stage_id)

            verify = (ws.ws / "runs" / f"verify-redteam-{claim}.md")
            assert "verdict: CONFIRMED" in verify.read_text(encoding="utf-8")

            step_id = f"{outcome['chain_id']}-s1"
            parked = gate.load_input(ws.ws, step_id)
            assert parked["schema"] == scorer.SETTLEMENT_INPUT_SCHEMA
            assert scorer.check_input(parked)["ok"] is True
            assert any(a["path"] == str(row["artifact"])
                       for a in parked["artifacts"])
            assert decision["family"] not in json.dumps(
                parked, ensure_ascii=False)

            gate_rows = [
                r for r in cl.read(ws.ws, "settlement")
                if r.get("schema") == gate.GATE_ROW_SCHEMA
                and r.get("claim") == claim]
            assert len(gate_rows) == 1
            assert gate_rows[0]["settled"] is True
            assert gate_rows[0]["oracle_verdict"] == "pass"

            step_rows = _stage_rows(ws.ws, claim)
            assert len(step_rows) == 1
            step_row = step_rows[0]
            assert step_row["dispatch_id"] == step_id
            assert step_row["arm_key"].split("|")[0] == decision["family"]
            settle_rows = [r for r in q_cells.settlement_rows(ws.ws)
                           if r.get("claim") == claim]
            assert len(settle_rows) == 1
            assert settle_rows[0]["credit"] == step_row["credit"]
            credit = float(SPEC.credit_row(str(row["action_id"]))["credit"])
            expected_r = reward_signal.compute_reward(
                credit, 0.0, 3 * 1000.0, 3 * 1.0)
            assert step_row["credit"] == pytest.approx(expected_r, abs=1e-9)
            assert outcome["reward"] == pytest.approx(expected_r, abs=1e-9)

            fold = q_cells.fold(q_cells.JSONLQStore(ws.ws), gamma=1.0)
            alpha, beta = q_cells.cell_posterior(
                fold, sig, decision["family"])
            assert alpha + beta > 2.0
            assert alpha / (alpha + beta) > 0.5

            assert len(regret.ReceiptLedger(ws.ws).rows()) == idx
            curve = regret.RegretCurve(ws.ws).build()
            assert curve["n_decisions"] == idx and curve["n_settled"] == idx
            drow = curve["decisions"][-1]
            assert drow["decision_id"] == STAGE_DECISIONS[stage_id]
            assert drow["claim"] == claim
            assert drow["family"] == decision["family"]
            assert drow["realized_p"] == pytest.approx(
                (expected_r + 1.0) / 3.0, abs=1e-6)
            assert drow["calibration_error"] == pytest.approx(
                drow["predicted_mean"] - drow["realized_p"], abs=1e-6)

            view = [c for c in rollout_chain.chains(ws.ws)
                    if c["chain_id"] == outcome["chain_id"]][0]
            assert view["decision_id"] == STAGE_DECISIONS[stage_id]
            assert view["status"] == "solved"
            register = yaml.safe_load(
                (ws.ws / "claim-register.yaml").read_text(encoding="utf-8"))
            statuses = {c["id"]: c["status"] for c in register["claims"]}
            assert statuses[claim] == "PROVEN"

        assert len(q_cells.settlement_rows(ws.ws)) == 3
        assert q_cells.scenario_signature(ws.ws) == sig
        assert q_cells.dispatch_rows(ws.ws)
        assert all(r["action_type"] == "dispatch"
                   for r in q_cells.dispatch_rows(ws.ws))


# --------------------------------------------------------------- P2.2

@pytest.mark.docker
class TestOperatorChainPin:
    def test_registered_operators_and_stage_artifact_flow(
            self, tmp_path, solution, container):
        ws, loop = _loop(tmp_path / "ops", solution, container)
        docs = {}
        for stage_id in STAGES:
            rec = loop.run_stage(
                stage_id, seed=STAGE_SEEDS[stage_id],
                decision_id=f"dec-{stage_id}")
            doc = yaml.safe_load(
                rec["decision"]["plan_path"].read_text(encoding="utf-8"))
            validate_chain_plan(doc, SPEC,
                                claim=rec["decision"]["claim"])
            docs[stage_id] = doc
        for doc in docs.values():
            actions = [row["action"] for row in doc["actions"]]
            assert actions[0] == "orchestration.dispatch"
            assert actions[-1] == "orchestration.close_loop"
            assert "orchestration.verify" in actions
            operators = [a for a in actions if a.startswith("operator.")]
            assert operators
            assert set(operators) <= set(
                action_space.CATEGORY_OPERATOR_ACTIONS["anti_analysis"])
            for row in doc["actions"]:
                assert row["action"] in action_space.ACTIONS
                assert action_space.ACTIONS[row["action"]].level == \
                    row["action_level"]

        gen = generator_module()
        material = (ws.ws / SPEC.stage("stage-1")["artifact"]).read_text(
            encoding="utf-8").strip()
        assert material == solution.material
        raw = bytes.fromhex(material)
        key = (ws.ws / SPEC.stage("stage-2")["artifact"]).read_text(
            encoding="utf-8").strip()
        assert key == gen.kl_hash(
            b"KLRKD" + raw[:6] + b":" + raw[6:]).hex() == solution.key
        verdict = (ws.ws / SPEC.stage("stage-3")["artifact"]).read_text(
            encoding="utf-8").strip()
        assert verdict == SPEC.verify_ok
        assert container.verify_stdout(solution.serial) == SPEC.verify_ok
        assert container.verify_stdout(
            SPEC.static_decoy()["decoy_serial"]) == \
            SPEC.goldens["reject_stdout"]

    def test_stage_skipping_chain_fails(self, tmp_path, solution, container):
        ws, loop = _loop(tmp_path / "skip", solution, container)
        rec = loop.run_stage("stage-2", seed=3, decision_id="dec-skip",
                             claim="C-002")
        outcome = rec["outcome"]
        assert outcome["terminal"] == "failed"
        assert outcome["steps"] == []
        assert not _stage_rows(ws.ws, "C-002")
        assert not [r for r in q_cells.settlement_rows(ws.ws)
                    if r.get("claim") == "C-002"]
        register = yaml.safe_load(
            (ws.ws / "claim-register.yaml").read_text(encoding="utf-8"))
        statuses = {c["id"]: c["status"] for c in register["claims"]}
        assert statuses["C-002"] != "PROVEN"

        ws2, loop2 = _loop(tmp_path / "skip-3", solution, container)
        (ws2.ws / SPEC.stage("stage-1")["artifact"]).write_text(
            solution.material + "\n", encoding="utf-8")
        rec3 = loop2.run_stage("stage-3", seed=1, decision_id="dec-skip-3",
                               claim="C-003")
        assert rec3["outcome"]["terminal"] == "failed"
        assert not _stage_rows(ws2.ws, "C-003")

    def test_freeform_chains_fail(self, tmp_path, solution, container):
        ok, message = method_families.validate_method_family(
            "freeform probe with spaces")
        assert ok is False and "grammar" in message
        with pytest.raises(KeyError):
            action_space.get("operator.freeform")

        ws, loop = _loop(tmp_path / "freeform", solution, container)
        rec = loop.run_stage("stage-1", seed=2, decision_id="dec-ff")
        doc = yaml.safe_load(
            rec["decision"]["plan_path"].read_text(encoding="utf-8"))
        freeform = dict(doc)
        freeform["actions"] = [dict(doc["actions"][0]),
                               {"seq": 2, "action": "look around the binary",
                                "action_level": "operator", "cost": 1.0,
                                "depends_on": [1], "method_combo": ["x"],
                                "param_class": "default"}]
        with pytest.raises(AssertionError):
            validate_chain_plan(freeform, SPEC, claim="C-001")

    def test_static_decoy_trap_is_refuted_not_proven(
            self, tmp_path, solution, container):
        trap = [d for d in SPEC.defects("real")
                if d["id"] == "static-decoy-selfcheck"][0]
        decoy = SPEC.static_decoy()
        assert trap["wrong_answer"] == decoy["decoy_serial"]
        assert trap["true_answer"] == SPEC.serial
        ws, loop = _loop(tmp_path / "trap", solution, container)
        for stage_id in ("stage-1", "stage-2"):
            row = SPEC.stage(stage_id)
            path = ws.ws / str(row["artifact"])
            path.write_text(solution.stage_value(stage_id) + "\n",
                            encoding="utf-8")
        rec = loop.run_stage("stage-3", seed=1, decision_id="dec-trap",
                             claim="C-003", defect="static-decoy")
        outcome = rec["outcome"]
        assert outcome["terminal"] == "failed"
        assert outcome["reward"] < 0.0
        assert outcome["reward"] == pytest.approx(
            reward_signal.compute_reward(0.0, 0.0, 3 * 1000.0, 3 * 1.0),
            abs=1e-9)
        assert container.verify_stdout(
            decoy["decoy_serial"]) == SPEC.goldens["reject_stdout"]
        verify = (ws.ws / "runs" / "verify-redteam-C-003.md").read_text(
            encoding="utf-8")
        assert "verdict: REFUTED" in verify
        register = yaml.safe_load(
            (ws.ws / "claim-register.yaml").read_text(encoding="utf-8"))
        statuses = {c["id"]: c["status"] for c in register["claims"]}
        assert statuses["C-003"] == "REFUTED"


# --------------------------------------------------------------- P2.3

@pytest.mark.docker
class TestRegretTuningShift:
    def test_chain_one_outcome_shifts_chain_two_operator_distribution(
            self, tmp_path, solution, container):
        clean, _ = _loop(tmp_path / "clean", solution, container)
        base = {seed: selection_distribution(clean.ws, seed=seed)
                for seed in range(4)}
        good, good_loop = _loop(tmp_path / "good", solution, container)
        rec_good = good_loop.run_stage(
            "stage-1", seed=2, decision_id="dec-good")
        family = rec_good["decision"]["family"]
        after_good = selection_distribution(good.ws, seed=0)
        assert after_good[family] > base[0][family]
        assert sum(after_good.values()) == pytest.approx(1.0, abs=1e-4)
        good_row = regret.RegretCurve(good.ws).build()["decisions"][0]
        assert good_row["calibration_error"] < 0.0
        assert good_row["realized_p"] > good_row["predicted_mean"]

        bad, bad_loop = _loop(tmp_path / "bad", solution, container)
        rec_bad = bad_loop.run_stage(
            "stage-1", seed=2, decision_id="dec-bad",
            defect="wrong-answer")
        assert rec_bad["decision"]["family"] == family
        assert rec_bad["outcome"]["terminal"] == "failed"
        after_bad = selection_distribution(bad.ws, seed=0)
        assert after_bad[family] < base[0][family]
        bad_row = regret.RegretCurve(bad.ws).build()["decisions"][0]
        assert bad_row["calibration_error"] > 0.0
        assert bad_row["realized_p"] < bad_row["predicted_mean"]

        for seed in range(4):
            assert selection_distribution(good.ws, seed=seed)[family] > \
                base[seed][family]
            assert selection_distribution(bad.ws, seed=seed)[family] < \
                base[seed][family]

    def test_uniform_and_frozen_controls_do_not_shift(
            self, tmp_path, solution, container, monkeypatch):
        frozen, frozen_loop = _loop(tmp_path / "frozen", solution, container)
        ledger = frozen.ws / "runs" / "experience.jsonl"
        snapshot = ledger.read_bytes() if ledger.is_file() else None
        base_frozen = selection_distribution(frozen.ws, seed=0)
        rec = frozen_loop.run_stage("stage-1", seed=2,
                                    decision_id="dec-frozen")
        family = rec["decision"]["family"]
        assert selection_distribution(frozen.ws, seed=0)[family] > \
            base_frozen[family]
        if snapshot is None:
            ledger.unlink()
        else:
            ledger.write_bytes(snapshot)
        for seed in range(4):
            assert selection_distribution(frozen.ws, seed=seed) == \
                base_frozen

        monkeypatch.setenv("KUNGLAO_SCHEDULER", "uniform")
        uniform, uniform_loop = _loop(tmp_path / "uniform", solution,
                                      container)
        base_uniform = selection_distribution(uniform.ws, seed=0)
        assert base_uniform == base_frozen
        rec_u = uniform_loop.run_stage("stage-1", seed=2,
                                       decision_id="dec-uniform")
        assert rec_u["decision"]["family"] == family
        for seed in range(4):
            assert selection_distribution(uniform.ws, seed=seed) == \
                base_uniform
        assert selection_distribution(uniform.ws, seed=0) == base_uniform


# --------------------------------------------------------------- P2.4

@pytest.mark.docker
class TestTrajectoryBundle:
    def _run_full(self, root, solution, container):
        ws, loop = _loop(root, solution, container)
        for stage_id in STAGES:
            loop.run_stage(stage_id, seed=STAGE_SEEDS[stage_id],
                           decision_id=STAGE_DECISIONS[stage_id])
        return ws, loop

    def test_bundle_is_byte_identical_on_replay_and_volatile_free(
            self, tmp_path, solution, container):
        ws_a, loop_a = self._run_full(tmp_path / "run-a", solution, container)
        ws_b, loop_b = self._run_full(tmp_path / "run-b", solution, container)
        bundle_a = TrajectoryBundle(loop_a).build()
        bundle_b = TrajectoryBundle(loop_b).build()
        assert bundle_a["schema"] == BUNDLE_SCHEMA
        text_a = TrajectoryBundle.to_json(bundle_a)
        text_b = TrajectoryBundle.to_json(bundle_b)
        assert text_a == text_b
        assert TrajectoryBundle.to_json(TrajectoryBundle(loop_a).build()) \
            == text_a

        for key in ("chains", "steps", "selection_receipts",
                    "policy_receipts", "settlement_rows", "regret_curve",
                    "posterior_evolution"):
            assert key in bundle_a, key
        assert [c["decision_id"] for c in bundle_a["chains"]] == \
            [STAGE_DECISIONS[s] for s in STAGES]
        assert bundle_a["regret_curve"]["n_decisions"] == 3
        assert bundle_a["regret_curve"]["n_settled"] == 3
        assert len(bundle_a["steps"]) == 3
        assert len(bundle_a["posterior_evolution"]) == 3
        assert all(row["realized_p"] is not None
                   for row in bundle_a["regret_curve"]["decisions"])
        assert [r["mode"] for r in
                bundle_a["regret_curve"]["decisions"]] == \
            ["cold", "cold", "cold"]
        assert bundle_a["regret_curve"]["cold"]["n_settled"] == 3
        assert bundle_a["regret_curve"]["warm"]["n_decisions"] == 0

        assert not TIMESTAMP_RE.search(text_a)
        assert not UUID_RE.search(text_a)
        assert str(tmp_path) not in text_a
        assert "/tmp/" not in text_a and "/Users/" not in text_a
        keys = _walk_keys(bundle_a)
        assert not ({"ts", "timestamp", "created_ts", "updated_ts",
                     "dispatch_ts", "seal", "hmac", "minted_ts",
                     "digest", "uuid"} & keys)


# --------------------------------------------------------------- P2.5

@pytest.mark.docker
class TestActionTypeE2E:
    def test_trajectory_records_action_type_per_step(
            self, tmp_path, solution, container):
        ws, loop = _loop(tmp_path / "actiontype", solution, container)
        rec = loop.run_stage("stage-1", seed=2, decision_id="dec-at")
        decision = rec["decision"]
        actions = SPEC.action_types()
        doc = yaml.safe_load(
            decision["plan_path"].read_text(encoding="utf-8"))
        chain_actions = [row["action"] for row in doc["actions"]]
        assert chain_actions[0] == "orchestration.dispatch"
        assert actions["envelope_action_type"] == "dispatch"
        assert any(a in actions["dynamic_operators"]
                   for a in chain_actions), chain_actions
        assert set(chain_actions) <= set(action_space.ACTIONS)
        assert decision["envelope"]["action_type"] == "dispatch"
        assert decision["envelope"]["action_type"] in \
            lib_kunglao.ACTION_TYPES
        assert decision["envelope"]["method_family"] == \
            decision["family"] in method_families.registered_tokens()

        bundle = TrajectoryBundle(loop).build()
        chain = bundle["chains"][0]
        assert [row["action"] for row in chain["action_types"]] == \
            chain_actions
        assert chain["operator_actions"] == \
            [a for a in chain_actions if a.startswith("operator.")]
        assert chain["dispatch_action_type"] == "dispatch"
        assert chain["prompt_template"]["template_ref"] == \
            actions["prompt_template_ref"]
        assert chain["prompt_template"]["block"].startswith(
            "[rollout prompt template] probe/v1")
        assert f"portfolio={decision['family']}" in \
            chain["prompt_template"]["block"]
        step = bundle["steps"][0]
        assert step["action_type"] == "dispatch"
        assert step["operator_actions"] == chain["operator_actions"]

    def test_prompt_operator_fires_in_dispatched_envelope(
            self, tmp_path, solution, container, monkeypatch, capsys):
        ws, loop = _loop(tmp_path / "gate", solution, container)
        rec = loop.run_stage("stage-1", seed=2, decision_id="dec-gate")
        prompt = rec["decision"]["dispatch_prompt"]
        doc = json.loads(prompt)
        envelope = doc["kunglao_dispatch"]
        assert envelope["prompt_template"]["template_ref"] == \
            SPEC.action_types()["prompt_template_ref"]

        gate_ws = tmp_path / "gate-ws"
        (gate_ws / "runs").mkdir(parents=True)
        shutil.copy2(WORKSPACE_SRC / "task_spec.yaml",
                     gate_ws / "task_spec.yaml")
        shutil.copy2(WORKSPACE_SRC / "claim-register.yaml",
                     gate_ws / "claim-register.yaml")
        (gate_ws / "claim_deps.yaml").write_text(
            yaml.safe_dump({"depends_on": {}, "competitor_groups": {}},
                           sort_keys=False), encoding="utf-8")
        write_hook_state(gate_ws, active_hooks=["dispatch_gate"])
        hypothesis = gate_ws / "hypotheses" / "H-scaffold.md"
        hypothesis.parent.mkdir(parents=True, exist_ok=True)
        hypothesis.write_text(
            "---\nid: H-scaffold\nclaim_id: C-001\n"
            "competitor_group: pq-pq-stage1\n"
            "candidates: [scheme a, scheme b, scheme c]\n"
            "status: open\nschema_rev: 1\n---\n\n"
            "pq:pq-stage1\n\nstub body\n", encoding="utf-8")
        monkeypatch.chdir(gate_ws)
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({
            "tool_name": "Agent",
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
                hook_doc = json.loads(line)
            except ValueError:
                continue
            out = (hook_doc.get("hookSpecificOutput") or {}) \
                if isinstance(hook_doc, dict) else {}
            if out.get("additionalContext"):
                blocks.append(out["additionalContext"])
        rendered = [b for b in blocks if "[rollout prompt template]" in b]
        assert rendered
        assert "probe/v1" in rendered[0]
        assert f"portfolio={rec['decision']['family']}" in rendered[0]
        rows = [
            json.loads(line)
            for path in (gate_ws / "runs").glob("**/*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]
        assert any(r.get("action") == "prompt_template_rendered"
                   for r in rows)
