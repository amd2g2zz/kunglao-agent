# -*- coding: utf-8 -*-
"""Zero-residue guard for the retired RL faces.

Every module here is a dead-input or bypass face this card deletes;
production code (scripts/ + hooks/, non-test) must not keep the file,
import it, or reference its name. The guard ran RED first (the faces
still existed) and stays green forever after as the anti-regrowth pin.

Deferred by design (NOT in this card's lists): ``rlvr/meta_context``
(reward_signal's rubric-trigger feature assembler, kept),
``pending_settlements`` (the decide payload key, a live contract
face),
``rlvr/meta_arms`` (the tempering constant survives on the posterior
bank's warm face), ``rlvr/disposition`` / ``rlvr/interruption`` /
``rlvr/route_ledger`` (live vocabulary consumers), and
the q_cells ``judge_bonus`` bank constants (fold unification, segment 2).
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

#: modules this card deletes outright
RETIRED_MODULES = (
    "scripts/rlvr/transition_ledger.py",
    "scripts/rlvr/orphan_resolver.py",
    "scripts/rlvr/l1_planner.py",
    "scripts/rlvr/l1_cells.py",
    "scripts/rlvr/refutation_fold.py",
    "scripts/rlvr/disposition_producer.py",
    "scripts/rlvr/disposition_reward.py",
    "scripts/rlvr/disposition_measure.py",
    "scripts/rlvr/censored_review.py",
    "scripts/rlvr/judge_bonus.py",
    "scripts/rlvr/meta_policy.py",
    "scripts/rlvr/meta_retrieval.py",
    "scripts/rlvr/signal_binding.py",
    "scripts/rlvr/policy_compare.py",
    "scripts/rlvr/strategy_store.py",
    "scripts/rlvr/marl.py",
    "scripts/planning_actions.py",
    "scripts/rlvr/strategic_action.py",
    "scripts/intelligent_scheduling.py",
    "scripts/scheduling_selection.py",
    # segment 3: the asynchronous settlement chain — the synchronous
    # environment owns the whole inner loop now
    "scripts/rlvr/settlement_wire.py",
    "scripts/settle_round_credit.py",
    "scripts/rlvr/step_credit.py",
    "scripts/rlvr/step_settle.py",
    "scripts/rlvr/seven_step.py",
    "scripts/rlvr/loop_dispatch.py",
    "scripts/rlvr/rollout_relay.py",
)

#: names whose word must vanish from production python entirely
RETIRED_WORDS = (
    "transition_ledger",
    "orphan_resolver",
    "l1_planner",
    "l1_cells",
    "refutation_fold",
    "disposition_producer",
    "disposition_reward",
    "disposition_measure",
    "censored_review",
    "meta_policy",
    "meta_retrieval",
    "signal_binding",
    "policy_compare",
    "sweep_orphan_launches",
    "_top1_enforcement",
    "check_step_settled",
    "_sample_reconciliation",
    "_method_adopted_input",
    "_accepted_tool_input",
    "_inject_strategy",
    "_bank_l1_rollout_return",
    # the fold unification (one posterior): the two-face folds, their
    # shared engine and the a1-row gate are single-fold faces now
    "selection_fold",
    "selection_fold_rows",
    "micro_fold",
    "_fold_face",
    "_is_a1_row",
    "observe_judge_bonus",
    # the quarantine faces (open vocabulary): the other(...) escape and
    # its triage route are grammar-gated arms now
    "append_quarantine_row",
    "parse_other_detail",
    "_refuse_other_escape",
    # the relative-advantage transform (one update rule)
    "KUNGLAO_RELATIVE_ADVANTAGE",
    # the learning key is the scenario signature: the frozen task-open
    # anchor face is gone from every production read/write
    "task_open_signature",
    # one posterior: the compose store adapter and its seven weighting
    # layers left the draw; the open support and the Policy class carry
    # the selection now
    "strategy_store",
    "marl",
    "PosteriorStrategyStore",
    "method_sample",
    "method_sample_golden",
    "reconcile_declaration",
    "_current_candidate_support",
    "read_negatives",
    "record_negative_knowledge",
    "crystallize_claim_terminal",
    # the policy tier, the strategic episode face and the scheduling
    # layer left the vocabulary with their recording faces
    "planning_actions",
    "intelligent_scheduling",
    "scheduling_selection",
    "actuate_distill",
    "plan_segment",
    # the settlement legs (one settle face, one pricing point): the
    # ladder, the residual calibration, the blind wire, the async chain
    "settlement_wire",
    "settle_round_credit",
    "step_credit",
    "step_settle",
    "seven_step",
    "rollout_relay",
    "loop_dispatch",
    "_bank_q_cell_credit",
    "bank_micro_calibration",
    "_calibration_delta",
    "budget_overrun",
    "settlement_route",
    "round_credit",
    "park_blind_input",
    "settle_parked",
    "settler_input",
    "check_blind_input",
)

_SCAN_DIRS = ("scripts", "hooks")


def _production_py_files() -> list[Path]:
    out: list[Path] = []
    for base in _SCAN_DIRS:
        for p in (ROOT / base).rglob("*.py"):
            name = p.name
            if "test" in name or name.startswith("mock_"):
                continue
            if "__pycache__" in str(p):
                continue
            out.append(p)
    return out


def test_retired_modules_are_gone():
    leftover = [rel for rel in RETIRED_MODULES
                if (ROOT / rel).is_file()]
    assert not leftover, f"retired modules still on disk: {leftover}"


@pytest.mark.parametrize("word", RETIRED_WORDS)
def test_no_production_reference(word: str):
    pattern = re.compile(rf"\b{re.escape(word)}\b")
    hits: list[str] = []
    for p in _production_py_files():
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if pattern.search(text):
            hits.append(str(p.relative_to(ROOT)))
    assert not hits, f"{word!r} still referenced in production: {hits}"
