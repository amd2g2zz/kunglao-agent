# -*- coding: utf-8 -*-
"""event_taxonomy.py — 25-class event taxonomy for kunglao event sources (#309, merged #287).

Absorbed idea: amruth-sn/kong events.py:19-62 (a fixed event classification
taxonomy), re-implemented for kunglao's EXISTING sources — no new state
format, no TUI (explicitly rejected: the Claude Code base ships its own
interface). Output feeds the Claude-native interface:

    statusline JSON (statusline_json) — compact counts + alerts
    per-round digest (round_digest_text) — short mechanical text

Sources scanned (all pre-existing; row contracts mirror the PRODUCERS, not a
new vocabulary — every mapping value below is emitted by real code):
    <ws>/ledger.jsonl                 kunglao_record event stream
    <ws>/runs/logs/kunglao-*.jsonl    kunglao_log event stream (same contract)
    <ws>/.convergence_ledger.jsonl    convergence snapshot / outcome rows
    <ws>/runs/worker-status-*.md      worker log; last `status:` line wins
                                      (lib_kunglao convention); vocab =
                                      in-progress / done / blocked
                                      (agents/kunglao-worker.md; convergence_check)
    <ws>/claim-register.yaml          claim status states (state-derived view)
    <ws>/blockers/*.md                active = file WITHOUT "INVALIDATED" marker
                                      (convergence_check._active_blockers);
                                      resolved = INVALIDATED marker or file in
                                      blockers/.resolved/ (stale_blocker_prune)
    <ws>/runs/verify-redteam-*.md     red-team verdict activity
    failure_analysis_gate             gate_blocked = scan_workspace entries with
                                      state == "BLOCKED" (same source priority.py
                                      consumes for its failure-blocked set)

Taxonomy (25 classes):
    ledger stream      : fact_written, fact_verified, claim_promoted,
                         claim_refuted, failure_recorded, intent_opened,
                         intent_closed
    convergence ledger : snapshot, outcome_passed, outcome_partial,
                         outcome_failed, operator_action
    workers            : worker_started (first status line is in-progress —
                         the worker contract's opening line), worker_step
                         (last line in-progress, fresh), worker_completed
                         (last done), worker_failed (last blocked),
                         worker_stuck (last in-progress, heartbeat stale
                         > STUCK_MINUTES — liveness_policy, #597)
    claim states       : claim_partial, claim_deferred, claim_superseded,
                         claim_dead
    blockers/gates     : blocker_opened (active blocker file),
                         blocker_resolved (INVALIDATED / .resolved/),
                         gate_blocked (failure-analysis gate BLOCKED entries)
    red-team           : redteam_verdict
"""
from __future__ import annotations



# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
import sys
_IMPORT_DEGRADED: list[str] = []
import argparse
import json
import sys
import time
import yaml
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from _hooks_path import load_hooks_lib  # #863 Family B: loader delegation (#671 authority)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError) as exc:
    _IMPORT_DEGRADED.append(f"module: {type(exc).__name__}: {exc}")

def _worker_protocol():
    """hooks/lib_kunglao.py — THE worker-liveness protocol owner (#444).
    #863 Family B: the by-path prologue collapsed into the canonical loader
    (hooks/_path_hygiene.load_hooks_lib, via scripts/_hooks_path) — the
    unique-name + by-path semantics are unchanged."""
    return load_hooks_lib()


# real worker heartbeat convention: the stuck threshold is owned by
# scripts/liveness_policy.py (#597 — THE liveness-minutes single source;
# restating a hard number here would rot silently when the value changes).
from liveness_policy import STUCK_MINUTES  # noqa: E402
from kunglao_log import iter_jsonl, warn  # noqa: E402  (Family K single source; canonical tracer)
from contracts import EVENT_FIELD  # noqa: E402  (#102 event-field schema single source)
STUCK_SECONDS = STUCK_MINUTES * 60

# ---------------------------------------------------------------------------
# taxonomy (25 classes)
# ---------------------------------------------------------------------------

FACT_WRITTEN = "fact_written"
FACT_VERIFIED = "fact_verified"
CLAIM_PROMOTED = "claim_promoted"
CLAIM_REFUTED = "claim_refuted"
FAILURE_RECORDED = "failure_recorded"
INTENT_OPENED = "intent_opened"
INTENT_CLOSED = "intent_closed"
SNAPSHOT = "snapshot"
OUTCOME_PASSED = "outcome_passed"
OUTCOME_PARTIAL = "outcome_partial"
OUTCOME_FAILED = "outcome_failed"
WORKER_STARTED = "worker_started"
WORKER_STEP = "worker_step"
WORKER_COMPLETED = "worker_completed"
WORKER_FAILED = "worker_failed"
WORKER_STUCK = "worker_stuck"
CLAIM_PARTIAL = "claim_partial"
CLAIM_DEFERRED = "claim_deferred"
CLAIM_SUPERSEDED = "claim_superseded"
CLAIM_DEAD = "claim_dead"
BLOCKER_OPENED = "blocker_opened"
BLOCKER_RESOLVED = "blocker_resolved"
GATE_BLOCKED = "gate_blocked"
REDTEAM_VERDICT = "redteam_verdict"
OPERATOR_ACTION = "operator_action"

