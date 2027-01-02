# -*- coding: utf-8 -*-
"""L1 scripted arena and shared primitives for the value-proof program.

The arena is a deterministic known-truth world over the shipped learning
faces: the policy family draw (``Policy.sample``), the claim selection
law (``dispatch_selection.select_claims``), the settlement reward image
(``reward_signal.compute_reward``), the single posterior store
(``q_cells.observe_step_reward``), the receipt ledger and the regret
curve (``regret.RegretCurve``).

Ground truth (pre-registered): three claims with success probabilities
``claim_p`` and three method families with ``arm_p``; one decision draws
the family, then the claim, then settles one step whose success chance
is the product ``claim_p * arm_p``. Reward rail: success completes 1.0,
failure completes 0.0, both priced at the E2E role cost (3000 tokens,
3.0 seconds) through ``reward_signal.compute_reward``.

Classes:
  Preregistration   the committed pre-registration file loader
  Bootstrap         seeded percentile bootstrap over seeds
  ArenaTruth        the world's ground-truth probabilities and cost
  SwitchState       the ablation switches plus fault-injection knobs
  L1Arena           one scripted run for (seed, switch state)
  ArenaRun          the run's per-decision records and summary metrics
"""
from __future__ import annotations

import hashlib
import math
import random
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rlvr import dispatch_selection as ds  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import reward_signal as rs  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr.policy import Policy  # noqa: E402

PREREG_REL = Path("tests") / "fixtures" / "valueproof-1319" / "preregistration.yaml"
RESULTS_SCHEMA = "value-proof-results/1"
ARENA_TASK_SPEC = (
    "family: native-signature\n"
    "lane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n"
    "  dynamic_re: allowed\n"
    "primary_questions:\n"
    "  - id: PQ1\n"
    "    q: derive the result\n"
    "    candidates: [dynamic-trace, hypothesis-falsification, "
    "static-decompile]\n"
)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_rng(tag: str) -> random.Random:
    """A seeded rng keyed by a stable string (no wall clock, no hash
    randomisation)."""
    return random.Random(int(sha256_text(tag)[:16], 16))


def round6(value: float | None) -> float | None:
    return None if value is None else round(float(value), 6)


