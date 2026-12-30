#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""q_cells.py — the #429 §4 action-value layer: Q cells + the DTS draw.

The RL kernel's round-layer Q table. Cells are keyed by the plan
contract's binary tuple **(signature_hash, method_family)**:

  - signature_hash  scripts/state_signature.py — the canonical
    discretized pre-dispatch state, sha256[:12];
  - method_family   scripts/method_families.py — the closed approach
    vocabulary (the Q key's action half; the tool chain rides as a
    feature, never a key dim).

## Hierarchical shrinkage toward the global anchor

Every cell borrows strength from its family's GLOBAL posterior (the
aggregate over all OTHER signatures, leave-one-out so a family observed
only in one cell never self-echoes):

    anchor(f | sig) = family totals − this cell's own counts
    m_f = (BASE_ALPHA + s_anchor) / (BASE_ALPHA + BASE_BETA + n_anchor)
    w_f = min(SHRINK_CAP, n_anchor)
    cell posterior = Beta(BASE_ALPHA + w_f·m_f + s_local,
                          BASE_BETA + w_f·(1−m_f) + f_local)

SHRINK_CAP (8.0) is a documented policy constant, not a fitted
parameter: a cell needs ~8 settled rounds before its own signal
outweighs the family aggregate. Changing it follows the ADR-001
governance pattern (replay evidence + pins).

## The DTS draw (call site 2)

Envelope synthesis uses the sampled-argmax law (probability matching):

    theta_f ~ Beta(a_f, b_f)   a_f = alpha + kappa*p_f, b_f = beta + kappa*(1-p_f)
    score_f = theta_f * death multiplier
    chosen  = argmax score_f   (ties: name ascending)

kappa = PRIOR_STRENGTH * (1 - authority): the LLM support prior enters
as pseudo-observations at its normalised mean and fades as the
data-gated credit authority ramps — it is a prior, never a
multiplicative weight. Day one the cell is the wide Beta(1,1) plus the
prior: the draw degenerates to the pure LLM prior — Q is the learned
ADJUSTMENT, never the proposal channel. The receipt carries each
candidate's exact selection probability (the law's P(win) integral) for
the propensity face. The SHIPPED γ default is the posterior store's
adaptive DTS schedule (floor 0.8 / EMA λ 0.9); an explicit number
selects a constant-γ calibration face. Age = append-order distance
from the end of the credit stream (machine-independent, no wall clock);
rows are append-only and never rewritten.

## Recording face

``runs/experience.jsonl`` (the consolidated append-only substrate):
rows {schema: q-cell-obs/1, ts, source: dispatch|settlement,
signature_hash, method_family, arm_key, claim, agent, credit}. Dispatch
rows carry credit=None (pending, never posterior mass); settlement rows
carry the rail-clamped round credit. The dispatch ALLOW tail records
via ``record_dispatch_observation``; the signature is computed here, so
the decision faces stay import-clean. Recording is fail-open.

## Stores and the offline index

The posterior store is rlvr.posteriors; this module consumes any object
exposing ``observations() -> list[row]``. ``reindex(root)`` rebuilds the
offline index from the consolidated log plus the unified dispatch log
(the latter keyed under the current signature and flagged approximate).

## Zero-decision posture

Reading and recording only: nothing here gates, settles, or moves a
dispatch decision on its own.

## CLI

  python scripts/rlvr/q_cells.py --reindex <root>
  python scripts/rlvr/q_cells.py --cells <ws>
  python scripts/rlvr/q_cells.py --sample <ws> --prior fam-a:0.6,fam-b:0.4
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping, Protocol


if __package__ in (None, ""):
    # direct-path execution (python scripts/rlvr/q_cells.py): the
    # package parent (scripts/) is NOT on sys.path (path[0] is
    # scripts/rlvr/) — insert it BEFORE the sibling imports; the guard
    # leaves the import-time path untouched for rlvr.q_cells consumers
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import iter_jsonl, warn

from rlvr import action_params as _action_params  # noqa: E402 — the issue-924 spec (stdlib-only module)
from rlvr import state as ssig  # the package face (issue 420 Phase 2)
from rlvr import learning_seal as _seal  # #799: the seal
from rlvr import consolidated_ledger as _cl  # #721: the consolidated files
from rlvr import settlement_feed as _feed  # the settlement spend + loop-event face
from rlvr import route_arms as _route_arms  # K20 route-component arms (lazy-safe)

SCHEMA_TAG = "q-cells/1"
OBS_SCHEMA = "q-cell-obs/1"
# #721: the consolidated experience rel (the ONE observation home).
# #804 de-compat + issue-1004 R3: the pre-consolidation file is gone
# from every live face — the family file is the only face (the R4 CLI
# migrates + deletes the historical file).
EXPERIENCE_REL = _cl.CONSOLIDATED["experience"]
SAMPLE_SCHEMA = "q-cell-sample/1"
REINDEX_SCHEMA = "q-cell-reindex/1"
CELLS_SCHEMA = "q-cell-table/1"

# Beta(1,1) — the ONE aggregate uniform base (compute_priors precedent)
BASE_ALPHA = 1.0
BASE_BETA = 1.0

# Prior pseudo-count strength: how many observations the LLM candidate
# prior is worth at birth (the sampling Beta is the cell posterior plus
# PRIOR_STRENGTH·(1 − authority) pseudo-counts at the prior mean). It
# fades with the data-gated credit authority, so data outgrows the prior.
PRIOR_STRENGTH = 1.0

# Hierarchical-shrinkage anchor cap: the family-global posterior enters
# a cell as at most SHRINK_CAP pseudo-observations, so local evidence
# can always outgrow the anchor and specialize the cell. Policy constant
# (NOT fitted): a cell needs ~8 settled rounds before its own signal
# outweighs the family aggregate. Changing this value follows the
# ADR-001 governance procedure (replay evidence + pins).
SHRINK_CAP = 8.0

# #548 follow-up (rides WS2, #545): the Φ tiebreaker weight on the
# credit READ face. The censored-review verdict (PR #549) showed
# censored-with-facts rows moving Φ +0.079 while clean failures moved
# −0.009, both banking ≈0.5 credit — the punishment did not track state
# work. The tiebreak shifts the effective credit by
# PHI_TIEBREAK_WEIGHT · phi_delta BEFORE the [0,1] clamp, so at equal
# banked credit the row that moved the state forward folds stronger.
# Policy constant (NOT fitted); rows without a phi_delta field are
# bit-identical to the pre-change fold (the determinism wall).
PHI_TIEBREAK_WEIGHT = 0.25

# issue-678 D-678.4a — the TRACE observation band: a settled credit in
# (0, OBSERVATION_BAND_CEIL] is the reward ladder's INFORMATION option
# (trace canonical 0.01 — refuted-with-replay / uncited-verified), not
# a verdict. The fold previously banked it as (1 − credit) FAILURE
# mass, so a 0.01 credit trained 0.99 failure against method families
# that produced verified work (the live un-training defect: 4 of 5
# failure units landed on successes). Such rows stay in the observation
# log and in the decay/schedule chain — they add NEITHER success nor
# failure mass. A genuine 0.0 remains a failure observation (nothing
# was produced). Mirrors scalar.OUTPUT_RAILS TRACE range top —
# dependency-light redeclaration, the TERMINAL_FACT_STATUSES precedent.
OBSERVATION_BAND_CEIL = 0.05

# #712 step-level ladder credit — the two step-boundary credit kinds that
# ride the #705 credit_kind column. "step" is an admissible DENSE
# observation (folds exactly like solve credit: (c, 1-c) — provisional
# mass that moves per SubagentStop, the fix for the 10-step-rollout-
# one-signal defect). "step_calibration" is the claim-terminal residual
# row carrying SIGNED mass deltas (credit = Δsuccess = ladder − Σstep,
# failure_delta = Δfailure): the fold applies both verbatim (no [0,1]
# clamp, no observation band, no Φ tiebreak) and never feeds them to the
# adaptive γ EMA (a residual is bookkeeping, not an outcome regime
# signal — a signed clawback would poison the schedule).
CREDIT_KIND_STEP = "step"
CREDIT_KIND_STEP_CALIBRATION = "step_calibration"
#: a ledger correction rides the SAME signed-delta semantics as
#: the step-residual semantics — the two kinds share one definition so the fold,
#: the EMA exclusion, the append boundary and the mass read cannot drift.
CREDIT_KIND_CREDIT_AMENDMENT = "credit_amendment"
#: the judge capped-bonus face (script-primary reward + judge extra
#: bonus): a dense positive observation folded exactly like step
#: credit — (c, 1−c) per grading — that JOINS the residual operand so
#: the claim-terminal calibration still lands the cumulative mass on
#: the oracle-anchored ladder value. It owns no settlement mass of its
#: own: the terminal round-credit bank must never be pre-empted by it.
CREDIT_KIND_JUDGE_BONUS = "judge_bonus"
#: the claim-terminal MICRO residual (signed deltas over the signed step
#: mass). A DISTINCT kind from the legacy ladder residual
#: (``step_calibration``) so an audit-only judge bonus / ladder path can
#: never move the micro posterior.
CREDIT_KIND_MICRO_CALIBRATION = "micro_calibration"
SIGNED_CREDIT_KINDS = (CREDIT_KIND_STEP_CALIBRATION,
                       CREDIT_KIND_CREDIT_AMENDMENT,
                       CREDIT_KIND_MICRO_CALIBRATION)

#: THE macro reward source: an A1 reward row (completion + verified
#: milestones − quadrant-gated cost, claim/arm attributed). It is the ONLY feed of the
#: claim-cell DTS selection (``selection_fold``); the [0,1] scalar
#: ladder rows are audit-only on that face.
A1_SOURCE = "a1"
CREDIT_KIND_A1_REWARD = "a1_reward"

#: THE micro credit kind: signed step evidence in (-1, 1)
#: (``step_credit.signed_step_credit``). It is the ONLY credit feed of
#: the arm-grain DTS (``micro_fold``); the claim-terminal residual rides
#: the dedicated ``micro_calibration`` signed-delta kind. The legacy
#: ladder residual (``step_calibration``) stays audit-only on this face.
CREDIT_KIND_SIGNED_STEP = "signed_step"
MICRO_CREDIT_KINDS = (CREDIT_KIND_SIGNED_STEP,
                      CREDIT_KIND_MICRO_CALIBRATION)



from _common import seq_sum as _seq_sum  # noqa: E402 — the canonical leaf (the per-module redeclaration is retired)


class GammaSchedule(Protocol):
    """Any γ schedule with the posteriors schedule face: ``gamma()``
    emits the γ in force for the NEXT observation; ``observe(outcome)``
    folds that outcome in (no peeking)."""

    def gamma(self) -> float: ...

    def observe(self, outcome) -> None: ...


def _resolve_schedule(gamma) -> GammaSchedule:
    """The γ face resolution. None → the SHIPPED default (the #428
    adaptive schedule, imported — single source of truth); a number → a
    constant schedule (the EX-2 calibration grid face, domain-validated
    (0, 1] by the store); a schedule-like object → itself. Anything else
    is a caller bug — fail fast at the boundary."""
    if gamma is None or isinstance(gamma, (int, float)) \
            and not isinstance(gamma, bool):
        from rlvr import posteriors as _posteriors  # noqa: PLC0415
        if gamma is None:
            return _posteriors.default_schedule()
        return _posteriors.gamma_constant(float(gamma))
    if hasattr(gamma, "gamma") and hasattr(gamma, "observe"):
        return gamma
    raise ValueError(
        f"gamma must be None (the shipped DTS default schedule), a "
        f"constant in (0, 1], or a gamma()/observe() schedule; got "
        f"{gamma!r:.80}")

_SIG_HASH_RE = re.compile(r"^[0-9a-f]{12}$")

# the unified-log dispatch detail marker feeds reindex's replay face
# (workspaces with no consolidated experience file). #804 usage merge:
# the former face 2 (the #432 usage log) is RETIRED — face 1 (the
# experience file) carries the usage columns since the merge and is
# the only (family, cell) source for live workspaces.
_FAMILY_DETAIL_RE = re.compile(r"\bmethod_family=([A-Za-z0-9-]+)")


# ---------------------------------------------------------------------------
# store protocol + faces
# ---------------------------------------------------------------------------

class QCellStore(Protocol):
    """The thin store seam — any append-order observation feed.

    scripts/rlvr/posteriors.py (#428, W2-T1) can implement this with the
    posterior bank's fold view; until then JSONLQStore reads the
    module's own append-only log. Dispatch rows (credit=None) are
    pending mass; only numeric credits enter the posterior fold.
    """

    def observations(self) -> list[dict]: ...


class InMemoryStore:
    """The protocol stub — composition/tests, no filesystem."""

    def __init__(self, rows: Iterable[dict] | None = ()):
        self._rows = [dict(r) for r in (rows or ())]

    def observations(self) -> list[dict]:
        return list(self._rows)


class JSONLQStore:
    """The default day-one store: the consolidated runs/experience.jsonl
    (#721 — the single substrate, #804 de-compat). The stamp filter keeps
    the file's other schemas out — only q-cell-obs rows ever enter the
    fold."""

    def __init__(self, root):
        self.root = Path(root)

    def observations(self) -> list[dict]:
        return _cl.read(self.root, "experience",
                        schema_prefix="q-cell-obs")


