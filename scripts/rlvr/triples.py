# -*- coding: utf-8 -*-
"""rlvr/triples.py — (s, a, r) triple extraction to
runs/triples.csv + the read-only Q report (issue 396, v0.1.6 RECORDING
face).

## Separated concerns (owner correction pins, 2026-09-27)

Learning samples = TRIPLES (s, a, r); the s column carries the canonical
state signature (state_signature.signature_str). The QUADRUPLE was
REJECTED (no s'/transition column — no bootstrap, group-relative
advantage, no critic); ΔV attribution and stall detection consume the
mainline situation snapshot stream (state_signature module), not tuple
columns.

Extraction is a DERIVED VIEW over the settlement currency the episode-settlement face
already produced — extraction NEVER re-scores:

  r sources: the settled task ruling rows (the settlement gate)
  credit), the episode experience_tuple birth certificate (issues 379 + 388),
  the episode tier scalar, else the settled band reward.

## CSV contract (runs/triples.csv)

Header (byte-pinned):
  grain,rollout_id,s_signature,s_hash,a_arm,a_choices,r,r_source,ts

  grain      "round" (one row per round with credit — settled
             settlement) | "episode" (one row per settled task
             rollout — the episode-settlement episode grain)
  s          state signature string + 12-hex hash AT EXTRACTION TIME
             (the settlement/terminal face); honest: the signature is
             the workspace state as the extraction face sees it
  a          strategy_arm + method_choices from the dispatch/eval faces:
             episode rows read the ledger signals (strategy_arm /
             method_choices) and the experience_tuple's a; round rows
             join the strategy-log dispatch rows (event=dispatch, the
             telemetry family read) by claim id when the dispatch id IS
             a claim id
  r          the settled scalar (never recomputed here)

Regenerable: the ledger stays the system of record; extraction
overwrites the CSV deterministically (same inputs -> same bytes). An
empty ledger yields a header-only CSV.

## Q report (read-only)

``q_report`` — per-(s_hash, a_arm) empirical mean of r + sample count.
THE Q-table arithmetic (issue 386) as a banking-visibility REPORT: estimator =
per-cell mean arithmetic over the triple bank; no learning, no critic,
no Bellman updates. Cold start = no cells (the declared uniform prior is
the issue-386 dispatch face, v0.2). V(s) = expectation of Q over actions —
one estimator family. READ-ONLY: touches nothing.

ZERO DECISION POSTURE: pure reads + one derived-file write; never
imported by any dispatch, gate, or settlement face (pinned by
test_experience_freeze_396).

Issue #420 Phase 2: the implementation body moved here from
scripts/experience_triples.py (which stays a thin re-export adapter).
"""
from __future__ import annotations

import csv
import json
from pathlib import Path


from rlvr import consolidated_ledger as _cl  # the family read (issue-1004 R2b)
from rlvr import ledger as rl  # the package face (issue 420 Phase 2)

TRIPLES_REL = "runs/triples.csv"
CSV_HEADER = ("grain", "rollout_id", "s_signature", "s_hash", "a_arm",
              "a_choices", "r", "r_source", "ts")
Q_REPORT_SCHEMA = "q-report/1"

#: the registered emit word for the regen face (observability only —
#: one row per extract(): the extracted row count + drop counts per
#: drop reason)
REGEN_ACTION = "triples_regenerated"

#: the emit actor for the regen face
_EMIT_ACTOR = "rlvr.triples"

#: the drop reason: the action half missing (the join-miss class — a
#: settled row whose dispatch/episode arm never joined)
DROP_A_ARM_EMPTY = "a_arm_empty"

#: THE strategy-log read window (the issue-496 F4 bound, single source):
#: the family file is append-only (no rewrite path), so the bound lives
#: on the READ faces — every consumer windows the strategy-log stream to
#: the most recent STRATEGY_LOG_MAX rows (the window the old write-side
#: truncate used to produce). Boundary note: the old steady state was
#: MAX+1 rows per file (truncate then append), so a row sitting between
#: MAX and MAX+1 is now windowed out where the old file read kept it —
#: the dispatch gate's admission face reads that as "no history", which
#: only makes it check MORE, never silently allow; the window retires at
#: the schema cutover. hooks/dispatch_gate imports THIS constant at its
#: read face — no second semantic value exists.
STRATEGY_LOG_MAX = 200


from _common import seq_sum as _seq_sum  # noqa: E402 — the canonical leaf (the per-module redeclaration is retired)


