#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""event_loop.py — the four-step policy outer loop (the ONE resident process).

The outer loop is the RL closure and nothing else:

      state = env.state()
      while not env.terminal(state):
          action = policy.sample(state)            # run_chain(...) | wait
          result = env.run_chain(action, runner)   # synchronous inner loop
          policy.observe(result.steps)             # the single update entry
          state = env.state()

  env is ``rlvr.chain_env.ChainEnvironment`` (run_chain executes
  ROLLOUT -> VERIFY -> SETTLE synchronously and returns one reward);
  policy is the outer ``OuterPolicy`` over the single posterior
  (``rlvr.policy.Policy``); the runner is the injected role-act seam
  (production binding ``CCDispatchRunner``). No relay step, no
  decide_chain branch, no planner beat, no tick scheduler: one loop,
  one environment, one posterior.

  Node.js semantics kept: an event emitter + an async wake queue; the
  ONLY mechanism taken from the event loop for control flow is ref
  semantics — pending workers and open claims are refs; liveness =
  PROCESS liveness: an event loop dies with its process. There are no
  timers, no OS cron line, no tick-continuity standard. ``armed`` = a
  live listener process registered AND the ref set non-empty.

  The formal event taxonomy is DEFINED FIRST (EVENTS below): every
  event kind is declared as data — severity, payload schema, producer —
  before the loop listens. emit() refuses unknown kinds (an unregistered
  kind is a bug; register_extension is the explicit escape). Dispatch of
  events goes through the declared HANDLERS table (a kind with no
  handler carries an explicit ``policy: unhandled`` entry — silence is
  always a declared decision).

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
Exit 0.

