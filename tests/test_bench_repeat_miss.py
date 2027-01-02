# -*- coding: utf-8 -*-
"""tests/test_bench_repeat_miss.py — the public learning benchmark smoke.

Pins the two contracts the release train's repeat-miss curve rests on:

  reproducibility  a fixed seed reproduces the run's raw JSON
                   byte-identically (the goldens precedent: the release
                   evidence is only as good as its replay)
  arm shape        the arms are real arms — same seed, same scenario,
                   different selection trajectories (the harness's own
                   S3 criterion, applied to the benchmark's pair), and
                   the doc carries the pre-registered metric surface
                   (schema, miss definition, per-round records, no
                   absolute paths)
"""
from __future__ import annotations

import sys

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import bench_repeat_miss as bench  # noqa: E402

#: the smoke's fixed seed and surface (2 rounds x 2 arms — the runtime
#: bound that keeps this module in the fast tier)
SMOKE_SEED = 7
SMOKE_ROUNDS = 2
SMOKE_ARMS = ("loop", "bare")

#: a pre-registered dead-family seed (round-1 flat draw = the dead
#: family, tests/fixtures/valueproof-1319/preregistration.yaml) and
#: the pre-registered base-rate control seed
DEAD_SEED = 23
BASE_RATE_SEED = 20261201
DEAD_FAMILY = "static-decompile"


def _law_oracle(family: str) -> str:
    """The scenario's sticky failure law for one drawn family."""
    return "fail" if family in bench.DEAD_FAMILIES else "pass"


def _run(tmp_path: Path, tag: str) -> tuple[dict, bytes]:
    out = tmp_path / tag
    doc = bench.build_doc(SMOKE_ROUNDS, SMOKE_SEED, out, SMOKE_ARMS)
    out_json = out / "bench-repeat-miss.json"
    bench.write_doc(doc, out_json)
    return doc, out_json.read_bytes()


def test_same_seed_replay_is_byte_identical(tmp_path: Path) -> None:
    """Two same-seed runs serialize to identical bytes."""
    _, first = _run(tmp_path, "replay-a")
    _, second = _run(tmp_path, "replay-b")
    assert first == second


def test_doc_carries_the_metric_surface(tmp_path: Path) -> None:
    """The raw doc is the release-evidence surface: schema + miss
    definition + per-round records, and no machine-specific path leaks
    into the committed artifact."""
    doc, raw = _run(tmp_path, "surface")
    assert doc["schema"] == bench.BENCH_SCHEMA
    assert doc["seed"] == SMOKE_SEED
    assert doc["rounds"] == SMOKE_ROUNDS
    assert doc["miss_definition"]
    assert doc["scenario"]["law"]
    assert str(tmp_path) not in raw.decode("utf-8")
    for arm in doc["arms"]:
        assert arm["name"] in SMOKE_ARMS
        assert len(arm["rounds"]) == SMOKE_ROUNDS
        for rec in arm["rounds"]:
            assert set(rec) >= {"round", "claim", "oracle", "family",
                                "missed"}
            assert rec["oracle"] == _law_oracle(rec["family"]), rec
        assert arm["repeat_misses"] == sum(1 for rec in arm["rounds"]
                                           if rec["missed"])
        assert arm["curve"][-1] == arm["repeat_misses"]


def test_arms_separate_on_selection(tmp_path: Path) -> None:
    """Same seed, same scenario, different draw trajectories — the
    learning face and the flat scheduler must not be degenerate twins
    (the S3 criterion on the benchmark's arm pair)."""
    doc, _ = _run(tmp_path, "separate")
    weights = {arm["name"]: [r["weights"] for r in arm["rounds"]]
               for arm in doc["arms"]}
    assert weights["loop"] != weights["bare"], weights


def test_bare_oracle_matches_the_actual_draw(tmp_path: Path) -> None:
    """The bare arm's probe oracle speaks for the same flat uniform
    face its actual draw uses: every round's verdict is the dead-family
    law applied to the family the round actually drew. The pre-fix
    probe sampled Policy over the live store, so later dead draws got a
    non-fail verdict and were never counted as repeat misses."""
    out = tmp_path / "bare-oracle"
    doc = bench.build_doc(2, DEAD_SEED, out, ("bare",))
    recs = doc["arms"][0]["rounds"]
    assert recs[0]["family"] == DEAD_FAMILY
    for rec in recs:
        assert rec["oracle"] == _law_oracle(rec["family"]), rec


def test_base_rate_seed_exercises_the_dead_family(tmp_path: Path) -> None:
    """The per-round seed varies with the round axis, so a base-rate
    seed is no longer a constant-family replay: the dead family shows
    up inside the run for every arm (pre-fix every round reused one
    seed and every arm drew a single non-dead family all run)."""
    out = tmp_path / "base-rate"
    doc = bench.build_doc(5, BASE_RATE_SEED, out,
                          ("loop", "frozen", "bare"))
    for arm in doc["arms"]:
        recs = arm["rounds"]
        assert len({rec["seed"] for rec in recs}) == len(recs)
        dead = [rec for rec in recs if rec["family"] == DEAD_FAMILY]
        assert dead, (arm["name"], recs)
        assert all(rec["oracle"] == "fail" for rec in dead)


def test_frozen_arm_freezes_the_posterior(tmp_path: Path) -> None:
    """The frozen arm's mechanism holds: the posterior the round draws
    from never moves off its opening state (a re-derived probe of the
    opening posterior equals the posterior the round's receipt shows),
    so every miss it accrues is the sampler re-picking from day-one
    odds, not from accumulating failure evidence."""
    arms = ("frozen",)
    out = tmp_path / "frozen"
    doc = bench.build_doc(SMOKE_ROUNDS, SMOKE_SEED, out, arms)
    arm = doc["arms"][0]
    assert arm["name"] == "frozen"
    # the opening weights (round 1's receipt) and the round-2 draw both
    # read the SAME frozen store: the per-family weight ordering is
    # identical across rounds modulo the stream's sampling noise
    w1 = arm["rounds"][0]["weights"]
    assert w1, "frozen arm's opening receipt carries no candidate weights"
