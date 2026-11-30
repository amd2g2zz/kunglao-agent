#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tick_summary.py — ONE audit row per loop tick joining the causal chain.

The loop's decision, targets, launched dispatches, landed completions,
skipped dispatches, and promotions live in SEPARATE durable files. This
module joins them into ONE row per tick so a diagnosis is one grep (the
2026-10-04 three-way audit's declared highest-leverage single point:
"six symptoms become one grep diagnosable").

Doctrine (charter): the summary row is a DERIVED JOIN of durable rows —
it NEVER becomes the primary record. If the row and the underlying
ledgers disagree, the ledgers win. Join sources:

  decision   the convergence ledger's snapshot rows
             (.convergence_ledger.jsonl; decision + open_ids = targets)
  launched   runs/dispatch-ledger.jsonl dispatch-ledger/1 rows,
             state=committed, minus ids later aborted
  landed     runs/face-spans.jsonl face-span/1 end rows
             (event completed | failed)
  skipped    unified-ledger dispatch_skipped rows (gate refusals,
             no-slot, no-worker)
  promotions unified-ledger claim_settled (verdict=settled) +
             promotion_refused (verdict=refused) rows

The tick axis is NOT invented here: every emit row inherits the epoch
axis — the convergence-ledger snapshot-row count (current_tick); this
row stamps it like every sibling. round_index in the payload mirrors it
for consumers reading detail alone.

Join window: rows written AFTER the previous tick_summary row in the
unified stream (its ts is the cursor; no previous row = everything
durable joins into the first summary — honest for a cold start). The
row carries host=<decide|round_closure|heartbeat_tick> so the three
tick hosts stay greppable apart, with a host-appropriate strict actor
(orchestrator / hook:round_closure / hook:heartbeat_tick).

Fail-open: every read degrades to an empty join face; a fault inside
the emit is one rate-limited warn and never gates the tick (the caller
cages the call).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from harness_common import utc_now_z
from kunglao_log import current_tick, warn

SCHEMA = "tick-summary/1"
SUMMARY_ACTION = "tick_summary"

#: the three tick hosts (validated at the boundary — a typo'd host is a
#: schema lie, not a free-text field)
HOSTS = ("decide", "round_closure", "heartbeat_tick")

#: the actor per host (strict ACTOR_RE shapes — new emitters are strict)
HOST_ACTOR: dict[str, str] = {
    "decide": "orchestrator",
    "round_closure": "hook:round_closure",
    "heartbeat_tick": "hook:heartbeat_tick",
}

# ---- the join sources (durable rows; the summary is never the record) ----

DISPATCH_LEDGER_REL = "runs/dispatch-ledger.jsonl"
FACE_SPANS_REL = "runs/face-spans.jsonl"
CONV_LEDGER_NAME = ".convergence_ledger.jsonl"

#: unified-ledger action words joined into the row (all controlled
#: vocabulary members; the skipped/promotions faces land them at their
#: chokepoints)
SKIPPED_ACTION = "dispatch_skipped"
SETTLED_ACTION = "claim_settled"
REFUSED_ACTION = "promotion_refused"


