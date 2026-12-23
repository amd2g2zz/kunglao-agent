#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/rollout_chain.py — the rollout chain registry.

One subagent session = one rollout chain (the owner's directive), and
the chain id is the display and drill-down key everywhere: minted at
the dispatch ALLOW tail, a step line appended at SubagentStop, the
terminal back-filled at the settle pass. The chain is the episode
grain AGGREGATED from step rows — a first-class per-rollout entity the
episode pool (a memory store) was never meant to be.

N0 index doctrine: a chain row carries NO step content and NO
settlement content — only references. The step line names the
step-record/2 row's step_id; the terminal names the settled
``round_credit/<claim>`` row and its band. The chain ledger is an
INDEX over durable rows; every reader joins through it.

Ledger: the ``chains`` consolidated family (``runs/rollout-chains.jsonl``)
under the single consolidated-ledger substrate. ONE stamp
``rollout-chain/1``; the row KIND rides ``status``:

    open     the mint row {chain_id, ts, claim, family, action,
             params_effective, dispatch_id, agent, plan?}
    step     the step line {chain_id, step_id} — a JOIN of the
             step-record/2 row the SubagentStop face wrote
    terminal solved | failed | censored | abandoned — the back-fill row
             {credit_ref?, credit_units?, credit_band?, learned_ref?}

Append-only: close is a NEW row, never an edit; the ``chains()`` read
view folds the three kinds into one chain view per id.

Identity rules:
  - the id is ``rl-<n>``, n monotonic off the open-row count (never a
    wall clock). Single-writer posture (the dispatch/stop/settle faces
    are sequential per workspace, CI single-tenant): the mint reads the
    count and appends through the consolidated face whose own flock
    keeps each line atomic. ``family_lock`` is deliberately NOT taken —
    it must never wrap ``append`` (flock is per open file description;
    a second exclusive flock inside the held one self-deadlocks, the
    exact bug this docstring records);
  - ONE chain per dispatch: a second open for the same dispatch_id is
    refused and returns the existing id (idempotent mint);
  - a step line requires an OPEN chain, a fresh step_id, and nothing
    else (reference by id, never content);
  - ONE terminal: a second close is refused; a close joins the
    settled credit by the chain's claim (the settle ledger's
    round_credit rows key on the claim id).