ALL_EVENT_TYPES = [
    FACT_WRITTEN, FACT_VERIFIED, CLAIM_PROMOTED, CLAIM_REFUTED, FAILURE_RECORDED,
    INTENT_OPENED, INTENT_CLOSED,
    SNAPSHOT, OUTCOME_PASSED, OUTCOME_PARTIAL, OUTCOME_FAILED, OPERATOR_ACTION,
    WORKER_STARTED, WORKER_STEP, WORKER_COMPLETED, WORKER_FAILED, WORKER_STUCK,
    CLAIM_PARTIAL, CLAIM_DEFERRED, CLAIM_SUPERSEDED, CLAIM_DEAD,
    BLOCKER_OPENED, BLOCKER_RESOLVED, GATE_BLOCKED, REDTEAM_VERDICT,
]

# ---------------------------------------------------------------------------
# #459 controlled emit-action vocabulary (the WRITE side word table)
# ---------------------------------------------------------------------------
# ALL_EVENT_TYPES above classifies workspace STATE (25 classes, pinned by
# test_catalog_has_exactly_25_types — do not extend casually). EMIT_ACTIONS
# is the sibling contract for the write side: every kunglao_log.emit(...,
# action=...) call site must draw its word from this list. Anchored by
# tests/test_event_stream_adoption.py — a literal outside the list turns the
# suite red (issue #459 acceptance: "action 字段 100% 来自受控词表").
#
# Registration discipline mirrors the 25-class table: one word per EMIT FACE
# (not per module), lowercase snake_case; detail carries the free text, the
# exit field carries the rc. Words already emitted by real producers were
# incorporated verbatim (grep 2026-08-20):
#   claim_migrate  kunglao_record.py        register migration mirror
#   verify         kunglao_verify.py        verification verdict mirror
#   converge       convergence_check.py     per-round DECISION
#   failure_blocked failure_analysis_gate  BLOCKED, stale-coverage flavor
#   dispatch       worker_budget.py         #461 dispatch linkage event
#   priority_deviation dispatch_gate.py    #496 top-1 deviation, excused
#   capability_switch   dispatch_gate.py    #496 card switch, disproof shown
# #459 adopted faces:
#   ask_back / must_stop / must_ask / ladder_required /
#   death_verdict_rejected / plan_stall    ask_for_direction_gate TYPE A-E
#   top1_reject / capability_reject        dispatch_gate #496 REJECT faces
#   stale_plan_on_new_evidence             plan_drift_detector class-7 WARN
#   plan_repair_overdue / plan_repair_verified
#                               plan_drift_detector issue-281 bounded-window amendment faces
#   analysis_recorded / analysis_blocked    failure_analysis_gate #495 face
#   write_blocked        write_guard.py / worker_budget  #532 carrier write refusal
#   lesson_citation / lesson_burn / lesson_match / lesson_deprecated
#                                 lessons_telemetry #526 CBM + tombstone face
#   lesson_stage_transition failure_analysis_gate nursery draft→active (#525)
#   install_attempt / install_declined / install_failed
#                                toolchain_install #700 per-item install events
#   git_snapshot_skipped  kunglao_upgrade.py / kunglao-init.py  #739 git snapshot WARN faces
#   case_vacuous / oracle_cadence_warn   oracle_cadence #132 settlement-cadence faces (the reward channel's caller made mechanical + loud)
EMIT_ACTIONS = [
    "acceptance_coverage_decreased",  # #146 oracle_runner case-retirement coverage-drop WARN
    "agents_refresh",     # #755 A2 upgrade L2 subagents re-copy face
    "analysis_blocked",
    "analysis_recorded",
    "apkid_candidates",   # #669 hypothesis_seeder apkid→competitor_group extension
    "approach_demoted",   # issue 302 D1: approach-class demotion decision face (target_ladder)
    "ask_back",
    "bet_filed",          # #711 falsifiable-bet filing face (think seat)
    "bet_settled",        # #711 bet settlement (confirmed/refuted) face
    "bridge_lint_findings",  # issue 252 hypothesis-bridge cold-start lint findings (digest face)
    "candidate_landed",   # online distillation: a distilled candidate landed in the run-local tool shelf (tools-local, with provenance manifest)
    "capability_dormant",  # #600 one-time dormant WARN face: the capability tooth is a no-op while no claim carries obstacle_for
    "capability_gate_error",  # owner ruling 2026-09-28: _capability_guard gate ERROR -> durable fail-closed REJECT
    "capability_probe_fail_open",  # #812: the probe consultation itself failed (infra) — fail-open trace, never gates
    "capability_probe_reject",  # #812: dispatch-gate capability probe FAIL — the family's required fact is down, dispatch refused with an alternative arm
    "capability_probe_unverified",  # #812: a REQUIRED family fact is skip/unprobed — dispatch proceeds, the zero-root-check visibility face (the incident: logs showed none)
    "capability_reject",
    "capability_switch",
    "carrier_drift",      # #829 cross-carrier consistency gate: register/_INDEX/notes/facts drift face
    "case_bank_refused",  # #110 settlement->case-bank append refused (fail-open WARN face)
    "case_priors_seeded",  # #110 cold-start case-bank prior injection face
    "case_vacuous",       # #132 cadence separation observation: a case greened under >=2 distinct candidate clients (outcome invariant across the hypothesis space — the empirical twin of #126's declared update_map)
    "chain_decision",     # the event-loop chain-level decision: one rollout-chain plan (claim + family + prior chains), recorded by decide_chain
    "channel_default",    # #727 init channel degradation/guidance WARN
    "claim_migrate",
    "claim_park",         # #955 censored-env escrow park (rlvr/parking.py)
    "claim_revive",       # #634 PARK → OPEN revival (mission_stall.revive)
    "claim_settled",      # #880 claim terminal-transition settlement row (write_guard register-carrier ALLOW face)
    "claim_unpark",       # #955 env-repair resume: escrow release (rlvr/parking.py)
    "claudemd_merge",     # #755 G3 collect-and-merge rebuild face
    "cockpit_ratio_alarm",  # #801 Face 3: machine:analysis ratio > 1 — harness out-competing the analysis
    "cockpit_sample",   # #873 per-checkpoint cockpit persistence: V/D/ETA + burn cost face
    "compact_continuity",  # issue 434 PreCompact strategy-continuity injection face
    "constitution_injected",  # issue 434 SessionStart constitution injection (once per session)
    "context_manifest",  # issue 293 dispatch-assembly context inventory (cards/plan/siblings/providers)
    "converge",
    "correction_route",  # the mechanical stuck/stale route: env_anomaly holds the replan, else full replan
    "credit_unattributable",  # a terminal claim whose dispatch was attempted but never committed: its credit can never be banked (claim + reason + trace sources in the detail)
    "death_verdict_rejected",
    "decide_fail_open",   # #569 kunglao-decide._conservative_blocked exception face
    "decision_snapshot",  # #818 batch-1: decide() per-verdict input snapshot
    "decision_turn",      # one decision turn consumed (source/gap/latency on the detail; the wake-contract instrument)
    "detector_eval",      # #127 a detector ran (detail JSON carries `detector` name + counters)
    "detector_fired",     # #127 a detector FIRED on the pathology it exists for (liveness evidence)
    "dispatch",
    "dispatch_skipped",  # a decision named a target but a gate refused / no slot (worker_budget _reject chokepoint + dispatch_gate reject tail)
    "disposition_recorded",  # the one evidence-gated disposition row per episode (rlvr/disposition.write_row)
    "disposition_signal",  # the bounded reward-face choice signal per episode (rlvr/disposition_reward.settle_disposition)
    "distill_attempt",    # online distillation: a distillation act dispatched (phase=dispatched) or the production closure's trigger signal (phase=triggered)
    "distill_result",     # online distillation: per-attempt validation + sample-as-oracle outcome (rejections and phase=refused budget refusals included)
    "distill_rollout",    # issue-365 the distillation engine: one `distill-rollout/1` attempt or consumption settlement row (item/strategy/score/product/reward in the detail)
    "drift_verifier_passthrough",  # dispatch_gate: verifier dispatch allowed through the drift blocker (the remediation face, observed)
    "env_incident",       # #718 violation_capture traceback/env-crash face
    "env_ledger_refresh",  # #755 A5 env-manifest ledger backfill/refresh face
    "env_premise_contradiction",  # premise gate: env premise contradicts a liveness PASS — probe wins (SUSPECT + one-shot re-probe)
    "envelope_timeout",   # P6 guards: tier-envelope TIMEOUT terminal step row (actual spend/calls ride detail; settlement triage feeds from it)
    "epistemic_claims_minted",  # issue 293 plan_epistemics mint face: epistemic claims + PQ seeds
    "epistemic_coverage",  # issue 250 settle-time epistemic-coverage annotation (sort-shaped, never blocking)
    "error",              # #944 the severity wrapper's log-then-raise row (guard boundaries; the caller keeps the raise)
    "evidence_certified",  # #803 evidence_certify: a claim's evidence chain certified (byte-exact+fresh-input row minted, sealed, replay-pinned)
    "evidence_pin_blocked",  # evidence_pin_guard: write refused on a checker-consumed sha-pinned artifact
    "evidence_replayed",  # #803 evidence_certify: a certification row re-executed its own replay instruction byte-consistently (the certify->replay->result pin, observed)
    "fact_status_synced",  # the promotion write-back row: a PROVEN settlement synced the citing facts' frontmatter (synced + fully named skips ride the detail)
    "failure_blocked",
    "family_arms_minted",  # issue 252 hypothesis_bridge family-arm claim mint face
    "family_confirmed",    # issue 252 family ledger sync: family confirmed by a positive arm
    "family_ensured",      # issue 252 hypothesis_bridge idempotent family-scaffold creation
    "family_refuted",      # issue 252 family ledger sync: all arms settled negative
    "family_superseded",   # issue 252 family ledger sync: competing hypothesis superseded
    "family_sync_failed",  # issue 252 guarded sync failure WARN (claim_migrator post-settlement face)
    "gate_sample_failed",  # #773 W2: the gate's sampler draw hiccuped (fail-open cold gap)
    "gate_warn",  # #801 Face 2: a format/self_health-class gate rejection DEMOTED to WARN (no block)
    "git_anchor_skipped",  # #753 pre-migration rollback anchor untakeable (git missing/failed) — kunglao_upgrade
    "git_snapshot_skipped",  # #739 WARN faces — kunglao_upgrade (snapshot untakeable: git missing/failed) + kunglao-init (workspace snapshot skip)
    "global_hook_purge",  # #143 upgrade purge of legacy global kunglao hooks (backup/skip/noop faces)
    "granularity_fault",  # P6 guards sizing discipline: a TIMEOUT whose window produced nothing (zero artifacts x zero fan-out) — the forced-split counter face
    "granularity_reject",  # issue 293 claim_granularity --check monolithic verdict face
    "guard_dormant",  # issue 304 fix-as-guard: a wired guard with zero fire records across the settlement window (WARN-level finding, ledger-deduped)
    "guard_fired",  # issue 304 fix-as-guard fire record: a wired guard's check FIRED (detail JSON carries the guard identity: check_reference)
    "guard_missing",  # issue 304 fix-settlement refusal face: the fix record carries no wired guard evidence (GUARD_MISSING)
    "guard_unresolved",  # issue 304 fix-settlement refusal face: guard evidence present but file/anchor not found (GUARD_UNRESOLVED)
    "handroll_warn",      # issue 243 WARN floor: >50-line workspace script matching an available CLI/toolbox capability word (never a REJECT)
    "harness_drift",  # exp3 Part A, boundary widened by the P1 audit: a spawned session escaped its workspace and modified the integrity surface (harness: agents/hooks/skills/scripts; graded: eval/v1/tasks/**) — drift detected at session exit, files restored from HEAD, session row marked harness_contaminated (eval_loop_runner)
    "harvest_landed",     # #477 workspace script harvest landing
    "harvest_scan",       # #477 workspace script harvest sweep
    "hypothesis_admission_fail_open",  # #109 store-read failure WARN face — admission not enforced, dispatch proceeds
    "hypothesis_admission_reject",  # #109 PQ first-dispatch admission REJECT face (empty competitor field)
    "hypothesis_seed",    # #662 PQ scaffold seeding
    "hypothesis_superseded",  # #759 note-supersedes-hypothesis wiring (K3)
    "hypothesis_supply_fail_open",  # supply-admission carrier-outage WARN face — not enforced, dispatch proceeds
    "hypothesis_supply_reject",  # supply-admission REJECT face: claim without a linked open hypothesis
    "infeasible_candidate",  # #823 A4 doomed-trajectory early-stop signal
    "infeasible_filed",     # #815 gated INFEASIBLE proposal filed (DEFERRED)
    "infeasible_woken",     # #815 wake face: infeasible-DEFERRED revived
    "info",               # #944 the severity wrapper's operator-milestone row (loop milestone EVENTS ride the #915 telemetry face, not this word)
    "install_attempt",    # #700 toolchain_install per-item install events
    "install_declined",   # #700 toolchain_install per-item install events
    "install_failed",     # #700 toolchain_install per-item install events
    "install_reference_scan",  # #752 upgrade end-step sweep — stale cross-install refs reported+rewired (WARN-only face)
    "intent_unparsed",   # #105 dispatch intent declaration unparseable/declined (fail-open face)
    "investment_arc_close",  # issue 293 hypothesis-campaign arc close: value attribution lands HERE only
    "investment_arc_open",   # issue 293 hypothesis-campaign arc open: budget/max_runs/stop_condition face
    "ladder_reject",      # issue 293 target_ladder settlement-gate block face (walk/inventory/siblings)
    "ladder_required",
    "lane_capability_reject",  # R2 env floor: dispatch into a DOWN capability refused
    "lesson_burn",
    "lesson_citation",
    "lesson_deprecated",
    "lesson_match",
    "lesson_stage_transition",  # #525 lessons nursery draft → active
    "lifecycle_completed",  # #58 S2 subagent delivered (digest may ride detail)
    "lifecycle_failed",   # #58 S2 subagent terminated with failure
    "lifecycle_reaped",   # #58 S2 subagent torn down without completion
    "lifecycle_spawned",  # #58 S2 subagent lifecycle: Task-spawn observed
    "lifecycle_stalled",  # #58 S2 stall detector fired on the subagent
    "lifecycle_started",  # #58 S2 first subagent output observed
    "mcp_scaffold_refresh",  # #755 A4 .mcp.json init-parity backfill face
    "mech_reject",        # #878 scheduler registry schema-gate REJECT face (fail-closed, nothing ran)
    "mech_run",           # #878 one scheduler pass: ran/skipped/dropped mechanisms + event classes
    "mint_refused",       # issue 293 guarded-mint refusal face (hypothesis_bridge / target_ladder / claim_granularity)
    "missing_rollout",    # #800 R2 dispatch-ledger gap face: committed dispatch + terminal claim, no banked settlement (production C-005 silent lie)
    "mission_snapshot",   # #823-P1 mission ledger coverage/value checkpoint
    "mission_stall",      # #634 mission-level stall fingerprint (ΔV_m flat × K)
    "must_ask",
    "must_stop",
    "observation",        # #157 oracle_runner per-case result row (id/status + #146 forensics summary class) — the reward signal's event face
    "operator_observation",  # issue 434 UserPromptSubmit operator-intent observation row (pure recording)
    "operator_sanction_deferral",  # the completion-gate operator CLI's human-only deferral seal face (loud, mint-sanction)
    "oracle_cadence_warn",  # #132 settlement-cadence loud faces: broken client (all-red) / missing registered client / case-set refusal / runner failure — never a silent skip
    "oracle_case_error",  # one oracle case file the runner refuses: file, case id, offending field and fix hint in the detail (one row per distinct error fingerprint)
    "oracle_case_minted",  # the growth loop's mint-oracle face: a model-authored case passed admission and armed (the machine validated, never authored)
    "oracle_client_produced",  # the growth loop's client producer: the scaffold client passed load_client + the quality gate and landed (the arming gate's green face)
    "oracle_client_refused",  # the growth loop's client producer: a dead instrument refused before it landed (fail-closed arming, loud)
    "oracle_probe_t1",    # issue 429 §1 T1 ladder rung: mid-round oracle probe batch fired on a long round (verification_ladder)
    "orchestrator_mcp_reject",  # #601 main-agent direct MCP host-channel REJECT face (orchestrator_tool_guard)
    "orchestrator_tool_violation",  # #608 orchestrator Bash-face analysis-binary WARN (emitted since #608; registered late — its literal hides behind a parenthesized emit arg)
    "plan_drift_crashed",  # #102 dispatch_gate: plan_drift --auto crash face (fail-open, observed)
    "plan_repair_overdue",  # issue-281 drift REJECT un-repaired past the bounded window (escalation face)
    "plan_repair_verified",  # issue-281 drift amendment landed within the window (verification face)
    "plan_review",        # #822 stage-plan review ritual: maintain/adjust/replan verdict face
    "plan_stall",
    "platform_run_start",  # the run-start support-matrix row: host class declared (duties proceed) or undeclared (loud refusal, closure duties refused)
    "policy_action",  # the event-loop face's one-ledger-row-per-turn action record (actor=event_loop)
    "policy_state_projected",  # #769 the round close projected runs/policy-state.json (scripts/policy_state; the statusline policy face's producer row)
    "posterior_update",  # #157 record_posteriors per-verdict Bernoulli delta (alpha/beta before->after + report-hash trigger) — belief evolution as an event stream
    "pq_claims_minted",  # the event-loop decide face seeded the unanswered task_spec primary questions (claims born OPEN with their answers_question link)
    "pq_posterior_update",  # record_pq_updates per-event PQ-categorical delta (signed delta_h_bits + h_standing_bits + applied/skipped status) — ΔH goes live
    "priority_deviation",
    "probe_infra_dead",  # issue 303 D2 dead-instrument routing: a probe that cannot prove liveness produced NO evidence — infra repair item, never a business observation
    "probe_price",  # issue-760 pricing face: the supply-admission read's advisory price trace at the approval point
    "probe_price_fail_open",  # issue-760 pricing face: the price read's outage trace (never gates)
    "promotion_refused",  # a ->PROVEN transition attempt refused by the register evidence gate (one row per refused claim)
    "prompt_template_rendered",  # dispatch_gate Card A: an envelope-declared prompt_template rendered at the ALLOW tail (template id + version in the detail)
    "proven_waiver_used",  # #819 justified waiver consumed by the PROVEN evidence gate
    "rank_feeds",        # #157/#792 priority_ratio per-RUN case-value feeds + input fingerprint (claims/evidence/posterior hashes; rng_base retired as null) — replayable ranking
    "read_targets_advisory",  # coordinates-first dispatch (v1 phase: advisory) — read_targets block status (ok/missing/opt_out/malformed), logged never gating
    "read_targets_gate",  # coordinates-first dispatch (v2: enforced) — same status payload; missing/malformed REJECTs
    "recall_hybrid",      # rc7 s0b (#1264): one row per hybrid retrieval — {query, alpha, n_candidates, top_k}; the rerank-feature tuning face
    "recall_injected",    # #814 recall hook injected knowledge files
    "recall_skip",        # #814 recall hook pass-through with attribution
    "recipe_deviation",   # #695 declared tool-chain recipe != the gate's own arm draw (recorded decision, never a reject; registered/unregistered + reason ride detail)
    "redo_leak_warn",     # #772 dispatch_gate redo-prompt value-overlap WARN face
    "register_mutated",  # a claims-register write passed every gate and landed (write_guard register ALLOW face)
    "reject",             # hooks/env_check_gate teammate-pollution reject face (#233)
    "renew",              # #619 hook_activation TTL renewal face
    "result_digest",      # #58 S2b result-summary face: files_written/claims_touched/verdict
    "retro_policy",       # policy retro window face (advisory step)
    "retro_report",       # #882 settlement retro report face (runs/<ts>-retro-<claim>.md)
    "rho_checkpoint",     # #823 P2 N-arm V/D/ETA shadow signal face
    "rho_pair",          # #823-P2 (rho,z) checkpoint pairing face
    "rollout_budget_armed",  # the rollout timer committed a budget (start face; budget/base/coeff ride detail)
    "rollout_budget_canceled",  # the rollout timer retired early (remaining budget rides detail)
    "rollout_budget_expired",  # the deadline fired: the rollout is killed at budget (remaining 0.0 rides detail)
    "rollout_settled",    # unified-reward tick face: adapters + settlement summary per rollup run
    "rollup_sweep",       # #762 tick-side mechanical rollup of terminal claims
    "route_abstained",    # the tool-chain router's abstention face: no rule fired for the lane/state — the agent self-disposes (detail carries lane + reason; the abstention IS the learning corpus)
    "rt_read_blocked",    # rt_read_barrier: maker-face read refused for a red-team act
    "runtime_value_rotation",  # #341 same-slot value-join induction: >=2 distinct value_fingerprints under one (claim, subject_slot)
    "sample_deviation",   # #691 the declaration-vs-sampler deviation record: declared family != the gate's own draw (recorded decision, never a reject; reason rides detail)
    "script_harvested",   # #477 per-script classification (landed/archived)
    "settlement_ruled",   # the blind settlement scorer: one row per ruling (verdict tier + the deterministic rails in detail; refusal_rail names the stopping rail)
    "siblings_minted",    # issue 293 target_ladder strategy-sibling fan-out mint face
    "signal_binding",     # the signal -> prompt binding provenance row (macro reward / signed micro credit -> the prompt fields emitted)
    "signal_degenerate",  # #773 Gate C: the degeneracy breaker blocker
    "signal_gate_escalate",  # #868 dual-gate: Goodhart/replan-limit escalation
    "signal_gate_pass",      # #868 dual-gate unanimous pass w/ search boundary
    "signal_gate_reject",    # #868 dual-gate rejection w/ disclosure mode
    "signal_routed",         # intent router decision face (user-signal surface)
    "skill_install_staleness",  # #755 A1 executing-install git-lag face
    "slot_decision",      # the pool scheduler: slots granted/occupied/queued + per-task refusal reasons in detail (additive ws param face)
    "split_units_minted",  # issue 293 claim_granularity split fan-out mint face (parent SUPERSEDED rides detail)
    "stale_plan_on_new_evidence",
    "stalled_remedy_admitted",  # STALLED/SPINNING remedy-exemption admit telemetry row (convergence-ledger operator action; the remedy-depth counter source)
    "statusline_snapshot",  # #883 statusline health-snapshot write face (event-driven, #142)
    "strategic_action_recorded",  # the recorded FIGHT/BYPASS/INVEST route choice + propensity (rlvr/strategic_action)
    "t2_queue_built",     # issue 429 §1 T2 ladder rung: round-close priority queue over sides persisted (verification_ladder)
    "taint_candidates",   # #692 WP5 hypothesis_seeder dexdc-taint->competitor extension
    "task_terminal_settlement",
    "terminal_delivery",  # the terminal delivery phase's per-claim row; production emitter: rlvr/terminal_delivery
    "tick_gate_refused",  # P6 guards tick-arming gate: a LOOP-arm launch on an unarmed workspace refused (structured refusal row + stderr, no session)
    "tick_summary",  # one audit row per loop tick joining decision/targets/launched/landed/skipped/promotions (scripts/tick_summary, the derived-JOIN row)
    "timeline_render_skipped",  # issue 293 progress_timeline render skip decisions (view write declined)
    "tool_call",          # #880 real emitter: Agent PostToolUse claim-granularity tool rows (worker_budget_sinks.post_check)
    "toolbox_promotion_proposed",  # issue 243 promotion flag: a workspace script's `promotion: <why>` note reaching the lesson/settlement channel
    "toolchain_manifest_check",  # #755 A6 toolchain-manifest face (code reality)
    "toolfirst_advisory",  # H1 thin-base: demoted tool-first REJECT (missing_marker/self_attestation) — logged, dispatch proceeds
    "toolfirst_pass",     # #880 tool-first gate pass face w/ (keyword→tool) attribution payload
    "toolfirst_reject",   # #880 tool-first gate reject face w/ attribution payload
    "toolfirst_search",   # issue 243 provenance: one row per cited tool-search --find result (keywords -> hit|none)
    "top1_gate_error",    # owner ruling 2026-09-28: _top1_enforcement gate ERROR -> durable fail-closed REJECT
    "top1_reject",
    "trace_allocated",    # #879 dispatch_gate mission-stable trace allocation face
    "trajectory_query",   # rc7 s0a: the on-demand chain query CLI (scripts/trajectory_query) — one row per query, the A1 cost face sees the call
    "triples_regenerated",  # the triples read view: rows extracted + drop counts per reason in detail (a_arm join-miss class)
    "upgrade",            # #726 kunglao_upgrade summary (N->M migration)
    "upgrade_item",       # #726 per-item migration telemetry
    "upgrade_rollback",   # 0.1.6 sweep: failed-migration git rollback face
    "user_signal",           # #868 UserPromptSubmit capture face
    "user_signal_processed", # #868 four-route processing result
    "uv_sync",            # #755 A7 install-venv sync face (WARN-only)
    "verdict_delivered",  # the looper's environment-update gate: a settlement verdict reached the flip face (claim + verdict in the detail)
    "verifier_calibration_broken",  # per-verifier BROKEN face: a verifier one-sided across the whole sample
    "verify",
    "verify_status_change",  # #718 verify_status_watch disk-vs-stream reconciliation
    "violation_sed_tamper",  # #718 violation_capture out-of-band carrier rewrite
    "wake_gap_alarm",     # inter-turn gap / wake-latency bound crossed while dispatchable work exists
    "warn",               # the centralized warn()'s ledger face (one row per dedupe window, actor=telemetry)
    "warn_breaker_tripped",  # #801 R2a: a warn family crossed the repetition bound — ownership action taken (circuit-break/escalate/downgrade)
    "worker_dismissed",   # #244 settle→dispose stop signal (settlement-confirmed dismissal face)
    "write_blocked",
    "write_escalated",  # bash_fact_guard repeat-block ladder crossing (cap-and-escalate; carries file + rules + streak so the orchestrator can reroute)
    "write_guard_waiver_used",  # #820 waiver consumption audit face
    "zero_output_break",  # #823 A4 same-type action thrash circuit face
]