def default_store(ws) -> QCellStore:
    """Prefer the #428 posterior bank when its factory exists; else the
    JSONL face. Degrade is one rate-limited warn, never silent."""
    try:
        from rlvr import posteriors as _posteriors  # noqa: PLC0415
        factory = getattr(_posteriors, "q_cell_store", None)
        if callable(factory):
            return factory(ws)
        return JSONLQStore(ws)
    except ImportError:
        return JSONLQStore(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — degrade, loudly
        warn("q_cells.default_store",
             f"posterior bank unusable ({type(exc).__name__}: {exc}) "
             f"— JSONL fallback")
        return JSONLQStore(ws)


def dispatch_rows(ws) -> list[dict]:
    """The dispatch half of the consolidated observation log — the ONE
    read face behind the usage projections (#804 usage merge): trusted
    rows (the learner read face), dispatch source only."""
    rows = _seal.trusted_rows(JSONLQStore(ws).observations(),
                              op="q_cells.dispatch_rows")
    return [r for r in rows if isinstance(r, dict)
            and str(r.get("source") or "") == "dispatch"]


def settlement_rows(ws) -> list[dict]:
    """The settlement half of the consolidated observation log — the
    reward-carrying rows (settlement + credit-amendment source, credit
    present): trusted rows only, the read face behind the report and
    decision-primitive projections."""
    rows = _seal.trusted_rows(JSONLQStore(ws).observations(),
                              op="q_cells.settlement_rows")
    return [r for r in rows if isinstance(r, dict)
            and str(r.get("source") or "") in ("settlement",
                                               "credit-amendment")
            and r.get("credit") is not None]


def usage_family_map(ws) -> dict[str, str]:
    """Claim id -> the LAST declared family — the settle-side join of
    the learning→decision bridge. #804 usage merge: the former
    usage-log read (method_families.usage_family_map) projects the
    dispatch observation rows instead — the SAME substrate the fold
    consumes, one store per write event. Tolerant: family-less rows
    are skipped (the honest gap), never raise."""
    out: dict[str, str] = {}
    for row in dispatch_rows(ws):
        cid = str(row.get("claim") or "").strip()
        fam = str(row.get("method_family") or "").strip()
        if cid and fam:
            out[cid] = fam
    return out


def dispatch_method(ws, claim: str) -> dict | None:
    """The claim's declared method from its LAST dispatch row:
    ``{family, tools}``. None when the claim never dispatched (the
    honest gap — no fabricated method). #804 usage merge: the former
    usage-log read (crystallize.resolve_method over read_usage)."""
    cid = str(claim or "")
    found = None
    for row in dispatch_rows(ws):
        if str(row.get("claim") or "") != cid:
            continue
        fam = str(row.get("method_family") or "").strip()
        if not fam:
            continue
        found = {"family": fam,
                 "tools": [str(t) for t in (row.get("tools") or [])
                           if str(t).strip()]}
    return found


def usage_rows(ws) -> list[dict]:
    """The usage-ledger PROJECTION of the dispatch rows (#804 usage
    merge): ``{family, cell, claim}`` — the counting columns the
    vocabulary module's health face consumes, read from the single
    substrate."""
    return [{"family": str(r.get("method_family") or ""),
             "cell": str(r.get("claim") or ""),
             "claim": str(r.get("claim") or "")}
            for r in dispatch_rows(ws)]


# ---------------------------------------------------------------------------
# fold (γ discount on the read face; raw rows never rewritten)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CellCounts:
    """One (signature_hash, method_family) cell's γ-discounted masses."""
    signature_hash: str
    family: str
    success: float = 0.0
    failure: float = 0.0
    n_pending: int = 0

    @property
    def evidence(self) -> float:
        return self.success + self.failure


@dataclass(frozen=True)
class Fold:
    """The γ-discounted read view over a store's observations.

    ``unkeyed`` (#804 de-compat): rows without an ``arm_key`` — the
    pre-keyed old-log shape — bank NO mass and NO pending count; the
    counter IS the loud un-attributed gap (mirrors kunglao_log's
    null-actor gap: the missing attribution is the signal, never a
    fabricated bucket).

    ``inconsistent``: rows whose ``sampled_family`` disagrees with the
    arm_key family and that carry no explicit ``family_override``
    marker. They bank NO mass and NO pending count either — the
    sampler pair describes a different arm, so the row is the loud
    mis-attribution gap, counted and reported, never silently folded."""
    cells: dict[tuple[str, str], CellCounts] = field(default_factory=dict)
    unkeyed: int = 0
    inconsistent: int = 0

    def family_mass(self, family: str) -> tuple[float, float]:
        """(success, failure) mass over ALL signatures — the family
        global aggregate the anchor is built from.

        #545 keyed consumption: cells are keyed by the 4-dim arm_key
        (family|recipe|verif|tier) since WS1's dual-write, so the family
        aggregate pools every cell whose key's FAMILY PART matches
        (``family_of_action``) — legacy family-keyed cells match
        directly. Consumers that read by family (termination.alive,
        the anchor) are family-addressed, never key-addressed.

        numpy adoption (issue 420 Phase 2, README rule 1): the mass
        accumulation runs through _seq_sum — cell insertion order,
        bit-identical to the former += loop and interpreter-stable
        (builtin sum() went Neumaier in 3.12)."""
        cells = [(cell.success, cell.failure)
                 for (_sig, key), cell in self.cells.items()
                 if family_of_action(key) == family]
        return (_seq_sum([s for s, _ in cells]),
                _seq_sum([f for _, f in cells]))


def _credit_of(row: dict):
    c = row.get("credit")
    if isinstance(c, bool) or not isinstance(c, (int, float)):
        return None
    return float(c)


def _is_a1_row(row: dict) -> bool:
    """A macro reward row (``source: a1``) belongs to the claim-cell
    selection face ONLY — the audit/micro folds never bank it (its signed
    reward is not a step observation)."""
    return str(row.get("source") or "") == A1_SOURCE


def _phi_delta_of(row: dict) -> float:
    """The row's Φ movement (the #548 tiebreaker raw material); absent or
    non-numeric fields fail open to 0.0 (the bit-identity wall)."""
    pd = row.get("phi_delta")
    if isinstance(pd, bool) or not isinstance(pd, (int, float)):
        return 0.0
    return float(pd)


def _failure_delta_of(row: dict) -> float:
    """A #712 calibration row's signed Δfailure mass; absent or
    non-numeric -> 0.0 (success-only residual, fail-open)."""
    fd = row.get("failure_delta")
    if isinstance(fd, bool) or not isinstance(fd, (int, float)):
        return 0.0
    return float(fd)


def _admits_to_posterior(row: dict) -> bool:
    """#705 agent-level credit: verification credit CONFIRMS existing
    knowledge — it is recorded (the audit trail) but is inadmissible to
    the Beta posterior (success, failure AND n_pending). Absent or any
    other credit_kind is the solve path (bit-identical to pre-#705)."""
    return str(row.get("credit_kind") or "solve") != "verification"


def tiebroken_credit(credit: float, phi_delta) -> float:
    """The #548 tiebreaker on the credit read: clamp01(credit +
    PHI_TIEBREAK_WEIGHT · phi_delta). phi_delta=0/None is bit-identical
    to the raw credit (the branch makes the wall auditable)."""
    credit = max(0.0, min(1.0, float(credit)))
    pd = phi_delta if isinstance(phi_delta, (int, float)) \
        and not isinstance(phi_delta, bool) else 0.0
    if pd == 0.0:
        return credit
    return max(0.0, min(1.0, credit + PHI_TIEBREAK_WEIGHT * float(pd)))


def family_of_action(action_key: str) -> str:
    """The FAMILY part of a consumed action key: the arm_key's first
    segment (the 4-dim family|recipe|verif|tier shape; a 5-dim
    agent-conditioned key's first segment is equally the family)."""
    k = str(action_key or "")
    return k.split("|", 1)[0] if "|" in k else k


def _action_key_of(row: dict) -> str | None:
    """The row's consumption key: the arm_key column — or None when the
    row carries no key. #804 de-compat: the former bare method_family
    fallback (old logs folded into family cells) is retired; an unkeyed
    row is the loud un-attributed gap (``Fold.unkeyed``), never mass."""
    ak = str(row.get("arm_key") or "").strip()
    return ak or None


def _valid_propensity(value) -> float | None:
    """A finite [0, 1] propensity rounded to 6dp, else None (the
    boundary semantics: non-numeric, NaN and out-of-range all fail)."""
    if value is None or isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or not (0.0 <= v <= 1.0):
        return None
    return round(v, 6)


def attribution_arm(row: dict) -> str | None:
    """The family the row's logged ARM belongs to: the arm_key's first
    segment when keyed, else the bare method_family. None when the row
    names neither (the un-attributed gap)."""
    ak = str(row.get("arm_key") or "").strip()
    if ak:
        return family_of_action(ak)
    fam = str(row.get("method_family") or "").strip()
    return fam or None


def attribution_consistent(row: dict) -> bool:
    """Whether the row's (arm, sampler) pair is coherent.

    A row is coherent when it carries no sampler reconciliation at all
    (the settlement/replay writers do not stamp one), when the sampler's
    draw names the arm's own family, or when it carries the explicit
    ``family_override`` marker (the dispatch overrode the draw and said
    so). A row whose ``sampled_family`` disagrees with the arm family
    and has no marker is inconsistent: its propensity describes another
    family, so the fold and the off-policy readers must refuse it."""
    sampled = row.get("sampled_family")
    if not isinstance(sampled, str) or not sampled.strip():
        return True
    arm = attribution_arm(row)
    if arm is None:
        return True          # the unkeyed gap has its own counter
    if sampled.strip() == arm:
        return True
    return row.get("family_override") is True


def _decay_weights(rows: list[dict], schedule) -> list[float]:
    """Per-row γ^age weights over the credit stream (append-order age;
    no wall clock — machine-independent replay).

    Each row is decayed once per LATER observation, at THAT observation's
    event-time γ (no peeking: the schedule emits γ before the row's own
    credit is observed). A step_calibration residual occupies a stream
    position (it takes this row's γ weight) but is NOT an outcome — it
    never feeds the adaptive EMA (a signed clawback would drag the
    schedule's γ off its declared range)."""
    n = len(rows)
    gammas = [0.0] * n
    for i, row in enumerate(rows):
        gammas[i] = schedule.gamma()
        if str(row.get("credit_kind") or "") not in SIGNED_CREDIT_KINDS:
            schedule.observe(_credit_of(row))
    weights = [1.0] * n
    w = 1.0
    for i in range(n - 2, -1, -1):
        w *= gammas[i + 1]
        weights[i] = w
    return weights


# rc6 K15 AUDIT-FACE BOUNDARY: this legacy fold is read-only telemetry
# (cell_table / reindex / rl_digest display). DECISION faces never read
# it — claim selection / decision seeds read ``selection_fold`` (A1 rows
# only) and the arm-grain sampler reads ``micro_fold`` (signed step
# credit only).
def fold(store: QCellStore, gamma: float | GammaSchedule | None = None
         ) -> Fold:
    """DTS-discounted fold over the credit stream. The SHIPPED default
    (``gamma=None``) is the #428 adaptive schedule imported from the
    posterior store — a bare fold DISCOUNTS (owner ruling 2026-09-29:
    DTS replaces TS; a constant γ is only the explicit calibration
    face). Each row is decayed once per LATER observation, at THAT
    observation's event-time γ (no peeking: the schedule emits γ before
    the row's own credit is folded in) — for a constant γ this is
    exactly the γ^age weight:

        weight_i = Π_{k>i} γ_k        (γ_k emitted at row k's event time)

    Age = append-order distance from the END of the global credit stream
    (uniform tree decay; no wall clock — machine-independent replay).
    Pending rows (credit=None) count toward n_pending only, never
    posterior mass.

    #545 keyed consumption: rows group by the 4/5-dim arm_key
    (family|recipe|verif|tier[|agent]). #804 de-compat: the former
    bare-method_family fallback for key-less old-log rows is RETIRED —
    an unkeyed row banks no mass and no pending count and is counted in
    ``Fold.unkeyed`` (the loud un-attributed gap). The read face stays
    family-addressed through ``family_of_action`` / ``Fold.family_mass``.

    Attribution coherence: a row whose ``sampled_family`` disagrees with
    its arm family and carries no explicit ``family_override`` marker
    banks NO mass and NO pending count and is counted in
    ``Fold.inconsistent`` — its propensity describes a different arm,
    so folding it would mis-attribute the outcome. Marked override rows
    stay admissible (the dispatch recorded the decision explicitly).

    #548 tiebreaker: a row's effective credit runs through
    ``tiebroken_credit`` — PHI_TIEBREAK_WEIGHT · phi_delta before the
    [0,1] clamp; rows without phi_delta are bit-identical to the
    pre-change fold.

    issue-678 D-678.4a (TRACE observation band): a SETTLED credit in
    (0, OBSERVATION_BAND_CEIL] adds no cell mass — success and failure
    stay put (the information option is an observation, never a
    verdict); a genuine 0.0 still trains failure. The band keys on the
    raw settled credit; the tiebreaker only refines admissible rows.

    #705 agent-level credit: rows carrying
    ``credit_kind: "verification"`` are inadmissible — they contribute
    to neither success, failure, nor n_pending (verification confirms
    knowledge, it never produces it). Absent credit_kind is the solve
    path, bit-identical.

    #712 step-level credit: ``credit_kind: "step"`` rows are admissible
    dense observations (folded exactly like solve credit — (c, 1-c) per
    SubagentStop); ``credit_kind: "step_calibration"`` rows are the
    claim-terminal residual — signed Δsuccess (row ``credit``) and
    Δfailure (row ``failure_delta``) applied verbatim after the γ weight,
    outside the band and the tiebreak, and excluded from the γ EMA."""
    schedule = _resolve_schedule(gamma)
    # #799: the learner refuses unsealed/forged rows fail-closed (armed)
    obs = _seal.trusted_rows(store.observations(), op="q_cells.fold")
    rows = [r for r in obs
            if isinstance(r, dict) and _credit_of(r) is not None
            and _admits_to_posterior(r) and not _is_a1_row(r)]
    weights = _decay_weights(rows, schedule)
    cells: dict[tuple[str, str], CellCounts] = {}
    unkeyed = 0
    inconsistent = 0
    for i, row in enumerate(rows):
        raw_credit = _credit_of(row)
        weight = weights[i]
        action = _action_key_of(row)
        if action is None:
            # #804 de-compat: the un-attributed gap — the row is a real
            # outcome (it already advanced the γ chain above) but banks
            # NO cell mass: no key, no bucket, never a fabricated one.
            unkeyed += 1
            continue
        if not attribution_consistent(row):
            # the sampler pair names another arm — the row is a real
            # outcome (γ chain above) but its attribution is incoherent:
            # no mass, no bucket, the loud counted gap.
            inconsistent += 1
            continue
        key = (str(row.get("signature_hash") or ""), action)
        cell = cells.get(key)
        if cell is None:
            cell = CellCounts(key[0], key[1])
            cells[key] = cell
        if str(row.get("credit_kind") or "") in SIGNED_CREDIT_KINDS:
            # #712 signed mass deltas: the claim-terminal residual adds
            # Δsuccess/Δfailure VERBATIM (both may be negative — the
            # clawback face), so the cumulative mass lands on the
            # step-less endpoint. No band, no tiebreak, no clamp: a
            # residual is bookkeeping over what the steps banked.
            cells[key] = CellCounts(
                key[0], key[1],
                success=cell.success + weight * raw_credit,
                failure=cell.failure + weight * _failure_delta_of(row),
                n_pending=cell.n_pending)
            continue
        if 0.0 < raw_credit <= OBSERVATION_BAND_CEIL:
            # issue-678 D-678.4a: the TRACE information option is an
            # OBSERVATION, not a verdict — the cell records the row's
            # existence (zero mass) and the schedule/decay chain above
            # already consumed it; the band keys on the SETTLED credit,
            # never the tiebroken one (phi_delta refines admissible
            # rows, it never promotes an information option)
            continue
        credit = tiebroken_credit(raw_credit, row.get("phi_delta"))
        cells[key] = CellCounts(
            key[0], key[1],
            success=cell.success + weight * credit,
            failure=cell.failure + weight * (1.0 - credit),
            n_pending=cell.n_pending)
    for row in obs:
        if not isinstance(row, dict) or _credit_of(row) is not None:
            continue
        if not _admits_to_posterior(row):
            continue          # #705: verification rows are never pending
        action = _action_key_of(row)
        if action is None:
            # #804 de-compat: unkeyed pending rows are the same loud gap.
            unkeyed += 1
            continue
        if not attribution_consistent(row):
            inconsistent += 1
            continue
        key = (str(row.get("signature_hash") or ""), action)
        cell = cells.get(key) or CellCounts(key[0], key[1])
        cells[key] = CellCounts(cell.signature_hash, cell.family,
                                cell.success, cell.failure,
                                cell.n_pending + 1)
    return Fold(cells, unkeyed=unkeyed, inconsistent=inconsistent)


# ---------------------------------------------------------------------------
# hierarchical shrinkage
# ---------------------------------------------------------------------------

def cell_posterior(fold_view: Fold, signature_hash: str,
                   family: str, *,
                   feature_pool=None, warm_pool=None,
                   arm_key: str | None = None,
                   negative_pool=None,
                   macro_mean: float = 0.5) -> tuple[float, float]:
    """The SHRUNK Beta posterior used for sampling — (alpha, beta).

    Anchor = the family's global aggregate LEAVE-ONE-OUT (this cell's
    own counts excluded — a family observed only here has an empty
    anchor and stands on its local evidence alone, no self-echo). A
    nowhere-observed family yields the wide Beta(1,1) prior.

    ``arm_key`` (#545 keyed consumption): address the cell at the 4-dim
    action key (family|recipe|verif|tier). #804 de-compat: the former
    bare-family pooling tolerance is retired — a keyed read's local mass
    is ITS OWN cell only; the rest of the family stays in the
    leave-one-out anchor, so a key-addressed read never self-echoes its
    own family-grain history. ``arm_key=None`` is the FAMILY-GRAIN read:
    local is the (never banked) bare-family cell — effectively empty —
    and the anchor carries the whole family.

    #705 MARL: a 5-dim agent-conditioned key (…|agent) reads its OWN
    cell as local mass and does NOT pool the same-arm 4-dim cell into
    local — every peer's mass (other agents, the untyped pool) stays in
    the leave-one-out anchor, so knowledge transfers through the
    warm-start prior, never through forced pooling. The anchor is
    family_aggregate − local, so a cold agent cell inherits its peers
    by construction.

    ``negative_pool`` (#705, class-level dead ends): a duck-typed pool
    whose FAILURE mass is added to the anchor face under the SAME single
    SHRINK_CAP as every other anchor source. The guaranteed effect is a
    HIGHER β — the borrowed anchor is a failure pseudo-count, never a
    deletion — but the mean does NOT always fall: the anchor's own mean
    is (BASE_ALPHA + s_anchor)/(BASE_ALPHA + BASE_BETA + n_anchor), so a
    cell whose failures already sit below that mean can see a slight
    lift. Absent/None is bit-identical to the pre-change kernel.

    ``feature_pool`` (#460 Part B, predict-before-try) and ``warm_pool``
    (#545, the cross-task posterior store) are optional duck-typed
    pools (``.success``/``.failure``/``.rows`` — FeaturePool shape):
    their masses are added to the anchor masses BEFORE the single
    SHRINK_CAP, so the family/global pool stays the base borrow and
    total borrowed pseudo-observations never exceed the cap. None
    (default) or a zero-mass pool is bit-identical to the pre-change
    kernel — the determinism wall. The feature face pools every table
    row; the replay passes exclude_run by explicit run id
    (leave-instance-out is the replay's split, not a live-face filter)."""
    cell = fold_view.cells.get(
        (signature_hash, arm_key or family),
        CellCounts(signature_hash, family))
    s_local, f_local = cell.success, cell.failure
    # #804 de-compat: the #539/#545 legacy tolerance (a 4-dim key
    # POOLING the bare family cell into local, anchor subtracting both)
    # is retired — local mass is the addressed cell ONLY; every other
    # cell of the family stays in the leave-one-out anchor.
    fam_s, fam_f = fold_view.family_mass(family)
    s_anchor = max(fam_s - s_local, 0.0)
    f_anchor = max(fam_f - f_local, 0.0)
    if feature_pool is not None:
        s_anchor += float(feature_pool.success)
        f_anchor += float(feature_pool.failure)
    if warm_pool is not None:
        s_anchor += float(warm_pool.success)
        f_anchor += float(warm_pool.failure)
    if negative_pool is not None:
        s_anchor += float(negative_pool.success)
        f_anchor += float(negative_pool.failure)
    n_anchor = s_anchor + f_anchor
    if n_anchor <= 0.0:
        return (BASE_ALPHA + s_local, BASE_BETA + f_local)
    m = (BASE_ALPHA + s_anchor) / (
        BASE_ALPHA + BASE_BETA + n_anchor)
    # ECPO calibration: a context anchor below the noise floor falls
    # back to the macro reward mean instead of steering the draw on a
    # handful of rows.
    from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
    m = ecpo.anchor_fallback(m, n_anchor, float(macro_mean))
    w = min(SHRINK_CAP, n_anchor)
    return (BASE_ALPHA + w * m + s_local,
            BASE_BETA + w * (1.0 - m) + f_local)


# ---------------------------------------------------------------------------
# DTS call site 2: envelope method-family sampling
# ---------------------------------------------------------------------------

def _coerce_signature(state_signature) -> str:
    """Snapshot dict -> canonical hash; 12-hex string passes through.
    Anything else is a caller bug — fail fast at the boundary."""
    if isinstance(state_signature, Mapping):
        return ssig.signature_hash(dict(state_signature))
    if isinstance(state_signature, str) \
            and _SIG_HASH_RE.fullmatch(state_signature):
        return state_signature
    raise ValueError(
        f"state_signature must be a state_signature.snapshot() dict or a "
        f"12-hex signature hash; got {state_signature!r:.80}")


def _normalize_prior(candidates_with_llm_prior) -> dict[str, float]:
    if isinstance(candidates_with_llm_prior, Mapping):
        items = candidates_with_llm_prior.items()
    else:
        items = [(str(k), v) for k, v in candidates_with_llm_prior]
    prior: dict[str, float] = {}
    for family, p in items:
        if not isinstance(family, str) or not family.strip():
            raise ValueError(f"candidate family must be a token: {family!r}")
        if isinstance(p, bool) or not isinstance(p, (int, float)):
            raise ValueError(f"P_LLM({family}) must be numeric: {p!r}")
        p = float(p)
        if p < 0.0 or p != p:  # negative or NaN
            raise ValueError(f"P_LLM({family}) must be >= 0 and finite: {p}")
        prior[family.strip()] = p
    if not prior:
        raise ValueError("candidates_with_llm_prior is empty")
    if sum(prior.values()) <= 0.0:
        raise ValueError(
            "the LLM prior is REQUIRED (day-one ruling): at least one "
            "candidate must carry P_LLM > 0")
    return prior


def _feature_pools(features, feature_table,
                   prior: Mapping[str, float]) -> Mapping:
    """#460 Part B — the flag-gated pool resolution at call site 2.

    Returns {} (the inert no-op) unless the
    KUNGLAO_PREDICT_BEFORE_TRY flag is on AND both the features vector
    and a loadable table were supplied; otherwise one FeaturePool per
    candidate family. Any feature_prior failure degrades to {} (the
    seam is fail-open: a broken prior never breaks the sampler)."""
    if features is None or feature_table is None:
        return {}
    try:
        from rlvr import feature_prior as _fp  # noqa: PLC0415 — lazy
        if not _fp.enabled():
            return {}
        return _fp.pools_for_candidates(feature_table, features,
                                        prior.keys())
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open by design
        warn("q_cells.feature_pools", f"{type(exc).__name__}: {exc}")
        return {}


def _death_multiplier(death, family: str) -> tuple[float, dict | None]:
    """#461 Phase 2 (option-death) — one candidate's effective sampler
    multiplier + the additive receipt block.

    ``death`` is the duck-typed verdict mapping the sampler hosts
    thread (``{family → verdict}`` from rlvr.termination.verdicts);
    this module NEVER imports that face — verdicts are data. Absent
    verdict → (1.0, None): no multiplier, no receipt block, the draw
    bit-identical to the pre-change kernel (x · 1.0 is IEEE-exact). A
    non-mapping verdict degrades the same way (fail-open). A malformed
    multiplier (non-numeric, ≤ 0 — would DELETE the option, or > 1 —
    would AMPLIFY it) degrades to 1.0 with the receipt carrying the
    EFFECTIVE multiplier actually applied — the audit trail never lies
    about the arithmetic that ran."""
    if death is None:
        return 1.0, None
    verdict = death.get(family)
    if not isinstance(verdict, dict):
        return 1.0, None
    raw = verdict.get("weight_multiplier", 1.0)
    try:
        multiplier = float(raw)
        if not (0.0 < multiplier <= 1.0) or multiplier != multiplier:
            multiplier = 1.0
    except (TypeError, ValueError):
        multiplier = 1.0
    p_dead = verdict.get("p_dead")
    if isinstance(p_dead, bool) or not isinstance(p_dead, (int, float)):
        p_dead = None
    else:
        p_dead = round(float(p_dead), 9)
    return multiplier, {"dead": bool(verdict.get("dead")),
                        "p_dead": p_dead,
                        "weight_multiplier": multiplier}


def _beta_pdf(x: float, a: float, b: float) -> float:
    """Beta(a, b) density at x (endpoints guarded for a, b >= 1)."""
    if x <= 0.0:
        return b if a == 1.0 else 0.0
    if x >= 1.0:
        return a if b == 1.0 else 0.0
    ln = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
          + (a - 1.0) * math.log(x) + (b - 1.0) * math.log1p(-x))
    return math.exp(ln)


