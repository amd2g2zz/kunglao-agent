# -*- coding: utf-8 -*-
"""rlvr/seven_step.py — the seven-step handler declaration skeleton.

The seven-step lifecycle maps onto declarative ``event -> handler ->
event`` chains on the subscription table: eight handlers each declare
(listened events, placeholder callback, per-handler state machine,
causal preconditions, error-callback face). The business algorithms
belong to the later segments; this module delivers the declarations
plus the declaration-completeness validation that the router start
enforces (a missing seven-step handler is a red start).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from . import event_harness as eh

#: the seven-step cascade vocabulary (declared in scripts/event_loop.py EVENTS)
CLAIMS_CHANGED_KIND = "claims.changed"
CLAIM_SELECTED_KIND = "claim.selected"
SUBTASK_RESOLVED_KIND = "subtask.resolved"
CHAIN_COMPILED_KIND = "chain.compiled"
CHAIN_DELIVERED_KIND = "chain.delivered"
STEP_COMPLETED_KIND = "step.completed"
STEP_STARTED_KIND = "step.started"
VERIFIED_KIND = "verify.verified"
SETTLED_KIND = "settle.settled"
ENV_UPDATED_KIND = "env.updated"
LOOP_EXIT_KIND = "loop.exit"
WORKER_COMPLETED_KIND = "worker.completed"

#: the eight declared handlers in lifecycle order
SEVEN_STEP_HANDLERS = (
    "dts_sample",
    "subtask_resolve",
    "chain_compile",
    "step_handoff",
    "verify_dispatch",
    "settle_gate",
    "env_update",
    "state_transition",
)


@dataclass(frozen=True)
class StepSpec:
    """One lifecycle step's declaration input: listened events, produced
    events and causal preconditions."""
    handler_id: str
    events: tuple[str, ...]
    produces: tuple[str, ...]
    requires: tuple[tuple[str, tuple[str, ...]], ...] = ()

    def requires_map(self) -> dict[str, tuple[str, ...]]:
        return dict(self.requires)


#: the lifecycle edge table (trigger -> handler -> produced event; causal
#: preconditions gate every downstream step on its upstream observation)
STEP_SPECS: tuple[StepSpec, ...] = (
    StepSpec("dts_sample",
             (CLAIMS_CHANGED_KIND, WORKER_COMPLETED_KIND),
             (CLAIM_SELECTED_KIND,)),
    StepSpec("subtask_resolve",
             (CLAIM_SELECTED_KIND,),
             (SUBTASK_RESOLVED_KIND,)),
    StepSpec("chain_compile",
             (SUBTASK_RESOLVED_KIND,),
             (CHAIN_COMPILED_KIND,),
             ((SUBTASK_RESOLVED_KIND, (CLAIM_SELECTED_KIND,)),)),
    StepSpec("step_handoff",
             (STEP_COMPLETED_KIND,),
             (STEP_STARTED_KIND,),
             ((STEP_COMPLETED_KIND, (CHAIN_COMPILED_KIND,)),)),
    StepSpec("verify_dispatch",
             (CHAIN_DELIVERED_KIND,),
             (VERIFIED_KIND,),
             ((CHAIN_DELIVERED_KIND, (CHAIN_COMPILED_KIND,)),)),
    StepSpec("settle_gate",
             (VERIFIED_KIND,),
             (SETTLED_KIND,),
             ((VERIFIED_KIND, (CHAIN_DELIVERED_KIND,)),)),
    StepSpec("env_update",
             (SETTLED_KIND,),
             (ENV_UPDATED_KIND,),
             ((SETTLED_KIND, (VERIFIED_KIND,)),)),
    StepSpec("state_transition",
             (ENV_UPDATED_KIND,),
             (CLAIMS_CHANGED_KIND, LOOP_EXIT_KIND),
             ((ENV_UPDATED_KIND, (SETTLED_KIND,)),)),
)


class PlaceholderCallback:
    """The declared callback placeholder: records the invocation and does
    nothing else (business algorithms land in the later segments)."""

    def __init__(self, handler_id: str) -> None:
        self.handler_id = str(handler_id)
        self.calls: list[Any] = []

    def __call__(self, ctx: Any) -> None:
        self.calls.append(ctx)
        return None


class PlaceholderErrorCallback:
    """The declared error-callback face placeholder: declines every error
    (returns False) so the escalation rises to the ReAct takeover — an
    error callback that handles nothing never swallows."""

    def __init__(self, handler_id: str) -> None:
        self.handler_id = str(handler_id)
        self.calls: list[Any] = []

    def __call__(self, ctx: Any) -> bool:
        self.calls.append(ctx)
        return False


@dataclass(frozen=True)
class SevenStepDeclaration:
    """One handler's seven-step declaration (the full declared face)."""
    handler_id: str
    events: tuple[str, ...]
    produces: tuple[str, ...]
    requires: Mapping[str, tuple[str, ...]]
    state_machine: eh.StateMachineSpec
    callback: Any
    error_callback: Any


class SevenStepDeclarations:
    """The declaration set for the eight seven-step handlers: declares
    the skeleton on a SubscriptionTable and validates that the table
    covers every required handler. Callback/error-callback/state-machine
    overrides are injectable for tests and for the later segment bodies."""

    REQUIRED_HANDLERS = SEVEN_STEP_HANDLERS

    def __init__(
            self, *,
            callbacks: Mapping[str, Any] | None = None,
            error_callbacks: Mapping[str, Any] | None = None,
            state_machines: Mapping[str, eh.StateMachineSpec] | None = None,
    ) -> None:
        self._callbacks = dict(callbacks or {})
        self._error_callbacks = dict(error_callbacks or {})
        self._state_machines = dict(state_machines or {})

    def declarations(self) -> tuple[SevenStepDeclaration, ...]:
        out: list[SevenStepDeclaration] = []
        for spec in STEP_SPECS:
            hid = spec.handler_id
            callback = self._callbacks.get(hid)
            error_callback = self._error_callbacks.get(hid)
            state_machine = self._state_machines.get(hid)
            out.append(SevenStepDeclaration(
                handler_id=hid,
                events=spec.events,
                produces=spec.produces,
                requires=spec.requires_map(),
                state_machine=state_machine or eh.StateMachineSpec(),
                callback=(callback if callback is not None
                          else PlaceholderCallback(hid)),
                error_callback=(error_callback if error_callback is not None
                                else PlaceholderErrorCallback(hid)),
            ))
        return tuple(out)

    def declare_into(
            self, table: eh.SubscriptionTable
    ) -> dict[str, eh.Subscription]:
        """Declare every seven-step handler on the subscription table."""
        declared: dict[str, eh.Subscription] = {}
        for decl in self.declarations():
            declared[decl.handler_id] = table.declare(
                decl.handler_id, decl.events, decl.callback,
                state_machine=decl.state_machine,
                requires=dict(decl.requires),
                error_callback=decl.error_callback)
        return declared

    def missing(self, table: eh.SubscriptionTable) -> tuple[str, ...]:
        """Required handler ids with no declaration in the table."""
        return tuple(hid for hid in SEVEN_STEP_HANDLERS
                     if table.get(hid) is None)

    def validate_against(self, table: eh.SubscriptionTable) -> list[str]:
        """Completeness errors: an undeclared seven-step handler is red."""
        missing = self.missing(table)
        if not missing:
            return []
        return ["seven-step handlers missing from the subscription table: "
                + ", ".join(missing)]