def _last_signal(signals: list[dict], type_: str):
    """Last non-null signal value of one type (fold order = append order;
    the scalar_settlement._last semantics)."""
    val = None
    for s in signals or []:
        if str(s.get("type") or "") == type_:
            val = s.get("value")
    return val


def _strategy_arm_by_claim(ws) -> dict:
    """strategy-log dispatch rows (event=dispatch): claim -> LAST
    strategy id — the telemetry family read (the ONE face since the
    issue-1004 R3 cutover; the pre-move rel retires with the R4 CLI),
    windowed to the most recent STRATEGY_LOG_MAX rows (the same window
    the dispatch gate's first-dispatch face applies — one stream, one
    bound, so a claim outside the window resolves NEITHER here nor
    there; the dispatch-pass-path writer's per-claim arm face)."""
    rows = _cl.read(ws, "telemetry", schema_prefix="strategy-log")
    rows = rows[-STRATEGY_LOG_MAX:]
    out: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict) or str(row.get("event")) != "dispatch":
            continue
        claim = str(row.get("claim") or "")
        strategy = str(row.get("strategy") or "")
        if claim and strategy:
            out[claim] = strategy
    return out


def _round_rows(ws) -> list[dict]:
    """One row per settled task rollout (the ONE settlement face — the
    gate's deterministic validator wrote it). The action columns read
    the settlement's own key signals first (the credit-key factory join
    — arm_key + method_choices); the strategy telemetry join stays the
    fallback face for rows the settlement never keyed."""
    arms = _strategy_arm_by_claim(ws)
    rows = []
    for row in rl.settled(ws, kind="task"):
        st = row.get("settlement") or {}
        signals = row.get("signals") or []
        rid = str(row.get("rollout_id") or "")
        dispatch_id = rid.split("/", 1)[1] if "/" in rid else rid
        try:
            r = float(st.get("verifier_credit") or 0.0)
        except (TypeError, ValueError):
            r = 0.0
        a_arm = _last_signal(signals, "arm_key") \
            or arms.get(dispatch_id, "")
        choices = _last_signal(signals, "method_choices") or []
        rows.append({
            "grain": "round",
            "rollout_id": rid,
            "a_arm": str(a_arm or ""),
            "a_choices": ";".join(str(c) for c in (choices or [])),
            "r": r,
            "r_source": "settlement",
            "ts": str(st.get("settled_ts") or row.get("ts") or ""),
        })
    return rows


def _episode_rows(ws) -> list[dict]:
    """One row per settled task rollout — the episode grain (the episode-settlement
    experience_tuple when present; the tier scalar / band reward as the
    honest fallback)."""
    rows = []
    for row in rl.settled(ws, kind="task"):
        st = row.get("settlement") or {}
        signals = row.get("signals") or []
        tup = st.get("experience_tuple")
        arm = choices = None
        if isinstance(tup, dict):
            a = tup.get("a") or {}
            arm = a.get("arm")
            choices = a.get("choices")
        if not arm:
            # the strategy telemetry join (the claim-keyed fallback face
            # for rows the settlement signals never keyed)
            rid = str(row.get("rollout_id") or "")
            anchor = rid.split("/", 1)[1] if "/" in rid else rid
            arm = _last_signal(signals, "arm_key") \
                or _last_signal(signals, "strategy_arm") \
                or _strategy_arm_by_claim(ws).get(anchor, "")
        if not choices:
            choices = _last_signal(signals, "method_choices") or []
        if isinstance(tup, dict) and tup.get("r") is not None:
            r = float(tup["r"])
            r_source = "experience_tuple"
        elif "tier" in st:
            r = float(st.get("tier_reward") or 0.0)
            r_source = "tier_scalar"
        else:
            r = float(st.get("reward") or 0.0)
            r_source = "band_reward"
        rows.append({
            "grain": "episode",
            "rollout_id": str(row.get("rollout_id") or ""),
            "a_arm": str(arm or ""),
            "a_choices": ";".join(str(c) for c in (choices or [])),
            "r": r,
            "r_source": r_source,
            "ts": str(st.get("tier_settled_ts")
                      or st.get("settled_ts") or row.get("ts") or ""),
        })
    return rows


