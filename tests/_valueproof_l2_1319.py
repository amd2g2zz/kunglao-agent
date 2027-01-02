# -*- coding: utf-8 -*-
"""L2 real-sample carrier for the value-proof program.

Wraps the real-sample full-loop harness (``_realsample_e2e_1316``) and
adds the experiment vehicles the program needs:

  RealSampleSeeds          the pre-registered valid-seed rule for the
                           three-stage claim sequence (explicit-seed
                           cold rotation replay, derived from the shipped
                           selection law's Beta(2, 2) cold calibration)
  SampleRuntime            docker readiness + the shared solution and
                           isolation container
  StageRows                the stable row/cell projections used to
                           compare runs (volatile ts/journal id stripped)
  CounterfactualRun        H1a: baseline vs stage-3 artifact swap
  ProgressCorrelation      H1c: settled credit vs ground-truth stage
                           progress across clean/defect scenarios
  LicenseEngagementSpec    the repeated-license-claim spec for the
                           multi-chain engagement
  FamilyConditionedRunner  the scripted real-sample runner: the drawn
                           family decides the artifact outcome
  EngagementLoop           the multi-chain loop with loop / frozen /
                           bare operator arms
  EngagementExperiment     H2b real-sample ablation + H2c multi-chain
                           shift and time-to-first-solve
  BundleCarrier            the trajectory-bundle determinism evidence
"""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _realsample1316 import (  # noqa: E402
    ARTIFACT_SRC, DockerRunner, UnitSpec, WORKSPACE_SRC)
from _realsample_e2e_1316 import (  # noqa: E402
    RealSampleLoop, SampleContainer, SampleProductionRunner,
    SampleSolution, SampleWorkspace, TrajectoryBundle, BUNDLE_SCHEMA)
import decide_face  # noqa: E402
import method_families  # noqa: E402
from rlvr import chain_env  # noqa: E402
from rlvr import decision_context  # noqa: E402
from rlvr import dispatch_selection  # noqa: E402
from rlvr import prompt_templates  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr import route_arms  # noqa: E402
from rlvr.policy import Policy  # noqa: E402

ENGAGEMENT_ARMS = ("dynamic-trace", "hypothesis-falsification",
                   "static-decompile")
SUCCESS_ARM = "dynamic-trace"
DEAD_ARM = "static-decompile"
STAGES = ("stage-1", "stage-2", "stage-3")
COLD_STAGE1_BETA = (2.0, 2.0)
COLD_STAGE2_MEAN = 0.5555555555555556
_TASK_SPEC_SRC = WORKSPACE_SRC / "task_spec.yaml"
_ROWS_VOLATILE = ("ts", "seal")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class RealSampleSeeds:
    """The pre-registered valid-seed rule.

    A seed is valid for the three-stage sequence when the explicit-seed
    cold-rotation claim selection picks the stage's expected claim at
    stage 1 (C-001 from three candidates) and stage 2 (C-002 from the two
    remaining candidates). Stage 3 has a single dispatchable claim. The
    rotation pick consumes one Beta draw per candidate before shuffling:
    stage 1 cold candidates read Beta(2, 2); stage 2 cold candidates read
    the context-shrunk Beta(2.222, 1.778) (the stage-1 A1 reward image
    2/3 shrunk toward the neutral 0.5)."""

    @staticmethod
    def _stage1_params() -> tuple[float, float]:
        return COLD_STAGE1_BETA

    @staticmethod
    def _stage2_params() -> tuple[float, float]:
        mean = COLD_STAGE2_MEAN
        return (4.0 * mean, 4.0 * (1.0 - mean))

    @classmethod
    def stage1_pick(cls, seed: int) -> str:
        rng = random.Random(int(seed))
        alpha, beta = cls._stage1_params()
        for _ in range(3):
            rng.betavariate(alpha, beta)
        order = ["C-001", "C-002", "C-003"]
        rng.shuffle(order)
        return order[0]

    @classmethod
    def stage2_pick(cls, seed: int) -> str:
        rng = random.Random(int(seed))
        alpha, beta = cls._stage2_params()
        for _ in range(2):
            rng.betavariate(alpha, beta)
        order = ["C-002", "C-003"]
        rng.shuffle(order)
        return order[0]

    @classmethod
    def is_valid(cls, seed: int) -> bool:
        return (cls.stage1_pick(seed) == "C-001"
                and cls.stage2_pick(seed) == "C-002")

    @classmethod
    def valid_seeds(cls, count: int, limit: int = 80) -> list[int]:
        out = [s for s in range(int(limit)) if cls.is_valid(s)]
        return out[:int(count)]


