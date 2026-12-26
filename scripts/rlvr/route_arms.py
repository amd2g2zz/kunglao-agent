# -*- coding: utf-8 -*-
"""rlvr/route_arms.py — route-component arms (rc6 K20 / O1).

The chain decision samples the dispatch's ROUTE components instead of
carrying a constant tuple:

  * ``context_recipe`` — the dispatch CONTEXT recipe (the schema's
    CONTEXT_RECIPES vocabulary; the 4-dim arm key's recipe dim);
  * ``verification_mode`` — the verification strategy arms the envelope
    schema allows for a worker dispatch (``none`` / ``replay_probe``);
  * the tool-chain ``recipe_id`` — the recipe-arm substrate
    (``recipe_arms.sample_recipe`` — the same deterministic draw the
    ALLOW-tail reconciler recomputes, so the sampled id can ride the
    envelope/prompt while the ALLOW tail keeps its anti-spoof record).

Posteriors are per (family, dim): Beta(1 + success, 1 + failure) folded
from the sealed q-cell settlement rows (source ``settlement`` or the A1
``a1`` reward rows, solve credit only — ``credit_kind: verification``
is excluded, mirroring recipe_arms.arm_fold). A dispatch row carries
the route arms but no credit, so the posterior moves ONLY on settled
credit and persists across decide invocations through the workspace
ledger (the same trusted fold substrate recipe_arms already reads).

Naming split kept (recipe_arms.py docstring): ``context_recipe`` is the
dispatch CONTEXT recipe (facts_snapshot / facts_anti_hints / ...);
``recipe_id`` is the TOOL-CHAIN arm. They never share a field or a
fold — the settlement's arm key carries the context recipe dim, and the
tool recipe stays on its own ``recipe_id`` column.

Cold start = priors with gravity: the old forced tuple
(facts_snapshot / none) and the signal_binding macro-reward escalation
rule (``r <= 0`` -> replay_probe) are the PRIORS, not a permanent
override. Every arm stays floored at THETA_FLOOR (floored, never
deleted — revivable on new evidence), and the sampling weight is
``prior * max(theta, THETA_FLOOR)``.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

from kunglao_log import warn

#: the route-arms record schema
SCHEMA = "route-arms/1"

#: the single rollout-chain executor agent (SKILL.md: every analysis
#: chain runs through kunglao-worker); the decision-time recipe draw is
#: agent-aware with the SAME identity the ALLOW-tail reconciler resolves.
WORKER_AGENT = "kunglao-worker"

#: the context-recipe arms — the dispatch-envelope schema's closed
#: vocabulary (pinned against hooks/lib_kunglao.CONTEXT_RECIPES by test)
CONTEXT_RECIPE_ARMS = ("minimal", "facts_snapshot", "facts_anti_hints",
                       "full_recall")

#: the verification-mode arms sampled at chain-decision time (the
#: worker-dispatch subset of the schema's VERIFICATION_MODES; the
#: verifier-only oracle_case / red_team modes are separate acts)
VERIFICATION_ARMS = ("none", "replay_probe")

#: dim -> arm vocabulary
DIM_ARMS: dict[str, tuple[str, ...]] = {
    "context_recipe": CONTEXT_RECIPE_ARMS,
    "verification_mode": VERIFICATION_ARMS,
}

#: cold-start priors: the pre-F4a forced tuple (facts_snapshot / none)
CONTEXT_RECIPE_PRIORS: dict[str, float] = {
    "minimal": 0.15, "facts_snapshot": 0.6, "facts_anti_hints": 0.15,
    "full_recall": 0.1,
}
VERIFICATION_PRIORS: dict[str, float] = {"none": 0.6,
                                         "replay_probe": 0.4}
#: the old signal_binding escalation rule as a prior (macro reward
#: r <= 0 biases the draw toward a replay probe, never forces it)
VERIFICATION_ESCALATED_PRIORS: dict[str, float] = {"none": 0.2,
                                                   "replay_probe": 0.8}

#: posterior-mean floor (mirror of recipe_arms.THETA_FLOOR; kept local
#: so the two modules never import across faces)
THETA_FLOOR = 0.1

#: the routes the dispatch observation records (the propensity columns)
_PROPENSITY_COLS = ("context_recipe_propensity",
                    "verification_propensity")


def _zero_counts() -> dict:
    return {"success": 0.0, "failure": 0.0, "rows": 0}


def _settled_rows(ws) -> list[dict]:
    """The sealed q-cell observation rows (trusted fold substrate)."""
    from rlvr import learning_seal as _seal  # noqa: PLC0415
    from rlvr import q_cells as _qc  # noqa: PLC0415 — lazy (cycle wall)
    return _seal.trusted_rows(_qc.JSONLQStore(Path(ws)).observations(),
                              op="route_arms.route_fold")


def _route_row(row):
    """One sealed observation row -> ``(identity, source, family, dims,
    value)``, or None when it is not a settled-credit route row.
    ``dims`` lists only the route dims whose arm value is in the
    vocabulary (an unknown value is ignored for that dim)."""
    if not isinstance(row, dict):
        return None
    source = str(row.get("source") or "")
    if source not in ("settlement", "a1"):
        return None
    if str(row.get("credit_kind") or "") == "verification":
        return None
    credit = row.get("credit")
    if isinstance(credit, bool) or not isinstance(credit, (int, float)):
        return None
    parts = str(row.get("arm_key") or "").split("|")
    if len(parts) < 4:
        return None
    family = parts[0].strip() or str(row.get("method_family") or "")
    if not family:
        return None
    dims = []
    for dim, idx in (("context_recipe", 1), ("verification_mode", 2)):
        arm = parts[idx].strip()
        if arm in DIM_ARMS[dim]:
            dims.append((dim, arm))
    if not dims:
        return None
    ident = (str(row.get("claim") or "").strip()
             or str(row.get("dispatch_id") or "").strip())
    return ident, source, family, dims, max(0.0, min(1.0, float(credit)))


def route_fold(ws) -> dict[str, dict[str, dict]]:
    """Per (family, dim, arm) solve-credit counts folded from the sealed
    q-cell rows. Only settled-credit rows move the fold: source
    ``settlement`` (signed step / micro calibration / ladder credit) or
    the A1 ``a1`` macro reward; dispatch rows carry no credit and never
    fold, and ``credit_kind: verification`` is excluded. A dispatch
    credited by BOTH a settlement row and its A1 reward folds ONCE
    (settlement preferred; A1 is the fallback when no settlement row
    exists), so one episode is never counted twice. Rows join on the
    claim id (the A1 reward leg keys on the claim; settlement rows carry
    the real dispatch id), falling back to the dispatch id."""
    out: dict[str, dict[str, dict]] = {}
    try:
        rows = _settled_rows(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never the producer
        warn("route_arms.fold", f"{type(exc).__name__}: {exc}")
        return out
    parsed = [p for p in (_route_row(r) for r in rows) if p is not None]
    settled_ids = {p[0] for p in parsed
                   if p[1] == "settlement" and p[0]}
    seen_a1: set = set()
    for ident, source, family, dims, value in parsed:
        if source == "a1" and ident:
            if ident in settled_ids or ident in seen_a1:
                continue
            seen_a1.add(ident)
        fam = out.setdefault(family, {})
        for dim, arm in dims:
            cell = fam.setdefault(dim, {}).setdefault(arm, _zero_counts())
            cell["success"] += value
            cell["failure"] += 1.0 - value
            cell["rows"] += 1
    return out


def _priors(dim: str, macro_reward: float | None) -> dict[str, float]:
    if dim == "verification_mode":
        if isinstance(macro_reward, (int, float)) \
                and not isinstance(macro_reward, bool) \
                and macro_reward <= 0:
            return dict(VERIFICATION_ESCALATED_PRIORS)
        return dict(VERIFICATION_PRIORS)
    return dict(CONTEXT_RECIPE_PRIORS)


def _macro_reward(ws, claim: str | None) -> float | None:
    """The claim's latest sealed A1 reward value (the escalation prior's
    input), or None when absent."""
    if not claim:
        return None
    try:
        from rlvr import rubric as _rubric  # noqa: PLC0415 — lazy
        latest = None
        for row in _rubric.a1_rows(ws):
            if str(row.get("claim") or "") == str(claim):
                latest = row
        if latest is None:
            return None
        credit = latest.get("credit")
        if isinstance(credit, bool) or not isinstance(credit, (int, float)):
            return None
        return float(credit)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # read face, never a raise
        warn("route_arms.macro", f"{type(exc).__name__}: {exc}")
        return None


def arm_weights(ws, family: str, dim: str, *,
                macro_reward: float | None = None,
                fold: dict | None = None) -> dict[str, float]:
    """The sampling weights of one family's route dim:
    ``prior * max(theta, THETA_FLOOR)`` where theta is the arm's Beta
    posterior mean (Beta(1 + success, 1 + failure)) from settled
    credit. Unknown arms are absent; every listed arm stays positive."""
    arms = DIM_ARMS.get(dim)
    if not arms:
        raise ValueError(f"route_arms.arm_weights: unknown dim {dim!r}")
    counts = ((fold if fold is not None else route_fold(ws))
              .get(str(family), {}).get(dim, {}))
    priors = _priors(dim, macro_reward)
    weights: dict[str, float] = {}
    for arm in arms:
        cell = counts.get(arm) or _zero_counts()
        alpha = 1.0 + float(cell["success"])
        beta = 1.0 + float(cell["failure"])
        theta = max(alpha / (alpha + beta), THETA_FLOOR)
        weights[arm] = round(priors[arm] * theta, 9)
    return weights


def _rng_for(family: str, dim: str, weights: dict[str, float],
             seed: int | None) -> random.Random:
    """Deterministic per-dim draw seed: same seed + family + weights =
    same draw; the draw moves when the seed or the evidence moves."""
    payload = json.dumps(
        {"seed": seed, "family": str(family), "dim": dim,
         "weights": {k: round(v, 9) for k, v in sorted(weights.items())}},
        sort_keys=True, ensure_ascii=False)
    return random.Random(int(hashlib.sha256(
        payload.encode("utf-8")).hexdigest()[:16], 16))


def _draw(weights: dict[str, float],
          rng: random.Random) -> tuple[str, float]:
    order = sorted(weights)
    total = sum(weights.values())
    if total <= 0.0 or not total == total:  # pragma: no cover — floor > 0
        raise ValueError("route_arms._draw: degenerate sampling weights")
    u = rng.random() * total
    chosen, cumulative = order[-1], 0.0
    for arm in order:
        cumulative += weights[arm]
        if u <= cumulative:
            chosen = arm
            break
    return chosen, round(weights[chosen] / total, 6)


def sample_route(ws, family: str, *, claim: str | None = None,
                 seed: int | None = None,
                 fold: dict | None = None,
                 agent: str | None = None) -> dict:
    """Sample ONE route tuple for one family at chain-decision time.

    Returns the flat route-arms/1 record (the envelope's v2 fields +
    their propensities): ``context_recipe``, ``verification_mode``,
    ``recipe_id``, ``agent``, the three propensities and the
    sampling-weight blocks. Deterministic for explicit (seed, family,
    posteriors); ``seed=None`` advances the continuous decision stream
    (successive same-round decisions never replay) — no wall clock. The
    tool-chain recipe uses recipe_arms' own deterministic, AGENT-AWARE
    sampler with the SAME agent identity the ALLOW-tail reconciler
    resolves (default ``WORKER_AGENT``; the identity rides the
    record/envelope), so the receipt's propensity matches and no
    spurious deviation is recorded."""
    family = str(family or "")
    agent = str(agent or WORKER_AGENT)
    fold = fold if fold is not None else route_fold(ws)
    macro = _macro_reward(ws, claim)
    cr_weights = arm_weights(ws, family, "context_recipe",
                             macro_reward=macro, fold=fold)
    vm_weights = arm_weights(ws, family, "verification_mode",
                             macro_reward=macro, fold=fold)
    if seed is None:
        from rlvr import dts_stream  # noqa: PLC0415 — lazy leaf
        draw_rng = dts_stream.decision_draw(ws).rng
    else:
        draw_rng = None
    cr_arm, cr_prop = _draw(
        cr_weights,
        draw_rng if draw_rng is not None else
        _rng_for(family, "context_recipe", cr_weights, seed))
    vm_arm, vm_prop = _draw(
        vm_weights,
        draw_rng if draw_rng is not None else
        _rng_for(family, "verification_mode", vm_weights, seed))
    recipe = None
    try:
        from rlvr import recipe_arms as _ra  # noqa: PLC0415 — lazy
        recipe = _ra.sample_recipe(ws, family, agent=agent)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the honest none gap
        warn("route_arms.recipe", f"{type(exc).__name__}: {exc}")
    recipe = recipe if isinstance(recipe, dict) else {}
    return {
        "schema": SCHEMA,
        "family": family,
        "agent": agent,
        "context_recipe": cr_arm,
        "context_recipe_propensity": cr_prop,
        "verification_mode": vm_arm,
        "verification_propensity": vm_prop,
        "recipe_id": recipe.get("recipe_id"),
        "recipe_propensity": recipe.get("propensity"),
        "context_recipe_weights": cr_weights,
        "verification_mode_weights": vm_weights,
        "recipe_weights": recipe.get("weights") or {},
    }


def record_dispatch_route(ws, family: str, envelope_meta,
                          *, claim: str | None = None) -> dict:
    """The dispatch-row route view at the ALLOW tail: the propensity of
    the envelope's declared context_recipe / verification_mode under the
    current route weights (the anti-spoof sampling face — the envelope
    cannot inflate its own propensity). Returns ``{context_recipe,
    verification_mode, context_recipe_propensity,
    verification_propensity}``; an arm outside the sampler support
    reads 0.0 (the honest number, never a gap). Fail-open at the
    caller."""
    meta = envelope_meta if isinstance(envelope_meta, dict) else {}
    ctx = str(meta.get("context_recipe") or "").strip() or "facts_snapshot"
    verif = str(meta.get("verification_mode") or "").strip() or "none"
    try:
        fold = route_fold(ws)
        macro = _macro_reward(ws, claim)
        out = {"context_recipe": ctx, "verification_mode": verif}
        for dim, arm, col in (
                ("context_recipe", ctx, _PROPENSITY_COLS[0]),
                ("verification_mode", verif, _PROPENSITY_COLS[1])):
            weights = arm_weights(ws, str(family), dim,
                                  macro_reward=macro, fold=fold)
            total = sum(weights.values())
            out[col] = (round(weights.get(arm, 0.0) / total, 6)
                        if total > 0.0 else 0.0)
        return out
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never the gate
        warn("route_arms.dispatch_view", f"{type(exc).__name__}: {exc}")
        return {"context_recipe": ctx, "verification_mode": verif,
                _PROPENSITY_COLS[0]: None, _PROPENSITY_COLS[1]: None}


#: the honest recipe-view gap (recipe_arms' none record)
_RECIPE_GAP = {"recipe_id": None, "propensity": None, "source": "none",
               "sampled_recipe": None, "deviates": False,
               "registered": None, "reason": None}


def dispatch_views(ws, family: str, envelope_meta, *,
                   prompt: str | None = None, agent: str | None = None,
                   claim: str | None = None) -> tuple[dict, dict]:
    """The two ALLOW-tail views of one dispatch: ``(recipe_view,
    route_view)``. Each face is fail-open (one warn, its honest gap) so
    a view fault never breaks the dispatch observation."""
    meta = envelope_meta if isinstance(envelope_meta, dict) else {}
    recipe = dict(_RECIPE_GAP)
    try:
        from rlvr import recipe_arms as _ra  # noqa: PLC0415 — lazy
        recipe = _ra.record_dispatch_recipe(
            ws, family=family, envelope_meta=meta, prompt=prompt,
            agent=agent, claim=claim)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry, never the gate
        warn("route_arms.recipe_view", f"{type(exc).__name__}: {exc}")
    route = record_dispatch_route(ws, family, meta, claim=claim)
    return recipe, route


def sample_decision_arms(ws, claim: str, family: str,
                         seed: int | None = None,
                         agent: str | None = None
                         ) -> tuple[dict | None, dict | None]:
    """Sample the chain decision's route components and skill-operation
    arm in one fail-open call. A fault is ONE warn and that arm stays
    None (the decision still stands)."""
    route = None
    skill_arm = None
    try:
        route = sample_route(ws, family, claim=claim, seed=seed,
                             agent=agent)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the decision still stands
        warn("route_arms.decision_route", f"{claim}: "
             f"{type(exc).__name__}: {exc}")
    try:
        from rlvr import skill_arms as _sa  # noqa: PLC0415 — lazy
        skill_arm = _sa.sample_skill_arm(ws, seed=seed)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the decision still stands
        warn("route_arms.decision_skill", f"{claim}: "
             f"{type(exc).__name__}: {exc}")
    return route, skill_arm
