#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/dispatch_selection.py — the claim-level DTS selection law.

The chain decision has two axes: which claim (WHAT) and which method
family (HOW). The family axis is the sampler's draw at the task-open
anchor (``PosteriorStrategyStore.method_sample``). This module is the
WHAT axis, and it obeys the same law the L1 planner states:

    for every dispatchable claim:
        theta  ~ Beta(cell posterior at (task-open anchor, family))
        value  = theta * the decision slice's valuation factors
        ratio  = value / cost
    chosen = argmax ratio        (ties: claim id ascending)

The cell is the CLAIM's own cell: the γ-discounted masses the A1
selection fold (``q_cells.selection_fold``) banks for this claim's
settled reward rows at the (task-open anchor, family) address. The feed
is the macro reward (completion + verified milestones - cost) only —
scalar ladder and judge rows are audit-only here. A claim with no rows
there reads the wide Beta(1,1) — optimism under uncertainty, which is
exactly the exploration the flat register-order pick destroyed. Because
the address is the claim's own, a claim carrying settled failure mass at
the anchor is drawn below an untried claim in the SAME decision; a
family-grain read cannot express that distinction.

The valuation factors come from the decision-context slice (the
pricing-face inputs the decision already carries): verified evidence,
open hypotheses, dependency readiness and the family's negative
knowledge. Each factor is 1.0 when its face is absent or zero, so a
bare workspace ranks on the DTS draws alone and no fabricated number
ever enters the value.

Cost is a family prior: the median of the family's settled observations
at the anchor (the ``cost_t`` / ``cost`` columns the ledger face already
recognizes), else the cold family cost table below. The flat 1.0 is
replaced by a real cost class; unknown tokens keep the neutral 1.0.

Determinism: one base word from the caller's seed (or the shipped
q_cells seed source f(fold, round) when no seed is supplied), one child
rng per claim keyed ``dispatch-select/<base>/<claim>`` — the draws are
independent of candidate ordering and replay exactly for the same seed
and state.

Within-task scope: every read is filtered to this workspace's own
observation rows at the frozen task-open anchor, so earlier tasks in the
same workspace are out by construction and the cross-task warm pool is
never consulted here.