Posture: fail-open telemetry — every face tolerates a dirty/absent
ledger and refuses garbage input with ONE canonical warn, never a
raise into the dispatch/stop/settle callers.
"""
from __future__ import annotations

import json
import re

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation
from pathlib import Path

from rlvr import consolidated_ledger as _cl
from rlvr import learning_seal as _seal  # #799: the row seal

SCHEMA = "rollout-chain/1"
FAMILY = "chains"

STATUS_OPEN = "open"
STATUS_STEP = "step"

#: the terminal vocabulary (the settle pass back-fills three of the
#: four; ``abandoned`` is closeable through the explicit face by the
#: orphan-sweep class of callers)
TERMINAL_STATUSES = ("solved", "failed", "censored", "abandoned")

#: the claim-status words the settle pass maps to a chain terminal
_SUCCESS_CLAIM_STATUSES = frozenset({"PROVEN", "VERIFIED"})
_FAILED_CLAIM_STATUSES = frozenset({"NEGATIVE", "REFUTED", "DEAD"})
_ROUTE_CENSORED = "censored"
_ROUTE_PENDING = "pending_no_mass"

_TS_FALLBACK = "1970-01-01T00:00:00Z"


def _now_z() -> str:
    from _common import utc_now_z  # noqa: PLC0415 — lazy (host face)
    return utc_now_z()


def _clean(value, field: str) -> str | None:
    """A non-empty stripped string, else None (the refusal marker)."""
    if not isinstance(value, str):
        return None
    out = value.strip()
    return out or None


def _rows(ws) -> list[dict]:
    """Every TRUSTED chain row, oldest first (file order). The ledger is
    agent-writable, so only #799-sealed rows are chains at all: an
    unsealed or tampered row is not evidence (armed: dropped; unarmed:
    the store's own notice face owns the posture). Dirty/absent -> []."""
    return _seal.trusted_rows(_cl.read(ws, FAMILY),
                              op="rlvr.rollout_chain")


def _open_rows(ws) -> list[dict]:
    """The mint rows whose chain has no terminal row yet (the append-only
    ledger keeps the mint row forever; 'open' means not yet closed)."""
    closed = {str(r.get("chain_id") or "") for r in _rows(ws)
              if r.get("status") in TERMINAL_STATUSES}
    return [r for r in _rows(ws)
            if r.get("status") == STATUS_OPEN
            and str(r.get("chain_id") or "") not in closed]


# ------------------------------------------------ the pending decision store
#: The decision's only hand-off to execution (chain-decision-execution-
#: binding D1): ONE record per claim at runs/.chain-decisions/
#: pending-<claim>.json, written atomically by the decision BEFORE the
#: dispatch step runs. A newer write replaces the older record (newest
#: wins) and carries its id as ``supersedes``.
PENDING_SCHEMA = "chain-decision-pending/1"
PENDING_DIR_REL = "runs/.chain-decisions"

#: claim statuses a pending decision can still execute against — the
#: same open set the loop's chain decision binds.
_PENDING_OPEN_STATUSES = frozenset({"OPEN", "IN_PROGRESS"})


def _pending_path(ws, claim: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(claim).strip()) or "claim"
    return Path(ws) / PENDING_DIR_REL / f"pending-{safe}.json"


def _write_record(path: Path, record: dict) -> bool:
    """Atomic record write (same-directory tmp + rename). Fail-open: a
    failed write is one canonical warn, never a raise."""
    from _common import atomic_write_text  # noqa: PLC0415 — lazy (host face)
    try:
        atomic_write_text(path, json.dumps(record, ensure_ascii=False,
                                           sort_keys=True), unique=True)
        return True
    except (ImportError, OSError, ValueError, TypeError) as exc:
        warn("rlvr.rollout_chain.pending", f"{type(exc).__name__}: {exc}")
        return False


def read_pending(ws, claim) -> dict | None:
    """The newest pending decision record for the claim (one record per
    claim; a newer write replaced any older one). Absent, unreadable or
    foreign-schema docs return None."""
    c_claim = _clean(claim, "claim")
    if not c_claim:
        return None
    try:
        doc = json.loads(_pending_path(ws, c_claim).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != PENDING_SCHEMA:
        return None
    if str(doc.get("claim") or "") != c_claim:
        return None
    return doc


def _pending_record(*, decision_id, claim, family,
                    signature, created_ts, decision_context,
                    prompt_binding=None, route_arms=None,
                    skill_arm=None, state_fp=None) -> dict:
    """The pending record row. The decision-context slice rides the
    record whole — never a summary; absent/empty/non-dict keeps the
    legacy record byte-identical (the additive-column discipline: the
    record's legacy readers stay untouched). ``prompt_binding`` (the
    signal -> prompt fields the NEXT dispatch reads) rides additively
    when the decision authored one; ``route_arms`` (the sampled K20
    route tuple) and ``skill_arm`` (the sampled K21 skill operation)
    ride the same additive posture. ``state_fp`` is the live state
    signature the decision was minted at (the idempotence key)."""
    record = {"schema": PENDING_SCHEMA, "decision_id": decision_id,
              "claim": claim, "family": family,

              "signature": str(signature) if signature else None,
              "created_ts": created_ts or _now_z(),
              "consumed_by": None}
    if isinstance(decision_context, dict) and decision_context:
        record["decision_context"] = decision_context
    if isinstance(prompt_binding, dict) and prompt_binding:
        record["prompt_binding"] = prompt_binding
    if isinstance(route_arms, dict) and route_arms:
        record["route_arms"] = route_arms
    if isinstance(skill_arm, dict) and skill_arm:
        record["skill_arm"] = skill_arm
    if isinstance(state_fp, str) and state_fp:
        record["state_fp"] = state_fp
    return record


def write_pending(ws, *, decision_id, claim, family,
                  signature=None, created_ts=None,
                  decision_context=None, prompt_binding=None,
                  route_arms=None, skill_arm=None, state_fp=None) -> dict:
    """Persist the decision's pending record (newest wins) BEFORE the
    dispatch step. Returns ``{"written", "reason", "superseded",
    "decision_id", "path"}``; the replaced record's id rides
    ``superseded`` (the supersession mark). ``decision_context`` — the
    decision-context slice (decision-context-slice/1, D3: the decision
    and the worker read ONE state): the bounded slice rides the record
    so the dispatch the record binds carries what the decision read
    (absent/empty = the byte-identical legacy record). ``prompt_binding``
    rides the same additive posture."""
    try:
        c_dec = _clean(decision_id, "decision_id")
        c_claim = _clean(claim, "claim")
        c_family = _clean(family, "family")
        if not c_dec or not c_claim or not c_family:
            warn("rlvr.rollout_chain.write_pending",
                 "refused: decision_id/claim/family must be non-empty "
                 f"strings (got decision_id={decision_id!r}, "
                 f"claim={claim!r}, family={family!r})")
            return {"written": False, "reason": "invalid-input",
                    "superseded": None, "decision_id": None}
        older = read_pending(ws, c_claim)
        superseded = (str(older.get("decision_id") or "") or None
                      if older and older.get("decision_id") != c_dec else None)
        record = _pending_record(
            decision_id=c_dec, claim=c_claim, family=c_family,
            signature=signature,
            created_ts=created_ts, decision_context=decision_context,
            prompt_binding=prompt_binding, route_arms=route_arms,
            skill_arm=skill_arm, state_fp=state_fp)
        if superseded:
            record["supersedes"] = superseded
        path = _pending_path(ws, c_claim)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not _write_record(path, record):
            return {"written": False, "reason": "write-failed",
                    "superseded": superseded, "decision_id": c_dec}
        return {"written": True, "reason": None, "superseded": superseded,
                "decision_id": c_dec, "path": str(path)}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.write_pending", f"{type(exc).__name__}: {exc}")
        return {"written": False, "reason": f"error:{type(exc).__name__}",
                "superseded": None, "decision_id": None}


def _claim_dispatchable(ws, claim: str) -> bool:
    """Whether the claim is still in the decision's open set (the same
    OPEN/IN_PROGRESS set the loop binds). A missing/unreadable register
    is not evidence of expiry (fail-open: the dispatch gates own register
    integrity); a claim absent from a readable register has left the set."""
    try:
        data = yaml.safe_load((Path(ws) / "claim-register.yaml")
                              .read_text(encoding="utf-8")) or []
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rlvr.rollout_chain.dispatchable", f"{type(exc).__name__}: {exc}")
        return True
    rows = data if isinstance(data, list) else data.get("claims") or []
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return (str(row.get("status") or "OPEN").upper()
                    in _PENDING_OPEN_STATUSES)
    return False


def _terminal_for_dispatch(ws, dispatch_id: str) -> bool:
    """Whether the chain minted for the dispatch id reached a terminal."""
    try:
        rows = _rows(ws)
        cid = next((str(r.get("chain_id") or "") for r in rows
                    if r.get("status") == STATUS_OPEN
                    and str(r.get("dispatch_id") or "") == dispatch_id), None)
        if not cid:
            return False
        return any(r.get("status") in TERMINAL_STATUSES
                   and str(r.get("chain_id") or "") == cid for r in rows)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.terminal", f"{type(exc).__name__}: {exc}")
        return False


def mark_pending_stale(ws, claim, reason) -> bool:
    """Mark the record stale in place (one atomic rewrite; idempotent)."""
    rec = read_pending(ws, claim)
    if rec is None:
        return False
    if rec.get("stale"):
        return True
    rec["stale"] = True
    rec["stale_reason"] = str(reason or "stale")
    rec["stale_ts"] = _now_z()
    ok = _write_record(_pending_path(ws, str(rec.get("claim") or claim)), rec)
    if ok:
        warn("rlvr.rollout_chain.pending",
             f"{rec.get('claim')}: expired ({rec['stale_reason']})")
    return ok


def pending_decision(ws, claim) -> dict | None:
    """The LIVE pending decision for a claim: the newest record that is
    not stale, not consumed, and whose claim is still dispatchable. An
    expired record is marked stale in place and returns None (the
    dispatch falls through to the legacy declared/sampled path)."""
    rec = read_pending(ws, claim)
    if rec is None or rec.get("stale"):
        return None
    reason = None
    if rec.get("consumed_by"):
        reason = ("chain-terminal"
                  if _terminal_for_dispatch(ws, str(rec["consumed_by"]))
                  else "consumed")
    elif not _claim_dispatchable(ws, str(rec.get("claim") or claim)):
        reason = "claim-not-dispatchable"
    if reason:
        mark_pending_stale(ws, claim, reason)
        return None
    return rec


def mark_pending_consumed(ws, claim, dispatch_id) -> bool:
    """One-shot consumption: stamp ``consumed_by`` on the live record.
    Refuses an absent, stale or already-consumed record (a second
    dispatch of the same claim never reuses the decision)."""
    c_did = _clean(dispatch_id, "dispatch_id")
    if not c_did:
        return False
    rec = pending_decision(ws, claim)
    if rec is None:
        return False
    rec["consumed_by"] = c_did
    rec["consumed_ts"] = _now_z()
    return _write_record(_pending_path(ws, str(rec.get("claim") or claim)), rec)


# ------------------------------------------------------------ the mint

def _relay_open_face(ws, chain_id, claim, family, decision_id) -> None:
    """chain-decision-execution-binding 7.1: opening a chain opens its
    relay — the continuation
    record at ``runs/rollouts/<chain id>.json`` (schema
    ``rollout-relay/1``) holding the chain's segment handoffs. Fail-open:
    the relay's own faces never raise; this cage converts even an
    import/cycle failure into ONE canonical warn — never a broken
    mint."""
    try:
        from rlvr import rollout_relay  # noqa: PLC0415 — lazy (sibling)
        rollout_relay.open_relay(ws, chain_id, claim=claim,
                                 family=family, decision_id=decision_id)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.relay_open",
             f"{chain_id}: {type(exc).__name__}: {exc}")


def open(ws, claim, method_family, action, params,
         dispatch_id, agent, plan=None, ts=None,
         decision_id=None) -> dict:
    """Mint one chain at the dispatch ALLOW tail: a fresh ``rl-<n>``
    id off the open-row count, one ``open`` row into the chains family.

    Idempotent per dispatch: an existing open row for the same
    ``dispatch_id`` refuses the mint and returns that row's id
    (``reason: "duplicate-dispatch"``). Garbage input refuses with
    ``reason`` naming the field. Fail-open: never raises into the
    dispatch caller.

    ``decision_id`` — the pending chain decision this dispatch consumed
    (the gate view's binding key): stamped on the open row so the chain
    names its decision and Stop can attribute completion to it. A chain
    opened without a decision carries no decision id."""
    try:
        c_claim = _clean(claim, "claim")
        c_family = _clean(method_family, "method_family")
        c_action = _clean(action, "action") or "dispatch"
        c_did = _clean(dispatch_id, "dispatch_id")
        c_agent = _clean(agent, "agent") or ""
        if not c_claim or not c_family or not c_did:
            warn("rlvr.rollout_chain.open",
                 f"refused: claim/method_family/dispatch_id must be "
                 f"non-empty strings (got claim={claim!r}, "
                 f"family={method_family!r}, dispatch_id={dispatch_id!r})")
            return {"appended": False, "chain_id": None,
                    "reason": "invalid-input"}
        params_effective = params if isinstance(params, dict) else {}
        for row in _open_rows(ws):
            if str(row.get("dispatch_id") or "") == c_did:
                return {"appended": False,
                        "chain_id": str(row.get("chain_id") or ""),
                        "reason": "duplicate-dispatch"}
        minted = sum(1 for r in _rows(ws)
                     if r.get("status") == STATUS_OPEN)
        chain_id = f"rl-{minted + 1}"
        c_dec = _clean(decision_id, "decision_id")
        row: dict = {"schema": SCHEMA, "chain_id": chain_id,
                     "ts": ts or _now_z(), "claim": c_claim,
                     "family": c_family, "action": c_action,
                     "params_effective": params_effective,
                     "dispatch_id": c_did, "agent": c_agent,
                     "status": STATUS_OPEN}
        if c_dec:
            row["decision_id"] = c_dec
        if plan is not None:
            row["plan"] = plan
        if _cl.append(ws, FAMILY, _seal.sign_row(row)):
            # chain-decision-execution-binding 7.1: opening a chain
            # opens its relay (the
            # continuation record keyed by the chain id). Fail-open
            # inside — never a broken mint.
            _relay_open_face(ws, chain_id, claim=c_claim,
                             family=c_family, decision_id=c_dec)
            return {"appended": True, "chain_id": chain_id,
                    "reason": None}
        return {"appended": False, "chain_id": None,
                "reason": "append-refused"}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.open", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "chain_id": None,
                "reason": f"error:{type(exc).__name__}"}