def _parse_iso_ts(value: object) -> float | None:
    """ISO-8601 Z ts -> epoch seconds; None on any absent/unparseable
    value (the tolerant-reader rule: a dirty row never breaks the join)."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(
            text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _time_ns_bound(cursor_iso: str | None) -> float | None:
    """The join cursor as epoch nanoseconds (the face-span rows carry
    time_ns, not ts); None = no cursor (join everything)."""
    secs = _parse_iso_ts(cursor_iso)
    return None if secs is None else secs * 1e9


def _read_rows(path: Path, *, ts_key: str = "ts") -> list[tuple[float | None, dict]]:
    """Every parseable JSONL row of one file as (epoch_secs, row) pairs,
    in append order; unreadable file degrades to [] (never a raise)."""
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out: list[tuple[float | None, dict]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        out.append((_parse_iso_ts(row.get(ts_key)), row))
    return out


def _iter_unified_rows(ws: Path) -> list[dict]:
    """Every parseable unified-ledger row, chronological. Day files sort
    by name (= date) and append order is stream order — the same merge
    rule kunglao_log uses."""
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return []
    rows: list[dict] = []
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            warn("tick_summary_day_read", f"{type(exc).__name__}: {exc}")
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def _cursor(ws: Path) -> tuple[str | None, float | None]:
    """The last tick_summary row's ts as (iso, epoch-ns) cursor; (None,
    None) before the first summary (join everything — cold start)."""
    cursor_iso: str | None = None
    for row in _iter_unified_rows(ws):
        if row.get("action") == SUMMARY_ACTION:
            if _parse_iso_ts(row.get("ts")) is not None:
                cursor_iso = str(row.get("ts") or "")
    if cursor_iso is None:
        return None, None
    return cursor_iso, _time_ns_bound(cursor_iso)


def _last_snapshot(ws: Path) -> dict:
    """The convergence ledger's LAST snapshot row ({} when the ledger is
    absent/unreadable/dirty). Only rows carrying a `decision` key count —
    event rows (operator actions) share the file and are not snapshots."""
    p = ws / CONV_LEDGER_NAME
    out: dict = {}
    if not p.is_file():
        return out
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and "decision" in row:
            out = row
    return out


def _launched(ws: Path, cursor_ns: float | None) -> list[dict]:
    """Committed dispatch-ledger rows (minus later-aborted ids) past the
    cursor. The ledger's own abort rows decide — the summary mirrors the
    committed set, never re-decides it."""
    pairs = _read_rows(ws / DISPATCH_LEDGER_REL)
    aborted = {str(r.get("dispatch_id") or "")
               for _ts, r in pairs if r.get("state") == "aborted"}
    out: list[dict] = []
    for ts, r in pairs:
        if r.get("state") != "committed":
            continue
        did = str(r.get("dispatch_id") or "")
        if not did or did in aborted:
            continue
        if cursor_ns is not None and (ts is None or ts * 1e9 <= cursor_ns):
            continue
        out.append({"dispatch_id": did,
                    "claim": str(r.get("claim") or "")})
    return out


def _landed(ws: Path, cursor_ns: float | None) -> list[dict]:
    """face-span/1 end rows (event completed | failed) past the cursor —
    the worker completions the closure host observed."""
    pairs = _read_rows(ws / FACE_SPANS_REL, ts_key="time_ns")
    out: list[dict] = []
    for _ts, row in pairs:
        if row.get("event") not in ("completed", "failed"):
            continue
        ns_val: float | None
        try:
            raw_ns = row.get("time_ns")
            ns_val = float(raw_ns) if raw_ns is not None else None
        except (TypeError, ValueError):
            ns_val = None
        if ns_val is None:
            continue
        if cursor_ns is not None and ns_val <= cursor_ns:
            continue
        out.append({"claim": str(row.get("claim") or ""),
                    "event": str(row.get("event") or "")})
    return out


def _skipped(ws: Path, cursor_secs: float | None) -> list[dict]:
    """unified-ledger dispatch_skipped rows past the cursor — the gate
    refusals / no-slot / no-worker faces, joined with their gate reason."""
    out: list[dict] = []
    for row in _iter_unified_rows(ws):
        if row.get("action") != SKIPPED_ACTION:
            continue
        ts = _parse_iso_ts(row.get("ts"))
        if cursor_secs is not None and (ts is None or ts <= cursor_secs):
            continue
        reason = (str(row.get("matched_rule") or "")
                  or str(row.get("detail") or "")[:80] or None)
        out.append({"claim": str(row.get("claim") or "") or None,
                    "reason": reason})
    return out


def _promotions(ws: Path, cursor_secs: float | None) -> list[dict]:
    """unified-ledger claim_settled + promotion_refused rows past the
    cursor, as {claim, verdict} entries (verdict = settled | refused)."""
    out: list[dict] = []
    for row in _iter_unified_rows(ws):
        action = row.get("action")
        if action == SETTLED_ACTION:
            verdict = "settled"
        elif action == REFUSED_ACTION:
            verdict = "refused"
        else:
            continue
        ts = _parse_iso_ts(row.get("ts"))
        if cursor_secs is not None and (ts is None or ts <= cursor_secs):
            continue
        out.append({"claim": str(row.get("claim") or ""),
                    "verdict": verdict})
    return out


def collect_tick_summary(ws: Path, *, host: str,
                         decision: str | None = None,
                         targets: list[str] | None = None) -> dict:
    """JOIN the durable rows into one summary payload dict.

    The decide host hands in the just-computed verdict (decision word +
    targets — the same data lands in the convergence ledger moments later
    via the CLI face's snapshot append); the non-decide hosts read the
    last durable snapshot row instead. All other fields always come from
    the durable files. Raises ValueError on a host outside HOSTS (a
    caller-side typo is a schema lie — fail loud at the boundary, the
    callers' cages own the fail-open face).
    """
    if host not in HOSTS:
        raise ValueError(f"host must be one of {HOSTS}, got {host!r}")
    wsp = Path(ws)
    cursor_iso, cursor_ns = _cursor(wsp)
    cursor_secs = _parse_iso_ts(cursor_iso)
    snap = {} if decision is not None else _last_snapshot(wsp)
    decision_word = (decision if decision is not None
                     else str(snap.get("decision") or "") or None)
    if targets is not None:
        target_ids = [str(t) for t in targets]
    else:
        raw = snap.get("open_ids")
        target_ids = ([str(t) for t in raw]
                      if isinstance(raw, list) else [])
    launched = _launched(wsp, cursor_ns)
    landed = _landed(wsp, cursor_ns)
    skipped = _skipped(wsp, cursor_secs)
    promotions = _promotions(wsp, cursor_secs)
    return {
        "schema": SCHEMA,
        "host": host,
        "ts": utc_now_z(),
        "round_index": current_tick(wsp),
        "decision": decision_word,
        "targets": target_ids,
        "launched": launched,
        "landed": landed,
        "skipped": skipped,
        "promotions": promotions,
        "counts": {"launched": len(launched), "landed": len(landed),
                   "skipped": len(skipped), "promotions": len(promotions)},
    }


def emit_tick_summary(ws: Path, *, host: str,
                      decision: str | None = None,
                      targets: list[str] | None = None,
                      actor: str | None = None) -> bool:
    """Collect the JOIN and land ONE tick_summary row in the unified
    ledger. Returns the emit health bit (True = the row reached the
    ledger). A host outside HOSTS raises ValueError at the boundary
    (a caller-side typo is a schema lie — fail loud); every OTHER fault
    is one rate-limited warn and a False return — observability never
    gates the loop (the callers' cages own the fail-open face)."""
    payload = collect_tick_summary(ws, host=host, decision=decision,
                                   targets=targets)
    from kunglao_log import emit
    return emit(Path(ws), actor or HOST_ACTOR[host], SUMMARY_ACTION,
                detail=json.dumps(payload, ensure_ascii=False,
                                  sort_keys=True))
