# -*- coding: utf-8 -*-
"""tests/_realsample_e2e_1316.py — the phase 2 E2E harness.

Classes drive the four-step loop on the packed sample:

  SampleWorkspace      the staged fixture workspace (stage claims + ELF)
  SampleSolution       the docker dynamic-solve output + stage derivations
  SampleContainer      the isolation container dir the sample verifies in
  RealSampleLoop       decision -> dispatch envelope -> ChainEnvironment
  SampleProductionRunner  RunnerProtocol binding: CCDispatchRunner dispatch
                       transaction + the sample role artifacts
  TrajectoryBundle     deterministic replay bundle over the run ledgers

Helpers: ``selection_distribution`` (the operator draw distribution) and
``validate_chain_plan`` (the registered-operator chain contract).
"""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import sys
from pathlib import Path

import yaml

from _realsample1316 import (
    ARTIFACT_SRC, DockerRunner, UnitSpec, WORKSPACE_SRC, generator_module)

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"), str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import action_space  # noqa: E402
import method_families  # noqa: E402
from rlvr import chain_env  # noqa: E402
from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import decision_context  # noqa: E402
from rlvr import dispatch_selection  # noqa: E402
from rlvr import prompt_templates  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import route_arms  # noqa: E402
from rlvr import settlement_gate  # noqa: E402
from rlvr.agent_runner import CCDispatchRunner  # noqa: E402

BUNDLE_SCHEMA = "trajectory-bundle/1316"

#: deterministic role-act cost facts (the model boundary stand-in)
ACT_COST_TOKENS = 1000.0
ACT_COST_SECONDS = 1.0

#: bundle projections — volatile columns (ts/seal/random journal ids) stay out
_ENVELOPE_KEYS = (
    "version", "claim", "tier", "action_type", "control", "chain_action",
    "agent", "context_recipe", "verification_mode", "method_family",
    "recipe_id", "context_recipe_propensity", "verification_propensity",
    "recipe_propensity",
)
_PLAN_ROW_KEYS = (
    "seq", "action", "action_level", "depends_on", "method_combo",
    "param_class",
)
_SETTLEMENT_ROW_KEYS = (
    "schema", "source", "claim", "credit", "credit_kind", "dispatch_id",
    "arm_key", "method_family", "signature_hash", "cost_t", "action_type",
    "agent",
)
_SELECTION_RECEIPT_KEYS = (
    "schema", "decision_id", "seed", "code_version", "anchor", "family",
    "chosen", "candidates", "cost", "context_mean", "sampler", "reasoning",
    "reference_ranking", "recent_chains_reference",
)
_POLICY_RECEIPT_KEYS = (
    "schema", "decision_id", "seed", "code_version", "signature_hash",
    "family", "gamma", "candidates",
)
_VERDICT_KEYS = (
    "schema", "identity", "claim", "step_id", "actions",
    "trajectory_credit",
)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stage_row_for_claim(spec: UnitSpec, claim: str) -> dict:
    for row in spec.stages():
        if str(row.get("claim")) == str(claim):
            return row
    raise KeyError(f"no stage row for claim {claim!r}")


class SampleWorkspace:
    """The staged fixture workspace (task + claims + sample artifact)."""

    def __init__(self, root, spec: UnitSpec | None = None):
        self.root = Path(root)
        self.spec = spec or UnitSpec()

    def stage(self) -> "SampleWorkspace":
        self.root.mkdir(parents=True, exist_ok=True)
        for name in ("task_spec.yaml", "claim-register.yaml"):
            shutil.copy2(WORKSPACE_SRC / name, self.root / name)
        (self.root / "evidence").mkdir(exist_ok=True)
        shutil.copy2(ARTIFACT_SRC, self.root / "evidence" / "realsample")
        (self.root / "runs").mkdir(exist_ok=True)
        deps = {str(row["claim"]): [str(d) for d in row["depends_on"]]
                for row in self.spec.stages() if row.get("depends_on")}
        (self.root / "claim_deps.yaml").write_text(
            yaml.safe_dump({"depends_on": deps, "competitor_groups": {}},
                           sort_keys=False), encoding="utf-8")
        return self

    @property
    def ws(self) -> Path:
        return self.root


