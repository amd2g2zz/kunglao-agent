# -*- coding: utf-8 -*-
"""rlvr/skill_arms.py — skill operations as learnable chain options
(rc6 K21 / O2).

The chain decision samples ONE skill-operation arm alongside the route
components:

  * ``none``            — no skill operation planned this chain;
  * ``author_skill``    — author a new candidate (staging-only via the
                          existing skill_create face);
  * ``use_skill:<name>``— plan an ACTIVE workspace skill into the
                          rollout (surfaces in the dispatch envelope /
                          worker brief via the signal binding);
  * ``refine_skill:<name>`` — plan a refinement pass on an active skill
                          or a staged candidate.

The candidate set is the workspace's own skill store state (never a
static "always use skill X"): active skills offer use/refine, staged
candidates offer refine, and the baseline ``none`` / ``author_skill``
arms always compete. Sampling weights follow the recipe_arms posture:
``prior * max(theta, THETA_FLOOR)`` where theta is a Beta(1 + success,
1 + failure) posterior mean. A skill's posterior is driven ONLY by its
attributed settled outcome rows in this workspace (verified = success;
failed / refuted = failure; pending uses, demotion barriers,
un-attributed legacy rows and other workspaces carry no outcome);
``author_skill`` pools the workspace's settled skill outcomes; ``none``
stays at its Beta(1,1) prior. Deterministic for (seed, weights).
"""
from __future__ import annotations

import hashlib
import json
import random

from kunglao_log import warn

from rlvr import skill_exemption as exemption
from rlvr import skill_store as store

SCHEMA = "skill-arm/1"

ARM_NONE = "none"
ARM_AUTHOR = "author_skill"
USE_PREFIX = "use_skill:"
REFINE_PREFIX = "refine_skill:"

THETA_FLOOR = 0.1

PRIOR_NONE = 0.4
PRIOR_AUTHOR = 0.2
PRIOR_USE = 0.35
PRIOR_REFINE = 0.15


def _skill_verdict_counts(ws, name: str) -> tuple[float, float]:
    """(success, failure) of the skill's attributed settled outcomes in
    THIS workspace (barriers and un-attributed legacy rows ignored)."""
    try:
        return store.outcome_counts(ws, name)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # read face, never a raise
        warn("skill_arms.outcomes", f"{name}: {type(exc).__name__}: {exc}")
        return 0.0, 0.0


def _theta(success: float, failure: float) -> float:
    alpha = 1.0 + success
    beta = 1.0 + failure
    return max(alpha / (alpha + beta), THETA_FLOOR)


def arm_weights(ws) -> dict[str, float]:
    """The sampling weights of the workspace's skill-operation arms.
    Every arm is strictly positive (floored, never deleted)."""
    active = {n for n in store.list_active(ws)
              if not exemption.is_exempt_skill(ws, n)}
    candidates = {n for n in store.list_candidates(ws)
                  if not exemption.is_exempt_skill(ws, n)}
    names = sorted(active | candidates)
    counts = {name: _skill_verdict_counts(ws, name) for name in names}
    total_s = sum(c[0] for c in counts.values())
    total_f = sum(c[1] for c in counts.values())
    weights: dict[str, float] = {
        ARM_NONE: round(PRIOR_NONE * _theta(0.0, 0.0), 9),
        ARM_AUTHOR: round(PRIOR_AUTHOR * _theta(total_s, total_f), 9),
    }
    for name in names:
        s, f = counts[name]
        theta = _theta(s, f)
        if name in active:
            weights[USE_PREFIX + name] = round(PRIOR_USE * theta, 9)
        weights[REFINE_PREFIX + name] = round(PRIOR_REFINE * theta, 9)
    return weights


def _rng_for(weights: dict[str, float],
             seed: int | None) -> random.Random:
    payload = json.dumps(
        {"seed": seed,
         "weights": {k: round(v, 9) for k, v in sorted(weights.items())}},
        sort_keys=True, ensure_ascii=False)
    return random.Random(int(hashlib.sha256(
        payload.encode("utf-8")).hexdigest()[:16], 16))


def sample_skill_arm(ws, *, seed: int | None = None) -> dict:
    """Draw ONE skill-operation arm. Returns the skill-arm/1 record
    ``{schema, arm, propensity, weights}``; deterministic for explicit
    ``seed``, ``seed=None`` advances the continuous decision stream."""
    weights = arm_weights(ws)
    order = sorted(weights)
    total = sum(weights.values())
    if total <= 0.0 or not total == total:  # pragma: no cover — floor > 0
        raise ValueError("skill_arms: degenerate sampling weights")
    if seed is None:
        from rlvr import dts_stream  # noqa: PLC0415 — lazy leaf
        rng = dts_stream.decision_draw(ws).rng
    else:
        rng = _rng_for(weights, seed)
    u = rng.random() * total
    chosen, cumulative = order[-1], 0.0
    for arm in order:
        cumulative += weights[arm]
        if u <= cumulative:
            chosen = arm
            break
    return {"schema": SCHEMA, "arm": chosen,
            "propensity": round(weights[chosen] / total, 6),
            "weights": weights}