def _betacf(a: float, b: float, x: float) -> float:
    """The continued fraction of the incomplete beta (modified Lentz)."""
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
    h = d
    for m in range(1, 200):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > 1e-300 else 1e-300)
        c = 1.0 + aa / c
        if abs(c) < 1e-300:
            c = 1e-300
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            break
    return h


def _beta_cdf(x: float, a: float, b: float) -> float:
    """Regularized incomplete beta I_x(a, b) — the Beta(a, b) CDF."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


_GL_TABLES: dict[int, list[tuple[float, float]]] = {}


def _legendre_pair(n: int, x: float) -> tuple[float, float]:
    """(P_n(x), P_{n-1}(x)) by the three-term Legendre recurrence."""
    p0, p1 = 1.0, x
    for k in range(2, n + 1):
        p0, p1 = p1, ((2 * k - 1) * x * p1 - (k - 1) * p0) / k
    return p1, p0


def _gauss_legendre(n: int) -> list[tuple[float, float]]:
    """n-point Gauss-Legendre nodes/weights mapped to [0, 1] (cached)."""
    table = _GL_TABLES.get(n)
    if table is not None:
        return table
    table = []
    for i in range(1, n + 1):
        x = math.cos(math.pi * (i - 0.25) / (n + 0.5))
        dp = 1.0
        for _ in range(100):
            pn, pm1 = _legendre_pair(n, x)
            dp = n * (x * pn - pm1) / (x * x - 1.0)
            step = pn / dp
            x -= step
            if abs(step) < 1e-15:
                break
        table.append(((x + 1.0) / 2.0,
                      1.0 / ((1.0 - x * x) * dp * dp)))
    table.sort()
    _GL_TABLES[n] = table
    return table


def _selection_probabilities(
        params: Mapping[str, tuple[float, float, float]]) -> dict[str, float]:
    """Exact per-candidate win probability of the sampled-argmax draw:
    with score_i = theta_i · multiplier_i and independent
    theta_i ~ Beta(a_i, b_i),

        P(i wins) = ∫_0^1 f_i(x) · Π_{j≠i} F_j(min(1, x·m_i/m_j)) dx

    (Gauss-Legendre quadrature over the exact incomplete-beta CDF). The
    sampled-argmax law has no weight-share closed form — this is its
    exact selection probability."""
    names = sorted(params)
    if len(names) == 1:
        return {names[0]: 1.0}
    nodes = _gauss_legendre(64)
    out: dict[str, float] = {}
    for name in names:
        a_i, b_i, m_i = params[name]
        rivals = [(params[j][0], params[j][1], params[j][2])
                  for j in names if j != name]
        acc = 0.0
        for x, w in nodes:
            density = _beta_pdf(x, a_i, b_i)
            if density <= 0.0:
                continue
            prob = 1.0
            for a_j, b_j, m_j in rivals:
                t = x * m_i / m_j
                if t < 1.0:
                    prob *= _beta_cdf(t, a_j, b_j)
                    if prob <= 0.0:
                        break
            acc += w * density * prob
        out[name] = acc
    total = _seq_sum(list(out.values()))
    if total > 0.0:
        out = {name: value / total for name, value in out.items()}
    return out


def _sampler_rng(store: QCellStore,
                 rng: random.Random | None) -> random.Random:
    """The sampler's draw rng: an explicit rng pins the draw; a
    workspace-backed store advances the continuous decision stream; a
    pure in-memory store with no workspace keeps the anchor-deterministic
    replay default (composition/tests only)."""
    if rng is not None:
        return rng
    root = getattr(store, "root", None)
    if root is None:
        return random.Random(0)
    from rlvr import dts_stream  # noqa: PLC0415 — lazy leaf
    return dts_stream.decision_draw(root).rng


def sample_method_family(state_signature, candidates_with_llm_prior,
                         store: QCellStore, rng: random.Random | None = None,
                         gamma: float | GammaSchedule | None = None, *,
                         features: Mapping | None = None,
                         feature_table=None,
                         death: Mapping | None = None,
                         warm_pools: Mapping | None = None,
                         arm_context: Mapping | None = None,
                         negative_pools: Mapping | None = None) -> dict:
    """DTS call site 2 — sample ONE method family for envelope synthesis.

    Sampled-argmax law: theta_f ~ Beta(alpha + κ·(1−authority)·p_f,
    beta + κ·(1−authority)·(1−p_f)); score_f = theta_f · death
    multiplier, argmax wins (ties: name ascending). The fold runs under the
    shipped default schedule (gamma=None — the #428 adaptive DTS
    schedule, imported from the posterior store); the receipt's
    ``gamma`` reports the schedule's post-replay γ (the adaptive band —
    never pinned at 1.0). Pure: (fold, candidates, rng) -> receipt;
    every receipt number traces to store rows (逐句可归因). rng=None
    advances the workspace's continuous decision stream when the store
    is workspace-backed (its ``root`` is the workspace); a pure
    in-memory store with no workspace keeps the random.Random(0)
    anchor-deterministic replay default (composition/tests only —
    production callers thread the continuous decision stream).

    #460 Part B (predict-before-try): ``features`` + ``feature_table``
    activate the feature-conditioned prior ONLY when
    KUNGLAO_PREDICT_BEFORE_TRY is set AND both inputs are usable —
    per-candidate similarity pools (feature_prior.pools_for_candidates)
    ride the cell posterior as a second anchor source under the one
    SHRINK_CAP, and candidates with contributing rows carry an additive
    ``feature_prior`` receipt block. Any other state (flag off, no
    inputs, empty table) is byte-identical to the pre-change kernel.

    #461 Phase 2 (option-death termination): ``death`` is the optional
    duck-typed verdict mapping {family → verdict} the sampler hosts
    thread from rlvr.termination.verdicts (this module never imports
    that face — verdicts are data, not imports). A dead family's
    weight is multiplied by its verdict's weight_multiplier (ARM_FLOOR
    0.1 — floored, never zeroed: the PARK posture, still samplable,
    revivable by new alive evidence); the per-candidate receipt gains
    an additive ``death`` block (dead, p_dead, the EFFECTIVE
    multiplier). Absent/empty/all-alive(×1.0) leaves the draw
    byte-identical to the pre-change kernel; malformed multipliers
    fail open to 1.0 (never delete, never amplify).

    #545 warm start: ``warm_pools`` is the cross-task posterior store's
    per-candidate anchor pools ({family → duck-typed pool}); their
    LAMBDA-tempered masses ride the SAME anchor face as the feature
    pools (never a local-cell write), and candidates with contributing
    rows carry an additive ``posterior_store`` receipt block — the warm
    start is traceable, 逐句可归因. ``arm_context`` (recipe/verif/tier —
    the dispatch meta) keys the per-candidate cell read at the 4-dim
    arm_key; candidates carry an additive ``arm_key`` receipt field.
    Both None (default) = the pre-#545 sampler, byte-identical.

    #705 MARL: ``arm_context`` may carry an ``agent_type`` (the 5th arm
    key dim) so each worker type samples from its OWN cell, and
    ``negative_pools`` ({family → duck-typed pool} of CLASS-LEVEL dead
    ends, rlvr.marl.negative_pools) adds failure mass to the anchor
    face under the same SHRINK_CAP — candidates with contributing
    negative rows carry an additive ``negative_knowledge`` receipt
    block. Both absent = the pre-#705 sampler, byte-identical."""
    sig = _coerce_signature(state_signature)
    prior = _normalize_prior(candidates_with_llm_prior)
    schedule = _resolve_schedule(gamma)
    from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
    macro = ecpo.macro_mean(store.observations())
    fold_view = micro_fold(store, gamma=schedule)
    pools = _feature_pools(features, feature_table, prior)
    rng = _sampler_rng(store, rng)
    # deterministic fork order: a candidate reorder never reshuffles;
    # the draws advance one continuous stream in that order (never a
    # per-name child seed)
    order = sorted(prior)
    prior_total = _seq_sum(list(prior.values()))
    cand_doc: dict[str, dict] = {}
    weights: dict[str, float] = {}
    draw_params: dict[str, tuple[float, float, float]] = {}
    for family in order:
        ak = None
        if arm_context is not None:
            ak = arm_key(family,
                         str(arm_context.get("context_recipe")
                             or "facts_snapshot"),
                         str(arm_context.get("verification_mode")
                             or "none"),
                         arm_context.get("tier", 0),
                         arm_context.get("agent_type"))
        warm = (warm_pools or {}).get(family)
        neg = (negative_pools or {}).get(family)
        alpha, beta = cell_posterior(
            fold_view, sig, family,
            feature_pool=pools.get(family) if pools else None,
            warm_pool=warm, arm_key=ak, negative_pool=neg,
            macro_mean=macro)
        authority = _credit_authority(store, family)
        prior_mass = PRIOR_STRENGTH * max(0.0, 1.0 - authority)
        prior_mean = prior[family] / prior_total
        a, b = (alpha + prior_mass * prior_mean,
                beta + prior_mass * (1.0 - prior_mean))
        theta = rng.betavariate(a, b)
        multiplier, death_doc = _death_multiplier(death, family)
        weights[family] = theta * multiplier
        draw_params[family] = (a, b, multiplier)
        cand = {
            "p_llm": prior[family],
            "alpha": alpha,
            "beta": beta,
            "sampling_alpha": a,
            "sampling_beta": b,
            "theta": round(theta, 6),
            "weight": weights[family],
            "credit_authority": round(authority, 3),
        }
        if ak is not None:
            # additive field — no arm_context, no field (byte identity)
            cand["arm_key"] = ak
        if death_doc is not None:
            # additive block — no verdict, no block (byte identity)
            cand["death"] = death_doc
        pool = pools.get(family) if pools else None
        if pool is not None and pool.rows > 0:
            # additive block — a zero-row pool never rides the receipt
            cand["feature_prior"] = {
                "pool_success": round(pool.success, 9),
                "pool_failure": round(pool.failure, 9),
                "rows": pool.rows,
            }
        if warm is not None and warm.rows > 0:
            # additive block — the warm start is traceable to its rows
            cand["posterior_store"] = {
                "success": round(warm.success, 9),
                "failure": round(warm.failure, 9),
                "rows": warm.rows,
            }
        if neg is not None and neg.rows > 0:
            # additive block — #705 class-level dead end, traceable
            cand["negative_knowledge"] = {
                "success": round(neg.success, 9),
                "failure": round(neg.failure, 9),
                "rows": neg.rows,
            }
        cand_doc[family] = cand
    chosen = order[0]
    for family in order[1:]:
        if weights[family] > weights[chosen]:
            chosen = family
    selected = _selection_probabilities(draw_params)
    for family in order:
        cand_doc[family]["selection_probability"] = round(
            selected[family], 6)
    return {
        "schema": SAMPLE_SCHEMA,
        "signature_hash": sig,
        "family": chosen,
        "gamma": float(schedule.gamma()),
        "candidates": cand_doc,
    }