class SampleSolution:
    """The pinned dynamic-solve output + stage derivations."""

    def __init__(self, spec: UnitSpec, solved: dict):
        self.spec = spec
        self.solved = dict(solved)
        if self.solved.get("crash") is not None \
                or int(self.solved.get("exit_code") or 0) != 0:
            raise AssertionError(f"dynamic solve failed: {self.solved}")
        self.material = str(self.solved.get("material") or "")
        self.key = str(self.solved.get("key") or "")
        self.serial = str(self.solved.get("serial") or "")
        assert self.material == spec.material_hex
        assert self.key == spec.key_hex
        assert self.serial == spec.serial

    def stage_value(self, stage_id: str) -> str:
        return {
            "stage-1": self.material,
            "stage-2": self.key,
            "stage-3": self.spec.verify_ok,
        }[str(stage_id)]

    def derived_key(self, material_hex: str) -> str:
        raw = bytes.fromhex(str(material_hex).strip())
        gen = generator_module()
        return gen.kl_hash(b"KLRKD" + raw[:6] + b":" + raw[6:]).hex()


class SampleContainer:
    """The isolation container dir for sample verify runs."""

    def __init__(self, root):
        self.root = Path(root)

    def stage(self) -> "SampleContainer":
        DockerRunner.stage_artifact_dir(self.root)
        return self

    def verify_stdout(self, serial: str) -> str:
        res = DockerRunner.run_sample(self.root, str(serial))
        return str(res.stdout or "").strip()


class SampleProductionRunner:
    """CCDispatchRunner dispatch transaction + real sample role artifacts."""

    carries_dispatch = True

    def __init__(self, ws, spec: UnitSpec, solution: SampleSolution, *,
                 dispatch_prompt: str, container=None, defect=None,
                 session: str = "rs-sess"):
        self.ws = Path(ws)
        self.spec = spec
        self.solution = solution
        self.dispatch_prompt = dispatch_prompt
        self.container = container
        self.defect = defect
        self.session = session
        self.calls: list[dict] = []
        self._dispatch = CCDispatchRunner()

    def _stage_row(self, claim: str) -> dict:
        for row in self.spec.stages():
            if str(row.get("claim")) == str(claim):
                return row
        raise KeyError(f"no stage row for claim {claim!r}")

    def _session_id(self, claim: str) -> str:
        return f"{self.session}-{claim}"

    @staticmethod
    def _write(ws: Path, rel: str, text: str) -> None:
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run(self, *, prompt=None, workspace=None, timeout_s=None, role="",
            claim="", family="", step_id="") -> dict:
        ws = Path(workspace if workspace is not None else self.ws)
        self.calls.append({"role": role, "claim": claim,
                           "step_id": step_id})
        dispatch_prompt = self.dispatch_prompt if role == "worker" else prompt
        res = self._dispatch.run(
            prompt=dispatch_prompt, workspace=ws, timeout_s=timeout_s,
            role=role, claim=claim, family=family, step_id=step_id)
        out = dict(res) if isinstance(res, dict) else res.to_dict()
        if not out.get("ok"):
            return out
        if role == "worker":
            failure = self._write_worker_artifact(ws, claim)
            if failure is not None:
                return {**out, "ok": False, "rc": 1, "result_text": failure,
                        "cost_tokens": 0.0, "cost_seconds": 0.0}
        elif role == "redteam":
            word = "CONFIRMED" if self._verify_artifact(ws, claim) \
                else "REFUTED"
            self._write(ws, f"runs/verify-redteam-{claim}.md",
                        f"verdict: {word}\nclaim: {claim}\n")
        elif role == "settler":
            self._write_verdict(ws, claim, step_id)
            out["session_id"] = self._session_id(claim)
        return {**out, "cost_tokens": ACT_COST_TOKENS,
                "cost_seconds": ACT_COST_SECONDS}

    def _worker_value(self, ws: Path, stage_id: str) -> str | None:
        if self.defect == "wrong-answer":
            return {"stage-1": "00" * 12, "stage-2": "00" * 32,
                    "stage-3": "R7-00000"}[stage_id]
        if stage_id == "stage-1":
            return self.solution.material
        if stage_id == "stage-2":
            prior = ws / str(self.spec.stage("stage-1")["artifact"])
            if not prior.is_file():
                return None
            try:
                return self.solution.derived_key(
                    prior.read_text(encoding="utf-8"))
            except ValueError:
                return None
        if stage_id == "stage-3":
            prior = ws / str(self.spec.stage("stage-2")["artifact"])
            if not prior.is_file():
                return None
            if prior.read_text(encoding="utf-8").strip() != self.solution.key:
                return None
            if self.defect == "static-decoy":
                return str(self.spec.static_decoy()["decoy_serial"])
            return self.spec.verify_ok
        return None

    def _write_worker_artifact(self, ws: Path, claim: str) -> str | None:
        row = self._stage_row(claim)
        stage_id = str(row["id"])
        value = self._worker_value(ws, stage_id)
        if value is None:
            return f"{stage_id}: prerequisite artifact missing or invalid"
        self._write(ws, str(row["artifact"]), value + "\n")
        self._write(ws, f"runs/worker-status-{claim}.md",
                    f"# worker status\n- claim: {claim}\nstatus: done\n")
        return None

    def _verify_artifact(self, ws: Path, claim: str) -> bool:
        row = self._stage_row(claim)
        stage_id = str(row["id"])
        path = ws / str(row["artifact"])
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8").strip()
        if stage_id == "stage-1":
            return text == self.solution.material
        if stage_id == "stage-2":
            prior = ws / str(self.spec.stage("stage-1")["artifact"])
            if not prior.is_file():
                return False
            try:
                derived = self.solution.derived_key(
                    prior.read_text(encoding="utf-8"))
            except ValueError:
                return False
            return text == derived == self.solution.key
        if stage_id == "stage-3":
            serial = text[3:].strip() if text.startswith("OK ") else text
            if not serial or self.container is None:
                return False
            return self.container.verify_stdout(serial) == text
        return False

    def _write_verdict(self, ws: Path, claim: str, step_id: str) -> None:
        row = self._stage_row(claim)
        credit = float(
            self.spec.credit_row(str(row["action_id"]))["credit"])
        if self.defect:
            credit = 0.0
        session_id = self._session_id(claim)
        settlement_gate.write_sealed_verdict(ws, step_id, {
            "schema": "settlement-verdict/1",
            "identity": f"settler:{session_id}",
            "claim": claim,
            "step_id": step_id,
            "actions": [{"action_id": step_id, "credit": credit,
                         "evidence": [str(row["artifact"])]}],
            "trajectory_credit": credit,
        })


