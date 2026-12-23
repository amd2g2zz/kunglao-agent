#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/step_settle.py — the mechanical step settlement grain.

Step := one subagent completion. The SubagentStop face aggregates the
session's step-record/1 tool-call rows into ONE completion-grain
step-record/2 row (claim_ref mapped from the dispatch-launch stash),
consumes the launch stash (the settle -> update -> decide barrier lifts
exactly when the settle ran), and prices a branch_budget.wall_s overrun
into attributed-waste. The dispatch counter read feeds the branch act
budget.

The judgment legs (evidence window, crystallize, belief) stay on the
unblinded direct-call face behind ``blind=False``; the production stop
passes ``blind=True``. The signed micro credit (the signed sigmoid
evidence score, gated on the chain's reward envelope and the evidence's
verification gate/reproduction factors) banks on BOTH faces — the
blind face still parks the blind input doc for the settler and skips
the producer-narrative judgment legs; the transition close stays
retired with the frozen trajectory-credit layer.

Posture: fail-open telemetry everywhere — no face here may change a
dispatch or stop verdict on error (ONE warn, never a raise into the hook
path). Hash-only ledger boundary inherited from step_ledger.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from _common import utc_now_z
from kunglao_log import warn
from liveness_policy import STEP_SETTLE_TTL_MINUTES

from rlvr import consolidated_ledger as _cl
from rlvr import launch_stash as _ls
from rlvr import step_ledger as _sl

WASTE_SCHEMA = "attributed-waste/1"

_WASTE_KEYS = frozenset({
    "schema", "ts", "claim_ref", "step_id", "kind",
    "budget_s", "actual_s", "waste_s"})

_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


# ------------------------------------------------------------ step identity

def step_id_for(session_id: str, ordinal: int,
                agent_id: str | None = None) -> str:
    """The step_id rule: deterministic in (session, ordinal[, agent]) —
    no clock, no rng; a replay rebuilds the same ids."""
    return _sl.sha_of([str(session_id or ""), str(int(ordinal)),
                       str(agent_id or "")])[:16]


def aggregate_session_steps(ws, session_id: str,
                            agent_id: str | None = None) -> dict:
    """One completion-grain aggregate over the session's step-record/1
    rows (file order). An agent-scoped aggregate counts only that
    agent's rows; the parent bucket excludes every agent-tagged row."""
    rows = [r for r in _sl.read_steps(ws)
            if str(r.get("session_id") or "") == str(session_id)]
    if agent_id:
        rows = [r for r in rows
                if str(r.get("agent_id") or "") == str(agent_id)]
    else:
        rows = [r for r in rows if not r.get("agent_id")]
    stamps = [str(r.get("ts") or "") for r in rows if r.get("ts")]
    durations = [float(r["duration_ms"]) for r in rows
                 if isinstance(r.get("duration_ms"), (int, float))]
    return {
        "session_id": str(session_id or ""),
        "tool_calls": len(rows),
        "call_ids": [str(r.get("call_id") or "") for r in rows],
        "first_ts": min(stamps) if stamps else "",
        "last_ts": max(stamps) if stamps else "",
        "duration_ms": round(sum(durations), 3) if durations else None,
    }


# ------------------------------------------------- the dispatch-launch face

def _pending_entry(path: Path, doc: dict, claim: str,
                   action_type: str) -> dict:
    ts = str(doc.get("ts") or "")
    budget = doc.get("branch_budget")
    return {"claim": claim, "action_type": action_type, "ts": ts,
            "attempt_id": str(doc.get("attempt_id") or ""),
            "agent_id": str(doc.get("agent_id") or ""),
            "session_id": str(doc.get("session_id") or ""),
            "dispatch_id": str(doc.get("dispatch_id") or ""),
            "branch_budget": budget if isinstance(budget, dict) else {},
            "path": str(path)}