# #102: word -> taxonomy class for the ledger stream. The stream has TWO
# producer faces sharing one scan (classify_workspace reads BOTH
# ledger.jsonl and runs/logs/kunglao-*.jsonl with source="ledger"):
#   - kunglao_record.record_event writes the word in `event_type`
#   - kunglao_log.emit writes the SAME controlled word in `action`
#     (contracts.EVENT_FIELD — #102 drift instance 1: this branch keyed on
#     `event_type` only, so every kunglao_log-shaped row classified as None
#     and the seven classes read as fabricated zeros in statusline/digest)
# One map serves both fields — same seven words, same classes. A word under
# either field that is not in the map classifies as None (never fabricated).
LEDGER_EVENT_MAP = {
    "fact_written": FACT_WRITTEN,
    "fact_verified": FACT_VERIFIED,
    "claim_promoted": CLAIM_PROMOTED,
    "claim_refuted": CLAIM_REFUTED,
    "failure_recorded": FAILURE_RECORDED,
    "intent_opened": INTENT_OPENED,
    "intent_closed": INTENT_CLOSED,
}

OUTCOME_RESULT_MAP = {
    "passes": OUTCOME_PASSED, "confirmed": OUTCOME_PASSED,
    "partial": OUTCOME_PARTIAL, "unverified": OUTCOME_PARTIAL,
    "unverified-with-gap": OUTCOME_PARTIAL,
    "fails": OUTCOME_FAILED, "refuted": OUTCOME_FAILED,
}

