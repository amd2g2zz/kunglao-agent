#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""policy_state.py — the policy-state projection (issue #769).

The planner's decision receipt (#760; landed per dispatch by the gate at
``runs/plan-receipts.jsonl``) lived in ledger files only — the operator
watching a session could not see the candidate set, the admitted 1..k
set, or which action is executing. This module projects the LATEST
receipt into ONE compact file, ``runs/policy-state.json`` (schema
``policy-state/1``):

    {schema, round, ts, claim, receipt_ts, candidates, admitted,
     chosen, posterior}

  - candidates: the sampled projection per candidate key
    {action_kind, cost, ratio, theta, alpha, beta} — the Thompson draw
    and the posterior cell it came from, exactly as the receipt carried
    (single source: this module NEVER re-samples; a projection over the
    same receipts, not a second decision).
  - admitted / chosen: the receipt's own words.
  - posterior: the per-action-kind Thompson cell summary
    ({alpha, beta} — the exploration-vs-exploitation shape) plus the
    decision's state_signature.
  - round: priority_ratio.round_index(ws) — the machine-independent
    round axis (raw snapshot-row count), never a wall clock.
  - ts: the projection's write time (the receipt keeps its own
    receipt_ts).

Producers/consumers:

  - WRITTEN by hooks/round_closure (the round-closure kernel face — the
    compose face's sibling cage), so every round close refreshes the
    projection; a receipt-less workspace writes NOTHING (the
    policy-state-fresh liveness fingerprint treats absence as the
    failure — a decorative face is the failure mode).
  - READ by scripts/statusline_snapshot (the ``policy`` display face —
    the renderer stays a dumb view) and by humans tailing runs/.

Discipline: atomic write (tmp + replace, heartbeat_touch F2); dedup on
the receipt identity (an unchanged receipt re-writes nothing — compose's
content-hash posture); fail-open reads (a corrupt file reads as None);
one controlled-vocabulary ledger row per write (EMIT word
``policy_state_projected``, scripts/event_taxonomy.py).

Usage: python policy_state.py <workspace>   # project + print one line
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = "policy-state/1"
REL = "runs" / Path("policy-state.json")
RECEIPTS_REL = "runs" / Path("plan-receipts.jsonl")

from kunglao_log import warn  # canonical warn: ONE implementation


# ------------------------------------------------------------- receipt read

def last_receipt(ws: Path) -> dict | None:
    """The newest plan-receipt/1 row (file order = dispatch order; the
    gate appends). Absent ledger / corrupt tail -> None (fail-open)."""
    path = Path(ws) / RECEIPTS_REL
    if not path.is_file():
        return None
    last: dict | None = None
    try:
        for line in path.read_text(encoding="utf-8",
                                   errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                last = row
    except OSError as exc:
        warn("policy_state.receipt", f"{type(exc).__name__}: {exc}")
        return None
    if last is not None and str(last.get("schema") or "") != "plan-receipt/1":
        return None
    return last


def _receipt_key(receipt: dict) -> str:
    """The dedup key: sha256 over the receipt's decision content (claim,
    admitted, chosen, candidates). An unchanged receipt never re-writes
    the projection."""
    payload = {k: receipt.get(k)
               for k in ("claim", "admitted", "chosen", "candidates")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     ensure_ascii=False).encode()
                          ).hexdigest()


# ------------------------------------------------------------- projection

def posterior_summary(receipt: dict) -> dict:
    """The Thompson cell summary per action kind (latest candidate of
    each kind wins) + the decision's state_signature. Old receipts
    (pre-candidates) project the honest empty face."""
    actions: dict[str, dict] = {}
    for doc in (receipt.get("candidates") or {}).values():
        if not isinstance(doc, dict):
            continue
        kind = str(doc.get("action_kind") or "")
        if not kind:
            continue
        entry: dict = {}
        for k in ("alpha", "beta"):
            v = doc.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                entry[k] = float(v)
        if entry:
            actions[kind] = entry
    return {"state_signature": receipt.get("state_signature"),
            "actions": actions}


# --------------------------------------------------- B2 display fields
#
# The HUD's data seam: additive projection fields joined from the same
# durable rows the loop already writes (the chains() read face, the
# launch stash's declared budget, the worker-status protocol scan, the
# dispatch-reject feedback, the degeneracy breaker's series, the settled
# censored markers, the tick-summary row). EVERY join is fail-open: a
# broken source renders the honest gap (None / pending / empty), never a
# fabricated value, and never breaks the projection itself.


def _chain_view(ws: Path, claim: str | None, *,
                now: datetime | None) -> dict | None:
    """The claim's OPEN rollout chain from the chains() read face (the
    newest open chain wins). None = the honest gap (no chain, or a
    broken read)."""
    if not claim:
        return None
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling
        opens = [c for c in rollout_chain.chains(Path(ws), status="open")
                 if str(c.get("claim") or "") == str(claim)]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("policy_state.chain", f"{type(exc).__name__}: {exc}")
        return None
    if not opens:
        return None
    head = opens[-1]
    opened = _parse_iso(head.get("ts"))
    moment = now or datetime.now(timezone.utc)
    age_s = (None if opened is None
             else round(max(0.0, moment.timestamp() - opened), 1))
    return {"chain_id": head.get("chain_id"),
            "family": head.get("family"),
            "action": head.get("action"),
            "steps_done": len(head.get("steps") or []),
            "plan": list(head.get("plan") or []),
            "opened_ts": head.get("ts"),
            "age_s": age_s}


def _parse_iso(value) -> float | None:
    """ISO-8601 Z -> epoch seconds; None on anything unparseable (the
    absent face, never a fabricated clock read)."""
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError, OSError):
        return None