# ----------------------------------------------------------- the step line

def append_step(ws, chain_id, step) -> bool:
    """Append the chain's step line — a reference (``step_id``) to the
    step-record/2 row the SubagentStop face already wrote. Refuses an
    unknown or already-closed chain, a repeated step_id, and a missing
    step id. Fail-open: never raises into the stop caller."""
    try:
        cid = _clean(chain_id, "chain_id")
        step_map = step if isinstance(step, dict) else {}
        sid = _clean(step_map.get("step_id"), "step_id")
        if not cid or not sid:
            warn("rlvr.rollout_chain.append_step",
                 f"refused: chain_id and step_id must be non-empty "
                 f"(got chain_id={chain_id!r}, "
                 f"step_id={step_map.get('step_id')!r})")
            return False
        head = next((r for r in _open_rows(ws)
                     if r.get("chain_id") == cid), None)
        if head is None:
            warn("rlvr.rollout_chain.append_step",
                 f"{cid}: no open chain — step line refused")
            return False
        taken = {str(r.get("step_id") or "") for r in _rows(ws)
                 if r.get("chain_id") == cid
                 and r.get("status") == STATUS_STEP}
        if sid in taken:
            warn("rlvr.rollout_chain.append_step",
                 f"{cid}: step {sid!r} already joined — refused")
            return False
        line = {"schema": SCHEMA, "chain_id": cid,
                "ts": _now_z(), "status": STATUS_STEP,
                "step_id": sid,
                "ordinal": sum(1 for r in _rows(ws)
                               if r.get("chain_id") == cid
                               and r.get("status") == STATUS_STEP) + 1}
        return _cl.append(ws, FAMILY, _seal.sign_row(line))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.append_step",
             f"{type(exc).__name__}: {exc}")
        return False