def _uniform_control() -> bool:
    """Retired-switch-free uniform control for the pinned test ablation."""
    import os
    return os.environ.get("KUNGLAO_SCHEDULER", "").strip() == "uniform"


def author_chain_plan(ws, plan: dict):
    """Author chain-plan/1 for a pending decision (the test-side
    replacement for the retired decide_face author face): the pending
    record must already be on disk; writes runs/chain-plan/<id>.yaml."""
    from rlvr import chain_compiler
    ws = Path(ws)
    decision_id = str(plan.get("decision_id") or "")
    pending_dir = ws / "runs" / ".chain-decisions"
    pending_path = None
    for cand in sorted(pending_dir.glob("pending-*.json")):
        try:
            doc = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and str(doc.get("decision_id")) == decision_id:
            pending_path = cand
            break
    if pending_path is None:
        return None
    plan_doc = chain_compiler.ChainCompiler(ws).compile(
        plan, pending_path.relative_to(ws).as_posix())
    path = ws / "runs" / "chain-plan" / f"{decision_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(plan_doc, sort_keys=False,
                                   allow_unicode=True), encoding="utf-8")
    return path


def selection_distribution(ws, *, seed: int = 0) -> dict:
    """The operator (method-family) draw distribution at this state."""
    scheduler_uniform = _uniform_control
    sig = q_cells.scenario_signature(ws)
    arms = {str(f): 1.0
            for f in sorted(method_families.candidate_support(ws))}
    store = q_cells.InMemoryStore() if scheduler_uniform() \
        else q_cells.JSONLQStore(ws)
    receipt = q_cells.sample_method_family(
        sig, arms, store, rng=random.Random(seed))
    return {str(f): float(candidate["selection_probability"])
            for f, candidate in sorted(receipt["candidates"].items())}


def _posterior_snapshot(ws, family: str) -> dict:
    sig = q_cells.scenario_signature(ws)
    fold = q_cells.fold(q_cells.JSONLQStore(ws), gamma=1.0)
    alpha, beta = q_cells.cell_posterior(fold, sig, family)
    return {
        "signature": sig,
        "family": family,
        "alpha": round(float(alpha), 6),
        "beta": round(float(beta), 6),
        "mean": round(float(alpha) / float(alpha + beta), 6),
        "selection_probability": selection_distribution(ws, seed=0),
    }


