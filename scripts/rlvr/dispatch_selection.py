#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/dispatch_selection.py — the claim-level DTS selection law.

The chain decision has two axes: which claim (WHAT) and which method
family (HOW). The family axis is the sampler's draw at the task-open
anchor (``PosteriorStrategyStore.method_sample``). This module is the
WHAT axis, and it obeys the same law the L1 planner states:

    for every dispatchable claim:
        belief = the claim's cell at (task-open anchor, family) under
                 the ECPO calibration, times the decision slice's
                 valuation factors
        theta  = ONE independent belief draw from the continuous
                 decision stream (never a deterministic per-name seed)
        value  = theta * factors
        ratio  = value / cost
    chosen = the drawn argmax of value/cost   (ties: claim id ascending)
    cold start (no evidence at the anchor) = a persisted shuffle-dedup
        rotation (consume without replacement; never a fixed order and
        never an independent redraw)

The cell is the CLAIM's own cell: the γ-discounted masses the A1
selection fold (``q_cells.selection_fold``) banks for this claim's
settled reward rows at the (task-open anchor, family) address. The feed
is the macro reward (completion + verified milestones − quadrant-gated cost) —
scalar ladder and judge rows are audit-only here. A claim with no rows
there reads the wide Beta(1,1) — optimism under uncertainty, which is
exactly the exploration the flat register-order pick destroyed.

Every candidate is printed in the receipt with its drawn theta/value/
cost/ratio AND the deterministic reference ratio (the calibrated belief
mean over cost). The reference ratio is the printed reference column —
it never forces the selection: the sampled draw is the sole authority
and a belief-wide lower-ratio arm keeps real probability.

Continuity: the draws ride ``rlvr.dts_stream.DecisionStream`` — a
persisted decision counter (plus the frozen-detector reseed epoch)
mixed into the per-round seed, so two decisions inside one round never
replay the same draw. An explicit ``seed`` bypasses the counter (the
reproducibility pin: same seed + same state = the same selection).

The last five chains' credit allocation rides the receipt as a
reference-only block (bounded, newest first, non-stationary — never
consumed as belief mass).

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

Within-task scope: every read is filtered to this workspace's own
observation rows at the frozen task-open anchor, so earlier tasks in the
same workspace are out by construction and the cross-task warm pool is
never consulted here.

Pure read: nothing in this module writes a store, emits an event, or
gates a dispatch (the stream state file is the one draw-state write).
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
from rlvr import dts_stream

SELECTION_SCHEMA = "dispatch-selection/1"