# The REAL worker status vocabulary (agents/kunglao-worker.md:54,
# convergence_check._active_workers docstring, worker_pulse:169-188,
# lib_kunglao "last status line wins"). No producer writes any other value.
WORKER_STATUS_MAP = {
    "in-progress": WORKER_STEP,
    "done": WORKER_COMPLETED,
    "blocked": WORKER_FAILED,
}

CLAIM_STATUS_MAP = {
    "PROVEN": CLAIM_PROMOTED, "VERIFIED": CLAIM_PROMOTED,
    "REFUTED": CLAIM_REFUTED,
    "PARTIALLY-VERIFIED": CLAIM_PARTIAL, "PARTIAL": CLAIM_PARTIAL,
    "PARTIALLY_VERIFIED": CLAIM_PARTIAL,
    "DEFERRED": CLAIM_DEFERRED,
    "SUPERSEDED": CLAIM_SUPERSEDED,
    "DEAD": CLAIM_DEAD,
}


def classify_event(event: dict, source: str) -> str | None:
    """Classify one event row from a known source; None when unclassifiable.

    #102: the ledger branch reads both producer faces' word fields —
    `event_type` (kunglao_record) and `action` (kunglao_log.emit,
    contracts.EVENT_FIELD) — through the same LEDGER_EVENT_MAP. The
    event_type face wins when both are present (the words are identical, so
    the result is the same either way)."""
    if source == "ledger":
        word = event.get("event_type") or event.get(EVENT_FIELD)
        return LEDGER_EVENT_MAP.get(str(word) if word else "")
    if source == "convergence":
        row_type = event.get("type") or SNAPSHOT
        if row_type == SNAPSHOT:
            return SNAPSHOT
        if row_type == "outcome":
            return OUTCOME_RESULT_MAP.get(str(event.get("result", "")).strip().lower())
        if row_type == "operator_action":
            return OPERATOR_ACTION
        return None
    return None