# ------------------------------------------------------------- the close

def close(ws, chain_id, terminal, *, learned_ref=None, ts=None) -> bool:
    """Back-fill the chain's terminal state. ``terminal`` is one of
    {solved, failed, censored, abandoned}. When the claim's settled
    ``round_credit`` row exists, its decomposition rides as REFERENCES
    (credit_ref / credit_units / credit_band) — never the credited /
    demoted content. ``learned_ref`` is the learned pointer (cast card
    id / posterior move — a reference, not a copy). One terminal per
    chain: a second close is refused. Fail-open."""
    try:
        cid = _clean(chain_id, "chain_id")
        status = _clean(terminal, "terminal")
        if not cid or status not in TERMINAL_STATUSES:
            warn("rlvr.rollout_chain.close",
                 f"refused: chain_id required and terminal must be one "
                 f"of {TERMINAL_STATUSES} (got chain_id={chain_id!r}, "
                 f"terminal={terminal!r})")
            return False
        head = next((r for r in _open_rows(ws)
                     if r.get("chain_id") == cid), None)
        if head is None:
            warn("rlvr.rollout_chain.close",
                 f"{cid}: no open chain — close refused")
            return False
        row: dict = {"schema": SCHEMA, "chain_id": cid,
                     "ts": ts or _now_z(), "status": status,
                     "claim": str(head.get("claim") or "")}
        settled = _settled_credit(ws, row["claim"])
        if settled is not None:
            row.update(settled)
        learned = _clean(learned_ref, "learned_ref")
        if learned:
            row["learned_ref"] = learned
        ok = _cl.append(ws, FAMILY, _seal.sign_row(row))
        if ok:
            try:  # the planner response face consumes this event
                import event_loop
                event_loop._emit_quiet(ws, "chain.terminal",
                                       {"chain": cid, "terminal": status,
                                        "claim": row.get("claim") or ""},
                                       log_actor="event_loop",
                                       log_action="info")
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError, RuntimeError) as exc:  # telemetry, loud
                warn("rlvr.rollout_chain.chain_terminal_emit",
                     f"{type(exc).__name__}: {exc}")
        return ok
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.close", f"{type(exc).__name__}: {exc}")
        return False


