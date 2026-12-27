#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""event_loop.py — the Node-style event-loop face (stage 1 of 2).

Owner rulings folded in: the heartbeat/cron wake chain is cancelled; the
monitor is the event-wakeup topology; the loop body is an MDP STEP —
events only update state, actions only come from the policy step, and
the terminal judgment is the only stop condition (zero LLM judgment,
zero proactive-rule layer, zero parallel state files).

  Node.js semantics kept: an event emitter + an async wake queue; the
  ONLY mechanism taken from the event loop for control flow is ref
  semantics — pending workers and open (positive-posterior-value)
  claims are refs; an empty ref set + a terminal policy verdict exits
  the loop. Liveness = PROCESS liveness: an event loop dies with its
  process. There are no timers, no OS cron line, no tick-continuity
  standard. ``armed`` = a live listener process registered AND the ref
  set non-empty.

  The loop body:

      while True:
          event = await queue.get()        # external or worker-terminal
          state.update(event)              # events ONLY update state
          policy.observe(...)              # settlement credit (mechanical)
          action = policy.sample(state)    # ONE Thompson step per turn
          if terminal(action, state): break
          execute(action)                  # declared action space only

  The formal event taxonomy is DEFINED FIRST (EVENTS below): every
  event kind is declared as data — severity, payload schema, producer —
  before the loop listens. emit() refuses unknown kinds (an unregistered
  kind is a bug; register_extension is the explicit escape). Dispatch of
  events goes through the declared HANDLERS table (a kind with no
  handler carries an explicit ``policy: unhandled`` entry — silence is
  always a declared decision). Actions go through the declared ACTIONS
  table; event handlers have NO dispatch capability by construction —
  dispatch exists only as a policy-step action.

  The in-loop state is a derivation-closed PROJECTION of the existing
  ledgers (consolidated experience rows, claim register, worker-status
  files): it never persists (no snapshot file, no save/load — the
  ledgers are the only truth; crash recovery = rebuild the projection
  from the ledgers + re-judge armed).

Pure stdlib + asyncio. The registry lives at <ws>/runs/.event-loop.json:

    {"schema": "event-loop/1",
     "listeners": [{"id", "pid", "session", "registered_ts"}, ...],
     "events": [{"ts", "kind", "detail", "origin"}, ...]}

Events are append-only up to EVENT_CAP (oldest pruned); consumed rows
are marked ``consumed_by``. Registration/unregistration emit their own
events, so the registration itself is visible in the event stream.

Usage (CLI):
    python scripts/event_loop.py <ws> listen    # the ONE resident loop
    python scripts/event_loop.py <ws> emit --kind K --detail '{"k":"v"}'
    python scripts/event_loop.py <ws> armed     # rc 0 armed / rc 1 unarmed
    python scripts/event_loop.py <ws> status    # the registry read face
    python scripts/event_loop.py <ws> decide    # one MDP step (decide_face)
Exit 0.

The resident loop is ONE process mounted on the Claude Code shell
background (run_in_background) — not a setsid daemon, not a port
listener; the listener row is an internal component of that loop (never
a separate one-shot process). The CLI surface is query/inject entries
only (status / emit / decide / armed, through the runs/ registry) — the
removed register / unregister subcommands refuse loudly and point at the
resident `listen` form (no subcommand carries lifecycle semantics).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime
import json
import os
import random
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from status_defs import TERMINAL  # noqa: E402 — the canonical terminal set
import wake_contract  # noqa: E402 — the one-shot wake instrument
from kunglao_log import warn  # noqa: E402 — canonical fail-open warn face

SCHEMA = "event-loop/1"
REG_REL = Path("runs") / ".event-loop.json"
LOCK_REL = Path("runs") / ".event-loop.lock"
EVENT_CAP = 200
LISTENER_GONE_KIND = "loop.listener-gone"
#: kind constants for the emit sites (the actor-literal anchor scans
#: emit-call argument positions — named constants keep event kinds out
#: of that position, the same posture the taxonomy rows themselves use)
REAP_WINDOW_KIND = "worker.reap-window"
MONITOR_STALE_KIND = "monitor.stale"
MONITOR_STEP_FAILURE_KIND = "monitor.step-failure"
VERDICT_DELIVERED_KIND = "verdict.delivered"
HANDLER_TIMEOUT_KIND = "handler.timeout"
#: the async-completion receipt event (the vocabulary face below
#: declares it; the offload face emits it on handler completion)
HANDLER_COMPLETED_KIND = "loop.handler-completed"
SPINE_DEAD_KIND = "loop.spine-dead"

# ---------------------------------------------------------------------------
# 1. THE FORMAL EVENT TAXONOMY — defined FIRST, then the loop listens.
#    kind -> {severity, payload_schema, producer, description, origin?}
#    severity: "info" | "warn" | "critical"
#    payload_schema: keys emit() REQUIRES in ``detail`` (fail-loud).
#    origin: how events of this kind enter the loop — "external" (faces
#    emit directly; the default) or "proactive" (policy-step-injected).
# ---------------------------------------------------------------------------