def classify_worker_status(status: str) -> str | None:
    return WORKER_STATUS_MAP.get((status or "").strip().lower())


def classify_claim_status(status: str) -> str | None:
    return CLAIM_STATUS_MAP.get((status or "").strip().upper())


# ---------------------------------------------------------------------------
# source scanning
# ---------------------------------------------------------------------------

def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return list(iter_jsonl(
        path.read_text(encoding="utf-8", errors="replace").splitlines()))


def _claim_statuses(ws: Path) -> list[str]:
    """Block-scoped claim status extraction (stdlib-only, mirrors kunglao_status)."""
    p = ws / "claim-register.yaml"
    if not p.exists():
        return []
    statuses: list[str] = []
    in_claim = False
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("- id:"):
            in_claim = True
        elif in_claim and s.startswith("status:"):
            statuses.append(s.split(":", 1)[1].strip().strip("'\""))
            in_claim = False
    return statuses


def _worker_events(ws: Path) -> list[str]:
    """Classify worker status files by the REAL contract:

    - append-only log lines ("[HH:MM] step: ... | status: in-progress" or a
      dedicated "status: done" line — both shapes are the protocol)
    - FIRST status line == in-progress -> worker_started (the worker contract's
      opening line is literally "step: started ...")
    - LAST status line wins (lib_kunglao protocol, #444): in-progress ->
      step (fresh) or stuck (heartbeat stale > STUCK_SECONDS); done ->
      completed; blocked -> failed
    """
    runs = ws / "runs"
    if not runs.is_dir():
        return []
    now = time.time()
    out: list[str] = []
    parse_tokens = _worker_protocol().parse_worker_status_tokens
    for p in sorted(runs.glob("worker-status-*.md")):
        try:
            tokens = parse_tokens(p.read_text(encoding="utf-8", errors="replace"))
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if not tokens:
            continue
        first, last = tokens[0], tokens[-1]
        if first == "in-progress":
            out.append(WORKER_STARTED)
        if last == "in-progress":
            out.append(WORKER_STUCK if now - mtime > STUCK_SECONDS else WORKER_STEP)
        else:
            kind = WORKER_STATUS_MAP.get(last)
            if kind:
                out.append(kind)
    return out