def _settled_credit(ws, claim: str) -> dict | None:
    """The settled decomposition's REFERENCES for one claim, from the
    settle ledger's ``round_credit/<claim>`` row; None = not settled yet
    (the honest gap). Reference fields only — the credited/demoted
    content stays in the settlement row."""
    if not claim:
        return None
    try:
        from rlvr import ledger as rl  # noqa: PLC0415 — lazy (cycle)
        fold = rl.fold(ws, f"round_credit/{claim}")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # a read never breaks a close
        warn("rlvr.rollout_chain.close",
             f"settlement read failed for {claim!r}: "
             f"{type(exc).__name__}: {exc}")
        return None
    settlement = (fold or {}).get("settlement") or {}
    if not isinstance(settlement, dict) or fold is None:
        return None
    out: dict = {"credit_ref": f"round_credit/{claim}"}
    if isinstance(settlement.get("credit_units"), (int, float)):
        out["credit_units"] = float(settlement["credit_units"])
    band = settlement.get("band")
    if isinstance(band, str) and band.strip():
        out["credit_band"] = band.strip()
    return out


# ------------------------------------------------------------ the read view

def chains(ws, status=None) -> list[dict]:
    """The folded chain view — the read face the display contracts
    consume. One dict per chain, ledger order: the open row's identity
    fields, ``steps`` (the joined step ids in append order), and the
    terminal back-fill as ``terminal`` (None while open). ``status``
    filters: None = every chain, ``open`` = the open ones, a terminal
    word = that terminal. Absent/dirty ledger -> []. Never raises."""
    try:
        opens: dict[str, dict] = {}
        order: list[str] = []
        steps: dict[str, list[str]] = {}
        terminals: dict[str, dict] = {}
        for row in _rows(ws):
            cid = str(row.get("chain_id") or "")
            if not cid:
                continue
            kind = row.get("status")
            if kind == STATUS_OPEN and cid not in opens:
                opens[cid] = dict(row)
                order.append(cid)
            elif kind == STATUS_STEP and cid in opens:
                sid = str(row.get("step_id") or "")
                if sid:
                    steps.setdefault(cid, []).append(sid)
            elif kind in TERMINAL_STATUSES and cid in opens \
                    and cid not in terminals:
                terminals[cid] = dict(row)
        out: list[dict] = []
        for cid in order:
            head = opens[cid]
            terminal = terminals.get(cid)
            view = {k: head[k] for k in
                    ("chain_id", "ts", "claim", "family", "action",
                     "params_effective", "dispatch_id", "agent",
                     "decision_id")
                    if k in head}
            if "plan" in head:
                view["plan"] = head["plan"]
            view["status"] = terminal.get("status", STATUS_OPEN) \
                if isinstance(terminal, dict) else STATUS_OPEN
            view["steps"] = steps.get(cid, [])
            if isinstance(terminal, dict):
                view["terminal"] = {k: terminal[k] for k in
                                    ("ts", "credit_ref", "credit_units",
                                     "credit_band", "learned_ref")
                                    if k in terminal}
            else:
                view["terminal"] = None
            wanted = status if status is None else str(status)
            if wanted is None or view["status"] == wanted:
                out.append(view)
        return out
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rollout_chain.chains", f"{type(exc).__name__}: {exc}")
        return []