def pending_steps(ws) -> list[dict]:
    """ALL unsettled dispatch-launch stashes, oldest first. Foreign
    envelopes (status-bearing or foreign-schema) and unparseable docs
    are skipped; unsafe path components are skipped at this read
    boundary too. Parallel workers each hold a live stash; the
    round-closure stop face resolves its own launch across the whole
    set rather than always the oldest."""
    try:
        runs = Path(ws) / "runs"
        if not runs.is_dir():
            return []
        out: list[dict] = []
        for path in sorted(runs.glob("dispatch-launch-*.json")):
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(doc, dict):
                continue
            if "status" in doc or ("schema" in doc
                                   and doc.get("schema")
                                   != _ls.LAUNCH_SCHEMA):
                continue
            claim = str(doc.get("claim") or "").strip()
            if not claim:
                ident = _ls.stash_identity(path)
                if ident is None:
                    continue
                claim = ident[0]
            action_type = str(doc.get("action_type") or "dispatch")
            if not (_ls.safe_stash_token(claim)
                    and _ls.safe_stash_token(action_type)):
                continue
            out.append(_pending_entry(path, doc, claim, action_type))
        out.sort(key=lambda e: (e["ts"] == "", e["ts"], e["path"]))
        return out
    except OSError as exc:
        warn("rlvr.step_settle.pending_steps", f"{type(exc).__name__}: {exc}")
        return []


def pending_step(ws) -> dict | None:
    """The OLDEST unsettled dispatch-launch stash — the sync barrier's
    subject and the settle face's claim mapping. Foreign envelopes
    (status-bearing or foreign-schema) and unparseable docs are skipped;
    unsafe path components are skipped at this read boundary too."""
    steps = pending_steps(ws)
    return steps[0] if steps else None


