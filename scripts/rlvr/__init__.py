# -*- coding: utf-8 -*-
"""rlvr — the RLVR package surface.

The real consumption shape is submodule-direct (``from rlvr.marl import
record_negative``): this ``__init__`` keeps one ``from . import`` line
per submodule (so ``rlvr.<submodule>`` resolves after a bare
``import rlvr``) and ``__all__`` enumerates exactly the submodule names
with at least one external consumer — enforced by
tests/test_rlvr_facade_756.py (drift IS a test failure). Design:
``scripts/rlvr/README.md``.

Submodule design notes live in the README face map; the per-module
detail is each module's own docstring.
"""

from . import action_params
from . import attribution
from . import authorization
from . import censored_review
from . import chain_compiler
from . import commit_semantics
from . import compose
from . import consolidated_ledger
from . import belief
from . import constants_ref
from . import credit_keys
from . import crystallize
from . import dashboard
from . import decision_context
from . import dispatch_reject
from . import dispatch_selection
from . import dts_stream
from . import disposition
from . import disposition_measure
from . import disposition_producer
from . import disposition_reward
from . import distill_dgate
from . import distill_rollout
from . import distill_score
from . import ecpo
from . import episode_pool
from . import episode_schema
from . import event_harness
from . import event_looper
from . import event_sources
from . import seven_step
from . import production_terminal
from . import expansion
from . import face_spans
from . import family_playbook
from . import feature_prior
from . import hypotheses
from . import invariants
from . import l1_cells
from . import l1_planner
from . import interruption
from . import judge_bonus
from . import key_freeze
from . import launch_stash
from . import ledger
from . import learning_seal
from . import loop_dispatch
from . import marl
from . import meta_context
from . import meta_policy
from . import meta_retrieval
from . import meta_arms
from . import obstacles
from . import orphan_resolver
from . import parking
from . import playbook
from . import playbook_distill
from . import policy_compare
from . import pool_indexer
from . import pool_scheduler
from . import posteriors
from . import pricing
from . import prediction_ledger
from . import priors
from . import probe_face
from . import prompt_templates
from . import q_cells
from . import recipe_arms
from . import recall_ledger
from . import refutation_fold
from . import reward
from . import reward_signal
from . import rollout_timer
from . import rollout_timer_host
from . import rollout_chain
from . import rollout_relay
from . import route_arms
from . import route_ledger
from . import rubric
from . import scalar
from . import settlement_feed
from . import settlement_scorer
from . import settlement_wire
from . import signal_arrival
from . import signal_binding
from . import signal_guard
from . import skill_arms
from . import skill_exemption
from . import skill_store
from . import skill_usage
from . import source_reliability
from . import state
from . import step_credit
from . import step_ledger
from . import step_record
from . import step_settle
from . import stopping
from . import strategic_action
from . import strategy_store
from . import terminal_delivery
from . import termination
from . import timeout_triage
from . import transition_ledger
from . import triples
from . import verification_debt
from . import winrate
from . import deliverable_checker

__all__ = [
    "action_params",
    "attribution",
    "authorization",
    "belief",
    "censored_review",
    "chain_compiler",
    "commit_semantics",
    "compose",
    "consolidated_ledger",
    "constants_ref",
    "credit_keys",
    "crystallize",
    "decision_context",
    "deliverable_checker",
    "dispatch_reject",
    "ecpo",
    "dispatch_selection",
    "dts_stream",
    "disposition",
    "disposition_measure",
    "disposition_producer",
    "disposition_reward",
    "distill_dgate",
    "distill_rollout",
    "distill_score",
    "episode_pool",
    "event_harness",
    "event_looper",
    "event_sources",
    "seven_step",
    "production_terminal", "disposition_producer",
    # pool_indexer lives OUT of __all__ by the facade external-consumer scan:
    # its consumers are the submodule-path import
    # (eval_loop_runner: "from rlvr.pool_indexer import value_table") and
    # the in-package faces (playbook) — the facade test's external scan
    # counts "from rlvr import X" forms only, so exporting it here reads as
    # decorative. The module itself is ALIVE.
    "expansion",
    "face_spans",
    "family_playbook",
    "feature_prior",
    "hypotheses",
    "invariants",
    "interruption",
    "judge_bonus",
    "l1_cells",
    "l1_planner",
    "key_freeze",
    "launch_stash",
    "ledger",
    "learning_seal",
    "loop_dispatch",
    "marl",
    "meta_arms",
    "meta_context",
    "meta_policy",
    "meta_retrieval",
    "obstacles",
    "orphan_resolver",
    "parking",
    "playbook",
    "playbook_distill",
    "policy_compare",
    "posteriors",
    "pricing",
    "prediction_ledger",
    "priors",
    "probe_face",
    "prompt_templates",
    "q_cells",
    "recall_ledger",
    "recipe_arms",
    "refutation_fold",
    "reward",
    "reward_signal",
    "rubric",
    "rollout_chain",
    "rollout_relay",
    "rollout_timer",
    "rollout_timer_host",
    "signal_binding",
    "signal_guard",
    "route_arms",
    "skill_store",
    "skill_usage",
    "skill_arms",
    "skill_exemption",
    "route_ledger",
    "scalar",
    "settlement_feed",
    "settlement_scorer",
    "settlement_wire",
    "source_reliability",
    "state",
    "step_credit",
    "step_ledger",
    "step_record",
    "step_settle",
    "stopping",
    "strategic_action",
    "strategy_store",
    "terminal_delivery",
    "termination",
    "timeout_triage",
    "transition_ledger",
    "triples",
    "verification_debt",
    "winrate",
]