def _blocker_events(ws: Path) -> list[str]:
    """Classify blockers by the REAL lifecycle (no `state:` frontmatter exists):

    - blockers/*.md without "INVALIDATED" marker = active blocker
      (convergence_check._active_blockers)
    - blockers/*.md with INVALIDATED marker, or any file under
      blockers/.resolved/ = resolved (stale_blocker_prune moves + marks)
    """
    bdir = ws / "blockers"
    if not bdir.is_dir():
        return []
    out: list[str] = []
    for p in sorted(bdir.glob("*.md")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "INVALIDATED" in text.upper():
            out.append(BLOCKER_RESOLVED)
        else:
            out.append(BLOCKER_OPENED)
    resolved_dir = bdir / ".resolved"
    if resolved_dir.is_dir():
        for p in sorted(resolved_dir.glob("*.md")):
            if p.is_file():
                out.append(BLOCKER_RESOLVED)
    return out


def _gate_blocked_count(ws: Path) -> int:
    """Failure-analysis gate BLOCKED entries — the same source priority.py
    consumes for its failure-blocked dispatch set (failure_analysis_gate.
    scan_workspace); a claim with a failed attempt and no current analysis
    is BLOCKED by the gate. 0 on any error (scan is best-effort)."""
    try:
        import failure_analysis_gate as fag
        return sum(1 for b in fag.scan_workspace(Path(ws))
                   if b.get("state") == "BLOCKED")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError, RecursionError) as exc:
        # 0 on any error (scan is best-effort; narrowed: the gate import +
        # its yaml register/analysis read faces)
        warn("_gate_blocked_count", f"{type(exc).__name__}: {exc}")
        return 0