class RealSampleLoop:
    """The four-step loop over ChainEnvironment + policy."""

    def __init__(self, ws, spec: UnitSpec, solution: SampleSolution, *,
                 container: SampleContainer):
        self.ws = Path(ws)
        self.spec = spec
        self.solution = solution
        self.container = container
        self.chains: list[dict] = []

    def _family_draw(self, sig: str, decision_id: str, seed: int) -> dict:
        from rlvr.policy import Policy
        scheduler_uniform = _uniform_control
        if scheduler_uniform():
            arms = {str(f): 1.0
                    for f in sorted(method_families.candidate_support(
                        self.ws))}
            return q_cells.sample_method_family(
                sig, arms, q_cells.InMemoryStore(),
                rng=random.Random(seed))
        return Policy(self.ws, seed=seed).sample(
            sig, decision_id=decision_id)

    def _prompt_template(self, family: str) -> dict:
        ref = str(self.spec.action_types()["prompt_template_ref"])
        support = method_families.candidate_support(self.ws)
        return {
            "action": ref.split("/", 1)[0],
            "template_ref": ref,
            "params": {"portfolio": family, "rank": 1,
                       "arms": max(1, len(support)),
                       "potential_based": True, "leader": family},
        }

    def _decide(self, *, seed: int, decision_id: str,
                claim: str | None) -> dict:
        sig = q_cells.scenario_signature(self.ws)
        receipt = self._family_draw(sig, decision_id, seed)
        family = str(receipt.get("family") or "")
        if not family:
            raise AssertionError("decision drew no method family")
        selection = dispatch_selection.select_claims(
            self.ws, sig, family, seed=seed)
        chosen = str(selection.get("chosen") or "")
        if claim is not None and chosen != claim:
            raise AssertionError(
                f"decision selected {chosen!r}, expected {claim!r} "
                f"(seed={seed})")
        plan = {
            "schema": "chain-decision/1", "decision_id": decision_id,
            "claim": chosen, "family": family, "signature": sig,
            "state_fp": decision_context.current_state_fp(self.ws),
            "receipt": receipt, "selection": selection,
        }
        plan = decision_context.attach_to_plan(
            self.ws, chosen, plan, anchor=sig)
        plan["decision_context"]["selection"] = selection
        route, skill_arm = route_arms.sample_decision_arms(
            self.ws, chosen, family, seed=seed)
        if route is not None:
            plan["route_arms"] = route
        if skill_arm is not None:
            plan["skill_arm"] = skill_arm
        pending = rollout_chain.write_pending(
            self.ws, decision_id=decision_id, claim=chosen, family=family,
            signature=sig, decision_context=plan["decision_context"],
            route_arms=route, skill_arm=skill_arm)
        if not pending.get("written"):
            raise AssertionError(f"pending decision refused: {pending}")
        if not regret.append_receipt(self.ws, selection,
                                     decision_id=decision_id, seed=seed):
            raise AssertionError("selection receipt not appended")
        plan_path = author_chain_plan(self.ws, plan)
        if plan_path is None:
            raise AssertionError("chain plan not authored")
        plan_doc = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
        envelope = dict(plan_doc["actions"][0]["envelope"])
        template = self._prompt_template(family)
        envelope["prompt_template"] = template
        rendered = prompt_templates.render_declared(template)
        return {
            "decision_id": decision_id, "seed": seed, "claim": chosen,
            "family": family, "signature": sig, "receipt": receipt,
            "selection": selection, "plan": plan, "plan_path": plan_path,
            "plan_doc": plan_doc, "envelope": envelope,
            "prompt_template": template, "rendered_template": rendered,
            "dispatch_prompt": json.dumps(
                {"kunglao_dispatch": envelope}, ensure_ascii=False,
                sort_keys=True),
        }

    def _run_chain(self, decision: dict, defect: str | None) -> dict:
        runner = SampleProductionRunner(
            self.ws, self.spec, self.solution,
            dispatch_prompt=decision["dispatch_prompt"],
            container=self.container, defect=defect)
        env = chain_env.ChainEnvironment(self.ws, max_steps=1)
        outcome = env.run_chain(
            {"action": "run_chain", "claim": decision["claim"],
             "family": decision["family"], "tier": 1,
             "decision_id": decision["decision_id"]}, runner)
        record = {
            "decision": decision, "runner_calls": list(runner.calls),
            "outcome": outcome, "defect": defect,
        }
        if outcome.get("steps"):
            record["posterior_after"] = _posterior_snapshot(
                self.ws, decision["family"])
        self.chains.append(record)
        return record

    def run_stage(self, stage_id: str, *, seed: int, decision_id: str,
                  claim: str | None = None,
                  defect: str | None = None) -> dict:
        row = self.spec.stage(stage_id)
        expected = str(row["claim"])
        if claim is not None and str(claim) != expected:
            raise ValueError(
                f"stage {stage_id} belongs to claim {expected}, got {claim}")
        decision = self._decide(seed=seed, decision_id=decision_id,
                                claim=expected)
        return self._run_chain(decision, defect)