#: the receipt's last-N-chains credit reference window (reference only)
RECENT_CHAINS_WINDOW = 5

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
    # the relative-advantage consumption face: the claim's rows price as
    # DEVIATIONS from the claim's own mean (>= 3 a1 rows) — the
    # selection question is above/below its own baseline. The row-level
    # fold variant (selection_fold_rows) returns per-row (credit,
    # γ-weight) pairs; the advantage masses are computed ARITHMETICALLY
    # from those pairs — the sealed rows are never altered (tamper-evident
    # seal rejects altered copies), the fold itself stays ABSOLUTE (the
    # revival/death pricing reads it), and the advantage lives only in
    # this derivation (one store, per-consumer derivations).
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
    """The evidence-DAG factor: the share of the claim's linked facts
    whose artifact chain resolves in full (the DAG view's own
    invariant), nudged into [1.0, 1.25] — a scheduling preference for
    provenance-verified chains, never a suppression (floors belong to
    the negative/death faces). Neutral 1.0 on the honest cold start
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


def recent_chains_reference(ws, limit: int = RECENT_CHAINS_WINDOW) -> dict:
    """The last-N-chains credit reference block (reference only).

    Each row names one chain's credit allocation face (chain id, claim,
    family, status, the settlement credit units/band) — newest first,
    bounded at ``limit``. The block is NON-STATIONARY reference material:
    it is never copied into the draw and never ranks a candidate."""
    window = max(0, int(limit))
    rows: list[dict] = []
    try:
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling
        chains = rollout_chain.chains(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.dispatch_selection.chains",
             f"{type(exc).__name__}: {exc}")
        chains = []
    for view in reversed(chains[-window:] if window else []):
        if not isinstance(view, dict):
            continue
        terminal = view.get("terminal")
        terminal = terminal if isinstance(terminal, dict) else {}
        rows.append({
            "chain_id": str(view.get("chain_id") or ""),
            "claim": str(view.get("claim") or ""),
            "family": str(view.get("family") or ""),
            "status": str(view.get("status") or ""),
            "credit_units": terminal.get("credit_units"),
            "credit_band": terminal.get("credit_band"),
        })
    return {"window": window, "reference_only": True,
            "note": "last 5 chains' credit allocation — reference only "
                    "(non-stationary), never copied into the draw",
            "rows": rows}


class DtsSampler:
    """The belief-draw sampler for the WHAT axis (the claim choice).

    One decision = one ``DecisionStream`` draw context: every candidate
    draws ONE independent theta from its own belief (ECPO-calibrated
    Beta posterior) in sorted claim order; the drawn argmax of
    value/cost is the selection. With no evidence at the anchor the
    cold-start shuffle-dedup rotation picks (persisted bag). Every
    candidate's ratio is printed as reference only; the sampled id is
    the sole authority; the reasoning is the sampler's self-explanation."""

    def __init__(self, ws, *, stream: dts_stream.DecisionStream | None = None):
        self.ws = Path(ws)
        self.stream = stream or dts_stream.DecisionStream(self.ws)

    def _belief(self, claim: str, anchor, family: str, cost_doc: dict,
                rows, context_mean: float) -> dict:
        """One candidate's belief block (mass, raw + calibrated
        parameters, valuation factors)."""
        from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
        claim_rows = [r for r in rows
                      if isinstance(r, dict)
                      and str(r.get("claim") or "") == claim]
        mass = claim_cell_mass(claim_rows, anchor, family)
        alpha = q_cells.BASE_ALPHA + mass["success"]
        beta = q_cells.BASE_BETA + mass["failure"]
        cal_alpha, cal_beta = ecpo.shrink_beta(alpha, beta, context_mean)
        factors = _slice_factors(self.ws, claim, family)
        factors["dag_factor"] = _dag_factor(self.ws, claim)
        latest = _latest_reward(rows, claim)
        if latest is not None and latest <= 0.0:
            # THE anti-farming gate: fact mass cannot raise the selection
            # face when the claim's macro reward is non-positive — the
            # evidence bonus (slice + DAG alike) is neutralized, never a
            # farming channel.
            factors["evidence_factor"] = 1.0
            factors["dag_factor"] = 1.0
            factors["macro_gate"] = "reward_non_positive"
        return {"mass": mass, "alpha": alpha, "beta": beta,
                "cal_alpha": float(cal_alpha),
                "cal_beta": float(cal_beta), "factors": factors,
                "cost_source": str(cost_doc["source"])}

    def _draw_candidates(self, order, beliefs, ctx, cost,
                         context_mean) -> tuple[dict[str, dict],
                                                dict[str, float]]:
        """The per-candidate independent belief draws + receipt rows
        (drawn theta/value/cost/ratio + deterministic reference_ratio)."""
        candidates: dict[str, dict] = {}
        ratios: dict[str, float] = {}
        for claim in order:
            b = beliefs[claim]
            theta = ctx.rng.betavariate(b["cal_alpha"], b["cal_beta"])
            factor = _factor_product(b["factors"])
            value = theta * factor
            ratio = value / cost if cost > 0.0 else value
            ref_theta = b["cal_alpha"] / (b["cal_alpha"] + b["cal_beta"])
            ref_value = ref_theta * factor
            ref_ratio = ref_value / cost if cost > 0.0 else ref_value
            ratios[claim] = ratio
            candidates[claim] = {
                "theta": round(theta, 6),
                "value": round(value, 6),
                "cost": round(cost, 6),
                "ratio": round(ratio, 9),
                "reference_ratio": round(ref_ratio, 9),
                "cell": {"success": round(b["mass"]["success"], 6),
                         "failure": round(b["mass"]["failure"], 6),
                         "alpha": round(b["alpha"], 6),
                         "beta": round(b["beta"], 6),
                         "n_pending": int(b["mass"]["n_pending"])},
                "calibration": {"context_mean": round(float(context_mean), 6),
                                "alpha": round(b["cal_alpha"], 6),
                                "beta": round(b["cal_beta"], 6)},
                "prior": b["factors"],
                "cost_source": b["cost_source"],
            }
        return candidates, ratios

    def _choose(self, order, beliefs, ratios,
                ctx) -> tuple[str, str]:
        """The selection: cold start -> the persisted shuffle-dedup
        rotation; warm -> the drawn argmax of value/cost."""
        cold = all(
            b["mass"]["success"] == 0.0 and b["mass"]["failure"] == 0.0
            and int(b["mass"]["n_pending"]) == 0
            for b in beliefs.values())
        if cold:
            return self.stream.rotation_pick(order, ctx), "cold-rotation"
        return min(order, key=lambda c: (-ratios[c], c)), "belief-draw"

    def select(self, anchor, family, *, seed: int | None = None,
               rng: random.Random | None = None,
               rows: list[dict] | None = None) -> dict:
        """One DTS selection over the dispatchable claims (the
        ``dispatch-selection/1`` receipt). ``seed`` pins the draw
        sequence (explicit-seed replay, counter untouched); ``rng`` is
        the composition seam; absent both, the continuous stream
        advances."""
        fam = _family_token(family)
        claims = dispatchable_claims(self.ws)
        receipt = {"schema": SELECTION_SCHEMA, "anchor": str(anchor),
                   "family": fam, "seed": seed}
        if not claims:
            return {**receipt, "chosen": None, "candidates": {},
                    "cost": None}
        ctx = self.stream.next_draw(seed=seed, rng=rng)
        source_rows = _trusted_rows(self.ws) if rows is None else rows
        cost_doc = family_cost_prior(self.ws, anchor, fam, rows=source_rows)
        from rlvr import ecpo  # noqa: PLC0415 — the calibration leaf
        context_mean = ecpo.macro_mean(source_rows)
        order = sorted(claims)
        beliefs = {claim: self._belief(claim, anchor, fam, cost_doc,
                                       source_rows, context_mean)
                   for claim in order}
        candidates, ratios = self._draw_candidates(
            order, beliefs, ctx, float(cost_doc["cost"]), context_mean)
        chosen, mode = self._choose(order, beliefs, ratios, ctx)
        for claim in order:
            candidates[claim]["sampled"] = claim == chosen
        ranking = sorted(order, key=lambda c: (
            -candidates[c]["reference_ratio"], c))
        sampler_block = {**ctx.sampler_block, "mode": mode,
                         "authority": "sampled-draw"}
        return {**receipt, "chosen": chosen, "candidates": candidates,
                "cost": cost_doc, "context_mean": round(context_mean, 6),
                "sampler": sampler_block,
                "reasoning": self._reasoning(mode, chosen, ctx, seed),
                "reference_ranking": ranking,
                "recent_chains_reference": recent_chains_reference(
                    self.ws)}

    @staticmethod
    def _reasoning(mode: str, chosen: str, ctx: dts_stream.DrawContext,
                   seed: int | None) -> str:
        """The sampler's own explanation of the draw (mechanical, no
        posterior parameters — the prompt-grounding axiom)."""
        if seed is not None:
            pin = f"explicit seed {int(seed)} pins the draw; "
        else:
            pin = (f"continuous stream decision {ctx.decision} "
                   f"(reseed epoch {ctx.epoch}); ")
        if mode == "cold-rotation":
            return (pin + f"cold start (no settled evidence at the anchor): "
                    f"shuffle-dedup rotation picked {chosen}; candidate "
                    "ratios are printed reference only")
        return (pin + f"sampled one independent belief draw per candidate "
                f"and selected {chosen} by the drawn value/cost; printed "
                "candidate ratios are reference only — a lower-ratio arm "
                "can win through belief width")


def select_claims(ws, anchor, family, *, seed=None, rng=None,
                  rows=None) -> dict:
    """One DTS selection over the dispatchable claims (module facade over
    ``DtsSampler``). ``seed`` pins the draw sequence; ``rng`` is the
    composition seam; absent both, the continuous stream advances.
    ``rows`` lets a caller reuse one trusted-rows read.

    Returns the ``dispatch-selection/1`` receipt: the chosen claim, the
    per-candidate drawn theta/value/cost/ratio (plus the reference-only
    reference_ratio, cell masses and valuation factors), the sampler
    provenance block, the reasoning, the reference ranking and the last-5
    chains credit reference. A workspace with no dispatchable claim
    returns ``chosen: None``.
    """
    return DtsSampler(ws).select(anchor, family, seed=seed, rng=rng,
                                 rows=rows)
