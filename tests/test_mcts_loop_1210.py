# -*- coding: utf-8 -*-
"""tests/test_mcts_loop_1210.py — the MCTS scenario tester's contract.

The loop_mcts experiment searches the control plane's action space
(dispatch worker / dispatch verifier / park / decide tick / settler
rule / write fact / deliver / exit) under seeded environment
perturbations. This battery pins the two semantics apart:

  PRE   the pre-fix loop cannot surface a parked settlement: a worker
        that completes and parks still ends undelivered and unbanked,
        and an exit taken over that parked settlement is the recorded
        failure shape;
  POST  the fixed loop surfaces the parked settlement on the decision
        surface, so every worker-completion branch closes (delivered
        verdict AND credit) within a sufficient budget, and no exit is
        ever taken over an unbanked parked settlement;
  DET   identical seeds and playout budgets replay byte-identically.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "experiments" / "learning-loop",
           ROOT / "experiments" / "learning-loop" / "sim"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import loop_mcts as mcts  # noqa: E402


def _clean_branch():
    """A worker-completion branch with every gate open and enough
    budget: the only remaining variables are the settler's timing and
    the event-surface permutations."""
    return mcts.make_scenario(
        worker="done", verification="pass", settler="pass",
        budget_cut="none", listener_absent=False, duplicate_events=False,
        gate_block=False, snapshot_ready=True, readtargets_ok=True)


def test_pre_fix_finds_undelivered_exit_with_parked_settlement():
    """The unfixed loop must exhibit its failure shape: the worker
    finished, the settlement input was parked, and the run ended with
    an exit instead of a delivered verdict."""
    report = mcts.explore(seeds=range(6), playouts=200, fix_enabled=False)
    assert report["failure_counts"]["undelivered_exit_parked"] > 0
    exits = [f for f in report["failures"]
             if f["outcome"] == "undelivered_exit_parked"]
    assert exits, "no undelivered-exit episode was discovered"
    assert any(f["path"][-1] == "exit" for f in exits)
    assert any(f["scenario"]["worker"] == "done" for f in exits)
    assert all(f["credit"] == 0.0 and not f["delivered"] for f in exits)
    assert report["invariants"]["no_undelivered_exit"] is False


def test_semantics_differential_on_the_same_worker_completion():
    """Same scenario, two semantics: pre-fix never closes and records
    the undelivered exit; post-fix closes with credit and records no
    undelivered exit at all."""
    branch = _clean_branch()
    pre = mcts.search(branch, playouts=200, fix_enabled=False)
    post = mcts.search(branch, playouts=200, fix_enabled=True)
    assert pre["best"]["outcome"] != "closure"
    assert pre["outcome_counts"]["undelivered_exit_parked"] > 0
    assert post["best"]["outcome"] == "closure"
    assert post["best"]["delivered"] is True
    assert post["best"]["credit"] > 0
    assert post["outcome_counts"].get("undelivered_exit_parked", 0) == 0


def test_post_fix_closes_every_worker_completion_branch():
    """With sufficient budget the fixed contract closes every
    worker-completion branch: verification pass, settler pass or
    delayed, with and without duplicate events and a live listener."""
    base = _clean_branch()
    for settler in ("pass", "delayed"):
        for duplicate in (False, True):
            for listener_absent in (False, True):
                scenario = mcts.make_scenario(
                    **{**base.as_dict(), "settler": settler,
                       "duplicate_events": duplicate,
                       "listener_absent": listener_absent})
                report = mcts.search(scenario, playouts=160,
                                     fix_enabled=True)
                best = report["best"]
                assert best["outcome"] == "closure", (scenario, best)
                assert best["delivered"] is True
                assert best["credit"] > 0
                assert report["outcome_counts"].get(
                    "undelivered_exit_parked", 0) == 0


def test_post_fix_never_exits_over_a_parked_settlement():
    """Across the sampled perturbation space the fixed contract never
    produces the pre-fix failure shape; hostile branches truncate or
    surface without banking instead."""
    report = mcts.explore(seeds=range(9), playouts=120, fix_enabled=True)
    assert report["invariants"]["no_undelivered_exit"] is True
    assert report["failure_counts"]["undelivered_exit_parked"] == 0
    assert report["invariants"]["episodes"] == 9 * 120


def test_replay_determinism_same_seeds_byte_identical():
    """Identical seeds and playout budgets replay byte-identically
    (no wall clock, no global RNG), and the semantics flag changes the
    report."""
    first = mcts.explore(seeds=(0, 1, 2), playouts=80, fix_enabled=False)
    second = mcts.explore(seeds=(0, 1, 2), playouts=80, fix_enabled=False)
    assert json.dumps(first, sort_keys=True) == json.dumps(second,
                                                           sort_keys=True)
    fixed = mcts.explore(seeds=(0, 1, 2), playouts=80, fix_enabled=True)
    assert json.dumps(fixed, sort_keys=True) != json.dumps(first,
                                                           sort_keys=True)
