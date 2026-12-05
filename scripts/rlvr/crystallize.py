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
record stays in the step/transition ledgers — so revocation is an
atomic rewrite, not a tombstone.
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

#: the register's decisive failure statuses — a claim the amendment flow
#: flipped to one of these never re-broadcasts, whatever the facts index
#: still says (the resurrection wall). Same set as the pair-amendment
#: face's CASE_FAIL_STATUSES in settle_round_credit.
REGISTER_FAIL = frozenset({"REFUTED", "NEGATIVE"})


def resolve_method(ws, claim: str) -> dict | None:
    """The claim's declared method from its LAST dispatch observation
    row: {family, tools}. None when the claim never dispatched (the
    honest gap — no fabricated method). #804 usage merge: the former
    usage-log read projects the consolidated substrate."""
    try:
        from rlvr import q_cells  # noqa: PLC0415 — lazy
        return q_cells.dispatch_method(ws, str(claim or ""))
    except Exception as exc:  # noqa: BLE001 — fail-open, loud
        warn("crystallize.resolve_method",
             f"{type(exc).__name__}: {exc}")
        return None


def _negative_duplicate(ws, claim: str, step_id: str, family: str) -> bool:
    """The replay wall: one negative per (class, family, claim, step)."""
    from rlvr import marl as _marl
    cls = _marl.signature_class(ws)
    for row in _marl.read_negatives(ws):
        if (str(row.get("signature_class") or "") == cls
                and str(row.get("method_family") or "") == family
                and str(row.get("claim_ref") or "") == claim
                and str(row.get("step_ref") or "") == step_id):
            return True
    return False


def _broadcast_duplicate(ws, claim: str, family: str) -> bool:
    """ONE broadcast per (claim, family) — the discriminant is the
    claim's method, so a later certified step on the same claim is a
    duplicate, never fresh prior mass (a per-step key would let an
    N-step claim warm a sibling workspace N times over). POPULATION
    (issue-1004 R2c review fix): the store read is the BANK face only
    (``load_rows`` excludes the breaker's credit-kind-marked ws credit
    series), so a bridged round credit can never suppress the solution
    broadcast — exactly what the pre-move file held. The read is the
    WORKSPACE's own store (cross-project off)."""
    from rlvr import strategy_store as _ss
    for row in _ss.load_rows(ws):
        if (str(row.get("claim") or "") == claim
                and str(row.get("method_family") or "") == family):
            return True
    return False


#: the step_ref token of the CLAIM-TERMINAL negative: the claim itself
#: (not any single dispatch step) is the dead end when its decisive
#: settlement is a register failure.
CLAIM_TERMINAL_STEP_REF = "claim-terminal"


def crystallize_claim_terminal(ws, claim: str, status: str) -> dict:
    """The claim-terminal negative-knowledge face: a claim resolving to
    a decisive register failure (REFUTED / NEGATIVE) records ONE
    class-level dead end attributed to the claim (the pools the sampler
    reads — a later round of the same structural shape inherits the
    dead end). Replay-safe: deduped per (class, family, claim,
    claim-terminal). An honest gap writes nothing (a claim that never
    dispatched has no method family to condemn — no fabricated dead
    end). Fail-open telemetry: a store fault never reaches the
    settlement."""
    out = {"negative": False, "reason": None}
    try:
        from rlvr import marl as _marl
        if str(status or "").strip().upper() not in REGISTER_FAIL:
            return dict(out, reason="not-a-negative-settlement")
        method = resolve_method(ws, claim)
        if method is None:
            return dict(out, reason="no-method")
        family = method["family"]
        if _negative_duplicate(ws, str(claim), CLAIM_TERMINAL_STEP_REF,
                               family):
            return dict(out, reason="duplicate")
        rec = _marl.record_negative(
            ws, method_family=family,
            tool_chain=method.get("tools") or None,
            claim_ref=str(claim), step_ref=CLAIM_TERMINAL_STEP_REF)
        if rec.get("appended"):
            try:  # the dead-end event face (the loop's bookkeeping sees it)
                import event_loop
                event_loop._emit_quiet(ws, "negative.recorded",
                                       {"family": str(family),
                                        "claim": str(claim)},
                                       log_actor="event_loop",
                                       log_action="info")
            except Exception as exc:  # noqa: BLE001 — telemetry, loud
                warn("crystallize.negative_emit",
                     f"{type(exc).__name__}: {exc}")
        return dict(out, negative=bool(rec.get("appended")),
                    reason=None if rec.get("appended") else "write-failed")
    except Exception as exc:  # noqa: BLE001 — never the settlement
        warn("crystallize.claim_terminal",
             f"{type(exc).__name__}: {exc}")
        return dict(out, reason="face-fault")


