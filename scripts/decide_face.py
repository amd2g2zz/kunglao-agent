#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""decide_face.py — the live-session MDP-step face (``event_loop.py <ws>
decide``): ONE decision turn over the current state.

The face a real orchestrator session calls per turn; the loop (resident or
this one-shot turn) is the dispatcher — the role envelopes and the printed
action line come from the same action executors (the session is the
operator surface). Event handlers stay dispatch-incapable; dispatch exists
only as a policy-step action.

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
complete typed action sequence is authored BEFORE the run_chain line
prints — ``runs/chain-plan/<decision-id>.yaml`` (schema
``chain-plan/1``): ``actions[]`` ({seq, action, action_level, cost,
depends_on, method_combo, param_class}; the dispatch step carries the
single-track envelope), the anchor and pending-record (slice)
references, and a ``value_model`` provenance block carrying the
reference-ranking ORDER only (candidate ids, never numeric posterior /
expected values — the agent-facing plan states facts, not internal
quantities). The pending decision record gains the additive
``chain_plan_file`` reference; the printed line names the file; a relay
step attaches its chain's existing plan file. The execution face reads
that file for plan-to-execute.

Exit codes (also on ``decide --help``):

    0   a chain plan was produced and its run_chain line printed (execute it)
    10  probe      11 reanchor      12 env_repair      13 wait
    14  a bare run_chain sample with no plan behind it (re-decide)
    15  the verify action (red-team dispatch)
    16  the settle action (settler dispatch)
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
import contextlib
import hashlib
import json
import os
import sys
import time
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
#: to execute — re-decide); 15 = the verify action (red-team dispatch);
#: 16 = the settle action (settler dispatch); 20 = the loop is terminal
#: (stop); 2 = the face refused (not an initialized workspace).
DECIDE_RC_CHAIN_PLAN = 0
DECIDE_RC_POLICY = {"wait": 13, "run_chain": 14, "verify": 15,
                    "settle": 16}
DECIDE_RC_TERMINAL = 20
DECIDE_RC_REFUSED = 2

#: The chain-plan/1 doc — the complete chain, planned before execution:
#: ``runs/chain-plan/<decision-id>.yaml`` with the typed actionType step
#: sequence (per-step method combo + expected value + depends_on; the
#: dispatch step carries the single-track envelope), the chain total and
#: the anchor/slice references. The pending decision record references
#: the file; the execution face (run_chain / the orchestrator session)
#: executes it in order and records deviations against it.
CHAIN_PLAN_SCHEMA = "chain-plan/1"
CHAIN_PLAN_DIR_REL = Path("runs") / "chain-plan"

#: the persisted step-action policy posterior (the decide face is a
#: one-shot CLI process; without the state file every turn rebuilt
#: Beta(1,1) and discarded the learned posterior).
POLICY_STATE_SCHEMA = "thompson-policy/1"
POLICY_STATE_REL = Path("runs") / "thompson-policy.json"
#: the cross-process advisory lock the decide face and the resident loop
#: share around the policy state file (a lock-free read-modify-write
#: would clobber one writer's observations).
POLICY_LOCK_REL = Path("runs") / ".thompson-policy.lock"
POLICY_LOCK_TIMEOUT_S = 10.0