class Preregistration:
    """The committed pre-registration document (predictions, thresholds,
    expected directions, falsifiers)."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path is not None else ROOT / PREREG_REL
        self.doc = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        if not isinstance(self.doc, dict) or self.doc.get("schema") != (
                "value-proof-preregistration/1"):
            raise ValueError(f"{self.path}: not a value-proof pre-registration")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()

    def section(self, *keys: str) -> Any:
        node: Any = self.doc
        for key in keys:
            if not isinstance(node, Mapping) or key not in node:
                raise KeyError(f"preregistration: missing {'.'.join(keys)}")
            node = node[key]
        return node

    def threshold(self, hypothesis: str, name: str) -> Any:
        return self.section("thresholds", hypothesis, name)

    def seeds(self, name: str) -> list[int]:
        return [int(s) for s in self.section("seeds", name)]

    def l1_truth(self) -> "ArenaTruth":
        world = self.section("world")
        return ArenaTruth(
            claims={str(k): float(v) for k, v in world["claims"].items()},
            arms={str(k): float(v) for k, v in world["arms"].items()},
            dead_arm=str(world["dead_arm"]),
            cost_tokens=float(world["cost_tokens"]),
            cost_seconds=float(world["cost_seconds"]),
        )


class Bootstrap:
    """Seeded percentile bootstrap over the seed axis."""

    def __init__(self, resamples: int, seed: int, ci: float = 0.95):
        self.resamples = int(resamples)
        self.seed = int(seed)
        self.ci = float(ci)

    def _rng(self, tag: str) -> random.Random:
        return stable_rng(f"bootstrap:{self.seed}:{tag}")

    def mean_ci(self, values: list[float], *, tag: str = "") -> dict:
        """Percentile CI of the mean over resampled seeds."""
        vals = [float(v) for v in values]
        if not vals:
            return {"mean": None, "lo": None, "hi": None, "n": 0}
        rng = self._rng(tag)
        n = len(vals)
        means = sorted(
            sum(vals[rng.randrange(n)] for _ in range(n)) / n
            for _ in range(self.resamples))
        alpha = (1.0 - self.ci) / 2.0
        return {
            "mean": round6(sum(vals) / n),
            "lo": round6(means[int(alpha * (self.resamples - 1))]),
            "hi": round6(means[int((1.0 - alpha) * (self.resamples - 1))]),
            "n": n,
        }

    def stat_ci(self, values: list[float], *, tag: str = "") -> dict:
        """Percentile CI of a per-seed statistic (paired values)."""
        return self.mean_ci(values, tag=tag)

    def excludes_zero_positive(self, ci: Mapping) -> bool:
        return ci["lo"] is not None and float(ci["lo"]) > 0.0

    def excludes_zero_negative(self, ci: Mapping) -> bool:
        return ci["hi"] is not None and float(ci["hi"]) < 0.0

    def includes_zero(self, ci: Mapping) -> bool:
        return (ci["lo"] is not None and ci["hi"] is not None
                and float(ci["lo"]) <= 0.0 <= float(ci["hi"]))


@dataclass(frozen=True)
class ArenaTruth:
    """The scripted world's ground truth (pre-registered)."""
    claims: Mapping[str, float]
    arms: Mapping[str, float]
    dead_arm: str
    cost_tokens: float
    cost_seconds: float

    @property
    def claim_ids(self) -> tuple[str, ...]:
        return tuple(self.claims)

    @property
    def arm_ids(self) -> tuple[str, ...]:
        return tuple(self.arms)

    def success_prob(self, claim: str, family: str) -> float:
        return float(self.claims[claim]) * float(self.arms[family])

    def r_success(self) -> float:
        return rs.compute_reward(1.0, 0.0, self.cost_tokens,
                                 self.cost_seconds)

    def r_failure(self) -> float:
        return rs.compute_reward(0.0, 0.0, self.cost_tokens,
                                 self.cost_seconds)

    def expected_image(self, claim: str, family: str) -> float:
        p = self.success_prob(claim, family)
        img_ok = (self.r_success() + 1.0) / 3.0
        img_fail = (self.r_failure() + 1.0) / 3.0
        return p * img_ok + (1.0 - p) * img_fail


@dataclass(frozen=True)
class SwitchState:
    """The 2^3 mechanism switches plus fault-injection knobs."""
    credit: bool = True
    reward: bool = True
    regret: bool = True
    credit_eps: float = 0.0
    credit_mode: str = "family"
    reward_flip_eta: float = 0.0
    reward_attenuation: float = 1.0
    delay: int = 0
    injected_claim: str | None = None
    injected_rows: int = 0
    injected_all_families: bool = False
    injected_r: float | None = None
    flip_at: int | None = None
    arm_truth_after: tuple[Mapping[str, float], ...] = ()
    gamma: float | None = None
    drop_receipts: tuple[int, ...] = ()

    @classmethod
    def from_bits(cls, bits: str, **overrides) -> "SwitchState":
        if len(bits) != 3 or any(c not in "01" for c in bits):
            raise ValueError(f"switch bits must be CRG 0/1, got {bits!r}")
        credit, reward, regret = (c == "1" for c in bits)
        eps = 0.0 if credit else 1.0
        base = dict(credit=credit, reward=reward, regret=regret,
                    credit_eps=float(overrides.pop("credit_eps", eps)),
                    credit_mode=str(overrides.pop("credit_mode", "both")))
        base.update(overrides)
        return cls(**base)


@dataclass(frozen=True)
class DecisionRecord:
    index: int
    decision_id: str
    family: str
    claim: str
    ok: bool
    r_step: float
    mode: str | None = None
    belief_regret: float | None = None
    predicted_mean: float | None = None
    realized_p: float | None = None
    calibration_error: float | None = None
    true_regret: float | None = None
    operator_shift: float | None = None
    selected_delta: float | None = None