EVENTS: dict[str, dict] = {
    # -- runner lifecycle (the growth-loop acceptance face) -----------------
    "run.launched": {
        "severity": "info", "payload_schema": ["task"],
        "producer": "scripts/eval_loop_runner.py",
        "description": "a LOOP-arm run session launched for a task",
    },
    "run.completed": {
        "severity": "info", "payload_schema": ["task", "verdict"],
        "producer": "scripts/eval_loop_runner.py",
        "description": "a run session finished with a verdict",
    },
    "run.exhausted": {
        "severity": "warn", "payload_schema": ["task"],
        "producer": "scripts/eval_loop_runner.py",
        "description": "a task exhausted its attempt budget without a verdict",
    },
    "run.failed": {
        "severity": "warn", "payload_schema": ["task", "reason"],
        "producer": "scripts/eval_loop_runner.py",
        "description": "a run session failed (harness fault, not a task verdict)",
    },
    # -- dispatch (the dispatch faces) --------------------------------------
    "dispatch.launched": {
        "severity": "info", "payload_schema": ["task"],
        "producer": "hooks/dispatch_gate.py (#1236 B: the commit face)",
        "description": "a dispatch action launched a worker session",
    },
    "dispatch.completed": {
        "severity": "info", "payload_schema": ["task"],
        "producer": "hooks/round_closure.py (#1236 B: the terminal seam)",
        "description": "a dispatched worker session returned",
    },
    "dispatch.rejected": {
        "severity": "warn", "payload_schema": ["task", "reason"],
        "producer": "hooks/worker_budget_sinks.py",
        "description": "a dispatch was refused by a gate (budget/liveness/premise)",
    },
    # -- worker lifecycle (the worker pulse/reap faces) ----------------------
    "worker.completed": {
        "severity": "info", "payload_schema": ["worker"],
        "producer": "hooks/worker_budget_sinks.py",
        "description": "a worker session reached a terminal state",
    },
    "worker.reap-window": {
        "severity": "info", "payload_schema": ["window"],
        "producer": "hooks/worker_budget_sinks.py",
        "description": "the reap window opened for dead-worker collection",
    },
    # -- settlement (the settlement faces) -----------------------------------
    "settle.appended": {
        "severity": "info", "payload_schema": ["row"],
        "producer": "hooks/round_closure.py",
        "description": "a settlement row landed in the ledger",
    },
    "settle.refused": {
        "severity": "critical", "payload_schema": ["reason"],
        "producer": "scripts/rlvr/settlement_scorer.py",
        "description": "the deterministic stack refused a settlement ruling",
    },
    "settle.reconciled": {
        "severity": "info", "payload_schema": ["count"],
        "producer": "scripts/rlvr/settlement_scorer.py",
        "description": "the ledger and settlement rows reconciled",
    },
    "settle.amended": {
        "severity": "info", "payload_schema": ["row"],
        "producer": "scripts/rlvr/settlement_scorer.py",
        "description": "a settlement row was amended after the fact",
    },
    # -- credit (the credit faces) -------------------------------------------
    "credit.banked": {
        "severity": "info", "payload_schema": ["arm"],
        "producer": "scripts/rlvr/settlement_scorer.py",
        "description": "credit banked to a policy arm",
    },
    "credit.clawback": {
        "severity": "warn", "payload_schema": ["arm", "reason"],
        "producer": "scripts/rlvr/settlement_scorer.py",
        "description": "previously banked credit was clawed back",
    },
    # -- oracle (the oracle runner) -------------------------------------------
    "oracle.verdict": {
        "severity": "info", "payload_schema": ["verdict"],
        "producer": "scripts/oracle_runner.py",
        "description": "the oracle runner returned a verdict",
    },
    "oracle.cadence": {
        "severity": "info", "payload_schema": ["cadence"],
        "producer": "scripts/oracle_runner.py",
        "description": "oracle cadence bookkeeping (armed cases, cadence state)",
    },
    # -- mint (the growth-loop mint faces) ------------------------------------
    "mint.claim": {
        "severity": "info", "payload_schema": ["pq_id"],
        "producer": "scripts/plan_epistemics.py",
        "description": "a situational unknown minted into the question bank",
    },
    "mint.oracle": {
        "severity": "info", "payload_schema": ["case"],
        "producer": "scripts/mint_oracle_case.py",
        "description": "an oracle case minted and armed",
    },
    # -- chain closure (the rollout-chain faces; the planner trigger) ---------
    "chain.terminal": {
        "severity": "warn", "payload_schema": ["chain", "terminal"],
        "producer": "scripts/rlvr/rollout_chain.py",
        "description": "a rollout chain closed with its derived terminal "
                       "(solved/failed/censored) — the planner handler's "
                       "response trigger",
    },
    "negative.recorded": {
        "severity": "warn", "payload_schema": ["family"],
        "producer": "scripts/rlvr/crystallize.py",
        "description": "a class-level dead end recorded from a negative "
                       "settlement (the pools the sampler reads)",
    },
    # -- the A-grid detector alarms (the planner response face) ---------------
    "loop.spine-dead": {
        "severity": "critical", "payload_schema": ["zeros"],
        "producer": "scripts/event_loop.py",
        "description": "the spine-liveness assertion failed: dispatch / "
                       "banked-credit / consumed-stale / mechanism zeros "
                       "(the dead-spine measurement reject)",
    },
    "loop.repeat-signature": {
        "severity": "warn", "payload_schema": ["signature", "count"],
        "producer": "scripts/planner_handler.py",
        "description": "a dispatch signature repeated past its window cap "
                       "(the walking-in-circles alarm)",
    },
    "loop.spend-yield": {
        "severity": "warn", "payload_schema": ["spend_delta", "yield_delta"],
        "producer": "scripts/planner_handler.py",
        "description": "spend grew across the window horizon while the "
                       "verified/settled yield stayed flat (the generalized "
                       "stall alarm)",
    },
    "loop.stale-plan": {
        "severity": "warn", "payload_schema": ["plan", "evidence"],
        "producer": "scripts/planner_handler.py",
        "description": "new evidence invalidated the standing plan (the "
                       "re-derivation alarm routed to the planner)",
    },
    # -- monitors (the old watchdog reasons become proper event kinds) --------
    "monitor.stale": {
        "severity": "warn", "payload_schema": ["source"],
        "producer": "scripts/event_loop.py (_poll_faces, rising edge)",
        "description": "a liveness source went stale (the monitor's own verdict)",
    },
    "monitor.step-failure": {
        "severity": "warn", "payload_schema": ["source"],
        "producer": "scripts/event_loop.py (_poll_faces, rising edge)",
        "description": "consecutive failing step credits banked on the "
                       "micro feed (the step-level stall alarm)",
    },
    "verdict.delivered": {
        "severity": "info", "payload_schema": ["claim", "verdict"],
        "producer": "scripts/settle_round_credit.py (amendment landed)",
        "description": "a settlement increment passed the environment-"
                       "update gate and flipped the claim's verdict",
    },
    # -- handler supervision (P2/P3: the two-level dispatch contract) --------
    "handler.timeout": {
        "severity": "warn", "payload_schema": ["event_kind", "handler",
                                               "budget_s"],
        "producer": "scripts/event_loop.py",
        "description": "an offloaded handler exceeded its budget (fail-loud; "
                       "repeat offenders dead-letter after DEADLETTER_AFTER)",
    },
    "loop.handler-completed": {
        "severity": "info", "payload_schema": ["event_kind"],
        "producer": "scripts/event_loop.py", "origin": "async-completion",
        "description": "an offloaded handler finished and returns its "
                       "receipt to the queue (origin=async-completion)",
    },
    # -- gates (the gate faces) -----------------------------------------------
    "gate.refused": {
        "severity": "warn", "payload_schema": ["gate", "reason"],
        "producer": "eval-only (production refusal rides dispatch.rejected)",
        "description": "a gate refused a launch (the refusal is an event too)",
    },
    "gate.passed": {
        "severity": "info", "payload_schema": ["gate"],
        "producer": "eval-only (production allow rides dispatch.launched)",
        "description": "a gate passed a launch",
    },
    # -- the loop's own bookkeeping (registration is visible in the stream) ---
    "loop.listener-registered": {
        "severity": "info", "payload_schema": ["session"],
        "producer": "scripts/event_loop.py",
        "description": "a listener process registered (registration is an event)",
    },
    "loop.listener-gone": {
        "severity": "info", "payload_schema": ["pid"],
        "producer": "scripts/event_loop.py",
        "description": "a listener process died or unregistered (the loop dies with its process)",
    },
    # -- the pure event-driven harness (handler state machines / ReAct) -----
    "handler.state-changed": {
        "severity": "info", "payload_schema": ["handler", "from", "to"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "a handler state machine transitioned (a loop-driven "
                       "state change is observable)",
    },
    "handler.failed": {
        "severity": "warn", "payload_schema": ["handler", "reason"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "a handler failed (an unhandled failure escalates "
                       "to the ReAct takeover)",
    },
    "handler.stalled": {
        "severity": "warn", "payload_schema": ["handler", "running_s"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "a running handler exceeded its stall timeout "
                       "(the ReAct takeover begins)",
    },
    "handler.react": {
        "severity": "info", "payload_schema": ["handler", "phase", "action"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "one ReAct cycle phase (reason / act / observe) for "
                       "a failed handler",
    },
    "handler.escalated": {
        "severity": "critical", "payload_schema": ["handler", "reason"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "the ReAct takeover exhausted its actions and "
                       "escalated the failure (human attention required)",
    },
    "invariant.violated": {
        "severity": "critical", "payload_schema": ["invariant", "reason"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "a subscription causal precondition was violated "
                       "(the route refused loudly)",
    },
    "unexpected.state": {
        "severity": "warn", "payload_schema": ["reason"],
        "producer": "scripts/rlvr/event_harness.py",
        "description": "the loop observed an unexpected handler state",
    },
    # -- event-source watchers (file diff / subagent lifecycle / msg) ------
    "fact.appended": {
        "severity": "info", "payload_schema": ["path"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a fact file landed or changed under facts/ "
                       "(FileDiffWatcher)",
    },
    "claim.mutated": {
        "severity": "info", "payload_schema": ["path"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "the claim register changed (FileDiffWatcher)",
    },
    "note.appended": {
        "severity": "info", "payload_schema": ["path"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a note file landed or changed under notes/ "
                       "(FileDiffWatcher)",
    },
    "worker.reported": {
        "severity": "info", "payload_schema": ["worker"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a worker message arrived: a worker-status new line "
                       "(WorkerMsgWatcher) or a runs/ artifact diff "
                       "(FileDiffWatcher)",
    },
    "agent.spawned": {
        "severity": "info", "payload_schema": ["agent"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a subagent lifecycle began (SubagentWatcher: a "
                       "worker-status file appeared)",
    },
    "agent.completed": {
        "severity": "info", "payload_schema": ["agent"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a subagent reached a completed state "
                       "(SubagentWatcher)",
    },
    "agent.failed": {
        "severity": "warn", "payload_schema": ["agent", "reason"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a subagent reached a failed state (SubagentWatcher)",
    },
    "agent.stalled": {
        "severity": "warn", "payload_schema": ["agent"],
        "producer": "scripts/rlvr/event_sources.py",
        "description": "a running subagent went silent past the stall "
                       "threshold (SubagentWatcher)",
    },
    # -- the seven-step lifecycle cascade (R1a2 declaration skeleton) ------
    "claims.changed": {
        "severity": "info", "payload_schema": ["claims"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "the claim set changed (state_transition output; "
                       "restarts the seven-step cycle)",
    },
    "claim.selected": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "dts_sample selected a claim (the sole "
                       "authoritative draw)",
    },
    "subtask.resolved": {
        "severity": "info", "payload_schema": ["claim", "subtask"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "subtask_resolve resolved the selected subtask",
    },
    "chain.compiled": {
        "severity": "info", "payload_schema": ["claim", "chain"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "chain_compile produced the chain plan",
    },
    "chain.delivered": {
        "severity": "info", "payload_schema": ["claim", "chain"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "the compiled chain was delivered to its first "
                       "step",
    },
    "step.completed": {
        "severity": "info", "payload_schema": ["claim", "step"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "one chain step completed (step_handoff input)",
    },
    "step.started": {
        "severity": "info", "payload_schema": ["claim", "step"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "step_handoff started the next chain step",
    },
    "verify.verified": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "verify_dispatch produced the red-team verdict",
    },
    "settle.settled": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "settle_gate produced the settlement ruling",
    },
    "env.updated": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "env_update applied the learning update",
    },
    "loop.exit": {
        "severity": "info", "payload_schema": ["reason"],
        "producer": "scripts/rlvr/seven_step.py",
        "description": "state_transition judged the loop exit",
    },
    # -- the sampler draw stream (continuous rng / frozen-detector disposal) --
    "sampler.frozen-reseeded": {
        "severity": "warn", "payload_schema": ["reason"],
        "producer": "scripts/rlvr/dts_stream.py",
        "description": "the frozen-sampling detector fired and the draw "
                       "stream re-seeded (round + decision counter axis)",
    },
}

#: kinds registered by register_extension (stage-2 escape) beyond EVENTS.
_EXTENSIONS: dict[str, dict] = {}

#: the fields every taxonomy entry must carry (data, not scattered strings).
_TAXONOMY_FIELDS = ("severity", "payload_schema", "producer", "description")


def register_extension(kind: str, spec: dict) -> None:
    """The explicit escape hatch for a NEW event kind (stage-2 growth).

    Refuses to shadow a declared kind and demands the same shape as
    EVENTS: an extension that skips the taxonomy is exactly the bug the
    fail-loud vocabulary exists to prevent."""
    if kind in EVENTS:
        raise ValueError(f"event kind {kind!r} is already declared")
    missing = [f for f in _TAXONOMY_FIELDS if f not in spec]
    if missing:
        raise ValueError(f"extension for {kind!r} missing fields: {missing}")
    _EXTENSIONS[kind] = spec


def taxonomy(kind: str) -> dict:
    """The full declared taxonomy (EVENTS + extensions) entry for a kind."""
    table = {**EVENTS, **_EXTENSIONS}
    if kind not in table:
        raise KeyError(
            f"unknown event kind {kind!r} — declare it in EVENTS or via "
            "register_extension (an unregistered kind is a bug)")
    return table[kind]


# ---------------------------------------------------------------------------
# 2. THE DECLARED HANDLER MANIFEST — event consumption goes ONLY through
#    this table (the INPUT face). kind -> {"handler_fn", "module",
#    "policy", "severity_policy"}. A kind with no handler carries an
#    explicit ``policy: unhandled`` entry (silence is a declared decision,
#    never an accident); a declared handler whose function is missing
#    fails LOUD at loop start. Handlers are consumption faces ONLY — they
#    have no dispatch capability (dispatch exists solely as a policy-step
#    action; see the action manifest).
# ---------------------------------------------------------------------------

UNHANDLED = "unhandled"


def _unhandled(kind: str) -> dict:
    """An explicit policy-unhandled manifest row (severity drives the
    fallback: info log-and-drop, warn/critical loud)."""
    return {"handler_fn": None, "module": "scripts/event_loop.py",
            "policy": UNHANDLED,
            "level": "inline", "budget_s": 30.0,
            "severity_policy": taxonomy(kind)["severity"]}


HANDLERS: dict[str, dict] = {
    kind: _unhandled(kind)
    for kind in EVENTS
}

#: the loop's own gone-marking is handled inline by the consumption face;
#: a listener-gone event carries no external handler (declared, not accidental).
HANDLERS[LISTENER_GONE_KIND] = {
    "handler_fn": None, "module": "scripts/event_loop.py",
    "policy": UNHANDLED, "severity_policy": "info",
    "note": "consumption marks consumed_by inline; no external handler",
}

#: the harness-owned observability/exception kinds are routed by the
#: subscription table (ReAct takeover); the stage-1 manifest keeps an
#: explicit unhandled info row per kind so the stage-1 emitter stays
#: silent (a declared log-and-drop, never a double-handled event)
_HARNESS_OWNED_KINDS = (
    "handler.state-changed", "handler.failed", "handler.stalled",
    "handler.react", "handler.escalated", "invariant.violated",
    "unexpected.state",
)
for _harness_kind in _HARNESS_OWNED_KINDS:
    HANDLERS[_harness_kind] = {
        "handler_fn": None, "module": "scripts/event_loop.py",
        "policy": UNHANDLED, "severity_policy": "info",
        "note": "routed by the subscription table (rlvr.event_harness); "
                "the stage-1 manifest row is a declared log-and-drop",
    }

#: the watcher-produced and seven-step cascade kinds are consumed by the
#: subscription table (seven-step handlers in later segments; watcher kinds
#: are declared log-and-drop until their handlers land). Their severity
#: policy keeps the taxonomy severity.
_SUBSCRIPTION_ROUTED_KINDS = (
    "fact.appended", "claim.mutated", "note.appended", "worker.reported",
    "agent.spawned", "agent.completed", "agent.failed", "agent.stalled",
    "claims.changed", "claim.selected", "subtask.resolved",
    "chain.compiled", "chain.delivered", "step.completed", "step.started",
    "verify.verified", "settle.settled", "env.updated",
    "loop.exit",
)
for _routed_kind in _SUBSCRIPTION_ROUTED_KINDS:
    HANDLERS[_routed_kind] = {
        "handler_fn": None, "module": "scripts/event_loop.py",
        "policy": UNHANDLED,
        "severity_policy": taxonomy(_routed_kind)["severity"],
        "note": "routed by the subscription table (rlvr.event_harness); "
                "the stage-1 manifest row is a declared log-and-drop",
    }


def declare_handler(kind: str, handler_fn: str, module: str,
                    severity_policy: str | None = None,
                    level: str = "inline", budget_s: float = 30.0) -> None:
    """Declare a real handler for a kind IN THE MANIFEST (no runtime
    discovery — the declaration is code beside the taxonomy). level:
    "inline" (sync fast face, runs before the policy step) or "offloaded"
    (slow face, executor-runs under budget_s)."""
    taxonomy(kind)  # unknown kind refuses
    HANDLERS[kind] = {"handler_fn": handler_fn, "module": module,
                      "policy": "handle", "level": level,
                      "budget_s": budget_s,
                      "severity_policy": severity_policy
                      or taxonomy(kind)["severity"]}


def resolve_handler(handler_fn: str):
    """Import "module:qualname" and return the callable (fail-loud)."""
    mod_name, _, qual = handler_fn.partition(":")
    if not mod_name or not qual:
        raise ValueError(f"handler_fn {handler_fn!r} must be 'module:qualname'")
    mod = __import__(mod_name)
    obj = mod
    for part in qual.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"handler {handler_fn!r} is not callable")
    return obj


# the planner response face (chain.terminal / monitor.stale / the A-grid
# alarms all route here — offloaded slow faces under a per-handler
# budget; the reasoning body writes the plan, mints candidate arms, and
# NEVER touches the sampler posterior surface)
_PLANNER_MODULE = "scripts/planner_handler.py"
_PLANNER_BUDGET_S = 60.0
declare_handler("chain.terminal", "planner_handler:handle_chain_terminal",
                _PLANNER_MODULE, level="offloaded",
                budget_s=_PLANNER_BUDGET_S)
declare_handler("monitor.stale", "planner_handler:handle_monitor_stale",
                _PLANNER_MODULE, level="offloaded",
                budget_s=_PLANNER_BUDGET_S)
# the step-failure producer rides the SAME correction face: a
# stuck/stalling worker routes through the mechanical retry-or-resample
# decision exactly like a stale monitor
declare_handler(MONITOR_STEP_FAILURE_KIND,
                "planner_handler:handle_monitor_stale",
                _PLANNER_MODULE, level="offloaded",
                budget_s=_PLANNER_BUDGET_S)
for _alarm_kind in ("loop.spine-dead", "loop.repeat-signature",
                    "loop.spend-yield", "loop.stale-plan"):
    declare_handler(_alarm_kind, "planner_handler:handle_planner_alarm",
                    _PLANNER_MODULE, level="offloaded",
                    budget_s=_PLANNER_BUDGET_S)


def validate_actions(actions: dict | None = None) -> list[str]:
    """Action-manifest gate: every action space member DECLARED, every
    declared executor_fn resolvable (fail-loud at loop start)."""
    actions = ACTIONS if actions is None else actions
    errors: list[str] = []
    for action in ACTION_SPACE:
        if action not in actions:
            errors.append(f"action {action!r} missing from the action manifest")
    for action, spec in actions.items():
        if spec.get("policy") not in ("execute", UNEXECUTED):
            errors.append(f"action row {action!r}: policy must be "
                          "'execute' or 'unexecuted'")
        if spec.get("policy") == "execute":
            fn = spec.get("executor_fn")
            if not fn:
                errors.append(f"action row {action!r}: policy 'execute' "
                              "requires executor_fn")
                continue
            try:
                callable(resolve_handler(fn))
            except (ImportError, OSError, ValueError, KeyError,
                    TypeError, AttributeError) as exc:  # refusal names the row
                errors.append(f"action row {action!r}: executor_fn {fn!r} "
                              f"does not resolve ({type(exc).__name__}: {exc})")
    return errors


def validate_manifest(handlers: dict | None = None,
                      actions: dict | None = None) -> list[str]:
    """Manifest completeness gate: every taxonomy kind DECLARED (present
    in the table), every declared handler_fn / action executor_fn
    RESOLVABLE. Returns error strings; a non-empty list is a fail-loud
    refusal at loop start."""
    errors: list[str] = []
    table = {**EVENTS, **_EXTENSIONS}
    handlers = HANDLERS if handlers is None else handlers
    for kind in table:
        if kind not in handlers:
            errors.append(f"event kind {kind!r} missing from the handler manifest")
    for kind, spec in handlers.items():
        if spec.get("policy") not in ("handle", UNHANDLED):
            errors.append(f"manifest row {kind!r}: policy must be "
                          "'handle' or 'unhandled'")
        if spec.get("policy") == "handle":
            fn = spec.get("handler_fn")
            if not fn:
                errors.append(f"manifest row {kind!r}: policy 'handle' "
                              "requires handler_fn")
                continue
            try:
                callable(resolve_handler(fn))
            except (ImportError, OSError, ValueError, KeyError,
                    TypeError, AttributeError) as exc:  # the refusal names the row
                errors.append(f"manifest row {kind!r}: handler_fn {fn!r} "
                              f"does not resolve ({type(exc).__name__}: {exc})")
    errors.extend(validate_actions(actions))
    return errors


# ---------------------------------------------------------------------------
# 3. THE REGISTRY — <ws>/runs/.event-loop.json, atomic write + best-effort
#    advisory lock (POSIX flock; single-host concurrency discipline).
# ---------------------------------------------------------------------------

def _reg_path(ws: Path | str) -> Path:
    return Path(ws) / REG_REL


def _read(ws: Path | str) -> dict:
    """Read the registry; absent/corrupt file -> a FRESH document. A
    corrupt file means a crashed writer left a torn page — the registry
    self-heals rather than poisoning every later emit (the file is a
    transport, not a ledger of record)."""
    p = _reg_path(ws)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": SCHEMA, "listeners": [], "events": []}
    except (json.JSONDecodeError, OSError, ValueError):
        return {"schema": SCHEMA, "listeners": [], "events": []}
    if not isinstance(data, dict):
        return {"schema": SCHEMA, "listeners": [], "events": []}
    data.setdefault("schema", SCHEMA)
    data.setdefault("listeners", [])
    data.setdefault("events", [])
    return data


@contextlib.contextmanager
def _locked(ws: Path | str):
    """Best-effort cross-process advisory lock (POSIX flock; other
    platforms run lock-free — the atomic write below is the fallback)."""
    # NO flock here: the loop is single-threaded asyncio — a blocking
    # flock inside a task freezes the WHOLE event loop (the observed hang:
    # feeder + main task contending on the same lock file). Write
    # atomicity is guaranteed by _write's os.replace; read tearing is
    # tolerated by _read's replace-fail-open. The lock file is kept as a
    # marker only.
    lock_path = Path(ws) / LOCK_REL
    with contextlib.suppress(OSError):
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    yield


def _write(ws: Path | str, doc: dict) -> None:
    """Atomic pre-write (tmp + replace) — the house write discipline."""
    p = _reg_path(ws)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, p)


def _pid_alive(pid: int) -> bool:
    """Process-liveness probe, psutil-free.

    POSIX: the zero-signal probe (no signal delivered; EPERM means the
    process exists under another uid — alive). Windows: os.kill would
    TERMINATE the target (the CPython win32 kill maps any non-CTRL signal
    to TerminateProcess), so the process table is queried instead via
    kernel32.OpenProcess with QUERY-LIMITED-ONLY access."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        ctypes.windll.kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by another user
    return True


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _append_event(doc: dict, kind: str, detail: dict, *,
                  origin: str = "external") -> None:
    """Append a validated event row (taxonomy-checked) + prune to cap."""
    spec = taxonomy(kind)  # unknown kind refuses — fail-loud vocabulary
    if not isinstance(detail, dict):
        raise TypeError(f"event {kind!r} detail must be a dict, "
                        f"got {type(detail).__name__}")
    missing = [k for k in spec["payload_schema"] if k not in detail]
    if missing:
        raise ValueError(f"event {kind!r} payload missing required "
                         f"keys {missing} (payload_schema)")
    doc["events"].append({"ts": _now(), "kind": kind, "detail": detail,
                          "origin": origin,
                          "eid": uuid.uuid4().hex[:12]})
    if len(doc["events"]) > EVENT_CAP:
        doc["events"] = doc["events"][-EVENT_CAP:]


# ---------------------------------------------------------------------------
# 4. THE PUBLIC API
# ---------------------------------------------------------------------------

def register_listener(ws: Path | str, session: str | None = None) -> dict:
    """Register THIS PROCESS as a listener (idempotent per session).

    Stamps the CURRENT PROCESS PID — the Node contract: the event loop
    lives exactly as long as its process. Emits loop.listener-registered
    (the registration is itself an event)."""
    ws = Path(ws)
    session = session or "default"
    with _locked(ws):
        doc = _read(ws)
        for row in doc["listeners"]:
            if row.get("session") == session:
                if int(row.get("pid") or 0) == os.getpid():
                    return dict(row)  # idempotent: same session, same process
                raise ValueError(
                    f"session {session!r} is registered by another live "
                    f"process (pid {row.get('pid')}) — use a distinct "
                    "session id")
        row = {"id": uuid.uuid4().hex[:12], "pid": os.getpid(),
               "session": session, "registered_ts": _now()}
        doc["listeners"].append(row)
        _append_event(doc, "loop.listener-registered", {"session": session})
        _write(ws, doc)
    return dict(row)


def unregister_listener(ws: Path | str, session: str | None = None) -> bool:
    """Remove THIS PROCESS's listener row (or by session) + emit
    loop.listener-gone. Returns True when a row was removed."""
    ws = Path(ws)
    session = session or "default"
    with _locked(ws):
        doc = _read(ws)
        before = len(doc["listeners"])
        doc["listeners"] = [
            r for r in doc["listeners"]
            if not (r.get("session") == session
                    and int(r.get("pid") or 0) == os.getpid())]
        if len(doc["listeners"]) == before:
            return False
        _append_event(doc, LISTENER_GONE_KIND, {"pid": os.getpid()})
        _write(ws, doc)
    return True


def refs(ws: Path | str) -> dict:
    """The ref set (Node ref semantics): pending workers + open claims.

    Read from the EXISTING ledger surfaces only (worker status files via
    the canonical hooks lib parser; claim-register.yaml statuses) — no
    parallel state face. An unreadable surface reads as empty (fail to
    the loop-exit side: a loop with unprovable refs has no reason to
    keep running)."""
    ws = Path(ws)
    workers = 0
    try:
        from _hooks_path import load_hooks_lib
        mod = load_hooks_lib()
        states = mod.iter_worker_states(ws)
        active, _stuck = mod.scan_active_workers(ws, states=states)
        workers = int(active)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("event_loop.refs_workers", f"{type(exc).__name__}: {exc}")
        workers = 0
    claims = 0
    try:
        data = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or []
        rows = data if isinstance(data, list) else data.get("claims") or []
        # a ref = any claim with work left: OPEN (dispatchable) or
        # in-flight (IN_PROGRESS — the worker owns it) — the TERMINAL set
        # is the only non-ref; case-insensitive (the vocabulary is upper)
        terminal = {s.upper() for s in TERMINAL}
        claims = sum(1 for r in rows
                     if isinstance(r, dict)
                     and str(r.get("status", "open")).upper() not in terminal)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:  # unprovable refs read as empty
        warn("event_loop.refs_claims", f"{type(exc).__name__}: {exc}")
        claims = 0
    return {"workers": workers, "claims": claims}


TIMER_WAKE_REL = Path("runs") / "rollout-timer-wake.json"
#: the default dispatch deadline (minutes) when the envelope carries none —
#: A12's mechanical cap (the loop-side arming face; no envelope schema change)
DEFAULT_DISPATCH_DEADLINE_MIN = 150


def dispatch_deadline_arm(ws: Path, rollout_id: str,
                          deadline_ts: str | None = None) -> Path | None:
    """A12: the loop-side arming face — after a dispatch the loop writes
    the one-shot deadline wake contract (rollout-timer-wake.json lineage),
    so a silent worker ALWAYS has a bounded stop on disk. An envelope-
    supplied deadline wins; absent one, the default cap applies. Returns
    the wake file path (None on write failure — loud caller side)."""
    if deadline_ts is None:
        # the default cap applies (#1236 review fix): the deadline is
        # NOW + the cap — defaulting to now() armed an immediately-due
        # wake (a fake "deadline reached" per dispatch)
        import datetime as _dt
        deadline = datetime.now(timezone.utc) + _dt.timedelta(
            minutes=DEFAULT_DISPATCH_DEADLINE_MIN)
        deadline_ts = deadline.strftime("%Y-%m-%dT%H:%M:%SZ")
    wake = {"rollout_id": rollout_id, "deadline_ts": deadline_ts,
            "source": "loop-arm"}
    p = Path(ws) / TIMER_WAKE_REL
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(wake, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
        try:
            import kunglao_log
            kunglao_log.emit(ws, actor="event_loop", action="dispatch",
                             claim=rollout_id,
                             detail="deadline armed (loop-side)")
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:  # telemetry best-effort
            print(f"[event_loop] arm log FAILED ({exc})", file=sys.stderr)
        return p
    except OSError as exc:
        print(f"[event_loop] deadline arm FAILED ({exc})", file=sys.stderr)
        return None


def timer_wake_due(ws: Path | str, now: datetime | None = None) -> dict | None:
    """A13 read face: return the due wake contract (absent / not-yet-due
    -> None). READ-ONLY on purpose — ``_pending_sources`` polls this to
    decide whether anything can still wake the loop; the destructive
    consume (the .fired rename + the reap-window emission) lives only at
    the fire point (``_fire_due_timer``, the call_later callback)."""
    p = Path(ws) / TIMER_WAKE_REL
    try:
        wake = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    deadline = str(wake.get("deadline_ts") or "")
    try:
        due = (now or datetime.now(timezone.utc)) >= datetime.fromisoformat(
            deadline.replace("Z", "+00:00"))
    except ValueError:
        return None
    return wake if due else None


def worker_reap_scan(ws: Path | str, *,
                     tolerance_min: int | None = None) -> list[dict]:
    """A14: the worker-status mtime probe — refs non-empty AND a worker
    silent past the tolerance -> one reap-window candidate per silent
    worker (smart-ping -> reap + resume). Mechanical: mtime + status
    token, zero LLM judgment. Event-driven: run_loop calls this on
    worker/settle beats, never a timer."""
    import datetime as _dt
    from _scriptlib import make_warn

    warn = make_warn("event_loop")
    if tolerance_min is None:
        import runtime_switches
        tolerance_min = runtime_switches.get_int(
            "KUNGLAO_WORKER_REAP_TOLERANCE_MIN")
    from _hooks_path import load_hooks_lib
    mod = load_hooks_lib()
    now = _dt.datetime.now(_dt.timezone.utc)
    cutoff = now - _dt.timedelta(minutes=tolerance_min)
    out: list[dict] = []
    runs = Path(ws) / "runs"
    if not runs.is_dir():
        return out
    parse = mod.parse_worker_status
    for p_file in sorted(runs.glob("worker-status-*.md")):
        try:
            status = parse(p_file.read_text(encoding="utf-8",
                                            errors="replace"))
        except (OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:  # loud skip: unreadable
            # status file is an anomaly
            warn("reap_scan",
                 f"unreadable worker status {p_file.name}: "
                 f"{type(exc).__name__}: {exc}")
            continue
        if status != "in-progress":
            continue
        mtime = _dt.datetime.fromtimestamp(p_file.stat().st_mtime,
                                           tz=_dt.timezone.utc)
        if mtime <= cutoff:
            out.append({"worker": p_file.stem, "silent_minutes":
                        int((now - mtime).total_seconds() // 60)})
    return out


def smoke_three_zero_plus_artifacts(ws: Path | str) -> dict:
    """A16a (the smoke acceptance face): the demolition ruling's three-zero
    check gains the FOURTH zero — a dark cognitive layer that dispatched
    but produced no mechanism artifact is fail-loud. Returns the face:
    {dispatch_gt_0, credit_banked_gt_0, monitor_stale_consumed,
    mechanism_artifacts} — a smoke script asserts all four True (the
    fourth = the mechanisms state shows at least one ran with a new
    last_run stamp)."""
    state_path = Path(ws) / "runs" / ".mechanisms-state.json"
    mechanism_artifacts = False
    try:
        doc = json.loads(state_path.read_text(encoding="utf-8"))
        mechs = doc.get("mechanisms") or {}
        mechanism_artifacts = any(
            str(m.get("last_run") or "").strip() for m in mechs.values()
            if isinstance(m, dict))
    except (OSError, ValueError):
        mechanism_artifacts = False
    dispatch_gt_0 = False
    credit_banked_gt_0 = False
    monitor_stale_consumed = False
    reg = Path(ws) / REG_REL
    try:
        for row in json.loads(reg.read_text(encoding="utf-8")).get(
                "events", []):
            if row.get("kind") == "dispatch.launched":
                dispatch_gt_0 = True
            if row.get("kind") == "credit.banked":
                credit_banked_gt_0 = True
            if row.get("kind") == "monitor.stale" and row.get("consumed_by"):
                monitor_stale_consumed = True
    except (OSError, ValueError):
        # loud: an unreadable registry reads as all-zero -> the spine-dead
        # raise below is the failure; the cause is never swallowed
        from _scriptlib import make_warn
        make_warn("event_loop")("spine_liveness",
                                "registry unreadable: treating all-zero")
    return {"dispatch_gt_0": dispatch_gt_0,
            "credit_banked_gt_0": credit_banked_gt_0,
            "monitor_stale_consumed": monitor_stale_consumed,
            "mechanism_artifacts": mechanism_artifacts}


def spine_liveness_assert(ws: Path | str, *,
                          mechanism: bool = True) -> None:
    """THE A8 face: any zero = fail-loud. Asserts dispatch > 0 AND
    banked credit > 0 AND a consumed monitor.stale (plus the fourth
    zero — a mechanism artifact — unless ``mechanism`` is False). On
    any zero: one ``loop.spine-dead`` critical event lands FIRST (the
    cockpit alarm), then RuntimeError names the zeros — the smoke
    reject the dead-spine measurement incident demands. A clean spine
    returns silently."""
    face = smoke_three_zero_plus_artifacts(ws)
    zeros = [k for k, v in face.items() if not v]
    if not mechanism:
        zeros = [k for k in zeros if k != "mechanism_artifacts"]
    if zeros:
        try:
            emit(ws, SPINE_DEAD_KIND, {"zeros": zeros})
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:  # alarm first, raise next
            print(f"[event_loop] spine alarm emit FAILED ({exc})",
                  file=sys.stderr)
        raise RuntimeError(
            f"spine-liveness assertion FAILED: {zeros} — dispatch, "
            f"banked credit, consumed stale and mechanism artifacts "
            f"must all be non-zero (any zero is a dead measurement "
            f"spine, never a slow one)")


def loop_stalled(ws: Path | str) -> bool:
    """The absorbed external_kicker capability (#43 drift branch): the
    loop is ALIVE but stuck — a persistent frozen ledger signature (no
    worker movement) across the escalation window. Mechanical: the drift
    library is the hooks lib (single source); zero LLM judgment. This is
    the loop's own session-dead self-check while still listening."""
    try:
        from _hooks_path import load_hooks_lib
        lib = load_hooks_lib()
        return bool(lib.drift_detected(Path(ws))
                    and lib.signature_rotation(Path(ws))
                    >= lib.DRIFT_ESCALATE_ROWS)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("event_loop.loop_stalled", f"{type(exc).__name__}: {exc}")
        return False


def self_check(ws: Path | str) -> int:
    """The loop's self-revival face (run while LISTENING, event-driven —
    called after each consumed event by run_loop, never on a timer): a
    listening loop whose ledger is stuck emits monitor.stale through the
    declared taxonomy (the revival event; the HANDLER manifest owns the
    consumption). Returns the number of revival events emitted."""
    if not listening(ws):
        return 0
    if loop_stalled(ws):
        _emit_quiet(ws, MONITOR_STALE_KIND, {"source": "loop self-check: "
                                                   "frozen ledger signature "
                                                   "(alive-but-stuck)"})
        return 1
    return 0


def listening(ws: Path | str) -> bool:
    """The process-liveness half of the verdict (no refs): a LIVE
    listener process is registered. This is the DISPATCH-GATE face —
    a live orchestrator may dispatch even with refs empty (a verifier
    remediation after the last claim went terminal is exactly that);
    the refs condition belongs to the loop-exit semantics (armed)."""
    doc = _read(ws)
    rows = doc.get("listeners", [])
    live = [r for r in rows if _pid_alive(int(r.get("pid") or 0))]
    if len(live) != len(rows):
        with _locked(ws):
            fresh = _read(ws)
            fresh["listeners"] = [
                r for r in fresh["listeners"]
                if _pid_alive(int(r.get("pid") or 0))]
            for row in rows:
                if not _pid_alive(int(row.get("pid") or 0)):
                    _append_event(fresh, LISTENER_GONE_KIND,
                                  {"pid": row.get("pid")})
            _write(ws, fresh)
    return bool(live)


def armed(ws: Path | str) -> bool:
    """The liveness verdict, Node semantics simplified per ruling:
    PROCESS liveness (a live listener registered) AND the ref set
    non-empty (pending workers or open claims). Dead listener rows are
    pruned and each death is emitted as a loop.listener-gone event. No
    timers, no tick continuity, no cron."""
    doc = _read(ws)
    rows = doc.get("listeners", [])
    live = [r for r in rows if _pid_alive(int(r.get("pid") or 0))]
    if len(live) != len(rows):
        with _locked(ws):
            fresh = _read(ws)
            fresh["listeners"] = [
                r for r in fresh["listeners"]
                if _pid_alive(int(r.get("pid") or 0))]
            for row in rows:
                if not _pid_alive(int(row.get("pid") or 0)):
                    _append_event(fresh, LISTENER_GONE_KIND,
                                  {"pid": row.get("pid")})
            _write(ws, fresh)
    if not live:
        return False
    r = refs(ws)
    return r["workers"] > 0 or r["claims"] > 0


#: the resident loop's live queue (set by run_loop): a same-process
#: producer emit lands on the queue IMMEDIATELY (the fast path) while
#: the file row still carries durability + the cross-process channel —
#: double delivery is absorbed by the per-row eid dedup (#1236 D)
_LOOP_QUEUE: "asyncio.Queue | None" = None


def emit(ws: Path | str, kind: str, detail: dict) -> int:
    """Append an event (taxonomy-checked, fail-loud on an unknown kind or
    a payload missing its required keys). Returns the stored event count.
    Inside the resident loop the new row also lands on the live queue
    directly — same-process producers skip the feeder round-trip."""
    with _locked(ws):
        doc = _read(ws)
        _append_event(doc, kind, detail)
        _write(ws, doc)
        if _LOOP_QUEUE is not None:
            _LOOP_QUEUE.put_nowait(doc["events"][-1])
        return len(doc["events"])


def _emit_quiet(ws: Path | str, kind: str, detail: dict,
                *, log_actor: str | None = None,
                log_action: str | None = None) -> None:
    """The hooks-side emit discipline: fail-open for the guarded session,
    LOUD on failure — an emit attempt that fails prints a stderr line,
    never a silent swallow."""
    try:
        emit(ws, kind, detail)
        if log_actor and log_action:
            import kunglao_log
            kunglao_log.emit(ws, actor=log_actor, action=log_action,
                             detail=json.dumps(detail, ensure_ascii=False)[:300])
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # loud, never silent
        print(f"[event_loop] emit {kind} FAILED ({type(exc).__name__}: "
              f"{exc})", file=sys.stderr)


def iter_pending(ws: Path | str) -> list[dict]:
    """The unconsumed events, oldest first (read-only peek)."""
    return [e for e in _read(ws).get("events", []) if not e.get("consumed_by")]


def consume(ws: Path | str, kinds: str | None = None) -> list[dict]:
    """Consume pending events (marked consumed_by) — the sync face for
    non-async consumers; ``kinds`` narrows to one dotted-domain prefix
    (e.g. "monitor."). Unmatched events stay pending (the loop owner's
    consumption face keeps them)."""
    out: list[dict] = []
    with _locked(ws):
        doc = _read(ws)
        for row in doc["events"]:
            if row.get("consumed_by"):
                continue
            if kinds and not str(row.get("kind") or "").startswith(kinds):
                continue
            row["consumed_by"] = f"pid:{os.getpid()}"
            out.append(dict(row))
        if out:
            _write(ws, doc)
    return out


class WakeQueue:
    """The async consumption face: ``await queue.get()`` returns the next
    unconsumed event, marking it ``consumed_by``; when the stream is
    drained it polls the registry for new rows (the cross-process queue
    is the file; polling is the transport — stdlib + asyncio only)."""

    def __init__(self, ws: Path | str, poll_s: float = 0.05):
        self.ws = Path(ws)
        self.poll_s = poll_s

    async def get(self, timeout: float | None = None) -> dict | None:
        """The consumption face; timeout bounds the wait — expiry returns
        None so the loop can run its poll phase (P1: timer / cadence /
        self_check / refs-empty services, in that order)."""
        deadline = None if timeout is None else (
            datetime.now(timezone.utc).timestamp() + timeout)
        while True:
            with _locked(self.ws):
                doc = _read(self.ws)
                for row in doc["events"]:
                    if not row.get("consumed_by"):
                        row["consumed_by"] = f"pid:{os.getpid()}"
                        _write(self.ws, doc)
                        return dict(row)
            if deadline is not None \
                    and datetime.now(timezone.utc).timestamp() >= deadline:
                return None
            await asyncio.sleep(self.poll_s)

    def get_nowait(self) -> dict | None:
        """The sync face for non-async callers (drains one row or None)."""
        with _locked(self.ws):
            doc = _read(self.ws)
            for row in doc["events"]:
                if not row.get("consumed_by"):
                    row["consumed_by"] = f"pid:{os.getpid()}"
                    _write(self.ws, doc)
                    return dict(row)
        return None


def wake_queue(ws: Path | str, poll_s: float = 0.05) -> WakeQueue:
    """Factory for the async queue face: ``await wake_queue(ws).get()``."""
    return WakeQueue(ws, poll_s=poll_s)


# ---------------------------------------------------------------------------
# 5. THE DECLARED ACTION MANIFEST — actions go ONLY through this table
#    (the OUTPUT face). action id -> {"executor_fn", "module", "policy"}.
#    Same discipline as HANDLERS: no runtime discovery; an explicit
#    ``policy: unexecuted`` entry marks an action with no executor yet;
#    a declared executor whose function is missing fails LOUD at loop
#    start. Event handlers have no access to this face — dispatch exists
#    only as a policy-step action.
# ---------------------------------------------------------------------------

UNEXECUTED = "unexecuted"

#: the action space — the dispatch life-cycle arms (run_chain / verify /
#: settle / wait). Legality is state-gated (see ThompsonPolicy.legal),
#: posteriors move on settlement credit only. chain-decision-execution-
#: binding D7: ``run_chain`` replaces the bare ``dispatch`` action — the
#: policy decides CHAINS (the plan rides the loop state into one
#: ``run_chain`` call); dispatch is the chain's internal first step,
#: never a policy action. The relay step is the loop action source
#: (continue -> run_chain, verify -> verify, settle -> settle). The
#: phantom unstick arms are gone (#1236): a stall is the planner's
#: correction face (monitor.stale -> replan), never a policy action —
#: credit settles chains only. Concurrency is owned by the Claude Code
#: subagent mechanism; kunglao keeps no slot bookkeeping.
ACTION_SPACE = ("run_chain", "verify", "settle", "wait")


def _unexecuted(action: str) -> dict:
    return {"executor_fn": None, "module": "scripts/event_loop.py",
            "policy": UNEXECUTED}


def _loop_dispatch_action(ws, action: str, state) -> None:
    """The loop's role dispatch for one policy action: the worker
    (run_chain), the blind red-team verifier (verify) or the settler
    (settle) envelope rides the role corridor and lands the dispatch
    event. Never raises: a dispatch fault is one loud stderr line."""
    plan = getattr(state, "chain_plan", None)
    if action not in ("run_chain", "verify", "settle") \
            or not isinstance(plan, dict) or not plan:
        return
    try:
        from rlvr import loop_dispatch  # noqa: PLC0415 — lazy (cycle)
        dispatcher = loop_dispatch.LoopDispatcher(ws)
        family = str(plan.get("family") or "")
        if action == "run_chain":
            attempt = dispatcher.worker(plan)
        elif action == "verify":
            attempt = dispatcher.verifier(str(plan.get("claim") or ""),
                                          family)
        else:
            attempt = dispatcher.settler(str(plan.get("claim") or ""),
                                         family)
        dispatcher.dispatch(attempt)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # loud, never dead loop
        print(f"[event_loop] loop dispatch FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def advisory_executor(ws: Path | str, action: str, state) -> None:
    """The print-only action executor (the decide face's operator
    surface): records the policy action on the existing ledger surface
    (kunglao_log) and prints it loud — never dispatches (the resident
    loop is the dispatcher). Never raises: a ledger hiccup is a loud
    stderr line, not a dead turn."""
    line = _policy_action_line(ws, action, state)
    print(line)
    try:
        import kunglao_log
        kunglao_log.emit(ws, actor="event_loop", action="policy_action",
                         detail=line[:300])
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # loud, never silent
        print(f"[event_loop] ledger advisory FAILED ({exc})", file=sys.stderr)


def default_executor(ws: Path | str, action: str, state) -> None:
    """The declared default executor (listen mode): records the policy
    action on the existing ledger surface (kunglao_log), prints it loud
    and — for a plan-riding action — runs the role dispatch corridor (the
    loop dispatches worker/verifier/settler itself). The session
    consuming the printed line is the operator surface; integration faces
    override executors via run_loop(actions=...). Never raises: a ledger
    hiccup is a loud stderr line, not a dead loop. chain-decision-
    execution-binding D7: a ``run_chain`` step carrying the state's chain
    plan prints the actionable line — a new chain names the claim,
    family, decision id and the pending-file path; a relay step names
    the rollout, its step and the relay record the next segment reads."""
    advisory_executor(ws, action, state)
    _loop_dispatch_action(ws, action, state)


def _policy_action_line(ws, action: str, state) -> str:
    """The policy-action print: ``run_chain`` with a plan riding the
    state is the actionable line (the session's chain instruction);
    a relay step names the role its action dispatches; every other
    action — and a bare run_chain turn — keeps the generic record."""
    plan = getattr(state, "chain_plan", None)
    if action == "run_chain" and isinstance(plan, dict) and plan:
        claim = str(plan.get("claim") or "")
        if plan.get("step"):
            rid = str(plan.get("rollout_id") or "")
            relay_p = Path(ws) / "runs" / "rollouts" / f"{rid}.json"
            sfx = f"; chain plan {plan['chain_plan_file']}" if plan.get("chain_plan_file") else ""
            return (f"[event_loop] run_chain: relay {rid} step "
                    f"{plan.get('step')} (claim {claim}) — the next "
                    f"segment resumes from {relay_p}" + sfx)
        from rlvr import decision_context  # noqa: PLC0415 — lazy (cycle-clean)
        return "[event_loop] " + decision_context.render_plan_line(ws, plan)
    if action in ("verify", "settle") and isinstance(plan, dict) and plan:
        claim = str(plan.get("claim") or "")
        rid = str(plan.get("rollout_id") or "")
        role = ("kunglao-redteam" if action == "verify"
                else "kunglao-settler")
        return (f"[event_loop] {action}: relay {rid} step "
                f"{plan.get('step')} (claim {claim}) — loop dispatch "
                f"{role} (action_type={action})")
    return (f"[event_loop] policy action: {action} (state "
            f"{json.dumps(state.snapshot(), ensure_ascii=False)[:300]})")


ACTIONS: dict[str, dict] = {
    a: {"executor_fn": "event_loop:default_executor",
        "module": "scripts/event_loop.py", "policy": "execute"}
    for a in ACTION_SPACE
}


def declare_action(action: str, executor_fn: str, module: str) -> None:
    """Declare a real executor for an action IN THE MANIFEST."""
    if action not in ACTION_SPACE:
        raise KeyError(f"unknown action {action!r} — the action space is "
                       f"{ACTION_SPACE}")
    ACTIONS[action] = {"executor_fn": executor_fn, "module": module,
                       "policy": "execute"}


def _resolve_action_executors(actions: dict) -> dict:
    out: dict[str, object] = {}
    for action, spec in actions.items():
        if spec.get("policy") == "execute":
            out[action] = resolve_handler(spec["executor_fn"])
    return out


# ---------------------------------------------------------------------------
# 6. THE LOOP BODY — MDP STEP (the single mechanism; no proactive layer).
#    state = a derivation-closed PROJECTION of the existing ledgers (the
#    consolidated experience ledger's settlement rows, the claim
#    register, the worker-status files): it never persists (no snapshot
#    file, no save/load — the ledgers are the ONLY truth; crash
#    recovery = rebuild the projection from the ledgers + re-judge
#    armed). policy = Thompson sampling over the action space
#    (posterior moves ONLY on mechanically-settled credit). terminal =
#    the only stop condition (converged / exhausted / budget, plus the
#    ref semantics: refs empty exits).
# ---------------------------------------------------------------------------

#: budget limit source: the spend limit switch (cost-quadrant ruling
#: lineage). Unset -> the budget terminal never fires (mechanical).
BUDGET_LIMIT_SWITCH = "KUNGLAO_SDK_BUDGET_USD"
#: the consolidated experience ledger (the settlement-credit truth).
EXPERIENCE_REL = Path("runs") / "experience.jsonl"
_EXPERIENCE_TAIL_BYTES = 256 * 1024


def _experience_rows(ws: Path) -> list[dict]:
    """The experience ledger's tail (bounded read), oldest-last order."""
    path = Path(ws) / EXPERIENCE_REL
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > _EXPERIENCE_TAIL_BYTES:
                fh.seek(-_EXPERIENCE_TAIL_BYTES, os.SEEK_END)
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    if size > _EXPERIENCE_TAIL_BYTES:
        raw = raw.split("\n", 1)[-1]  # drop the torn leading line
    rows = []
    for ln in raw.splitlines():
        try:
            obj = json.loads(ln)
        except ValueError:
            # loud: a torn ledger line is an anomaly, never a silent drop
            from _scriptlib import make_warn
            make_warn("event_loop")("experience_rows",
                                    f"torn ledger line skipped: {ln[:60]}")
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def ledger_stall(ws: Path) -> int:
    """Derivation-closed stall: consecutive settlement-credit rows with
    zero/negative credit, counted from the NEWEST row backwards over the
    experience ledger (the truth lives in the ledger; never an
    accumulator field)."""
    n = 0
    for row in reversed(_experience_rows(ws)):
        credit = row.get("credit")
        if not isinstance(credit, (int, float)):
            continue
        if credit <= 0:
            n += 1
        else:
            break
    return n


#: consecutive failing step credits that arm the step-level stall alarm
_STEP_FAILURE_STREAK = 3


def _step_failure_streak(ws: Path) -> int:
    """Consecutive failing STEP credits, counted from the newest
    ``signed_step`` row backwards over the experience ledger (the same
    bounded read the stall face uses; rows of other kinds are skipped,
    never counted — the micro bank is the only step-credit feed)."""
    n = 0
    for row in reversed(_experience_rows(ws)):
        if row.get("credit_kind") != "signed_step":
            continue
        credit = row.get("credit")
        if isinstance(credit, (int, float)) \
                and not isinstance(credit, bool) and credit < 0:
            n += 1
        else:
            break
    return n


#: the decisive verdict vocabularies the environment-update gate rules on
_VERDICT_PASS = frozenset({"PROVEN", "VERIFIED"})
_VERDICT_FAIL = frozenset({"NEGATIVE", "REFUTED"})


def _gate_warn(op: str, msg: str) -> None:
    """The gate's loud-warn face (never raises into the ruling)."""
    import kunglao_log
    kunglao_log.warn(op, msg)


def environment_update_gate(ws: Path, claim: str, verdict: str) -> dict:
    """The looper's environment-update ruling: mechanical admissibility
    of ONE settlement increment before it flips the claim's posterior.
    Hard checks: the claim exists in the register, and the incoming
    verdict is decisive (a non-decisive word is not an adjudicable
    event). Fact citation is EVIDENCE STRENGTH, not a gate — the
    amendment leg's own design reads verified-but-uncited facts as trace,
    so the reason records evidence-backed vs UNBACKED for the audit
    trail. Returns ``{"admit": bool, "reason": str}``; never raises — a
    crashed gate refuses the increment loud (an unadjudicated flip waits
    for a working gate; the amendment pass re-fires it)."""
    try:
        from lint_facts import _load_fact  # noqa: PLC0415 — lazy (host)
        from register_proven_gate import _fact_claim_refs
        from settle_round_credit import _register_claims
    except ImportError as exc:
        _gate_warn("event_loop.env_gate",
                   f"gate degraded (import): {type(exc).__name__}: {exc}")
        return {"admit": False,
                "reason": f"gate degraded: {type(exc).__name__}: {exc}"}
    try:
        cid = str(claim or "").strip()
        if not cid:
            return {"admit": False, "reason": "claim: empty"}
        word = str(verdict or "").strip().upper()
        incoming = ("pass" if word in _VERDICT_PASS
                    else "fail" if word in _VERDICT_FAIL else None)
        if incoming is None:
            return {"admit": False,
                    "reason": f"verdict: {word!r} is not decisive"}
        row = next((r for r in _register_claims(Path(ws))
                    if str(r.get("id") or "") == cid), None)
        if row is None:
            return {"admit": False, "reason": f"claim: {cid} absent"}
        citing = 0
        facts_dir = Path(ws) / "facts"
        if facts_dir.is_dir():
            for p in sorted(facts_dir.glob("*.md")):
                if p.name.startswith("_"):
                    continue
                try:
                    fm = _load_fact(p)
                except (OSError, ValueError) as exc:
                    _gate_warn("event_loop.gate_fact",
                               f"{p.name}: unreadable ({type(exc).__name__}: "
                               f"{exc})")
                    continue
                if cid in _fact_claim_refs(fm or {}):
                    citing += 1
        # citation is EVIDENCE STRENGTH, not a gate: the amendment leg's
        # own design reads verified-but-uncited facts as trace (the
        # existing contract), so a bare increment still admits — the
        # reason carries whether evidence backed it for the audit trail
        qualifier = ("evidence-backed" if citing else "UNBACKED")
        return {"admit": True,
                "reason": f"{cid}: -> {word} "
                          f"({qualifier}, {citing} citing fact(s))"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        _gate_warn("event_loop.env_gate",
                   f"gate degraded: {type(exc).__name__}: {exc}")
        return {"admit": False,
                "reason": f"gate degraded: {type(exc).__name__}: {exc}"}


def ledger_cost(ws: Path) -> float:
    """Derivation-closed budget projection: settled-cost rows summed
    over the experience ledger (numeric ``cost_t``/``cost`` fields; the
    budget terminal never invents a parallel spend counter)."""
    total = 0.0
    for row in _experience_rows(ws):
        for key in ("cost_t", "cost"):
            val = row.get(key)
            if isinstance(val, (int, float)):
                total += float(val)
    return total


class LoopState:
    """The single projection object: ledger readings + event-driven
    flags. Control fields are derivation-closed (stall = a ledger
    query; budget = ledger cost rows; refs = worker-status files
    intersect process liveness); events flip only the loop's own flags
    (converged / exhausted)."""

    def __init__(self, ws: Path | str):
        self.ws = Path(ws)
        self.converged = False     # run.completed verdict=CONVERGED
        self.exhausted = False     # run.exhausted landed
        self.dispatchable = 0      # ledger projection (open claims)
        self.workers_active = 0    # ledger projection (live workers)
        #: the A-grid dedupe box (in-process only, never persisted): a
        #: finding alarms ONCE per signature until it clears
        self.detector_findings: dict[str, set] = {}
        #: event-delivery dedupe (in-process only): the feeder may queue
        #: one file row several times before its consumption mark lands;
        #: the row has ONE identity, so a duplicate delivery is a no-op
        self.processed_events: dict[tuple, int] = {}
        #: the chain plan riding one execute("run_chain") call (chain-decision-execution-binding
        #: D7): decide_chain sets it — a new chain decision or an open
        #: chain's relay step — for the duration of that call, so the
        #: executor receives the claim/family/decision id (or the relay
        #: step) without a signature change. In-process only, never
        #: persisted.
        self.chain_plan: dict | None = None

    # -- events (the only flag writers) --------------------------------------
    def update(self, event: dict) -> tuple[str, float] | None:
        """Consume one event; returns the (arm, credit) observation for
        the policy when the event carries a settlement credit."""
        kind = event.get("kind")
        detail = event.get("detail") or {}
        if kind == "run.completed":
            if str(detail.get("verdict", "")).upper() == "CONVERGED":
                self.converged = True
        elif kind == "run.exhausted":
            self.exhausted = True
        # ledger projections refresh every turn (single projection object)
        r = refs(self.ws)
        self.dispatchable = r["claims"]
        self.workers_active = r["workers"]
        return _observation_of(kind, detail)

    # -- budget terminal (derivation-closed; unset switch never fires) -------
    def budget_exceeded(self) -> bool:
        try:
            import runtime_switches
            limit = float(runtime_switches.get(BUDGET_LIMIT_SWITCH) or 0)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # derivations never raise; unset = no fire
            warn("event_loop.budget_switch", f"{type(exc).__name__}: {exc}")
            return False
        return limit > 0 and ledger_cost(self.ws) > limit

    # -- ref semantics --------------------------------------------------------
    def refs_empty(self) -> bool:
        r = refs(self.ws)
        return r["workers"] == 0 and r["claims"] == 0

    def _relay_step(self) -> str:
        """The open chain's relay step ("continue" / "verify" / "settle")
        or "" — the relay is the action source (an open chain's step is
        the loop's next action), so the snapshot exposes it for the
        legality mask."""
        try:
            from rlvr import rollout_relay  # noqa: PLC0415 — lazy (cycle)
            plan = rollout_relay.relay_plan(self.ws)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, yaml.YAMLError, RuntimeError):
            return ""
        if not isinstance(plan, dict):
            return ""
        return str(plan.get("step") or "")

    def snapshot(self) -> dict:
        """The read face for the policy step (pure numbers; stall and
        budget are ledger queries, never fields). The relay step rides
        the snapshot so legality masks verify/settle by state."""
        step = self._relay_step()
        return {"converged": self.converged,
                "exhausted": self.exhausted,
                "budget_exceeded": self.budget_exceeded(),
                "dispatchable": self.dispatchable,
                "workers_active": self.workers_active,
                "relay_step": step,
                "verify_ready": step == "verify",
                "settle_ready": step == "settle",
                "stall": ledger_stall(self.ws),
                "spent_usd": round(ledger_cost(self.ws), 4)}


#: the signed-credit kinds the policy consumes: the A1 macro reward and
#: the signed micro credit (+ its residual). Legacy [0,1] ladder rows
#: carry no credit_kind (or "verification") and stay audit-only.
_POLICY_CREDIT_KINDS = frozenset(
    {"a1_reward", "signed_step", "micro_calibration"})


def _credit_number(value) -> float | None:
    """A finite numeric credit value, else None (bools are not credits)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _observation_of(kind: str, detail: dict) -> tuple[str, float] | None:
    """The settlement-credit observation extraction (mechanical): the
    settle row dict's ``credit``, or a direct ``credit`` field. Only the
    A1 / signed micro credit rows are observations — legacy ladder rows
    (no ``credit_kind`` or ``source: a1``) never drive the policy. Arm
    attribution follows the row's acting arm (``arm`` in the detail, or
    the method_family/arm_key family on the row); unattributed rows
    land on the primary dispatch arm."""
    if kind not in ("settle.appended", "settle.amended",
                    "credit.banked", "credit.clawback"):
        return None
    row = detail.get("row")
    if kind in ("settle.appended", "settle.amended"):
        if not isinstance(row, dict):
            return None
        if str(row.get("credit_kind") or "") not in _POLICY_CREDIT_KINDS \
                and str(row.get("source") or "") != "a1":
            return None
        credit = _credit_number(row.get("credit"))
    else:
        credit = _credit_number(row.get("credit")) if isinstance(
            row, dict) else None
        if credit is None:
            credit = _credit_number(detail.get("credit"))
    if credit is None:
        return None
    # the SIGNED credit rides the observation (ECPO update): the macro /
    # micro signals price positive and negative evidence separately.
    return (_observation_arm(detail, row),
            max(-1.0, min(1.0, credit)))


def _observation_arm(detail: dict, row) -> str:
    """The policy arm a credit observation lands on: the explicit ``arm``
    detail when it names an action-space arm, else the row's action_type
    (verify / settle), else the method-family cell's base token, else the
    primary dispatch arm."""
    arm = str(detail.get("arm") or "")
    if arm in ACTION_SPACE:
        return arm
    action_type = ""
    if isinstance(row, dict):
        action_type = str(row.get("action_type") or "")
    if not action_type:
        action_type = str(detail.get("action_type") or "")
    action_type = action_type.strip().lower()
    if action_type in ("verify", "settle"):
        return action_type
    family = ""
    if isinstance(row, dict):
        family = str(row.get("method_family") or row.get("arm_key") or "")
    base = family.split(".")[0].split("|")[0] if family else "run_chain"
    return base if base in ACTION_SPACE else "run_chain"


def _assert_sync_caller(face: str) -> None:
    """A15: the learning face is SYNCHRONOUS-ONLY. A concurrent or
    async-task update is a credit-attribution race (the 11-14 audit
    finding) — structurally rejected, never serialized away."""
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    if task is not None:
        raise RuntimeError(
            f"{face} called from async context ({task.get_name()}) — "
            "learning updates are synchronous-only (A15)")


class ThompsonPolicy:
    """Thompson sampling over the declared action space. Posteriors are
    Beta(a, b) per arm; rewards come ONLY from mechanically-settled
    credit (settlement events -> observe()). Given the same seed and the
    same state, the sampled action sequence is deterministic (mechanical
    replay). Legality is state-gated (invalid actions masked): run_chain
    requires a dispatchable claim, verify requires a worker-finished
    claim awaiting verification, settle requires a verified claim
    awaiting settlement; a stall is the planner's correction face, never
    a policy action. Concurrency is owned by the subagent mechanism —
    there is no slot bookkeeping."""

    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)
        self.alpha: dict[str, float] = {a: 1.0 for a in ACTION_SPACE}
        self.beta: dict[str, float] = {a: 1.0 for a in ACTION_SPACE}
        self.observations = 0

    def observe(self, arm: str, credit: float) -> None:
        """A mechanically-settled SIGNED credit observation moves the
        posterior with the ECPO update — ``alpha += max(c, 0)``,
        ``beta += max(-c, 0)`` — so a negative credit is evidence
        against the arm and a zero credit is neutral, never a failure
        (A15: synchronous-only — the caller must not be an async task)."""
        _assert_sync_caller(f"policy.observe[{arm}]")
        if isinstance(credit, bool) or not isinstance(credit, (int, float)):
            raise ValueError(
                f"policy.observe[{arm}]: credit must be numeric (got "
                f"{credit!r})")
        if arm not in ACTION_SPACE:
            arm = "run_chain"  # unknown attribution lands on the primary arm
        value = max(-1.0, min(1.0, float(credit)))
        self.alpha[arm] += max(value, 0.0)
        self.beta[arm] += max(-value, 0.0)
        self.observations += 1

    def _context_mean(self, legal, arm: str) -> float:
        """The arm's context mean: the mean posterior over the legal
        arms (the arm participates in its own context — with no external
        macro face this is the stable cross-arm statistic, and a
        discredited peer can never drag the alternative down to its own
        level)."""
        from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
        names = [a for a in legal]
        if arm not in names:
            names.append(arm)
        return ecpo.context_mean(self.posterior_mean(a) for a in names)

    def legal(self, state: dict) -> list[str]:
        """The state-gated legality mask (mechanical conditions only):
        run_chain when a dispatchable claim exists, verify when a
        worker-finished claim awaits verification, settle when a verified
        claim awaits settlement, wait always."""
        legal: list[str] = []
        if state.get("dispatchable", 0) > 0:
            legal.append("run_chain")
        if state.get("verify_ready"):
            legal.append("verify")
        if state.get("settle_ready"):
            legal.append("settle")
        legal.append("wait")  # always legal (idle / no-op turn)
        return legal

    def sample(self, state: dict) -> str:
        """One Thompson step: draw a posterior sample per legal arm and
        pick the argmax (deterministic for a given seed + state)."""
        legal = self.legal(state)
        best, best_theta = None, -1.0
        from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
        for arm in legal:
            # ECPO calibration: a low-n arm's posterior is shrunk toward
            # the context mean before the draw, so one lucky observation
            # cannot dominate the step.
            alpha, beta = ecpo.shrink_beta(
                self.alpha[arm], self.beta[arm],
                self._context_mean(legal, arm))
            theta = self.rng.betavariate(alpha, beta)
            if theta > best_theta:
                best, best_theta = arm, theta
        return best or "wait"

    def posterior_mean(self, arm: str) -> float:
        return self.alpha[arm] / (self.alpha[arm] + self.beta[arm])


def terminal(action: str, state: LoopState) -> bool:
    """THE ONLY stop condition: the three terminal judgments (converged
    / exhausted / budget) or the ref verdict (refs empty — nothing left
    to act on)."""
    if state.converged or state.exhausted or state.budget_exceeded():
        return True
    return state.refs_empty()


def terminal_deliver(ws: Path | str, trigger: str, *, require_full: bool = False) -> None:
    """Every loop exit runs the shared terminal delivery judgment.

    ``require_full`` marks the refs-empty exits: partial deliveries are
    the Stop interlock's face, never a refs-empty exit's."""
    from rlvr import terminal_delivery  # noqa: PLC0415 — lazy (cycle)
    terminal_delivery.deliver_loop_exit(ws, trigger, require_full=require_full)


def _refs_empty_exit(ws: Path | str, reason: str) -> str:
    terminal_deliver(ws, "loop:refs-empty", require_full=True)
    return reason


def execute(ws: Path | str, action: str, state: LoopState,
            executors: dict) -> None:
    """The OUTPUT face: run the declared executor for the action (only
    policy steps reach here). An unexecuted action at runtime is a
    fail-loud refusal — never a silent no-op."""
    executor = executors.get(action)
    if executor is None:
        raise RuntimeError(
            f"action {action!r} has no declared executor (policy "
            "'unexecuted') — the loop refuses instead of silently idling")
    result = executor(ws, action, state)
    if asyncio.iscoroutine(result):
        raise TypeError(f"executor {action!r} returned a coroutine — "
                        "executors are sync faces run on the loop thread")


# ----------------------------------------------------- the chain decision
#: The loop's DECISION product: one rollout chain plan. The unit of
#: decision is the chain (claim + method family), never a bare action;
#: dispatch is the chain's first step, not the decision itself.
CHAIN_DECISION_SCHEMA = "chain-decision/1"


def _has_open_chain(ws: Path | str) -> bool:
    """One live chain at a time: while a chain is open the loop works
    INSIDE it (step actions); a new chain decision waits for terminal."""
    from rlvr import rollout_chain
    return bool(rollout_chain.chains(Path(ws), status="open"))


def _cold_start_receipt(ws: Path | str,
                        state_fp: str,
                        seed: int | None = None) -> dict | None:
    """The cold-start draw: with no declared candidate support, sample
    over the registered method-family vocabulary under the wide
    Beta(1,1) — exploration is the prior, never a fabricated score.
    None only when the vocabulary is empty. The draw rides the continuous
    decision stream (``seed`` pins it explicitly)."""
    import method_families
    from rlvr import q_cells
    from rlvr import dts_stream
    registered = sorted(method_families.registered_tokens(ws))
    if not registered:
        return None
    rng = dts_stream.decision_draw(ws, seed=seed).rng
    return q_cells.sample_method_family(
        state_fp, {f: 1.0 for f in registered},
        q_cells.InMemoryStore(), rng=rng)


def _chain_plan(ws, state_fp: str, claim: str, family: str,
                receipt: dict, selection: dict,
                seed: int | None = None,
                agent: str | None = None,
                current_fp: str = "") -> dict:
    """The decision's plan record + sampled arms + signal -> prompt
    binding. A binding fault is ONE warn; the decision still stands."""
    from rlvr import decision_context  # noqa: PLC0415 — lazy (cycle-clean)
    from rlvr import route_arms  # noqa: PLC0415 — lazy (cycle-clean)
    route, skill_arm = route_arms.sample_decision_arms(
        ws, claim, family, seed=seed, agent=agent)
    plan = decision_context.attach_to_plan(ws, claim, {
        "schema": CHAIN_DECISION_SCHEMA,
        "decision_id": "cd-" + uuid.uuid4().hex[:12],
        "claim": claim, "family": family,
        "signature": state_fp, "state_fp": current_fp,
        "receipt": receipt,
        "selection": selection}, anchor=state_fp)
    plan["decision_context"]["selection"] = selection
    if route is not None:
        plan["route_arms"] = route
    if skill_arm is not None:
        plan["skill_arm"] = skill_arm
    try:
        from rlvr import signal_binding  # noqa: PLC0415 — lazy
        plan["prompt_binding"] = signal_binding.binding(ws, claim, family,
            selection=selection, sampler=receipt, route=route,
            skill_arm=skill_arm)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the decision still stands
        import kunglao_log
        kunglao_log.warn("event_loop.prompt_binding",
                         f"{claim}: {type(exc).__name__}: {exc}")
    return plan


def chain_decision(ws: Path | str, state: LoopState,
                   seed: int | None = None,
                   agent: str | None = None) -> dict | None:
    """The loop's chain-level decision: bind the next rollout chain.

    The method family is drawn by the experience store's sampler — the
    same face the dispatch gate reconciles against — conditioned on
    settled credit at the task-open anchor. The CLAIM is the selection
    law's choice: one DTS draw per dispatchable claim from its own
    (anchor, family) cell, ranked by drawn value/cost (the
    rlvr.dispatch_selection law — the register order is not the
    selection). ``seed`` pins the draw sequence (the decide face's
    session seed); absent, the shipped q_cells seed source applies. The
    returned receipt is the plan the loop records and executes (dispatch
    is the chain's first step, not the decision itself).

    None = nothing to decide (no dispatchable claim, no candidate at
    all, or no selection) — the caller keeps the step-action path for
    in-chain work.
    """
    if int(state.dispatchable or 0) <= 0:
        return None
    from rlvr import q_cells
    from rlvr import dispatch_selection
    from rlvr.strategy_store import PosteriorStrategyStore
    # the decision reads the SAME cell the learning bank keys: the
    # task-open frozen anchor, never a fresh state snapshot hash
    state_fp = q_cells.task_open_signature(ws)
    receipt = PosteriorStrategyStore(Path(ws)).method_sample(
        state_fp, seed=seed)
    if receipt is None:
        receipt = _cold_start_receipt(ws, state_fp, seed=seed)
        if receipt is not None:
            receipt["prior_source"] = "cold_registry"
    if receipt is None:
        return None
    family = str(receipt.get("family") or "")
    selection = dispatch_selection.select_claims(
        ws, state_fp, family, seed=seed)
    claim = str(selection.get("chosen") or "")
    if not claim:
        return None
    from rlvr import decision_context
    current_fp = decision_context.current_state_fp(ws)
    return decision_context.pending_reuse(
        ws, claim, family, state_fp, current_fp, selection, receipt,
        schema=CHAIN_DECISION_SCHEMA) or _chain_plan(
            ws, state_fp, claim, family, receipt, selection,
            seed=seed, agent=agent, current_fp=current_fp)


def _persist_chain_decision(ws: Path | str, plan: dict) -> None:
    """Write the pending decision record BEFORE the dispatch step — the
    decision's only hand-off to execution (a newer decision for the same
    claim supersedes it). A failed write refuses loudly: the decision
    must not execute unbound. Supersession rides the existing warn face
    (no new emit vocabulary)."""
    from rlvr import rollout_chain
    result = rollout_chain.write_pending(
        ws, decision_id=str(plan.get("decision_id") or ""),
        claim=str(plan.get("claim") or ""),
        family=str(plan.get("family") or ""),
        signature=str(plan.get("signature") or ""),
        decision_context=plan.get("decision_context"),
        prompt_binding=plan.get("prompt_binding"),
        route_arms=plan.get("route_arms"), skill_arm=plan.get("skill_arm"),
        state_fp=plan.get("state_fp"))
    if not result.get("written"):
        raise RuntimeError(
            f"chain decision {plan.get('decision_id')!r} could not be "
            f"persisted ({result.get('reason')}) — refusing to dispatch "
            "an unbound decision")
    if result.get("superseded"):
        import kunglao_log
        kunglao_log.warn(
            "event_loop.chain_decision",
            f"{plan.get('claim')}: decision {plan.get('decision_id')} "
            f"supersedes {result['superseded']}")


def _emit_decision_rows(ws, plan: dict) -> None:
    """The decision's two audit rows: the chain-decision record and the
    causal provenance row (signal input -> selection -> prompt fields,
    auditable even when the plan line is truncated)."""
    import kunglao_log
    kunglao_log.emit(Path(ws), actor="event_loop",
                     action="chain_decision",
                     detail=json.dumps(plan, ensure_ascii=False,
                                       default=str)[:1200])
    binding = plan.get("prompt_binding") or {}
    if binding:
        kunglao_log.emit(Path(ws), actor="event_loop",
                         action="signal_binding",
                         claim=str(plan.get("claim") or "") or None,
                         detail=json.dumps(
                             binding.get("provenance") or {},
                             ensure_ascii=False, default=str)[:2400])


def _run_chain_plan(ws: Path | str, state: LoopState, plan: dict,
                    executors: dict) -> bool:
    """Print the decision advisory coordinate (schema decide-advisory/1:
    every candidate's priority-ratio as reference only, the sampler's
    selected id as the sole authority, the sampler's reasoning) and run
    the plan through the run_chain step — dispatch is the chain's
    internal first step."""
    from decide_face import DecisionAdvisory  # noqa: PLC0415 — lazy (cycle)
    print(DecisionAdvisory(plan).line())
    state.chain_plan = plan
    try:
        execute(ws, "run_chain", state, executors)
    finally:
        state.chain_plan = None
    return True


def decide_chain(ws: Path | str, state: LoopState,
                 executors: dict, seed: int | None = None,
                 agent: str | None = None) -> bool:
    """Record and execute one chain decision. Returns True when a chain
    plan was produced (the run_chain step was executed); False keeps the
    step-action path. ``seed`` pins the claim-selection draw (the decide
    face's --seed; None = the shipped seed source). chain-decision-
    execution-binding 7.3: the relay is consulted FIRST — an open
    chain yields its relay step (continue / verify / settle) instead of
    a second decision (the relay is the only continuation path)."""
    from rlvr import rollout_relay  # noqa: PLC0415 — lazy (cycle)
    relay = rollout_relay.relay_plan(ws)
    if relay is not None:
        # an open chain: the relay step replaces a second decision —
        # the plan rides the loop state into one run_chain call (D7)
        return _run_chain_plan(ws, state, relay, executors)
    if _has_open_chain(ws):
        # no relay step (the settled/legacy edge): the open chain still
        # blocks a second decision — settle or close it first
        return False
    plan = chain_decision(ws, state, seed=seed, agent=agent)
    if plan is None:
        return False
    from rlvr import rollout_chain
    live = rollout_chain.pending_decision(ws, str(plan.get("claim") or ""))
    if not (live and live.get("decision_id") == plan.get("decision_id")):
        _emit_decision_rows(ws, plan)
        _persist_chain_decision(ws, plan)
    # a new chain decision: the plan rides the loop state into the
    # run_chain executor — dispatch is the chain's internal first step
    return _run_chain_plan(ws, state, plan, executors)


def _run_relay_action(ws: Path | str, state: LoopState, relay: dict,
                      action: str, executors: dict) -> None:
    """Run one relay-stepped action: ``run_chain`` keeps the chain-plan
    path; ``verify`` / ``settle`` ride the loop state into their action
    executor (the role dispatch corridor)."""
    if action == "run_chain":
        _run_chain_plan(ws, state, relay, executors)
        return
    state.chain_plan = relay
    try:
        execute(ws, action, state, executors)
    finally:
        state.chain_plan = None


def _relay_step_plan(ws: Path | str) -> tuple[dict | None, str | None]:
    """The relay plan (first) and its loop action (the relay's step is
    the loop's action source). None when no relay step is pending."""
    from rlvr import rollout_relay  # noqa: PLC0415 — lazy (cycle)
    relay = rollout_relay.relay_plan(ws)
    if relay is None:
        return None, None
    return relay, rollout_relay.RelayActionSource.action_for(relay)


def _decision_step(ws: Path | str, state: LoopState, policy: ThompsonPolicy,
                   executors: dict) -> str | None:
    """One decision turn: an open chain's relay step (the relay's step IS
    the loop action: continue -> run_chain, verify -> verify, settle ->
    settle), or a chain plan when a new chain may open (the decision
    product is the rollout chain, conditioned on prior chains); the
    step-action policy otherwise (in-chain work). Returns the loop exit
    reason, or None to continue."""
    import kunglao_log
    import pq_claims  # noqa: PLC0415 — lazy seam: PQ claims before ref judge
    if pq_claims.seed_from_task_spec(Path(ws)): state.dispatchable = refs(ws)["claims"]
    if terminal("wait", state):
        reason = "terminal" if not state.refs_empty() else "refs-empty"
        # The terminal judgment is the stop; the stop must DELIVER (the
        # deterministic verdict/judge/task-row/terminal-record phase).
        terminal_deliver(ws, f"loop:{reason}", require_full=(reason == "refs-empty"))
        kunglao_log.emit(ws, actor="event_loop", action="converge",
                         detail=f"loop exit: {reason}")
        return reason
    relay, relay_action = _relay_step_plan(ws)
    if relay is not None and relay_action is not None:
        # the relay's step is the loop's action (never printed advice)
        kunglao_log.emit(ws, actor="event_loop", action="policy_action",
                         detail=f"relay action: {relay_action}")
        _run_relay_action(ws, state, relay, relay_action, executors)
        if state.refs_empty() and not _pending_sources(ws):
            return _refs_empty_exit(ws, "refs-empty")
        return None
    # chain-decision-execution-binding 7.3: decide_chain consults the
    # relay FIRST — an open chain
    # yields its relay step (or blocks a second decision); a new chain
    # decision only when no chain is open
    if decide_chain(ws, state, executors):
        if state.refs_empty() and not _pending_sources(ws):
            return _refs_empty_exit(ws, "refs-empty")
        return None
    action = policy.sample(state.snapshot())
    kunglao_log.emit(ws, actor="event_loop", action="policy_action",
                     detail=f"policy arm: {action}")
    execute(ws, action, state, executors)
    if state.refs_empty() and not _pending_sources(ws):
        return _refs_empty_exit(ws, "refs-empty")
    return None


class HandlerContext:
    """The read-only consumption context handed to event handlers.

    Capability decay is STRUCTURAL: the handler sees only the event's
    public fields — no emitter, no policy, no execute/dispatch surface.
    Dispatch exists solely as a policy-step action (the OUTPUT face);
    an input-face handler can no more dispatch than a Node listener can
    create a process. Only reads are exposed (``kind`` / ``detail`` /
    ``ts`` / ``origin`` / ``get`` / ``to_dict``)."""

    __slots__ = ("_event",)

    def __init__(self, event: dict):
        self._event = dict(event)  # snapshot: later marks never leak in

    @property
    def kind(self) -> str:
        return str(self._event.get("kind") or "")

    @property
    def detail(self) -> dict:
        detail = self._event.get("detail")
        return dict(detail) if isinstance(detail, dict) else {}

    @property
    def ts(self) -> str:
        return str(self._event.get("ts") or "")

    @property
    def origin(self) -> str:
        return str(self._event.get("origin") or "external")

    def get(self, key: str, default=None):
        """A detail field (read-only convenience)."""
        return self.detail.get(key, default)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "detail": self.detail, "ts": self.ts,
                "origin": self.origin}

    def __repr__(self) -> str:  # noqa: D105 — compact debug face
        return f"HandlerContext(kind={self.kind!r}, ts={self.ts!r})"


class EventEmitter:
    """Node EventEmitter semantics over the declared manifest (the INPUT
    face): handlers bind per event kind (``.on(kind, handler)``); an
    event whose kind carries no handler follows the DECLARED severity
    policy (info -> log-and-drop, warn/critical -> loud). Handlers are
    consumption faces only — no dispatch capability (dispatch exists
    solely as a policy-step action)."""

    #: an offloaded handler that times out this many consecutive times is
    #: dead-lettered (its events are consumed without re-dispatch — silence
    #: is LOUD here: one handler.timeout row per attempt, then the mark)
    DEADLETTER_AFTER = 3

    def __init__(self, ws: Path | str, handlers: dict | None = None):
        self.ws = ws
        self._table = dict(HANDLERS if handlers is None else handlers)
        self._resolved: dict[str, object] = {}
        self._offload_failures: dict[str, int] = {}
        self._offload_receipts: list[dict] = []  # async-completion receipts
        errors = validate_manifest(self._table)
        if errors:
            raise ValueError("handler manifest invalid at loop start:\n  "
                             + "\n  ".join(errors))
        for kind, spec in self._table.items():
            if spec.get("policy") == "handle":
                self._resolved[kind] = resolve_handler(spec["handler_fn"])

    def on(self, kind: str, handler) -> None:
        """Bind a handler for a kind (must be declared in the manifest)."""
        if kind not in self._table:
            raise KeyError(f"kind {kind!r} is not declared in the handler "
                           "manifest — declare it, then bind")
        self._resolved[kind] = handler

    async def dispatch(self, event: dict) -> None:
        kind = event.get("kind")
        spec = self._table.get(kind)
        if spec is None:
            raise KeyError(f"emitter dispatch: event kind {kind!r} has no "
                           "manifest row (unknown kinds refuse at emit)")
        handler = self._resolved.get(kind)
        if handler is not None:
            # capability decay: handlers receive the read-only context,
            # never the emitter/policy/executor surfaces
            ctx = HandlerContext(event)
            level = spec.get("level") or "inline"
            if level == "offloaded":
                await self._run_offloaded(kind, spec, ctx)
            else:
                # P2 inline-sync: the deterministic fast face completes
                # BEFORE the policy step (the seed-replay contract pins it)
                result = handler(ctx)
                if asyncio.iscoroutine(result):
                    await result
            return
        severity = spec.get("severity_policy") or "info"
        if severity in ("warn", "critical"):
            print(f"[event_loop] UNHANDLED {severity} event: "
                  f"{json.dumps(event, ensure_ascii=False)[:500]}",
                  file=sys.stderr)
        # info -> declared log-and-drop (the consumption mark is the record)

    async def _run_offloaded(self, kind: str, spec: dict,
                             ctx: HandlerContext) -> None:
        """P2/P3: the slow face runs under a per-handler budget; a timeout
        is LOUD (one handler.timeout row per attempt) and a repeat offender
        dead-letters (consumed without re-dispatch; the queue keeps
        draining). Completion returns to the queue as an
        origin=async-completion receipt."""
        budget = float(spec.get("budget_s") or 30.0)
        failures = self._offload_failures.get(kind, 0)
        if failures >= self.DEADLETTER_AFTER:
            emit(self.ws, HANDLER_TIMEOUT_KIND,
                 {"event_kind": kind,
                  "handler": spec.get("handler_fn") or "",
                  "budget_s": budget,
                  "dead_letter": True})
            return
        task = asyncio.create_task(self._call_handler(kind, ctx))
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=budget)
        except asyncio.TimeoutError:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            self._offload_failures[kind] = failures + 1
            emit(self.ws, HANDLER_TIMEOUT_KIND,
                 {"event_kind": kind,
                  "handler": spec.get("handler_fn") or "",
                  "budget_s": budget})
            return
        # the completion receipt returns to the queue (P3) — and it is an
        # event (the loop.handler-completed declaration promised the
        # origin=async-completion receipt; rc7 s0c wired the producer)
        receipt = {"event_kind": kind, "ts": _now()}
        self._offload_receipts.append(receipt)
        emit(self.ws, HANDLER_COMPLETED_KIND, receipt)

    async def _call_handler(self, kind: str, ctx: HandlerContext) -> None:
        result = self._resolved[kind](ctx)
        if asyncio.iscoroutine(result):
            await result




def _fire_due_timer(ws: Path | str) -> None:
    """A13: the due rollout deadline -> the host's settle face (fire/
    cancel/learn, the timeout excluded from strategic learning), then
    the reap-window event + the .fired rename (restart-rearm). The
    DeadlineWatcher owns the single-consume semantics and the event."""
    from rlvr.event_sources import DeadlineWatcher  # noqa: PLC0415 — lazy
    detail = DeadlineWatcher(ws).fire_once()
    if detail is not None:
        emit(ws, REAP_WINDOW_KIND, detail)


def _mark_consumed(ws: Path | str, row: dict) -> None:
    """Write the consumption mark back to the registry row (matched by
    eid, legacy rows by ts+kind — the feeder carries file rows into the
    native queue, and the consumption mark must land back on the FILE or
    the feeder re-fills the queue with the same rows forever). Same-kind
    same-second siblings (legal since the #1236 eid) disambiguate by
    eid, never by order."""
    p_reg = Path(ws) / REG_REL
    with _locked(ws):
        try:
            doc = json.loads(p_reg.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        marked = False
        want_eid = str(row.get("eid") or "")
        for r in doc.get("events", []):
            if want_eid:
                match = (str(r.get("eid") or "") == want_eid
                         and not r.get("consumed_by"))
            else:
                match = (r.get("ts") == row.get("ts")
                         and r.get("kind") == row.get("kind")
                         and not r.get("consumed_by"))
            if match:
                r["consumed_by"] = f"pid:{os.getpid()}"
                marked = True
                break
        if marked:
            _write(ws, doc)


def _pending_sources(ws: Path | str) -> bool:
    """Anything that can still wake the loop: unconsumed rows, an
    in-flight queue item, or a due rollout wake on disk."""
    return bool(iter_pending(ws)) or timer_wake_due(ws) is not None


def _arm_timer_from_file(ws: Path | str) -> None:
    """Startup / rearm: an UN-fired future deadline schedules its own
    call_later (precise to the point, naturally one-shot)."""
    p_wake = Path(ws) / TIMER_WAKE_REL
    if not p_wake.is_file() or p_wake.with_name(
            p_wake.name + ".fired").is_file():
        return
    try:
        wake = json.loads(p_wake.read_text(encoding="utf-8"))
        deadline = datetime.fromisoformat(
            str(wake.get("deadline_ts")).replace("Z", "+00:00"))
    except (OSError, ValueError):
        return
    delay = max(0.0, (deadline - datetime.now(timezone.utc)).total_seconds())
    asyncio.get_running_loop().call_later(delay, _fire_due_timer, ws)


async def _watcher_beat(harness, stop: asyncio.Event) -> None:
    """The Reactor poll beat: drives the attached watchers on their
    backoff skeleton; a watcher emits raw events into the loop queue
    only (single-thread ordered queue — no watcher threads)."""
    while not stop.is_set():
        produced = harness.poll_watchers()
        delay = harness.next_watcher_delay()
        # yield even after delivery: the consumer drains the queue, and
        # refetching without a yield busy-spins the loop
        await asyncio.sleep(0 if produced else delay)


def _settle_beat_faces(ws: Path | str, state) -> None:
    """The worker/settle beat faces (event-driven, never a timer): the
    revival self-check, the reap probe, the A-grid detector pass and
    the growth mint pass (the planner response faces)."""
    import kunglao_log
    self_check(ws)
    for silent in worker_reap_scan(ws):
        emit(ws, REAP_WINDOW_KIND,
             {"window": f"{silent['worker']}:"
              f"{silent['silent_minutes']}min silent"})
    try:
        import planner_handler
        planner_handler.detector_pass(ws, state.detector_findings)
        planner_handler.growth_mint_pass(ws)
    except ImportError as exc:
        print(f"[event_loop] planner faces UNAVAILABLE ({exc})",
              file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RuntimeError, yaml.YAMLError) as exc:  # loud, never dead loop
        kunglao_log.warn("event_loop.planner_beat",
                         f"{type(exc).__name__}: {exc}")


async def _mdp_step(ws: Path | str, event: dict, state, policy, emitter,
                    executors, *, harness=None) -> str | None:
    """One MDP transition for a consumed event: state update -> learning
    observe (A15: via to_thread, sync-only entry) -> handler dispatch ->
    harness routing -> beat faces -> policy step. Returns the exit reason
    when the loop must stop ("terminal" / "refs-empty"), else None."""
    import kunglao_log

    _mark_consumed(ws, event)
    # the eid (unique per landed row) separates double delivery of the
    # SAME row (fast path + feeder) from two DISTINCT same-kind rows in
    # one second — a second-resolution (ts, kind) key would drop the
    # latter
    key = (str(event.get("ts") or ""), str(event.get("kind") or ""),
           str(event.get("eid") or ""))
    if key in state.processed_events:
        return None  # a duplicate delivery of the SAME file row
    state.processed_events[key] = 1
    if len(state.processed_events) > 1024:
        state.processed_events.pop(next(iter(state.processed_events)))
    obs = state.update(event)
    if obs is not None:
        from decide_face import observe_and_persist
        await asyncio.to_thread(observe_and_persist, ws, policy, obs)
    await emitter.dispatch(event)
    if harness is not None: await harness.handle(event)  # noqa: E701
    if event.get("kind") == "dispatch.launched":
        # A12: the loop-side arming face — bounded stop on disk
        task_id = str((event.get("detail") or {}).get("task") or "dispatch")
        dispatch_deadline_arm(ws, task_id)
        _arm_timer_from_file(ws)
    if event.get("kind") in ("worker.completed", "settle.appended"):
        # the beat faces ride worker/settle (event-driven, never a timer)
        _settle_beat_faces(ws, state)
        # A16: the registry-driven mechanism pass rides the same beat —
        # default ON: the registered mechanisms ARE production behavior.
        # Subprocess runners wall-clock double the beat, so a harness may
        # set an exact 0 where that cost is prohibitive (explicit opt-out,
        # never the shipped default).
        import runtime_switches
        if runtime_switches.get_bool("KUNGLAO_MECH_PASS_ON_BEAT"):
            try:
                from mechanism_scheduler import run_due as _run_due
                mech = await asyncio.to_thread(_run_due, ws, budget_s=90.0)
                kunglao_log.emit(
                    ws, actor="event_loop", action="mech_run",
                    detail=f"A16 beat: ran={mech.get('ran')} "
                           f"skipped={mech.get('skipped')} "
                           f"dropped={mech.get('dropped')}")
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError, RuntimeError) as exc:  # the beat never blocks
                kunglao_log.emit(
                    ws, actor="event_loop", action="mech_reject",
                    detail=f"A16 mechanism pass failed: "
                           f"{type(exc).__name__}: {exc}")
    wake_contract.record_event_turn(ws, event, state.dispatchable)
    return _decision_step(ws, state, policy, executors)


#: the rising-edge stall bookkeeping (per workspace): the monitor.stale
#: producer emits once per 0->stalled transition — never per beat or per
#: value change (#1236 A)
_STALLED_WS: dict[str, bool] = {}

#: the rising-edge step-failure bookkeeping (same shape, same discipline:
#: one emit per 0->failing transition, never per beat)
_STEP_FAILED_WS: dict[str, bool] = {}


def _poll_faces(ws: Path | str) -> None:
    """The P1 poll phase (runs when the 1s queue wait expires): due timer
    -> cadence probe -> self_check, in order. Event-driven callers (the
    A12 arming / worker-settle beats) run the same faces inline."""
    if timer_wake_due(ws) is not None:
        # the DeadlineWatcher single-consume face (fire + .fired rename)
        _fire_due_timer(ws)
    for silent in worker_reap_scan(ws):
        emit(ws, REAP_WINDOW_KIND,
             {"window": f"{silent['worker']}:"
              f"{silent['silent_minutes']}min silent"})
    # the monitor.stale producer (#1236 A): TRUE rising edge — emit once
    # on the 0->stalled transition (never per beat, never per value
    # change); the planner's replan face consumes it
    stalled = ledger_stall(ws) > 0
    was = _STALLED_WS.get(str(ws), False)
    if stalled and not was:
        emit(ws, MONITOR_STALE_KIND, {"source": "poll-beat"})
    _STALLED_WS[str(ws)] = stalled
    # the monitor.step-failure producer: N consecutive failing step
    # credits on the micro bank — same rising-edge discipline as the
    # stall face above; the correction consumer routes it like a stall
    failed = _step_failure_streak(Path(ws)) >= _STEP_FAILURE_STREAK
    was_failed = _STEP_FAILED_WS.get(str(ws), False)
    if failed and not was_failed:
        emit(ws, MONITOR_STEP_FAILURE_KIND, {"source": "poll-beat"})
    _STEP_FAILED_WS[str(ws)] = failed
    self_check(ws)


def _print_startup_overrides(ws: Path) -> Path:
    """Startup observability: name every env-steered non-default
    switch this loop run is under, or print the explicit none-active
    line — a silently-triggered env var is named at startup, never
    invisible. Returns the resolved workspace."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import

    ws = Path(ws).resolve()
    print(f"event_loop: runtime overrides: "
          f"{runtime_switches.OverridesObserver().compact()}")
    return ws


def _build_harness(ws: Path | str, *,
                   queue_sink=None):
    """Assemble the pure event-driven harness for one loop run: the
    declarative subscription table (the ReAct takeover plus the eight
    seven-step declaration skeletons), the Router with the seven-step
    completeness requirement, the handler state store, the EventLooper
    (event routing, state-machine progression, observability) and the
    five Reactor watchers attached declaratively."""
    from rlvr import event_harness
    from rlvr import event_looper
    from rlvr import event_sources
    from rlvr import seven_step
    table = event_harness.SubscriptionTable(known_kinds=tuple(EVENTS))
    emit_fn = lambda kind, detail: emit(ws, kind, detail)  # noqa: E731
    react = event_harness.ReActHandler(emit=emit_fn)
    table.declare(event_harness.REACT_HANDLER_ID,
                  event_harness.EXCEPTION_EVENT_KINDS, react.handle,
                  state_machine=event_harness.StateMachineSpec())
    seven_step.SevenStepDeclarations().declare_into(table)
    router = event_harness.Router(
        table,
        required_handlers=seven_step.SevenStepDeclarations.REQUIRED_HANDLERS)
    store = event_harness._HandlerStateStore(ws)
    looper = event_looper.EventLooper(
        ws, table=table, react=react, router=router, store=store,
        emit=emit_fn, context_factory=HandlerContext, clock=time.monotonic,
        queue_sink=queue_sink)
    for watcher in event_sources.default_watchers(ws):
        looper.attach(watcher)
    return looper


async def run_loop(ws: Path | str, handlers: dict | None = None,
                   actions: dict | None = None, *,
                   session: str | None = None,
                   seed: int | None = None) -> str:
    """The loop runner (asyncio-native): the Reactor watcher beat drives
    the five attached watchers (registry feed + file diff + subagent +
    worker-msg + deadline, 0.05s -> 1s backoff) into an asyncio.Queue;
    deadlines ride loop.call_later (.fired keeps restart-rearm); learning
    updates stay sync-only via to_thread (A15). ``listen`` is the ONE
    resident loop process; its listener row is internal to this loop."""
    errors = validate_manifest(handlers, actions)
    if errors:
        raise ValueError("manifest invalid at loop start:\n  "
                         + "\n  ".join(errors))
    executors = _resolve_action_executors(actions or ACTIONS)
    emitter = EventEmitter(ws, handlers=handlers)
    register_listener(ws, session=session)
    import planner_handler  # the manifest resolved it already — bind ws
    planner_handler.bind_workspace(ws)
    state = LoopState(ws)
    from decide_face import loop_policy  # the shared persisted posterior
    policy = loop_policy(ws, seed)
    queue: asyncio.Queue = asyncio.Queue()
    global _LOOP_QUEUE
    _LOOP_QUEUE = queue  # same-process emits take the fast path (#1236 D)
    harness = _build_harness(ws, queue_sink=queue.put_nowait)
    harness.bootstrap()
    stop = asyncio.Event()

    _arm_timer_from_file(ws)
    watcher_task = asyncio.create_task(_watcher_beat(harness, stop))

    reason = "refs-empty"
    try:
        # Node empty-set semantics: no refs AND no wake source (queue /
        # unconsumed rows / due timer) -> nothing can ever wake the loop;
        # exit immediately instead of sleeping forever.
        if state.refs_empty() and not _pending_sources(ws):
            return _refs_empty_exit(ws, reason)
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # the 1s wait expiry IS the poll beat (libuv timers
                # equivalence): service the faces, then re-check the exit
                _poll_faces(ws)
                harness.check_stalls()
                if state.refs_empty() and not _pending_sources(ws):
                    reason = _refs_empty_exit(ws, "refs-empty")
                    break
                continue
            step = await _mdp_step(ws, event, state, policy, emitter,
                                   executors, harness=harness)
            if step:
                reason = step
                break
    finally:
        stop.set()
        watcher_task.cancel()
        unregister_listener(ws, session=session)
        _LOOP_QUEUE = None  # the fast path dies with the loop (#1236 D)
    return reason


def _status_cli(ws: Path) -> int:
    """The status subcommand's read face."""
    doc = _read(ws)
    live = sum(1 for r in doc["listeners"] if _pid_alive(int(r.get("pid") or 0)))
    print(json.dumps({"schema": doc.get("schema"), "listeners": len(doc["listeners"]),
                      "live_listeners": live, "armed": armed(ws), "events": len(doc["events"]),
                      "pending": len(iter_pending(ws))}, ensure_ascii=False))
    return 0


_REMOVED_SUBCOMMANDS = ("register", "unregister")
_REMOVED_NOTICE = (
    "event_loop: the {name!r} subcommand was removed — a listener is an "
    "internal component of the resident loop (no subcommand carries "
    "lifecycle semantics). Mount the ONE resident loop on the Claude Code "
    "shell background: python scripts/event_loop.py <ws> listen --session "
    "<id> (query/inject entries: status / emit / decide / armed).")


def _removed_subcommand(raw: list[str]) -> int | None:
    if len(raw) >= 2 and raw[1] in _REMOVED_SUBCOMMANDS:
        print(_REMOVED_NOTICE.format(name=raw[1]), file=sys.stderr)
        return 2
    return None


def _emit_cli(ap, ws: Path, args) -> int:
    detail = json.loads(args.detail)
    if not isinstance(detail, dict):
        ap.error("--detail must be a JSON object")
    print(f"event_loop: emitted {args.kind} "
          f"({emit(ws, args.kind, detail)} events stored)")
    return 0


def _armed_cli(ws: Path) -> int:
    is_armed = armed(ws)
    print(f"event_loop: {'ARMED' if is_armed else 'UNARMED'} ({ws})")
    return 0 if is_armed else 1


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    # argv[0]=workspace, argv[1]=subcommand; decide wiring lives in decide_face
    if len(raw) >= 2 and raw[1] == "decide":
        import decide_face  # noqa: PLC0415 — lazy: only a decide turn loads it
        return decide_face.cli(raw[0], raw[2:])
    removed = _removed_subcommand(raw)
    if removed is not None:
        return removed
    ap = argparse.ArgumentParser(
        prog="event_loop.py",
        description="the event-loop face (listen / emit / armed / status / "
                    "decide): ONE resident loop process + query/inject entries")
    ap.add_argument("workspace")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("emit")
    p.add_argument("--kind", required=True)
    p.add_argument("--detail", default="{}", help="JSON object payload")
    sub.add_parser("armed")
    sub.add_parser("status")
    p = sub.add_parser("listen")
    p.add_argument("--session", default=None)
    args = ap.parse_args(argv)
    ws = Path(args.workspace).resolve()
    if args.cmd == "emit":
        return _emit_cli(ap, ws, args)
    if args.cmd == "armed":
        return _armed_cli(ws)
    if args.cmd == "status":
        return _status_cli(ws)
    # listen — the ONE resident loop runner (mounted on the shell background)
    ws = _print_startup_overrides(ws)
    reason = asyncio.run(run_loop(ws, session=args.session))
    print(f"event_loop: loop exited ({reason})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
