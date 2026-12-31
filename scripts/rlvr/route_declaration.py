# -*- coding: utf-8 -*-
"""route_declaration.py — the dispatch route declaration face.

The `[strategy <id>]` marker at the dispatch gate's ALLOW tail declares
one of the closed route words; the declaration row (``strategic-action/1``
in the experience family) rides the unified ledger with the route's
behavior propensity (Laplace-smoothed prior share). The last row is the
live face. A markerless pass lands the honest gap row
(``declared: false`` / ``route: null``) — a silent default is never the
norm; the settle side maps the absence toward the disposition algebra's
residual word per the disposition algebra.

Zero LLM judgment: the builder validates the row shape, the propensity
is the history share, and a failed append is reported, never hidden.
"""
from __future__ import annotations

from . import consolidated_ledger
from .disposition import _is_real_number, _nonempty_str

#: the row's schema stamp (the unified-ledger attribution contract)
SCHEMA = "strategic-action/1"

#: the documented residual word — the settle-side absence mapping when a
#: dispatch declared no route (the unfinished gate's disposition word).
SURRENDER = "SURRENDER"

#: the closed route vocabulary (the route choice words the dispatch
#: gate's marker parser declares)
STRATEGIC_ACTIONS = ("FIGHT", "BYPASS", "INVEST")

#: every field the dispatch-declaration row carries (route/declared/
#: trace_id instead of episode_id/action)
DECLARATION_FIELDS = ("schema", "claim", "route", "propensity",
                      "declared", "trace_id", "ts")

#: how many RECENT declaration rows the readers consider (the strategy-log
#: writer's cap pattern: the consolidated experience file is append-only
#: and grows one row per dispatch, so the per-dispatch reader faces bound
#: their window instead of scanning history without end). The prior share
#: is the RECENT behavior policy; the settle-side full join keeps its own
#: ``read()`` face.
DECLARATION_HISTORY_MAX = 200

#: the Laplace smoothing of the prior share: a route the workspace never
#: declared still keeps a positive propensity under any history (a
#: probability-0 draw for a taken action is invalid for IPS — the
#: propensity-coherence family's pathology), and the cold start falls out
#: as the exact uniform prior ((0 + alpha) / (0 + alpha * K) = 1 / K).
SMOOTHING_ALPHA = 1.0


class RouteDeclarationError(ValueError):
    """A declaration row violates the ``strategic-action/1`` contract."""


_TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _validate_ts(ts) -> str:
    import datetime  # noqa: PLC0415 — the stamp reader
    if not isinstance(ts, str) or not ts.strip():
        raise RouteDeclarationError("ts must be a non-empty string")
    try:
        datetime.datetime.strptime(ts, _TS_FORMAT)
    except ValueError as exc:
        raise RouteDeclarationError(
            f"ts must be the house ISO-8601 UTC stamp ({_TS_FORMAT}), "
            f"got {ts!r}") from exc
    return ts


def declaration_rows(ws, history_max: int = DECLARATION_HISTORY_MAX,
                     ) -> list[dict]:
    """The RECENT declaration-face rows, oldest first (episode-face rows
    — the ``action``/``episode_id`` shape — are excluded; at most the
    last ``history_max`` rows are considered, so the per-dispatch
    readers stay bounded over the append-only ledger)."""
    rows = [row for row in consolidated_ledger.read(
        ws, "experience", schema_prefix=SCHEMA)
        if isinstance(row, dict) and "declared" in row]
    if history_max is not None and history_max >= 0:
        rows = rows[-history_max:]
    return rows


def latest_declaration(ws, claim: str | None = None,
                       history_max: int = DECLARATION_HISTORY_MAX,
                       ) -> dict | None:
    """The live declaration face: the LAST declaration row (within the
    recent window), claim-scoped when a claim is given (the
    reversed-join the disposition producer uses; last-row-wins like the
    strategy-log reader). None on a cold workspace — the honest
    silence, never a fabricated row."""
    for row in reversed(declaration_rows(ws, history_max)):
        if claim is None or str(row.get("claim") or "") == claim:
            return row
    return None


