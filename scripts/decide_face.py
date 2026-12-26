#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""decide_face.py — the live-session MDP-step face (``event_loop.py <ws>
decide``): ONE decision turn over the current state.

The face a real orchestrator session calls per turn; the printed action
line is the instruction the session (the HANDS) executes — this face
never dispatches (event handlers stay dispatch-incapable; dispatch exists
only as the chain's internal first step, executed by the session).

Order (the loop body's own ``_decision_step``, one step):

  1. the terminal judgment first (the loop's only stop condition:
     converged / exhausted / budget / refs-empty);
  2. ``event_loop.decide_chain`` — the relay FIRST (an open chain yields
     its continuation step; never a second decision), else a new chain
     decision recorded through the existing faces (the chain-decision
     row, the pending decision record, the decision-context slice; the
     claim is the DTS selection law's draw at the task-open anchor);
  3. the step-action policy (Thompson; ``--seed`` pins the chain
     decision's claim selection and the policy draw — same seed + same
     state = the same action line).

THE CHAIN PLAN (plan first, then the instruction): a new chain decision's
complete action sequence is authored BEFORE the run_chain line prints —
``runs/chain-plan/<decision-id>.yaml`` (schema ``chain-plan/1``):
``actions[]`` ({seq, action, description, expected_value, depends_on} —
dispatch, the chain's internal first step, then the relay's continue /
verify / settle steps), ``total_expected_value``, the anchor and the
pending-record (slice) references, and the ``value_model`` provenance
block (prior estimates from the anchor posterior, negative knowledge,
dependency readiness, evidence strength and budget headroom — refined at
execution, never treated as measured). The pending decision record gains
the additive ``chain_plan_file`` reference; the printed line names the
file; a relay step attaches its chain's existing plan file. The execution
face reads that file for plan-to-execute.

Exit codes (also on ``decide --help``):

    0   a chain plan was produced and its run_chain line printed (execute it)
    10  probe      11 reanchor      12 env_repair      13 wait
    14  a bare run_chain sample with no plan behind it (re-decide)
    20  the loop is terminal (stop)
    2   refusal (not an initialized workspace)

``--session`` is a label only: no subcommand carries lifecycle semantics
(the listener row belongs to the ONE resident loop process, never to a
decide turn).

The DECISION ADVISORY: a chain plan also prints one ``decision-advisory:``
line (schema ``decide-advisory/1``) naming every candidate's
priority-ratio (reference only), the sampler-selected claim id (the sole
authority: execute that id, never re-pick) and the sampler's reasoning.

CLI (invoked through event_loop.py — the argparse wiring lives here):

    python scripts/event_loop.py <ws> decide [--session S] [--seed N]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import yaml

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import event_loop  # noqa: E402 — the loop body this face drives

#: The point-in-time rc contract (also on ``decide --help``): 0 = a
#: chain plan was produced and its run_chain line printed (execute it);
#: 10-13 = the sampled policy arm (probe / reanchor / env_repair /
#: wait); 14 = a bare run_chain sample with no plan behind it (nothing
#: to execute — re-decide); 20 = the loop is terminal (stop); 2 = the
#: face refused (not an initialized workspace).
DECIDE_RC_CHAIN_PLAN = 0
DECIDE_RC_POLICY = {"wait": 13, "run_chain": 14}
DECIDE_RC_TERMINAL = 20
DECIDE_RC_REFUSED = 2

#: The chain-plan/1 doc — the complete chain, planned before execution:
#: ``runs/chain-plan/<decision-id>.yaml`` with the full action sequence
#: (per-action description + expected value + depends_on), the chain
#: total, and the anchor/slice references. The pending decision record
#: references the file; the execution face (run_chain / the orchestrator
#: session) executes it in order and records deviations against it.
CHAIN_PLAN_SCHEMA = "chain-plan/1"
CHAIN_PLAN_DIR_REL = Path("runs") / "chain-plan"

#: The complete chain's action sequence: dispatch is the chain's
#: internal first step; continue / verify / settle are the relay's
#: continuation steps (one chain = one rollout: segment work resumes
#: from the relay handoff, an independent verification pass, then the
#: settlement/closure pass).
CHAIN_PLAN_STEPS = ("dispatch", "continue", "verify", "settle")

#: the persisted step-action policy posterior (the decide face is a
#: one-shot CLI process; without the state file every turn rebuilt
#: Beta(1,1) and discarded the learned posterior).
POLICY_STATE_SCHEMA = "thompson-policy/1"
POLICY_STATE_REL = Path("runs") / "thompson-policy.json"

#: The decide face's dispatch step carries the v2 action tuple.
#: The emitter-side lockout: every lawful emitter declares all four
#: fields; the reader keeps v1 parseable for historical replay.
DISPATCH_ACTION_ENVELOPE = {
    "version": 2,
    "action_type": "dispatch",
    "context_recipe": "facts_snapshot",
    "verification_mode": "none",
    "control": "continue",
}
_STEP_DESCRIPTIONS = {
    "dispatch": "launch the kunglao-worker on claim {claim} with family "
                "{family} per the v2 action-tuple dispatch envelope "
                "(action_type=dispatch, context_recipe={context_recipe}, "
                "verification_mode={verification_mode}, control=continue — "
                "the chain's first step{skill_arm})",
    "continue": "resume worker segments from the relay handoff for claim "
                "{claim} until its work is complete",
    "verify": "independent verification of the facts claim {claim} "
              "produces (blind re-derivation / sign-off)",
    "settle": "the settlement pass books the round credit for claim "
              "{claim} and closes the chain",
}

_DECIDE_DESCRIPTION = (
    "ONE MDP step: the relay first (an open chain yields its continuation "
    "step), else a new chain decision (recorded through the decide_chain "
    "faces — the chain-decision row, the pending decision record and its "
    "complete chain-plan/1 file), else the step-action policy. The printed "
    "action line is the instruction the session executes; the loop never "
    "dispatches. A plan also prints one decision-advisory line (schema "
    "decide-advisory/1: all candidate priority-ratios as reference only, "
    "the sampler-selected id as the sole authority, the sampler reasoning). "
    "rc: 0 = chain plan, 10-13 = the sampled policy arm "
    "(probe/reanchor/env_repair/wait), 14 = a bare run_chain sample with "
    "no plan, 20 = terminal, 2 = refusal.")


#: the decision-advisory schema the decide face prints on a chain plan
DECIDE_ADVISORY_SCHEMA = "decide-advisory/1"
DECIDE_ADVISORY_AUTHORITY = (
    "sampler-selected id is the sole authority; candidate ratios are "
    "reference only — execute the selected id, never re-pick")


class DecisionAdvisory:
    """The decide face's advisory output shape (schema decide-advisory/1):
    every candidate's priority-ratio (reference only — a higher ratio
    never forces selection), the sampler-selected claim id (the single
    authority: execute that id, never re-pick) and the sampler's own
    reasoning. Until the learned sampler draw lands the reasoning is the
    mechanical placeholder."""

    PLACEHOLDER_REASONING = (
        "sampler placeholder: the selected claim is the sampled draw; "
        "candidate ratios are reference only and never override it")

    def __init__(self, plan: dict):
        self.plan = plan if isinstance(plan, dict) else {}

    def candidates(self) -> list[dict]:
        """Every candidate's drawn ratio, sorted by claim id (reference
        only: the selected claim is the authority, never this list)."""
        selected = str(self.plan.get("claim") or "")
        selection = self.plan.get("selection")
        if not isinstance(selection, dict):
            selection = ((self.plan.get("decision_context") or {})
                         .get("selection") or {})
        raw = selection.get("candidates") if isinstance(selection, dict) \
            else None
        if not isinstance(raw, dict):
            return []
        out: list[dict] = []
        for claim in sorted(str(c) for c in raw):
            item = raw.get(claim)
            item = item if isinstance(item, dict) else {}
            out.append({"claim": claim,
                        "ratio": round(float(item.get("ratio") or 0.0), 6),
                        "value": round(float(item.get("value") or 0.0), 6),
                        "cost": round(float(item.get("cost") or 0.0), 6),
                        "selected": claim == selected})
        return out

    def to_dict(self) -> dict:
        claim = str(self.plan.get("claim") or "")
        decision_id = str(self.plan.get("decision_id") or "")
        step = str(self.plan.get("step") or "dispatch")
        return {"schema": DECIDE_ADVISORY_SCHEMA,
                "candidates": self.candidates(),
                "selected": {"claim": claim, "decision_id": decision_id,
                             "step": step},
                "reasoning": self.PLACEHOLDER_REASONING,
                "authority": DECIDE_ADVISORY_AUTHORITY}

    def line(self) -> str:
        """The deterministic one-line advisory (same plan -> same bytes)."""
        return "decision-advisory: " + json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True)


def _chain_plan_values(slice_doc: dict, family: str) -> dict:
    """The plan's mechanical value estimates — a transparent prior, never
    a fitted score. Sources: the decision-context slice's anchor
    posterior cell (Beta mean under the Beta(1,1) cold prior),
    negative knowledge (settled attempts + refusals), dependency
    readiness, verified evidence strength and budget headroom. The
    execution face refines; the plan never claims a precision it does
    not have (every number names its source face)."""
    cell = (((slice_doc.get("posterior") or {}).get("anchor_cell")
             or {}).get(family) or {})
    success = float(cell.get("success") or 0.0)
    failure = float(cell.get("failure") or 0.0)
    posterior_mean = (success + 1.0) / (success + failure + 2.0)
    neg = slice_doc.get("negative_knowledge") or {}
    attempts = int((((neg.get("attempts") or {}).get(family) or {})
                    .get("count")) or 0)
    rejects = int(((neg.get("rejects") or {})).get("count") or 0)
    negative_factor = 1.0 / (1.0 + attempts + rejects)
    deps = slice_doc.get("dependencies") or {}
    deps_factor = 1.0 if deps.get("ready") else 0.25
    ev = slice_doc.get("evidence") or {}
    evidence_factor = min(
        1.0 + 0.1 * int(ev.get("verified_count") or 0), 1.5)
    budget = slice_doc.get("budget") or {}
    budget_factor = max(0.05, 1.0 - float(budget.get("fraction") or 0.0))
    return {
        "posterior_mean": round(posterior_mean, 4),
        "negative_factor": round(negative_factor, 4),
        "deps_factor": round(deps_factor, 4),
        "evidence_factor": round(evidence_factor, 4),
        "budget_factor": round(budget_factor, 4),
        "chain_probability":
            round(posterior_mean * negative_factor * deps_factor, 4),
    }


def _route_envelope(claim: str, route=None, skill_arm=None) -> dict:
    """The dispatch step's v2 envelope: the schema defaults overlaid
    with the sampled route tuple (K20) + its propensities and the
    planned skill arm (K21). ``DISPATCH_ACTION_ENVELOPE`` stays the
    cold-start default when no route was sampled."""
    route = route if isinstance(route, dict) else {}
    env = dict(DISPATCH_ACTION_ENVELOPE, claim=claim, tier=1)
    if route.get("context_recipe"):
        env["context_recipe"] = str(route["context_recipe"])
    if route.get("verification_mode"):
        env["verification_mode"] = str(route["verification_mode"])
    if route.get("agent"):
        env["agent"] = str(route["agent"])
    for key in ("context_recipe_propensity", "verification_propensity",
                "recipe_id", "recipe_propensity"):
        if route.get(key) is not None:
            env[key] = route[key]
    if isinstance(skill_arm, dict):
        arm = str(skill_arm.get("arm") or "")
        if arm and arm != "none":
            env["skill_arm"] = arm
    return env


def _plan_actions(claim: str, family: str, values: dict, *,
                  route=None, skill_arm=None) -> list[dict]:
    """The chain's complete action rows (seq / action / description /
    expected_value / depends_on — one linear dependency edge)."""
    p_chain = float(values["chain_probability"])
    step_values = {
        "dispatch": min(1.0, p_chain * values["evidence_factor"]),
        "continue": p_chain,
        "verify": min(1.0, values["posterior_mean"]
                      * values["deps_factor"]),
        "settle": p_chain,
    }
    env = _route_envelope(claim, route, skill_arm)
    arm = str((skill_arm or {}).get("arm") or "") \
        if isinstance(skill_arm, dict) else ""
    skill_note = f", skill_arm={arm}" if arm and arm != "none" else ""
    actions = []
    for seq, action in enumerate(CHAIN_PLAN_STEPS, start=1):
        row = {
            "seq": seq,
            "action": action,
            "description": _STEP_DESCRIPTIONS[action].format(
                claim=claim, family=family,
                context_recipe=env["context_recipe"],
                verification_mode=env["verification_mode"],
                skill_arm=skill_note),
            "expected_value": round(float(step_values[action]), 4),
            "depends_on": [] if seq == 1 else [seq - 1],
        }
        if action == "dispatch":
            # The machine-readable emitter face — the execution face
            # copies this tuple into the dispatch prompt; all four v2
            # action fields are declared here, never defaulted later.
            row["envelope"] = dict(env)
        actions.append(row)
    return actions


def chain_plan_doc(plan: dict, pending_rel: str, values: dict) -> dict:
    """The chain-plan/1 doc for one new-chain decision: the complete
    action sequence (seq / action / description / expected_value /
    depends_on), the chain total, and the anchor + slice references."""
    claim = str(plan.get("claim") or "")
    family = str(plan.get("family") or "")
    route = plan.get("route_arms")
    skill_arm = plan.get("skill_arm")
    doc = {
        "schema": CHAIN_PLAN_SCHEMA,
        "decision_id": str(plan.get("decision_id") or ""),
        "claim": claim,
        "family": family,
        "created_ts": event_loop._now(),
        "anchor": str(plan.get("signature") or ""),
        "pending_record": pending_rel,
        "decision_context_schema":
            (plan.get("decision_context") or {}).get("schema"),
        "actions": _plan_actions(claim, family, values, route=route,
                                 skill_arm=skill_arm),
        "total_expected_value": round(
            float(values["chain_probability"])
            * values["evidence_factor"] * values["budget_factor"], 4),
        "value_model": {
            "provenance": "prior estimate — anchor posterior x negative "
                          "knowledge x dependency readiness x evidence "
                          "strength x budget headroom; refine at execution, "
                          "never treat as measured",
            "sources": ["posterior.anchor_cell", "negative_knowledge",
                        "dependencies.ready", "evidence.verified_count",
                        "budget.fraction"],
            **values,
        },
    }
    if isinstance(route, dict) and route:
        doc["route_arms"] = route
    if isinstance(skill_arm, dict) and skill_arm:
        doc["skill_arm"] = skill_arm
    return doc


def _pending_record_path(ws, decision_id: str) -> Path | None:
    """The pending decision record carrying ``decision_id`` (found by
    identity, never by re-deriving the store's path sanitizer); None =
    no record landed."""
    base = Path(ws) / "runs" / ".chain-decisions"
    for path in sorted(base.glob("pending-*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and \
                str(doc.get("decision_id") or "") == decision_id:
            return path
    return None


def author_chain_plan(ws, plan: dict) -> Path | None:
    """Author the decision's chain-plan/1 file (the plan-to-execute
    source the execution face reads after the run_chain line names it).
    The decision's pending record must already be on disk (decide_chain
    persists it before the run_chain step executes — the plan file
    references it). Returns the path; None = refused or write failure
    (the caller stays loud — a decision must not execute with a silent
    plan gap)."""
    ws = Path(ws)
    dec = str(plan.get("decision_id") or "")
    claim = str(plan.get("claim") or "")
    family = str(plan.get("family") or "")
    context = plan.get("decision_context")
    if not dec or not claim or not family or not isinstance(context, dict):
        import kunglao_log
        kunglao_log.warn(
            "event_loop.chain_plan",
            f"{dec or claim or '?'}: refused — decision_id/claim/family "
            "and the decision-context slice are required")
        return None
    pending_path = _pending_record_path(ws, dec)
    if pending_path is None:
        import kunglao_log
        kunglao_log.warn(
            "event_loop.chain_plan",
            f"{dec}: refused — no pending decision record on disk")
        return None
    doc = chain_plan_doc(plan, pending_path.relative_to(ws).as_posix(),
                         _chain_plan_values(context, family))
    path = ws / CHAIN_PLAN_DIR_REL / f"{dec}.yaml"
    try:
        from _common import atomic_write_text
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            path, yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
        return path
    except (ImportError, OSError, ValueError, TypeError,
            yaml.YAMLError) as exc:  # receipt + loud, never silent
        import kunglao_log
        kunglao_log.warn("event_loop.chain_plan",
                         f"{dec}: write failed "
                         f"({type(exc).__name__}: {exc})")
        return None


def _stamp_pending_plan_file(ws, decision_id: str, plan_rel: str) -> None:
    """The decision row → plan reference (additive column): the pending
    decision record names its chain-plan file so the execution face
    reads the plan from the same record it reads the decision from.
    Legacy readers are untouched; a failed stamp is ONE loud stderr
    line, never silent."""
    path = _pending_record_path(ws, decision_id)
    if path is None:
        print(f"[event_loop] chain plan stamp FAILED — no pending record "
              f"for decision {decision_id}", file=sys.stderr)
        return
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["chain_plan_file"] = plan_rel
        from _common import atomic_write_text
        atomic_write_text(path, json.dumps(doc, ensure_ascii=False,
                                           sort_keys=True))
    except (ImportError, OSError, ValueError, TypeError) as exc:
        # loud stderr, never silent
        print(f"[event_loop] chain plan stamp FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def _decide_run_chain_executor(ws, action: str, state) -> None:
    """The decide face's run_chain executor: a new chain decision's plan
    is authored as its chain-plan/1 file BEFORE the action line prints
    (plan first, then the instruction), the pending record references
    it, and the line names it — the execution face's plan-to-execute
    source. A relay step attaches its chain's existing plan file (when
    the open chain was opened from a recorded decision) so continuation
    turns read the same plan. Printing/carry stays the loop's default
    executor (no duplicate surface)."""
    plan = getattr(state, "chain_plan", None)
    if isinstance(plan, dict) and plan:
        dec = str(plan.get("decision_id") or "")
        plan_rel = ""
        if dec and not plan.get("step"):
            path = author_chain_plan(ws, plan)
            if path is not None:
                plan_rel = path.relative_to(Path(ws)).as_posix()
                _stamp_pending_plan_file(ws, dec, plan_rel)
        elif dec:
            existing = Path(ws) / CHAIN_PLAN_DIR_REL / f"{dec}.yaml"
            if existing.is_file():
                plan_rel = existing.relative_to(Path(ws)).as_posix()
        if plan_rel:
            state.chain_plan = {**plan, "chain_plan_file": plan_rel}
    event_loop.default_executor(ws, action, state)


def _terminal_deliver(ws, trigger: str, *, require_full: bool = False) -> None:
    """The decide face's terminal delivery call.

    The delivery judgment and its loud failure line live in the one
    shared ``event_loop.terminal_deliver`` phase (the loop-side exit
    face); this wrapper keeps the decide face's call site named."""
    event_loop.terminal_deliver(ws, trigger, require_full=require_full)


def _load_policy(ws: Path,
                 seed: int | None) -> tuple[event_loop.ThompsonPolicy, list[str]]:
    """The persisted step-action posterior + seen-event keys (insertion
    order), or a fresh policy. Fail-open: an absent/corrupt state file
    reads as the fresh Beta(1,1) prior."""
    policy = event_loop.ThompsonPolicy(seed=seed)
    seen: list[str] = []
    try:
        doc = json.loads((ws / POLICY_STATE_REL).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return policy, seen
    if not isinstance(doc, dict) \
            or doc.get("schema") != POLICY_STATE_SCHEMA:
        return policy, seen
    for field, target in (("alpha", policy.alpha), ("beta", policy.beta)):
        values = doc.get(field)
        if not isinstance(values, dict):
            continue
        for arm in event_loop.ACTION_SPACE:
            value = values.get(arm)
            if isinstance(value, (int, float)) and not isinstance(
                    value, bool) and value > 0.0:
                target[arm] = float(value)
    observations = doc.get("observations")
    if isinstance(observations, int) and not isinstance(
            observations, bool) and observations >= 0:
        policy.observations = observations
    raw_seen = doc.get("seen_events")
    if isinstance(raw_seen, list):
        seen = list(dict.fromkeys(
            str(k) for k in raw_seen if isinstance(k, str)))
    return policy, seen


def _save_policy(ws: Path, policy: event_loop.ThompsonPolicy,
                 seen: list[str]) -> None:
    """Persist the policy posterior after sampling. Fail-open loud: a
    failed write prints one stderr line, never blocks the decision."""
    doc = {
        "schema": POLICY_STATE_SCHEMA,
        "alpha": {arm: float(policy.alpha.get(arm, 1.0))
                  for arm in event_loop.ACTION_SPACE},
        "beta": {arm: float(policy.beta.get(arm, 1.0))
                 for arm in event_loop.ACTION_SPACE},
        "observations": int(policy.observations),
        "seen_events": list(seen),
    }
    try:
        from _common import atomic_write_text
        path = ws / POLICY_STATE_REL
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps(doc, ensure_ascii=False,
                                           sort_keys=True))
    except (ImportError, OSError, ValueError, TypeError) as exc:
        # loud, never silent
        print(f"[event_loop] policy state save FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def _event_key(event: dict) -> str:
    payload = json.dumps([event.get("ts"), event.get("kind"),
                          event.get("detail")], sort_keys=True,
                         ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def loop_policy(ws: Path, seed: int | None) -> event_loop.ThompsonPolicy:
    """The resident loop's policy face (#1236 F): the SAME persisted
    posterior the decide face maintains (``runs/thompson-policy.json``)
    — cross-run learning for the loop path too. Fail-open: an
    absent/corrupt state file reads as the fresh Beta(1,1) prior. The
    decide face's ``seen_events`` dedup bookkeeping rides the policy
    untouched — the loop never consumes pending decide rows. Concurrency
    note: the save is atomic-rename but lock-free — deployment keeps the
    resident loop and the decide CLI mutually exclusive (one session);
    concurrent writers are last-writer-wins."""
    policy, seen = _load_policy(ws, seed)
    policy._decide_seen = seen
    return policy


def observe_and_persist(ws: Path, policy: event_loop.ThompsonPolicy,
                        obs: tuple[str, float]) -> None:
    """Observe one settlement credit and persist the posterior — the
    loop's ``_mdp_step`` face (#1236 F), sync-only (A15). Fail-open
    loud: the saver never blocks the decision."""
    policy.observe(*obs)
    _save_policy(ws, policy, getattr(policy, "_decide_seen", []))


def _observe_pending_policy(ws: Path, state, policy,
                            seen: list[str]) -> list[str]:
    """Apply the pending loop events' credit observations to the policy
    through the same observation face the loop's MDP step consumes —
    READ-ONLY on the event registry (control events stay pending for the
    loop listener; an event already applied is skipped via ``seen``).
    Returns the insertion-ordered seen keys scoped to events still in
    the pending log (no pending key is ever dropped; consumed/absent
    keys leave the set)."""
    try:
        events = event_loop.iter_pending(ws)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        # loud, never silent
        print(f"[event_loop] pending-event read FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return list(seen)
    seen_list = list(seen)
    seen_set = set(seen_list)
    pending: list[str] = []
    for event in events:
        key = _event_key(event)
        pending.append(key)
        if key in seen_set:
            continue
        seen_set.add(key)
        seen_list.append(key)
        obs = state.update(event)
        if obs is not None:
            policy.observe(*obs)
    pending_set = set(pending)
    return [k for k in seen_list if k in pending_set]


def decide_once(ws: Path | str, *, seed: int | None = None,
                agent: str | None = None) -> int:
    """One MDP step over the current state — the ``decide`` subcommand's
    body. Mirrors ``_decision_step``'s order: the terminal judgment
    first (the loop's only stop condition), then ``decide_chain`` (the
    relay first — an open chain yields its continuation step, never a
    second decision; else a new chain decision recorded through the
    existing faces), then the step-action policy. Returns the face's
    exit code (``DECIDE_RC_*``). The session executes the printed
    line; this face never dispatches."""
    ws = Path(ws).resolve()
    state = event_loop.LoopState(ws)
    r = event_loop.refs(ws)
    state.dispatchable = int(r["claims"])
    state.workers_active = int(r["workers"])
    # The per-turn face is a decision turn too — record it on the same
    # wake-contract instrument as the loop body (ONE row per turn, a
    # >5-minute gap with dispatchable work = loud alarm). The instrument
    # schedules nothing; this face stays a pure one-shot step.
    try:
        import wake_contract as _wc1197
        _wc1197.record_turn(ws, source="decide",
                            dispatchable=state.dispatchable)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry never gates the step
        print(f"[event_loop] wake instrument FAILED "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    policy, seen = _load_policy(ws, seed)
    seen = _observe_pending_policy(ws, state, policy, seen)
    if event_loop.terminal("wait", state):
        _save_policy(ws, policy, seen)
        reason = "terminal" if not state.refs_empty() else "refs-empty"
        _terminal_deliver(ws, f"decide:{reason}",
                          require_full=(reason == "refs-empty"))
        print(f"[event_loop] decide: loop exit ({reason}) — no action "
              "of this loop's space applies")
        return DECIDE_RC_TERMINAL
    executors = event_loop._resolve_action_executors(event_loop.ACTIONS)
    executors["run_chain"] = _decide_run_chain_executor
    if event_loop.decide_chain(ws, state, executors, seed=seed,
                               agent=agent):
        _save_policy(ws, policy, seen)
        return DECIDE_RC_CHAIN_PLAN
    action = policy.sample(state.snapshot())
    _save_policy(ws, policy, seen)
    import kunglao_log
    kunglao_log.emit(ws, actor="event_loop", action="policy_action",
                     detail=f"policy arm: {action}")
    event_loop.execute(ws, action, state, executors)
    return DECIDE_RC_POLICY.get(action, DECIDE_RC_POLICY["run_chain"])


def run_cli(ws: Path, session: str | None, seed: int | None) -> int:
    """The decide turn's CLI body: the workspace refusal (a missing/
    uninitialized workspace is loud, never a terminal loop), then the
    one-step decision. ``session`` is a label only — no subcommand
    carries lifecycle semantics: the listener row belongs to the ONE
    resident loop process, never to a decide turn."""
    if not ws.is_dir() or not (ws / "claim-register.yaml").is_file():
        print(f"event_loop: decide REFUSED — {ws} is not an initialized "
              "workspace (no claim-register.yaml)", file=sys.stderr)
        return DECIDE_RC_REFUSED
    return decide_once(ws, seed=seed)


def cli(workspace: str, argv: list[str]) -> int:
    """The decide subcommand's argv face (event_loop.main delegates here
    before its shared parser): parse the decide flags, then run the one-
    step turn. ``--help`` prints the rc contract."""
    ap = argparse.ArgumentParser(prog="event_loop.py workspace decide",
                                 description=_DECIDE_DESCRIPTION)
    ap.add_argument("--session", default=None,
                    help="a label for this turn only — no listener row "
                         "lifecycle (the resident loop owns the listener)")
    ap.add_argument("--seed", type=int, default=None,
                    help="pin the policy draw — same seed + same state = "
                         "the same action line")
    args = ap.parse_args(argv)
    return run_cli(Path(workspace).resolve(), args.session, args.seed)