_DECIDE_DESCRIPTION = (
    "ONE MDP step: the terminal judgment first, then the relay step (the "
    "open chain's continuation, verify or settle action), else a new chain "
    "decision (recorded through the decide_chain faces — the chain-decision "
    "row, the pending decision record and its complete chain-plan/1 file), "
    "else the step-action policy. A plan also prints one decision-advisory "
    "line (schema decide-advisory/1: all candidate priority-ratios as "
    "reference only, the sampler-selected id as the sole authority, the "
    "sampler reasoning). Policy arms are the loop's action space "
    "(run_chain / verify / settle / wait); the loop dispatches the role "
    "envelope. rc: 0 = chain plan, 13 = wait, 14 = bare run_chain sample, "
    "15 = verify action, 16 = settle action, 20 = terminal, 2 = refusal.")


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
    reasoning (the sampler explains the draw: the sampled id is the
    authority and the candidate ratios are reference only)."""

    PLACEHOLDER_REASONING = (
        "sampler placeholder: the selected claim is the sampled draw; "
        "candidate ratios are reference only and never override it")

    def __init__(self, plan: dict):
        self.plan = plan if isinstance(plan, dict) else {}

    def _selection(self) -> dict:
        selection = self.plan.get("selection")
        if not isinstance(selection, dict):
            selection = ((self.plan.get("decision_context") or {})
                         .get("selection") or {})
        return selection if isinstance(selection, dict) else {}

    def candidates(self) -> list[dict]:
        """Every candidate's drawn ratio + the deterministic reference
        ratio, sorted by claim id (reference only: the selected claim is
        the authority, never this list)."""
        selected = str(self.plan.get("claim") or "")
        raw = self._selection().get("candidates")
        if not isinstance(raw, dict):
            return []
        out: list[dict] = []
        for claim in sorted(str(c) for c in raw):
            item = raw.get(claim)
            item = item if isinstance(item, dict) else {}
            row = {"claim": claim,
                   "ratio": round(float(item.get("ratio") or 0.0), 6),
                   "value": round(float(item.get("value") or 0.0), 6),
                   "cost": round(float(item.get("cost") or 0.0), 6),
                   "selected": claim == selected}
            if item.get("reference_ratio") is not None:
                row["reference_ratio"] = round(
                    float(item["reference_ratio"]), 6)
            if item.get("sampled") is not None:
                row["sampled"] = bool(item["sampled"])
            out.append(row)
        return out

    def reasoning(self) -> str:
        text = self._selection().get("reasoning")
        return str(text) if text else self.PLACEHOLDER_REASONING

    def to_dict(self) -> dict:
        claim = str(self.plan.get("claim") or "")
        decision_id = str(self.plan.get("decision_id") or "")
        step = str(self.plan.get("step") or "dispatch")
        return {"schema": DECIDE_ADVISORY_SCHEMA,
                "candidates": self.candidates(),
                "selected": {"claim": claim, "decision_id": decision_id,
                             "step": step},
                "reasoning": self.reasoning(),
                "authority": DECIDE_ADVISORY_AUTHORITY}

    def line(self) -> str:
        """The deterministic one-line advisory (same plan -> same bytes)."""
        return "decision-advisory: " + json.dumps(
            self.to_dict(), ensure_ascii=False, sort_keys=True)


def chain_plan_doc(ws, plan: dict, pending_rel: str) -> dict:
    """The chain-plan/1 doc for one new-chain decision: typed actionType
    steps from the action_space vocabulary (per-step method combos, the
    single-track dispatch envelope embedding the dispatch context), the
    anchor + slice references and the reference-ranking ORDER only (no
    numeric posterior/expected values enter the public plan)."""
    from rlvr import chain_compiler
    return chain_compiler.ChainCompiler(ws).compile(plan, pending_rel)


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
    doc = chain_plan_doc(ws, plan,
                         pending_path.relative_to(ws).as_posix())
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
    event_loop.advisory_executor(ws, action, state)


def _terminal_deliver(ws, trigger: str, *, require_full: bool = False) -> None:
    """The decide face's terminal delivery call.

    The delivery judgment and its loud failure line live in the one
    shared ``event_loop.terminal_deliver`` phase (the loop-side exit
    face); this wrapper keeps the decide face's call site named."""
    event_loop.terminal_deliver(ws, trigger, require_full=require_full)


