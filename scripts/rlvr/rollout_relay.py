#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/rollout_relay.py — the rollout relay
(chain-decision-execution-binding 7.1-7.4).

One chain = one rollout; its continuation record is ONE relay per
rollout id (the chain id) at ``runs/rollouts/<rollout-id>.json``
(schema ``rollout-relay/1``), opened when the chain opens (the mint
opens its relay — fail-open, never a broken mint) and holding the
chain's SEGMENT HANDOFFS: one append-only entry per write, the LATEST
entry is what the next worker segment reads. The relay is the ONLY
continuation path — no orchestrator channel carries the handoff.

The plan face (``relay_plan``) is what the loop consults BEFORE
producing a new chain decision: an open chain yields a relay step —
never a second decision:

    continue   a worker session is alive on the chain's claim (or no
               terminal worker status exists at all): the work
               continues — the next segment resumes from the relay's
               handoff
    verify     the worker session ended (a terminal worker status
               names the claim) and the claim is not terminal: the
               work ended complete-but-unverified, the verification
               step is next
    settle     the claim is terminal (verification recorded): the
               settlement pass is owed (it closes the chains and marks
               the relay settled)
    None       no open chain, or the relay is settled — done: the loop
               no longer emits a relay step for it

Settlement marks the relay settled (``mark_settled`` / the claim-level
``mark_settled_for_claim`` after the close face) — fail-open with ONE
canonical warn on persistence failure, never silent, never a raise into
the settle pass.

Posture: fail-open telemetry — every face refuses garbage input and
persistence failures with ONE canonical warn and a receipt naming the
reason, never raises into the callers.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation

RELAY_SCHEMA = "rollout-relay/1"
RELAY_DIR = Path("runs") / "rollouts"


def _now_z() -> str:
    from _common import utc_now_z  # noqa: PLC0415 — lazy (host face)
    return utc_now_z()


def _clean(value, field: str) -> str | None:
    """A non-empty stripped string, else None (the refusal marker)."""
    if not isinstance(value, str):
        return None
    out = value.strip()
    return out or None


def _relay_path(ws, rollout_id: str) -> Path:
    return Path(ws) / RELAY_DIR / f"{rollout_id}.json"


def _atomic_write_json(path: Path, doc: dict) -> None:
    """One canonical atomic write (same-dir tmp + os.replace, the
    substrate's own face) — the relay record is never observed
    half-written."""
    from _common import atomic_write_text  # noqa: PLC0415 — lazy
    atomic_write_text(path,
                      json.dumps(doc, ensure_ascii=False, indent=2) + "\n")


# ------------------------------------------------------------- the record

def read_relay(ws, rollout_id) -> dict | None:
    """The relay record for one rollout id: None when absent (the
    pre-relay/normal case — quiet) or corrupt (ONE canonical warn — a
    torn page is telemetry, never a fabricated relay)."""
    rid = _clean(rollout_id, "rollout_id")
    if not rid:
        return None
    try:
        text = _relay_path(ws, rid).read_text(encoding="utf-8")
        rec = json.loads(text)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        warn("rlvr.rollout_relay.read_relay",
             f"{rid}: unreadable relay record ({type(exc).__name__}: {exc})")
        return None
    return rec if isinstance(rec, dict) else None


def open_relay(ws, rollout_id, *, claim, family,
               decision_id=None, ts=None) -> dict:
    """Open the chain's relay record (the mint's face): ONE record per
    rollout id — a second open is refused and the EXISTING record is
    returned (the relay never re-owns a rollout). Fail-open: garbage
    input and persistence failures are ONE canonical warn and a
    receipt naming the reason, never a broken mint."""
    try:
        rid = _clean(rollout_id, "rollout_id")
        c_claim = _clean(claim, "claim")
        c_family = _clean(family, "family")
        c_dec = _clean(decision_id, "decision_id")
        if not rid or not c_claim or not c_family:
            warn("rlvr.rollout_relay.open_relay",
                 f"refused: rollout_id/claim/family must be non-empty "
                 f"strings (got rollout_id={rollout_id!r}, "
                 f"claim={claim!r}, family={family!r})")
            return {"opened": False, "reason": "invalid-input",
                    "record": None}
        existing = read_relay(ws, rid)
        if existing is not None:
            return {"opened": False, "reason": "duplicate-rollout",
                    "record": existing}
        rec: dict = {"schema": RELAY_SCHEMA, "rollout_id": rid,
                     "ts": ts or _now_z(), "claim": c_claim,
                     "family": c_family, "handoffs": [],
                     "settled": False, "settled_ts": None}
        if c_dec:
            rec["decision_id"] = c_dec
        _atomic_write_json(_relay_path(ws, rid), rec)
        return {"opened": True, "reason": None, "record": rec}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open telemetry
        warn("rlvr.rollout_relay.open_relay", f"{type(exc).__name__}: {exc}")
        return {"opened": False,
                "reason": f"error:{type(exc).__name__}", "record": None}