def crystallize_settlement(ws, *, claim: str, step_id: str,
                           outcome: str,
                           step_credit: float | None = None) -> dict:
    """One settled step → the derived discriminants it earns.

    A dispatch-failure outcome records ONE class-level negative
    attributed to (claim, step) — deduped, so a replayed settlement
    writes nothing. A completed step broadcasts its method only when
    the settle banked a step credit AND the substrate reports a
    certified answer (the cross-task face consumes only positive
    credits — an unbacked broadcast would be an unconsumable row).
    Returns {negative, broadcast, reason}; ``reason`` names the honest
    gap when nothing was written."""
    from rlvr import l1_planner as _l1
    from rlvr import marl as _marl
    out = {"negative": False, "broadcast": False, "reason": None}
    try:
        method = resolve_method(ws, claim)
        if method is None:
            return dict(out, reason="no-method")
        family = method["family"]
        outcome_norm = str(outcome or "").strip().lower()
        if outcome_norm in FAIL_OUTCOMES:
            if _negative_duplicate(ws, str(claim), str(step_id), family):
                return dict(out, reason="duplicate")
            rec = _marl.record_negative(
                ws, method_family=family,
                tool_chain=method.get("tools") or None,
                claim_ref=str(claim), step_ref=str(step_id))
            return dict(out, negative=bool(rec.get("appended")),
                        reason=None if rec.get("appended")
                        else "write-failed")
        if outcome_norm != "completed":
            return dict(out, reason="not-a-settlement")
        if step_credit is None or float(step_credit) <= 0.0:
            return dict(out, reason="no-credit")
        try:
            kc = _l1.knowledge_query(ws, claim)
            certified = (kc.get("answer_strength")
                         == _l1.CERTIFIED_STRENGTH)
            flipped = any(
                f.get("source") == "register"
                and str(f.get("status") or "").upper() in REGISTER_FAIL
                for f in kc.get("faces") or [])
            if flipped:
                certified = False
        except Exception as exc:  # noqa: BLE001 — one face never the write
            warn("crystallize.certified_check",
                 f"{type(exc).__name__}: {exc}")
            certified = False
        if not certified:
            return dict(out, reason="not-certified")
        if _broadcast_duplicate(ws, str(claim), family):
            return dict(out, reason="duplicate")
        rec = _marl.broadcast_solution(
            ws, method_family=family, credit=float(step_credit),
            claim=str(claim), dispatch_id=str(step_id))
        return dict(out, broadcast=bool(rec.get("appended")),
                    reason=None if rec.get("appended")
                    else "write-failed")
    except Exception as exc:  # noqa: BLE001 — never the settlement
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
    """Live and pre-move sources in which an attributed row can survive."""
    from rlvr import consolidated_ledger as _cl
    import consolidate_ledgers

    rels = consolidate_ledgers.LEGACY_SOURCES.get("knowledge", {})
    paths = [_cl.family_path(ws, "knowledge")]
    paths.extend(_cl.legacy_path(ws, "knowledge", rel) for rel in rels)
    return tuple(dict.fromkeys(paths))


def derived_claim(row):
    """Return the originating claim field for a supported derived row."""
    from rlvr import marl, strategy_store
    if row.get("schema") == marl.NEG_SCHEMA:
        claim = row.get("claim_ref")
    elif row.get("schema") == strategy_store.STORE_SCHEMA and not row.get("credit_kind"):
        claim = row.get("claim")
    else:
        return None
    return claim if isinstance(claim, str) else None


def revoke_claim(ws, claim: str) -> dict:
    """Remove only derived knowledge bound to this workspace and claim."""
    from rlvr import consolidated_ledger as _cl
    from rlvr import strategy_store as _ids  # noqa: PLC0415 — the id face
    cid = str(claim or "").strip()
    if not cid:
        return {"negatives_removed": 0, "broadcasts_removed": 0}
    mine = _ids.workspace_id_of(ws)

    def owned(row, schema):
        return (row.get("schema") == schema and row.get("workspace_id") == mine
                and derived_claim(row) == cid)

    removed_neg = removed_bcast = 0
    with _cl.family_lock(ws, "knowledge"):
        for path in knowledge_paths(ws):
            removed_neg += _rewrite_without(path, lambda row: owned(row, "marl-negative/1"))
            removed_bcast += _rewrite_without(path, lambda row: owned(row, _ids.STORE_SCHEMA))
    if removed_neg or removed_bcast:
        warn("crystallize.revoke",
             f"claim {cid}: {removed_neg} negative(s), "
             f"{removed_bcast} broadcast(s) revoked")
    return {"negatives_removed": removed_neg,
            "broadcasts_removed": removed_bcast}