The resident loop is ONE process mounted on the Claude Code shell
background (run_in_background) — not a setsid daemon, not a port
listener; the listener row is an internal component of that loop (never
a separate one-shot process). The CLI surface is query/inject entries
only (status / emit / armed, through the runs/ registry) — the removed
register / unregister / decide subcommands refuse loudly and point at
the resident `listen` form.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime
import json
import os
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
HANDLER_TIMEOUT_KIND = "handler.timeout"
#: the async-completion receipt event (the vocabulary face below
#: declares it; the offload face emits it on handler completion)
HANDLER_COMPLETED_KIND = "loop.handler-completed"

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
        "producer": "scripts/rlvr/agent_runner.py (#1236 B: the commit face)",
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
    # -- the A-grid detector alarms (the planner response face) ---------------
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
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "the claim set changed (state_transition output; "
                       "restarts the seven-step cycle)",
    },
    "claim.selected": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "dts_sample selected a claim (the sole "
                       "authoritative draw)",
    },
    "subtask.resolved": {
        "severity": "info", "payload_schema": ["claim", "subtask"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "subtask_resolve resolved the selected subtask",
    },
    "chain.compiled": {
        "severity": "info", "payload_schema": ["claim", "chain"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "chain_compile produced the chain plan",
    },
    "chain.delivered": {
        "severity": "info", "payload_schema": ["claim", "chain"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "the compiled chain was delivered to its first "
                       "step",
    },
    "step.completed": {
        "severity": "info", "payload_schema": ["claim", "step"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "one chain step completed (step_handoff input)",
    },
    "step.started": {
        "severity": "info", "payload_schema": ["claim", "step"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "step_handoff started the next chain step",
    },
    "verify.verified": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "verify_dispatch produced the red-team verdict",
    },
    "settle.settled": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "settle_gate produced the settlement ruling",
    },
    "env.updated": {
        "severity": "info", "payload_schema": ["claim"],
        "producer": "scripts/event_loop.py (event watcher)",
        "description": "env_update applied the learning update",
    },
    "loop.exit": {
        "severity": "info", "payload_schema": ["reason"],
        "producer": "scripts/event_loop.py (event watcher)",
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


def validate_manifest(handlers: dict | None = None) -> list[str]:
    """Manifest completeness gate: every taxonomy kind DECLARED (present
    in the table), every declared handler_fn RESOLVABLE. Returns error
    strings; a non-empty list is a fail-loud refusal at loop start."""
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

#: the action space — the outer policy's scheduling actions (run_chain / wait).
#: ``run_chain`` executes one synchronous environment step (claim + family +
#: chain params); ``wait`` means no dispatchable claim is open. The
#: vocabulary is closed; the policy-layer action space is nothing else.
ACTION_SPACE = ("run_chain", "wait")


def _sampler_rng_seed(seed):
    """The seed passed through to the posterior draws (None = the shipped
    continuous decision stream; an int pins a mechanical replay)."""
    return seed


class OuterPolicy:
    """The outer-policy face (the four-step loop's ``policy``): ``sample(state)``
    returns the next action — a ``run_chain`` action mapping carrying the
    claim and the sampled family, or ``wait`` when no dispatchable claim is
    open — and ``observe(steps)`` is the single posterior update entry,
    delegating to ``rlvr.policy.Policy`` (the one Beta posterior over
    (scenario signature, arm family)).

    The claim draw uses the dispatch selection law
    (``rlvr.dispatch_selection.select_claims``) at the scenario signature —
    the register order is not the selection. The family draw rides
    ``Policy.sample`` at the same scenario key, so a settled step moves
    the next draw. ``seed`` pins both draws (mechanical replay).
    """

    def __init__(self, ws, *, seed=None):
        self.ws = Path(ws)
        self.seed = seed
        from rlvr.policy import Policy  # noqa: PLC0415 — lazy (cycle-clean)
        self._policy = Policy(self.ws, seed=_sampler_rng_seed(seed))

    @property
    def policy(self):
        """The one posterior face (rlvr.policy.Policy)."""
        return self._policy

    def sample(self, state: dict) -> dict:
        """One outer step: ``run_chain(claim, family)`` or ``wait``."""
        from rlvr import dispatch_selection  # noqa: PLC0415 — lazy
        from rlvr import q_cells  # noqa: PLC0415 — lazy
        claims = [c for c in ((state or {}).get("claims") or []) if c]
        if not claims:
            return {"action": "wait"}
        sig = q_cells.scenario_signature(self.ws)
        receipt = self._policy.sample(
            sig, decision_id="lp-" + uuid.uuid4().hex[:12])
        family = str(receipt.get("family") or "")
        selection = dispatch_selection.select_claims(
            self.ws, sig, family, seed=self.seed)
        claim = str(selection.get("chosen") or "")
        if claim not in claims:
            claim = sorted(claims)[0]
        try:  # the decision receipt ledger (the regret scoreboard's feed)
            from rlvr import regret  # noqa: PLC0415 — lazy leaf
            regret.append_receipt(self.ws, selection,
                                  decision_id=str(receipt.get("decision_id")
                                                  or ""))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # telemetry, never the draw
            warn("event_loop.receipt",
                 f"{type(exc).__name__}: {exc}")
        return {"action": "run_chain", "claim": claim,
                "family": family, "tier": 1,
                "decision_id": str(receipt.get("decision_id") or ""),
                "selection": selection, "receipt": receipt}

    def observe(self, steps) -> list:
        """The single update entry: one q-cell-obs row per settled step."""
        return self._policy.observe(steps)


def _is_wait(action) -> bool:
    """True when the sampled outer action is the wait (no-work) arm."""
    if isinstance(action, str):
        return action == "wait"
    return not action or str(action.get("action") or "wait") == "wait"


def chain_cycle(ws: Path | str, *, env, policy, runner) -> str:
    """The four-step outer loop (the ONE RL loop):

        state = env.state()
        while not env.terminal(state):
            action = policy.sample(state)
            result = env.run_chain(action, runner)
            policy.observe(result.steps)
            state = env.state()

    ``env`` is the ChainEnvironment, ``policy`` the OuterPolicy over the
    single posterior, ``runner`` the injected role-act seam. Returns the
    exit reason: ``terminal`` (the environment reached its terminal
    judgment), ``wait`` (the policy sampled the no-work arm while the
    environment holds non-terminal state) or ``refs-empty`` (no work at
    all at entry)."""
    import pq_claims  # noqa: PLC0415 — lazy seam: PQ claims before state
    pq_claims.seed_from_task_spec(Path(ws))
    state = env.state()
    if env.terminal(state):
        return "refs-empty"
    while True:
        action = policy.sample(state)
        if _is_wait(action):
            return "wait"
        result = env.run_chain(action, runner)
        steps = (result.get("steps") if isinstance(result, dict)
                 else getattr(result, "steps", None)) or []
        policy.observe(steps)
        state = env.state()
        if env.terminal(state):
            return "terminal"


# ---------------------------------------------------------------------------
# 6. THE LOOP FACES — the ledger projections the monitor faces read.
#    The outer loop body is ``chain_cycle`` above; the projection helpers
#    below feed the event-driven monitor faces (stall / step-failure
#    rising edges) and the smoke checks — reads only.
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


def _register_claim_row(ws: Path, cid: str) -> dict | None:
    """The claim's register row; None when absent or unreadable."""
    try:
        import yaml
        reg = yaml.safe_load((Path(ws) / "claim-register.yaml")
                             .read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return None
    claims = [c for c in (reg.get("claims") or [])
              if isinstance(c, dict) and c.get("id")]
    return next((r for r in claims if str(r.get("id") or "") == cid), None)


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
        row = _register_claim_row(Path(ws), cid)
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


def terminal_deliver(ws: Path | str, trigger: str, *, require_full: bool = False) -> None:
    """Every loop exit runs the shared terminal delivery judgment.

    ``require_full`` marks the refs-empty exits: partial deliveries are
    the Stop interlock's face, never a refs-empty exit's."""
    from rlvr import terminal_delivery  # noqa: PLC0415 — lazy (cycle)
    terminal_delivery.deliver_loop_exit(ws, trigger, require_full=require_full)


def _refs_empty_exit(ws: Path | str, reason: str) -> str:
    terminal_deliver(ws, "loop:refs-empty", require_full=True)
    return reason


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


def _settle_beat_faces(ws: Path | str) -> None:
    """The worker/settle beat faces (event-driven, never a timer): the
    revival self-check and the reap probe."""
    self_check(ws)
    for silent in worker_reap_scan(ws):
        emit(ws, REAP_WINDOW_KIND,
             {"window": f"{silent['worker']}:"
              f"{silent['silent_minutes']}min silent"})


class _EventDedupe:
    """In-process event-delivery dedupe (bounded): a file row delivered
    twice (fast path + feeder) is one identity — a duplicate delivery is
    a no-op."""

    CAP = 1024

    def __init__(self) -> None:
        self._seen: dict[tuple, int] = {}

    def once(self, event: dict) -> bool:
        """True the first time this event identity is seen, else False."""
        key = (str(event.get("ts") or ""), str(event.get("kind") or ""),
               str(event.get("eid") or ""))
        if key in self._seen:
            return False
        self._seen[key] = 1
        if len(self._seen) > self.CAP:
            self._seen.pop(next(iter(self._seen)))
        return True


async def _mdp_step(ws: Path | str, event: dict, emitter, *,
                    harness=None, dedupe: _EventDedupe | None = None) -> None:
    """One consumed event turn: consumption mark -> handler dispatch ->
    harness routing -> dispatch-deadline arming -> worker/settle beat
    faces -> wake-contract row. The RL step is the four-step cycle the
    caller runs (``chain_cycle``): an event turn never samples policy
    actions and never writes learning state."""
    if dedupe is not None and not dedupe.once(event):
        return  # a duplicate delivery of the SAME file row
    _mark_consumed(ws, event)
    await emitter.dispatch(event)
    if harness is not None:
        await harness.handle(event)
    if event.get("kind") == "dispatch.launched":
        # A12: the loop-side arming face — bounded stop on disk
        task_id = str((event.get("detail") or {}).get("task") or "dispatch")
        dispatch_deadline_arm(ws, task_id)
        _arm_timer_from_file(ws)
    if event.get("kind") in ("worker.completed", "settle.appended"):
        # the beat faces ride worker/settle (event-driven, never a timer)
        _settle_beat_faces(ws)
    wake_contract.record_event_turn(ws, event, refs(ws)["claims"])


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
    # change)
    stalled = ledger_stall(ws) > 0
    was = _STALLED_WS.get(str(ws), False)
    if stalled and not was:
        emit(ws, MONITOR_STALE_KIND, {"source": "poll-beat"})
    _STALLED_WS[str(ws)] = stalled
    # the monitor.step-failure producer: N consecutive failing step
    # credits on the micro bank — same rising-edge discipline as the
    # stall face above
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
    table = event_harness.SubscriptionTable(known_kinds=tuple(EVENTS))
    emit_fn = lambda kind, detail: emit(ws, kind, detail)  # noqa: E731
    react = event_harness.ReActHandler(emit=emit_fn)
    table.declare(event_harness.REACT_HANDLER_ID,
                  event_harness.EXCEPTION_EVENT_KINDS, react.handle,
                  state_machine=event_harness.StateMachineSpec())
    router = event_harness.Router(table)
    store = event_harness._HandlerStateStore(ws)
    looper = event_looper.EventLooper(
        ws, table=table, react=react, router=router, store=store,
        emit=emit_fn, context_factory=HandlerContext, clock=time.monotonic,
        queue_sink=queue_sink)
    for watcher in event_sources.default_watchers(ws):
        looper.attach(watcher)
    return looper


async def run_loop(ws: Path | str, handlers: dict | None = None, *,
                   session: str | None = None,
                   seed: int | None = None,
                   runner=None, env=None, policy=None) -> str:
    """The listen loop (asyncio-native): register the listener, then run
    the four-step outer loop (``chain_cycle``: policy.sample ->
    env.run_chain -> policy.observe -> env.state) to the environment's
    terminal judgment. ``env`` / ``policy`` / ``runner`` are injectable
    (tests pass doubles); the defaults are the ChainEnvironment, the
    OuterPolicy over the one posterior and the production
    CCDispatchRunner binding. When the policy samples ``wait`` while wake
    sources remain, the resident loop drains wake events (handlers +
    harness) and re-runs the cycle; wake turns never sample actions and
    never write learning state."""
    errors = validate_manifest(handlers)
    if errors:
        raise ValueError("manifest invalid at loop start:\n  "
                         + "\n  ".join(errors))
    ws = Path(ws)
    emitter = EventEmitter(ws, handlers=handlers)
    register_listener(ws, session=session)
    if env is None:
        from rlvr.chain_env import ChainEnvironment  # noqa: PLC0415 — lazy
        env = ChainEnvironment(ws, seed=seed)
    if policy is None:
        policy = OuterPolicy(ws, seed=seed)
    if runner is None:
        from rlvr.agent_runner import CCDispatchRunner  # noqa: PLC0415
        runner = CCDispatchRunner()
    queue: asyncio.Queue = asyncio.Queue()
    global _LOOP_QUEUE
    _LOOP_QUEUE = queue  # same-process emits take the fast path (#1236 D)
    harness = _build_harness(ws, queue_sink=queue.put_nowait)
    harness.bootstrap()
    stop = asyncio.Event()
    _arm_timer_from_file(ws)
    watcher_task = asyncio.create_task(_watcher_beat(harness, stop))
    dedupe = _EventDedupe()
    reason = "refs-empty"
    try:
        reason = chain_cycle(ws, env=env, policy=policy, runner=runner)
        while reason == "wait" and _pending_sources(ws):
            try:
                event = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                _poll_faces(ws)
                harness.check_stalls()
                reason = chain_cycle(ws, env=env, policy=policy,
                                     runner=runner)
                continue
            await _mdp_step(ws, event, emitter, harness=harness,
                            dedupe=dedupe)
            reason = chain_cycle(ws, env=env, policy=policy, runner=runner)
        if reason == "terminal":
            terminal_deliver(ws, "loop:terminal")
        elif reason == "refs-empty":
            reason = _refs_empty_exit(ws, reason)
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


_REMOVED_SUBCOMMANDS = ("register", "unregister", "decide")
_REMOVED_NOTICE = (
    "event_loop: the {name!r} subcommand was removed — a listener is an "
    "internal component of the resident loop (no subcommand carries "
    "lifecycle semantics). Mount the ONE resident loop on the Claude Code "
    "shell background: python scripts/event_loop.py <ws> listen --session "
    "<id> (query/inject entries: status / emit / armed).")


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
    removed = _removed_subcommand(raw)
    if removed is not None:
        return removed
    ap = argparse.ArgumentParser(
        prog="event_loop.py",
        description="the four-step event-loop face (listen / emit / armed / "
                    "status): ONE resident loop process + query/inject entries")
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