Pure read: nothing in this module writes a store, emits an event, or
gates a dispatch.
"""
from __future__ import annotations

import math
import random
import statistics
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import warn

from rlvr import q_cells
from rlvr import learning_seal as _seal

SELECTION_SCHEMA = "dispatch-selection/1"

#: the loop's dispatchable status set (the same set the decision binds).
_OPEN_STATUSES = frozenset({"OPEN", "IN_PROGRESS"})

#: the cold family cost table: approaches that EXECUTE/INSTRUMENT the
#: target carry the tier-2 ladder price (3.0), approaches that READ the
#: artifacts carry the tier-1 price (1.0). The two values reuse the
#: established tier ladder (claims_view._TIER_COST); this is a cold-start
#: POLICY table (documented constants, not fitted), and unknown tokens
#: fall back to DEFAULT_FAMILY_COST.
FAMILY_BASE_COST: dict[str, float] = {
    "dynamic-trace": 3.0,
    "protocol-flow-reconstruction": 3.0,
    "anti-analysis-discrimination": 3.0,
    "replay-harness-verification": 3.0,
}
DEFAULT_FAMILY_COST = 1.0

#: the valuation factors (documented constants, not fitted): verified
#: facts and live hypotheses raise a claim's value on the same bounded
#: scale the chain-plan value model publishes; a blocked dependency
#: discounts it; settled attempts and refusals discount it.
EVIDENCE_BONUS_PER_FACT = 0.1
EVIDENCE_FACTOR_CAP = 1.5
HYPOTHESIS_BONUS_PER_OPEN = 0.1
HYPOTHESIS_FACTOR_CAP = 1.5
DEPS_BLOCKED_FACTOR = 0.25


def _family_token(family) -> str:
    fam = str(family or "").strip()
    if not fam:
        raise ValueError("dispatch_selection: family must be a non-empty "
                         "token")
    return fam


def dispatchable_claims(ws) -> list[str]:
    """The register's dispatchable claim ids, register order (the
    loop's OPEN/IN_PROGRESS set). An unreadable register is the honest
    empty set with ONE warn — the dispatch gates own register
    integrity."""
    import yaml  # noqa: PLC0415 — lazy (read face only)

    try:
        data = yaml.safe_load(
            (Path(ws) / "claim-register.yaml")
            .read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError) as exc:
        warn("rlvr.dispatch_selection.register",
             f"{type(exc).__name__}: {exc} — no dispatchable claims")
        return []
    if isinstance(data, dict):
        rows = data.get("claims") or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    out: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("status") or "OPEN").upper() not in _OPEN_STATUSES:
            continue
        cid = str(row.get("id") or "")
        if cid:
            out.append(cid)
    return out


def _trusted_rows(ws) -> list[dict]:
    """The sealed experience rows (the same substrate the q_cells fold
    consumes), append order."""
    return _seal.trusted_rows(
        q_cells.JSONLQStore(ws).observations(),
        op="rlvr.dispatch_selection.rows")


def _row_family(row: dict) -> str:
    ak = str(row.get("arm_key") or "").strip()
    if ak:
        return q_cells.family_of_action(ak)
    return str(row.get("method_family") or "").strip()


def _cost_value(row: dict) -> float | None:
    """The row's actual cost: ``cost_t`` (the settlement convention)
    when present, else ``cost``; finite and non-negative, else None."""
    for key in ("cost_t", "cost"):
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        value = float(value)
        if math.isfinite(value) and value >= 0.0:
            return value
    return None


def claim_cell_mass(rows, anchor, family) -> dict:
    """The claim's selection masses at ``(anchor, family)``: the A1
    selection fold over the claim's own rows, summed over the cells whose
    family part is ``family`` and whose signature is the task-open
    anchor. The feed is A1 reward rows only (``source: a1``) — the scalar
    ladder and judge rows are audit-only and never score a claim. The
    signed reward banks as positive/negative mass (a zero reward banks
    nothing). Untried -> all zero (the wide Beta(1,1))."""
    fam = _family_token(family)
    # the #1241 consumption-face advantage: the claim's rows price as
    # DEVIATIONS from the claim's own mean (>= 3 a1 rows) — the
    # selection question is above/below its own baseline. The row-level
    # fold variant (selection_fold_rows) returns per-row (credit,
    # γ-weight) pairs; the advantage masses are computed ARITHMETICALLY
    # from those pairs — the sealed rows are never altered (the #799
    # tamper-evident seal rejects altered copies), the fold itself stays
    # ABSOLUTE (the revival/death pricing reads it), and the advantage
    # lives only in this derivation (one store, per-consumer
    # derivations — the shared-memory degradation pattern).
    import runtime_switches  # noqa: PLC0415 — the switch leaf
    relative = runtime_switches.get_bool("KUNGLAO_RELATIVE_ADVANTAGE")
    feed_rows = list(rows or ())
    fold_view = q_cells.selection_fold(q_cells.InMemoryStore(feed_rows))
    adv_success = adv_failure = 0.0
    if relative:
        pairs = q_cells.selection_fold_rows(
            q_cells.InMemoryStore(feed_rows))
        credits = [c for c, _w in pairs]
        if len(credits) >= 3:
            mean = sum(credits) / len(credits)
            for c, w in pairs:
                adv = c - mean
                adv_success += w * max(adv, 0.0)
                adv_failure += w * max(-adv, 0.0)
    success = failure = 0.0
    pending = 0
    for (sig, action), cell in fold_view.cells.items():
        if str(sig) != str(anchor):
            continue
        if q_cells.family_of_action(str(action)) != fam:
            continue
        success += cell.success
        failure += cell.failure
        pending += cell.n_pending
    # the advantage masses REPLACE the absolute masses when derived (the
    # relative question is above/below the claim's own baseline); a
    # too-few-rows cell keeps the absolute masses (relative to nothing)
    if relative and len(credits) >= 3:
        success, failure = adv_success, adv_failure
    return {"success": success, "failure": failure, "n_pending": pending}


def family_cost_prior(ws, anchor, family, *, rows=None) -> dict:
    """The family's cost prior at the task-open anchor.

    Settled history: the median of the family's own cost observations
    (sealed experience rows at the anchor carrying the family and a
    finite non-negative ``cost_t``/``cost``). Cold: the family cost
    table (a zero median is not a usable price and falls back too).
    ``source`` names the face the number came from."""
    fam = _family_token(family)
    source_rows = _trusted_rows(ws) if rows is None else rows
    observed: list[float] = []
    for row in source_rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("signature_hash") or "") != str(anchor):
            continue
        if _row_family(row) != fam:
            continue
        value = _cost_value(row)
        if value is not None:
            observed.append(value)
    if observed:
        median = float(statistics.median(observed))
        if median > 0.0:
            return {"family": fam, "cost": median,
                    "source": "settled-median", "n": len(observed)}
    return {"family": fam,
            "cost": float(FAMILY_BASE_COST.get(fam, DEFAULT_FAMILY_COST)),
            "source": "family-table", "n": 0}


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def valuation_factors(slice_doc, family) -> dict:
    """The per-claim valuation factors the decision slice carries.
    Missing faces degrade to the neutral element (1.0) — the draw alone
    then carries the value; nothing is fabricated."""
    fam = _family_token(family)
    doc = slice_doc if isinstance(slice_doc, dict) else {}

    def _face(key: str) -> dict:
        face = doc.get(key)
        return face if isinstance(face, dict) else {}

    evidence = _face("evidence")
    hypothesis = _face("hypothesis")
    deps = _face("dependencies")
    negative = _face("negative_knowledge")
    attempts_map = negative.get("attempts")
    attempts = ((attempts_map.get(fam) or {})
                if isinstance(attempts_map, dict) else {})
    if not isinstance(attempts, dict):
        attempts = {}
    rejects = negative.get("rejects")
    rejects = rejects if isinstance(rejects, dict) else {}
    evidence_factor = min(
        1.0 + EVIDENCE_BONUS_PER_FACT * _count(evidence.get("verified_count")),
        EVIDENCE_FACTOR_CAP)
    hypothesis_factor = min(
        1.0 + HYPOTHESIS_BONUS_PER_OPEN * _count(hypothesis.get("open_count")),
        HYPOTHESIS_FACTOR_CAP)
    deps_factor = 1.0 if deps.get("ready") is not False \
        else DEPS_BLOCKED_FACTOR
    negative_factor = 1.0 / (1.0 + _count(attempts.get("count"))
                             + _count(rejects.get("count")))
    return {"evidence_factor": round(evidence_factor, 6),
            "hypothesis_factor": round(hypothesis_factor, 6),
            "deps_factor": round(deps_factor, 6),
            "negative_factor": round(negative_factor, 6)}


def _slice_factors(ws, claim, family) -> dict:
    """The slice valuation for one claim; a slice fault degrades to the
    neutral factors with ONE warn (a broken read face never invents a
    value)."""
    try:
        from rlvr import decision_context  # noqa: PLC0415 — lazy
        return valuation_factors(
            decision_context.build_slice(ws, claim), family)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the selection never breaks
        warn("rlvr.dispatch_selection.slice",
             f"{claim}: {type(exc).__name__}: {exc}")
        return {"evidence_factor": 1.0, "hypothesis_factor": 1.0,
                "deps_factor": 1.0, "negative_factor": 1.0}


def _dag_factor(ws, claim: str) -> float:
    """The evidence-DAG factor (#1236 E): the share of the claim's
    linked facts whose artifact chain resolves in full (the DAG view's
    own invariant), nudged into [1.0, 1.25] — a scheduling preference
    for provenance-verified chains, never a suppression (floors belong
    to the negative/death faces). Neutral 1.0 on the honest cold start
    (no linked facts)."""
    try:
        from evidence_dag import claim_evidence_ratio  # noqa: PLC0415
        reading = claim_evidence_ratio(ws, claim)
        total = int(reading.get("total") or 0)
        if total <= 0:
            return 1.0
        verified = int(reading.get("verified") or 0)
        return 1.0 + 0.25 * (min(max(verified, 0), total) / total)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the selection never breaks
        warn("rlvr.dispatch_selection.dag",
             f"{claim}: {type(exc).__name__}: {exc}")
        return 1.0


def _factor_product(factors: dict) -> float:
    product = 1.0
    for key in ("evidence_factor", "dag_factor", "hypothesis_factor",
                "deps_factor", "negative_factor"):
        product *= float(factors.get(key) or 1.0)
    return product


def _latest_reward(rows, claim: str):
    """The claim's latest A1 reward (the macro signal), or None when the
    claim never settled."""
    value = None
    for row in (rows or ()):
        if not isinstance(row, dict):
            continue
        if str(row.get("source") or "") != q_cells.A1_SOURCE:
            continue
        if str(row.get("claim") or "") != claim:
            continue
        credit = row.get("credit")
        if isinstance(credit, (int, float)) and not isinstance(credit, bool):
            value = float(credit)
    return value


def _candidate(ws, claim, anchor, family, base, cost_doc, rows,
               context_mean) -> dict:
    """One candidate's draw and receipt block.

    The draw runs under the ECPO calibration: the raw claim-cell Beta is
    shrunk toward the macro context mean (at most
    ``ecpo.CONTEXT_SHRINK_CAP`` pseudo-observations), so one lucky A1
    observation cannot dominate the selection. ``cell`` reports the RAW
    banked masses; ``calibration`` reports the parameters actually
    drawn."""
    from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
    claim_rows = [r for r in rows
                  if isinstance(r, dict)
                  and str(r.get("claim") or "") == claim]
    mass = claim_cell_mass(claim_rows, anchor, family)
    alpha = q_cells.BASE_ALPHA + mass["success"]
    beta = q_cells.BASE_BETA + mass["failure"]
    cal_alpha, cal_beta = ecpo.shrink_beta(alpha, beta, context_mean)
    theta = random.Random(
        f"dispatch-select/{base}/{claim}").betavariate(cal_alpha, cal_beta)
    factors = _slice_factors(ws, claim, family)
    factors["dag_factor"] = _dag_factor(ws, claim)
    latest = _latest_reward(rows, claim)
    if latest is not None and latest <= 0.0:
        # THE anti-farming gate: fact mass cannot raise the selection
        # face when the claim's macro reward is non-positive — the
        # evidence bonus (slice + DAG alike) is neutralized, never a
        # farming channel.
        factors["evidence_factor"] = 1.0
        factors["dag_factor"] = 1.0
        factors["macro_gate"] = "reward_non_positive"
    value = theta * _factor_product(factors)
    cost = float(cost_doc["cost"])
    ratio = value / cost if cost > 0.0 else value
    return {
        "theta": round(theta, 6),
        "value": round(value, 6),
        "cost": round(cost, 6),
        "ratio": round(ratio, 9),
        "cell": {"success": round(mass["success"], 6),
                 "failure": round(mass["failure"], 6),
                 "alpha": round(alpha, 6),
                 "beta": round(beta, 6),
                 "n_pending": int(mass["n_pending"])},
        "calibration": {"context_mean": round(float(context_mean), 6),
                        "alpha": round(cal_alpha, 6),
                        "beta": round(cal_beta, 6)},
        "prior": factors,
        "cost_source": str(cost_doc["source"]),
    }, ratio


def select_claims(ws, anchor, family, *, seed=None, rng=None,
                  rows=None) -> dict:
    """One DTS selection over the dispatchable claims.

    ``anchor`` is the task-open frozen signature (the cell address every
    learning face shares) and ``family`` the decision's drawn method
    family (the executed arm). ``seed`` pins the draw sequence; when
    absent the shipped q_cells seed source f(fold, round) supplies it.
    ``rng`` (a ``random.Random``) is the composition seam. ``rows`` lets
    a caller reuse one trusted-rows read.

    Returns the ``dispatch-selection/1`` receipt: the chosen claim, the
    per-candidate drawn theta/value/cost/ratio (with the cell masses and
    valuation factors that produced them) and the family cost prior's
    provenance. A workspace with no dispatchable claim returns
    ``chosen: None``.
    """
    fam = _family_token(family)
    claims = dispatchable_claims(ws)
    receipt = {"schema": SELECTION_SCHEMA, "anchor": str(anchor),
               "family": fam, "seed": seed}
    if not claims:
        return {**receipt, "chosen": None, "candidates": {}, "cost": None}
    if rng is None:
        rng = (random.Random(seed) if seed is not None
               else q_cells.q_cells_seed_state(ws)[0])
    base = rng.getrandbits(64)
    source_rows = _trusted_rows(ws) if rows is None else rows
    cost_doc = family_cost_prior(ws, anchor, fam, rows=source_rows)
    from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
    context_mean = ecpo.macro_mean(source_rows)
    candidates: dict[str, dict] = {}
    ratios: dict[str, float] = {}
    for claim in claims:
        candidates[claim], ratios[claim] = _candidate(
            ws, claim, anchor, fam, base, cost_doc, source_rows,
            context_mean)
    chosen = min(candidates, key=lambda c: (-ratios[c], c))
    return {**receipt, "chosen": chosen, "candidates": candidates,
            "cost": cost_doc, "context_mean": round(context_mean, 6)}
