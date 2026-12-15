# -*- coding: utf-8 -*-
"""loop_mcts.py — deterministic, seeded MCTS scenario tester over the
loop's control plane.

The loop's closure contract has a narrow waist: a worker that stops
with artifacts must park a blind settlement input; a decision tick
must surface that parked input; the settler must rule; only then can
the claim terminalize and bank credit; and only then can the verdict
be delivered. This module models exactly that waist as a finite state
machine and searches it with UCT Monte Carlo tree search under seeded
environment perturbations:

  worker          done | fail | stall
  verification    pass | fail | absent
  settler         pass | fail | absent | delayed
  events          duplicate wake events
  budget          cut before the worker stop, after the worker stop, or
                  after the park and before the settlement (a seeded
                  delay places that cut inside the window; settlement
                  closes the window)
  wake consumer   alive / absent
  dispatch gates  read targets and facts-snapshot marker (dispatch
                  envelope gates, not settlement reads)
  write gates     verifier record and an unrelated write refusal

The settlement read itself is unconditional: a decision tick over a
parked input carries it as a pending settlement whenever the fixed
semantics are active; the dispatch gates do not touch that surface.

Actions are the loop's control-plane verbs: dispatch worker, dispatch
verifier, park the blind input, decide tick, rule the settler, write
the fact, deliver the verdict, exit.

Two semantics share one action space:

  fix_enabled=False  the pre-fix loop: the decision surface never
                     carries pending settlements, so a parked input is
                     never routed to the settler and the run can end
                     undelivered with the settlement still parked.
  fix_enabled=True   the fixed contract: a decision tick refreshes from
                     the parked input and carries it as a pending
                     settlement, and exit is refused while a settlement
                     input is parked and UNRULED (the F2/K4 Stop
                     interlock: completion_gate blocks Stop while
                     pending_settlements is non-empty; a parsed verdict
                     clears the pending set even when the mint still
                     fails closed). Exit is a delivery attempt at the
                     tip: it closes when the verdict contract is already
                     met and fails closed only when the contract is unmet.

Current-code semantics modelled precisely (rc6 F1-F5):

  park window (K3)       pre-fix parks only when the step window on the
                         narrow evidence/ surface is non-empty; fixed
                         semantics parks on the widened evidence/ +
                         runs/ + scripts/ surface. ``artifact_surface``
                         selects the worker's output surface; a
                         ``none`` surface parks under neither.
  duplicate dedupe (K2)  ``verification_timing="late"`` lands the
                         verification record after the first settle
                         attempt: the ledger settles and the mint is
                         refused, then the record lands and a duplicate
                         re-settle must mint PROVEN without banking a
                         second credit (pre-fix the duplicate path stays
                         deadlocked).
  roles (K5)             ``cost_breaker=True`` trips the control-plane
                         breaker: worker dispatch is refused under both
                         semantics, while a verifier-role dispatch is
                         exempt only under the fixed contract.

Determinism: every draw is seeded from the scenario stamp and the
playout index; the clock is a step counter; no wall clock or global
RNG is consulted. Identical seeds and playout budgets replay
byte-identically.
"""
from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import asdict, dataclass, replace

OPEN = "OPEN"
IN_PROGRESS = "IN_PROGRESS"
PROVEN = "PROVEN"
REFUTED = "REFUTED"

WORKER_OUTCOMES = ("done", "fail", "stall")
VERIFICATION_OUTCOMES = ("pass", "fail", "absent")
SETTLER_OUTCOMES = ("pass", "fail", "absent", "delayed")
BUDGET_CUT_MODES = ("none", "before_worker_stop", "after_worker_stop",
                    "after_park_before_settle")
ARTIFACT_SURFACES = ("evidence", "scripts", "runs", "none")
#: the widened step-window surface (F2/K3a: evidence/ + runs/ + scripts/)
PARK_WINDOW_FIXED = ("evidence", "scripts", "runs")
#: the narrow pre-fix window (evidence/ only)
PARK_WINDOW_PRE_FIX = ("evidence",)
VERIFICATION_TIMINGS = ("before", "late")

ACTIONS = (
    "dispatch_worker",
    "park",
    "dispatch_verifier",
    "decide_tick",
    "rule_settler",
    "write_fact",
    "deliver",
    "exit",
)

