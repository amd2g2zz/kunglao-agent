# -*- coding: utf-8 -*-
"""marl.py — the MARL knowledge-transfer protocol (#705).

Owner ruling 2026-10-15: MARL over SMDP. Workers are LEARNING AGENTS,
not stateless tools — "一个 subagent 学会了，其它没有必要从头开始学".
Learning is project-scope (the RE domain), generalizes (never
case-specific), and never overfits (learned posteriors, never a rule
table).

This module is the three-face transfer protocol the ruling demands:

  1. **Warm-start inheritance** — lives in ``q_cells.cell_posterior``:
     the leave-one-out anchor is ``family_aggregate − local``, so a cold
     agent cell inherits its peers' mass by construction (no new
     plumbing, no forced pooling).

  2. **Negative knowledge (CLASS level)** — ``record_negative`` /
     ``negative_pools`` below. A failed tool chain records under
     ``(signature_class, agent_type, method_family)``, where the CLASS
     is a digest over the workspace's mined STRUCTURAL feature tokens —
     never the instance signature, never a case identity. The record
     lives in the WORKSPACE's own store (cross-project off: no shared
     dead-end inheritance across projects/workspaces); instances of the
     same binary at different loop phases do not collide (the class
     abstraction still scopes the record, and a same-workspace
     re-analysis of the same shape inherits its own dead ends).
     Read back as failure mass that raises the arm's β (a dead end is a
     failure pseudo-count, never a deletion — the mean need not fall for
     a cell whose own failures already sit below the anchor mean); it is
     threaded through ``sample_method_family(negative_pools=...)`` as an
     additive receipt block under the one SHRINK_CAP.

  3. **Solution broadcast (METHOD level)** — ``broadcast_solution``: a
     PROVEN claim's METHOD enters the workspace's own posterior store.
     The answer text NEVER rides the row — the ``answer`` kwarg is
     accepted and DELIBERATELY DROPPED so a careless caller cannot leak
     it through this face. Later rounds may use the broadcast as a
     prior but must still verify (verification credit ≠ solve credit).

Every write is fail-open telemetry (a store failure never breaks the
producer); every read degrades to the inert empty face with one
rate-limited warn.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from kunglao_log import warn

from rlvr import consolidated_ledger as _cl

NEG_SCHEMA = "marl-negative/1"

#: the inert class — a workspace with no mined features degrades here,
#: never a fabricated bucket (fail-open).
UNKNOWN_CLASS = "unknown"

#: the validated-escape marker row: a later solution broadcast for a
#: family cancels its standing dead ends (the suppression is a
#: REVERSIBLE bet — positive evidence lifts it, settlement-mechanical)
RESTORE_SCHEMA = "marl-negative-restore/1"

#: a context-MISMATCHED dead end degrades to this weak share of its
#: failure mass; full suppression only when the current context
#: matches the failure context (the suppression is a contextual bet)
NEGATIVE_WEAK_SHARE = 0.25

#: a DATED negative bet expires on this clock (days); undated rows
#: (pre-context legacy) never expire — their suppression stands
NEGATIVE_DECAY_DAYS = 30


def neg_store_path(ws) -> Path:
    """The workspace's negative-knowledge store — the knowledge family
    file under the workspace's own store root (issue-1004 R2c; the
    only face since the issue-1004 R3 schema cutover). Workspace-local:
    cross-project learning is off, so a
    workspace's dead ends are recorded and read inside its own
    workspace only — no shared-root inheritance across projects."""
    return _cl.family_path(ws, "knowledge")


def _class_of(ws=None, *, features=None) -> str:
    """The CLASS digest implementation (the module's private face — the
    public ``signature_class`` is a thin alias, and the parameter named
    ``signature_class`` on the read face never shadows this)."""
    try:
        if features is None:
            if ws is None:
                return UNKNOWN_CLASS
            from rlvr import feature_prior as _fp  # noqa: PLC0415 — lazy
            features = _fp.features_from_workspace(ws)
        from rlvr import feature_prior as _fp  # noqa: PLC0415 — lazy
        toks = sorted(_fp.feature_tokens(features or {}))
        if not toks:
            return UNKNOWN_CLASS
        return hashlib.sha256(
            "|".join(toks).encode("utf-8")).hexdigest()[:12]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("marl.signature_class",
             f"{type(exc).__name__}: {exc} (class={UNKNOWN_CLASS})")
        return UNKNOWN_CLASS


def signature_class(ws=None, *, features=None) -> str:
    """The CLASS-level abstraction — a stable digest over the mined
    STRUCTURAL feature tokens (feature_prior.feature_tokens), never the
    instance signature or a case identity. This is what makes negative
    knowledge generalize: two workspaces with the same structural shape
    land in the same class.

    ``features`` (an already-extracted features object) short-circuits
    the workspace extraction — the test/replay face. No mined tokens →
    the inert ``UNKNOWN_CLASS`` (fail-open, one warn)."""
    return _class_of(ws, features=features)


def _read_neg_rows(ws) -> list[dict]:
    """Tolerant read: schema-filtered rows, oldest first (the
    workspace's knowledge family read). Missing file → [], corrupt
    lines skip."""
    return [r for r in _cl.read(ws, "knowledge",
                                schema_prefix="marl-negative")
            if isinstance(r, dict)]


def _tool_chain_token(tool_chain) -> str | None:
    """The tool chain's STRUCTURAL shape (sorted tokens, pipe-joined) —
    auditable, never the raw call text (case-text must not ride the
    class-level record)."""
    if not tool_chain:
        return None
    try:
        toks = sorted({str(t).strip() for t in tool_chain if str(t).strip()})
        return "|".join(toks) or None
    except TypeError:
        return None


def read_negatives(ws=None) -> list[dict]:
    """The public tolerant read face — schema-filtered rows, oldest
    first, missing file → []. The write-back dedupe and the revocation
    scan read through here so they never re-implement the parse."""
    return _read_neg_rows(ws)


def record_negative(ws, *, method_family: str,
                    agent_type: str | None = None,
                    tool_chain=None, features=None,
                    claim_ref: str | None = None,
                    step_ref: str | None = None,
                    decay_days: int | None = NEGATIVE_DECAY_DAYS) -> dict:
    """Append one CLASS-level negative observation: this structural class
    + this approach = low success. The class rides the row (never
    re-derived at read time, so a later workspace of the same class
    inherits the dead end). ``features`` is the caller's ALREADY-MINED
    features for THIS workspace (the dispatch face holds them in hand) —
    production callers omit it and the class derives from ``ws``; the
    read face derives the same way, so record and read agree by
    construction. ``claim_ref`` / ``step_ref`` attribute the row to its
    producing claim and step when the caller knows them (only-when-
    present keys — a legacy row and an attributed row share the schema).
    ``decay_days`` stamps the row's ``decay_until`` (a negative bet is a
    DECAYING bet — old failures stop suppressing at full strength;
    None keeps the row undated, which never expires). Fail-open: an
    unwritable store yields no row and never raises."""
    from harness_common import utc_now_z  # noqa: PLC0415 — lazy
    cls = signature_class(ws, features=features)
    row = {
        "schema": NEG_SCHEMA,
        "ts": utc_now_z(),
        "signature_class": cls,
        "agent_type": str(agent_type) if agent_type else None,
        "method_family": str(method_family),
        "tool_chain": _tool_chain_token(tool_chain),
        "fails": 1,
    }
    for key, val in (("claim_ref", claim_ref), ("step_ref", step_ref)):
        if val:
            row[key] = str(val)
    if claim_ref and ws is not None:
        from rlvr.strategy_store import workspace_id_of
        row["workspace_id"] = workspace_id_of(ws)
    if decay_days is not None:
        import datetime as _dt  # noqa: PLC0415 — lazy
        row["decay_until"] = (_dt.datetime.now(_dt.timezone.utc)
                              + _dt.timedelta(days=int(decay_days))
                              ).isoformat(timespec="seconds").replace(
            "+00:00", "Z")
    appended = _cl.append(ws, "knowledge", row)
    return {"appended": bool(appended), "reason": None if appended
            else "write-failed", "signature_class": cls, "row": row}


def _restore_marks(ws) -> dict[tuple[str, str], str]:
    """The validated-escape marks: {(class, family) -> newest restore
    ts}. A restore row lands when a later solution broadcast proves the
    family's dead end wrong — every negative row the restore postdates
    stops suppressing."""
    out: dict[tuple[str, str], str] = {}
    for r in _cl.read(ws, "knowledge", schema_prefix=RESTORE_SCHEMA):
        if not isinstance(r, dict):
            continue
        key = (str(r.get("signature_class") or ""),
               str(r.get("method_family") or ""))
        prev = out.get(key)
        ts = str(r.get("ts") or "")
        if prev is None or ts > prev:
            out[key] = ts
    return out


def _row_live(row: dict, *, restores: dict, now_dt) -> bool:
    """The recoverability filters (decay + restore): False = the row no
    longer suppresses. A dated row past its ``decay_until`` has expired
    (the bet lapsed); a row a restore mark postdates was cancelled by
    later positive evidence. Undated rows never expire."""
    dec = str(row.get("decay_until") or "")
    if dec:
        import datetime as _dt  # noqa: PLC0415 — lazy
        try:
            if now_dt >= _dt.datetime.fromisoformat(
                    dec.replace("Z", "+00:00")):
                return False
        except ValueError:
            warn("marl.row_live",
                 f"malformed decay stamp {dec!r} — the row suppresses "
                 f"undated (pre-change posture)")
    key = (str(row.get("signature_class") or ""),
           str(row.get("method_family") or ""))
    rts = restores.get(key)
    if rts and str(row.get("ts") or "") <= rts:
        return False
    return True


def _row_share(row: dict, context) -> float:
    """The context-conditional strength: full mass on a slot match (or
    an unknown row slot — an unqualified dead end suppresses as it
    always did), the weak share on a mismatch (a past failure under a
    different agent / tool chain is not THIS attempt's dead end)."""
    if context is None:
        return 1.0
    ctx_agent = str(context.get("agent_type")) \
        if isinstance(context, dict) and context.get("agent_type") else None
    ctx_chain = str(context.get("tool_chain")) \
        if isinstance(context, dict) and context.get("tool_chain") else None
    share = 1.0
    ra = row.get("agent_type")
    if ra and ctx_agent is not None and str(ra) != ctx_agent:
        share = NEGATIVE_WEAK_SHARE
    rc = row.get("tool_chain")
    if rc and ctx_chain and str(rc) != ctx_chain:
        share = NEGATIVE_WEAK_SHARE
    return share


def negative_pools(ws, families, *, agent_type: str | None = None,
                   signature_class: str | None = None,
                   context=None, now=None) -> dict:
    """The read face — class-level dead ends as failure-mass pools.

    Pooled ACROSS agent types within the class (when one agent learns a
    dead end the others inherit it). ``agent_type`` is an optional
    narrowing filter, never the default. ``signature_class`` overrides
    the workspace's own class — a re-analysis of the same structural
    shape reads its own dead ends through the override face. Rows come
    from the WORKSPACE's own negative store (cross-project off).

    Recoverability (the suppression is a contextual, decaying,
    reversible bet): ``context`` is the CURRENT attempt's slots
    ({agent_type, tool_chain}) — a slot match suppresses at full mass,
    a slot mismatch degrades to the weak share; a dated row past its
    ``decay_until`` stops suppressing; a row a validated escape (a
    later solution broadcast) postdates is cancelled. ``now`` anchors
    the decay clock (the test/replay face). None ``context`` keeps the
    pre-context posture (full mass everywhere).

    Returns {family → FeaturePool(success=0.0, failure=λ·fails·share,
    rows)} — the sampler's duck type. A dead end is pure failure mass:
    it raises the cell's β (never deletes it, never collapses the arm
    to zero probability). Families without live negative rows are
    absent (a zero-mass pool is a no-op at the anchor)."""
    try:
        import datetime as _dt_mod  # noqa: PLC0415 — lazy
        now_dt = now or _dt_mod.datetime.now(_dt_mod.timezone.utc)
        cls = signature_class or (_class_of(ws)
                                  if ws is not None else UNKNOWN_CLASS)
        rows = _read_neg_rows(ws)
        restores = _restore_marks(ws) if ws is not None else {}
        wanted = set(families)
        from rlvr import meta_arms as _ma  # noqa: PLC0415 — the temper
        acc: dict[str, tuple[float, int]] = {}
        for r in rows:
            if str(r.get("signature_class") or "") != cls:
                continue
            if agent_type and str(r.get("agent_type") or "") != str(agent_type):
                continue
            fam = str(r.get("method_family") or "")
            if fam not in wanted:
                continue
            if not _row_live(r, restores=restores, now_dt=now_dt):
                continue
            share = _row_share(r, context)
            fails = r.get("fails")
            n = fails if isinstance(fails, int) and not isinstance(
                fails, bool) and fails > 0 else 1
            s, c = acc.get(fam, (0.0, 0))
            acc[fam] = (s + _ma.LAMBDA * n * share, c + 1)
        if not acc:
            return {}
        from rlvr import feature_prior as _fp  # noqa: PLC0415 — duck type
        return {fam: _fp.FeaturePool(0.0, mass, rows)
                for fam, (mass, rows) in sorted(acc.items())}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("marl.negative_pools", f"{type(exc).__name__}: {exc}")
        return {}


def suppression_strength(ws, family: str, *, agent_type: str | None = None,
                         signature_class: str | None = None,
                         context=None, now=None) -> float:
    """How strongly a family's dead ends suppress RIGHT NOW: 0.0 none /
    NEGATIVE_WEAK_SHARE weak (context mismatch only) / 1.0 full. The
    planner's tried-and-failed exclusion and any context-aware caller
    read through this face (the N-face shared check: only a LIVE
    suppression — context-matched, undecayed, unrestored — excludes).
    Same filters and recoverability semantics as ``negative_pools``."""
    try:
        import datetime as _dt_mod  # noqa: PLC0415 — lazy
        now_dt = now or _dt_mod.datetime.now(_dt_mod.timezone.utc)
        cls = signature_class or (_class_of(ws)
                                  if ws is not None else UNKNOWN_CLASS)
        rows = [r for r in _read_neg_rows(ws)
                if str(r.get("method_family") or "") == str(family)
                and str(r.get("signature_class") or "") == cls
                and (not agent_type
                     or str(r.get("agent_type") or "") == str(agent_type))]
        if not rows:
            return 0.0
        restores = _restore_marks(ws) if ws is not None else {}
        live = [r for r in rows
                if _row_live(r, restores=restores, now_dt=now_dt)]
        if not live:
            return 0.0
        if any(_row_share(r, context) >= 1.0 for r in live):
            return 1.0
        return NEGATIVE_WEAK_SHARE
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("marl.suppression_strength", f"{type(exc).__name__}: {exc}")
        return 0.0


def _restore_negatives(ws, method_family: str, *, claim: str | None) -> int:
    """Mark a family's standing dead ends RESTORED: one restore row per
    (class, family, claim) — settlement-mechanical (the broadcast IS
    the positive evidence), no new face. Idempotent per claim. Returns
    the number of rows marked."""
    cls = signature_class(ws)
    standing = [r for r in read_negatives(ws)
                if str(r.get("method_family") or "") == str(method_family)
                and str(r.get("signature_class") or "") == cls]
    if not standing:
        return 0
    source = str(claim or "broadcast")
    already = [r for r in _cl.read(ws, "knowledge",
                                   schema_prefix=RESTORE_SCHEMA)
               if str(r.get("method_family") or "") == str(method_family)
               and str(r.get("source") or "") == source]
    if already:
        return 0
    from harness_common import utc_now_z  # noqa: PLC0415 — lazy
    row = {"schema": RESTORE_SCHEMA, "ts": utc_now_z(),
           "signature_class": cls,
           "method_family": str(method_family),
           "source": source}
    return 1 if _cl.append(ws, "knowledge", row) else 0


def broadcast_solution(ws, *, method_family: str, credit,
                       agent_type: str | None = None,
                       claim: str | None = None,
                       answer: str | None = None,
                       arm_key: str | None = None,
                       feature_key: str | None = None,
                       fingerprint: str | None = None,
                       dispatch_id: str | None = None) -> dict:
    """The SOLUTION BROADCAST face: a PROVEN claim's METHOD enters the
    workspace's own posterior store so later rounds of the SAME
    analysis can warm-start from it (cross-project off — the broadcast
    no longer crosses workspaces).

    Method-only by construction: the row carries the method family, the
    proving agent, the claim ID and the credit. The optional ``answer``
    kwarg is accepted and DELIBERATELY DROPPED — the broadcast face
    cannot leak the answer even if a careless caller passes it. Other
    agents may use the broadcast as a prior but MUST still verify
    (verification credit ≠ solve credit — only solve credit updates the
    Beta). ``dispatch_id`` rides the row's provenance as the producing
    step when the caller knows it.

    Delegates to the existing guarded store write face
    (``strategy_store.append_store_row``): the holdout filter precedes
    the append and a store failure is fail-open telemetry, never a raise
    into the producer. ``answer`` is intentionally unused."""
    del answer  # method-only — the answer never rides the row
    try:
        from rlvr import strategy_store as _ss  # noqa: PLC0415 — lazy
        out = _ss.append_store_row(
            ws, method_family=method_family, status="proven",
            credit=credit, arm_key=arm_key, feature_key=feature_key,
            fingerprint=fingerprint, agent_type=agent_type,
            claim=claim, dispatch_id=dispatch_id)
        try:
            _restore_negatives(ws, str(method_family), claim=claim)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # noqa: BLE001 — restore never
            warn("marl.restore_negatives",            # the store write
                 f"{type(exc).__name__}: {exc}")
        return out
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # noqa: BLE001 — telemetry, never
        warn("marl.broadcast_solution",             # into the producer
             f"{type(exc).__name__}: {exc}")
        return {"appended": False, "reason": f"error:{type(exc).__name__}"}
