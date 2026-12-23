# -*- coding: utf-8 -*-
"""rlvr/ecpo.py — ECPO-style calibration for the decision samplers.

The system observes single-digit counts per run; a low-n Beta posterior
is the largest error source (one lucky observation can dominate a draw).
This face applies the ECPO calibration posture to the three existing
decision samplers (the method-family DTS, the claim-cell DTS and the
step-action Thompson policy):

  * LOW-n SHRINKAGE: an arm whose observed mass is small is shrunk
    toward its context mean — the context enters the posterior as at
    most ``CONTEXT_SHRINK_CAP`` pseudo-observations, so the arm's own
    evidence must outgrow the cap before it can dominate.

  * MACRO FALLBACK: a context anchor observed below
    ``ANCHOR_NOISE_MIN`` is noise; it falls back to the MACRO reward
    mean (the A1 reward mapped onto [0, 1]) instead of steering the draw
    on a handful of rows.

All constants are documented policy values, not fitted. Pure functions;
callers own their samplers.
"""
from __future__ import annotations

#: at most this many pseudo-observations of the context mean enter a
#: low-n arm (the ECPO shrink cap; documented, not fitted)
CONTEXT_SHRINK_CAP = 2.0

#: below this observed mass a context anchor is noise and falls back to
#: the macro reward mean
ANCHOR_NOISE_MIN = 2.0

#: the neutral prior mean when no macro reward row exists
NEUTRAL_MEAN = 0.5

#: Beta parameters must stay strictly positive: a context mean at the
#: band edge (macro r = -1 or r = 2) clamps inside the open interval
MEAN_EPSILON = 1e-6

#: the A1 reward band [-1, 2] mapped onto [0, 1] — the macro mean face
A1_BAND_MIN = -1.0
A1_BAND_MAX = 2.0


def _valid_mean(value: float) -> float:
    """Clamp a mean into the open (0, 1) interval the Beta draw needs."""
    return min(1.0 - MEAN_EPSILON,
               max(MEAN_EPSILON, float(value)))


def context_mean(means) -> float:
    """The mean of the given per-arm posterior means; an empty input is
    the neutral prior (never a fabricated 1.0/0.0)."""
    values = [float(m) for m in means if isinstance(m, (int, float))
              and not isinstance(m, bool)]
    return sum(values) / len(values) if values else NEUTRAL_MEAN


def shrink_mean(mean: float, n_observed: float, context: float, *,
                cap: float = CONTEXT_SHRINK_CAP) -> float:
    """Shrink ``mean`` toward ``context``: the context's weight is
    ``cap / (cap + n)``, so zero observations read exactly the context
    and the arm's own evidence takes over as n grows."""
    n = max(0.0, float(n_observed))
    w = cap / (cap + n) if cap + n > 0.0 else 0.0
    return _valid_mean(w * float(context) + (1.0 - w) * float(mean))


def shrink_beta(alpha: float, beta: float, context: float, *,
                cap: float = CONTEXT_SHRINK_CAP) -> tuple[float, float]:
    """The shrunk Beta parameters: the base Beta(1,1) mass plus the
    observed mass plus the context pseudo-observations ``cap``, with the
    mean blended by :func:`shrink_mean`. A zero-observation arm returns
    exactly the context mean."""
    alpha = float(alpha)
    beta = float(beta)
    n = max(0.0, alpha + beta - 2.0)   # observed mass over the Beta(1,1) base
    mean = alpha / (alpha + beta) if alpha + beta > 0.0 else NEUTRAL_MEAN
    blended = shrink_mean(mean, n, context, cap=cap)
    mass = 2.0 + n + cap
    return mass * blended, mass * (1.0 - blended)


def macro_mean(rows) -> float:
    """The MACRO context mean from A1 reward rows (``source: a1``):
    each signed reward r is mapped onto [0, 1] as
    ``(r - A1_BAND_MIN) / (A1_BAND_MAX - A1_BAND_MIN)``, averaged, and
    then shrunk toward the neutral prior by its own count (one bad row
    is noise, not a verdict on every arm). No A1 row -> the neutral
    prior (0.5)."""
    values: list[float] = []
    for row in (rows or ()):
        if not isinstance(row, dict):
            continue
        if str(row.get("source") or "") != "a1":
            continue
        credit = row.get("credit")
        if isinstance(credit, bool) or not isinstance(credit, (int, float)):
            continue
        mapped = (float(credit) - A1_BAND_MIN) / (A1_BAND_MAX - A1_BAND_MIN)
        values.append(max(0.0, min(1.0, mapped)))
    if not values:
        return NEUTRAL_MEAN
    raw = sum(values) / len(values)
    return shrink_mean(raw, len(values), NEUTRAL_MEAN)


def anchor_fallback(anchor_mean: float, n_anchor: float, macro: float, *,
                    floor: float = ANCHOR_NOISE_MIN) -> float:
    """A noisy context anchor falls back to the macro mean: below the
    noise floor the anchor's weight is ``n/floor``; at or above it the
    anchor stands on its own observations."""
    n = max(0.0, float(n_anchor))
    if n >= floor or floor <= 0.0:
        return float(anchor_mean)
    w = n / floor
    return w * float(anchor_mean) + (1.0 - w) * float(macro)
