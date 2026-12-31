# -*- coding: utf-8 -*-
"""crystallize.py — the settlement writes knowledge back.

The transfer protocol's read faces are wired at the sampler and the
planner; the write face lives here. A settled step is the moment the
evidence is freshest: the claim's method (and tool chain) is on record
in the usage log, the outcome is known, and the step's credit is just
banked. This module turns that context into the two derived
discriminants the shared stores carry — the class-level dead end and
the method broadcast — with the provenance that lets a later settlement
correction revoke them.

Posture: pure derivation over settled facts. An honest gap (no usage
row, no banked credit, no certified answer) writes nothing; a store
failure is fail-open telemetry into the caller's receipt, never a raise
into the settlement. The derived stores are caches — the evidence of
record stays in the step/transition ledgers — so the family store's
revocation is an atomic rewrite. The ``revocation/1`` row a revoke
records is not a second store of record: it is the durable record the
one-time ledger retire reconciles a pre-move rel against, so a row
revoked before the migration is dropped instead of migrated back as
live.
"""
from __future__ import annotations

import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import warn

#: the dispatch-failure vocabulary — a step settling here declares its
#: method a dead end for this structural class. Mirrors the hooks-side
#: DISPATCH_FAILURE_STATUSES (worker_budget_sinks) — the same three
#: words, owned per tree (a scripts→hooks import would wire the wrong
#: direction).
FAIL_OUTCOMES = frozenset({"blocked", "failed", "error"})


def resolve_method(ws, claim: str) -> dict | None:
    """The claim's declared method from its LAST dispatch observation
    row: {family, tools}. None when the claim never dispatched (the
    honest gap — no fabricated method). #804 usage merge: the former
    usage-log read projects the consolidated substrate."""
    try:
        from rlvr import q_cells  # noqa: PLC0415 — lazy
        return q_cells.dispatch_method(ws, str(claim or ""))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # fail-open, loud
        warn("crystallize.resolve_method",
             f"{type(exc).__name__}: {exc}")
        return None


def _negative_duplicate(ws, claim: str, family: str) -> bool:
    """The replay wall: one negative per (claim, family). A q_cells
    settlement row with negative credit at the claim's own key is the
    dead end of record — a replayed settlement dedupes against it."""
    from rlvr import q_cells  # noqa: PLC0415 — lazy
    for row in q_cells.settlement_rows(ws):
        if (str(row.get("claim") or "") == claim
                and isinstance(row.get("credit"), (int, float))
                and float(row["credit"]) < 0.0
                and q_cells.family_of_action(
                    str(row.get("arm_key") or "")) == family):
            return True
    return False


def _broadcast_duplicate(ws, claim: str, family: str) -> bool:
    """ONE broadcast per (claim, family) — the discriminant is the
    claim's method, so a later certified step on the same claim is a
    duplicate, never fresh prior mass (a per-step key would let an
    N-step claim warm a sibling workspace N times over). POPULATION:
    the store read is the BANK face only (the credit-kind-marked ws
    credit series is excluded), so a bridged round credit can never
    suppress the solution broadcast — exactly what the pre-move file
    held. The read is the WORKSPACE's own store (cross-project off)."""
    from rlvr import posterior_bank  # noqa: PLC0415
    for row in posterior_bank.PosteriorBank(ws).load_rows():
        if (str(row.get("claim") or "") == claim
                and str(row.get("method_family") or "") == family):
            return True
    return False


def crystallize_settlement(ws, *, claim: str, step_id: str,
                           outcome: str,
                           step_credit: float | None = None) -> dict:
    """One settled step → the derived discriminants it earns.

    A dispatch-failure outcome records ONE scenario-keyed dead-end step
    reward (full failure, r=-1) attributed to the claim — deduped per
    (claim, family), so a replayed settlement writes nothing. A
    completed step broadcasts its method only when the settle banked a
    step credit AND the substrate reports a certified answer (the
    cross-task face consumes only positive credits — an unbacked
    broadcast would be an unconsumable row). Returns {negative,
    broadcast, reason}; ``reason`` names the honest gap when nothing
    was written."""
    out = {"negative": False, "broadcast": False, "reason": None}
    try:
        from rlvr import q_cells  # noqa: PLC0415
        from rlvr import state as _state  # noqa: PLC0415
        method = resolve_method(ws, claim)
        if method is None:
            return dict(out, reason="no-method")
        family = method["family"]
        outcome_norm = str(outcome or "").strip().lower()
        if outcome_norm in FAIL_OUTCOMES:
            if _negative_duplicate(ws, str(claim), family):
                return dict(out, reason="duplicate")
            row = q_cells.observe_step_reward(
                ws, _state.scenario_signature(ws), family, -1.0,
                claim=str(claim), dispatch_id=str(step_id))
            return dict(out, negative=bool(row.get("appended")),
                        reason=None if row.get("appended")
                        else "write-failed")
        if outcome_norm != "completed":
            return dict(out, reason="not-a-settlement")
        if step_credit is None or float(step_credit) <= 0.0:
            return dict(out, reason="no-credit")
        # a completed settlement with positive credit is the
        # certification face that remains
        if _broadcast_duplicate(ws, str(claim), family):
            return dict(out, reason="duplicate")
        from rlvr import posterior_bank as _pb  # noqa: PLC0415
        rec = _pb.PosteriorBank(ws).append_store_row(
            method_family=family, status="proven", credit=float(step_credit),
            claim=str(claim), dispatch_id=str(step_id))
        return dict(out, broadcast=bool(rec.get("appended")),
                    reason=None if rec.get("appended")
                    else "write-failed")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        # never the settlement
        warn("crystallize.settlement", f"{type(exc).__name__}: {exc}")
        return dict(out, reason=f"error:{type(exc).__name__}")