def q_cells_seed_state(ws) -> tuple[random.Random, int]:
    """THE shared per-round seed source for call site 2 — the #251
    contract f(store state, round): sha256 over the canonical A1
    selection-fold payload PLUS the round axis mixed INSIDE the hashed
    doc (priority_ratio.round_index, the convergence ledger's RAW
    snapshot-row count — single source, lazily imported to keep this
    module's import cost off every recorder call). The sample moves
    when A1 evidence moves OR the round advances — including the
    evidence-free cold workspace (distinct rounds produce distinct
    seeds; the #251 per-round-cold-start property, 462 design-review
    MEDIUM-1: the round used to be computed and returned but never
    hashed, freezing the cold draw); no wall clock anywhere.

    rc6 K15: the fold axis is ``selection_fold`` (A1 rows ONLY) — the
    legacy ladder / signed-step / judge rows are audit-only and CANNOT
    move a decision seed.

    The M3 (unit, round) anchor face: KUNGLAO_EVAL_ROUND_SEED — the eval
    matrix launcher's frozen per-(unit, round) pairing anchor, read
    through the registered int switch — mixes into the hashed payload as
    ONE more axis when present (a positive int). ABSENT (unset, empty, or
    malformed-to-default) = the byte-identical pre-anchor payload;
    PRESENT = the stream moves with the (unit, round) anchor (the matrix's
    N rounds decorrelate; equal anchor + fold + round pairs the arms'
    streams). The fold axis STAYS in the hash either way (a stalled round
    must not repeat one draw forever)."""
    from priority_ratio import round_index  # noqa: PLC0415
    rnd = round_index(ws)
    store = default_store(ws)
    schedule = _resolve_schedule(None)   # the shipped DTS default
    fold_view = selection_fold(store, gamma=schedule)
    payload = {
        "cells": sorted(
            [sig, fam, round(c.success, 9), round(c.failure, 9),
             c.n_pending]
            for (sig, fam), c in fold_view.cells.items()),
        "gamma_schedule": {
            "floor": schedule.gamma_floor,
            "ema_lambda": schedule.ema_lambda,
        },
        "round": rnd,
    }
    anchor = _round_seed_anchor()
    if anchor is not None:
        payload["anchor"] = anchor
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True,
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16)), rnd


#: the eval matrix's frozen (unit, round) pairing anchor env face
#: (M3) — the launcher derives one anchor per (unit, round) and
#: the child session carries it into the sampler here. Read ONLY
#: through the registered switch face (an undeclared read fails
#: closed). Non-positive or unparsable values mean ABSENT (the
#: registered int face degrades malformed text to its default 0) —
#: the byte-identical production face, never a crash inside a draw.
ROUND_SEED_ENV = "KUNGLAO_EVAL_ROUND_SEED"