def route_propensity(ws, route, history_max: int = DECLARATION_HISTORY_MAX,
                     ) -> float | None:
    """The behavior-policy propensity of a declared route: its
    Laplace-smoothed share of the workspace's PRIOR declared dispatch
    rows over the RECENT window (``(hits + alpha) / (total + alpha*K)``
    with the named module constants; the uniform prior over the closed
    set falls out on a cold workspace — the choice there is
    prior-only). None when no route was declared — the honest gap
    carries no propensity. Callers compute this BEFORE appending the
    dispatch's own row, so a choice never raises its own propensity."""
    if route not in STRATEGIC_ACTIONS:
        return None
    declared = [row for row in declaration_rows(ws, history_max)
                if row.get("declared") is True]
    alpha = SMOOTHING_ALPHA
    k = len(STRATEGIC_ACTIONS)
    hits = sum(1 for row in declared if row.get("route") == route)
    return round((hits + alpha) / (len(declared) + alpha * k), 6)


def build_declaration_row(*, claim: str, route, propensity, declared: bool,
                          trace_id, ts: str) -> dict:
    """Validate and shape one dispatch-declaration row (pure).

    A declared row carries the behavior propensity (the route's prior
    share under the workspace's own declaration history); an undeclared
    dispatch records the honest gap — ``declared: false`` with
    ``route: null`` and ``propensity: null`` (a propensity without a
    route would be a fabricated probability; a route word on a gap row
    would be a fabricated declaration). ``trace_id`` is optional (the
    mission chain id when the dispatch resolved one)."""
    claim_token = _nonempty_str(claim)
    if claim_token is None:
        raise RouteDeclarationError("claim must be a non-empty string")
    if not isinstance(declared, bool):
        raise RouteDeclarationError("declared must be a bool")
    if trace_id is not None and _nonempty_str(trace_id) is None:
        raise RouteDeclarationError(
            "trace_id must be a non-empty string or None")
    _validate_ts(ts)
    if declared:
        if route not in STRATEGIC_ACTIONS:
            raise RouteDeclarationError(
                f"a declared row's route must be one of "
                f"{STRATEGIC_ACTIONS}; got {route!r}")
        if not _is_real_number(propensity) or not 0.0 <= propensity <= 1.0:
            raise RouteDeclarationError(
                "propensity must be a finite number in [0, 1]")
    else:
        if route is not None:
            raise RouteDeclarationError(
                "an undeclared dispatch carries no route (the honest gap "
                "is declared=false with route=null, never a route word)")
        if propensity is not None:
            raise RouteDeclarationError(
                "an undeclared dispatch carries no propensity (a "
                "propensity requires a declared route)")
    return {
        "schema": SCHEMA,
        "claim": claim_token,
        "route": route,
        "propensity": propensity,
        "declared": declared,
        "trace_id": _nonempty_str(trace_id),
        "ts": ts,
    }


def append_declaration(ws, row: dict) -> dict:
    """Append one dispatch-declaration row through the unified ledger.

    APPEND-only by contract: repeated dispatches preserve their history
    (the LAST row is the live face — the strategy-log reader's
    semantics), so there is no dedupe and no idempotence, and no event
    emission (the dispatch tail is hooks-side; the unified-log dispatch
    row is the observability face). The row is revalidated through the
    builder, so the file only ever carries builder-shaped rows. A
    failed append is reported (``appended`` False), never hidden."""
    if not isinstance(row, dict) or row.get("schema") != SCHEMA:
        raise RouteDeclarationError(f"row must be a {SCHEMA!r} object")
    missing = [field for field in DECLARATION_FIELDS if field not in row]
    if missing:
        raise RouteDeclarationError(
            f"row missing required field(s): {missing}")
    canonical = build_declaration_row(
        claim=row.get("claim"), route=row.get("route"),
        propensity=row.get("propensity"), declared=row.get("declared"),
        trace_id=row.get("trace_id"), ts=row.get("ts"))
    appended = bool(consolidated_ledger.append(ws, "experience", canonical))
    return {"row": canonical, "appended": appended}