def knowledge_lines(path):
    """Missing sources are empty. Other I/O errors must reach reconciliation."""
    try:
        return path.read_bytes().splitlines(keepends=True)
    except FileNotFoundError:
        return []


def _rewrite_without(path: Path, drop) -> int:
    """Atomically rewrite one JSONL store without the dropped rows.
    Surviving lines keep their exact bytes, including blank separators;
    the file ends with a newline, so a later append never glues onto the
    last survivor.
    Returns the removed count; a zero-removal rewrite never touches the
    file. The write rides the canonical atomic face (writer-unique tmp,
    failed writes unlink their tmp, parents created)."""
    import json
    lines = knowledge_lines(path)
    kept: list[bytes] = []
    removed = 0
    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            kept.append(line)   # unparseable — survive untouched
            continue
        if isinstance(row, dict) and drop(row):
            removed += 1
            continue
        kept.append(line)
    if removed:
        if not kept:
            try:
                path.unlink()
            except OSError as exc:
                warn("crystallize.rewrite",
                     f"{type(exc).__name__}: {exc}")
                return 0
            return removed
        data = b"".join(kept)
        if not data.endswith(b"\n"):
            # the next append must start on its own line
            data += b"\n"
        try:
            from _common import atomic_write_bytes  # noqa: PLC0415 — lazy
            atomic_write_bytes(path, data, unique=True)
        except OSError as exc:
            warn("crystallize.rewrite", f"{type(exc).__name__}: {exc}")
            return 0
    return removed


def knowledge_paths(ws):
    """The one knowledge face an attributed row can live in: the family
    file. The pre-move rels belong to the retire CLI alone — every
    production read/write face is family-only after the cutover."""
    from rlvr import consolidated_ledger as _cl
    return (_cl.family_path(ws, "knowledge"),)


def derived_claim(row):
    """Return the originating claim field for a supported derived row."""
    from rlvr import posterior_bank
    if row.get("schema") == posterior_bank.PosteriorBank.SCHEMA \
            and not row.get("credit_kind"):
        claim = row.get("claim")
    else:
        return None
    return claim if isinstance(claim, str) else None


def _revocation_recorded(ws, claim: str, mine: str) -> bool:
    """Whether the durable revocation record already exists — the
    tombstone is one row per (workspace, claim): a retried revoke reuses
    it instead of duplicating the audit row."""
    from rlvr import consolidated_ledger as _cl
    return any(
        row.get("workspace_id") == mine and row.get("claim") == claim
        for row in _cl.read(ws, "knowledge",
                            schema_prefix=_cl.REVOCATION_SCHEMA))


def revoke_claim(ws, claim: str) -> dict:
    """Remove only derived knowledge bound to this workspace and claim.

    The ``revocation/1`` tombstone is written FIRST, inside the same
    family lock as the rewrite: a revocation that lands before the
    one-time ledger retire leaves the pre-move rels untouched (every
    production face is family-only), so the durable record is what the
    retire reconciles the migrated rows against. A tombstone that
    cannot be written SKIPS the rewrite — rows are never dropped
    without a record; the caller's retry face re-attempts while the
    rows still match."""
    from rlvr import consolidated_ledger as _cl
    from rlvr import posterior_bank as _ids  # noqa: PLC0415 — the id face
    cid = str(claim or "").strip()
    if not cid:
        return {"negatives_removed": 0, "broadcasts_removed": 0}
    mine = _cl.workspace_id_of(ws)

    def owned(row, schema):
        return (row.get("schema") == schema and row.get("workspace_id") == mine
                and derived_claim(row) == cid)

    removed_neg = 0
    removed_bcast = 0
    with _cl.family_lock(ws, "knowledge"):
        if not _revocation_recorded(ws, cid, mine):
            from harness_common import utc_now_z  # noqa: PLC0415 — lazy
            if not _cl.append_locked(ws, "knowledge", {
                    "schema": _cl.REVOCATION_SCHEMA,
                    "ts": utc_now_z(),
                    "workspace_id": mine,
                    "claim": cid,
            }):
                warn("crystallize.revoke",
                     f"claim {cid}: the revocation tombstone was not "
                     f"recorded — the rewrite is skipped (no drop "
                     f"without a record)")
                return {"negatives_removed": 0, "broadcasts_removed": 0}
        for path in knowledge_paths(ws):
            schema = _ids.PosteriorBank.SCHEMA
            removed_bcast += _rewrite_without(
                path, lambda row: owned(row, schema))
    if removed_neg or removed_bcast:
        warn("crystallize.revoke",
             f"claim {cid}: {removed_neg} negative(s), "
             f"{removed_bcast} broadcast(s) revoked")
    return {"negatives_removed": removed_neg,
            "broadcasts_removed": removed_bcast}