# ------------------------------------------------- the production wires

def chain_for_dispatch(ws, dispatch_id) -> str | None:
    """The open chain minted for one dispatch id (None = none)."""
    did = _clean(dispatch_id, "dispatch_id")
    if not did:
        return None
    return next((str(r.get("chain_id") or "") for r in _open_rows(ws)
                 if str(r.get("dispatch_id") or "") == did), None) or None


def stop_face(ws, *, claim, step_id, dispatch_hint=None) -> bool:
    """The SubagentStop wire: append the step line for the chain the
    stopping session belongs to. The dispatch hint (resolved from the
    launch stash BEFORE the settle consumes it) picks the chain; without
    it, the claim's UNIQUE open chain does. No chain -> silent False
    (pre-wire workspaces and non-worker stops must not warn-spam); a
    claim with open chains whose chain still could not be picked warns
    once. Fail-open: never raises into the stop path."""
    try:
        sid = _clean(step_id, "step_id")
        target = _clean(claim, "claim")
        if not sid or not target:
            return False
        chain_id = chain_for_dispatch(ws, dispatch_hint) \
            if _clean(dispatch_hint, "dispatch_hint") else None
        if chain_id is None:
            candidates = [str(r.get("chain_id") or "")
                          for r in _open_rows(ws)
                          if str(r.get("claim") or "") == target]
            if len(candidates) == 1:
                chain_id = candidates[0]
            elif candidates:
                warn("rlvr.rollout_chain.stop_face",
                     f"{target}: {len(candidates)} open chains and no "
                     f"dispatch hint — the step line is not joined")
                return False
        if chain_id is None:
            return False
        return append_step(ws, chain_id, {"step_id": sid})
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # never the stop path
        warn("rlvr.rollout_chain.stop_face", f"{type(exc).__name__}: {exc}")
        return False


