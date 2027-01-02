# -*- coding: utf-8 -*-
"""tests/test_no_tracked_ignored_files.py — tracked-vs-ignored global gate (#472).

gitignore only stops UNTRACKED files from being added. A file already in the
index ignores the ignore rule (git add -f, or a staging mishap) and nothing in
CI flags it — this leaked process artifacts onto dev three times (#454
97b4db1, #455 .review/RUNBOOK.md, #472 .review/baseline|final-failures.txt
via PR #460 squash f8119e8).

The naive cross-check is silently defeated: `git check-ignore <path>` is
index-aware and answers "not ignored" for tracked-but-ignored files. The gate
must pass --no-index to see the rule-level truth (paradigm: the tools/ subtree
check-ignore probe in tests/test_tools_structure_340.py:187, generalized to a
global invariant).

Invariant: no tracked file may match any gitignore rule unless explicitly
allowlisted below with a reason.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Legitimate tracked-but-ignored files. Each entry must carry its
# justification; the allowlist hygiene test below fails on stale entries.
TRACKED_IGNORED_ALLOWLIST: dict[str, str] = {
    # Experiment CODE deliberately tracked under the ignored experiments/
    # tree (owner-approved 2026-10-29 restructure: the learning-loop
    # driver lives next to its experiment records, outside the deploy
    # surface; the 110 rule was scoped to local-only artifacts).
    # the declared sim tier modules relocated into the sim/ subpackage
    # (same tracked home, one tier deeper).
    "experiments/learning-loop/sim/__init__.py":
        "declared sim tier package marker: loop_sim tracked-home precedent (#936)",
    "experiments/learning-loop/sim/loop_sim.py":
        "experiment driver: owner-approved tracked home (restructure #865)",
    "experiments/learning-loop/sim/counterfactual_analysis.py":
        "rl-v2 counterfactual analysis: loop_sim tracked-home precedent (#905)",
    "experiments/learning-loop/sim/loop_sim_v3.py":
        "rl-v2 battery simulator: loop_sim tracked-home precedent (#887)",
    "experiments/learning-loop/sim/battery_v3_experiments.py":
        "rl-v2 battery experiments: loop_sim tracked-home precedent (#887)",
    "experiments/learning-loop/sim/loop_mcts.py":
        "control-plane MCTS scenario tester: loop_sim tracked-home "
        "precedent (#1210)",
    # the event-driven wake path's EXP-C1 quiet-day replay harness (the
    # scheduler-events slice's committed experiment): drives the REAL
    # watcher face over synthetic quiet/material/noise days and emits
    # the quiet_tokens metric rows — the acceptance's measurable face.
    # Same declared experiment tier, same tracked home (the loop_sim
    # precedent); outside the deploy surface, deliberately.
    "experiments/scheduler/quiet_day_replay.py":
        "EXP-C1 quiet-day replay harness: loop_sim tracked-home precedent",
    # the #951 dual-objective sim world: the rl-v3 direction layer's
    # in-silico evidence gate (same declared sim tier, same tracked
    # home — the #887 battery precedent).
    "experiments/learning-loop/sim/dual_objective_world.py":
        "rl-v3 direction-layer sim world: loop_sim tracked-home precedent (#951)",
    "experiments/learning-loop/sim/dual_objective_battery.py":
        "rl-v3 five-config battery: loop_sim tracked-home precedent (#951)",
    # the #951 design doc: the issue's named deliverable path — the MDP
    # definitions, judge contract, racing rules and the sim results that
    # gate the rl-v3 production card (#953 opens only on PASS).
    ".claude/PRPs/plans/rl-v3-direction-layer.plan.md":
        "#951 design doc deliverable: PRPs plan tracked-home precedent (#951)",
    # rl-v2 core types (#878): the trajectory-semantics value objects
    # share the learning-loop tracked home (the loop_sim precedent) —
    # experiment code outside the deploy surface, deliberately.
    "experiments/learning-loop/core/__init__.py":
        "rl-v2 core types: loop_sim tracked-home precedent (#878)",
    "experiments/learning-loop/core/actions.py":
        "rl-v2 core types: loop_sim tracked-home precedent (#878)",
    "experiments/learning-loop/core/events.py":
        "rl-v2 core types: loop_sim tracked-home precedent (#878)",
    "experiments/learning-loop/core/results.py":
        "rl-v2 core types: loop_sim tracked-home precedent (#878)",
    "experiments/learning-loop/core/state.py":
        "rl-v2 core types: loop_sim tracked-home precedent (#878)",
    # the ledger's pandas projection (#879): analysis face over the
    # store — kept OUT of the deployed package because the dep-surface
    # gate (#467) pins deployed imports to the framework env project;
    # same tracked home as the core types.
    "experiments/learning-loop/ledger_frame.py":
        "rl-v2 ledger projection: tracked home, dep-gate exemption (#879)",
    # the rl-v2 structured subgoal-state faces (#898): the P(s)
    # progress function + evaluation contract + stagnation trigger —
    # same tracked home as the policy and credit faces.
    "experiments/learning-loop/state/__init__.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#898)",
    "experiments/learning-loop/state/progress.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#898)",
    "experiments/learning-loop/state/evaluation.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#898)",
    "experiments/learning-loop/state/stagnation.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#898)",
    "experiments/learning-loop/state/belief.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#903)",
    "experiments/learning-loop/state/channel_pins.py":
        "rl-v2 state faces: loop_sim tracked-home precedent (#904)",
    "experiments/learning-loop/state/telemetry.py":
        "rl-v2 telemetry face: loop_sim tracked-home precedent (#915)",
    "experiments/learning-loop/state/gap_formulation.py":
        "rl-v2 gap-formulation perception face: loop_sim tracked-home "
        "precedent (#943)",
    "experiments/learning-loop/state/statusline_feed.py":
        "rl-v2 statusline feed face: loop_sim tracked-home precedent (#914)",
    "experiments/learning-loop/state/judge.py":
        "rl-v2 gated judge face: loop_sim tracked-home precedent (#933)",
    "experiments/learning-loop/loop.py":
        "rl-v2 unified decision loop: loop_sim tracked-home precedent (#913)",
    "experiments/learning-loop/loop_pins.py":
        "rl-v2 carried-pin faces: loop_sim tracked-home precedent (#913)",
    "experiments/learning-loop/loop_seams.py":
        "rl-v2 loop seam methods: loop_sim tracked-home precedent (#913)",
    "experiments/learning-loop/loop_worker.py":
        "rl-v2 flat mock worker: loop_sim tracked-home precedent (#913)",
    "experiments/learning-loop/distill.py":
        "rl-v2 distill round driver: loop_sim tracked-home precedent (#938)",
    # the rl-v2 policy faces (#880-#882): the sampling decision modules
    # share the learning-loop tracked home (the loop_sim precedent) —
    # experiment code outside the deploy surface, deliberately.
    "experiments/learning-loop/policy/__init__.py":
        "rl-v2 policy faces: loop_sim tracked-home precedent (#880)",
    "experiments/learning-loop/policy/selector.py":
        "rl-v2 policy faces: loop_sim tracked-home precedent (#880)",
    "experiments/learning-loop/policy/terminator.py":
        "rl-v2 policy faces: loop_sim tracked-home precedent (#882)",
    "experiments/learning-loop/policy/assigner.py":
        "rl-v2 policy faces: loop_sim tracked-home precedent (#881)",
    "experiments/learning-loop/policy/prober.py":
        "rl-v2 policy faces: loop_sim tracked-home precedent (#881)",
    "experiments/learning-loop/policy/redteam.py":
        "rl-v2 redteam faces: loop_sim tracked-home precedent (#933)",
    "experiments/learning-loop/policy/redteam_constraints.py":
        "rl-v2 redteam planning constraints: loop_sim tracked-home precedent (#939)",
    # the rl-v2 construction-style worker faces (#885): same tracked
    # home as the policy and credit faces.
    "experiments/learning-loop/workers/__init__.py":
        "rl-v2 worker faces: loop_sim tracked-home precedent (#885)",
    "experiments/learning-loop/workers/spawner.py":
        "rl-v2 worker faces: loop_sim tracked-home precedent (#885)",
    "experiments/learning-loop/workers/brief.py":
        "rl-v2 worker faces: loop_sim tracked-home precedent (#885)",
    "experiments/learning-loop/hooks/__init__.py":
        "rl-v2 hook faces: loop_sim tracked-home precedent (#885)",
    "experiments/learning-loop/hooks/observer.py":
        "rl-v2 hook faces: loop_sim tracked-home precedent (#885)",
    "experiments/learning-loop/hooks/budget_tracker.py":
        "rl-v2 hook faces: loop_sim tracked-home precedent (#885)",
    # the rl-v2 settlement faces (#884): per-dispatch pricing +
    # draft/commit two-phase — same tracked home.
    "experiments/learning-loop/settlement/__init__.py":
        "rl-v2 settlement faces: loop_sim tracked-home precedent (#884)",
    "experiments/learning-loop/settlement/per_dispatch.py":
        "rl-v2 settlement faces: loop_sim tracked-home precedent (#884)",
    "experiments/learning-loop/settlement/rollout_agg.py":
        "rl-v2 settlement faces: loop_sim tracked-home precedent (#884)",
    "experiments/learning-loop/settlement/draft_commit.py":
        "rl-v2 settlement faces: loop_sim tracked-home precedent (#884)",
    "experiments/learning-loop/settlement/judge_cap.py":
        "rl-v2 judge-cap face: loop_sim tracked-home precedent (#933)",
    # the rl-v2 credit faces (#883): pure numpy credit assignment —
    # same tracked home as the policy faces.
    "experiments/learning-loop/credit/__init__.py":
        "rl-v2 credit faces: loop_sim tracked-home precedent (#883)",
    "experiments/learning-loop/credit/returns.py":
        "rl-v2 credit faces: loop_sim tracked-home precedent (#883)",
    "experiments/learning-loop/credit/advantage.py":
        "rl-v2 credit faces: loop_sim tracked-home precedent (#883)",
    "experiments/learning-loop/credit/lineage.py":
        "rl-v2 credit faces: loop_sim tracked-home precedent (#883)",
    "experiments/learning-loop/credit/tables.py":
        "sim's own evidence-pricing table: credit package tracked-home precedent (#883)",
    # Golden-master fixtures: byte-for-byte replay inputs for
    # tests/test_suite_health.py::test_golden_replay (manifest.yaml cases
    # F-03/F-06). The bare `runs/` rule (.gitignore:32) matches directories
    # named runs/ at ANY depth — intended for live workspace state, it also
    # sweeps the fixture ws/ copies. Rule is not ours to narrow (#472: fix
    # enforcement, not rules); these files are deliberately committed.
    "tests/fixtures/golden/F-03/ws/runs/worker-status-w1.md":
        "golden fixture: F-03 replay input (runs/ rule over-matches depth)",
    "tests/fixtures/golden/F-03/ws/runs/worker-status-w2.md":
        "golden fixture: F-03 replay input (runs/ rule over-matches depth)",
    "tests/fixtures/golden/F-03/ws/runs/worker-status-w3.md":
        "golden fixture: F-03 replay input (runs/ rule over-matches depth)",
    "tests/fixtures/golden/F-06/ws/runs/worker-status-w1.md":
        "golden fixture: F-06 replay input (runs/ rule over-matches depth)",
    "tests/fixtures/golden/F-04/ws/runs/posteriors.yaml":
        "golden fixture: F-04 replay input (#146 settlement arming; runs/ rule over-matches depth)",
    "tests/fixtures/golden/F-12/ws/runs/posteriors.yaml":
        "golden fixture: F-12 replay input (#146 settlement arming; runs/ rule over-matches depth)",
    # .subagent-review/*.json (rule .gitignore:44) — committed review
    # receipts are deliberate Gate-5 execution evidence (devkit/quality_gates.py).
    # 2026-08-19-gate5.json is additionally pinned by
    # tests/test_subagent_injection.py::test_tracked_gate5_review_citations_resolve
    # -> allowlisted, NOT git rm --cached (local-green / fresh-CI-red landmine).
    # coverage-floor.json (rule coverage-*.json) — the #807 ratchet POLICY
    # anchor (schema/floor/min_floor/measured_set/baseline_measured), the
    # committed floor the CI coverage pins enforce against regression —
    # policy, not measurement output; the coverage-* class targets the
    # measurement artifacts only.
    "coverage-floor.json":
        "#807 coverage-floor ratchet policy anchor: committed floor, not process output (#951)",
    # the rollout-budget host's offline coefficient-trajectory gate:
    # synthetic-data sim code driving the REAL host faces (the
    # loop_sim tracked-home precedent; no corpus, no measurement
    # output — the evidence lives in the openspec change).
    "experiments/scheduler/coeff_sim.py":
        "scheduler sim harness: offline coefficient-trajectory gate for the rollout-budget host (loop_sim tracked-home precedent)",
}


def _tracked_ignored_paths() -> list[str]:
    """Tracked paths that match a gitignore rule (--no-index truth)."""
    ls = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        capture_output=True, check=True)
    tracked = [p for p in ls.stdout.decode("utf-8").split("\0") if p]
    if not tracked:
        return []
    chk = subprocess.run(
        ["git", "-C", str(ROOT), "check-ignore", "--no-index",
         "--stdin", "--verbose"],
        input="\n".join(tracked).encode("utf-8"),
        capture_output=True)
    # check-ignore --stdin exits 0 if ANY input path is ignored,
    # 1 if none are; both are success states for the gate.
    out = chk.stdout.decode("utf-8")
    ignored: list[str] = []
    for line in out.splitlines():
        # --verbose lines are `<source>:<linenum>:<pattern>\t<path>`
        if "\t" in line:
            ignored.append(line.rsplit("\t", 1)[1])
    return ignored


def test_no_tracked_ignored_files() -> None:
    """No tracked file may be ignored unless allowlisted (#472)."""
    # Arrange: the offending set, minus known-good exceptions.
    unlisted = sorted(
        p for p in _tracked_ignored_paths() if p not in TRACKED_IGNORED_ALLOWLIST)

    # Act / Assert: leak class of #454/#455/#472 must fail CI by name.
    assert not unlisted, (
        "tracked-but-ignored files found (gitignore does not cover tracked "
        "files; either `git rm --cached` them or, if legitimate, add them to "
        f"TRACKED_IGNORED_ALLOWLIST with a reason) — {unlisted}")


def test_allowlist_has_no_stale_entries() -> None:
    """Allowlist entries must still be tracked AND still be ignored.

    A hygiene entry that stops being needed (rule changed, file untracked,
    file renamed) must be removed — otherwise the allowlist rots into a
    blind spot.
    """
    actual = set(_tracked_ignored_paths())
    stale = sorted(
        entry for entry in TRACKED_IGNORED_ALLOWLIST if entry not in actual)
    assert not stale, (
        "stale TRACKED_IGNORED_ALLOWLIST entries (no longer tracked-but-"
        f"ignored; delete them) — {stale}")


if __name__ == "__main__":  # pragma: no cover
    sys.exit(0)