class PolicyStateFile:
    """The persisted thompson-policy posterior file with a cross-process
    advisory lock. The decide CLI and the resident loop share this state
    file; a lock-free read-modify-write would clobber one writer's
    observations, so every read-modify-write turn holds the lock (POSIX
    flock; non-POSIX platforms keep the atomic-write fallback)."""

    def __init__(self, ws: Path, *, timeout: float | None = None):
        self.ws = Path(ws)
        self.path = self.ws / POLICY_STATE_REL
        self.lock_path = self.ws / POLICY_LOCK_REL
        self.timeout = (POLICY_LOCK_TIMEOUT_S if timeout is None
                        else float(timeout))

    # -- the lock ---------------------------------------------------------

    def try_lock(self, timeout: float | None = None) -> int | None:
        """Acquire the advisory lock; the locked fd, or None on timeout."""
        limit = self.timeout if timeout is None else float(timeout)
        deadline = time.monotonic() + limit
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            while True:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_RDWR, 0o644)
                try:
                    import fcntl  # noqa: PLC0415 — POSIX advisory lock
                except ImportError:
                    return fd  # non-POSIX: lock-free, atomic write fallback
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return fd
                except OSError:
                    os.close(fd)
                    if time.monotonic() >= deadline:
                        return None
                    time.sleep(0.01)
        except OSError as exc:  # loud, never a silent lock-free write
            print(f"[decide_face] policy lock open FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
            return None

    @staticmethod
    def release(fd: int) -> None:
        try:
            import fcntl  # noqa: PLC0415 — POSIX advisory lock
        except ImportError:
            fcntl = None
        if fcntl is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError as exc:
                print(f"[decide_face] policy lock release FAILED "
                      f"({type(exc).__name__}: {exc})", file=sys.stderr)
        try:
            os.close(fd)
        except OSError as exc:
            print(f"[decide_face] policy lock close FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    @contextlib.contextmanager
    def locked(self, timeout: float | None = None):
        """Hold the advisory lock for one read-modify-write turn. Yields
        True when the lock was acquired, False when the wait expired (the
        caller proceeds lock-free with the atomic-write fallback, loud)."""
        fd = self.try_lock(timeout=timeout)
        if fd is None:
            print("[decide_face] thompson-policy lock timed out — "
                  "proceeding lock-free", file=sys.stderr)
            yield False
            return
        try:
            yield True
        finally:
            self.release(fd)

    # -- the persisted state ----------------------------------------------

    def load(self, seed: int | None
             ) -> tuple[event_loop.ThompsonPolicy, list[str]]:
        """The persisted step-action posterior + seen-event keys
        (insertion order), or a fresh policy. Fail-open: an absent/corrupt
        state file reads as the fresh Beta(1,1) prior."""
        policy = event_loop.ThompsonPolicy(seed=seed)
        seen: list[str] = []
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return policy, seen
        if not isinstance(doc, dict) \
                or doc.get("schema") != POLICY_STATE_SCHEMA:
            return policy, seen
        for field, target in (("alpha", policy.alpha),
                              ("beta", policy.beta)):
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

    def save(self, policy: event_loop.ThompsonPolicy,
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
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(self.path, json.dumps(doc, ensure_ascii=False,
                                                    sort_keys=True))
        except (ImportError, OSError, ValueError, TypeError) as exc:
            # loud, never silent
            print(f"[event_loop] policy state save FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    def merge_observe(self, policy: event_loop.ThompsonPolicy,
                      obs: tuple[str, float]) -> None:
        """Apply one settlement observation under the lock: the on-disk
        state is re-read first so a concurrent writer's rows are merged,
        never clobbered; the caller's in-memory policy is synced to the
        merged posterior. Fail-open loud."""
        with self.locked() as acquired:
            if not acquired:
                policy.observe(*obs)
                self.save(policy, getattr(policy, "_decide_seen", []))
                return
            fresh, seen = self.load(None)
            fresh.observe(*obs)
            fresh._decide_seen = list(seen)
            self.save(fresh, seen)
            _sync_policy(policy, fresh)


def _sync_policy(target: event_loop.ThompsonPolicy,
                 source: event_loop.ThompsonPolicy) -> None:
    """Copy the merged posterior onto the loop's in-memory policy."""
    target.alpha = dict(source.alpha)
    target.beta = dict(source.beta)
    target.observations = int(source.observations)
    target._decide_seen = list(getattr(source, "_decide_seen", []))


def _load_policy(ws: Path,
                 seed: int | None) -> tuple[event_loop.ThompsonPolicy, list[str]]:
    """The persisted step-action posterior + seen-event keys (delegates
    to PolicyStateFile; the lock-taking callers wrap their whole turn)."""
    return PolicyStateFile(Path(ws)).load(seed)


def _save_policy(ws: Path, policy: event_loop.ThompsonPolicy,
                 seen: list[str]) -> None:
    """Persist the policy posterior (delegates to PolicyStateFile)."""
    PolicyStateFile(Path(ws)).save(policy, seen)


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
    untouched — the loop never consumes pending decide rows. The read is
    taken under the shared policy-state lock (the decide CLI holds the
    same lock around its read-modify-write turn; observations persist
    through the merge_observe face, never a clobber)."""
    store = PolicyStateFile(Path(ws))
    with store.locked():
        policy, seen = store.load(seed)
    policy._decide_seen = seen
    return policy


def observe_and_persist(ws: Path, policy: event_loop.ThompsonPolicy,
                        obs: tuple[str, float]) -> None:
    """Observe one settlement credit and persist the posterior — the
    loop's ``_mdp_step`` face (#1236 F), sync-only (A15). The observation
    is applied under the shared policy-state lock against the on-disk
    state (concurrent decide turns merge, never clobber). Fail-open
    loud: the saver never blocks the decision."""
    PolicyStateFile(Path(ws)).merge_observe(policy, obs)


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
    store = PolicyStateFile(ws)
    with store.locked():
        policy, seen = store.load(seed)
        seen = _observe_pending_policy(ws, state, policy, seen)
        terminal_now = event_loop.terminal("wait", state)
        store.save(policy, seen)
    if terminal_now:
        reason = "terminal" if not state.refs_empty() else "refs-empty"
        _terminal_deliver(ws, f"decide:{reason}",
                          require_full=(reason == "refs-empty"))
        print(f"[event_loop] decide: loop exit ({reason}) — no action "
              "of this loop's space applies")
        return DECIDE_RC_TERMINAL
    executors = {arm: event_loop.advisory_executor
                 for arm in event_loop.ACTION_SPACE}
    executors["run_chain"] = _decide_run_chain_executor
    # the decide face is the operator surface — its executors print and
    # record, never dispatch (the resident loop is the dispatcher)
    # the relay step is the loop action source: verify / settle ride their
    # own action executors (continue keeps the run_chain chain-plan path)
    relay, relay_action = event_loop._relay_step_plan(ws)
    if relay is not None and relay_action is not None \
            and relay_action != "run_chain":
        event_loop._run_relay_action(ws, state, relay, relay_action,
                                     executors)
        return DECIDE_RC_POLICY.get(relay_action,
                                    DECIDE_RC_POLICY["run_chain"])
    if event_loop.decide_chain(ws, state, executors, seed=seed,
                               agent=agent):
        return DECIDE_RC_CHAIN_PLAN
    action = policy.sample(state.snapshot())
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