def classify_workspace(ws: Path) -> dict[str, int]:
    """Scan all pre-existing sources; return {event_type: count}.

    State-derived views (claim register statuses, blocker files, gate scan)
    count each CURRENT state once; streams count every row. Pure read-only —
    creates no files. Every taxonomy class is always present (0 when unseen).
    """
    counts: Counter = Counter()

    for p in [ws / "ledger.jsonl"]:
        for row in _read_jsonl(p):
            kind = classify_event(row, "ledger")
            if kind:
                counts[kind] += 1
    logs = (ws / "runs" / "logs")
    if logs.is_dir():
        for p in sorted(logs.glob("kunglao-*.jsonl")):
            for row in _read_jsonl(p):
                kind = classify_event(row, "ledger")
                if kind:
                    counts[kind] += 1
    for row in _read_jsonl(ws / ".convergence_ledger.jsonl"):
        kind = classify_event(row, "convergence")
        if kind:
            counts[kind] += 1

    for kind in _worker_events(ws):
        counts[kind] += 1
    for st in _claim_statuses(ws):
        kind = classify_claim_status(st)
        if kind:
            counts[kind] += 1
    for kind in _blocker_events(ws):
        counts[kind] += 1
    counts[GATE_BLOCKED] += _gate_blocked_count(ws)

    runs = ws / "runs"
    if runs.is_dir():
        for p in sorted(runs.glob("verify-redteam-*.md")):
            if p.is_file():
                counts[REDTEAM_VERDICT] += 1
    # stable contract: every taxonomy class always present (0 when unseen)
    return {t: counts.get(t, 0) for t in ALL_EVENT_TYPES}