# -------------------------------------------------------- segment handoffs

def write_handoff(ws, rollout_id, handoff: dict, *, ts=None) -> dict:
    """Append one segment handoff to the rollout's relay record (the
    chain's handoffs are append-only; the LATEST entry is what the next
    segment reads). Refuses an absent relay, a settled relay (no further
    handoffs) and non-dict input. Fail-open."""
    try:
        rid = _clean(rollout_id, "rollout_id")
        if not rid or not isinstance(handoff, dict):
            warn("rlvr.rollout_relay.write_handoff",
                 f"refused: rollout_id and a dict handoff are required "
                 f"(got rollout_id={rollout_id!r}, "
                 f"handoff={type(handoff).__name__})")
            return {"written": False, "reason": "invalid-input",
                    "record": None}
        rec = read_relay(ws, rid)
        if rec is None:
            return {"written": False, "reason": "no-relay", "record": None}
        if rec.get("settled"):
            return {"written": False, "reason": "settled", "record": rec}
        rec["handoffs"] = [*(rec.get("handoffs") or []),
                          {"ts": ts or _now_z(), **handoff}]
        _atomic_write_json(_relay_path(ws, rid), rec)
        return {"written": True, "reason": None, "record": rec}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open telemetry
        warn("rlvr.rollout_relay.write_handoff",
             f"{type(exc).__name__}: {exc}")
        return {"written": False, "reason": f"error:{type(exc).__name__}",
                "record": None}


def read_handoff(ws, rollout_id) -> dict | None:
    """The LATEST segment handoff (the one the next segment reads);
    None when the relay carries none. Fail-open."""
    rec = read_relay(ws, rollout_id)
    if rec is None:
        return None
    handoffs = rec.get("handoffs")
    if isinstance(handoffs, list) and handoffs:
        last = handoffs[-1]
        return last if isinstance(last, dict) else None
    return None


# ------------------------------------------------------------- the plan

def _claim_status(ws, claim: str) -> str:
    """The claim's register status (uppercased; "" when the register or
    the row is absent) — the plan's terminal check reads this."""
    try:
        data = yaml.safe_load((Path(ws) / "claim-register.yaml")
                              .read_text(encoding="utf-8")) or []
    except (OSError, ValueError):
        return ""
    rows = data if isinstance(data, list) else data.get("claims") or []
    for r in rows:
        if isinstance(r, dict) and str(r.get("id") or "") == claim:
            return str(r.get("status") or "").upper()
    return ""


def _worker_ended(ws, claim: str) -> bool:
    """True when a worker-status file naming the claim carries a
    TERMINAL worker status (done / failed / blocked / error /
    dismissed / unscheduled): the chain's worker session ENDED — the
    work is complete. A waiting or in-progress worker, or no worker
    file at all, is in flight (the work continues)."""
    try:
        import _hooks_path  # noqa: PLC0415 — lazy (host face)
        lib = _hooks_path.load_hooks_lib()
        for s in lib.iter_worker_states(ws):
            if claim in str(getattr(s.get("file"), "name", "")):
                if s.get("status") in lib.TERMINAL_WORKER_STATUSES:
                    return True
        return False
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # read best-effort
        warn("rlvr.rollout_relay.worker_states",
             f"{type(exc).__name__}: {exc}")
        return False


