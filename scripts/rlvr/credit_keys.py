# -*- coding: utf-8 -*-
"""credit_keys.py — the single-point credit-key factory.

One entity (the dispatch/rollout) used to carry a different learning
key on every face: the settlement ledger signals carried no key at all
(the triples extractor joined a telemetry file by claim id and mostly
missed), the learner read keyed cells at a live snapshot hash while the
bank keyed them at the task-open frozen signature, and the warm store
counted rows the fold itself refuses. The factory is the ONE join:

  - ``dispatch_row_key(ws, dispatch_id)``  resolve the cell address a
    dispatch opened (pending dispatch row first, banked settlement
    fallback, dispatch-ledger id resolution in between) — the SAME
    address the settlement bank uses. ``None`` is the honest gap: no
    dispatch row, never a fabricated key.
  - ``key_signals(key, ts)``  the two additive ledger signals that ride
    the key onto a settlement row (``arm_key`` + ``method_choices``),
    with an explicit ``arm_key``/``arm_key_none_reason`` witness pair
    for the ledger lint.
  - ``learner_draw(...)``  the production sampler entry: the draw runs
    at ``rlvr.state.scenario_signature(ws)`` (the SAME learning key the
    dispatch write side uses) with the envelope's arm context, so the
    propensity and the candidate cells address the keyed cell the bank
    wrote.

Contract shapes are pydantic strict models at the factory boundary
(``strict=True, extra="forbid"``): a malformed key doc is a loud
factory error, never a silent foreign key. Validation lives at this
boundary only — the fold's hot loop stays bare dicts.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from kunglao_log import warn  # canonical warn: ONE implementation

from rlvr import q_cells


# ------------------------------------------------------- contract shapes

class DispatchRowKey(BaseModel):
    """The cell address one dispatch opened (the factory's join
    result). ``arm_key`` is None only on the legacy unkeyed gap (the
    loud counter, never a fabricated bucket)."""
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    signature_hash: str = Field(min_length=4)
    method_family: str = Field(min_length=1)
    arm_key: str | None = Field(default=None, min_length=1)
    fingerprint: str | None = None
    recipe_id: str | None = None
    recipe_propensity: float | None = None
    recipe_source: str | None = None
    sampled_family: str | None = None
    candidates: tuple[str, ...] = ()


class WarmExclusion(BaseModel):
    """One warm-store row refused as learning value, with the reason
    named (the exclusion is reported, never silently clamped)."""
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    arm_key: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class SettlementKeyWitness(BaseModel):
    """The settlement doc's explicit key witness: the joined key, or the
    explicit none-reason (``no-dispatch-row``). Both absent is the
    legacy row shape."""
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    arm_key: str | None = Field(default=None, min_length=1)
    arm_key_none_reason: str | None = None


# ------------------------------------------------------------ the join

def dispatch_row_key(ws: str | Path, dispatch_id: str) -> DispatchRowKey | None:
    """The ONE key join: the latest pending dispatch row carrying this
    identity (claim id or dispatch id), else the dispatch-ledger
    resolved id, else the banked settlement/amendment row's own key.
    Returns None (the honest gap) when no row carries the identity —
    the caller rides the explicit none-witness, never a fabricated
    key. Fail-open: an unreadable log is the honest gap with one warn
    (telemetry never breaks settlement)."""
    did = str(dispatch_id or "").strip()
    if not did:
        return None
    try:
        match = q_cells._match_pending_dispatch(ws, did) \
            or _resolved_did_match(ws, did) \
            or q_cells._match_banked_row(ws, did)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never settlement
        warn("credit_keys.dispatch_row_key",
             f"{type(exc).__name__}: {exc} — key join unresolved")
        return None
    if match is None:
        return None
    candidates = _candidate_families(match)
    return DispatchRowKey(
        signature_hash=str(match.get("signature_hash") or ""),
        method_family=str(match.get("method_family") or ""),
        arm_key=str(match["arm_key"]) if match.get("arm_key") else None,
        fingerprint=str(match["fingerprint"])
        if match.get("fingerprint") else None,
        recipe_id=str(match["recipe_id"])
        if match.get("recipe_id") else None,
        recipe_propensity=(float(match["recipe_propensity"])
                           if isinstance(match.get("recipe_propensity"),
                                         (int, float))
                           and not isinstance(match.get("recipe_propensity"),
                                              bool) else None),
        recipe_source=str(match["recipe_source"])
        if match.get("recipe_source") else None,
        sampled_family=str(match["sampled_family"])
        if match.get("sampled_family") else None,
        candidates=candidates)


def _resolved_did_match(ws, did: str):
    """The dispatch-ledger id hop (claim id -> real dispatch id), the
    same face the scalar bank uses; fail-open to no-match."""
    try:
        import claims_store  # noqa: PLC0415 — lazy sibling
        led = claims_store.latest_committed_dispatch(ws, did)
        if led:
            resolved = str(led.get("dispatch_id") or "")
            if resolved and resolved != did:
                return q_cells._match_pending_dispatch(ws, resolved)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never settlement
        warn("credit_keys.resolved_did",
             f"{type(exc).__name__}: {exc} — id resolve failed")
    return None


def _candidate_families(match: dict) -> tuple[str, ...]:
    """The dispatch's sampler choice set (the usage triple's candidate
    dict keys, deterministic order) — the ``method_choices`` signal
    value."""
    candidates = match.get("candidates")
    if not isinstance(candidates, dict):
        return ()
    return tuple(sorted(str(fam) for fam in candidates))


# ------------------------------------------------- the signal builders

def key_signals(key: DispatchRowKey | None, ts: str) -> list[dict]:
    """The two additive ledger signals that ride the joined key onto a
    settlement row (``arm_key`` + ``method_choices``). None (the join
    missed) or an unkeyed join returns [] — the explicit none-witness
    rides the settlement doc instead, never a fabricated key signal."""
    if key is None:
        return []
    witness = SettlementKeyWitness(
        arm_key=key.arm_key,
        arm_key_none_reason=("no-dispatch-row"
                             if not key.arm_key else None))
    signals: list[dict] = []
    if witness.arm_key:
        signals.append({"type": "arm_key",
                        "source": "scalar_settlement",
                        "value": witness.arm_key, "ts": ts})
    if key.candidates:
        signals.append({"type": "method_choices",
                        "source": "scalar_settlement",
                        "value": list(key.candidates), "ts": ts})
    return signals


def settlement_witness(key: DispatchRowKey | None) -> dict:
    """The settlement doc's witness pair for a joined key (or the
    explicit none pair when the join missed) — the lint's carriage
    contract: the witness rides EVERY new settlement row, so a row
    whose dispatch carried a key can never silently lose it."""
    if key is None:
        doc = SettlementKeyWitness(arm_key=None,
                                   arm_key_none_reason="no-dispatch-row")
    elif key.arm_key:
        doc = SettlementKeyWitness(arm_key=key.arm_key)
    else:
        doc = SettlementKeyWitness(arm_key=None,
                                   arm_key_none_reason="no-dispatch-row")
    out: dict[str, Any] = {"arm_key": doc.arm_key}
    if doc.arm_key_none_reason:
        out["arm_key_none_reason"] = doc.arm_key_none_reason
    return out


# ------------------------------------------------- the learner read key

def learner_draw(ws: str | Path, candidates_with_llm_prior, *,
                 arm_context: dict | None = None) -> dict | None:
    """THE production sampler entry: one DTS draw at the scenario
    signature (``rlvr.state.scenario_signature`` — the SAME learning
    key the dispatch write side keys its rows with, so the draw's
    candidate cells and the propensity that lands on them address the
    keyed cell the bank wrote). None = the caller's contract (an empty
    prior draws nothing). The draw rides the workspace's continuous
    decision stream (two draws in the same round never replay)."""
    from rlvr import dts_stream  # noqa: PLC0415 — lazy stream leaf
    from rlvr import state as _state  # noqa: PLC0415 — lazy key face
    sig = _state.scenario_signature(ws)
    return q_cells.sample_method_family(
        sig, candidates_with_llm_prior, q_cells.JSONLQStore(ws),
        rng=dts_stream.decision_draw(ws).rng,
        arm_context=arm_context)