#: the episode cap (a hard search bound, never a wall-clock bound)
MAX_STEPS = 16
#: the settled dispatch credit the fold banks on a proven claim
SETTLE_CREDIT = 1.0
#: the delayed settler's verdict latency, in loop actions
DELAY_TICKS = 2
#: UCT exploration constant
EXPLORATION = math.sqrt(2.0)
#: fraction of rollout steps that take a uniformly random legal action
#: (the rest take the progress heuristic) — exploration, not a policy
ROLLOUT_RANDOM = 0.2

#: outcomes that represent an undelivered settlement; the first is the
#: negative-reward failure shape the pre-fix semantics must exhibit
FAILURE_OUTCOMES = (
    "undelivered_exit_parked",
    "undelivered_truncated_parked",
    "no_dispatch_exit",
)


@dataclass(frozen=True)
class Scenario:
    """One seeded environment profile; every knob is an explicit
    perturbation the loop must be tested under."""

    worker: str = "done"
    verification: str = "pass"
    settler: str = "pass"
    duplicate_events: bool = False
    budget_cut: str = "none"
    cut_delay: int = 0
    listener_absent: bool = False
    gate_block: bool = False
    snapshot_ready: bool = True
    readtargets_ok: bool = True
    artifact_surface: str = "evidence"
    verification_timing: str = "before"
    cost_breaker: bool = False

    def __post_init__(self) -> None:
        if self.worker not in WORKER_OUTCOMES:
            raise ValueError(f"worker must be one of {WORKER_OUTCOMES}: "
                             f"{self.worker!r}")
        if self.verification not in VERIFICATION_OUTCOMES:
            raise ValueError(f"verification must be one of "
                             f"{VERIFICATION_OUTCOMES}: "
                             f"{self.verification!r}")
        if self.settler not in SETTLER_OUTCOMES:
            raise ValueError(f"settler must be one of {SETTLER_OUTCOMES}: "
                             f"{self.settler!r}")
        if self.budget_cut not in BUDGET_CUT_MODES:
            raise ValueError(f"budget_cut must be one of {BUDGET_CUT_MODES}: "
                             f"{self.budget_cut!r}")
        if type(self.cut_delay) is not int or not 0 <= self.cut_delay <= 3:
            raise ValueError("cut_delay must be an int in 0..3")
        if self.artifact_surface not in ARTIFACT_SURFACES:
            raise ValueError(f"artifact_surface must be one of "
                             f"{ARTIFACT_SURFACES}: "
                             f"{self.artifact_surface!r}")
        if self.verification_timing not in VERIFICATION_TIMINGS:
            raise ValueError(f"verification_timing must be one of "
                             f"{VERIFICATION_TIMINGS}: "
                             f"{self.verification_timing!r}")
        if not isinstance(self.cost_breaker, bool):
            raise ValueError("cost_breaker must be a bool")

    def stamp(self) -> str:
        """Stable identity used to seed every draw of this scenario."""
        return "/".join(str(v) for v in asdict(self).values())

    def as_dict(self) -> dict:
        return asdict(self)


def make_scenario(**overrides) -> Scenario:
    """Build one explicit scenario (unknown keys fail fast)."""
    return Scenario(**overrides)