def _round_seed_anchor() -> int | None:
    """The (unit, round) anchor as a positive int, or None when the
    face is absent (unset / empty / malformed-to-default / <= 0 — the
    launcher's derivation is a 16-hex-digit int, so a real anchor can
    never collide with the absent values)."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    value = runtime_switches.get_int(ROUND_SEED_ENV)
    return value if value > 0 else None


# ---------------------------------------------------------------------------
# recording faces (append-only; fail-open)
# ---------------------------------------------------------------------------

def _now() -> str:
    from harness_common import utc_now_z  # noqa: PLC0415
    return utc_now_z()


def _append_row(path: Path, row: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        import os
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        return True
    except OSError as exc:
        warn("q_cells.append", f"{type(exc).__name__}: {exc}")
        return False


def arm_key(method_family: str, context_recipe: str,
            verification_mode: str, tier, agent_type: str | None = None
            ) -> str:
    """#539 WS1: the 4-dim arm key (family|recipe|verif|tier) — the
    anti-explosion compromise: tool_sequence/budget/control ride as
    feature columns, never as key dimensions. Tier buckets to int.

    #705 MARL: a NON-EMPTY ``agent_type`` appends a fifth segment
    (family|recipe|verif|tier|agent) so each worker type addresses its
    OWN Beta cell. A falsy agent type produces the exact pre-#705
    4-dim string — the determinism wall (test_action_space_539 pins it;
    every golden that pins an arm key stays byte-identical)."""
    try:
        t = int(tier)
    except (TypeError, ValueError):
        t = 0
    base = f"{method_family}|{context_recipe}|{verification_mode}|{t}"
    agent = str(agent_type).strip() if agent_type is not None else ""
    return f"{base}|{agent}" if agent else base


def agent_of_action(action_key: str) -> str | None:
    """#705 MARL: the AGENT part of a consumed action key — the fifth
    segment of a 5-dim key, or None for a legacy 4-dim/family key."""
    parts = str(action_key or "").split("|")
    return parts[4] if len(parts) >= 5 and parts[4] else None


def _recipe_cols(recipe_id, recipe_propensity,
                 recipe_source) -> tuple[str | None, float | None,
                                         str | None]:
    """#695 boundary validation for the recipe triple — non-string ids,
    NaN / out-of-[0,1] propensities and foreign sources degrade to null
    with one warn each, never a raise (the #691 usage-row boundary
    semantics)."""
    rid_out, rprop_out, rsrc_out = None, None, None
    if isinstance(recipe_id, str) and recipe_id.strip():
        rid_out = recipe_id.strip()
    elif recipe_id is not None:
        warn("q_cells.append", f"non-string recipe_id dropped: {recipe_id!r}")
    if recipe_propensity is not None:
        if isinstance(recipe_propensity, bool) \
                or not isinstance(recipe_propensity, (int, float)):
            warn("q_cells.append",
                 f"non-numeric recipe_propensity dropped: "
                 f"{recipe_propensity!r}")
        else:
            v = float(recipe_propensity)
            if v == v and 0.0 <= v <= 1.0:   # finite + in-range (NaN fails)
                rprop_out = round(v, 6)
            else:
                warn("q_cells.append",
                     f"out-of-range recipe_propensity dropped: "
                     f"{recipe_propensity!r}")
    if recipe_source is not None:
        s = str(recipe_source).strip()
        if s in ("sampled", "declared", "none"):
            rsrc_out = s
        else:
            warn("q_cells.append",
                 f"foreign recipe_source dropped: {recipe_source!r}")
    return rid_out, rprop_out, rsrc_out
def _coerce_credit(credit, credit_kind, failure_delta):
    """The append boundary's credit validation: verdict credits
    clamp into [0,1] (the #429 §4 rail — the boundary never trusts
    input), a "step_calibration" credit is taken SIGNED with finite-only
    validation (the clawback's job is to be negative), an A1 reward row
    takes the signed episode reward verbatim (the macro signal is
    R = completion + milestones − quadrant-gated cost in [-1, 2]), a "signed_step"
    micro credit takes the signed sigmoid value and enforces the
    documented (-1, 1) band, and failure_delta is legal ONLY on a
    calibration row (ONE warn, else dropped). Returns
    ``(credit, failure_delta)``; invalid input drops to None."""
    kind = str(credit_kind or "")
    is_calibration = kind in SIGNED_CREDIT_KINDS
    is_signed = is_calibration or kind in (CREDIT_KIND_A1_REWARD,
                                           CREDIT_KIND_SIGNED_STEP)
    credit_out = None
    if credit is not None:
        if isinstance(credit, bool) or not isinstance(credit, (int, float)):
            warn("q_cells.append", f"non-numeric credit dropped: {credit!r}")
        elif is_signed:
            value = float(credit)
            if not math.isfinite(value):
                warn("q_cells.append",
                     f"non-finite signed credit dropped: {credit!r}")
            elif kind == CREDIT_KIND_SIGNED_STEP and not -1.0 <= value <= 1.0:
                warn("q_cells.append",
                     f"out-of-band signed step credit dropped: {credit!r}")
            else:
                credit_out = value
        else:
            credit_out = max(0.0, min(1.0, float(credit)))
    failure_delta_out = None
    if failure_delta is not None:
        if not is_calibration:
            warn("q_cells.append",
                 "failure_delta outside a calibration row dropped")
        elif isinstance(failure_delta, bool) or not isinstance(
                failure_delta, (int, float)):
            warn("q_cells.append",
                 f"non-numeric failure_delta dropped: {failure_delta!r}")
        elif not math.isfinite(float(failure_delta)):
            warn("q_cells.append",
                 f"non-finite failure_delta dropped: {failure_delta!r}")
        else:
            failure_delta_out = float(failure_delta)
    return credit_out, failure_delta_out


def _usage_cols(tier, tools, view: dict | None) -> tuple:
    """#804 usage merge: the usage-ledger columns at the append boundary —
    ``(tier_out, tools_out, triple_or_None)``. A non-int tier drops to
    None; tools keep stripped non-empty strings; a non-numeric / NaN /
    out-of-[0,1] propensity degrades to null (the #691 boundary
    semantics, moved verbatim from append_usage_row). A SUPPLIED view
    (even the all-None cold-sampler gap) emits the whole triple with
    explicit nulls inside — the reconciliation receipt, never a
    fabricated number; an unsupplied view emits nothing (the
    byte-identical legacy row, the #695 emission discipline)."""
    tier_out = None
    if tier is not None:
        try:
            tier_out = int(tier)
        except (TypeError, ValueError):
            warn("q_cells.append", f"non-int tier dropped: {tier!r}")
    tools_out = None
    if isinstance(tools, (list, tuple)):
        tools_out = [str(t).strip() for t in tools if str(t).strip()]
    elif tools is not None:
        warn("q_cells.append", f"non-list tools dropped: {tools!r:.80}")
    view = view if isinstance(view, dict) else None
    triple = None
    if view is not None:
        raw_prop = view.get("propensity")
        propensity = _valid_propensity(raw_prop)
        if raw_prop is not None and propensity is None:
            warn("q_cells.append",
                 f"invalid propensity dropped: {raw_prop!r}")
        sampled = view.get("sampled_family")
        prior = view.get("prior_source")
        triple = {"propensity": propensity,
                  "sampled_family": str(sampled).strip() if sampled else None,
                  "prior_source": str(prior).strip() if prior else None}
        if view.get("method_source"):
            triple["method_source"] = view["method_source"]
        if "probability_source" in view:
            triple["probability_source"] = view["probability_source"]
            triple["conditional_sampler_weight"] = _valid_propensity(
                view.get("conditional_sampler_weight"))
            triple["sampled_conditional_weight"] = _valid_propensity(
                view.get("sampled_conditional_weight"))
            triple["candidates"] = view.get("candidates", {})
            triple["candidate_sources"] = view.get("candidate_sources", {})
    return tier_out, tools_out, triple


def _attribution_cols(family: str, view: dict | None,
                      reason: str | None) -> dict:
    """The explicit attribution block for a DISPATCH row whose sampler
    reconciliation overrode the draw (the append face produces it only
    when a ``sampler_view`` is supplied; settlement/credit rows carry no
    sampler pair by design, which keeps the ledger's amendment and
    replay faces idempotent).

    The sampler reconciliation is coherent only when its draw names the
    row's own family. Otherwise the dispatch overrode the draw: the row
    must say so (``family_override`` + source + the recorded-reason
    slot, explicitly null when the dispatch recorded none) and the two
    probabilities must stay labelled — ``override_propensity`` is the
    override family's share under the sampler, ``sampled_propensity``
    is the draw's share. A bare ``propensity`` is never emitted for
    such a row (the append face nulls it), so a probability from one
    arm can never ride an arm_key of another.

    The round-strategy lead follows the same rule: when the composed
    lead names a different family than the dispatched one, the row
    records ``lead_override`` with the same recorded reason.

    New reconciliation views label conditional weights separately and
    leave external behavior probabilities unknown. Legacy adapters retain
    their explicitly named propensity fields.

    A coherent row (draw == family, no differing lead) returns {} — its
    row stays byte-identical to the pre-change shape."""
    if not isinstance(view, dict):
        return {}
    fam = str(family or "").strip()
    sampled = view.get("sampled_family")
    sampled = str(sampled).strip() if sampled else ""
    reason_txt = str(reason).strip()[:200] if reason else None
    out: dict = {}
    if sampled and fam and sampled != fam:
        out["family_override"] = True
        out["override_source"] = ("agent-reasoning" if reason_txt
                                  else "declared")
        # explicit even when absent: the override is recorded with its
        # reason slot, so the missing decision line stays visible.
        out["override_reason"] = reason_txt
        prop = (_valid_propensity(view.get("propensity"))
                if "probability_source" not in view else None)
        if prop is not None:
            out["override_propensity"] = prop
        sprop = (_valid_propensity(view.get("sampled_propensity"))
                 if "probability_source" not in view else None)
        if sprop is not None:
            out["sampled_propensity"] = sprop
    lead = view.get("round_lead")
    lead = str(lead).strip() if lead else ""
    if lead and fam and lead != fam:
        out["round_lead"] = lead
        out["lead_override"] = True
        out["lead_override_reason"] = reason_txt
    return out


def _dispatch_reason(prompt: str | None) -> str | None:
    """The dispatch's recorded-decision line (``agent-reasoning:``), the
    same face the deviation event and the recipe view read."""
    m = re.search(r'agent-reasoning:[ \t]*([^\n]+)', prompt or '',
                  re.IGNORECASE)
    if not m:
        return None
    return m.group(1).strip()[:200] or None


def _apply_attribution(row: dict, family: str, view: dict | None,
                       reason: str | None) -> None:
    """Write the attribution block onto one row (in place — the row is
    the append face's own fresh dict). When the row is an explicit
    override, the bare probability column is nulled so no draw-family
    propensity can pair with a foreign arm_key."""
    attr = _attribution_cols(family, view, reason)
    if not attr:
        return
    if attr.get("family_override") and "propensity" in row:
        row["propensity"] = None
    row.update(attr)


def _apply_cost_cols(row: dict, cost_t, cost_source,
                     arm_defaulted) -> None:
    """The settled spend + loud default marker (supplied keys only)."""
    cost_out, cost_src = _feed.coerce_cost(cost_t, cost_source)
    if cost_out is not None:
        row["cost_t"] = cost_out
        if cost_src:
            row["cost_source"] = cost_src
    if arm_defaulted:
        row["arm_defaulted"] = True


def _apply_reward_cols(row: dict, reward_block, rubric_version,
                       rubric_triggers, evidence_refs,
                       redteam_ref) -> None:
    """The A1/regime columns at the append boundary: emitted only when
    supplied (the additive-column discipline — legacy rows stay
    byte-identical)."""
    if isinstance(reward_block, dict):
        row["reward_block"] = dict(reward_block)
    if rubric_version is not None:
        row["rubric_version"] = int(rubric_version)
    if rubric_triggers:
        row["rubric_triggers"] = [str(t) for t in rubric_triggers]
    if evidence_refs:
        row["evidence_refs"] = [str(e) for e in evidence_refs]
    if redteam_ref:
        row["redteam_ref"] = str(redteam_ref)


def append_observation(ws, signature_hash: str, method_family: str,
                       credit: float | None = None, *, source: str,
                       claim: str | None = None,
                       agent: str | None = None,
                       dispatch_id: str | None = None,
                       ts: str | None = None,
                       fingerprint: str | None = None,
                       arm_key_col: str | None = None,
                       action_type: str | None = None,
                       phi_delta: float | None = None,
                       credit_kind: str | None = None,
                       recipe_id: str | None = None,
                       recipe_propensity: float | None = None,
                       recipe_source: str | None = None,
                       failure_delta: float | None = None,
                       reason: str | None = None,
                       reward: float | None = None,
                       confidence_band: str | None = None,
                       tier=None, tools=None, route_props=None,
                       sampler_view: dict | None = None,
                       override_reason: str | None = None,
                       cost_t=None, cost_source=None, arm_defaulted=None,
                       reward_block: dict | None = None,
                       rubric_version: int | None = None,
                       rubric_triggers: list | None = None,
                       evidence_refs: list | None = None,
                       redteam_ref: str | None = None) -> dict:
    """Append one observation row (the data spine). Credit clamps into
    [0,1] at this boundary (r_r is rail-clamped per #429 §4; the clamping
    belongs to the caller's rails but the boundary never trusts input).
    Fail-open: an unwritable log is one rate-limited warn, never an
    exception into the producer.

    #705 agent-level credit: ``credit_kind`` ("solve" | "verification")
    rides the row so the fold can apply the admission rule. Absent or
    "solve" is the pre-#705 path (the row carries no kind column).

    #695 recipe arms: the dispatch-time recipe triple rides the row as
    ``recipe_id`` / ``recipe_propensity`` / ``recipe_source`` (closed
    vocab sampled|declared|none). The three keys are emitted TOGETHER
    (explicit nulls inside) and ONLY when the view carries a recipe —
    every pre-#695 writer (``observe()``, the reindex faces) stays
    byte-identical. The boundary validates: non-string ids, NaN /
    out-of-[0,1] propensities and foreign sources degrade to null with
    one warn, never a raise.

    #712 step-level credit: a ``credit_kind`` of "step" keeps the normal
    [0,1] clamp (a dense step credit is still a bounded observation);
    "step_calibration" takes the credit SIGNED (the claim-terminal
    residual claws back mass — negative is its job) with finite-only
    validation, and may carry ``failure_delta`` (the signed Δfailure the
    fold applies verbatim). failure_delta outside a calibration row is
    dropped with ONE warn — the column has exactly one legal home.
    Attribution: when ``sampler_view`` reports a draw for a family other
    than ``method_family``, the row carries ``family_override`` plus the
    override source (and the recorded-reason slot) and the bare
    ``propensity`` is nulled — the override's own share rides
    ``override_propensity`` and the draw's share rides
    ``sampled_propensity``. Credit rows never carry a sampler pair, so
    the settlement ledger's mass and its idempotent amendment face stay
    untouched by the dispatch-row exclusion."""
    credit_out, failure_delta_out = _coerce_credit(
        credit, credit_kind, failure_delta)
    phi_out = None
    if phi_delta is not None:
        if isinstance(phi_delta, bool) or not isinstance(phi_delta,
                                                         (int, float)):
            warn("q_cells.append",
                 f"non-numeric phi_delta dropped: {phi_delta!r}")
        else:
            phi_out = round(float(phi_delta), 6)
    rid_out, rprop_out, rsrc_out = _recipe_cols(
        recipe_id, recipe_propensity, recipe_source)
    row = {
        "schema": OBS_SCHEMA,
        "ts": ts or _now(),
        "source": str(source),
        "signature_hash": str(signature_hash),
        "method_family": str(method_family),
        "claim": claim,
        "agent": agent,
        "dispatch_id": dispatch_id,
        "fingerprint": fingerprint,
        "credit": credit_out,
        # #539 WS1 dual-write: the 4-dim arm key + the policy's action
        # type. #545 WS2: the fold consumes the arm_key (family fallback
        # for old logs) and the phi_delta tiebreaker rides the credit
        # read (consumption-only — the row field is one optional column).
        "arm_key": arm_key_col,
        "action_type": action_type,
        "phi_delta": phi_out,
    }
    # #705 agent-level credit: the column is emitted ONLY for
    # "verification"; the solve path's row stays byte-identical.
    if credit_kind:
        row["credit_kind"] = str(credit_kind)
    # #695: the recipe triple rides TOGETHER, only when the view names
    # a recipe (the none-gap row stays byte-identical; "none" never trips).
    if rid_out is not None:
        row["recipe_id"] = rid_out
        row["recipe_propensity"] = rprop_out
        row["recipe_source"] = rsrc_out
    _feed.apply_route_props(row, route_props)
    # #712: the signed Δfailure rides only a calibration row (the guard
    # above already refused every other home).
    if failure_delta_out is not None:
        row["failure_delta"] = failure_delta_out
    # the amendment audit reason — emitted only when set (absent = the
    # byte-identical legacy row).
    if reason:
        row["reason"] = str(reason)
    # #799 R2b: the event-stream documentation columns — the settlement
    # line names WHAT reward banked and at WHICH band (production: both
    # had zero presence in the stream). Absent when not supplied = the
    # byte-identical legacy row (the additive-column discipline).
    if reward is not None:
        row["reward"] = round(float(reward), 6)
    if confidence_band:
        row["confidence_band"] = str(confidence_band)
    # the A1 reward row's decomposition + the settlement regime stamp
    _apply_reward_cols(row, reward_block, rubric_version, rubric_triggers,
                       evidence_refs, redteam_ref)
    # #804 usage merge: the usage-ledger columns ride the dispatch row
    # additively — defaults/absence keep the row byte-identical.
    tier_out, tools_out, usage_triple = _usage_cols(
        tier, tools, sampler_view)
    if tier_out:
        row["tier"] = tier_out
    if tools_out:
        row["tools"] = tools_out
    if usage_triple is not None:
        row.update(usage_triple)
    # attribution coherence: a dispatch that overrode the sampler's draw
    # marks the row explicitly and keeps the two probabilities labelled.
    _apply_attribution(row, str(method_family), sampler_view,
                       override_reason)
    _apply_cost_cols(row, cost_t, cost_source, arm_defaulted)
    row = _seal.sign_row(row)  # #799: every q-cell row seals at write
    appended = _cl.append(ws, "experience", row)
    return {"appended": appended, "row": row}


def observe(ws, signature_hash: str, method_family: str,
            credit: float, *, arm_key: str | None = None) -> dict:
    """The settlement feed: one (signature_hash, method_family, credit)
    observation — the observation interface as DATA (the W2-T4
    settlement wiring calls this from settled round_credit rows).

    #804 de-compat: the keyed bank face — an ``arm_key`` supplied here
    rides the row so the fold banks it; a row banked WITHOUT one is the
    loud un-attributed gap (``Fold.unkeyed``), never family mass."""
    return append_observation(ws, signature_hash, method_family, credit,
                              source="settlement",
                              arm_key_col=arm_key)


# ---------------------------------------------------------------------------
# censored rows — the #955 interruption record
# ---------------------------------------------------------------------------

#: the #955 CENSORED(env, reason) row kind, riding the SAME consolidated
#: experience substrate. NOT a trajectory row: a censored sample carries
#: no (s, a, r) — it records that the rollout died exogenously and that
#: the direction posterior must stay SILENT about it. The trajectory
#: prefix filter above already keeps it out of the fold and the pandas
#: projection by construction; censored_rows() is its read face.
SCHEMA_CENSORED = "censored/1"


def append_censored(ws, env: str, reason: str, *, source: str,
                    claim: str | None = None,
                    rollout_id: str | None = None,
                    direction: str | None = None,
                    ts: str | None = None) -> dict:
    """Append one CENSORED(env, reason) row (the #955 schema face, the
    standard append pattern: schema stamp + boundary validation + fail-
    open append + the #799 seal). ``env`` MUST be one of the
    interruption classifier's closed env classes (a foreign class is a
    caller error — ValueError, the boundary never invents a vocabulary
    entry). ``claim`` / ``rollout_id`` / ``direction`` ride only when
    supplied (the additive-column discipline: a bare censored row is
    byte-stable). The row NEVER feeds the fold or any posterior — that
    is the censoring semantics, enforced by the trajectory prefix wall."""
    from rlvr import interruption as _itv  # noqa: PLC0415 — lazy, cycle-free
    env_out = str(env or "").strip()
    if env_out not in _itv.ENV_CLASSES:
        raise ValueError(
            f"q_cells.append_censored: env {env!r} not in the closed "
            f"env-class vocabulary {list(_itv.ENV_CLASSES)}")
    if not str(source or "").strip():
        raise ValueError("q_cells.append_censored: source must be non-empty")
    row: dict = {
        "schema": SCHEMA_CENSORED,
        "ts": ts or _now(),
        "source": str(source),
        "env": env_out,
        "reason": str(reason or ""),
        "censored": True,
    }
    if claim:
        row["claim"] = str(claim)
    if rollout_id:
        row["rollout_id"] = str(rollout_id)
    if direction:
        row["direction"] = str(direction)
    row = _seal.sign_row(row)  # #799: every q-cell row seals at write
    appended = _cl.append(ws, "experience", row)
    return {"appended": appended, "row": row}


def censored_rows(ws) -> list[dict]:
    """Every sealed censored/1 row, append order (the #955 link-12
    cross-run read face: the censored record survives the process)."""
    return _seal.trusted_rows(
        _cl.read(ws, "experience", schema_prefix="censored"),
        op="q_cells.censored_rows")


# ---------------------------------------------------------------------------
# v2 trajectory rows — the (s,a,r) ledger face (#878)
# ---------------------------------------------------------------------------

#: the v2 row kinds riding the SAME consolidated experience substrate:
#: an action row records the DECIDED action (the ``a``), a result row
#: records the step outcome + reward (the ``r``) and — once the credit
#: face ran (#883) — the R_t / A_t credit columns. Old q-cell-obs/1
#: rows are untouched and keep parsing (backward-compatible reads).
SCHEMA_ACTION_V2 = "q-cell-action/1"
SCHEMA_RESULT_V2 = "q-cell-result/1"
_TRAJECTORY_PREFIXES = ("q-cell-obs", "q-cell-action", "q-cell-result")


def _v2_nonempty(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"q_cells.v2.{field}: must be a non-empty string")
    return value


def _v2_num(value, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value):
        raise ValueError(f"q_cells.v2.{field}: must be a finite number")
    return float(value)


def _v2_jsonable(value, field: str) -> None:
    """The v2 payload boundary's serializability wall: a value that
    json.dumps refuses would fail LATER, inside _cl.append's write —
    warn-and-False there, which for a fail-closed face means the whole
    row silently vanishing. Reject it HERE, loudly (#879 review)."""
    try:
        json.dumps(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"q_cells.v2.{field}: must be JSON-serializable "
            f"({type(exc).__name__})") from None


def _v2_budget(budget) -> dict:
    if budget is None:
        return {}
    if not isinstance(budget, dict):
        raise ValueError("q_cells.v2.budget: must be a mapping")
    wall_s = _v2_num(budget.get("wall_s"), "budget.wall_s")
    if wall_s < 0.0:
        raise ValueError("q_cells.v2.budget.wall_s: must be >= 0")
    max_calls = budget.get("max_calls")
    if max_calls is not None and (isinstance(max_calls, bool)
                                  or not isinstance(max_calls, int)
                                  or max_calls < 1):
        raise ValueError(
            "q_cells.v2.budget.max_calls: must be None or an int >= 1")
    return {"wall_s": wall_s, "max_calls": max_calls}


def _append_v2(ws, row: dict) -> dict:
    """The v2 append tail — the SAME seal + consolidated-ledger path
    every q-cell row takes (single-writer flock inside _cl.append)."""
    row = _seal.sign_row(row)
    return {"appended": _cl.append(ws, "experience", row), "row": row}


def append_action(ws, kind: str, rollout_id: str, target: str, *,
                  step_id=None, params=None, budget=None,
                  policy_version=None, state_snapshot=None,
                  ts=None) -> dict:
    """Record ONE decided action — the ``a`` of the (s,a,r) triple
    (#878). The row is the loop's decision trace. The issue-924 param spec
    wall lives HERE (the landing wall) and in core.actions.parse_action
    (the boundary) — ONE table (rlvr.action_params), enforced twice:
    kind validation, required/optional/unknown params, and the
    effective-params normalization (optional-absent recorded at their
    explicit defaults) all resolve through it — the ledger no longer
    merely trusts the producer's vocabulary. ``state_snapshot`` (#879)
    rides the state the action was decided from — the ``s`` axis as an
    additive column; absent = not recorded, never fabricated.

    Fail-CLOSED on structural garbage AND spec violations — unlike the
    telemetry faces: a silently-dropped action row would hollow the
    trajectory the credit face replays. A raise here is a loop bug
    surfacing."""
    rid = _v2_nonempty(rollout_id, "rollout_id")
    tgt = _v2_nonempty(target, "target")
    kind_out = _v2_nonempty(kind, "kind")
    sid = None if step_id is None else _v2_nonempty(step_id, "step_id")
    params = _action_params.normalize_params(kind_out, params)
    _v2_jsonable(params, "params")
    if state_snapshot is not None:
        if not isinstance(state_snapshot, dict):
            raise ValueError(
                "q_cells.v2.state_snapshot: must be a mapping")
        state_snapshot = dict(state_snapshot)
        _v2_jsonable(state_snapshot, "state_snapshot")
    row = {
        "schema": SCHEMA_ACTION_V2,
        "ts": ts or _now(),
        "kind": kind_out,
        "rollout_id": rid,
        "step_id": sid,
        "target": tgt,
        "params": dict(params),
    }
    budget_doc = _v2_budget(budget)
    if budget_doc:
        row["budget"] = budget_doc
    if policy_version is not None:
        row["policy_version"] = _v2_nonempty(policy_version,
                                             "policy_version")
    if state_snapshot is not None:
        row["state_snapshot"] = state_snapshot
    return _append_v2(ws, row)


def append_result(ws, rollout_id: str, step_id: str, *, r_t=None,
                  verified: bool, cost: float = 0.0, verdict: str = "",
                  evidence_refs=(), summary: str = "",
                  R_t=None, A_t=None, ts=None) -> dict:
    """Record ONE step result — the ``r`` of the (s,a,r) triple
    (#878). ``r_t`` is the step's immediate reward (None = pending —
    the settlement has not priced the step yet); ``R_t`` / ``A_t``
    ride ADDITIVELY once the credit face (#883) computed the return
    and advantage — absent columns mean not-yet-credited, never zero.
    Fail-closed on structural garbage (same posture as append_action)."""
    rid = _v2_nonempty(rollout_id, "rollout_id")
    sid = _v2_nonempty(step_id, "step_id")
    if not isinstance(verified, bool):
        raise ValueError("q_cells.v2.verified: must be a bool")
    r_out = None if r_t is None else _v2_num(r_t, "r_t")
    rt_out = None if R_t is None else _v2_num(R_t, "R_t")
    at_out = None if A_t is None else _v2_num(A_t, "A_t")
    cost_out = _v2_num(cost, "cost")
    if cost_out < 0.0:
        raise ValueError("q_cells.v2.cost: must be >= 0")
    row = {
        "schema": SCHEMA_RESULT_V2,
        "ts": ts or _now(),
        "rollout_id": rid,
        "step_id": sid,
        "r_t": r_out,
        "verified": verified,
        "cost": round(cost_out, 6),
        "verdict": str(verdict),
        "evidence_refs": [str(e) for e in evidence_refs],
        "summary": str(summary),
    }
    if rt_out is not None:
        row["R_t"] = round(rt_out, 6)
    if at_out is not None:
        row["A_t"] = round(at_out, 6)
    return _append_v2(ws, row)


def trajectory_rows(ws) -> list[dict]:
    """The v2 trajectory read face (#878): EVERY q-cell-* row of the
    consolidated experience ledger in append order — observations
    (old), actions, results — sealed rows only. Old q-cell-obs/1 rows
    parse unchanged (backward-compatible reads): the file is a
    multi-schema stream and the read face never rewrites a row."""
    return _seal.trusted_rows(
        _cl.read(ws, "experience", schema_prefix=_TRAJECTORY_PREFIXES),
        op="q_cells.trajectory_rows")


def _match_pending_dispatch(ws, dispatch_id: str) -> dict | None:
    """The LATEST pending dispatch row carrying this identity (claim id
    or explicit dispatch_id) — the ONE match face shared by the #462 W5
    settlement bank, the #712 step-credit bank and its claim-terminal
    calibration. Pending means source=dispatch + credit=None (banked rows
    carry a numeric credit and can never be re-matched). None = the
    honest gap — no row, never a fabricated bucket."""
    did = str(dispatch_id or "")
    rows = _seal.trusted_rows(JSONLQStore(ws).observations(),
                              op="q_cells.match_pending")
    for row in reversed(rows):
        if not isinstance(row, dict) \
                or str(row.get("source") or "") != "dispatch" \
                or row.get("credit") is not None:
            continue
        if did and (str(row.get("claim") or "") == did
                    or str(row.get("dispatch_id") or "") == did):
            return row
    return None


def observe_settlement(ws, dispatch_id: str, credit,
                       *, phi_delta: float | None = None,
                       credit_kind: str = "solve",
                       reward: float | None = None,
                       confidence_band: str | None = None,
                       reason: str | None = None,
                       cost_t=None) -> dict:
    import asyncio as _asyncio
    try:
        _t = _asyncio.current_task()
    except RuntimeError:
        _t = None  # no running loop = a synchronous caller
    assert _t is None, (
        f"observe_settlement called from async context ({_t.get_name()}) — "
        "credit-attribution updates are synchronous-only (A15)")
    """THE settlement feed's match-and-bank face (issue 462 W5): bank one
    settled round credit into the q cell the dispatch opened.

    Matches the LATEST pending dispatch row carrying this dispatch
    identity — the envelope's claim id (what the production ALLOW tail
    records; the row's explicit ``dispatch_id`` field is the test/
    override face) — or the honest gap. Banked rows stay pending forever
    (the log is append-only and never rewritten): a repeat settlement of
    the SAME dispatch id cannot double-bank because identical replays
    are refused by the ledger and any re-settlement (the late-cite
    amendment) is blocked from re-banking by the settlement-presence
    guard in scalar.settle_round_credit; a future ledger PRUNE +
    re-settle of the same claim would re-bank into the stale row — the
    named v1 limitation. The credit arriving here is the settled #433
    ladder value (verified = admission
    ticket, cited-toward-stage = value — the ladder ran upstream in
    scalar.round_credit); the append boundary clamps it into [0, 1]
    (r_r is rail-clamped per #429 §4). No matching dispatch row is the
    honest gap: no row, never a fabricated bucket. Fail-open: telemetry
    never breaks settlement.

    The matched dispatch row's ``arm_key``/``fingerprint``/recipe triple
    ride the settlement row and the result, so the credit banks against
    the DISPATCH-RECORDED arm with no second scan (#545, #695); the
    ``credit_kind`` decomposition (#705) keeps verification rows out of
    the Beta while ``beta_updated`` reports it. The optional ``reward``
    / ``confidence_band`` columns (#799) self-document the settled band
    when supplied; absent keeps the legacy row byte-identical."""
    did = str(dispatch_id or "")
    kind = "verification" if str(credit_kind or "").strip() == \
        "verification" else "solve"
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            warn("q_cells.observe_settlement",
                 f"no pending dispatch row for {did!r} — credit not "
                 f"banked (the honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        bank_cost, cost_src = _feed.bank_cost(ws, match, cost_t)
        out = append_observation(ws, str(match.get("signature_hash")),
                                 str(match.get("method_family")), credit,
                                 source="settlement",
                                 claim=match.get("claim"),
                                 agent=match.get("agent"),
                                 dispatch_id=did,
                                 fingerprint=match.get("fingerprint"),
                                 arm_key_col=match.get("arm_key"),
                                 phi_delta=phi_delta,
                                 # the solve path emits NO kind column —
                                 # the default row stays byte-identical
                                 # to pre-#705; only verification marks.
                                 credit_kind=(kind if kind == "verification"
                                              else None),
                                 # #695: credit banks against the
                                 # DISPATCH-RECORDED recipe (ITT) —
                                 # the triple rides the settlement row
                                 recipe_id=match.get("recipe_id"),
                                 recipe_propensity=match.get(
                                     "recipe_propensity"),
                                 recipe_source=match.get("recipe_source"),
                                 # #799 R2b: the settlement line carries
                                 # the reward + confidence band (absent
                                 # when not supplied — legacy rows
                                 # byte-identical).
                                 reward=reward,
                                 confidence_band=confidence_band,
                                 # the owning settlement face's marker
                                 # (emitted only when set — the default
                                 # row stays byte-identical)
                                 reason=reason,
                                 cost_t=bank_cost,
                                 cost_source=cost_src)
        _feed.emit_bank_events(
            ws, out.get("row") if out.get("appended") else None)
        # the #1236 env reference rides the RECEIPT (never the reward
        # math): the claim's provenance-verified evidence mass at
        # settlement — a reference reading for the ruling faces
        try:
            from evidence_dag import claim_evidence_ratio  # noqa: PLC0415
            env_reading = claim_evidence_ratio(
                ws, str(match.get("claim") or ""))
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — a reference, never the bank
            warn("q_cells.env_reading", f"{type(exc).__name__}: {exc}")
            env_reading = None
        return {"appended": out["appended"], "matched": True,
                "reason": None if out["appended"] else "write-failed",
                "dispatch_id": did,
                "credit_kind": kind,
                "beta_updated": bool(out["appended"] and kind == "solve"),
                "env": env_reading,
                "signature_hash": match.get("signature_hash"),
                "method_family": match.get("method_family"),
                "arm_key": match.get("arm_key"),
                "fingerprint": match.get("fingerprint"),
                "recipe_id": match.get("recipe_id"),
                "recipe_propensity": match.get("recipe_propensity"),
                "recipe_source": match.get("recipe_source")}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.observe_settlement", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": kind, "beta_updated": False}


def _step_ceiling(did: str, credit, evidence_seal) -> float:
    """#799 pin: when armed, a step credit above the unverified floor
    banks at the floor unless the caller carries a VALID sealed evidence
    doc (``kind: step-evidence`` naming this dispatch and credit) —
    worker-typed PROVEN alone can no longer settle 1.0. Unarmed = the
    legacy face byte-identically."""
    from rlvr import step_credit as _sc  # noqa: PLC0415
    floor = _sc.CREDIT_BY_CLASS[_sc.UNVERIFIED]
    if credit is None:
        return credit
    credit = max(0.0, min(1.0, float(credit)))
    if not _seal.armed() or credit <= floor:
        return credit
    ok, why = ((False, "no evidence seal") if evidence_seal is None
               else _seal.verify_row(evidence_seal))
    if ok and str(evidence_seal.get("kind") or "") == "step-evidence" \
            and str(evidence_seal.get("dispatch_id") or "") == did \
            and abs(float(evidence_seal.get("credit") or -1.0)
                    - credit) <= 1e-9:
        return credit
    warn("q_cells.step_ceiling",
         f"step credit {credit} for {did!r} demoted to the unverified "
         f"floor {floor} ({why or 'invalid evidence seal'}) — worker-"
         f"typed status alone cannot settle 1.0 (#799)")
    return floor


def _bank_matched(ws, did: str, match: dict, credit, *,
                  kind: str, failure_delta: float | None = None,
                  reason: str | None = None,
                  evidence_seal: dict | None = None) -> dict:
    import asyncio as _asyncio
    try:
        _t = _asyncio.current_task()
    except RuntimeError:
        _t = None  # no running loop = a synchronous caller
    assert _t is None, (
        f"_bank_matched called from async context ({_t.get_name()}) — "
        "credit-attribution updates are synchronous-only (A15)")
    """Append one credit row into the matched dispatch's cell and shape
    the shared result dict (the #712 faces' common tail: same keys
    observe_settlement returns, so callers — strategy store, case-
    posterior leg — read one shape). ``reason`` rides the row only when
    set (the amendment audit face). #799: step rows pass the ceiling —
    above-floor credit needs a valid evidence seal when armed."""
    if kind == CREDIT_KIND_STEP:
        credit = _step_ceiling(did, credit, evidence_seal)
    bank_cost, cost_src = _feed.settle_cost(ws, match)
    out = append_observation(ws, str(match.get("signature_hash")),
                             str(match.get("method_family")), credit,
                             source=("credit-amendment"
                                     if kind == CREDIT_KIND_CREDIT_AMENDMENT
                                     else "settlement"),
                             claim=match.get("claim"),
                             agent=match.get("agent"),
                             dispatch_id=did,
                             fingerprint=match.get("fingerprint"),
                             arm_key_col=match.get("arm_key"),
                             credit_kind=kind,
                             failure_delta=failure_delta,
                             reason=reason,
                             cost_t=bank_cost,
                             cost_source=cost_src)
    return {"appended": out["appended"], "matched": True,
            "reason": None if out["appended"] else "write-failed",
            "dispatch_id": did,
            "credit_kind": kind,
            "beta_updated": bool(out["appended"]),
            "signature_hash": match.get("signature_hash"),
            "method_family": match.get("method_family"),
            "arm_key": match.get("arm_key"),
            "fingerprint": match.get("fingerprint"),
            "row": out["row"]}


def _match_banked_row(ws, dispatch_id: str) -> dict | None:
    """The LATEST banked row (settlement or amendment source)
    carrying this identity — the prune-safe identity fallback. A
    pruned dispatch row never orphans a correction: the banked row's
    own signature/method_family/arm_key ARE the cell address."""
    did = str(dispatch_id or "")
    rows = _seal.trusted_rows(JSONLQStore(ws).observations(),
                              op="q_cells.match_banked")
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        if str(row.get("source") or "") not in ("settlement",
                                                "credit-amendment"):
            continue
        if row.get("credit") is None:
            continue
        if did and (str(row.get("claim") or "") == did
                    or str(row.get("dispatch_id") or "") == did):
            return row
    return None


def banked_mass(ws, dispatch_id: str) -> tuple[float, float, int] | None:
    """(success, failure, n_rows) — the fold has banked the fold has banked for this
    identity — the amendment's operand, read from the SAME append-only
    log the fold consumes (the residual posture: what actually banked, never a
    parallel tally that could drift). Solve rows contribute their
    tiebroken credit (a band-valued row is the information option:
    zero mass, existence only); verification rows are inadmissible to
    the posterior (the fold skips them — so does this read); signed
    kinds contribute verbatim; step rows are NOT included
    (``step_credit_totals`` owns that leg — sum them at the call
    site); a row whose sampler attribution is incoherent is refused by
    the fold, so it is refused here too (the attribution admission
    mirrors the fold; the unkeyed legacy gap is outside this identity
    key's scope). **None = the log could not be read** — callers must
    treat None as "skip this pass" (an empty read and an unreadable
    read are different facts; conflating them would fire a full-target
    over-amendment)."""
    did = str(dispatch_id or "")
    s = f = 0.0
    n = 0
    try:
        for row in _seal.trusted_rows(JSONLQStore(ws).observations(),
                                      op="q_cells.banked_mass"):
            if not isinstance(row, dict):
                continue
            if str(row.get("source") or "") not in ("settlement",
                                                    "credit-amendment"):
                continue
            if not (did and (str(row.get("claim") or "") == did
                             or str(row.get("dispatch_id") or "") == did)):
                continue
            c = _credit_of(row)
            if c is None:
                continue
            if str(row.get("credit_kind") or "") in (
                    CREDIT_KIND_STEP, CREDIT_KIND_JUDGE_BONUS,
                    CREDIT_KIND_SIGNED_STEP, CREDIT_KIND_MICRO_CALIBRATION):
                continue          # step/bonus/signed micro mass: the micro
                                  # feed owns that leg (signed_step_mass)
            if not _admits_to_posterior(row):
                continue          # verification: never banked, never read
            if not attribution_consistent(row):
                continue          # incoherent pair: the fold refuses it
            n += 1
            if str(row.get("credit_kind") or "") in SIGNED_CREDIT_KINDS:
                s += c
                f += _failure_delta_of(row)
                continue
            if 0.0 < c <= OBSERVATION_BAND_CEIL:
                continue          # the information option — no mass
            t = tiebroken_credit(c, row.get("phi_delta"))
            s += t
            f += 1.0 - t
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the settle
        warn("q_cells.banked_mass", f"{type(exc).__name__}: {exc}")
        return None
    return round(s, 6), round(f, 6), n


def _mass_targets(credit) -> tuple[float, float]:
    """The band-aware mass endpoint of one ladder value (the step-residual
    target half, single-sourced for the amendment face): clamp01, and a
    band-valued value is the information option — (0, 0). Both halves
    are rounded to 6 dp — the SAME grid the banked read and the delta
    rounding live on; an unrounded target could sit on a 6-dp half
    point and the delta would oscillate ±1e-6 forever (the review's
    non-idempotence finding)."""
    settled = round(max(0.0, min(1.0, float(credit))), 6)
    if 0.0 < settled <= OBSERVATION_BAND_CEIL:
        return 0.0, 0.0
    return settled, round(1.0 - settled, 6)


def amend_settlement(ws, dispatch_id: str, target_credit,
                     *, reason: str | None = None) -> dict:
    """The ledger-correction face — move a dispatch's banked mass
    to the corrected ladder value with ONE signed ``credit_amendment``
    row (same verbatim semantics as the residual semantics; rows carry
    ``source: "credit-amendment"`` so settlement-keyed ad-hoc readers —
    the e2e repeat-failure feed, the proposal priors — stay blind).

    The operand is the fold's full mass view (``banked_mass`` +
    ``step_credit_totals``); the delta is rounded to 6 dp and a
    zero-rounded delta appends NOTHING — idempotent by construction, a
    re-run converges because the amendment row itself enters the next
    read. Identity, strongest-first: the pending dispatch row (the
    pending-dispatch face), else the latest banked row's own signature (a pruned
    dispatch row never orphans a correction); neither → the honest
    gap. Fail-open: telemetry never breaks settlement."""
    did = str(dispatch_id or "")
    kind = CREDIT_KIND_CREDIT_AMENDMENT
    try:
        t_s, t_f = _mass_targets(target_credit)
        step_sum, step_n = step_credit_totals(ws, did)
        mass = banked_mass(ws, did)
        if mass is None:
            return {"appended": False, "matched": False,
                    "reason": "log-unreadable", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        s_eff, f_eff, _n = mass
        s_eff += step_sum
        f_eff += float(step_n) - step_sum
        d_s = round(t_s - s_eff, 6)
        d_f = round(t_f - f_eff, 6)
        if d_s == 0.0 and d_f == 0.0:
            return {"appended": False, "matched": True,
                    "reason": "already-current", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        match = _match_pending_dispatch(ws, did) \
            or _match_banked_row(ws, did)
        if match is None:
            warn("q_cells.amend_settlement",
                 f"no row carries {did!r} — amendment not banked (the "
                 f"honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        return _bank_matched(ws, did, match, d_s, kind=kind,
                             failure_delta=d_f, reason=reason)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.amend_settlement", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": kind, "beta_updated": False}


def _bridge_admit(ws, did: str, family: str, credit, *,
                  kind: str,
                  evidence_seal: dict | None = None) -> dict:
    """The pool-bridge fallback admission (the learning→decision
    bridge's credit face). The matched dispatch identity is gone (no
    pending row), but the method-family usage log resolved the
    dispatch's declared family: the credit is admitted at the FAMILY
    key that remains — the CURRENT signature (the replay-approximation
    face ``_current_sig``, the same face the reindex usage scan keys)
    at the default 4-dim arm key. ``reason`` rides the row (the audit
    face); ``credit_kind`` stays the caller's. Fail-open telemetry,
    same shape as the matched bank."""
    key = arm_key(family, "facts_snapshot", "none", 0)
    if kind == CREDIT_KIND_STEP:
        credit = _step_ceiling(did, credit, evidence_seal)
    out = append_observation(ws, _current_sig(ws), family, credit,
                             source="settlement", claim=did,
                             dispatch_id=did,
                             arm_key_col=key,
                             credit_kind=kind, reason="pool-bridge")
    return {"appended": out["appended"],
            "matched": False,
            "reason": ("bridged" if out["appended"]
                       else "write-failed"),
            "dispatch_id": did,
            "credit_kind": kind,
            "beta_updated": bool(out["appended"]),
            "bridged": True,
            "method_family": family,
            "arm_key": key}


def observe_step_credit(ws, dispatch_id: str, credit, *,
                        step_ref: str | None = None,
                        method_family: str | None = None,
                        evidence_seal: dict | None = None) -> dict:
    """#712: bank ONE step-boundary credit — the dense signal that moves
    the Q-cell Beta at SubagentStop, BEFORE claim-terminal.

    Matches the claim's pending dispatch row through the shared face
    (the honest gap when none exists) and appends a settlement-source
    row marked ``credit_kind: "step"``: the fold admits it exactly like
    solve credit ((c, 1−c) per step), and the claim-terminal calibration
    sums exactly these rows (``step_credit_totals``) to price its
    residual. The credit here is rlvr.step_credit's evidence-quality
    score (already in [0,1]); ``step_ref`` (the producing step_record/2
    step_id) rides only the returned receipt — the append-only log stays
    one optional column richer per kind, never content-bearing.

    The pool bridge (the learning→decision bridge's credit face): with
    NO matchable dispatch row and a caller-resolved ``method_family``
    (the method-family usage log keyed by cid), the credit is admitted
    at that family key via ``_bridge_admit`` — a claim whose pool
    starved (no step records, no matchable dispatch) still moves the
    Beta instead of dying as the honest gap. ``method_family`` absent
    keeps the pre-bridge gap face byte-identical.

    Fail-open: telemetry never breaks the settle that called it."""
    did = str(dispatch_id or "")
    kind = CREDIT_KIND_STEP
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            fam = str(method_family or "").strip()
            if fam:
                return _bridge_admit(ws, did, fam, credit, kind=kind,
                                     evidence_seal=evidence_seal)
            warn("q_cells.observe_step_credit",
                 f"no pending dispatch row for {did!r} — step credit not "
                 f"banked (the honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        out = _bank_matched(ws, did, match, credit, kind=kind,
                            evidence_seal=evidence_seal)
        if step_ref:
            out["step_ref"] = str(step_ref)
        return out
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.observe_step_credit", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": kind, "beta_updated": False}


def _observe_calibration(ws, dispatch_id, credit, kind, failure_delta,
                         reason) -> dict:
    """The shared signed-residual bank: match the pending dispatch row,
    then append ONE signed mass-delta row of ``kind``. Fail-open
    telemetry: an unmatched identity is the honest gap."""
    did = str(dispatch_id or "")
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            warn("q_cells.observe_calibration",
                 f"no pending dispatch row for {did!r} — calibration not "
                 f"banked (the honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        return _bank_matched(ws, did, match, credit, kind=kind,
                             failure_delta=failure_delta, reason=reason)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.observe_calibration", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": kind, "beta_updated": False}


def observe_step_calibration(ws, dispatch_id: str, credit, *,
                             failure_delta: float = 0.0,
                             reason: str | None = None) -> dict:
    """#712: bank the claim-terminal RESIDUAL — ONE signed mass-delta row
    that corrects the cumulative Beta into the step-less endpoint:
    ``credit`` = Δsuccess = ladder_credit − Σ(step_credit) (negative =
    over-credit clawback, positive = under-credit top-up) and
    ``failure_delta`` = Δfailure so the failure mass also lands on
    (1 − ladder) after the provisional step rows. Claims with no step
    credit never reach this face — scalar._bank_q_cell_credit keeps them
    on observe_settlement (byte-identical legacy rows). Fail-open."""
    return _observe_calibration(ws, dispatch_id, credit,
                                CREDIT_KIND_STEP_CALIBRATION,
                                failure_delta, reason)


def observe_micro_calibration(ws, dispatch_id: str, credit, *,
                              failure_delta: float = 0.0,
                              reason: str | None = None) -> dict:
    """The claim-terminal MICRO residual: ONE signed mass-delta row that
    corrects the cumulative SIGNED step mass onto the terminal signed
    evidence endpoint (negative = over-credit clawback, positive =
    under-credit top-up; ``failure_delta`` is its failure-side twin).
    A DISTINCT kind from the legacy ladder residual, so the micro fold
    consumes only this face and the ladder/judge path can never move
    the arm-grain posterior. Claims with no signed step row never reach
    this face. Fail-open."""
    res = _observe_calibration(ws, dispatch_id, credit,
                               CREDIT_KIND_MICRO_CALIBRATION,
                               failure_delta, reason)
    _feed.emit_calibration_event(ws, res, credit, failure_delta, reason)
    return res


def observe_judge_bonus(ws, dispatch_id: str, credit, *,
                        reason: str | None = None) -> dict:
    """The judge capped-bonus bank: ONE dense observation keyed on the
    dispatch the bonus rides (the arm_key join — the credit lands in
    the arm cell the dispatch opened).

    Matches the claim's pending dispatch row through the shared face
    (the honest gap when none exists — a bonus without a matchable
    dispatch never fabricates a cell) and appends a settlement-source
    row marked ``credit_kind: "judge_bonus"``. The fold admits it as a
    dense observation exactly like step credit; the claim-terminal
    residual sums it (``step_credit_totals`` includes the kind) so the
    calibration lands the cumulative mass on the ladder value — bonus
    inside the cap cannot push the terminal past the oracle lock.
    Fail-open: telemetry never breaks the settle that called it."""
    did = str(dispatch_id or "")
    kind = CREDIT_KIND_JUDGE_BONUS
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            warn("q_cells.observe_judge_bonus",
                 f"no pending dispatch row for {did!r} — bonus not banked "
                 f"(the honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind, "beta_updated": False}
        out = _bank_matched(ws, did, match, credit, kind=kind, reason=reason)
        return out
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.observe_judge_bonus",
             f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": kind, "beta_updated": False}


# ---------------------------------------------------------------------------
# the TWO learning feeds (each with its own fold face)
# ---------------------------------------------------------------------------

def pending_dispatch(ws, identity: str) -> dict | None:
    """The latest PENDING dispatch row carrying the identity (claim id
    or dispatch_id) — the shared match face's public read (the reward
    and credit faces derive the cell address and cost inputs from it)."""
    return _match_pending_dispatch(ws, identity)


def _reward_reject(did: str, reason: str, detail: str = "") -> dict:
    """The A1 face's refusal receipt (ONE warn, the honest gap)."""
    warn("q_cells.observe_reward",
         f"{did}: {reason}{f' ({detail})' if detail else ''} — not banked")
    return {"appended": False, "matched": False, "reason": reason,
            "dispatch_id": did, "credit_kind": CREDIT_KIND_A1_REWARD}


def _append_reward_row(ws, match: dict, did: str, block: dict,
                       rubric_version: int, rubric_triggers, evidence_refs,
                       redteam_ref, reason, claim=None) -> dict:
    """Append the A1 row on the matched dispatch's cell address."""
    return append_observation(
        ws, str(match.get("signature_hash")),
        str(match.get("method_family")), block.get("r"),
        source=A1_SOURCE, claim=match.get("claim") or claim,
        agent=match.get("agent"), dispatch_id=did,
        fingerprint=match.get("fingerprint"),
        arm_key_col=match.get("arm_key"),
        credit_kind=CREDIT_KIND_A1_REWARD, reward=float(block["r"]),
        reward_block=block, rubric_version=rubric_version,
        rubric_triggers=rubric_triggers, evidence_refs=evidence_refs,
        redteam_ref=redteam_ref, reason=reason)


def observe_reward(ws, identity, reward_block, *, rubric_version: int,
                   claim: str | None = None,
                   rubric_triggers=None, evidence_refs=None,
                   redteam_ref=None, reason: str | None = None) -> dict:
    """THE macro reward row (A1): bank one settled claim's episode reward
    as an ``a1`` source observation, claim/arm attributed through the
    pending-dispatch match (the same identity face every settlement bank
    uses). ``reward_block`` is the A1 decomposition
    (completion/milestone_progress/cost_term/r); its signed ``r`` rides
    the credit column verbatim (the boundary accepts the A1 band). The
    row is the ONLY feed of the claim-cell DTS selection
    (``selection_fold``); fail-open — an unmatched identity is the honest
    gap, never a fabricated bucket."""
    did = str(identity or "")
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            return _reward_reject(did, "unmatched",
                                  "no pending dispatch row")
        block = dict(reward_block or {})
        r = block.get("r")
        if isinstance(r, bool) or not isinstance(r, (int, float)):
            return _reward_reject(did, "invalid-reward",
                                  "reward block carries no numeric r")
        out = _append_reward_row(ws, match, did, block, rubric_version,
                                 rubric_triggers, evidence_refs,
                                 redteam_ref, reason, claim)
        emitted = (bool(_feed.emit_bank_events(ws, out.get("row")))
                   if out["appended"] else False)
        return {"appended": out["appended"], "matched": True,
                "reason": None if out["appended"] else "write-failed",
                "dispatch_id": did,
                "credit_kind": CREDIT_KIND_A1_REWARD,
                "signature_hash": match.get("signature_hash"),
                "method_family": match.get("method_family"),
                "arm_key": match.get("arm_key"),
                "row": out["row"],
                "event_emitted": emitted,
                "reward": block}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the settle
        warn("q_cells.observe_reward", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did,
                "credit_kind": CREDIT_KIND_A1_REWARD}


def observe_signed_step_credit(ws, dispatch_id: str, credit, *,
                               method_family: str | None = None,
                               reason: str | None = None) -> dict:
    """THE micro credit bank: ONE signed step-evidence observation
    (``credit_kind: signed_step``, value in (-1, 1)) on the dispatch's
    own arm cell — the only credit feed of the arm-grain DTS
    (``micro_fold``). The pool-bridge fallback (no matchable dispatch
    row, a caller-resolved family) admits at the family key like
    ``observe_step_credit``; fail-open telemetry."""
    did = str(dispatch_id or "")
    kind = CREDIT_KIND_SIGNED_STEP
    try:
        match = _match_pending_dispatch(ws, did)
        if match is None:
            fam = str(method_family or "").strip()
            if fam:
                key = arm_key(fam, "facts_snapshot", "none", 0)
                out = append_observation(ws, _current_sig(ws), fam, credit,
                                         source="settlement", claim=did,
                                         dispatch_id=did,
                                         arm_key_col=key,
                                         credit_kind=kind,
                                         reason=reason or "pool-bridge")
                emitted = (bool(_feed.emit_bank_events(ws, out.get("row")))
                           if out["appended"] else False)
                return {"appended": out["appended"], "matched": False,
                        "reason": ("bridged" if out["appended"]
                                   else "write-failed"),
                        "dispatch_id": did, "credit_kind": kind,
                        "bridged": True, "method_family": fam,
                        "arm_key": key, "event_emitted": emitted}
            warn("q_cells.observe_signed_step",
                 f"no pending dispatch row for {did!r} — signed step "
                 f"credit not banked (the honest gap)")
            return {"appended": False, "matched": False,
                    "reason": "unmatched", "dispatch_id": did,
                    "credit_kind": kind}
        bank = _bank_matched(ws, did, match, credit, kind=kind,
                             reason=reason)
        bank["event_emitted"] = (
            bool(_feed.emit_bank_events(ws, bank.get("row")))
            if bank.get("appended") else False)
        return bank
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.observe_signed_step", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "matched": False,
                "reason": f"error:{type(exc).__name__}",
                "dispatch_id": did, "credit_kind": kind}


def signed_step_mass(ws, dispatch_id: str
                     ) -> tuple[float, float, int] | None:
    """(Σ positive, Σ negative, n SIGNED-STEP rows) over the identity's
    micro feed — the claim-terminal micro calibration's operand, read
    from the same append-only log the micro fold consumes. A
    ``step_calibration`` residual contributes its signed deltas verbatim
    to the sums but is NOT counted in ``n``: n == 0 means the claim
    never banked signed step evidence (no calibration is due), while a
    re-run after a calibration reads the corrected sums and converges to
    a zero residual. ``None`` = the log could not be read (callers skip
    the pass, never correct against a fabricated read); fail-open."""
    did = str(dispatch_id or "")
    pos = neg = 0.0
    n = 0
    try:
        for row in _seal.trusted_rows(JSONLQStore(ws).observations(),
                                      op="q_cells.signed_step_mass"):
            if not isinstance(row, dict):
                continue
            kind = str(row.get("credit_kind") or "")
            if kind not in MICRO_CREDIT_KINDS:
                continue
            if not (did and (str(row.get("claim") or "") == did
                             or str(row.get("dispatch_id") or "") == did)):
                continue
            credit = _credit_of(row)
            if credit is None:
                continue
            if not attribution_consistent(row):
                continue
            if kind == CREDIT_KIND_SIGNED_STEP:
                pos += max(credit, 0.0)
                neg += max(-credit, 0.0)
                n += 1
            else:
                pos += credit
                neg += _failure_delta_of(row)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the settle
        warn("q_cells.signed_step_mass", f"{type(exc).__name__}: {exc}")
        return None
    return round(pos, 6), round(neg, 6), n


def _fold_face(store: QCellStore, schedule: GammaSchedule, *,
               op: str, admit, signed_add,
               pending_admit=None) -> Fold:
    """One feed face's fold: the admitted rows decay on the same
    append-order γ chain (``_decay_weights``) and bank through the
    face's own signed add. ``pending_admit`` (micro only) counts the
    pending dispatch rows the face still owes an outcome for."""
    obs = _seal.trusted_rows(store.observations(), op=op)
    rows = [r for r in obs if isinstance(r, dict) and admit(r)]
    weights = _decay_weights(rows, schedule)
    cells: dict[tuple[str, str], CellCounts] = {}
    unkeyed = inconsistent = 0
    for i, row in enumerate(rows):
        action = _action_key_of(row)
        if action is None:
            unkeyed += 1
            continue
        if not attribution_consistent(row):
            inconsistent += 1
            continue
        key = (str(row.get("signature_hash") or ""), action)
        cell = cells.get(key) or CellCounts(key[0], key[1])
        s_add, f_add = signed_add(row, weights[i])
        cells[key] = CellCounts(key[0], key[1],
                                cell.success + s_add,
                                cell.failure + f_add,
                                cell.n_pending)
    if pending_admit is not None:
        for row in obs:
            if not isinstance(row, dict) or _credit_of(row) is not None:
                continue
            if not pending_admit(row):
                continue
            action = _action_key_of(row)
            if action is None:
                unkeyed += 1
                continue
            if not attribution_consistent(row):
                inconsistent += 1
                continue
            key = (str(row.get("signature_hash") or ""), action)
            cell = cells.get(key) or CellCounts(key[0], key[1])
            cells[key] = CellCounts(cell.signature_hash, cell.family,
                                    cell.success, cell.failure,
                                    cell.n_pending + 1)
    return Fold(cells, unkeyed=unkeyed, inconsistent=inconsistent)


def _credit_authority(store: QCellStore, family: str) -> float:
    """Data-gated credit authority (#1241): 0 while the family's settled
    ROUND COUNT is below KUNGLAO_CREDIT_AUTHORITY_K (the LLM prior
    dominates the family draw), ramping linearly to 1 over
    KUNGLAO_CREDIT_AUTHORITY_M more rounds (the credit theta takes over
    the draw weight) — the 0.34/0.40 static sampler cap becomes a
    data-following ratio. The count is of settled rounds, never of
    γ-discounted mass: a constant stream must still register its
    failures."""
    import runtime_switches  # noqa: PLC0415 — the switch leaf
    k = runtime_switches.get_int("KUNGLAO_CREDIT_AUTHORITY_K")
    m = max(1, runtime_switches.get_int("KUNGLAO_CREDIT_AUTHORITY_M"))
    n = 0
    for r in _seal.trusted_rows(store.observations(),
                                op="q_cells.credit_authority"):
        if _credit_of(r) is None:
            continue
        # both credit feeds count: the a1 macro rows (claim selection)
        # and the signed micro step rows (the family draw's own feed)
        is_credit_row = (_is_a1_row(r)
                         or str(r.get("credit_kind") or "")
                         in MICRO_CREDIT_KINDS)
        if not is_credit_row:
            continue
        if family_of_action(str(r.get("arm_key") or "")) == family:
            n += 1
    return max(0.0, min(1.0, (n - float(k)) / float(m)))


def selection_fold(store: QCellStore,
                   gamma: float | GammaSchedule | None = None) -> Fold:
    """THE claim-cell selection fold: ``source: a1`` rows ONLY (the
    macro reward feed). The signed reward banks ABSOLUTE —
    ``success += max(r, 0)``, ``failure += max(-r, 0)`` — so a reward of
    exactly zero banks NOTHING (a fact-mass-only episode can never raise
    a claim's selection mass) and a failed episode banks failure mass.
    Scalar ladder rows, step credits and judge bonuses are AUDIT rows.

    #1241: the relative advantage (credit as a deviation from the
    neutral baseline) is a CONSUMPTION-FACE derivation — the claim
    selection face (dispatch_selection.claim_cell_mass) applies it to
    its own read; the revival/death pricing (#461 wall) and the
    termination face read this fold ABSOLUTE. One store, per-consumer
    derivations — never a shared relative banking."""
    schedule = _resolve_schedule(gamma)

    def _add(row, weight):
        credit = _credit_of(row)
        if credit == 0.0:
            return (0.0, 0.0)
        return (weight * max(credit, 0.0), weight * max(-credit, 0.0))

    return _fold_face(store, schedule, op="q_cells.selection_fold",
                      admit=lambda r: _is_a1_row(r)
                      and _credit_of(r) is not None,
                      signed_add=_add)

def selection_fold_rows(store: QCellStore,
                        gamma: float | GammaSchedule | None = None
                        ) -> list[tuple[float, float]]:
    """The row-level variant of the selection fold (#1241): the admitted
    a1 rows' (credit, γ-weight) pairs in append order — the ADVANTAGE
    arithmetic (deviation-from-mean masses) consumes these pairs
    WITHOUT altering the sealed rows (the #799 seal rejects altered
    copies). The γ chain is the shipped selection fold's schedule."""
    schedule = _resolve_schedule(gamma)

    def _admit(r):
        return _is_a1_row(r) and _credit_of(r) is not None

    rows = [r for r in _seal.trusted_rows(store.observations(),
                                          op="q_cells.selection_fold_rows")
            if isinstance(r, dict) and _admit(r)]
    weights = _decay_weights(rows, schedule)
    out = []
    for r, w in zip(rows, weights):
        credit = _credit_of(r)
        if credit is None:
            continue
        out.append((float(credit), float(w)))
    return out


def micro_fold(store: QCellStore,
               gamma: float | GammaSchedule | None = None) -> Fold:
    """THE arm-grain micro fold: signed step evidence ONLY
    (``signed_step`` rows and their ``step_calibration`` residuals). A
    signed credit banks as ``success += max(c, 0)`` and
    ``failure += max(-c, 0)`` under the row's γ weight; the calibration
    residual applies its signed deltas verbatim (the in-chain clawback).
    Pending dispatch rows still count toward ``n_pending``. The claim
    ladder and the judge bonus are AUDIT rows here: they never enter
    this face."""
    schedule = _resolve_schedule(gamma)

    def _add(row, weight):
        credit = _credit_of(row)
        if str(row.get("credit_kind") or "") in SIGNED_CREDIT_KINDS:
            return weight * credit, weight * _failure_delta_of(row)
        return (weight * max(credit, 0.0), weight * max(-credit, 0.0))

    return _fold_face(store, schedule, op="q_cells.micro_fold",
                      admit=lambda r: str(r.get("credit_kind") or "")
                      in MICRO_CREDIT_KINDS
                      and _credit_of(r) is not None,
                      signed_add=_add,
                      pending_admit=lambda r: str(r.get("source") or "")
                      == "dispatch")


def step_credit_totals(ws, dispatch_id: str) -> tuple[float, int]:
    """#712: (Σ credit, n rows) over the step rows whose credit actually
    became FOLD MASS for this identity — the claim-terminal
    calibration's operand, read from the SAME append-only log the fold
    consumes (what actually banked, never a parallel tally that could
    drift). Mirrors the fold's admission for these credit rows: credit
    == 0.0 is a failure observation (mass (0, 1)); credit in
    (0, OBSERVATION_BAND_CEIL] is the D-678.4a information option — NO
    mass, so it counts in NEITHER the sum nor the count (clawing it
    back would subtract mass that was never banked — the #712 review's
    band-interaction finding); above the band a full observation. A row
    whose sampler attribution is incoherent is refused by the fold, so
    it is refused here too (the attribution admission mirrors the
    fold). The judge capped-bonus kind joins the operand: bonus rows
    fold as dense observations exactly like step rows, so the operand
    and the fold must agree or the terminal would land past the ladder
    value (the oracle lock).
    Fail-open: an unreadable log reports (0.0, 0) so the settlement
    takes the legacy face rather than a fabricated correction."""
    did = str(dispatch_id or "")
    total, count = 0.0, 0
    try:
        for row in _seal.trusted_rows(JSONLQStore(ws).observations(),
                                      op="q_cells.step_totals"):
            if not isinstance(row, dict) \
                    or str(row.get("credit_kind") or "") not in (
                        CREDIT_KIND_STEP, CREDIT_KIND_JUDGE_BONUS):
                continue
            if not (did and (str(row.get("claim") or "") == did
                             or str(row.get("dispatch_id") or "") == did)):
                continue
            credit = _credit_of(row)
            if credit is None:
                continue
            if not attribution_consistent(row):
                continue          # incoherent pair: the fold refuses it
            if 0.0 < credit <= OBSERVATION_BAND_CEIL:
                continue          # information option — zero mass, no operand
            total += credit
            count += 1
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the settle
        warn("q_cells.step_credit_totals", f"{type(exc).__name__}: {exc}")
        return 0.0, 0
    return round(total, 6), count


def declared_family(envelope_meta, prompt_text: str) -> str | None:
    """The declared method family — the #432 envelope field is the ONE
    declaration face. #804 de-compat: the v0 prose-marker fallback
    (``method-family:`` in the prompt text — dead code kept for partial
    deployments) is retired; an envelope without the field is the
    undeclared honest gap."""
    if isinstance(envelope_meta, Mapping):
        v = envelope_meta.get("method_family")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def task_open_signature(ws: str | Path) -> str:
    """The task-open learning-key signature — the SINGLE cell-address
    source every learning face shares (the write side keys its dispatch
    rows here; the credit-key factory's learner read draws here).
    Mint-on-read via the freeze face; absent doc / any freeze-face
    failure -> the fresh per-dispatch computation (the bit-identical
    legacy face; fail-open, telemetry never breaks the ALLOW tail)."""
    try:
        from rlvr import key_freeze  # noqa: PLC0415 — lazy (import-clean)
        frozen = key_freeze.task_signature(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open by design
        warn("q_cells.task_signature", f"{type(exc).__name__}: {exc}")
        frozen = None
    if frozen:
        return str(frozen)
    return ssig.signature_hash(ssig.snapshot(ws))


#: retained private alias — the historical call sites inside the module
#: and the hooks lib keep working unchanged.
_task_open_signature = task_open_signature


DISPATCH_DECISION_REL = "runs/.dispatch-decisions"


def dispatch_observation_pending(ws, dispatch_id: str) -> bool:
    """A host hook is still waiting for the execution acknowledgement."""
    if not re.fullmatch(r"[0-9a-f]{12}", dispatch_id):
        return False
    return next((Path(ws) / DISPATCH_DECISION_REL).glob(
        f"{dispatch_id}-*.json"), None) is not None


def record_dispatch_observation(ws, prompt: str, *,
                                envelope_meta=None,
                                claim: str | None = None,
                                agent: str | None = None,
                                fingerprint: str | None = None,
                                dispatch_id: str | None = None,
                                tier=None, tools=None,
                                sampler_view: dict | None = None,
                                signature: str | None = None) -> dict:
    """Record the (signature_hash, method_family) observation at the
    dispatch ALLOW tail — s_r = state-sig/1 AT dispatch (#429 §2).

    The signature is computed HERE (the hook must stay state_signature-
    free per the #396 freeze). The accepted decision can carry either
    a declaration or an adopted method. Legacy callers without a
    decision still use the envelope. Fail-open throughout.

    #695: the row also carries the recipe triple ({recipe_id,
    recipe_propensity, recipe_source: sampled|declared|none} — see
    rlvr.recipe_arms.record_dispatch_recipe) and the result gains the
    additive ``recipe`` view; the deviation event fires inside the
    recipe face, never here.

    Attribution: the ``sampler_view`` reconciliation rides the row as
    the usage triple; when its draw names another family the row also
    carries the explicit override block (see ``append_observation``)
    and the dispatch's recorded decision line is threaded as the
    override reason — the row never pairs a foreign propensity with the
    arm_key."""
    try:
        family = (sampler_view.get("actual_method_family")
                  if isinstance(sampler_view, dict)
                  and "actual_method_family" in sampler_view
                  else declared_family(envelope_meta, prompt or ""))
        if not family:
            return {"appended": False, "reason": "undeclared",
                    "family": None, "signature_hash": None}
        sig = signature or _task_open_signature(ws)
        # #539 WS1: derive the 4-dim arm key from the v2 envelope fields
        # (v1 back-fill defaults keep legacy shapes identical). #705 MARL:
        # an envelope-declared agent_type appends the 5th dim so the
        # dispatch opens the AGENT's own cell.
        meta = envelope_meta if isinstance(envelope_meta, dict) else {}
        view, route = _route_arms.dispatch_views(
            ws, family, meta, prompt=prompt, agent=agent, claim=claim)
        ctx_recipe, verif, real_tier, defaulted = _feed.effective_arm_dims(meta, tier)
        if defaulted:
            warn("q_cells.arm_defaulted",
                 f"dispatch arm record defaulted fields {defaulted} — "
                 f"the v2 envelope must declare the action tuple")
        # #804 usage merge: the usage-ledger columns ride THIS row —
        # tier/tools from the dispatch shape, the #691 sampler
        # reconciliation triple from the gate's view (additive; absence
        # keeps the row byte-identical).
        out = append_observation(ws, sig, family, None, source="dispatch",
                                 claim=claim, agent=agent,
                                 fingerprint=fingerprint,
                                 dispatch_id=dispatch_id,
                                 arm_key_col=arm_key(family, ctx_recipe,
                                                     verif, real_tier,
                                                     meta.get("agent_type")),
                                 arm_defaulted=bool(defaulted),
                                 action_type=str(meta.get("action_type")
                                                 or "dispatch"),
                                 recipe_id=view.get("recipe_id"),
                                 recipe_propensity=view.get("propensity"),
                                 recipe_source=view.get("source"),
                                 tier=tier, tools=tools,
                                 sampler_view=sampler_view, route_props=route,
                                 override_reason=_dispatch_reason(prompt))
        return {"appended": out["appended"], "reason": None,
                "family": family, "signature_hash": sig,
                "recipe": view}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry, never the producer
        warn("q_cells.record_dispatch",
             f"{type(exc).__name__}: {exc}")
        return {"appended": False, "reason": f"error:{type(exc).__name__}",
                "family": None, "signature_hash": None}


# ---------------------------------------------------------------------------
# offline index (deterministic; pure read)
# ---------------------------------------------------------------------------

def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        warn("qcell_log_read",
             f"{type(exc).__name__}: {exc} — log reads as empty")
        return []
    return [r for r in iter_jsonl(text.splitlines())
            if isinstance(r, dict)]


def _current_sig(ws) -> str:
    """The workspace's CURRENT signature (the replay approximation face:
    historical signatures are unrecoverable from a final-state
    workspace; a bare/unreadable ws keeps a canonical cold signature)."""
    try:
        return ssig.signature_hash(ssig.snapshot(ws))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — approximation degrades to a key
        warn("q_cells.current_sig", f"{type(exc).__name__}: {exc}")
        return ""


def _count_pending(rows: Iterable[dict], pendings: dict, sig: str,
                   family_of) -> tuple[int, int]:
    """Count one face's rows into pendings; returns (unattributed,
    approximated)."""
    unattributed = approximated = 0
    for row in rows:
        family = family_of(row)
        if not family:
            unattributed += 1
            continue
        pendings[(sig, family)] = pendings.get((sig, family), 0) + 1
        approximated += 1
    return unattributed, approximated


def _scan_unified_face(root: Path, skip: set[Path],
                       pendings: dict) -> tuple[int, int, int]:
    """Face 3 — unified-log dispatch rows (method_family= in detail)."""
    scanned = unattributed = approximated = 0
    for p in sorted(root.rglob("runs/logs/kunglao-*.jsonl")):
        ws = p.parent.parent.parent
        if ws in skip:
            continue  # counted from its authoritative faces already
        dispatch_rows = [r for r in _read_jsonl(p)
                         if r.get("action") == "dispatch"]
        scanned += len(dispatch_rows)
        u, a = _count_pending(
            dispatch_rows, pendings, _current_sig(ws),
            lambda r: (m.group(1) if (m := _FAMILY_DETAIL_RE.search(
                str(r.get("detail") or ""))) else ""))
        unattributed += u
        approximated += a
    return scanned, unattributed, approximated


def reindex(root, gamma: float | GammaSchedule | None = None) -> dict:
    """The deterministic offline index over dispatch history.

    The fold runs under the shipped DTS default (``gamma=None`` — the
    #428 adaptive schedule imported from the posterior store; an
    explicit constant γ selects the exact-count calibration face).

    Face 1 — the consolidated runs/experience.jsonl (authoritative;
    exact signatures + credits; since the #804 usage merge it carries
    the usage columns too, so it is the only live (family, cell)
    source — the usage-log face and the legacy q-cell-log.jsonl scan
    are both retired archives that index NOTHING). Face 2 — unified-log
    dispatch rows carrying method_family= in detail (the replay
    approximation: workspaces with no experience file, keyed under the
    workspace's CURRENT signature, counted PENDING only). Rows without
    a family are unattributed: counted once as the honest gap, never
    fabricated."""
    root = Path(root)
    schedule = _resolve_schedule(gamma)
    rows_scanned = unattributed = approximated = 0
    pendings: dict[tuple[str, str], int] = {}
    face1_rows: list[dict] = []
    obs_roots: set[Path] = set()
    # face 1 scans the consolidated experience file — since the #804
    # usage merge it carries the usage columns too, so it is the ONLY
    # (family, cell) face for live workspaces (the usage-log face 2 and
    # the legacy q-cell-log rel are both retired archives).
    for p in sorted(root.rglob(EXPERIENCE_REL)):
        obs_roots.add(p.parent.parent)
        rows = _read_jsonl(p)
        # #721: the consolidated file is multi-schema — only
        # q-cell-obs rows are face-1 rows
        rows = [r for r in rows
                if str(r.get("schema") or "").startswith("q-cell-obs")]
        rows_scanned += len(rows)
        face1_rows.extend(rows)
    fold_view = fold(InMemoryStore(face1_rows), gamma=schedule)
    # representative γ for the approximate-count face: the schedule's
    # post-replay γ (what the engine believes after the whole stream)
    rep_gamma = float(schedule.gamma())
    scanned, u3, a3 = _scan_unified_face(root, obs_roots, pendings)
    rows_scanned += scanned
    unattributed += u3
    approximated += a3
    cells = []
    for (sig, ak) in sorted(set(fold_view.cells) | set(pendings)):
        cell = fold_view.cells.get((sig, ak),
                                   CellCounts(sig, ak))
        entry = {
            "signature_hash": sig,
            "method_family": family_of_action(ak),
            "credit_observations": int(round(
                _weighted_count(cell.success, cell.failure, rep_gamma))),
            "success": round(cell.success, 9),
            "failure": round(cell.failure, 9),
            "pending": cell.n_pending + pendings.get((sig, ak), 0),
        }
        if "|" in ak:  # #545 keyed consumption: the cell's 4-dim key
            entry["arm_key"] = ak
        cells.append(entry)
    families: dict[str, dict] = {}
    for c in cells:
        f = families.setdefault(c["method_family"],
                                {"family": c["method_family"],
                                 "cells": 0, "credit_observations": 0,
                                 "pending": 0})
        f["cells"] += 1
        f["credit_observations"] += c["credit_observations"]
        f["pending"] += c["pending"]
    return {
        "schema": REINDEX_SCHEMA,
        "root": str(root),
        "rows_scanned": rows_scanned,
        "unattributed": unattributed,
        # #804 de-compat: face-1 rows without an arm_key bank no mass —
        # the count is the loud un-attributed gap, never silent absence.
        "unkeyed": fold_view.unkeyed,
        # rows whose sampler draw contradicts the arm family without an
        # explicit override — excluded from every cell, counted here.
        "inconsistent": fold_view.inconsistent,
        "signature_approximated_cells": approximated,
        "cells": cells,
        "families": [families[k] for k in sorted(families)],
    }


def _weighted_count(success: float, failure: float,
                    gamma: float) -> float:
    """Approximate observation count from discounted masses (γ=1 is
    exact; γ<1 reports the discounted evidence mass — the honest
    decayed count, never a rewritten raw count)."""
    if gamma >= 1.0:
        return success + failure
    # γ<1: masses under-discount to a count only when every credit is
    # extreme; report the mass ratio-preserving estimate max component
    return max(success, failure) * 2.0 if success + failure > 0 else 0.0


# ---------------------------------------------------------------------------
# CLI (offline faces only — the sampler is a library call)
# ---------------------------------------------------------------------------

def cell_table(ws, gamma: float | GammaSchedule | None = None) -> dict:
    """The cell-table report over one workspace's observation log (the
    shipped DTS default fold when gamma is None)."""
    schedule = _resolve_schedule(gamma)
    fold_view = fold(default_store(ws), gamma=schedule)
    cells = []
    for c in sorted(fold_view.cells.values(),
                    key=lambda c: (c.signature_hash, c.family)):
        entry = {
            "signature_hash": c.signature_hash,
            "method_family": family_of_action(c.family),
            "success": round(c.success, 9),
            "failure": round(c.failure, 9),
            "pending": c.n_pending,
        }
        if "|" in c.family:
            entry["arm_key"] = c.family
        cells.append(entry)
    return {"schema": CELLS_SCHEMA, "workspace": str(ws),
            "gamma": float(schedule.gamma()), "cells": cells,
            "inconsistent": fold_view.inconsistent}


def _parse_prior(text: str) -> dict[str, float]:
    prior: dict[str, float] = {}
    for part in text.split(","):
        fam, _, p = part.partition(":")
        prior[fam.strip()] = float(p)
    return prior


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="rlvr.q_cells",
        description="#429 §4 Q cells — offline index, cell table, "
                    "diagnostic sample (the live sampler is a library "
                    "call consumed by the compose face #431)")
    ap.add_argument("--reindex", metavar="ROOT",
                    help="deterministic offline index over dispatch "
                         "history (campaign/workspaces root)")
    ap.add_argument("--cells", metavar="WS",
                    help="the (signature_hash, method_family) cell table")
    ap.add_argument("--sample", metavar="WS",
                    help="diagnostic sample for one workspace "
                         "(requires --prior)")
    ap.add_argument("--prior", metavar="FAM:P,...",
                    help="the P_LLM proposal prior (with --sample)")
    args = ap.parse_args(argv)
    if args.reindex:
        print(json.dumps(reindex(args.reindex), ensure_ascii=False,
                         indent=2))
        return 0
    if args.cells:
        print(json.dumps(cell_table(args.cells), ensure_ascii=False,
                         indent=2))
        return 0
    if args.sample:
        if not args.prior:
            ap.error("--sample requires --prior fam:p,...")
        # offline diagnostic replay draw f(store state, round) — an
        # inspection face, never a decision (the live samplers ride the
        # continuous decision stream)
        rng, rnd = q_cells_seed_state(args.sample)
        receipt = sample_method_family(
            ssig.snapshot(args.sample), _parse_prior(args.prior),
            default_store(args.sample), rng=rng)
        receipt["round"] = rnd
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