# ---------------------------------------------------------------------------
# Claude-native interface outputs
# ---------------------------------------------------------------------------

_ALERT_TYPES = (WORKER_STUCK, WORKER_FAILED, BLOCKER_OPENED, GATE_BLOCKED,
                OUTCOME_FAILED, CLAIM_DEAD)


def statusline_json(ws: Path) -> dict:
    """Compact statusline payload for the Claude native interface."""
    counts = classify_workspace(ws)
    alerts = [f"{kind}={counts[kind]}" for kind in _ALERT_TYPES if counts.get(kind)]
    return {"schema": "kunglao-event-statusline/1", "workspace": str(ws),
            "counts": counts, "alerts": alerts}


def round_digest_text(ws: Path) -> str:
    """Short per-round digest (mechanical, no LLM, <=10 lines)."""
    counts = classify_workspace(ws)
    now = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [f"round digest | {now} | workspace: {ws}"]
    top = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    lines.append(f"events: {top or '(none)'}")
    alerts = [f"{kind}={counts[kind]}" for kind in _ALERT_TYPES if counts.get(kind)]
    lines.append(f"alerts: {'; '.join(alerts) or '(none)'}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="event_taxonomy.py",
        description="25-class event taxonomy over kunglao sources")
    ap.add_argument("workspace", help="workspace root")
    ap.add_argument("--json", action="store_true",
                    help="print statusline JSON instead of the round digest")
    ap.add_argument("--reproduce", action="store_true",
                    help="print field=value input lines (kunglao_verify parseable)")
    args = ap.parse_args(argv)
    ws = Path(args.workspace)
    if args.reproduce:
        print(f"workspace={ws}")
        return 0
    if args.json:
        print(json.dumps(statusline_json(ws), ensure_ascii=False, indent=2))
    else:
        print(round_digest_text(ws), end="")
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