def _age_minutes(ts: str, now_dt: datetime) -> float | None:
    try:
        launched = datetime.strptime(str(ts), _TS_FMT).replace(
            tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None
    return max(0.0, (now_dt - launched).total_seconds() / 60.0)


def _wall_s(ts: str, now_dt: datetime) -> float:
    try:
        launched = datetime.strptime(str(ts), _TS_FMT).replace(
            tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return 0.0
    return max(0.0, (now_dt - launched).total_seconds())


def _budget_float(budget: dict | None, key: str) -> float | None:
    v = (budget or {}).get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if float(v) > 0 else None


# -------------------------------------------------------------- the barrier

def barrier_verdict(ws, now: datetime | None = None) -> tuple[bool, str]:
    """The settle -> update -> decide sync barrier: False while a prior
    step is unsettled. A pending step older than
    STEP_SETTLE_TTL_MINUTES admits with ONE warn (a crashed stop must
    never deadlock the loop); any read error also admits."""
    try:
        pending = pending_step(ws)
        if pending is None:
            return True, ""
        now_dt = now or datetime.now(timezone.utc)
        age = _age_minutes(pending["ts"], now_dt)
        if age is not None and age > STEP_SETTLE_TTL_MINUTES:
            warn("rlvr.step_settle.barrier_verdict",
                 f"stale pending step for {pending['claim']!r} "
                 f"({int(age)}min > TTL {STEP_SETTLE_TTL_MINUTES}min) — "
                 f"admitting the dispatch (fail-open: the SubagentStop "
                 f"never settled it)")
            return True, (f"stale pending step {pending['claim']} "
                          f"({int(age)}min) admitted fail-open")
        return False, (
            f"prior step unsettled (claim {pending['claim']}, pending "
            f"since {pending['ts'] or 'unknown'}) — settle->update->"
            f"decide: no dispatch before the current step settles")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open, never the verdict
        warn("rlvr.step_settle.barrier_verdict",
             f"{type(exc).__name__}: {exc}")
        return True, ""


# ------------------------------------------------------------ the settlement

def record_attributed_waste(ws, *, claim_ref: str, step_id: str,
                            kind: str, budget_s: float, actual_s: float,
                            ts: str | None = None) -> dict | None:
    """One attributed-waste/1 row: spend beyond the branch act budget,
    attributed to the claim and the step. Fail-open: None + ONE warn."""
    row = {
        "schema": WASTE_SCHEMA,
        "ts": ts or utc_now_z(),
        "claim_ref": str(claim_ref or ""),
        "step_id": str(step_id or ""),
        "kind": str(kind or ""),
        "budget_s": round(float(budget_s), 3),
        "actual_s": round(float(actual_s), 3),
        "waste_s": round(float(actual_s) - float(budget_s), 3),
    }
    assert set(row) <= _WASTE_KEYS
    try:
        return row if _cl.append(ws, "settlement", row) else None
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open telemetry
        warn("rlvr.step_settle.record_attributed_waste",
             f"{type(exc).__name__}: {exc}")
        return None


def _record_grain(ws, session_id: str, pending: dict, agg: dict,
                  now_dt: datetime,
                  agent_id: str | None) -> tuple[dict | None, str]:
    prior = _sl.read_step_grains(ws, session_id, agent_id=agent_id) \
        if agent_id \
        else [g for g in _sl.read_step_grains(ws, session_id)
              if not g.get("agent_id")]
    ordinal = len(prior)
    since_ts = (str(prior[-1].get("ts") or "") if prior
                else str(pending["ts"] or ""))
    row = _sl.build_step_grain_row(
        session_id=session_id,
        claim_ref=pending["claim"],
        step_id=step_id_for(session_id, ordinal, agent_id=agent_id),
        call_ids=agg["call_ids"],
        first_ts=agg["first_ts"],
        last_ts=agg["last_ts"],
        duration_ms=agg["duration_ms"],
        ts=now_dt.strftime(_TS_FMT),
        agent_id=agent_id)
    if _sl.record_step_grain(ws, row) is None:
        return None, since_ts
    return row, since_ts


def _consume_stash(pending: dict) -> None:
    try:
        Path(pending["path"]).unlink(missing_ok=True)
    except OSError as exc:
        warn("rlvr.step_settle.settle_step.stash",
             f"{type(exc).__name__}: {exc} — stash consume failed")


def _waste_for_overrun(ws, pending: dict, step_row: dict,
                       actual_s: float) -> dict | None:
    budget_s = _budget_float(pending.get("branch_budget"), "wall_s")
    if budget_s is None or actual_s <= budget_s:
        return None
    return record_attributed_waste(
        ws, claim_ref=pending["claim"], step_id=step_row["step_id"],
        kind="wall_s_overrun", budget_s=budget_s, actual_s=actual_s)


def _evidence_window(ws, pending: dict, since_ts: str,
                     now_dt: datetime) -> list:
    try:
        from rlvr import step_credit as _sc  # noqa: PLC0415
        return _sc.evidence_in_window(
            ws, claim=str(pending["claim"]),
            since_ts=since_ts, until=now_dt)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # window face, never the settle
        warn("rlvr.step_settle.settle_step.credit",
             f"{type(exc).__name__}: {exc}")
        return []


def _crystallize(ws, pending: dict, step_row: dict, outcome: str,
                 credit) -> dict | None:
    try:
        from rlvr import crystallize as _cz  # noqa: PLC0415
        return _cz.crystallize_settlement(
            ws, claim=str(pending["claim"]),
            step_id=step_row["step_id"], outcome=str(outcome or ""),
            step_credit=credit)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # never the settle
        warn("rlvr.step_settle.settle_step.crystallize",
             f"{type(exc).__name__}: {exc}")
        return None


def _belief(ws, pending: dict, step_row: dict,
            evidence_items: list) -> dict | None:
    try:
        from rlvr import belief as _belief  # noqa: PLC0415
        return _belief.record_belief(
            ws, claim=str(pending["claim"]),
            step_ref=step_row["step_id"], evidence=evidence_items)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # never the settle
        warn("rlvr.step_settle.settle_step.belief",
             f"{type(exc).__name__}: {exc}")
        return None


def _signed_step_bank(ws, pending, since_ts, now_dt,
                      outcome: str) -> dict:
    """The signed micro-credit leg at the step boundary (the revived
    step feed): score the step's own evidence window as a signed sigmoid
    in (-1, 1), gate positive credit on the chain's reward envelope, and
    bank the result on the dispatch's arm. Fail-open: any fault is ONE
    warn and the step settle still stands."""
    out = {"step_credit": None, "credit_banked": False,
           "credit_emitted": False, "step_credit_envelope": ""}
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415
        from rlvr import step_credit as _sc  # noqa: PLC0415
        claim = str(pending.get("claim") or "")
        evidence = _evidence_window(ws, pending, since_ts, now_dt)
        wall_s = _wall_s(pending.get("ts"), now_dt)
        cost_t = wall_s / 3600.0
        raw = _sc.signed_step_credit(evidence, outcome=outcome,
                                     cost_t=cost_t)
        credit, reason = _sc.gated_signed_credit(ws, claim, raw)
        out["step_credit"] = credit
        out["step_credit_raw"] = raw
        out["step_credit_envelope"] = reason
        if credit == 0.0:
            # the verification gate zeroed the step (empty/unreproduced
            # evidence or closed envelope): no observation banks
            return out
        fam = _qc.usage_family_map(ws).get(claim, "")
        bank = _qc.observe_signed_step_credit(
            ws, claim, credit, method_family=fam or None,
            reason="step-boundary")
        out["credit_banked"] = bool(bank.get("appended"))
        out["credit_emitted"] = bool(bank.get("event_emitted"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:  # never breaks the stop
        warn("rlvr.step_settle.signed_credit",
             f"{type(exc).__name__}: {exc}")
    return out


def settle_step(ws, session_id: str, outcome: str = "completed",
                now: datetime | None = None,
                agent_id: str | None = None,
                blind: bool = False,
                pending: dict | None = None) -> dict | None:
    """The step settlement (the SubagentStop face): resolve the pending
    stash's claim, aggregate the session's rows into ONE step-record/2
    row, consume the stash, price a wall_s overrun and bank signed
    micro credit. ``pending`` = the launch selected across parallel
    stashes (absent -> oldest). Direct-call only adds crystallize/belief.
    Fail-open, ONE warn."""
    try:
        pending = pending if pending is not None else pending_step(ws)
        if pending is None:
            return None
        now_dt = now or datetime.now(timezone.utc)
        agg = aggregate_session_steps(ws, session_id, agent_id=agent_id)
        step_row, since_ts = _record_grain(
            ws, session_id, pending, agg, now_dt, agent_id)
        if step_row is None:
            return None
        actual_s = _wall_s(pending["ts"], now_dt)
        _consume_stash(pending)
        waste = _waste_for_overrun(ws, pending, step_row, actual_s)
        # the signed micro credit is gated (verification gate x
        # reproduction x reward envelope) and banks on both faces; the
        # blind face skips only the producer-narrative judgment legs.
        signed = _signed_step_bank(ws, pending, since_ts, now_dt, outcome)
        evidence_items: list = []
        crystallized = None
        belief_receipt = None
        if not blind:
            evidence_items = _evidence_window(ws, pending, since_ts, now_dt)
            crystallized = _crystallize(
                ws, pending, step_row, outcome, signed["step_credit"])
            belief_receipt = _belief(ws, pending, step_row, evidence_items)
        return dict(step_row, transition=None, waste=waste, **signed,
                    crystallized=crystallized,
                    belief=belief_receipt,
                    blind=bool(blind),
                    claim=pending["claim"],
                    attempt_id=pending.get("attempt_id"),
                    wall_s=actual_s,
                    outcome=outcome,
                    duration_ms=agg["duration_ms"],
                    exit=0 if outcome == "completed" else 1)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:  # settle never breaks the stop
        warn("rlvr.step_settle.settle_step", f"{type(exc).__name__}: {exc}")
        return None


# --------------------------------------------------- dispatch_count accrual

def dispatch_count(ws, claim: str) -> int:
    """The claim's independent dispatch counter (register field).
    Unreadable register / dirty value / unknown claim -> 0 (fail-open)."""
    try:
        p = Path(ws) / "claim-register.yaml"
        if not p.is_file():
            return 0
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for c in (doc.get("claims") or []):
            if str(c.get("id") or "") == str(claim):
                try:
                    return int(c.get("dispatch_count") or 0)
                except (TypeError, ValueError) as exc:
                    warn("step_settle_dispatch_count",
                         f"{type(exc).__name__}: {exc} — count reads as 0")
                    return 0
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:  # fail-open read
        warn("rlvr.step_settle.dispatch_count",
             f"{type(exc).__name__}: {exc}")
        return 0