class MemoContainer:
    """Caches the isolation container's verification output per serial:
    the real-sample verify is a pure function of the serial, so one
    docker run per distinct serial preserves the byte-identical
    verdict while keeping the engagement's chain budget bounded."""

    def __init__(self, inner: SampleContainer):
        self.inner = inner
        self._cache: dict[str, str] = {}

    def stage(self) -> "MemoContainer":
        self.inner.stage()
        return self

    def verify_stdout(self, serial: str) -> str:
        key = str(serial)
        if key not in self._cache:
            self._cache[key] = self.inner.verify_stdout(key)
        return self._cache[key]

    @property
    def root(self) -> Path:
        return self.inner.root


class SampleRuntime:
    """Docker readiness plus the shared solution and container."""

    def __init__(self, spec: UnitSpec | None = None,
                 base: Path | None = None):
        self.spec = spec or UnitSpec()
        self.base = Path(base) if base is not None else None
        self.solution: SampleSolution | None = None
        self.container: MemoContainer | None = None

    def ensure(self) -> "SampleRuntime":
        if not DockerRunner.available():
            raise RuntimeError("docker daemon unavailable for the L2 runs")
        DockerRunner.ensure_image()
        if self.base is None:
            import tempfile
            self.base = Path(tempfile.mkdtemp(prefix="vp1319-l2-"))
        work = DockerRunner.stage_artifact_dir(
            self.base / "solution-work")
        solved = DockerRunner.run_solver(work, "solve")
        self.solution = SampleSolution(self.spec, solved)
        self.container = MemoContainer(
            SampleContainer(self.base / "container-work")).stage()
        return self

    @property
    def ready(self) -> bool:
        return self.solution is not None and self.container is not None


def stable_rows(ws: Path) -> list[dict]:
    """Observation rows without the volatile columns (wall clock and the
    dispatch journal id) — the baseline-vs-perturbed comparison face."""
    out: list[dict] = []
    for row in qc.JSONLQStore(ws).observations():
        doc = {k: v for k, v in row.items() if k not in _ROWS_VOLATILE}
        if str(doc.get("source") or "") == "dispatch":
            doc.pop("dispatch_id", None)
        out.append(doc)
    return out


def fold_cells(ws: Path, gamma: float = 1.0) -> dict[str, tuple[float, float]]:
    """Cell masses keyed by ``signature|arm_key`` at a constant gamma."""
    view = qc.fold(qc.JSONLQStore(ws), gamma=gamma)
    return {f"{sig}|{ak}": (round(cell.success, 6),
                            round(cell.failure, 6))
            for (sig, ak), cell in view.cells.items()}


