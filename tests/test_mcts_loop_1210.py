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


# ---------------------------------------------- rc6 F6.2 model audit

def _verifier_role_state(scenario, fix_enabled):
    return mcts.LoopState(
        scenario=scenario, fix_enabled=fix_enabled, claim=mcts.IN_PROGRESS,
        worker="done", worker_started=True, worker_stop_done=True)


def test_park_window_is_widened_to_runs_artifacts_only_under_fix():
    """K3 seam: pre-fix parked only when the narrow evidence/ window held
    an artifact; the fixed scan admits runs/ (and scripts/) artifacts.
    The action legality mirrors the park window, not a bare worker-done
    transition."""
    runs = mcts.make_scenario(worker="done", verification="pass",
                              settler="pass", artifact_surface="runs")
    pre_state = _verifier_role_state(runs, False)
    post_state = _verifier_role_state(runs, True)
    assert "park" not in mcts.legal_actions(pre_state), (
        "pre-fix narrow window must not park a runs/ artifact")
    assert "park" in mcts.legal_actions(post_state), (
        "fixed widened window must park a runs/ artifact")
    none_scen = mcts.make_scenario(worker="done", verification="pass",
                                   settler="pass", artifact_surface="none")
    assert "park" not in mcts.legal_actions(
        _verifier_role_state(none_scen, True)), (
        "no raw artifact -> nothing to blind-settle under either semantics")
    pre = mcts.search(runs, playouts=160, fix_enabled=False)
    post = mcts.search(runs, playouts=160, fix_enabled=True)
    assert pre["outcome_counts"].get("closure", 0) == 0
    assert post["best"]["outcome"] == "closure"
    assert post["best"]["delivered"] is True
    assert post["best"]["credit"] > 0


def test_duplicate_settle_after_late_verification_mints_once():
    """K2 duplicate dedupe: the verification record lands after the
    first settle attempt (ledger settled, mint refused); the duplicate
    re-settle mints PROVEN and banks credit exactly once under the
    fixed contract, while the pre-fix duplicate path stays deadlocked."""
    scenario = mcts.make_scenario(
        worker="done", verification="pass", settler="pass",
        verification_timing="late")
    post = mcts.search(scenario, playouts=160, fix_enabled=True)
    assert post["best"]["outcome"] == "closure"
    assert post["best"]["delivered"] is True
    assert post["best"]["credit"] == mcts.SETTLE_CREDIT
    assert all(w["credit"] == mcts.SETTLE_CREDIT for w in post["wins"])
    pre = mcts.search(scenario, playouts=160, fix_enabled=False)
    assert pre["best"]["outcome"] != "closure"
    assert pre["best"]["credit"] == 0.0
    assert pre["outcome_counts"].get("closure", 0) == 0
    assert pre["outcome_counts"].get("undelivered_exit_parked", 0) > 0


def test_cost_breaker_refuses_worker_and_admits_verifier_role_only_fixed():
    """K5 role exemption: a tripped breaker refuses a worker dispatch
    under both semantics, while a verifier-role dispatch is exempt only
    under the fixed contract."""
    breaker = mcts.make_scenario(worker="done", verification="pass",
                                 settler="pass", cost_breaker=True)
    for fix_enabled in (False, True):
        blocked = mcts.apply_action(
            mcts.initial_state(breaker, fix_enabled), "dispatch_worker")
        assert blocked.dispatch_blocks == 1, blocked
        assert blocked.worker_started is False
        assert blocked.claim == mcts.OPEN
        assert "dispatch.blocked.costbreaker" in blocked.ledger
    pre = mcts.apply_action(_verifier_role_state(breaker, False),
                            "dispatch_verifier")
    assert pre.verifier == "none" and pre.dispatch_blocks == 1
    assert "verifier.blocked.costbreaker" in pre.ledger
    post = mcts.apply_action(_verifier_role_state(breaker, True),
                             "dispatch_verifier")
    assert post.dispatch_blocks == 0
    assert post.verifier == "pass"
    assert "dispatch.verifier" in post.ledger


def test_stop_interlock_blocks_only_unruled_parked_settlements():
    """K4 stop interlock: exit is refused while a parked settlement is
    unruled (pending_settlements); a parsed ruling clears the interlock
    even when the settlement stays unbanked, and the exit still fails
    delivery closed (never a closure)."""
    scenario = mcts.make_scenario(worker="done", verification="fail",
                                  settler="pass")
    parked = mcts.LoopState(
        scenario=scenario, fix_enabled=True, claim=mcts.IN_PROGRESS,
        worker="done", worker_started=True, worker_stop_done=True,
        parked=True, surfaced=True)
    assert "exit" not in mcts.legal_actions(parked)
    assert "exit" in mcts.legal_actions(mcts.replace(
        parked, fix_enabled=False)), "pre-fix has no stop interlock"
    ruled = mcts.replace(parked, settler_ruled=True, surfaced=False)
    assert "exit" in mcts.legal_actions(ruled), (
        "a parsed verdict clears pending_settlements (stop interlock)")
    ended = mcts.apply_action(ruled, "exit")
    assert ended.end_reason == "exit"
    assert ended.delivered is False
    assert mcts.classify(ended) != "closure"
    assert mcts.classify(ended) != "undelivered_exit_parked"