def terminal_for(status, route) -> str | None:
    """The chain terminal for one claim's settle facts: the censoring
    route outranks the status word (a censored settlement is never a
    solved chain); a pending (unverified rule-out) route and an unknown
    status keep the chain open. Pure."""
    st = str(status or "").strip().upper()
    if str(route or "") == _ROUTE_CENSORED:
        return "censored"
    if str(route or "") == _ROUTE_PENDING:
        return None
    if st in _SUCCESS_CLAIM_STATUSES:
        return "solved"
    if st in _FAILED_CLAIM_STATUSES:
        return "failed"
    return None


def _worker_in_flight(ws, claim: str) -> bool:
    """A live worker whose status file names this claim (the dispatch is
    still running, so its chain must not close before the stop step)."""
    import _hooks_path
    lib = _hooks_path.load_hooks_lib()
    for s in lib.iter_worker_states(ws):
        status = s.get("status")
        if status in lib.TERMINAL_WORKER_STATUSES \
                or status == lib.WAITING_WORKER_STATUS:
            continue
        if claim and claim in str(getattr(s.get("file"), "name", "")):
            return True
    return False


def close_face(ws, claim, status, route, *, learned_ref=None) -> bool:
    """The settle wire: close every open chain of one terminal claim
    with its derived terminal (shared fate — every dispatch chain of the
    claim closes). A pending route or an underivable terminal leaves the
    chains open. Fail-open: never raises into the settle pass."""
    try:
        terminal = terminal_for(status, route)
        if terminal is None:
            return False
        target = _clean(claim, "claim")
        if not target:
            return False
        claim_active = _worker_in_flight(ws, target)
        ok = True
        acted = False
        for view in chains(Path(ws), status="open"):
            if str(view.get("claim") or "") != target:
                continue
            acted = True
            if not (view.get("steps") or []) and claim_active:
                # the dispatched worker is still in flight: the chain
                # closes on a later pass, after the SubagentStop step
                # joins (closing now would lose the step line forever)
                continue
            if not close(ws, view.get("chain_id"), terminal,
                         learned_ref=learned_ref):
                ok = False
        return ok if acted else False
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # never the settle pass
        warn("rlvr.rollout_chain.close_face", f"{type(exc).__name__}: {exc}")
        return False


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