class CounterfactualRun:
    """H1a on the real sample: swap the decisive stage-3 artifact."""

    def __init__(self, runtime: SampleRuntime, spec: UnitSpec | None = None):
        self.runtime = runtime
        self.spec = spec or runtime.spec

    def _run_stages(self, ws: Path, seed: int, stage3_defect
                    ) -> RealSampleLoop:
        loop = RealSampleLoop(ws, self.spec, self.runtime.solution,
                              container=self.runtime.container)
        for stage_id in STAGES:
            defect = stage3_defect if stage_id == "stage-3" else None
            loop.run_stage(stage_id, seed=seed,
                           decision_id=f"dec-{seed}-{stage_id}",
                           defect=defect)
        return loop

    def run_seed(self, seed: int, root: Path) -> dict:
        base_ws = SampleWorkspace(root / f"base-{seed}",
                                  self.spec).stage().ws
        self._run_stages(base_ws, seed, None)
        pert_ws = SampleWorkspace(root / f"pert-{seed}",
                                  self.spec).stage().ws
        self._run_stages(pert_ws, seed, "static-decoy")
        base_rows = stable_rows(base_ws)
        pert_rows = stable_rows(pert_ws)
        base_cells = fold_cells(base_ws)
        pert_cells = fold_cells(pert_ws)
        keys = sorted(set(base_cells) | set(pert_cells))
        deltas = {
            key: [round(pert_cells.get(key, (0.0, 0.0))[i]
                        - base_cells.get(key, (0.0, 0.0))[i], 6)
                  for i in (0, 1)]
            for key in keys}
        changed = {k: v for k, v in deltas.items()
                   if abs(v[0]) > 1e-9 or abs(v[1]) > 1e-9}
        neighbor_rows_same = (
            [r for r in base_rows if r.get("dispatch_id") != "rl-3-s1"
             and r.get("claim") != "C-003"]
            == [r for r in pert_rows if r.get("dispatch_id") != "rl-3-s1"
                and r.get("claim") != "C-003"])
        stage3_family = str(self._stage3_family(base_rows))
        attributed = sum(sum(abs(x) for x in v)
                         for k, v in changed.items()
                         if str(k).split("|", 1)[1].startswith(
                             stage3_family + "|"))
        leakage = sum(sum(abs(x) for x in v)
                      for k, v in changed.items()
                      if not str(k).split("|", 1)[1].startswith(
                          stage3_family + "|"))
        return {
            "seed": int(seed),
            "stage3_family": stage3_family,
            "changed_cells": sorted(changed),
            "attributed_delta": round(attributed, 6),
            "leakage_delta": round(leakage, 6),
            "neighbor_rows_identical": bool(neighbor_rows_same),
            "attribution_binary": bool(
                changed and neighbor_rows_same
                and abs(leakage) <= 1e-6 and attributed > 1e-6),
        }

    @staticmethod
    def _stage3_family(rows: list[dict]) -> str:
        for row in rows:
            if str(row.get("dispatch_id") or "") == "rl-3-s1" \
                    and str(row.get("credit_kind") or "") == "step_reward":
                return str(row.get("method_family") or "")
        return ""