def _budget_view(ws: Path, claim: str | None,
                 chain: dict | None) -> dict | None:
    """The declared branch budget (the launch stash carries the
    dispatch envelope's {wall_s, retries}) priced against the chain's
    age. The settle face consumes the SAME stash for overrun pricing,
    so the display joins no new trust surface. None = the honest gap."""
    if chain is None or not claim:
        return None
    wall_s = None
    candidates = [ws / "runs" / f"dispatch-launch-{claim}.json"]
    candidates += sorted((ws / "runs").glob(
        f"dispatch-launch-{claim}--*.json"))
    for path in candidates:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        budget = doc.get("branch_budget") if isinstance(doc, dict) else None
        raw = budget.get("wall_s") if isinstance(budget, dict) else None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) \
                and raw > 0:
            wall_s = float(raw)
            break
    if wall_s is None:
        return None
    age_s = float(chain.get("age_s") or 0.0)
    pct = max(0, min(100, round(100.0 * age_s / wall_s)))
    return {"pct": int(pct), "used_s": round(age_s), "cap_s": int(wall_s)}


def _workers_view(ws: Path) -> dict:
    """The worker-status protocol scan (lib_kunglao owns the liveness
    vocabulary; this face reads only the identity counts). Fail-open:
    {0, 0} on any scan problem."""
    try:
        from _hooks_path import load_hooks_lib  # noqa: PLC0415 — bridge
        lib = load_hooks_lib()
        states = lib.iter_worker_states(Path(ws))
        active = sum(1 for s in states
                     if s.get("status") not in lib.TERMINAL_WORKER_STATUSES
                     and s.get("status") != lib.WAITING_WORKER_STATUS)
        return {"active": int(active), "total": int(len(states))}
    except (ImportError, OSError, RuntimeError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        warn("policy_state.workers", f"{type(exc).__name__}: {exc}")
        return {"active": 0, "total": 0}


def _health_view(ws: Path, claim: str | None) -> dict:
    """The alarm flags: the claim's reject streak (the dispatch-reject
    feedback face, at-max = the claim is one reject from terminal), the
    degeneracy breaker's frozen verdict recomputed on the CURRENT credit
    series (the flag vanishes when the series recovers — the manual
    reset resolves it), and the censored settle markers."""
    reject = None
    try:
        from rlvr import dispatch_reject  # noqa: PLC0415 — lazy sibling
        face = dispatch_reject.feedback_face(Path(ws))
        slot = (face.get("by_claim") or {}).get(str(claim or ""))
        hot = set(face.get("active") or []) | set(face.get("exhausted") or [])
        if slot and str(claim or "") in hot:
            reject = {"n": int(slot.get("count") or 0),
                      "max": int(face.get("retry_max")
                                 or dispatch_reject.REJECT_RETRY_MAX),
                      "reason": str(slot.get("reason") or "")}
    except (AttributeError, ImportError) as exc:
        warn("policy_state.reject", f"{type(exc).__name__}: {exc}")
    frozen = False
    try:
        from rlvr import signal_guard  # noqa: PLC0415 — lazy sibling
        verdict = signal_guard.check_degeneracy(
            signal_guard.recent_credits(Path(ws)))
        frozen = bool(verdict.get("degenerate"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("policy_state.frozen", f"{type(exc).__name__}: {exc}")
    censored: list[str] = []
    try:
        from rlvr import ledger as rl  # noqa: PLC0415 — lazy sibling
        for row in rl.settled(Path(ws)):
            settlement = row.get("settlement") or {}
            if not isinstance(settlement, dict) \
                    or settlement.get("censored") is None:
                continue
            anchor = str(row.get("anchor") or row.get("rollout_id") or "")
            cid = anchor.rsplit("/", 1)[-1]
            if cid and cid not in censored:
                censored.append(cid)
        censored.sort()
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("policy_state.censored", f"{type(exc).__name__}: {exc}")
    return {"reject": reject, "frozen": frozen, "censored": censored}


def _activity_view(ws: Path) -> dict:
    """The projection's activity slot: the tick-summary join —
    the shared face below, never a second implementation."""
    return tick_summary_join(ws)


def tick_summary_join(ws: Path) -> dict:
    """The tick-summary join: the latest tick_summary row's
    decision + counts. The module is a try-import stub per the
    mock-harness precedent — until the face merges, the row is the
    explicit pending face; the stub activates when the merge lands (a
    live row renders its decision + counts; no row yet -> the pending
    face names the gap). Shared by the projection and the TUI's
    settle-snapshot tick row."""
    import importlib.util  # noqa: PLC0415 — the stub probe
    if importlib.util.find_spec("tick_summary") is None:
        return {"status": "pending", "reason": "tick-summary-not-merged"}
    return _latest_tick_summary(ws)


def _latest_tick_summary(ws: Path) -> dict:
    """The latest tick_summary row from the unified ledger (the same
    day-file merge rule kunglao_log uses), or the explicit pending face
    when the ledger carries none yet."""
    rows: list[dict] = []
    logs = Path(ws) / "runs" / "logs"
    try:
        for path in sorted(logs.glob("kunglao-*.jsonl")):
            for line in path.read_text(encoding="utf-8",
                                       errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) \
                        and row.get("action") == "tick_summary":
                    rows.append(row)
    except OSError as exc:
        warn("policy_state.activity", f"{type(exc).__name__}: {exc}")
        return {"status": "pending", "reason": "tick-summary-read-failed"}
    if not rows:
        return {"status": "pending", "reason": "no-tick-summary-row"}
    try:
        doc = json.loads(str(rows[-1].get("detail") or "{}"))
    except ValueError:
        doc = {}
    if not isinstance(doc, dict) or doc.get("schema") != "tick-summary/1":
        return {"status": "pending", "reason": "no-tick-summary-row"}
    return {"status": "live", "decision": doc.get("decision"),
            "counts": doc.get("counts") or {},
            "tick": doc.get("round_index")}


def project(ws: Path, receipt: dict, *, now: datetime | None = None) -> dict:
    """The policy-state/1 document for one receipt. Pure in (receipt,
    workspace round index) — no sampling, no new decision. The B2
    display fields (chain / workers / budget / health / activity) join
    the durable rows additively; every existing key stays byte-identical."""
    from priority_ratio import round_index  # the round axis (machine-independent)
    ws = Path(ws)
    claim = receipt.get("claim")
    chain = _chain_view(ws, claim, now=now)
    doc = {
        "schema": SCHEMA,
        "round": int(round_index(ws)),
        "ts": (now or datetime.now(timezone.utc)).isoformat(
            timespec="seconds").replace("+00:00", "Z"),
        "claim": claim,
        "receipt_ts": receipt.get("ts"),
        "candidates": (receipt.get("candidates") or {}),
        "admitted": list(receipt.get("admitted") or []),
        "chosen": receipt.get("chosen"),
        "posterior": posterior_summary(receipt),
        "receipt_key": _receipt_key(receipt),
        "chain": chain,
        "workers": _workers_view(ws),
        "budget": _budget_view(ws, claim, chain),
        "health": _health_view(ws, claim),
        "activity": _activity_view(ws),
    }
    return doc


def read(ws: Path) -> dict | None:
    """The consumer face (statusline): the current projection, or None
    when absent/corrupt (fail-open — the renderer hides the face)."""
    path = Path(ws) / REL
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


# ---------------------------------------------------------------- writer

def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def run_face(ws: Path, *, now: datetime | None = None) -> bool:
    """The production face (the round-closure host): project the latest
    receipt, atomic-write the projection, emit ONE ledger row. True when
    written; False when skipped (no receipt / unchanged receipt). Never
    raises — a projection failure must never disturb the subagent's own
    stop path."""
    ws = Path(ws)
    receipt = last_receipt(ws)
    if receipt is None:
        return False  # no decision happened -> nothing to project
    doc = project(ws, receipt, now=now)
    out = ws / REL
    # read() is fail-open by contract (corrupt/absent file -> None), so
    # the dedup comparison needs no handler of its own: a corrupt old
    # projection just rewrites.
    # issue 805: the dedup identity (receipt identity + round — never
    # the wall clock) rides the SHARED input-signature primitive; the
    # sig lands additively in the doc (policy-state/1 keeps its fields).
    # B2: the display fields join the signature too — a moved chain /
    # health face must refresh the HUD seam, while an unchanged
    # workspace keeps the rewrite skipped (the compose dedup posture).
    import input_signature
    sig = input_signature.signature(
        {"receipt_key": doc["receipt_key"], "round": doc["round"],
         "chain": doc["chain"], "budget": doc["budget"],
         "workers": doc["workers"], "health": doc["health"],
         "activity": doc["activity"]})
    if input_signature.unchanged_doc(out, sig):
        return False  # unchanged receipt + unchanged round: dedup
    _atomic_write(out, json.dumps(input_signature.stamped(doc, sig),
                                  ensure_ascii=False,
                                  sort_keys=True) + "\n")
    try:
        import kunglao_log
        kunglao_log.emit(
            ws, "policy_state", "policy_state_projected",
            claim=str(receipt.get("claim") or "") or None,
            detail=json.dumps({"round": doc["round"],
                               "chosen": doc["chosen"],
                               "admitted_n": len(doc["admitted"]),
                               "candidates_n": len(doc["candidates"])},
                              ensure_ascii=False))
    except (ImportError, OSError, RuntimeError, TypeError,
            ValueError) as exc:
        warn("policy_state.emit", f"{type(exc).__name__}: {exc}")
    return True


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: policy_state.py <workspace>", file=sys.stderr)
        return 2
    ws = Path(args[0])
    written = run_face(ws)
    doc = read(ws)
    print(f"policy_state: {ws / REL} written={written}")
    if doc is not None:
        print(json.dumps({"round": doc.get("round"),
                          "claim": doc.get("claim"),
                          "chosen": doc.get("chosen"),
                          "admitted": doc.get("admitted")},
                         ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