class L1Workspace:
    """The scripted arena's temporary workspace."""

    def __init__(self, base: Path, truth: ArenaTruth):
        self.base = Path(base)
        self.root = self.base / "ws"
        self.truth = truth

    def stage(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "runs").mkdir(exist_ok=True)
        rows = [{"id": c, "status": "OPEN", "answers_question": "PQ1"}
                for c in self.truth.claim_ids]
        (self.root / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": rows}), encoding="utf-8")
        (self.root / "task_spec.yaml").write_text(
            ARENA_TASK_SPEC, encoding="utf-8")
        (self.root / "claim_deps.yaml").write_text(
            yaml.safe_dump({"depends_on": {}, "competitor_groups": {}},
                           sort_keys=False), encoding="utf-8")
        priors.seed_intake_prior(self.root,
                                 families=list(self.truth.arm_ids))
        return self.root


class L1Arena:
    """One scripted run: the shipped posterior / selection / regret faces
    over a fresh temporary workspace."""

    def __init__(self, truth: ArenaTruth, *, bootstrap: Bootstrap | None = None):
        self.truth = truth
        self.bootstrap = bootstrap

    def run(self, seed: int, switch: SwitchState, decisions: int, *,
            track_shift: bool = False, tag: str = "") -> "ArenaRun":
        base = Path(tempfile.mkdtemp(prefix="vp1319-"))
        try:
            ws = L1Workspace(base, self.truth).stage()
            run = _ArenaDriver(self.truth, ws, seed, switch, decisions,
                               track_shift=track_shift, tag=tag).drive()
            return run
        finally:
            shutil.rmtree(base, ignore_errors=True)


class _ArenaDriver:
    """Drives one arena run over the shipped faces."""

    def __init__(self, truth: ArenaTruth, ws: Path, seed: int,
                 switch: SwitchState, decisions: int, *,
                 track_shift: bool, tag: str):
        self.truth = truth
        self.ws = Path(ws)
        self.seed = int(seed)
        self.switch = switch
        self.decisions = int(decisions)
        self.track_shift = bool(track_shift)
        self.tag = tag
        self.sig = qc.scenario_signature(self.ws)
        self.rows: list[DecisionRecord] = []
        self.receipts: list[dict] = []
        self.shifts: list[float | None] = []
        self.selected_deltas: list[float | None] = []
        self.queue: list[dict] = []

    # -------------------------------------------------- setup knobs

    def _inject_prior(self) -> None:
        switch = self.switch
        if not switch.injected_claim or switch.injected_rows <= 0:
            return
        families = list(self.truth.arm_ids) \
            if switch.injected_all_families else [self.truth.arm_ids[0]]
        credit = float(switch.injected_r) if switch.injected_r is not None \
            else self.truth.r_success()
        for family in families:
            for j in range(int(switch.injected_rows)):
                qc.observe_step_reward(
                    self.ws, self.sig,
                    qc.arm_key(family, "facts_snapshot", "none", 0),
                    credit,
                    dispatch_id=f"prior-{switch.injected_claim}-{family}-{j}",
                    claim=str(switch.injected_claim))

    # -------------------------------------------------- one decision

    def _family_truth(self, index: int) -> Mapping[str, float]:
        switch = self.switch
        if switch.flip_at is not None and index >= int(switch.flip_at) \
                and switch.arm_truth_after:
            return dict(switch.arm_truth_after[0])
        return dict(self.truth.arms)

    def _outcome(self, index: int, claim: str, family: str) -> tuple[bool, float]:
        arms = self._family_truth(index)
        p = float(self.truth.claims[claim]) * float(arms[family])
        ok = stable_rng(f"outcome:{self.tag}:{self.seed}:{index}").random() < p
        switch = self.switch
        observed_ok = ok
        if switch.reward_flip_eta > 0.0:
            flip = stable_rng(
                f"flip:{self.tag}:{self.seed}:{index}").random() \
                < switch.reward_flip_eta
            observed_ok = (not ok) if flip else ok
        completion = 1.0 if observed_ok else 0.0
        if observed_ok and switch.reward_attenuation != 1.0:
            completion *= float(switch.reward_attenuation)
        r = rs.compute_reward(completion, 0.0, self.truth.cost_tokens,
                              self.truth.cost_seconds)
        return ok, r

    def _misattribute(self, index: int, family: str, claim: str
                      ) -> tuple[str, str]:
        switch = self.switch
        if switch.credit_eps <= 0.0:
            return family, claim
        rng = stable_rng(f"attr:{self.tag}:{self.seed}:{index}")
        if rng.random() >= switch.credit_eps:
            return family, claim
        if switch.credit_mode in ("family", "both"):
            others = [a for a in self.truth.arm_ids if a != family]
            family = rng.choice(others)
        if switch.credit_mode in ("claim", "both"):
            other_claims = [c for c in self.truth.claim_ids if c != claim]
            claim = rng.choice(other_claims)
        return family, claim

    def _write_row(self, index: int, claim: str, family: str, r_step: float
                   ) -> None:
        row_family, row_claim = self._misattribute(index, family, claim)
        dispatch_id = f"d-{self.seed}-{index}"
        qc.observe_step_reward(
            self.ws, self.sig,
            qc.arm_key(row_family, "facts_snapshot", "none", 0),
            r_step, dispatch_id=dispatch_id, claim=row_claim)

    def _selection_probs(self) -> dict[str, float]:
        receipt = qc.sample_method_family(
            self.sig, {a: 1.0 for a in self.truth.arm_ids},
            qc.JSONLQStore(self.ws), rng=random.Random(0))
        return {str(f): float(cand["selection_probability"])
                for f, cand in receipt["candidates"].items()}

    def _measure_before(self) -> dict[str, float] | None:
        return self._selection_probs() if self.track_shift else None

    def _measure_after(self, before: dict[str, float] | None,
                       selected: str) -> tuple[float | None, float | None]:
        if before is None:
            return None, None
        after = self._selection_probs()
        delta = after[selected] - before[selected]
        tv = 0.5 * sum(abs(after[f] - before[f]) for f in after)
        return round6(tv), round6(delta)

    def _receipt_for(self, family: str, dseed: int, decision_id: str) -> dict:
        sel = ds.select_claims(self.ws, self.sig, family, seed=dseed)
        if decision_id not in self.switch.drop_receipts:
            regret.ReceiptLedger(self.ws).append(
                sel, decision_id=decision_id, seed=dseed)
        return sel

    # -------------------------------------------------- main loop

    def drive(self) -> "ArenaRun":
        self._inject_prior()
        switch = self.switch
        for index in range(self.decisions):
            before = self._measure_before()
            dseed = self.seed * 1000 + index
            decision_id = f"dec-{self.seed}-{index}"
            receipt = Policy(self.ws, seed=dseed,
                             gamma=switch.gamma).sample(
                self.sig, candidates={a: 1.0 for a in self.truth.arm_ids},
                decision_id=decision_id)
            family = str(receipt["family"])
            sel = self._receipt_for(family, dseed, decision_id)
            claim = str(sel.get("chosen") or "")
            ok, r_step = self._outcome(index, claim, family)
            rollout_chain.open(
                self.ws, claim, family, "dispatch", {},
                dispatch_id=f"d-{self.seed}-{index}", agent="fixture",
                decision_id=decision_id)
            self._settle_row(index, claim, family, r_step)
            tv, delta = self._measure_after(before, family)
            self.rows.append(self._decision_record(
                index, decision_id, family, claim, ok, r_step, tv, delta))
        self._flush_queue()
        return self._build_run()

    def _settle_row(self, index: int, claim: str, family: str,
                    r_step: float) -> None:
        switch = self.switch
        if not switch.reward:
            return
        if switch.delay > 0:
            self.queue.append({"index": index, "claim": claim,
                               "family": family, "r_step": r_step})
            due = index - switch.delay
            if due >= 0:
                entry = next(e for e in self.queue if e["index"] == due)
                self.queue.remove(entry)
                self._write_row(entry["index"], entry["claim"],
                                entry["family"], entry["r_step"])
            return
        self._write_row(index, claim, family, r_step)

    def _flush_queue(self) -> None:
        for entry in list(self.queue):
            self._write_row(entry["index"], entry["claim"],
                            entry["family"], entry["r_step"])
        self.queue.clear()

    # -------------------------------------------------- readouts

    def _decision_record(self, index: int, decision_id: str, family: str,
                         claim: str, ok: bool, r_step: float,
                         tv: float | None, delta: float | None
                         ) -> DecisionRecord:
        return DecisionRecord(
            index=index, decision_id=decision_id, family=family,
            claim=claim, ok=bool(ok), r_step=r_step,
            operator_shift=tv, selected_delta=delta)

    def _true_regret(self, claim: str, family: str) -> float:
        table = {c: self.truth.expected_image(c, family)
                 for c in self.truth.claim_ids}
        return round(max(table.values()) - table[claim], 6)

    def _build_run(self) -> "ArenaRun":
        curve = regret.RegretCurve(self.ws).build()
        by_id = {d["decision_id"]: d for d in curve["decisions"]}
        records: list[DecisionRecord] = []
        for row in self.rows:
            block = by_id.get(row.decision_id) or {}
            records.append(DecisionRecord(
                index=row.index, decision_id=row.decision_id,
                family=row.family, claim=row.claim, ok=row.ok,
                r_step=row.r_step, mode=block.get("mode"),
                belief_regret=block.get("belief_regret"),
                predicted_mean=block.get("predicted_mean"),
                realized_p=block.get("realized_p"),
                calibration_error=block.get("calibration_error"),
                true_regret=self._true_regret(row.claim, row.family),
                operator_shift=row.operator_shift,
                selected_delta=row.selected_delta))
        return ArenaRun(self.truth, self.switch, self.seed, records,
                        curve=curve, tag=self.tag)


class ArenaRun:
    """One arena run's records and readouts."""

    def __init__(self, truth: ArenaTruth, switch: SwitchState, seed: int,
                 records: list[DecisionRecord], *, curve: dict,
                 tag: str = ""):
        self.truth = truth
        self.switch = switch
        self.seed = int(seed)
        self.records = records
        self.curve = curve
        self.tag = tag

    # -------------------------------------------------- per-decision views

    def successes(self) -> list[bool]:
        return [r.ok for r in self.records]

    def late_window(self, size: int = 20) -> list[DecisionRecord]:
        return self.records[-int(size):] if self.records else []

    def early_window(self, size: int = 20) -> list[DecisionRecord]:
        return self.records[:int(size)]

    def half_windows(self) -> tuple[list[DecisionRecord], list[DecisionRecord]]:
        mid = len(self.records) // 2
        return self.records[:mid], self.records[mid:]

    def family_counts(self) -> dict[str, int]:
        out = {a: 0 for a in self.truth.arm_ids}
        for rec in self.records:
            out[rec.family] = out.get(rec.family, 0) + 1
        return out

    def claim_counts(self) -> dict[str, int]:
        out = {c: 0 for c in self.truth.claim_ids}
        for rec in self.records:
            out[rec.claim] = out.get(rec.claim, 0) + 1
        return out

    # -------------------------------------------------- scalar metrics

    def success_rate(self) -> float:
        n = len(self.records)
        return sum(1 for r in self.records if r.ok) / n if n else 0.0

    def late_success_rate(self) -> float:
        win = self.late_window()
        return sum(1 for r in win if r.ok) / len(win) if win else 0.0

    def repeat_misses(self) -> int:
        dead = self.truth.dead_arm
        failed = False
        misses = 0
        for rec in self.records:
            if rec.family == dead and failed:
                misses += 1
            if rec.family == dead and not rec.ok:
                failed = True
        return misses

    def repeat_miss_per_100(self) -> float:
        n = len(self.records)
        return 100.0 * self.repeat_misses() / n if n else 0.0

    def time_to_first_solve(self) -> int:
        for rec in self.records:
            if rec.ok:
                return rec.index + 1
        return len(self.records) + 1

    def belief_regrets(self) -> list[float]:
        return [float(r.belief_regret or 0.0) for r in self.records]

    def cumulative_belief_regret(self) -> float:
        return round6(sum(self.belief_regrets()))

    def _mean(self, values: list[float | None]) -> float | None:
        vals = [float(v) for v in values if v is not None]
        return round6(sum(vals) / len(vals)) if vals else None

    def mean_abs_calibration_error(self) -> float | None:
        return self._mean([None if r.calibration_error is None
                           else abs(r.calibration_error)
                           for r in self.records])

    def mean_signed_calibration_error(self) -> float | None:
        return self._mean([r.calibration_error for r in self.records])

    def early_belief_regret(self, size: int = 20) -> float | None:
        win = self.early_window(size)
        return self._mean([r.belief_regret for r in win])

    def late_belief_regret(self, size: int = 20) -> float | None:
        win = self.late_window(size)
        return self._mean([r.belief_regret for r in win])

    def early_true_regret(self, size: int = 20) -> float | None:
        win = self.early_window(size)
        return self._mean([r.true_regret for r in win])

    def late_true_regret(self, size: int = 20) -> float | None:
        win = self.late_window(size)
        return self._mean([r.true_regret for r in win])

    def oracle_gap(self) -> float:
        """Post-hoc best-arm gap over the method-family arms (the eval
        matrix ``regret_vs_best_arm`` shape): best family's realized mean
        reward minus the learner's mean reward over the run."""
        if not self.records:
            return 0.0
        overall = sum(r.r_step for r in self.records) / len(self.records)
        per_family: dict[str, list[float]] = {}
        for rec in self.records:
            per_family.setdefault(rec.family, []).append(rec.r_step)
        best = max(sum(v) / len(v) for v in per_family.values())
        return round6(best - overall)

    def summary(self) -> dict:
        early, late = self.half_windows()
        return {
            "seed": self.seed,
            "decisions": len(self.records),
            "success_rate": round6(self.success_rate()),
            "late_success_rate": round6(self.late_success_rate()),
            "repeat_miss_per_100": round6(self.repeat_miss_per_100()),
            "time_to_first_solve": self.time_to_first_solve(),
            "cumulative_belief_regret": self.cumulative_belief_regret(),
            "mean_abs_calibration_error": self.mean_abs_calibration_error(),
            "mean_signed_calibration_error":
                self.mean_signed_calibration_error(),
            "early_belief_regret": self._mean(
                [r.belief_regret for r in early]),
            "late_belief_regret": self._mean(
                [r.belief_regret for r in late]),
            "early_true_regret": self._mean([r.true_regret for r in early]),
            "late_true_regret": self._mean([r.true_regret for r in late]),
            "oracle_gap": self.oracle_gap(),
            "family_counts": self.family_counts(),
            "claim_counts": self.claim_counts(),
        }


class ToleranceCheck:
    """One pre-registered threshold check -> a PASS/FAIL verdict row."""

    def __init__(self, check_id: str, hypothesis: str, description: str,
                 threshold: Any, observed: Any, passed: bool):
        self.check_id = check_id
        self.hypothesis = hypothesis
        self.description = description
        self.threshold = threshold
        self.observed = observed
        self.passed = bool(passed)

    def to_doc(self) -> dict:
        return {
            "id": self.check_id,
            "hypothesis": self.hypothesis,
            "description": self.description,
            "threshold": self.threshold,
            "observed": self.observed,
            "verdict": "PASS" if self.passed else "FAIL",
        }