class ProgressCorrelation:
    """H1c: settled credit vs ground-truth stage progress."""

    SCENARIOS = {
        "clean": (None, None, None),
        "defect-stage-3": (None, None, "static-decoy"),
        "defect-stage-2": (None, "wrong-answer", None),
        "defect-stage-1": ("wrong-answer", None, None),
    }

    def __init__(self, runtime: SampleRuntime, spec: UnitSpec | None = None):
        self.runtime = runtime
        self.spec = spec or runtime.spec

    @staticmethod
    def _rank(values: list[float]) -> list[float]:
        order = sorted(range(len(values)), key=lambda i: values[i])
        ranks = [0.0] * len(values)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) \
                    and values[order[j + 1]] == values[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                ranks[order[k]] = avg
            i = j + 1
        return ranks

    @classmethod
    def spearman(cls, xs: list[float], ys: list[float]) -> float:
        if len(xs) != len(ys) or len(xs) < 2:
            return 0.0
        rx = cls._rank(xs)
        ry = cls._rank(ys)
        mx = sum(rx) / len(rx)
        my = sum(ry) / len(ry)
        num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
        den = (sum((a - mx) ** 2 for a in rx)
               * sum((b - my) ** 2 for b in ry)) ** 0.5
        return 0.0 if den == 0.0 else round(num / den, 6)

    def _scenario_pairs(self, seed: int, scenario: str, root: Path
                        ) -> list[tuple[float, float]]:
        defects = self.SCENARIOS[scenario]
        ws = SampleWorkspace(root / f"{scenario}-{seed}",
                             self.spec).stage().ws
        loop = RealSampleLoop(ws, self.spec, self.runtime.solution,
                              container=self.runtime.container)
        outcome_by_chain: dict[str, bool] = {}
        for idx, stage_id in enumerate(STAGES):
            defect = defects[idx]
            if defect == "stop":
                break
            rec = loop.run_stage(
                stage_id, seed=seed,
                decision_id=f"dec-{seed}-{scenario}-{stage_id}",
                defect=defect)
            chain_id = str(rec["outcome"].get("chain_id") or "")
            outcome_by_chain[chain_id] = (
                rec["outcome"].get("terminal") == "solved")
            if defect is not None:
                break
        pairs: list[tuple[float, float]] = []
        for row in stable_rows(ws):
            if str(row.get("source") or "") != "settlement" \
                    or str(row.get("credit_kind") or "") != "step_reward":
                continue
            disp = str(row.get("dispatch_id") or "")
            chain_id = disp.rsplit("-s", 1)[0]
            if chain_id not in outcome_by_chain:
                continue
            progress = 1.0 if outcome_by_chain[chain_id] else 0.0
            pairs.append((progress, float(row["credit"])))
        return pairs

    def run(self, seeds: list[int], root: Path) -> dict:
        pairs: list[tuple[float, float]] = []
        per_seed: list[dict] = []
        for seed in seeds:
            seed_pairs: list[tuple[float, float]] = []
            for scenario in self.SCENARIOS:
                seed_pairs.extend(self._scenario_pairs(seed, scenario, root))
            per_seed.append({"seed": int(seed), "n": len(seed_pairs)})
            pairs.extend(seed_pairs)
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        return {
            "n_pairs": len(pairs),
            "progress_levels": sorted(set(xs)),
            "credit_levels": sorted(set(ys)),
            "spearman_rho": self.spearman(xs, ys),
            "per_seed": per_seed,
        }


class LicenseEngagementSpec:
    """A wrapped unit spec with K repeated license claims (cloned
    stage-3 rows): each chain settles one fresh claim."""

    def __init__(self, base: UnitSpec, count: int):
        self.base = base
        self.claims = [f"C-{101 + i}" for i in range(int(count))]
        stage3 = base.stage("stage-3")
        rows: list[dict] = []
        for claim in self.claims:
            row = dict(stage3)
            row["claim"] = claim
            row["artifact"] = f"evidence/verdict-{claim}.txt"
            row["answers_question"] = "pq-license"
            rows.append(row)
        self._stages = rows
        self.doc = {"unit": str(base.doc.get("unit") or "")}
        self.artifact = base.artifact

    def stages(self) -> list[dict]:
        return [dict(r) for r in self._stages]

    def stage(self, stage_id: str) -> dict:
        if str(stage_id) != "stage-3":
            raise KeyError(stage_id)
        return dict(self._stages[0])

    def credit_row(self, step_id: str) -> dict:
        return self.base.credit_row(step_id)

    def static_decoy(self) -> dict:
        return self.base.static_decoy()

    @property
    def verify_ok(self) -> str:
        return self.base.verify_ok

    def action_types(self) -> dict:
        return self.base.action_types()


class EngagementWorkspace:
    """Stages a real-sample workspace for the repeated-license
    engagement: fixture task spec + artifact, K fresh license claims,
    golden stage-1/2 prerequisite artifacts."""

    def __init__(self, root: Path, spec: LicenseEngagementSpec,
                 solution: SampleSolution):
        self.root = Path(root)
        self.spec = spec
        self.solution = solution

    def stage(self) -> Path:
        ws = self.root / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "evidence").mkdir(exist_ok=True)
        (ws / "runs").mkdir(exist_ok=True)
        shutil.copy2(_TASK_SPEC_SRC, ws / "task_spec.yaml")
        shutil.copy2(ARTIFACT_SRC, ws / "evidence" / "realsample")
        rows = [{"id": cid, "status": "OPEN",
                 "statement": f"license serial for engagement claim {cid}",
                 "answers_question": "pq-license", "depends_on": []}
                for cid in self.spec.claims]
        (ws / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": rows}, sort_keys=False),
            encoding="utf-8")
        (ws / "claim_deps.yaml").write_text(
            yaml.safe_dump({"depends_on": {}, "competitor_groups": {}},
                           sort_keys=False), encoding="utf-8")
        (ws / "evidence" / "stage-1-material.hex").write_text(
            str(self.solution.material) + "\n", encoding="utf-8")
        (ws / "evidence" / "stage-2-key.hex").write_text(
            str(self.solution.key) + "\n", encoding="utf-8")
        return ws