def extract(ws) -> dict:
    """Regenerate runs/triples.csv from the ledger (the system of record).
    Round rows first (append order), then episode rows. Returns
    {"rows", "path", "s_signature", "s_hash"}. One ``triples_regenerated``
    row lands after the write with the extracted row count and the drop
    counts per drop reason (the a_arm-empty join-miss class is counted,
    not swallowed). Fail-open: a logging failure never changes the CSV."""
    from rlvr import state as ssig  # the package face (issue 420 Phase 2)
    ws = Path(ws)
    snap = ssig.snapshot(ws)
    sig = ssig.signature_str(snap)
    sig_hash = ssig.signature_hash(snap)
    rows = _episode_rows(ws)
    p = ws / TRIPLES_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(CSV_HEADER)
        for row in rows:
            writer.writerow([row["grain"], row["rollout_id"], sig,
                             sig_hash, row["a_arm"], row["a_choices"],
                             row["r"], row["r_source"], row["ts"]])
    _emit_regen(ws, rows=rows, path=p)
    return {"rows": len(rows), "path": str(p),
            "s_signature": sig, "s_hash": sig_hash}


def _emit_regen(ws, *, rows: list[dict], path: Path) -> None:
    """The regen emit face. Fail-open: a logging failure never changes
    the derived view."""
    dropped: dict[str, int] = {}
    for row in rows:
        if not str(row.get("a_arm") or "").strip():
            dropped[DROP_A_ARM_EMPTY] = dropped.get(DROP_A_ARM_EMPTY, 0) + 1
    detail = {"rows": len(rows), "dropped": dropped}
    try:
        import kunglao_log  # noqa: PLC0415 — lazy: keeps the module import-light

        kunglao_log.emit(ws, _EMIT_ACTOR, REGEN_ACTION,
                         artifact=TRIPLES_REL,
                         detail=json.dumps(detail, sort_keys=True,
                                           ensure_ascii=False))
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # never breaks the regen
        from kunglao_log import warn  # noqa: PLC0415

        warn(_EMIT_ACTOR, f"{REGEN_ACTION} emit failed: {exc}")


def read_csv(ws) -> list[dict]:
    """Tolerant read of the derived view (missing -> [])."""
    p = Path(ws) / TRIPLES_REL
    if not p.is_file():
        return []
    try:
        with p.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def q_report(ws) -> dict:
    """READ-ONLY Q report: per-(s_hash, a_arm) empirical mean + count over
    the triple bank (the issue-386 estimator arithmetic, zero behavior —
    banking visibility). Cold start = no cells. Never writes.

    #432: carries the method-family vocabulary health block
    (never-fills / dominates-all / other>20%-persistent, computed from
    (family, cell) usage by scripts/method_families.py — the action-half
    companion of the s_hash cells). Additive key: the Q arithmetic and
    the q-report/1 cells stay byte-identical. A registry the health face
    cannot read degrades to an explicit "unavailable" marker — visible,
    never silent.

    W3-T3.1 guardian KPI (issue 429): three guardian-KPI blocks rendered
    beside the method-family health block (guardian_kpi / verifier_drift
    / reject_rate — pure read faces of scripts/guardian_kpi.py, additive
    keys, zero behavior)."""
    cells: dict[tuple[str, str], list[float]] = {}
    total = 0
    for row in read_csv(ws):
        try:
            r = float(row.get("r") or 0.0)
        except (TypeError, ValueError):
            continue
        key = (str(row.get("s_hash") or ""), str(row.get("a_arm") or ""))
        cells.setdefault(key, []).append(r)
        total += 1
    # numpy adoption (issue 420 Phase 2, README rule 1): the per-cell
    # empirical mean's float reduction runs through _seq_sum — input
    # order over the cell's r stream, bit-identical to the former
    # builtin-sum loop, interpreter-stable; round(., 6) unchanged.
    out = [{"s_hash": k[0], "a_arm": k[1],
            "n": len(rs),
            "mean_r": round(_seq_sum(rs) / len(rs), 6)}
           for k, rs in sorted(cells.items())]
    doc = {"schema": Q_REPORT_SCHEMA, "cells": out, "rows": total,
           "method_family_health": _family_health_face(ws)}
    doc.update(_kpi_faces(ws))
    return doc


def _family_health_face(ws) -> dict:
    """#432: method-family health at the Q report face — pure read; any
    degradation is explicit, never a silent empty block."""
    import method_families as mf  # local: keeps module import order flat

    try:
        return mf.family_health(ws)
    except mf.RegistryError as exc:
        return {"unavailable": f"registry unreadable: {exc}"}


def _kpi_faces(ws) -> dict:
    """W3-T3.1 guardian KPI (issue 429): the guardian-KPI blocks
    (guardian triggers / verifier drift / gate reject rate) at the Q
    report face — same lazy-import + explicit-degradation posture as the
    health block."""
    import guardian_kpi as gk  # local: keeps module import order flat

    return gk.faces(ws)


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
