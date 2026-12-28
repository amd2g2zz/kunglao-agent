#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""strategy_store.py — the REAL compose store adapter (kernel W2-T4 seam,
issue 462 W3).

compose.py sees the learned state only through the ``StrategyStore``
protocol (method_lead / decayed_weight / cell_count). Until this module
the protocol had NO implementation: ``load_store`` imported a
nonexistent ``rlvr.posteriors.PosteriorsStore`` and silently degraded to
``IdentityStore`` — no lead, unit decay weights, no cell population — so
even library use of compose yielded zero learned content. This adapter
points the seam at the faces that actually landed (#428 posterior store,
#429 §4 q_cells, #420 ledger):

  - ``method_lead(fp)``  DTS call site 2 THROUGH the compose single-point
    (the q_cells docstring's "compose is the sole consumer of the
    sampler"): the candidate set is the workspace's measured proposal
    channel (families the LLM actually declared — q-cell dispatch rows +
    settled-ledger ``method_family`` signals), P_LLM = the family's
    proposal share; the draw reweights by the γ-discounted shrunk cell
    posterior (``q_cells.sample_method_family``). Day one the posteriors
    are the wide Beta(1,1) and the selection degenerates to the pure
    proposal prior — Q is the learned ADJUSTMENT, it never overrides the
    proposal channel (#429 §8 day-one ruling). rng =
    ``q_cells.q_cells_seed_state(ws)`` — the sample moves when evidence
    moves or the round advances, never on a wall clock (#251). No
    candidates (no declaration ever recorded) -> None: honest silence,
    the cold-start posture, never a fabricated lead.

  - ``decayed_weight(row_id)``  the γ-linked retrieval weight for a
    card's backing row: the settled stream replayed in input order under
    the shipped DTS default schedule, ``weight_i = Π_{k>i} γ_k`` (the
    no-peeking recurrence — the same shape as the q_cells fold). A row
    outside the settled stream keeps the unit weight (no invented decay).

  - ``cell_count(fp)``  the state-conditioned evidence population: rows
    in the q-cell log at THIS signature (credits + pending). While the
    spine has recorded nothing at all the workspace has no cell data, and
    the seam returns None — compose's documented fallback to the settled
    ledger total (the pre-spine evidence base, IdentityStore semantics).

Failure posture: compose is the decision single-point — the seam
FAILS LOUDLY on a broken construction (never a silent fake policy).
Store READS ride the documented q_cells store protocol: a corrupt
posterior bank degrades to the tolerant JSONL face with one rate-
limited warn (the store's own fail-open read contract), and the
learned values derived from it are pure deterministic reads of
whatever rows survive.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation

from rlvr import consolidated_ledger as _cl
from rlvr import learning_seal as _seal  # #799: the seal
from rlvr import ledger as rl
from rlvr import posteriors as dts
from rlvr import q_cells
from rlvr.compose import method_family_of_row  # the settled-row face

# --------------------------------------------------------------------------
# the posterior store (#545, WS2) — append-only JSONL, keyed
# (family, arm_key, feature_key, fingerprint), living in the knowledge
# family file (``knowledge-store.jsonl``, issue-1004 R2c) under the
# WORKSPACE-LOCAL store root (``<ws>/runs/posterior``, the owner ruling
# keeps every learning store inside its workspace — no
# cross-project carry-in, no shared-root read). The store file is
# workspace data: this module only ever READS eval/v1/split.yaml (the
# holdout firewall's filter face), never writes anything under eval/.
#
# Write face: the e2e settlement hook (e2e/checkpoints._settle_dispatch_outcome)
# appends one row per settled dispatch — holdout-filtered BEFORE append,
# sealed BEFORE the family append, fail-open telemetry (a store failure
# never breaks settlement).
# Read face: ``warm_pools`` — cross-task rows enter ONLY as
# LAMBDA-tempered anchor mass through the sampler's existing pool face
# (q_cells.cell_posterior's warm_pool), NEVER as a local-cell write; the
# per-workspace q-cell log stays authoritative for local cells.
# Firewall: eval_split_lint hard-fails any holdout unit-id reaching the
# store rows (the write-face filter is the first gate, the lint the
# second — defense in depth; the lint's schema-aware face scans the
# family file).

STORE_SCHEMA = "posterior-store/1"
#: the knowledge family file (``consolidated_ledger.family_path``) under
#: THIS module's root — the root single source is ``store_root``
STORE_ENV = "KUNGLAO_POSTERIOR_STORE"
#: the workspace-local store root rel (store_root(ws) resolves here;
#: rel-based faces — source_reliability, the devkit ``@knowledge/``
#: ledger prefix — resolve their files under this dir)
WS_STORE_REL = "runs/posterior"

#: the refutation fold's store arm (its rows ride the same keyed store —
#: the verify stream — and are never method proposals).
#: The fallback candidate channel excludes them by arm key; the
#: registered-vocabulary intersect is the second wall. The literal
#: mirrors rlvr.refutation_fold.STORE_ARM (pinned equal by test).
_REFUTATION_ARM = "refutation"


def _inside(child: Path, parent: Path) -> bool:
    """Whether ``child`` is ``parent`` itself or lives under it
    (both real-path resolved; non-existent tails resolve lexically)."""
    c = child.expanduser().resolve()
    p = parent.expanduser().resolve()
    return c == p or p in c.parents


def store_root(ws) -> Path:
    """The store root — resolves INSIDE the workspace
    (``<ws>/runs/posterior``). The declared switch override
    (KUNGLAO_POSTERIOR_STORE) is honored ONLY when it points inside the
    workspace (an eval arm relocating the store deeper within its own
    staged workspace); an override outside the workspace is REFUSED
    loud — the owner ruling keeps every learning store
    workspace-local, so a run can never read or write another
    project's memory — and the workspace-local default is used
    instead (nothing is touched at the refused path)."""
    import runtime_switches  # noqa: PLC0415 — leaf face, import-light
    ws_root = Path(ws).expanduser().resolve()
    default = ws_root / WS_STORE_REL
    env = runtime_switches.get_str(STORE_ENV).strip()
    if env:
        override = Path(env).expanduser()
        if _inside(override, ws_root):
            return override.resolve()
        warn("strategy_store.store_root",
             f"{STORE_ENV}={env} points outside workspace {ws_root} — "
             f"refused (cross-project learning is off, every learning "
             f"store must resolve inside the workspace); using {default}")
    resolved_default = default.resolve()
    if not _inside(resolved_default, ws_root):
        raise ValueError(
            f"{default} resolves outside workspace {ws_root} (a symlink "
            f"may be planted at the store root) — refused: every "
            f"learning store must resolve inside the workspace")
    return resolved_default


def workspace_id_of(ws) -> str:
    """The cross-task identity of a workspace: a digest over the
    resolved absolute path (stable across the workspace's lifetime,
    same-named workspaces in different parents never collide — the
    former ``Path(ws).name`` identity aliased them). Same length
    convention as the feature key (12 hex)."""
    return hashlib.sha256(
        str(Path(ws).expanduser().resolve()).encode("utf-8")).hexdigest()[:12]


def holdout_unit_ids() -> set[str]:
    """The holdout unit-ids from eval/v1/split.yaml (READ-ONLY — the
    never-write wall). Fail-open to an EMPTY filter with a loud warn:
    a broken filter read can never block settlement, and the lint face
    (eval_split_lint) remains the enforcement wall."""
    try:
        p = Path(__file__).resolve().parents[2] / "eval" / "v1" \
            / "split.yaml"
        doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        hold = doc.get("holdout") or {}
        ids = list(hold.get("interpolation") or []) \
            + list(hold.get("extrapolation") or [])
        return {str(u).lower() for u in ids if u}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, yaml.YAMLError) as exc:  # fail-open, loud
        warn("strategy_store.holdout_ids",
             f"split.yaml unreadable ({type(exc).__name__}: {exc}) — "
             f"holdout filter empty; eval_split_lint stays the wall")
        return set()


def feature_key_of(ws) -> str:
    """The workspace's FEATURE key (feature-keyed, never identity-keyed
    — the #518 rule): a stable digest over the mined feature tokens.
    Fail-open to the inert "none" (a broken miner never blocks
    settlement)."""
    try:
        from rlvr import feature_prior as _fp  # noqa: PLC0415
        feats = _fp.features_from_workspace(ws)
        toks = sorted(_fp.feature_tokens(feats or {}))
        if not toks:
            return "none"
        return hashlib.sha256(
            "|".join(toks).encode("utf-8")).hexdigest()[:12]
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("strategy_store.feature_key",
             f"{type(exc).__name__}: {exc} (feature_key=none)")
        return "none"


def _holdout_hit(row: dict) -> str | None:
    """The firewall predicate — the holdout unit-id a row's serialized
    form carries, or None (the holdout filter, shared by both append
    faces; the same predicate eval_split_lint enforces)."""
    payload = json.dumps(row, ensure_ascii=False).lower()
    return next((u for u in sorted(holdout_unit_ids())
                 if u in payload), None)


def append_row(ws, row: dict) -> dict:
    """Filter-and-append one store row. THE HOLDOUT FILTER PRECEDES THE
    APPEND: any row whose serialized form carries a holdout unit-id is
    refused with a loud warn (the same predicate eval_split_lint
    enforces — belt and suspenders). The row rides the workspace's
    knowledge family file (issue-1004 R2c) — the seal (``sign_row``)
    precedes the family append, unchanged from the pre-move write face.
    A workspace-less call cannot resolve a store (cross-project off)
    and fails-open telemetry: nothing appended, one warn.
    Fail-open telemetry: a store failure never breaks settlement."""
    try:
        hit = _holdout_hit(row)
        if hit is not None:
            warn("strategy_store.append_row",
                 f"holdout unit-id {hit!r} refused — the firewall "
                 f"filter precedes the append")
            return {"appended": False, "reason": f"holdout-filter:{hit}"}
        if ws is None:
            warn("strategy_store.append_row",
                 "no workspace — a store row cannot be written outside "
                 "a workspace (cross-project learning is off)")
            return {"appended": False, "reason": "no-workspace"}
        ok = _cl.append(ws, "knowledge", _seal.sign_row(row))
        return {"appended": bool(ok),
                "reason": None if ok else "write-failed"}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("strategy_store.append_row", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "reason": f"error:{type(exc).__name__}"}


def _build_store_row(ws=None, *, method_family: str, status: str,
                     credit, censored: bool = False, facts_citing: int = 0,
                     propensity=None, phi_delta=None,
                     dispatch_id: str | None = None, arm_key: str | None
                     = None, feature_key: str | None = None,
                     fingerprint: str | None = None,
                     agent_type: str | None = None,
                     claim: str | None = None,
                     credit_kind: str | None = None,
                     outcome_class: str = "",
                     ts: str | None = None) -> dict:
    """THE ``posterior-store/1`` row builder — one shape, two writers
    (the cross-task store and the workspace-local credit series). Every
    column and boundary validation lives here exactly once."""
    from harness_common import utc_now_z  # noqa: PLC0415
    row = {
        "schema": STORE_SCHEMA,
        "ts": ts or utc_now_z(),
        "workspace_id": workspace_id_of(ws) if ws is not None else "unknown",
        "arm_key": str(arm_key) if arm_key else str(method_family),
        "method_family": str(method_family),
        "feature_key": str(feature_key) if feature_key
        else (feature_key_of(ws) if ws is not None else "none"),
        "fingerprint": fingerprint,
        "status": str(status),
        "credit": (max(0.0, min(1.0, float(credit)))
                   if isinstance(credit, (int, float))
                   and not isinstance(credit, bool) else None),
        "censored": bool(censored),
        "facts_citing": int(facts_citing),
        "propensity": (float(propensity)
                       if isinstance(propensity, (int, float))
                       and not isinstance(propensity, bool) else None),
        "phi_delta": (round(float(phi_delta), 6)
                      if isinstance(phi_delta, (int, float))
                      and not isinstance(phi_delta, bool) else None),
        "provenance": {"dispatch_id": str(dispatch_id or "")},
        **({"outcome_class": str(outcome_class)} if outcome_class else {}),
    }
    # #705 MARL: the three agent-credit columns are emitted ONLY when
    # present — a caller that passes none writes the exact pre-#705 row
    # (no keys at all, not even nulls).
    for key, val in (("agent_type", agent_type), ("claim", claim),
                     ("credit_kind", credit_kind)):
        if val:
            row[key] = str(val)
    return row


def append_store_row(ws=None, *, method_family: str, status: str,
                     credit, censored: bool = False, facts_citing: int = 0,
                     propensity=None, phi_delta=None,
                     dispatch_id: str | None = None, arm_key: str | None
                     = None, feature_key: str | None = None,
                     fingerprint: str | None = None,
                     agent_type: str | None = None,
                     claim: str | None = None,
                     credit_kind: str | None = None,
                     outcome_class: str = "",
                     ts: str | None = None) -> dict:
    """Build and append one ``posterior-store/1`` row (the settlement
    hook's face): schema stamp, ts, workspace identity, feature key
    (ws-derived defaults), the 4-dim arm key, the settled credit, the
    censoring flag, the fact signal, the OPE propensity, and the Φ
    tiebreaker — one field, no new machinery (the #548 verdict's fix
    rides the row). Delegates to ``append_row`` (filter + fail-open).

    ``credit_kind`` is the WS CREDIT-SERIES population marker: the bank
    read (``load_rows``) excludes rows carrying it, so a caller passing
    it here writes a row the bank population never sees — the warned
    path below makes that consequence loud at the write face. (The
    credit-series rows themselves come from the credit-series face.)

    #705 MARL: ``agent_type`` rides the row (the agent-conditioned
    store), ``claim`` carries the claim ID for the solution-broadcast
    face, and ``credit_kind`` marks solve vs verification. All three
    absent → the row is byte-identical to pre-#705.

    #689 settlement fairness: ``outcome_class`` (strategy|infra|censored
    — the rlvr.scalar.classify_outcome vocabulary) rides the row
    additively: warm_pools excludes infra rows, an environment refusal
    is not strategy evidence."""
    if credit_kind is not None:
        warn("strategy_store.append_store_row",
             "credit_kind is the ws credit-series population marker - "
             "a store row carrying it is EXCLUDED from load_rows (the "
             "bank read); use the credit-series face instead")
    return append_row(ws, _build_store_row(
        ws, method_family=method_family, status=status, credit=credit,
        censored=censored, facts_citing=facts_citing,
        propensity=propensity, phi_delta=phi_delta,
        dispatch_id=dispatch_id, arm_key=arm_key, feature_key=feature_key,
        fingerprint=fingerprint, agent_type=agent_type, claim=claim,
        credit_kind=credit_kind, outcome_class=outcome_class, ts=ts))


def append_workspace_credit_row(ws=None, *, method_family: str,
                                status: str, credit,
                                claim: str | None = None,
                                dispatch_id: str | None = None,
                                credit_kind: str | None = None,
                                ts: str | None = None) -> dict:
    """The workspace credit-series face (the learning→decision bridge's
    breaker contract): append one credit row to the knowledge family
    file (issue-1004 R2c; the ws-local series' only face since the
    issue-1004 R3 schema cutover), where
    ``rlvr.signal_guard.recent_credits`` reads the degeneracy
    series (workspace-id filtered) and the rl-posterior-moved
    fingerprint counts. The row is the SAME ``posterior-store/1`` shape
    as the cross-task store's (one builder, ``_build_store_row``), so a
    credit is byte-consistent whichever face produced it; the holdout
    filter precedes the append exactly as on the cross-task face and
    the seal precedes the family append. Fail-open telemetry: a failure
    is one counted result, never a settle break."""
    row = _build_store_row(ws, method_family=method_family, status=status,
                           credit=credit, claim=claim,
                           dispatch_id=dispatch_id, credit_kind=credit_kind,
                           ts=ts)
    try:
        hit = _holdout_hit(row)
        if hit is not None:
            warn("strategy_store.workspace_credit",
                 f"holdout unit-id {hit!r} refused — the firewall "
                 f"filter precedes the append")
            return {"appended": False, "reason": f"holdout-filter:{hit}"}
        ok = _cl.append(ws, "knowledge", _seal.sign_row(row))
        return {"appended": bool(ok),
                "reason": None if ok else "write-failed"}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("strategy_store.workspace_credit",
             f"{type(exc).__name__}: {exc}")
        return {"appended": False, "reason": f"error:{type(exc).__name__}"}


def load_rows(ws) -> list[dict]:
    """The tolerant read of the WORKSPACE's own store: schema-filtered
    rows, oldest first (the knowledge family read — the ONE face since
    the issue-1004 R3 cutover; the pre-move rels retire with the R4
    CLI). The store file is workspace data (cross-project off), so the
    bank population is exactly what this workspace wrote (plus any
    foreign-stamped rows an eval arm staged into it); the leave-one-out
    consumers (warm pools, the store prior, the l1 cross-task face)
    apply the workspace-id exclusion on top. Missing store = [],
    corrupt lines skip, unknown schemas skip.

    POPULATION CONTRACT (issue-1004 R2c review fix): the family file
    co-locates the bank rows with the ws credit series (the breaker's
    ``append_workspace_credit_row`` rows, whose non-empty
    ``credit_kind`` column is the face's marker). The credit rows are
    EXCLUDED here so every consumer of this face sees exactly the bank
    population; the credit series' only reader is
    ``rlvr.signal_guard.recent_credits``, which reads the family
    directly. warm pools, the store prior, the solution-broadcast
    dedupe, the l1_planner cross-task face, and the refutation fold
    therefore keep their composition (a dense per-claim credit
    series is breaker telemetry, never store knowledge)."""
    try:
        rows = [r for r in _cl.read(ws, "knowledge",
                                    schema_prefix="posterior-store")
                if isinstance(r, dict)]
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("strategy_store.load_rows", f"{type(exc).__name__}: {exc}")
        return []
    rows = [r for r in rows if not r.get("credit_kind")]
    rows = _seal.trusted_rows(rows, op="strategy_store.load_rows")
    return rows


def warm_pools(ws: str | Path, families) -> dict:
    """The read face — cross-workspace rows as LAMBDA-tempered anchor
    pools. Rows stamped with another workspace's id contribute
    LAMBDA · tiebroken_credit mass to their family's pool (the
    tempering convention of meta_arms.hierarchical_prior, applied at
    the store face; the #548 tiebreaker rides the credit). NEVER full
    weight, NEVER a local-cell write. Leave-one-out: the workspace's
    OWN rows never pool — and with cross-project learning off a
    production store carries only own rows, so the pools read empty
    (the honest cold start; an eval arm can stage foreign-stamped
    fixture rows to measure the warm face). Returns {family →
    FeaturePool} (the sampler's duck type) — families without pool
    rows are absent (a zero-mass pool is a no-op at the anchor).

    #705 agent-level credit: rows carrying ``credit_kind:
    "verification"`` are EXCLUDED — verification confirms existing
    knowledge, it never produces it, so a family whose only cross-task
    evidence is verification credit warms from nothing. Absent
    credit_kind is the solve path (bit-identical).

    Warm-honesty admission: a row the fold itself would refuse never
    counts as warm value — an UNKEYED row (no arm_key, or the bare
    family the legacy writer fabricated as its key), a CENSORED row
    (a censored outcome never banks, the settlement route's own
    doctrine), and an ATTRIBUTION-INCONSISTENT row (its sampler pair
    names another arm) are excluded; ``warm_exclusions`` names every
    refusal."""
    return _warm_rows(ws, families)[0]


def warm_exclusions(ws: str | Path, families) -> list[dict]:
    """The named refusal face of ``warm_pools``: every store row that
    cannot be attributed is listed as ``{arm_key, reason}`` (the
    bounded-reward exclusion precedent — exclude + name, never clamp
    into value). Reasons: ``unkeyed``, ``censored``, ``inconsistent``.
    Pure read; [] when every row admits."""
    return _warm_rows(ws, families)[1]


def warm_row_exclusion_reason(row: dict) -> str | None:
    """The ONE warm-admission predicate: why a store row is not warm
    value (None = admissible). ``verification`` confirms, never
    produces; ``infra`` is an environment refusal; ``unkeyed`` (no
    real arm key — the bare family the legacy writer fabricated is not
    a key), ``censored`` (a censored outcome never banks), and
    ``inconsistent`` (its sampler pair names another arm) are rows the
    fold itself refuses; ``unsettled`` rows carry no outcome. The warm
    pool and the warm-source admissibility count read THIS face, so a
    row admitted nowhere can never masquerade as warm value."""
    if str(row.get("credit_kind") or "solve") == "verification":
        return "verification"
    from rlvr.scalar import OUTCOME_INFRA  # noqa: PLC0415 — the class vocab
    if str(row.get("outcome_class") or "") == OUTCOME_INFRA:
        return "infra"
    ak = str(row.get("arm_key") or "").strip()
    if not ak or "|" not in ak:
        return "unkeyed"
    if row.get("censored"):
        return "censored"
    if not q_cells.attribution_consistent(row):
        return "inconsistent"
    c = row.get("credit")
    if isinstance(c, bool) or not isinstance(c, (int, float)):
        return "unsettled"
    return None


def _warm_rows(ws: str | Path, families) -> tuple[dict, list[dict]]:
    """The warm pool + named exclusion read (ONE store scan behind both
    faces). Admission mirrors the fold's own refusal faces; the
    silent-skip reasons (verification/infra) keep the pre-change
    posture, the mis-attribution reasons are named."""
    rows = load_rows(ws=ws)
    mine = workspace_id_of(ws)
    rows = [r for r in rows
            if str(r.get("workspace_id") or "") != mine]
    if not rows:
        return {}, []
    wanted = set(families)
    acc: dict[str, list[float]] = {}
    excluded: list[dict] = []
    from rlvr import meta_arms as _ma  # noqa: PLC0415 — the temper
    from rlvr.credit_keys import WarmExclusion  # noqa: PLC0415 — the shape
    for r in rows:
        fam = str(r.get("method_family") or "")
        if fam not in wanted:
            continue
        reason = warm_row_exclusion_reason(r)
        if reason in ("unkeyed", "censored", "inconsistent"):
            ak = str(r.get("arm_key") or "").strip()
            excluded.append(WarmExclusion(
                arm_key=ak or fam, reason=reason).model_dump())
            continue
        if reason is not None:
            continue  # verification/infra/unsettled: the silent skips
        eff = q_cells.tiebroken_credit(float(r.get("credit")),
                                       r.get("phi_delta"))
        s, f, n = acc.get(fam, (0.0, 0.0, 0))
        acc[fam] = (s + _ma.LAMBDA * eff,
                    f + _ma.LAMBDA * (1.0 - eff), n + 1)
    if not acc:
        pools = {}
    else:
        from rlvr import feature_prior as _fp  # noqa: PLC0415 — the duck type
        pools = {fam: _fp.FeaturePool(s, f, n)
                 for fam, (s, f, n) in sorted(acc.items())}
    return pools, excluded


def _registered_only(counts: dict[str, int]) -> dict[str, int]:
    """Intersect a family -> count face with the registered vocabulary —
    a retired token must never ride a prior into the loop prompt (the
    lead is advisory, but steering declarations the fail-closed
    vocabulary gate rejects is the lockstep hazard in advisory form). An
    unreadable registry degrades to the unfiltered face with one warn;
    the gate stays the enforcement face."""
    try:
        import method_families  # noqa: PLC0415 — registry sibling
        registered = method_families.registered_tokens()
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — registry best-effort
        warn("strategy_store.prior",
             f"registry unreadable ({type(exc).__name__}: {exc}) — "
             f"prior unfiltered; the gate remains the enforcement face")
        return dict(counts)
    return {fam: n for fam, n in counts.items() if fam in registered}


def _share(counts: dict[str, int | float]) -> dict[str, float]:
    """Normalize a family → weight face into a proposal prior over the
    retained mass ({} when nothing survives) — deterministic order."""
    total = sum(counts.values())
    float_ok = all(isinstance(w, (int, float)) and not isinstance(w, bool)
                   for w in counts.values())
    if total <= 0 or not float_ok:
        return {}
    return {fam: float(w) / total for fam, w in sorted(counts.items())}


def _hypothesis_claims(ws) -> dict[str, str]:
    """Hypothesis id → claim id (the update_map join's middle hop).
    HypothesisStore is fail-open on store content (list_all skips
    unparseable files); a missing dir maps nothing."""
    try:
        from hypothesis_store import HypothesisStore  # noqa: PLC0415
        store = HypothesisStore(Path(ws) / "hypotheses")
        return {h.id: h.claim_id for h in store.list_all()}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open, loud
        warn("strategy_store.hypothesis_claims",
             f"{type(exc).__name__}: {exc} — no case→claim join")
        return {}


def _case_update_maps(ws) -> dict[str, list[str]]:
    """Case id → the update_map's joined hypothesis ids (green_up ∪
    red_up). Retired cases and docs without a non-empty mapping join
    nothing. Tolerant read (an unreadable/non-mapping doc is skipped —
    a broken case never blocks the prior)."""
    import yaml  # noqa: PLC0415 — lazy

    cdir = Path(ws) / "oracle" / "cases"
    out: dict[str, list[str]] = {}
    if not cdir.is_dir():
        return out
    for path in sorted(cdir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(
                path.read_text(encoding="utf-8", errors="replace")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(doc, dict):
            continue
        if str(doc.get("status") or "").strip().lower() == "retired":
            continue
        raw = doc.get("update_map")
        if not isinstance(raw, dict):
            continue
        ids = [str(h).strip() for direction in ("green_up", "red_up")
               for h in (raw.get(direction) or []) if str(h).strip()]
        if not ids:
            continue
        cid = str(doc.get("id") or path.stem).strip()
        if cid:
            out[cid] = ids
    return out


def method_constraint_violation(ws, family: str) -> str | None:
    """Check authorization, retaining legacy unknown-state compatibility."""
    import yaml  # noqa: PLC0415

    if family != "dynamic-trace":
        return None
    unknown = _support_material_present(ws)
    try:
        spec = yaml.safe_load((Path(ws) / "task_spec.yaml").read_text(
            encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, yaml.YAMLError):
        return "dynamic_re authorization unknown: task_spec unreadable" if unknown else None
    constraints = spec.get("constraints") if isinstance(spec, dict) else None
    if not isinstance(constraints, dict):
        return "dynamic_re authorization unknown: constraints missing" if unknown else None
    permission = str(constraints.get("dynamic_re") or "").strip().lower()
    if permission == "forbidden":
        return "task_spec forbids dynamic_re"
    return "dynamic_re authorization unknown" if unknown and permission != "allowed" else None


def _support_material_present(ws) -> bool:
    """Recorded but invalid/withdrawn evidence must not enable a fallback."""
    from rlvr import expansion, priors  # noqa: PLC0415
    import method_families  # noqa: PLC0415

    if (Path(ws) / priors.SUPPORT_MODE_REL).exists():
        return True
    present = any((Path(ws) / rel).exists() for rel in (
        priors.SEED_REL, expansion.RECEIPT_DIR, method_families.DISCOVERED_REL))
    if present:
        priors.record_support_mode(ws)  # adopt existing sources before they can disappear
    return present


def _pre_intake_candidate_support(store, registered) -> tuple:
    """Retain pre-intake proposal sources with current validation."""
    import method_families  # noqa: PLC0415

    ws = store.ws
    for source, read in (("history", store._proposal_prior),
                         ("case", store._case_prior),
                         ("store", store._store_prior)):
        try:
            proposed = read()
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — outage is not support
            warn("strategy_store.support", f"{source} unreadable: {exc}")
            continue
        eligible = {
            family: float(weight) for family, weight in proposed.items()
            if (family in registered and isinstance(weight, (int, float))
                and not isinstance(weight, bool) and math.isfinite(weight)
                and weight > 0
                and method_families.validate_method_family(family, ws)[0]
                and not method_constraint_violation(ws, family))}
        if eligible:
            return _share(eligible), source, {f: [source] for f in eligible}
    return {}, "none", {}


def _expansion_evidence_present(ws, receipt: dict) -> bool:
    """Revalidate explicit artifact references; legacy receipts may omit them."""
    trigger = receipt.get("trigger")
    if not isinstance(trigger, dict) or "evidence" not in trigger:
        return True
    evidence = trigger["evidence"]
    if not isinstance(evidence, list) or not evidence:
        return False
    for ref in evidence:
        if not isinstance(ref, str) or not ref.strip():
            return False
        path = Path(ref)
        if not path.is_absolute():
            path = Path(ws) / path
        try:
            with path.open("rb") as artifact:
                artifact.read(1)
        except (OSError, ValueError):
            return False
    return True


def _expansion_candidate_support(ws, registered) -> dict[str, list[str]]:
    """Read currently closing admission receipts without duplicating mass."""
    import method_families  # noqa: PLC0415
    from rlvr import expansion  # noqa: PLC0415

    # An expansion receipt may nominate an already registered method as
    # well as an overlay token. Admission is rechecked against the live
    # overlay and its receipt; duplicate receipts do not duplicate mass.
    try:
        receipts = expansion.read_receipts(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — corrupt evidence adds no support
        warn("strategy_store.support", f"expansion unreadable: {type(exc).__name__}: {exc}")
        receipts = []
    expansion_families: dict[str, list[str]] = {}
    for receipt in receipts:
        if not _expansion_evidence_present(ws, receipt):
            continue
        admitted = receipt.get("admitted")
        hypotheses = receipt.get("hypotheses")
        if not isinstance(admitted, list) or not isinstance(hypotheses, list):
            continue
        admitted_ids = {str(h) for h in admitted}
        for hyp in hypotheses:
            if not isinstance(hyp, dict) or str(hyp.get("id") or "") not in admitted_ids:
                continue
            family = str(hyp.get("family") or "").strip()
            if (family in registered and method_families.TOKEN_RE.fullmatch(family)
                    and method_families.validate_method_family(family, ws)[0]
                    and not method_constraint_violation(ws, family)):
                expansion_families.setdefault(family, []).append(
                    f"expansion_receipt:{receipt.get('receipt')}")
    return expansion_families


def _current_candidate_support(store) -> tuple:
    """Build support from intake and current admitted expansion receipts.

    History reweights this set but never adds a family. Registry and
    overlay admission are checked at decision time, including revocation.
    """
    import method_families  # noqa: PLC0415
    from rlvr import priors  # noqa: PLC0415

    ws = store.ws
    try:
        registered = method_families.registered_tokens(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError,
            method_families.RegistryError) as exc:  # never invent support
        warn("strategy_store.support", f"registry unreadable: {type(exc).__name__}: {exc}")
        return {}, "none", {}
    weights: dict[str, float] = {}
    sources: dict[str, list[str]] = {}
    if not _support_material_present(ws):
        return _pre_intake_candidate_support(store, registered)
    try:
        seeded = priors.intake_prior_weights(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — invalid intake is not support
        warn("strategy_store.support", f"intake unreadable: {type(exc).__name__}: {exc}")
        seeded = {}
    for family, weight in sorted(seeded.items()):
        if (family in registered and isinstance(weight, (int, float))
                and not isinstance(weight, bool) and math.isfinite(weight)
                and weight > 0 and method_families.validate_method_family(family, ws)[0]
                and not method_constraint_violation(ws, family)):
            weights[family] = float(weight)
            sources[family] = ["llm_prior", f"intake:{priors.SEED_REL}"]

    expansion_families = _expansion_candidate_support(ws, registered)
    base = sum(weights.values()) / len(weights) if weights else 1.0
    for family in sorted(expansion_families):
        weights.setdefault(family, base)
        sources.setdefault(family, []).extend(
            ["expansion", *sorted(set(expansion_families[family]))])
    try:
        history = store._proposal_prior()
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — history adjusts, never authorizes
        warn("strategy_store.support", f"history unreadable: {type(exc).__name__}: {exc}")
        history = {}
    try:
        case_weights = store._case_prior()
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — corrupt learning adds no weight
        warn("strategy_store.support", f"case prior unreadable: {type(exc).__name__}: {exc}")
        case_weights = {}
    for family in weights:
        if family in history and history[family] > 0:
            weights[family] *= 1.0 + history[family]
            sources[family].append("history_weight")
        if family in case_weights and case_weights[family] > 0:
            weights[family] *= 1.0 + case_weights[family]
            sources[family].append("case_weight")
    labels = set().union(*sources.values())
    source = "llm_prior" if "llm_prior" in labels else ("expansion" if weights else "none")
    return _share(weights), source, sources


# the harness-without-learning face — the SAME switch and semantics as
# the e2e envelope sampler (scripts/e2e/checkpoints.py): an exact-match
# KUNGLAO_SCHEDULER=uniform redirects every production sampling entry
# (method_sample / method_lead / reconcile_declaration) to the flat
# scheduler draw; any other value (set or unset) leaves the learned
# face byte-identical.
SCHEDULER_ENV = "KUNGLAO_SCHEDULER"
SCHEDULER_UNIFORM = "uniform"


def _scheduler_uniform() -> bool:
    """True when the run demands the flat scheduler face: the envelope
    prior goes flat (1.0 everywhere), the draw reads an EMPTY store
    (every cell posterior stays the day-one Beta(1,1)) and the learned
    extras are withheld — the learned state never influences selection.
    Exact match only; registered so an undeclared read fails closed."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    return runtime_switches.get_str(SCHEDULER_ENV) == SCHEDULER_UNIFORM


class PosteriorStrategyStore:
    """THE StrategyStore implementation over the landed faces."""

    def __init__(self, ws):
        self.ws = Path(ws)
        self._qstore = q_cells.default_store(self.ws)
        self._weights: dict[str, float] | None = None
        self._decay_excluded: list[dict] | None = None

    # ------------------------------------------------ StrategyStore seam

    def method_lead(self, state_fingerprint: str) -> str | None:
        """One DTS draw over the live material at this state (None = no
        proposal ever recorded at this workspace AND no cross-task store
        row to stand in). When the workspace's own proposal channel is
        empty, the cross-task posterior store's families carry the
        candidate set — the live store write (the settlement bank keys
        its row with the dispatch's own arm key) is only half a wire
        without this read face, and the warm pools need a candidate set
        to ride or they never reach the draw. #691: delegates to
        ``method_sample`` — ONE draw implementation behind two faces (the
        advisory lead string and the full reconciliation receipt), so
        the lead the orchestrator reads and the gate's own draw can
        never disagree on the same state."""
        receipt = self.method_sample(state_fingerprint)
        return str(receipt["family"]) if receipt else None

    def method_sample(self, state_fingerprint: str, *, arm_context=None,
                      seed: int | None = None) -> dict | None:
        """Draw from current support, with history used as weight evidence.

        Legacy history/case/store fallback applies only before intake or
        discovery material has been recorded. Candidate provenance is kept
        separate from the unknown probability of an external declaration.
        KUNGLAO_SCHEDULER=uniform (exact match) redirects the draw to
        :meth:`_uniform_draw` — every other value leaves this path
        byte-identical.

        The draw rides the continuous decision stream (``seed`` pins it
        explicitly): two decisions in the same round advance instead of
        replaying one family draw.
        """
        if _scheduler_uniform():
            return self._uniform_draw(state_fingerprint, seed=seed)
        prior, source, sources = _current_candidate_support(self)
        if not prior:
            return None
        from rlvr import dts_stream  # lazy: the continuous stream leaf
        rng = dts_stream.decision_draw(self.ws, seed=seed).rng
        kwargs: dict = {}
        kwargs.update(self._feature_prior_kwargs())
        kwargs.update(self._warm_pool_kwargs(prior.keys()))
        agent = None
        if isinstance(arm_context, dict) and arm_context.get("agent_type"):
            agent = str(arm_context["agent_type"])
        kwargs.update(self._negative_pool_kwargs(
            prior.keys(), context={"agent_type": agent} if agent else None))
        kwargs.update(self._termination_kwargs(prior.keys()))
        if arm_context is not None:
            kwargs["arm_context"] = arm_context
        receipt = q_cells.sample_method_family(
            state_fingerprint, prior, self._qstore, rng=rng, **kwargs)
        receipt["prior_source"] = source
        receipt["candidate_sources"] = sources
        receipt["probability_source"] = "unknown"
        return receipt

    def _uniform_draw(self, state_fingerprint: str, *,
                      seed: int | None = None) -> dict | None:
        """The flat scheduler's draw at this state — the exact mirror of
        the e2e envelope sampler's uniform arm
        (checkpoints.py:_sample_envelope_family): the candidate SET is
        the live current support, the candidate prior is flat 1.0
        everywhere, the draw reads an EMPTY cell store (day-one
        Beta(1,1) posteriors) and the learned extras are withheld — the
        learned state never influences selection. Recording is never
        touched: only the draw law changes."""
        prior, source, sources = _current_candidate_support(self)
        if not prior:
            return None
        from rlvr import dts_stream  # lazy: the continuous stream leaf
        rng = dts_stream.decision_draw(self.ws, seed=seed).rng
        receipt = q_cells.sample_method_family(
            state_fingerprint, {family: 1.0 for family in prior},
            q_cells.InMemoryStore(()), rng=rng)
        receipt["scheduler"] = SCHEDULER_UNIFORM
        receipt["prior_source"] = source
        receipt["candidate_sources"] = {
            family: [tag for tag in tags if not tag.endswith("_weight")]
            for family, tags in sources.items()}
        receipt["probability_source"] = "unknown"
        return receipt

    def proposal_prior_labeled(self) -> tuple[dict[str, float], str]:
        """Current proposal weights and their primary evidence source.

        Per-candidate provenance is retained on the full sampling receipt.
        Recorded invalid evidence never falls back to historical support.
        """
        prior, source, _sources = _current_candidate_support(self)
        return prior, source

    # ------------------------------------------------ the case source

    def _case_prior(self) -> dict[str, float]:
        """The case-posterior prior source (the learning→decision
        bridge's Face 3). ``runs/posteriors.yaml`` case Betas
        fold into family weights; the join is the case doc's
        ``update_map`` (green_up ∪ red_up hypothesis ids) → the
        hypothesis's ``claim_id`` (hypotheses/*.md) → the method-family
        usage row keyed by that claim (the dispatch's declared family).

        Each OBSERVED case folds its evidence over the Beta(1,1)
        support — ``e = (alpha−1, beta−1)``; an unobserved case folds
        nothing (a wide prior teaches nothing). The fold is
        SHRINK-capped like every anchor source (contract
        rl-signal-contract/1 §1.1: counts are bounded by folding, never
        normalized): ``w = min(SHRINK_CAP, evidence mass)`` and the
        family gains ``w · (e_alpha / e_mass)`` — success mass; a
        red-dominated case folds zero upward weight (failure is not a
        proposal). Retired cases and docs without an update_map join
        nothing. The registered-vocabulary wall + share normalization
        are the same faces as every other prior source."""
        import posteriors_case as po  # noqa: PLC0415 — the ws posterior ledger

        led = po.PosteriorLedger.load(self.ws)
        if not led.cases:
            return {}
        hyp_claims = _hypothesis_claims(self.ws)
        usage = q_cells.usage_family_map(self.ws)
        maps = _case_update_maps(self.ws)
        if not hyp_claims or not usage or not maps:
            return {}
        weights: dict[str, float] = {}
        for cid, cp in led.cases.items():
            e_a = float(cp.alpha) - float(po._ALPHA0)
            e_b = float(cp.beta) - float(po._BETA0)
            e_mass = e_a + e_b
            if e_mass <= 0.0:
                continue          # unobserved case — Beta(1,1) support
            fams = {usage.get(hyp_claims.get(hid, ""), "")
                    for hid in maps.get(str(cid), ())}
            w = min(q_cells.SHRINK_CAP, e_mass)
            mass = w * (e_a / e_mass)
            if mass <= 0.0:
                continue          # red-dominated — nothing rises on red
            for fam in fams:
                if fam:
                    weights[fam] = weights.get(fam, 0.0) + mass
        weights = {fam: w for fam, w in weights.items() if w > 0.0}
        return _share(_registered_only(weights))

    def _store_prior(self) -> dict[str, float]:
        """The cross-workspace fallback candidate channel: families the
        keyed store holds settled rows for (OTHER workspaces only — the
        leave-one-out shape), weighted by their row share, intersected
        with the registered vocabulary. With cross-project learning off
        a production store carries only own rows, so this reads empty —
        the honest cold start stays silence, never a fabricated lead —
        and every sampled candidate then carries the additive
        posterior_store receipt block through the warm pools, so the
        fallback draw stays traceable to its rows."""
        try:
            counts = self._store_family_counts()
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open at the seam
            warn("strategy_store.store_prior",
                 f"{type(exc).__name__}: {exc}")
            return {}
        return _share(_registered_only(counts))

    def _store_family_counts(self) -> dict[str, int]:
        """Row counts per method family over the store's settled rows
        from OTHER workspaces (the leave-one-out exclusion — a
        workspace never proposes from its own rows). The refutation
        fold's rows ride the same store under their own arm key — never
        proposals, excluded here."""
        mine = workspace_id_of(self.ws)
        counts: dict[str, int] = {}
        for row in load_rows(ws=self.ws):
            if not isinstance(row, dict):
                continue
            if str(row.get("workspace_id") or "") == mine:
                continue
            if str(row.get("arm_key") or "") == _REFUTATION_ARM:
                continue
            fam = str(row.get("method_family") or "").strip()
            if fam:
                counts[fam] = counts.get(fam, 0) + 1
        return counts

    def _warm_pool_kwargs(self, families=None) -> dict:
        """#545 wiring (the cross-task warm start): thread the posterior
        store's LAMBDA-tempered anchor pools into call site 2 — without
        this the compose seam would stay store-blind. Fail-open: any
        failure yields {} (the sampler stays store-blind, the pre-change
        draw)."""
        try:
            fams = families if families is not None \
                else self._proposal_prior().keys()
            pools = warm_pools(self.ws, fams)
            return {"warm_pools": pools} if pools else {}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open at the seam
            warn("strategy_store.warm_pools",
                 f"{type(exc).__name__}: {exc}")
            return {}

    def _negative_pool_kwargs(self, families=None, *, context=None) -> dict:
        """#705 wiring (class-level negative knowledge): thread this
        workspace's CLASS dead ends into call site 2 — without this the
        transfer protocol would be write-only (recorded, never consulted
        at planning entry). ``context`` is the CURRENT attempt's slots
        ({agent_type, tool_chain} — the arm context carries the agent):
        a slot match suppresses at full mass, a mismatch degrades to the
        weak share (the suppression is a recoverable bet, not a ban).
        Fail-open: any failure yields {} (the sampler stays negative-
        knowledge-blind, the pre-change draw)."""
        try:
            fams = families if families is not None \
                else self._proposal_prior().keys()
            from rlvr import marl as _marl  # noqa: PLC0415 — lazy
            pools = _marl.negative_pools(self.ws, fams, context=context)
            return {"negative_pools": pools} if pools else {}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open at the seam
            warn("strategy_store.negative_pools",
                 f"{type(exc).__name__}: {exc}")
            return {}

    def _termination_kwargs(self, families=None) -> dict:
        """#461 Phase 2 wiring (option-death termination): thread the
        per-candidate death verdicts into call site 2 — dead options
        sample at ARM_FLOOR (rlvr.termination; floor-not-delete, the
        PARK posture). ``families`` defaults to the proposal prior's
        keys (the verdict face's candidate set — verdicts(ws,
        prior.keys())); the zero-registry rule returns {} there, so a
        day-one workspace threads no kwarg at all. Fail-open: any
        failure yields {} (the sampler stays termination-blind, the
        pre-change draw)."""
        try:
            from rlvr import termination as _term  # noqa: PLC0415
            fams = families if families is not None \
                else self._proposal_prior().keys()
            verdicts = _term.verdicts(self.ws, fams)
            return {"death": verdicts} if verdicts else {}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError, RuntimeError) as exc:
            warn("strategy_store.termination_kwargs", f"{type(exc).__name__}: {exc}")
            return {}

    def _feature_prior_kwargs(self) -> dict:
        """#460 Part B wiring (predict-before-try): thread the live
        instance features + the workspace's mined feature table into
        call site 2 WHEN the KUNGLAO_PREDICT_BEFORE_TRY flag is on —
        without this the flag-on path would be dead code at the
        production seam. Fail-open: any extraction/loading failure
        yields {} (the sampler stays flag-off-identical)."""
        try:
            from rlvr import feature_prior as _fp  # noqa: PLC0415
            if not _fp.enabled():
                return {}
            features = _fp.features_from_workspace(self.ws)
            if not features:
                return {}
            return {"features": features,
                    "feature_table": _fp.family_table_rows(self.ws)}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open at the seam
            warn("strategy_store.feature_prior_kwargs", f"{type(exc).__name__}: {exc}")
            return {}

    def decayed_weight(self, row_id: str) -> float:
        """γ-decayed weight of one settled backing row (unit weight for
        rows outside the settled stream)."""
        # lifecycle pin: the weight ladder is cached per INSTANCE and a
        # fresh store is built per decision event (compose.compose does
        # exactly that) — a long-lived instance would serve stale weights
        # after settlements land.
        if self._weights is None:
            self._weights = self._decayed_weights()
        return float(self._weights.get(str(row_id), 1.0))

    def decayed_exclusions(self) -> list[dict]:
        """Settled rows this store EXCLUDED from the γ ladder because
        their kind's reward rail is not the [0,1] bounded rail
        (``round_credit`` provenance sums, ``mainline_decision`` signed
        ΔV). Each entry is ``{rollout_id, kind, rail, reward}`` — the
        exclusion is named, never silently clamped into an outcome.
        Forces the same one-pass cache ``decayed_weight`` uses."""
        if self._weights is None:
            self._weights = self._decayed_weights()
        return [dict(e) for e in (self._decay_excluded or [])]

    def cell_count(self, state_fingerprint: str) -> int | None:
        """Q-cell rows at this signature; None while the spine has no
        data at all (compose falls back to the settled-ledger total)."""
        rows = _seal.trusted_rows(self._qstore.observations(),
                                  op="strategy_store.cell_count")
        if not rows:
            return None
        fp = str(state_fingerprint)
        return sum(1 for row in rows
                   if isinstance(row, dict)
                   and str(row.get("signature_hash") or "") == fp
                   # a credit_amendment row corrects an
                   # existing observation — it is not a new one, and the
                   # n_min evidence gate must not count it.
                   and str(row.get("credit_kind") or "")
                   != "credit_amendment")

    # ------------------------------------------------------------ internals

    def _proposal_prior(self) -> dict[str, float]:
        """P_LLM as a measured face: each family's share of the
        declarations this workspace has seen — the two PROPOSAL faces
        only (q-cell DISPATCH rows + settled ``method_family`` signals),
        INTERSECTED with the #432 registered vocabulary (a retired
        token must never ride the prior — the lead is advisory, but a
        retired family steered into the loop prompt would push
        declarations the fail-closed vocabulary gate rejects; the same
        lockstep hazard the W4 sampler face filters). Settlement-source
        q-cell rows are outcome data, never proposals; counting them
        would skew the prior toward dispatch-heavy families. The two
        proposal channels intentionally double-count a dispatched-then-
        settled declaration (a weighting choice, 462 design review
        LOW-3). An unreadable registry degrades to the unfiltered prior
        with one warn — the #432 GATE stays the enforcement face (the
        q_cells store's own division: enforcement is the gate's, never
        the store's). Deterministic in workspace state; empty when
        nothing was ever declared."""
        counts: dict[str, int] = {}
        for row in _seal.trusted_rows(self._qstore.observations(),
                                      op="strategy_store.prior"):
            if not isinstance(row, dict) \
                    or str(row.get("source") or "") != "dispatch":
                continue
            fam = str(row.get("method_family") or "").strip()
            if fam:
                counts[fam] = counts.get(fam, 0) + 1
        for row in rl.settled(self.ws, kind="task"):
            fam = method_family_of_row(row)
            if fam and fam != "any":
                counts[fam] = counts.get(fam, 0) + 1
        return _share(_registered_only(counts))

    def _decayed_weights(self) -> dict[str, float]:
        """The γ ladder over the settled stream, input order, shipped
        default schedule; ``weight_i = Π_{k>i} γ_k`` (no peeking — each
        row is decayed once per LATER row, at THAT row's event γ).

        Only rows on the bounded [0,1] reward rail feed the outcome EMA:
        a provenance sum (the round credit, e.g. 2.01) or a signed ΔV is
        not an outcome in [0,1], so those rows are EXCLUDED from the
        ladder and named in ``decayed_exclusions()`` — never silently
        clamped into a maximum reward."""
        rows: list[dict] = []
        excluded: list[dict] = []
        for row in rl.settled(self.ws):
            rail = rl.reward_rail_of(row)
            if rail == rl.REWARD_RAIL_BOUNDED:
                rows.append(row)
                continue
            excluded.append({
                "rollout_id": str(row.get("rollout_id") or ""),
                "kind": str(row.get("kind") or ""),
                "rail": rail,
                "reward": (row.get("settlement") or {}).get("reward")})
        self._decay_excluded = excluded
        schedule = dts.default_schedule()
        gammas = [0.0] * len(rows)
        for i, row in enumerate(rows):
            gammas[i] = schedule.gamma()
            schedule.observe(_row_outcome(row))
        weights: dict[str, float] = {}
        w = 1.0
        for i in range(len(rows) - 1, -1, -1):
            rid = str(rows[i].get("rollout_id") or "")
            weights[rid] = w
            if i > 0:
                w *= gammas[i]
        return weights


def _row_outcome(row: dict) -> float:
    """One BOUNDED-rail settled row's outcome for the schedule's EMA
    face: the settled reward clamped into [0, 1] (the credit-stream
    shape; unparseable rewards fold as the neutral 0.5). Callers filter
    by ``rl.reward_rail_of`` first — non-bounded rows never reach here."""
    try:
        reward = float((row.get("settlement") or {}).get("reward"))
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, reward))


def _round_lead(ws) -> str | None:
    """The composed round-strategy lead in force at this decision point:
    the latest versioned strategy object's ``dispatch.method_lead`` (the
    compose single-point's own field, never a re-parse of rendered
    prose). None when no strategy was ever composed — the honest gap.
    Fail-open: a corrupt object degrades to None with one warn."""
    try:
        from rlvr import compose as _compose  # noqa: PLC0415 — lazy
        doc = _compose.read_strategy(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the gate
        warn("strategy_store.round_lead", f"{type(exc).__name__}: {exc}")
        return None
    dispatch = doc.get("dispatch") if isinstance(doc, dict) else None
    if not isinstance(dispatch, dict):
        return None
    lead = str(dispatch.get("method_lead") or "").strip()
    return lead or None


def _method_shares(candidates: dict) -> dict[str, float]:
    """The law's per-family selection probability on this draw: the
    receipt's exact selection_probability values (normalized) when every
    candidate carries one, else the weight share; {} when neither is a
    usable support."""
    weights: dict[str, float] = {}
    for family, candidate in candidates.items():
        weight = candidate.get("weight") if isinstance(candidate, dict) else None
        if (isinstance(weight, bool) or not isinstance(weight, (int, float))
                or not math.isfinite(weight) or weight <= 0):
            weights = {}
            break
        weights[family] = float(weight)
    law: dict[str, float] = {}
    for family, candidate in candidates.items():
        prob = (candidate.get("selection_probability")
                if isinstance(candidate, dict) else None)
        if (isinstance(prob, bool) or not isinstance(prob, (int, float))
                or not math.isfinite(prob) or prob < 0.0 or prob > 1.0):
            law = {}
            break
        law[family] = float(prob)
    law_total = sum(law.values())
    if law and len(law) == len(candidates) and law_total > 0.0:
        return {family: prob / law_total for family, prob in law.items()}
    total = sum(weights.values())
    if weights and total > 0.0 and math.isfinite(total):
        return {family: weight / total for family, weight in weights.items()}
    return {}


def method_decision(receipt: dict, declared: str | None) -> dict:
    """Project one draw and the actual choice into a dispatch record.

    An automatic adoption stamps the sampler's exact selection
    probability (else the weight share) — the ``selection_law_exact``
    token; declared and overridden rows and the flat scheduler arm stay
    on the honest unknown face."""
    sampled = str(receipt.get("family") or "").strip() or None
    actual = declared or sampled
    candidates = receipt.get("candidates") or {}
    sources = receipt.get("candidate_sources") or {}
    shares = _method_shares(candidates)
    deviates = bool(declared and sampled and declared != sampled)
    cond_weight = (shares.get(sampled, 0.0)
                   if shares and sampled else None)
    method_source = ("override" if deviates else "declared" if declared
                     else "sampled-adoption" if sampled else None)
    exact_law = (method_source == "sampled-adoption"
                 and receipt.get("scheduler") != SCHEDULER_UNIFORM
                 and bool(cond_weight))
    return {
        "actual_method_family": actual,
        "method_source": method_source,
        "sampled_family": sampled,
        "propensity": cond_weight if exact_law else None,
        "probability_source": ("selection_law_exact" if exact_law
                               else "unknown"),
        "conditional_sampler_weight": (shares.get(actual, 0.0)
                                       if shares else None),
        "sampled_conditional_weight": cond_weight,
        "supported": actual in sources,
        "candidates": candidates,
        "candidate_sources": sources,
        "prior_source": receipt.get("prior_source"),
        "deviates": deviates,
        "sampled_propensity": None,
    }


def reconcile_declaration(ws, declared: str | None,
                          *, arm_context: dict | None = None,
                          seed: int | None = None) -> dict:
    """Sample once, even when the caller delegates the method choice.

    ``arm_context`` (the dispatch envelope's recipe/verif/tier/agent
    dims) keys the draw at the SAME 4/5-dim address the dispatch bank
    writes — without it the draw reads the bare-family cell the fold
    never banks and the propensity describes an address nobody wrote.
    The signature is the task-open frozen anchor (the SAME freeze face
    the write side uses), never a fresh snapshot hash: the learner
    read and the bank must address one cell. ``seed`` pins the draw
    explicitly (same seed + same state = the same reconciliation view;
    otherwise the continuous decision stream advances).
    """
    gap = {"sampled_family": None, "propensity": None,
           "prior_source": None, "deviates": False,
           "sampled_propensity": None, "round_lead": None}
    if declared:
        gap.update(method_decision({}, declared))
        gap.pop("supported")
    if not ws:
        return gap
    evidence_mode = True
    try:
        evidence_mode = _support_material_present(ws)
        store = PosteriorStrategyStore(ws)
        fp = q_cells.task_open_signature(ws)
        kwargs = {"arm_context": arm_context}
        if seed is not None:
            kwargs["seed"] = seed
        receipt = store.method_sample(fp, **kwargs)
        if receipt is None:
            if _support_material_present(ws):
                return {**gap, "supported": False,
                        "probability_source": "unknown", "candidates": {},
                        "candidate_sources": {}}
            return gap
        return {**method_decision(receipt, declared),
                "round_lead": _round_lead(ws)}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — retain the authorization boundary
        warn("strategy_store.reconcile_declaration",
             f"{type(exc).__name__}: {exc}")
        gap["sample_error"] = type(exc).__name__
        if evidence_mode:
            return {**gap, "supported": False, "support_error": type(exc).__name__,
                    "probability_source": "unknown", "candidates": {},
                    "candidate_sources": {}}
        return gap


def load_store(ws) -> "PosteriorStrategyStore":
    """Standalone constructor face for callers that want the adapter
    without importing compose (compose.load_store constructs
    PosteriorStrategyStore directly; this wrapper adds the loud
    warn-and-reraise on a failed construction)."""
    try:
        return PosteriorStrategyStore(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — re-raise LOUDLY (fail-closed)
        warn("strategy_store", f"store construction failed: "
                               f"{type(exc).__name__}: {exc}")
        raise


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