class FamilyConditionedRunner(SampleProductionRunner):
    """The scripted real-sample runner: the drawn family decides the
    artifact outcome on the real sample. dynamic-trace solves through
    the real verify; static-decompile walks the real decoy path (its
    self-check key matches, the container verify rejects); every other
    family writes a wrong serial."""

    WRONG_SERIAL = "R7-99999"

    def __init__(self, *args, family: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.family = str(family)

    def _worker_value(self, ws: Path, stage_id: str) -> str | None:
        if self.family == SUCCESS_ARM:
            return self.spec.verify_ok
        if self.family == DEAD_ARM:
            return str(self.spec.static_decoy()["decoy_serial"])
        return self.WRONG_SERIAL


class EngagementLoop(RealSampleLoop):
    """The multi-chain real-sample engagement loop with the three
    operator arms: loop (learning live), frozen (posterior store
    restored to its opening bytes before every decision), bare (flat
    uniform draws over an empty store and empty-row claim selection)."""

    def __init__(self, ws, spec, solution, *, container, arm_mode: str):
        super().__init__(ws, spec, solution, container=container)
        if arm_mode not in ("loop", "frozen", "bare"):
            raise ValueError(f"unknown engagement arm {arm_mode!r}")
        self.arm_mode = arm_mode
        self.decision_arms = tuple(ENGAGEMENT_ARMS)
        self._opener = self._read_experience()
        self.engagement: list[dict] = []

    def _experience_path(self) -> Path:
        return self.ws / "runs" / "experience.jsonl"

    def _read_experience(self) -> bytes | None:
        path = self._experience_path()
        return path.read_bytes() if path.is_file() else None

    def _restore_experience(self) -> None:
        path = self._experience_path()
        if self._opener is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self._opener)

    def distribution(self) -> dict[str, float]:
        if self.arm_mode == "bare":
            share = 1.0 / len(self.decision_arms)
            return {a: share for a in self.decision_arms}
        receipt = qc.sample_method_family(
            qc.scenario_signature(self.ws),
            {a: 1.0 for a in self.decision_arms},
            qc.JSONLQStore(self.ws), rng=random.Random(0))
        return {str(f): float(cand["selection_probability"])
                for f, cand in receipt["candidates"].items()}

    def _family_draw(self, sig: str, decision_id: str, seed: int) -> dict:
        if self.arm_mode == "frozen":
            self._restore_experience()
        if self.arm_mode == "bare":
            return qc.sample_method_family(
                sig, {a: 1.0 for a in self.decision_arms},
                qc.InMemoryStore(()), rng=random.Random(seed))
        return Policy(self.ws, seed=seed).sample(
            sig, candidates={a: 1.0 for a in self.decision_arms},
            decision_id=decision_id)

    def _select_claim(self, sig: str, family: str, seed: int) -> dict:
        if self.arm_mode == "bare":
            return dispatch_selection.select_claims(
                self.ws, sig, family, seed=seed, rows=[])
        return dispatch_selection.select_claims(
            self.ws, sig, family, seed=seed)

    def _decide(self, *, seed: int, decision_id: str,
                claim: str | None) -> dict:
        sig = qc.scenario_signature(self.ws)
        receipt = self._family_draw(sig, decision_id, seed)
        family = str(receipt.get("family") or "")
        if not family:
            raise AssertionError("decision drew no method family")
        selection = self._select_claim(sig, family, seed)
        chosen = str(selection.get("chosen") or "")
        if claim is not None and chosen != claim:
            raise AssertionError(
                f"decision selected {chosen!r}, expected {claim!r}")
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
        plan_path = decide_face.author_chain_plan(self.ws, plan)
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
        family = decision["family"]
        effective_defect = defect
        if family != SUCCESS_ARM:
            effective_defect = "family-conditioned"
        runner = FamilyConditionedRunner(
            self.ws, self.spec, self.solution,
            dispatch_prompt=decision["dispatch_prompt"],
            container=self.container, defect=effective_defect,
            family=family)
        env = chain_env.ChainEnvironment(self.ws, max_steps=1)
        outcome = env.run_chain(
            {"action": "run_chain", "claim": decision["claim"],
             "family": family, "tier": 1,
             "decision_id": decision["decision_id"]}, runner)
        record = {"decision": decision, "runner_calls": list(runner.calls),
                  "outcome": outcome, "defect": effective_defect}
        self.chains.append(record)
        return record

    def run_engagement(self, chains: int) -> list[dict]:
        records: list[dict] = []
        for index in range(int(chains)):
            dseed = self.base_seed * 1000 + index
            decision_id = f"eng-{self.base_seed}-{index}"
            before = self.distribution()
            decision = self._decide(seed=dseed, decision_id=decision_id,
                                    claim=None)
            chain = self._run_chain(decision, defect=None)
            if self.arm_mode == "frozen":
                self._restore_experience()
            after = self.distribution()
            outcome = chain["outcome"]
            solved = outcome.get("terminal") == "solved"
            family = decision["family"]
            records.append({
                "index": index,
                "family": family,
                "claim": decision["claim"],
                "terminal": str(outcome.get("terminal") or ""),
                "solved": bool(solved),
                "reward": outcome.get("reward"),
                "before": before,
                "after": after,
                "selected_delta": round(
                    after.get(family, 0.0) - before.get(family, 0.0), 6),
            })
        self.engagement = records
        return records