class TrajectoryBundle:
    """Deterministic trajectory bundle over one loop's ledgers."""

    def __init__(self, loop: RealSampleLoop):
        self.loop = loop

    def _step_rows(self, chain_seq: int, record: dict) -> list[dict]:
        ws = self.loop.ws
        outcome = record["outcome"]
        decision = record["decision"]
        chain_id = str(outcome.get("chain_id") or "")
        steps: list[dict] = []
        for index, priced in enumerate(outcome.get("steps") or [], start=1):
            step_id = str(priced.get("step_id") or f"{chain_id}-s{index}")
            row = _stage_row_for_claim(self.loop.spec, decision["claim"])
            artifact_rel = str(row["artifact"])
            artifact = ws / artifact_rel
            verdict_doc = json.loads(
                (ws / settlement_gate.verdict_rel(step_id))
                .read_text(encoding="utf-8"))
            verify_text = (ws / f"runs/verify-redteam-"
                                f"{decision['claim']}.md").read_text(
                                    encoding="utf-8")
            verdict_word = ""
            for line in verify_text.splitlines():
                if line.strip().lower().startswith("verdict:"):
                    verdict_word = line.split(":", 1)[1].strip()
            matching = [s for s in self._settlement_rows(ws)
                        if str(s.get("dispatch_id") or "") == step_id]
            steps.append({
                "seq": index,
                "chain_seq": chain_seq,
                "step_id": step_id,
                "claim": decision["claim"],
                "family": decision["family"],
                "action_type": str(record["decision"]["envelope"].get(
                    "action_type") or ""),
                "chain_action_types": [
                    str(r["action"])
                    for r in record["decision"]["plan_doc"]["actions"]],
                "operator_actions": [
                    str(r["action"])
                    for r in record["decision"]["plan_doc"]["actions"]
                    if str(r["action"]).startswith("operator.")],
                "artifact": {
                    "path": artifact_rel,
                    "sha256": _sha256_file(artifact),
                    "bytes": artifact.stat().st_size,
                },
                "verification": {
                    "record": f"runs/verify-redteam-"
                              f"{decision['claim']}.md",
                    "verdict": verdict_word,
                },
                "verdict": {k: verdict_doc[k] for k in _VERDICT_KEYS
                            if k in verdict_doc},
                "settlement": matching[-1] if matching else {},
                "r_step": priced.get("r_step"),
                "reward": outcome.get("reward"),
            })
        return steps

    def _chain_blocks(self) -> list[dict]:
        blocks: list[dict] = []
        for seq, record in enumerate(self.loop.chains, start=1):
            decision = record["decision"]
            plan_doc = decision["plan_doc"]
            plan_rows = [
                {k: row[k] for k in _PLAN_ROW_KEYS if k in row}
                for row in plan_doc.get("actions") or []
            ]
            blocks.append({
                "seq": seq,
                "decision_id": decision["decision_id"],
                "seed": decision["seed"],
                "claim": decision["claim"],
                "family": decision["family"],
                "action_types": plan_rows,
                "operator_actions": [
                    str(r["action"]) for r in plan_rows
                    if str(r["action"]).startswith("operator.")],
                "dispatch_action_type": str(
                    decision["envelope"].get("action_type") or ""),
                "envelope": {k: decision["envelope"][k]
                             for k in _ENVELOPE_KEYS
                             if k in decision["envelope"]},
                "prompt_template": {
                    "action": decision["prompt_template"]["action"],
                    "template_ref":
                        decision["prompt_template"]["template_ref"],
                    "params": decision["prompt_template"]["params"],
                    "block": decision["rendered_template"].block(),
                },
                "role_order": [c["role"]
                               for c in record["runner_calls"]],
                "terminal": record["outcome"].get("terminal"),
                "reward": record["outcome"].get("reward"),
                "posterior_after": record.get("posterior_after"),
            })
        return blocks

    @staticmethod
    def _settlement_rows(ws) -> list[dict]:
        return [
            {k: row[k] for k in _SETTLEMENT_ROW_KEYS if k in row}
            for row in q_cells.settlement_rows(ws)
        ]

    @staticmethod
    def _selection_receipts(ws) -> list[dict]:
        return [
            {k: row[k] for k in _SELECTION_RECEIPT_KEYS if k in row}
            for row in regret.ReceiptLedger(ws).rows()
        ]

    @staticmethod
    def _policy_receipts(ws) -> list[dict]:
        return [
            {k: row[k] for k in _POLICY_RECEIPT_KEYS if k in row}
            for row in cl.read(ws, "telemetry")
            if isinstance(row, dict)
            and str(row.get("schema") or "")
            == "policy-decision-receipt/1"
        ]

    def build(self) -> dict:
        ws = self.loop.ws
        chains = self._chain_blocks()
        steps: list[dict] = []
        for chain_seq, record in enumerate(self.loop.chains, start=1):
            steps.extend(self._step_rows(chain_seq, record))
        return {
            "schema": BUNDLE_SCHEMA,
            "unit": str(self.loop.spec.doc.get("unit") or ""),
            "artifact": {k: self.loop.spec.artifact.get(k)
                         for k in ("sha256", "size")},
            "chains": chains,
            "steps": steps,
            "selection_receipts": self._selection_receipts(ws),
            "policy_receipts": self._policy_receipts(ws),
            "settlement_rows": self._settlement_rows(ws),
            "regret_curve": regret.RegretCurve(ws).build(),
            "posterior_evolution": [
                {"chain_seq": block["seq"],
                 **block["posterior_after"]}
                for block in chains if block.get("posterior_after")],
        }

    @staticmethod
    def to_json(document: dict) -> str:
        return json.dumps(document, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"))


def validate_chain_plan(doc: dict, spec: UnitSpec, *, claim: str) -> None:
    """The registered-operator chain contract; raises AssertionError."""
    assert isinstance(doc, dict) and doc.get("schema") == "chain-plan/1", \
        "chain plan must be a chain-plan/1 document"
    actions = doc.get("actions") or []
    assert actions, "chain plan carries no actions"
    names = [str(row.get("action") or "") for row in actions]
    assert names[0] == "orchestration.dispatch", names
    assert names[-1] == "orchestration.close_loop", names
    assert "orchestration.verify" in names, names
    registered = method_families.registered_tokens()
    for row in actions:
        action = str(row.get("action") or "")
        assert action in action_space.ACTIONS, \
            f"unregistered chain action {action!r}"
        spec_action = action_space.ACTIONS[action]
        assert row.get("action_level") == spec_action.level, row
        combo = row.get("method_combo") or []
        assert combo, f"step {action!r} carries no method combo"
        for token in combo:
            ok, message = method_families.validate_method_family(str(token))
            assert ok, f"freeform method combo {token!r}: {message}"
            assert str(token) in registered, \
                f"unregistered method family {token!r}"
    register = yaml.safe_load(
        (WORKSPACE_SRC / "claim-register.yaml").read_text(
            encoding="utf-8"))["claims"]
    claim_row = next((row for row in register
                      if str(row.get("id")) == str(claim)), None)
    assert claim_row is not None, f"unknown claim {claim!r}"
    category = action_space.classify_claim_action(claim_row)
    pool = action_space.CATEGORY_OPERATOR_ACTIONS.get(category) or ()
    operators = [name for name in names if name.startswith("operator.")]
    assert operators, "operator chain carries no operator step"
    assert set(operators) <= set(pool), (operators, category, pool)
    envelope = actions[0].get("envelope") or {}
    assert envelope.get("action_type") == "dispatch", envelope
    assert envelope.get("chain_action") == "orchestration.dispatch"
    assert envelope.get("method_family") == doc.get("family")