def relay_plan(ws) -> dict | None:
    """The plan the loop consults FIRST (chain-decision-execution-binding 7.3): the OPEN chain's
    relay step (continue / verify / settle). None = no relay step (no
    open chain, or the relay is settled — done). Fail-open: an
    unreadable face is ONE canonical warn and None — the loop falls to
    the new-decision/step-action path, never a raise."""
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy (cycle)
        opens = rollout_chain.chains(Path(ws), status="open")
        if not opens:
            return None
        chain = opens[0]  # one live chain at a time (ledger order)
        rid = str(chain.get("chain_id") or "")
        rec = read_relay(ws, rid) or {}
        if rec.get("settled"):
            return None  # done — the loop no longer emits a relay step
        claim = str(chain.get("claim") or "")
        from status_defs import TERMINAL  # noqa: PLC0415 — lazy (host)
        if _claim_status(ws, claim) in TERMINAL:
            step = "settle"
        elif _worker_ended(ws, claim):
            step = "verify"
        else:
            step = "continue"
        plan: dict = {"rollout_id": rid, "claim": claim,
                      "family": str(chain.get("family") or ""),
                      "step": step, "handoff": read_handoff(ws, rid)}
        if chain.get("decision_id") is not None:
            plan["decision_id"] = chain.get("decision_id")
        return plan
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError, RecursionError) as exc:
        # fail-open telemetry
        warn("rlvr.rollout_relay.relay_plan", f"{type(exc).__name__}: {exc}")
        return None


# ------------------------------------------------------- the relay action

class RelayActionSource:
    """The relay step -> loop action face: the relay's step suggestion is
    the loop's action source (never printed advice). continue -> run_chain,
    verify -> verify, settle -> settle; an unknown/absent step maps to
    None (the caller falls through to the policy step)."""

    ACTIONS = {"continue": "run_chain", "verify": "verify",
               "settle": "settle"}

    def __init__(self, ws):
        self.ws = Path(ws)

    def plan(self) -> dict | None:
        return relay_plan(self.ws)

    @classmethod
    def action_for(cls, plan: dict | None) -> str | None:
        if not isinstance(plan, dict):
            return None
        return cls.ACTIONS.get(str(plan.get("step") or ""))


# ------------------------------------------------------- the settle mark

def mark_settled(ws, rollout_id, *, ts=None) -> dict:
    """Settlement marks the relay settled (done): the loop no longer
    emits a relay step for it. Idempotent (already settled = an honest
    no-op receipt); an absent relay marks nothing (no warn spam). A
    persistence failure is ONE canonical warn and a failed receipt —
    never silent, never a raise into the settle pass."""
    try:
        rid = _clean(rollout_id, "rollout_id")
        if not rid:
            warn("rlvr.rollout_relay.mark_settled",
                 f"refused: rollout_id must be a non-empty string "
                 f"(got rollout_id={rollout_id!r})")
            return {"marked": False, "reason": "invalid-input"}
        rec = read_relay(ws, rid)
        if rec is None:
            return {"marked": False, "reason": "no-relay"}
        if rec.get("settled"):
            return {"marked": True, "reason": "already-settled"}
        rec["settled"] = True
        rec["settled_ts"] = ts or _now_z()
        _atomic_write_json(_relay_path(ws, rid), rec)
        return {"marked": True, "reason": None}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open, warn + receipt
        warn("rlvr.rollout_relay.mark_settled",
             f"{rollout_id}: {type(exc).__name__}: {exc}")
        return {"marked": False, "reason": f"error:{type(exc).__name__}"}


def mark_settled_for_claim(ws, claim, *, ts=None) -> dict:
    """The settle pass's claim-level face (called AFTER the close
    face): mark every settled-worthy relay of one claim — the claim's
    TERMINAL chains' relays (an open chain's relay stays live: the
    pending/unsettled chain keeps relaying). One ``mark_settled`` per
    rollout id; each is fail-open on its own (the canonical warn rides
    inside)."""
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy (cycle)
        marked: list[str] = []
        for view in rollout_chain.chains(Path(ws)):
            if str(view.get("claim") or "") != str(claim or ""):
                continue
            if str(view.get("status") or "open") == "open":
                continue  # the close face refused it — the relay stays
            out = mark_settled(ws, view.get("chain_id"), ts=ts)
            if out.get("marked") and out.get("reason") != "already-settled":
                marked.append(str(view.get("chain_id") or ""))
        return {"marked": marked}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open telemetry
        warn("rlvr.rollout_relay.mark_settled_for_claim",
             f"{type(exc).__name__}: {exc}")
        return {"marked": []}


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)