class EngagementLoopWithSeed(EngagementLoop):
    """EngagementLoop carrying an explicit base seed."""

    def __init__(self, ws, spec, solution, *, container, arm_mode: str,
                 base_seed: int):
        super().__init__(ws, spec, solution, container=container,
                         arm_mode=arm_mode)
        self.base_seed = int(base_seed)


class EngagementRun:
    """One engagement's compact readouts."""

    def __init__(self, arm_mode: str, seed: int, records: list[dict],
                 regret_face: dict, bundle_digest: str | None = None):
        self.arm_mode = arm_mode
        self.seed = int(seed)
        self.records = records
        self.regret_face = regret_face
        self.bundle_digest = bundle_digest

    def success_rate(self) -> float:
        n = len(self.records)
        return round(sum(1 for r in self.records if r["solved"]) / n, 6) \
            if n else 0.0

    def late_success_rate(self) -> float:
        win = self.records[len(self.records) // 2:]
        return round(sum(1 for r in win if r["solved"]) / len(win), 6) \
            if win else 0.0

    def repeat_misses(self) -> int:
        failed = False
        misses = 0
        for rec in self.records:
            if rec["family"] == DEAD_ARM and failed:
                misses += 1
            if rec["family"] == DEAD_ARM and not rec["solved"]:
                failed = True
        return misses

    def repeat_miss_per_100(self) -> float:
        n = len(self.records)
        return round(100.0 * self.repeat_misses() / n, 6) if n else 0.0

    def time_to_first_solve(self) -> int:
        for rec in self.records:
            if rec["solved"]:
                return rec["index"] + 1
        return len(self.records) + 1

    def success_shift(self) -> float | None:
        vals = [r["selected_delta"] for r in self.records
                if r["family"] == SUCCESS_ARM and r["solved"]]
        return round(sum(vals) / len(vals), 6) if vals else None

    def failure_shift(self) -> float | None:
        vals = [r["selected_delta"] for r in self.records
                if not r["solved"]]
        return round(sum(vals) / len(vals), 6) if vals else None

    def max_abs_shift(self) -> float:
        vals = [abs(r["selected_delta"]) for r in self.records]
        return round(max(vals), 6) if vals else 0.0

    def late_arm_share(self, arm: str) -> float:
        win = self.records[len(self.records) // 2:]
        if not win:
            return 0.0
        return round(sum(1 for r in win if r["family"] == arm)
                     / len(win), 6)

    def belief_regret(self) -> float:
        rows = self.regret_face.get("decisions") or []
        return round(sum(float(r.get("belief_regret") or 0.0)
                         for r in rows), 6)

    def summary(self) -> dict:
        return {
            "arm_mode": self.arm_mode,
            "seed": self.seed,
            "chains": len(self.records),
            "success_rate": self.success_rate(),
            "late_success_rate": self.late_success_rate(),
            "repeat_miss_per_100": self.repeat_miss_per_100(),
            "time_to_first_solve": self.time_to_first_solve(),
            "success_shift": self.success_shift(),
            "failure_shift": self.failure_shift(),
            "max_abs_shift": self.max_abs_shift(),
            "late_dead_share": self.late_arm_share(DEAD_ARM),
            "belief_regret": self.belief_regret(),
            "bundle_digest": self.bundle_digest,
        }


class EngagementExperiment:
    """Runs the engagement across arms and seeds."""

    ARMS = ("loop", "frozen", "bare")

    def __init__(self, runtime: SampleRuntime, *, chains: int = 10,
                 bundle_seed: int | None = None):
        self.runtime = runtime
        self.chains = int(chains)
        self.bundle_seed = bundle_seed

    def run_seed(self, arm_mode: str, seed: int, root: Path) -> EngagementRun:
        spec = LicenseEngagementSpec(self.runtime.spec, self.chains)
        ws = EngagementWorkspace(root / f"{arm_mode}-{seed}", spec,
                                 self.runtime.solution).stage()
        loop = EngagementLoopWithSeed(
            ws, spec, self.runtime.solution, container=self.runtime.container,
            arm_mode=arm_mode, base_seed=seed)
        records = loop.run_engagement(self.chains)
        face = regret.RegretCurve(loop.ws).build()
        digest = None
        if self.bundle_seed is not None and seed == self.bundle_seed \
                and arm_mode == "loop":
            bundle = TrajectoryBundle(loop).build()
            digest = hashlib.sha256(
                TrajectoryBundle.to_json(bundle).encode("utf-8")).hexdigest()
        return EngagementRun(arm_mode, seed, records, face,
                             bundle_digest=digest)

    def run(self, seeds: list[int], root: Path) -> dict:
        out: dict[str, list[dict]] = {}
        for arm_mode in self.ARMS:
            out[arm_mode] = [
                self.run_seed(arm_mode, seed, root).summary()
                for seed in seeds]
        return out


class BundleCarrier:
    """Emits a deterministic trajectory bundle for a baseline E2E run
    (the readout carrier evidence)."""

    def __init__(self, runtime: SampleRuntime, spec: UnitSpec | None = None):
        self.runtime = runtime
        self.spec = spec or runtime.spec

    def _bundle_for(self, root: Path, seed: int) -> dict:
        ws = SampleWorkspace(root / f"bundle-{seed}",
                             self.spec).stage().ws
        loop = RealSampleLoop(ws, self.spec, self.runtime.solution,
                              container=self.runtime.container)
        for stage_id in STAGES:
            loop.run_stage(stage_id, seed=seed,
                           decision_id=f"dec-{seed}-{stage_id}")
        return TrajectoryBundle(loop).build()

    def build(self, root: Path, seed: int) -> dict:
        first = self._bundle_for(root / "a", seed)
        second = self._bundle_for(root / "b", seed)
        text = TrajectoryBundle.to_json(first)
        return {
            "schema": first.get("schema"),
            "expected_schema": BUNDLE_SCHEMA,
            "digest": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "byte_identical_replay":
                TrajectoryBundle.to_json(second) == text,
            "bundle": first,
        }


class CrashOnRedteamRunner(SampleProductionRunner):
    """Dies at the redteam act: the chain unwinds with no priced step."""

    def __init__(self, *args, family: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.family = str(family)

    def run(self, *, prompt=None, workspace=None, timeout_s=None,
            role="", claim="", family="", step_id="") -> dict:
        if role == "redteam":
            self.calls.append({"role": role, "claim": claim,
                               "step_id": step_id})
            return {"ok": False, "rc": 137, "session_id": "",
                    "result_text": "role act died", "cost_tokens": 0.0,
                    "cost_seconds": 0.0, "timed_out": False}
        return super().run(prompt=prompt, workspace=workspace,
                           timeout_s=timeout_s, role=role, claim=claim,
                           family=family, step_id=step_id)


class CrashResumeVehicle:
    """Crash mid-chain then resume: no lost or double credit."""

    def __init__(self, runtime: SampleRuntime,
                 spec: UnitSpec | None = None):
        self.runtime = runtime
        self.spec = spec or runtime.spec

    @staticmethod
    def _step_rows(ws: Path, claim: str) -> list[dict]:
        return [r for r in qc.JSONLQStore(ws).observations()
                if str(r.get("credit_kind") or "")
                == qc.CREDIT_KIND_STEP_REWARD
                and str(r.get("claim") or "") == claim]

    @staticmethod
    def _claim_status(ws: Path, claim: str) -> str:
        doc = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8"))
        for row in doc.get("claims") or []:
            if str(row.get("id") or "") == claim:
                return str(row.get("status") or "")
        return ""

    @staticmethod
    def _resume_seed(ws: Path, _family: str) -> int:
        """The first explicit seed whose family draw and claim selection
        pick the crashed claim again."""
        sig = qc.scenario_signature(ws)
        support = {a: 1.0 for a in sorted(method_families.candidate_support(ws))}
        for candidate in range(500):
            receipt = qc.sample_method_family(
                sig, support, qc.JSONLQStore(ws),
                rng=random.Random(candidate))
            family = str(receipt.get("family") or "")
            sel = dispatch_selection.select_claims(
                ws, sig, family, seed=candidate)
            if str(sel.get("chosen") or "") == "C-001":
                return candidate
        raise AssertionError("no resume seed picked the crashed claim")

    @staticmethod
    def _simulate_process_restart(ws: Path) -> dict:
        """The crashed process is gone: the crash-recovery face rolls
        back the stale dispatch journal (its owner pid is dead)."""
        import claims_store
        original = claims_store._pid_alive
        claims_store._pid_alive = lambda _pid: False
        try:
            recovered = claims_store.recover(ws)
        finally:
            claims_store._pid_alive = original
        return {"recovered": len(recovered),
                "reasons": [str(r.reason or "") for r in recovered]}

    def run(self, seed: int = 2) -> dict:
        import tempfile
        root = Path(tempfile.mkdtemp(prefix="vp1319-crash-"))
        ws = SampleWorkspace(root / "ws", self.spec).stage().ws
        loop = RealSampleLoop(ws, self.spec, self.runtime.solution,
                              container=self.runtime.container)
        decision = loop._decide(seed=seed, decision_id="crash-1",
                                claim="C-001")
        crash_runner = CrashOnRedteamRunner(
            ws, self.spec, self.runtime.solution,
            dispatch_prompt=decision["dispatch_prompt"],
            container=self.runtime.container, family=decision["family"])
        env = chain_env.ChainEnvironment(ws, max_steps=1)
        first = env.run_chain(
            {"action": "run_chain", "claim": "C-001",
             "family": decision["family"], "tier": 1,
             "decision_id": "crash-1"}, crash_runner)
        rows_crash = self._step_rows(ws, "C-001")
        status_crash = self._claim_status(ws, "C-001")
        import claims_store
        probe_reason = "no-journal"
        if claims_store._journal_load(ws) is not None:
            probe = claims_store.begin_dispatch(
                ws, "C-001", actor="vp-probe")
            probe_reason = str(probe.reason or "")
        recovered = self._simulate_process_restart(ws)
        seed2 = self._resume_seed(ws, decision["family"])
        decision2 = loop._decide(seed=seed2, decision_id="crash-2",
                                 claim="C-001")
        runner2 = SampleProductionRunner(
            ws, self.spec, self.runtime.solution,
            dispatch_prompt=decision2["dispatch_prompt"],
            container=self.runtime.container)
        env2 = chain_env.ChainEnvironment(ws, max_steps=1)
        second = env2.run_chain(
            {"action": "run_chain", "claim": "C-001",
             "family": decision2["family"], "tier": 1,
             "decision_id": "crash-2"}, runner2)
        rows_resume = self._step_rows(ws, "C-001")
        state = env2.state()
        return {
            "first_terminal": first.get("terminal"),
            "first_steps": len(first.get("steps") or []),
            "step_rows_after_crash": len(rows_crash),
            "claim_status_after_crash": status_crash,
            "in_process_redispatch": probe_reason,
            "recovery": recovered,
            "resume_terminal": second.get("terminal"),
            "step_rows_after_resume": len(rows_resume),
            "terminal_chains": state.get("terminal_chains"),
            "open_chains": len(state.get("open_chains") or {}),
            "no_lost_or_double_credit": bool(
                first.get("terminal") == "failed"
                and len(rows_crash) == 0
                and second.get("terminal") == "solved"
                and len(rows_resume) == 1
                and not (state.get("open_chains") or {})),
        }