def sample_scenario(seed: int) -> Scenario:
    """Draw one scenario from the seeded perturbation space.

    The four closure-critical knobs are stratified so a small seed
    range covers every branch; the gate/event knobs are drawn from a
    per-seed RNG (deterministic, no global RNG)."""
    s = int(seed)
    rng = random.Random(f"loop-mcts/scenario/{s}")
    duplicate_events = rng.random() < 0.25
    listener_absent = rng.random() < 0.20
    gate_block = rng.random() < 0.10
    snapshot_ready = rng.random() >= 0.10
    readtargets_ok = rng.random() >= 0.10
    surface_r = rng.random()
    timing_r = rng.random()
    breaker_r = rng.random()
    artifact_surface = (
        "none" if surface_r < 0.06 else
        "scripts" if surface_r < 0.12 else
        "runs" if surface_r < 0.25 else "evidence")
    return Scenario(
        worker=WORKER_OUTCOMES[s % 3],
        verification=VERIFICATION_OUTCOMES[(s // 3) % 3],
        settler=SETTLER_OUTCOMES[(s // 9) % 4],
        budget_cut=BUDGET_CUT_MODES[(s // 36) % len(BUDGET_CUT_MODES)],
        cut_delay=(s // 144) % 3,
        duplicate_events=duplicate_events,
        listener_absent=listener_absent,
        gate_block=gate_block,
        snapshot_ready=snapshot_ready,
        readtargets_ok=readtargets_ok,
        artifact_surface=artifact_surface,
        verification_timing=("late" if timing_r < 0.20 else "before"),
        cost_breaker=breaker_r < 0.12,
    )


@dataclass
class LoopState:
    """The control-plane state one episode evolves."""

    scenario: Scenario
    fix_enabled: bool
    steps: int = 0
    claim: str = OPEN
    worker: str = "idle"
    dispatch_attempted: bool = False
    worker_started: bool = False
    worker_stop_done: bool = False
    verifier: str = "none"
    verifier_dispatched: bool = False
    verifier_timer: int = -1
    parked: bool = False
    surfaced: bool = False
    ever_surfaced: bool = False
    settler_delay: int = -1
    settler_ruled: bool = False
    settler_absent: bool = False
    settled: bool = False
    settle_recorded: bool = False
    duplicate_settles: int = 0
    duplicate_mints: int = 0
    credit: float = 0.0
    fact_written: bool = False
    delivered: bool = False
    write_blocks: int = 0
    dispatch_blocks: int = 0
    wake_pending: int = 0
    decide_ticks: int = 0
    duplicate_ticks: int = 0
    cut_armed: bool = False
    cut_countdown: int = -1
    ledger: tuple[str, ...] = ()
    terminal: bool = False
    end_reason: str = ""


def _clone(state: LoopState) -> LoopState:
    return replace(state, ledger=state.ledger)


def _note(state: LoopState, *events: str) -> None:
    state.ledger = state.ledger + events


def initial_state(scenario: Scenario, fix_enabled: bool) -> LoopState:
    return LoopState(scenario=scenario, fix_enabled=bool(fix_enabled))


def legal_actions(state: LoopState) -> tuple[str, ...]:
    """The control-plane verbs legal in this state, in action order."""
    if state.terminal:
        return ()
    legal = []
    if (not state.worker_started and not state.dispatch_attempted
            and state.claim == OPEN):
        legal.append("dispatch_worker")
    if (state.worker == "done" and state.claim == IN_PROGRESS
            and not state.parked and not state.settler_ruled
            and _parkable(state)):
        legal.append("park")
    if state.worker == "done" and not state.verifier_dispatched:
        legal.append("dispatch_verifier")
    legal.append("decide_tick")
    if (state.surfaced and not state.settler_ruled
            and not state.settler_absent and state.settler_delay < 0):
        legal.append("rule_settler")
    if state.worker == "done" and not state.fact_written:
        legal.append("write_fact")
    if state.claim == PROVEN and state.fact_written and not state.delivered:
        legal.append("deliver")
    if _exit_legal(state):
        legal.append("exit")
    return tuple(legal)


def _parkable(state: LoopState) -> bool:
    """The K3 park window: the step window's raw-artifact surface. The
    pre-fix scan covered evidence/ only; fixed semantics parks on the
    widened evidence/ + runs/ + scripts/ surface (housekeeping faces are
    filtered by the settlement scorer's exclusion wall, not modelled as
    a separate surface here). A ``none`` surface has no raw artifact and
    parks under neither semantics."""
    surface = state.scenario.artifact_surface
    if surface == "none":
        return False
    allowed = (PARK_WINDOW_FIXED if state.fix_enabled
               else PARK_WINDOW_PRE_FIX)
    return surface in allowed


def _exit_legal(state: LoopState) -> bool:
    """The K4 Stop interlock: completion_gate blocks Stop while a
    settlement input is parked and UNRULED (pending_settlements
    non-empty). A parsed ruling clears the pending set even when the
    mint later fails closed; the pre-fix loop has no such guard."""
    if not state.fix_enabled:
        return True
    return not (state.parked and not state.settler_ruled)


def _end(state: LoopState, reason: str) -> None:
    state.terminal = True
    state.end_reason = reason
    _note(state, f"loop.end.{reason}")


def _refresh_decision(state: LoopState) -> None:
    """The decision tick's read surface. A parked blind input is read
    unconditionally as a pending settlement; the pre-fix surface never
    carries it (the located cadence break). The dispatch gates belong
    to the dispatch envelope and do not touch this read."""
    state.decide_ticks += 1
    if state.fix_enabled and state.parked and not state.settler_ruled:
        state.surfaced = True
        state.ever_surfaced = True
        _note(state, "decision.pending")
    else:
        state.surfaced = False
        _note(state, "decision.no_pending")


def _rule(state: LoopState, verdict: str) -> None:
    """Apply one settler ruling. A pass mints the claim PROVEN and
    banks credit only when the verification record resolved PASSED;
    a pass over an absent/failed record is surfaced-but-not-banked."""
    state.settler_ruled = True
    state.settler_delay = -1
    state.surfaced = False
    if verdict == "fail":
        state.claim = REFUTED
        state.parked = False
        state.settled = True
        state.settle_recorded = True
        _note(state, "claim.refuted")
        return
    if state.verifier != "pass":
        # the ledger settles; the PROVEN mint is refused without a
        # PASSED verification record
        state.settle_recorded = True
        _note(state, "settle.blocked.verification")
        return
    state.claim = PROVEN
    state.credit += SETTLE_CREDIT
    state.parked = False
    state.settled = True
    state.settle_recorded = True
    _note(state, "claim.proven", "credit.banked")


def _land_verifier(state: LoopState) -> None:
    """Land a late verification record and run the K2 duplicate re-settle:
    the fixed contract mints PROVEN without double-bank; the pre-fix
    duplicate path stays deadlocked (settled=False -> no mint)."""
    state.verifier = state.scenario.verification
    _note(state, f"verify.landed.{state.verifier}")
    if not (state.settler_ruled and state.parked and not state.settled):
        return
    state.duplicate_settles += 1
    if state.fix_enabled and state.verifier == "pass":
        state.claim = PROVEN
        state.credit += SETTLE_CREDIT
        state.parked = False
        state.settled = True
        state.duplicate_mints += 1
        _note(state, "settle.duplicate.minted", "claim.proven",
              "credit.banked")
    else:
        _note(state, "settle.duplicate.refused")


def _advance_environment(state: LoopState) -> None:
    """Resolve the events that land between two loop actions."""
    if state.worker == "running" and not state.worker_stop_done:
        if state.scenario.budget_cut == "before_worker_stop":
            _end(state, "budget_cut")
            return
        state.worker_stop_done = True
        state.worker = state.scenario.worker
        if state.worker == "done":
            state.wake_pending += (2 if state.scenario.duplicate_events
                                   else 1)
            _note(state, "worker.stop.done", "blind.input.ready")
        elif state.worker == "fail":
            _note(state, "worker.stop.fail")
        else:
            _note(state, "worker.stall")
        if state.scenario.budget_cut == "after_worker_stop":
            state.cut_armed = True
    if state.settler_delay > 0:
        state.settler_delay -= 1
        if state.settler_delay == 0:
            _rule(state, "pass")
    if state.verifier_timer > 0:
        state.verifier_timer -= 1
        if state.verifier_timer == 0:
            _land_verifier(state)
    if (not state.scenario.listener_absent and state.wake_pending > 0
            and not state.terminal):
        state.wake_pending -= 1
        if state.scenario.duplicate_events and state.wake_pending > 0:
            state.duplicate_ticks += 1
        _refresh_decision(state)
        _note(state, "decide.auto")


def _dispatch_block(state: LoopState) -> str:
    """The dispatch envelope's gates: read targets must resolve and the
    facts-snapshot marker must exist. A blocked dispatch never reaches
    the worker (or the verifier); the settlement read is unaffected."""
    if not state.scenario.readtargets_ok:
        return "read_targets"
    if not state.scenario.snapshot_ready:
        return "snapshot"
    return ""


def _do_dispatch_worker(state: LoopState, scenario: Scenario) -> None:
    state.dispatch_attempted = True
    block = _dispatch_block(state)
    if block:
        state.dispatch_blocks += 1
        _note(state, f"dispatch.blocked.{block}")
        return
    if scenario.cost_breaker:
        state.dispatch_blocks += 1
        _note(state, "dispatch.blocked.costbreaker")
        return
    state.claim = IN_PROGRESS
    state.worker = "running"
    state.worker_started = True
    _note(state, "dispatch.worker")


def _do_park(state: LoopState, scenario: Scenario) -> None:
    state.parked = True
    state.wake_pending += 2 if scenario.duplicate_events else 1
    _note(state, "blind.input.parked")
    if scenario.budget_cut == "after_park_before_settle":
        state.cut_countdown = scenario.cut_delay


def _do_dispatch_verifier(state: LoopState, scenario: Scenario) -> None:
    state.verifier_dispatched = True
    block = _dispatch_block(state)
    if block:
        state.dispatch_blocks += 1
        _note(state, f"verifier.blocked.{block}")
        return
    if scenario.cost_breaker and not state.fix_enabled:
        # K5 role exemption: the fixed breaker admits verifier-role
        # dispatches; the pre-fix breaker refused them too
        state.dispatch_blocks += 1
        _note(state, "verifier.blocked.costbreaker")
        return
    if scenario.verification_timing == "late":
        state.verifier = "pending"
        state.verifier_timer = DELAY_TICKS
        _note(state, "dispatch.verifier", "verify.pending")
        return
    state.verifier = scenario.verification
    _note(state, "dispatch.verifier", f"verify.{scenario.verification}")


def _do_decide_tick(state: LoopState, scenario: Scenario) -> None:
    if state.wake_pending > 0:
        state.wake_pending -= 1
    _refresh_decision(state)


def _do_rule_settler(state: LoopState, scenario: Scenario) -> None:
    if scenario.settler == "delayed":
        state.settler_delay = DELAY_TICKS
        _note(state, "settler.dispatched")
    elif scenario.settler == "pass":
        _rule(state, "pass")
    elif scenario.settler == "fail":
        _rule(state, "fail")
    else:
        state.settler_absent = True
        _note(state, "settler.absent")


def _do_write_fact(state: LoopState, scenario: Scenario) -> None:
    if state.verifier != "pass":
        state.write_blocks += 1
        _note(state, "write.blocked.verifier")
    elif scenario.gate_block:
        state.write_blocks += 1
        _note(state, "write.blocked.gate")
    else:
        state.fact_written = True
        _note(state, "fact.written")


def _deliverable(state: LoopState) -> bool:
    return state.claim == PROVEN and state.fact_written and not state.delivered


def _do_deliver(state: LoopState, scenario: Scenario) -> None:
    state.delivered = True
    _end(state, "deliver")


def _do_exit(state: LoopState, scenario: Scenario) -> None:
    """Exit runs the delivery judgment at the tip: it closes when the
    verdict contract is already met; otherwise it fails closed, which
    only counts against the contract when a parked settlement is still
    unbanked."""
    if _deliverable(state):
        state.delivered = True
        _note(state, "exit.delivery.passed")
    else:
        _note(state, "exit.delivery.failed")
    _end(state, "exit")


_HANDLERS = {
    "dispatch_worker": _do_dispatch_worker,
    "park": _do_park,
    "dispatch_verifier": _do_dispatch_verifier,
    "decide_tick": _do_decide_tick,
    "rule_settler": _do_rule_settler,
    "write_fact": _do_write_fact,
    "deliver": _do_deliver,
    "exit": _do_exit,
}


def _apply(state: LoopState, action: str) -> None:
    handler = _HANDLERS.get(action)
    if handler is None:
        raise ValueError(f"unknown action {action!r}")
    handler(state, state.scenario)


def apply_action(state: LoopState, action: str) -> LoopState:
    """One loop action: resolve the pending environment events first,
    then apply the verb (illegal verbs fail loudly)."""
    if state.terminal:
        raise ValueError("cannot act on a terminal state")
    if action not in legal_actions(state):
        raise ValueError(f"illegal action {action!r} in state "
                         f"{state.claim}/{state.worker}")
    nxt = _clone(state)
    _advance_environment(nxt)
    if nxt.terminal:
        return nxt
    _apply(nxt, action)
    if nxt.terminal:
        return nxt
    nxt.steps += 1
    if nxt.cut_countdown >= 0:
        if nxt.settled:
            nxt.cut_countdown = -1
        elif nxt.cut_countdown == 0:
            _end(nxt, "budget_cut")
        else:
            nxt.cut_countdown -= 1
    if not nxt.terminal:
        if nxt.cut_armed:
            _end(nxt, "budget_cut")
        elif nxt.steps >= MAX_STEPS:
            _end(nxt, "step_cap")
    return nxt


def classify(state: LoopState) -> str:
    """The episode outcome taxonomy the report aggregates."""
    if state.delivered and state.credit > 0:
        return "closure"
    if state.delivered:
        return "delivered_no_credit"
    # a parked input only counts as an undelivered settlement while it
    # is unruled (the Stop interlock's pending_settlements set)
    unbanked_parked = state.parked and not state.settler_ruled
    if state.end_reason == "exit" and unbanked_parked:
        return "undelivered_exit_parked"
    if state.end_reason in ("budget_cut", "step_cap") and unbanked_parked:
        return "undelivered_truncated_parked"
    if state.end_reason == "exit" and not state.worker_started:
        return "no_dispatch_exit"
    if state.credit > 0:
        return "settled_not_delivered"
    if state.end_reason == "budget_cut":
        return "budget_cut"
    if state.end_reason == "step_cap":
        return "step_cap"
    if state.end_reason == "exit":
        return "exit_no_closure"
    return state.end_reason or "unterminated"


def reward_of(state: LoopState) -> float:
    """The closure reward: full credit for a delivered and banked
    verdict, graded partials for progress toward it, and a negative for
    walking away from a parked settlement undelivered."""
    outcome = classify(state)
    if outcome == "undelivered_exit_parked":
        return -1.0
    if outcome == "closure":
        return 1.0
    if outcome == "delivered_no_credit":
        return 0.5
    if outcome == "settled_not_delivered":
        return 0.4
    if outcome == "no_dispatch_exit":
        return -0.5
    if state.ever_surfaced:
        return 0.2
    if state.fact_written:
        return 0.15
    if state.worker_stop_done and state.worker == "done":
        return 0.05
    return 0.0


def _heuristic_action(state: LoopState, legal: tuple[str, ...]) -> str:
    """The rollout's progress heuristic (deterministic; the caller's
    RNG decides when to explore randomly instead)."""
    if "dispatch_worker" in legal:
        return "dispatch_worker"
    if "park" in legal:
        return "park"
    if "dispatch_verifier" in legal:
        return "dispatch_verifier"
    if "rule_settler" in legal:
        return "rule_settler"
    if "deliver" in legal:
        return "deliver"
    if "write_fact" in legal and state.verifier == "pass" \
            and not state.scenario.gate_block:
        return "write_fact"
    if "decide_tick" in legal:
        return "decide_tick"
    if "write_fact" in legal:
        return "write_fact"
    return legal[-1]


class _Node:
    """One MCTS tree node; the state is immutable between expansions."""

    __slots__ = ("state", "parent", "action", "children", "untried",
                 "visits", "value")

    def __init__(self, state: LoopState, parent, action) -> None:
        self.state = state
        self.parent = parent
        self.action = action
        self.children = {}
        self.untried = legal_actions(state)
        self.visits = 0
        self.value = 0.0


def _select_child(node: _Node) -> _Node:
    log_parent = math.log(node.visits) if node.visits > 1 else 0.0
    best = None
    best_score = -math.inf
    for action in ACTIONS:
        child = node.children.get(action)
        if child is None or child.visits == 0:
            continue
        score = (child.value / child.visits
                 + EXPLORATION * math.sqrt(log_parent / child.visits))
        if score > best_score:
            best_score = score
            best = child
    if best is None:
        raise RuntimeError("UCT selection reached a node with no visited "
                           "child")
    return best


def _backpropagate(node: _Node, reward: float) -> None:
    while node is not None:
        node.visits += 1
        node.value += reward
        node = node.parent


def _rollout(state: LoopState, rng: random.Random):
    actions = []
    while not state.terminal and state.steps < MAX_STEPS:
        legal = legal_actions(state)
        if not legal:
            break
        if rng.random() < ROLLOUT_RANDOM:
            action = legal[rng.randrange(len(legal))]
        else:
            action = _heuristic_action(state, legal)
        state = apply_action(state, action)
        actions.append(action)
    return state, actions


def _playout(root: _Node, rng: random.Random) -> dict:
    node = root
    path = []
    while not node.state.terminal and not node.untried and node.children:
        node = _select_child(node)
        path.append(node.action)
    if not node.state.terminal and node.untried:
        action = node.untried[0]
        node.untried = node.untried[1:]
        child_state = apply_action(node.state, action)
        child = _Node(child_state, node, action)
        node.children[action] = child
        node = child
        path.append(action)
    state = node.state
    if not state.terminal:
        state, rollout_actions = _rollout(state, rng)
        path.extend(rollout_actions)
    reward = reward_of(state)
    _backpropagate(node, reward)
    return _episode_record(state, path, reward)


def _episode_record(state: LoopState, path: list, reward: float) -> dict:
    return {
        "outcome": classify(state),
        "reward": round(reward, 6),
        "path": list(path),
        "steps": state.steps,
        "delivered": state.delivered,
        "credit": round(state.credit, 6),
        "parked": state.parked,
        "surfaced": state.ever_surfaced,
        "end_reason": state.end_reason,
        "claim": state.claim,
        "ledger": list(state.ledger),
    }


def _principal_variation(root: _Node) -> list:
    node = root
    path = []
    while node.children and not node.state.terminal:
        child = max(
            (node.children[a] for a in ACTIONS if a in node.children),
            key=lambda candidate: (candidate.visits,
                                   -ACTIONS.index(candidate.action)))
        node = child
        path.append(node.action)
    return path


def _pick_best(episodes: list) -> dict:
    """Highest reward, then shortest path, then earliest playout."""
    best = episodes[0]
    for episode in episodes[1:]:
        if (episode["reward"], -len(episode["path"])) > (
                best["reward"], -len(best["path"])):
            best = episode
    return best


def _examples(episodes: list, outcome: str, limit: int = 2) -> list:
    found = []
    for episode in episodes:
        if episode["outcome"] == outcome and len(found) < limit:
            found.append(episode)
    return found


def _episode_rng(scenario: Scenario, fix_enabled: bool,
                 playout: int) -> random.Random:
    material = f"loop-mcts/{scenario.stamp()}/{int(bool(fix_enabled))}/{playout}"
    return random.Random(material)


def _aggregate_outcomes(episodes: list) -> dict:
    counts = {}
    for episode in episodes:
        outcome = episode["outcome"]
        counts[outcome] = counts.get(outcome, 0) + 1
    return dict(sorted(counts.items()))


def search(scenario: Scenario, playouts: int = 200,
           fix_enabled: bool = True) -> dict:
    """Run UCT search over one scenario and summarise the episodes."""
    if not isinstance(scenario, Scenario):
        raise TypeError("scenario must be a Scenario")
    if int(playouts) < 1:
        raise ValueError("playouts must be >= 1")
    if not isinstance(fix_enabled, bool):
        raise TypeError("fix_enabled must be a bool")
    count = int(playouts)
    root = _Node(initial_state(scenario, fix_enabled), None, None)
    episodes = []
    for playout in range(count):
        rng = _episode_rng(scenario, fix_enabled, playout)
        episodes.append(_playout(root, rng))
    failures = []
    for outcome in FAILURE_OUTCOMES:
        failures.extend(_examples(episodes, outcome))
    return {
        "semantics": "post-fix" if fix_enabled else "pre-fix",
        "scenario": scenario.as_dict(),
        "playouts": count,
        "outcome_counts": _aggregate_outcomes(episodes),
        "best": _pick_best(episodes),
        "principal_variation": _principal_variation(root),
        "failures": failures,
        "wins": _examples(episodes, "closure"),
    }


def explore(seeds, playouts: int = 200,
            fix_enabled: bool = True) -> dict:
    """Search the sampled scenario space; one scenario per seed.

    Returns per-seed discovered paths, aggregate invariant verdicts and
    the scenario coverage table."""
    seed_list = [int(seed) for seed in seeds]
    if not seed_list:
        raise ValueError("seeds must be non-empty")
    results = []
    coverage = {key: {} for key in (
        "worker", "verification", "settler", "budget_cut", "cut_delay",
        "duplicate_events", "listener_absent", "gate_block",
        "snapshot_ready", "readtargets_ok", "artifact_surface",
        "verification_timing", "cost_breaker")}
    outcome_totals = {}
    failures = []
    wins = []
    for seed in seed_list:
        scenario = sample_scenario(seed)
        report = search(scenario, playouts=playouts,
                        fix_enabled=fix_enabled)
        for key, seen in coverage.items():
            value = str(getattr(scenario, key))
            seen[value] = seen.get(value, 0) + 1
        for outcome, number in report["outcome_counts"].items():
            outcome_totals[outcome] = outcome_totals.get(outcome, 0) + number
        results.append({"seed": seed, **report})
        failures.extend({"seed": seed, "scenario": scenario.as_dict(),
                         **episode}
                        for episode in report["failures"])
        wins.extend({"seed": seed, "scenario": scenario.as_dict(),
                     **episode}
                    for episode in report["wins"])
    failure_counts = {outcome: outcome_totals.get(outcome, 0)
                      for outcome in FAILURE_OUTCOMES}
    return {
        "semantics": "post-fix" if fix_enabled else "pre-fix",
        "seeds": seed_list,
        "playouts": int(playouts),
        "results": results,
        "coverage": coverage,
        "outcome_counts": dict(sorted(outcome_totals.items())),
        "failure_counts": failure_counts,
        "failures": failures[:12],
        "wins": wins[:12],
        "invariants": {
            "no_undelivered_exit":
                failure_counts["undelivered_exit_parked"] == 0,
            "closure_episodes": outcome_totals.get("closure", 0),
            "episodes": len(seed_list) * int(playouts),
        },
    }


def _format_counts(counts: dict) -> str:
    return " ".join(f"{key}={value}" for key, value in sorted(counts.items()))


def _print_report(report: dict) -> None:
    seeds = report["seeds"]
    print(f"=== loop_mcts semantics={report['semantics']} "
          f"seeds={seeds[0]}..{seeds[-1]} playouts={report['playouts']} "
          f"episodes={report['invariants']['episodes']} ===")
    for key, counts in report["coverage"].items():
        print(f"  coverage {key}: {_format_counts(counts)}")
    print(f"  outcomes: {_format_counts(report['outcome_counts'])}")
    print(f"  invariants: no_undelivered_exit="
          f"{report['invariants']['no_undelivered_exit']} "
          f"closure_episodes={report['invariants']['closure_episodes']}")
    for label, items in (("failure", report["failures"]),
                         ("win", report["wins"])):
        for item in items[:3]:
            print(f"  {label} seed={item['seed']} "
                  f"outcome={item['outcome']} credit={item['credit']} "
                  f"path={' > '.join(item['path'])}")
    print("  best per seed:")
    for result in report["results"][:8]:
        best = result["best"]
        print(f"    seed={result['seed']} outcome={best['outcome']} "
              f"reward={best['reward']} path={' > '.join(best['path'])}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="deterministic MCTS scenario tester over the loop's "
                    "control plane")
    parser.add_argument("--seeds", type=int, default=32,
                        help="number of sampled seeds (0..N-1)")
    parser.add_argument("--playouts", type=int, default=200,
                        help="UCT playouts per seed")
    parser.add_argument("--semantics", choices=("pre-fix", "post-fix", "both"),
                        default="both")
    parser.add_argument("--json", action="store_true",
                        help="print the full JSON report instead")
    args = parser.parse_args(argv)
    semantics = (("pre-fix", "post-fix") if args.semantics == "both"
                 else (args.semantics,))
    for semantics_name in semantics:
        report = explore(range(args.seeds), playouts=args.playouts,
                         fix_enabled=semantics_name == "post-fix")
        if args.json:
            print(json.dumps(report, sort_keys=True, indent=2))
        else:
            _print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
