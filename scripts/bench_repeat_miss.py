#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""bench_repeat_miss.py — the public learning benchmark (repeat-miss curve).

Replays ONE scripted task class for N rounds under three arms and
measures how often each arm re-picks a method family that already
failed in the same run. The task class's ground truth is fixed
per family (see ``DEAD_FAMILIES``): dead families fail on every pick,
the others pass on every pick — so re-picking a dead method is a
strictly wrong move and the metric isolates exactly that error:

  loop    the shipped loop, learning live (the default faces)
  frozen  the posterior leg frozen — the q-cell store
          (``runs/experience.jsonl``, the loop's learning ledger) is
          restored to its opening bytes before every round, so the
          posterior never accumulates; the other learned faces
          (negative pools, termination) stay live
  bare    the shipped no-learning ablation — ``KUNGLAO_SCHEDULER=uniform``
          (the same public switch the mock-round harness's ablation and
          the e2e envelope sampler read): draws ride a flat prior over
          an empty cell store and the learned extras are withheld

  Cold-opener collapse (documented): the policy face builds a uniform
  prior from the candidate support and ignores ``runs/llm-prior.json``,
  so with an empty opening posterior store the frozen arm and the bare
  arm draw from the SAME flat uniform face and replay identical
  selection trajectories. The frozen arm is distinguishable from bare
  only when an opening posterior exists; both arms stay in the report
  so the collapse is visible rather than hidden.

Miss definition (deterministic, documented, kept simple): a round is a
repeat miss when the sticky failure law rules its oracle ``fail`` — the
family the sampler drew already failed in an earlier round of the same
arm run, so the round re-picked a dead method. The metric is reported
per 100 dispatches, with the cumulative per-round curve.

The driver rides ``scripts/mock_round_harness.py`` PUBLIC faces only
(``fixture_unit`` / ``seed_workspace`` / ``run_round``) against a
runtime-built fixture unit (the shipped mock-unit-v1 with the claim
register widened to one open claim per round — the benchmark never
edits the shipped fixture). Determinism: fixed seed, the harness's
round-fixed clock, and a JSON that carries no wall clock, no uuid and
no absolute path — two runs with the same seed are byte-identical.
Round 1 draws under the run seed verbatim (the pre-registered
dead-family seed set is defined on the round-1 flat draw); each later
round offsets the seed by the round axis (``seed + round - 1``) so the
flat uniform face is not a constant-family replay of one draw.

CLI:
  uv run python scripts/bench_repeat_miss.py [--rounds 8] [--seed S]
      [--out runs]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml  # noqa: E402 — third-party dep the harness itself carries

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mock_round_harness as mh  # noqa: E402 — the public harness faces
import runtime_switches  # noqa: E402 — the declared-switch registry
from rlvr import priors, q_cells  # noqa: E402

#: the benchmark's output doc schema
BENCH_SCHEMA = "bench-repeat-miss/1"

#: the q-cell store the frozen arm restores (the loop's learning ledger)
QCELL_REL = Path("runs") / "experience.jsonl"

#: the scripted task class — the pre-registered ground truth: the same
#: task class is replayed every round (one open claim per round, workers
#: always produce) and each family has a FIXED per-scenario verdict.
#: Dead families fail on every pick; a family that just failed and gets
#: re-picked is a repeat miss. No censored rounds — the miss definition
#: counts settled failures only.
DEAD_FAMILIES = ("static-decompile",)

#: the draw-stream + learning-ledger state the probe restores before the
#: real round runs (the probe must leave zero trace on the loop state)
_PROBE_STATE_RELS = (Path("runs") / ".dts-stream.json", QCELL_REL)

#: the benchmark's admissible family support: registered tokens the
#: fixture's lane validates, with the dynamic lane authorized by the
#: staged task_spec's constraints block (the shipped mock-unit-v1 stages
#: no constraints, so its intake prior admits only one family)
BENCHMARK_FAMILIES = ("static-decompile", "dynamic-trace",
                      "hypothesis-falsification")

#: the scheduler switch the bare arm sets (the harness ablation's own face)
SCHEDULER_ENV = "KUNGLAO_SCHEDULER"
SCHEDULER_UNIFORM = "uniform"

ARMS = ("loop", "frozen", "bare")


# ---------------------------------------------------------------- fixture

class BenchFixture:
    """The runtime fixture unit: the shipped mock-unit-v1 with the claim
    register widened to one OPEN claim per round (the shipped register
    stages two claims; the benchmark replays N > 2 rounds)."""

    def __init__(self, rounds: int, workdir: Path) -> None:
        self.rounds = rounds
        self.path = workdir / "fixture-unit"
        self._stage()

    def _stage(self) -> None:
        shipped = mh.fixture_unit(None)
        if self.path.exists():
            shutil.rmtree(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(shipped, self.path)
        claims = [{"id": f"C-{r:03d}", "status": "OPEN",
                   "answers_question": "pq-dispatch", "depends_on": []}
                  for r in range(1, self.rounds + 1)]
        (self.path / "workspace" / "claim-register.yaml").write_text(
            yaml.safe_dump({"claims": claims}, allow_unicode=True,
                           sort_keys=True) , encoding="utf-8")
        spec = yaml.safe_load(
            (self.path / "workspace" / "task_spec.yaml").read_text(
                encoding="utf-8"))
        if isinstance(spec, dict):
            constraints = dict(spec.get("constraints") or {})
            constraints["dynamic_re"] = "allowed"
            spec["constraints"] = constraints
            (self.path / "workspace" / "task_spec.yaml").write_text(
                yaml.safe_dump(spec, allow_unicode=True,
                               sort_keys=True), encoding="utf-8")


class BenchScenario:
    """The scripted round steps (the fake model): one claim per round,
    workers always produce. The oracle is the sticky failure law's
    verdict, applied by the driver (see RepeatMissBenchmark)."""

    def __init__(self, rounds: int) -> None:
        self.steps = [{"round": r, "claim": f"C-{r:03d}",
                       "act": "produce"} for r in range(1, rounds + 1)]


# ------------------------------------------------------------------ arms

class ArmResult:
    """One arm's run: per-round records + the repeat-miss metric."""

    def __init__(self, name: str, records: list[dict],
                 dispatches: int) -> None:
        self.name = name
        self.records = records
        self.dispatches = dispatches
        self.repeat_misses = sum(1 for rec in records if rec["missed"])
        curve: list[int] = []
        seen = 0
        for rec in records:
            seen += 1 if rec["missed"] else 0
            curve.append(seen)
        self.curve = curve

    @property
    def miss_rate_per_100(self) -> float:
        if self.dispatches <= 0:
            return 0.0
        return 100.0 * self.repeat_misses / self.dispatches

    def to_doc(self) -> dict[str, Any]:
        return {"name": self.name,
                "dispatches": self.dispatches,
                "repeat_misses": self.repeat_misses,
                "miss_rate_per_100": round(self.miss_rate_per_100, 6),
                "curve": self.curve,
                "rounds": self.records}


class RepeatMissBenchmark:
    """The three-arm driver over the harness's public faces."""

    def __init__(self, rounds: int, seed: int, out: Path,
                 arms: tuple[str, ...] = ARMS) -> None:
        self.rounds = rounds
        self.seed = seed
        self.out = out
        self.arms = arms
        self.fixture = BenchFixture(rounds, out)
        self.scenario = BenchScenario(rounds)

    def run(self) -> dict[str, Any]:
        results = [self._run_arm(name) for name in self.arms]
        return {"schema": BENCH_SCHEMA,
                "seed": self.seed,
                "rounds": self.rounds,
                "miss_definition": (
                    "a repeat miss is a round that drew a family in the "
                    "scenario's dead set after that family already failed "
                    "in an earlier round of the same arm run — the round "
                    "re-picked a dead method"),
                "scenario": {
                    "law": "fixed per-family verdicts: dead families fail "
                           "on every pick, other families pass on every "
                           "pick (the task class's ground truth)",
                    "dead_families": list(DEAD_FAMILIES),
                    "families": list(BENCHMARK_FAMILIES)},
                "arms": [r.to_doc() for r in results]}

    # ------------------------------------------------------------------
    def _run_arm(self, name: str) -> ArmResult:
        ws = mh.seed_workspace(
            self.fixture.path, self._arm_dir(name) / "ws")
        # the benchmark's own intake prior: the shipped fixture's
        # task_spec admits a single family, so the driver re-seeds the
        # prior over the three admissible families (the public
        # seed_intake_prior face; equal weak pseudo-counts by scores+1)
        priors.seed_intake_prior(
            ws, families=list(BENCHMARK_FAMILIES))
        baseline = self._cell_mass(ws)
        opener = self._read_qcell(ws)
        old_env = None
        if name == "bare":
            old_env = runtime_switches.raw(SCHEDULER_ENV)
            os.environ[SCHEDULER_ENV] = SCHEDULER_UNIFORM
        try:
            records: list[dict] = []
            failed: set[str] = set()
            for step in self.scenario.steps:
                records.append(self._run_step(
                    ws, name, step, failed, opener, baseline))
        finally:
            if name == "bare":
                if old_env is None:
                    os.environ.pop(SCHEDULER_ENV, None)
                else:
                    os.environ[SCHEDULER_ENV] = old_env
        return ArmResult(name, records, self.rounds)

    def _run_step(self, ws: Path, name: str, step: dict,
                  failed: set[str], opener: bytes | None,
                  baseline: float) -> dict:
        """One arm's round: restore the frozen posterior, probe the
        coming draw, run the round, and record the outcome/miss."""
        round_no = int(step["round"])
        round_seed = self._round_seed(self.seed, round_no)
        if name == "frozen":
            self._restore_qcell(ws, opener)
        oracle, probed = self._probe_oracle(ws, round_seed)
        receipt = mh.run_round(
            ws, {**step, "oracle": oracle}, round_no=round_no,
            seed=round_seed, baseline_mass=baseline)
        family = str((receipt.get("selection") or {})
                     .get("family") or "")
        if family != probed:
            raise RuntimeError(
                f"bench probe/draw divergence at round "
                f"{round_no}: probed {probed!r} but drew {family!r}")
        missed = bool(oracle == "fail" and family and family in failed)
        if oracle == "fail" and family:
            failed.add(family)
        return {
            "round": round_no,
            "seed": round_seed,
            "claim": str(step["claim"]),
            "oracle": oracle,
            "family": family,
            "weights": dict((receipt.get("selection") or {})
                            .get("weights") or {}),
            "decision": str(receipt.get("decision") or ""),
            "missed": missed,
            "failed_before": sorted(failed) if missed else []}

    @staticmethod
    def _round_seed(base_seed: int, round_no: int) -> int:
        """The round's draw seed: round 1 keeps the run seed verbatim
        (the pre-registered dead-family seed set is defined on the
        round-1 flat draw); each later round offsets by the round axis
        so the flat uniform draw is not a constant-family replay."""
        return int(base_seed) + max(0, int(round_no) - 1)

    def _probe_oracle(self, ws: Path, seed: int) -> tuple[str, str]:
        """(verdict, family) for the coming round: probe the family the
        round's own selection face is about to draw — the flat uniform
        face over an empty cell store under the uniform scheduler
        switch (the bare arm), the workspace-backed Policy face
        otherwise (loop/frozen), mirroring
        ``mock_round_harness._select`` — restore the probed state
        byte-for-byte so the round itself re-draws the identical family,
        then rule — fail iff that family is in the scenario's dead
        set."""
        from method_families import candidate_support
        from rlvr import q_cells
        from rlvr.policy import Policy, scheduler_uniform
        from rlvr.state import signature_hash, snapshot
        snap = {rel: self._read_ws_file(ws, rel) for rel in _PROBE_STATE_RELS}
        try:
            fp = signature_hash(snapshot(ws))
            if scheduler_uniform():
                receipt = q_cells.sample_method_family(
                    fp,
                    {f: 1.0 for f in sorted(candidate_support(ws))},
                    q_cells.InMemoryStore(()),
                    rng=random.Random(seed))
            else:
                receipt = Policy(ws, seed=seed).sample(
                    fp, decision_id="bench-probe")
            family = str((receipt or {}).get("family") or "")
        finally:
            for rel, data in snap.items():
                self._write_ws_file(ws, rel, data)
        return ("fail" if family in DEAD_FAMILIES else "pass"), family

    @staticmethod
    def _read_ws_file(ws: Path, rel: Path) -> bytes | None:
        path = ws / rel
        return path.read_bytes() if path.is_file() else None

    @staticmethod
    def _write_ws_file(ws: Path, rel: Path, data: bytes | None) -> None:
        path = ws / rel
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def _arm_dir(self, name: str) -> Path:
        return self.out / f"bench-run-seed-{self.seed}" / name

    @staticmethod
    def _read_qcell(ws: Path) -> bytes | None:
        return RepeatMissBenchmark._read_ws_file(ws, QCELL_REL)

    @staticmethod
    def _restore_qcell(ws: Path, opener: bytes | None) -> None:
        RepeatMissBenchmark._write_ws_file(ws, QCELL_REL, opener)

    @staticmethod
    def _cell_mass(ws: Path) -> float:
        """The round-0 posterior mass (the harness's own S2 baseline)."""
        table = q_cells.cell_table(ws, gamma=1.0)
        return sum(float(c.get("success") or 0.0)
                   + float(c.get("failure") or 0.0)
                   for c in table.get("cells") or [])


# ------------------------------------------------------------------- cli

def markdown_table(doc: dict) -> str:
    lines = [
        f"repeat-miss benchmark — seed={doc['seed']} rounds={doc['rounds']}",
        "",
        "| arm | repeat misses | dispatches | per 100 |",
        "|---|---|---|---|",
    ]
    for arm in doc["arms"]:
        lines.append(
            f"| {arm['name']} | {arm['repeat_misses']} "
            f"| {arm['dispatches']} | {arm['miss_rate_per_100']} |")
    lines.append("")
    lines.append("curve (cumulative misses per round):")
    for arm in doc["arms"]:
        lines.append(f"  {arm['name']}: {arm['curve']}")
    return "\n".join(lines)


def build_doc(rounds: int, seed: int, out: Path,
              arms: tuple[str, ...] = ARMS) -> dict:
    """One benchmark run's doc (the JSON's in-memory form)."""
    return RepeatMissBenchmark(rounds, seed, out, arms).run()


def write_doc(doc: dict, out_json: Path) -> None:
    """The deterministic JSON serialization (the byte-identity contract)."""
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps(doc, ensure_ascii=False, sort_keys=True,
                   indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="the public learning benchmark (three-arm "
                    "repeat-miss curve over the mock-round harness)")
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--out", type=Path, default=Path("runs"),
                        help="output dir (workspaces + the raw JSON)")
    args = parser.parse_args(argv)
    doc = build_doc(args.rounds, args.seed, args.out)
    out_json = args.out / "bench-repeat-miss.json"
    write_doc(doc, out_json)
    print(markdown_table(doc))
    print(f"raw run: {out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
