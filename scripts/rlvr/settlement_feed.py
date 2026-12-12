# -*- coding: utf-8 -*-
"""rlvr/settlement_feed.py — the settlement feed's spend reader and the
loop's credit-event carrier.

Two faces sit beside the q-cell settlement bank:

  - ``settle_cost`` prices one settled dispatch from the spend sources
    that exist at settle time, in priority order: a cost recorded on the
    dispatch row itself, the dispatch's usage mapping, the worker's
    terminal status file (``tokens:`` / ``duration_s:`` — the session
    usage capture), then the step ledger's wall time. No source means
    ``(None, None)`` — the cost column is never fabricated. The cost
    convention is the settlement bookkeeping's own ratio
    (tokens/1e4 + seconds/3600), matching ``reward_signal.cost_term``.
  - ``emit_settle_event`` feeds one banked terminal settlement credit to
    the event loop as a ``settle.appended`` receipt carrying the credit
    and the arm, so the loop's policy observation face receives it. The
    emit is fail-open and quiet when the workspace has no event-loop
    document (no loop, no consumer).

Both faces are telemetry: neither gates a dispatch nor moves credit.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from kunglao_log import warn

#: the settlement cost convention (tokens/1e4 + seconds/3600) — the same
#: ratios as ``reward_signal.cost_term``; restated here to keep this
#: module import-light (one value per repo, cross-linked by comment).
COST_TOKENS_DIV = 10_000.0
COST_SECONDS_DIV = 3_600.0

_TOKEN_RE = re.compile(r"^\s*tokens\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*$",
                       re.IGNORECASE)
_SECONDS_RE = re.compile(r"^\s*duration_s\s*:\s*([0-9]+(?:\.[0-9]+)?)\s*$",
                         re.IGNORECASE)
_EVENT_REL = Path("runs") / ".event-loop.json"

#: the receipt fields the loop's observation face reads (credit + the
#: arm family projection). Absent keys stay absent.
RECEIPT_KEYS = ("claim", "dispatch_id", "method_family", "arm_key",
                "signature_hash", "credit", "source", "credit_kind",
                "cost_t", "cost_source", "reason")


def coerce_cost(cost_t, cost_source=None) -> tuple[float | None, str | None]:
    """The cost boundary: a finite non-negative number rounded to 6 dp,
    else ``(None, None)`` with ONE warn. A source rides only with a
    valid cost."""
    if cost_t is None:
        return None, None
    if isinstance(cost_t, bool) or not isinstance(cost_t, (int, float)):
        warn("rlvr.settlement_feed.cost",
             f"non-numeric cost_t dropped: {cost_t!r}")
        return None, None
    value = float(cost_t)
    if not math.isfinite(value) or value < 0.0:
        warn("rlvr.settlement_feed.cost",
             f"invalid cost_t dropped: {cost_t!r}")
        return None, None
    source = str(cost_source).strip() if cost_source else ""
    return round(value, 6), (source or None)


def _worker_status_spend(ws, agent: str) -> tuple | None:
    """``(tokens, seconds)`` from the worker's terminal status file — the
    LAST ``tokens:`` / ``duration_s:`` line wins (append-only log). The
    exact agent file is preferred; a suffixed worker id carrying the
    agent stem falls back to the newest match. None = no spend fields."""
    if not agent:
        return None
    runs = Path(ws) / "runs"
    path = runs / f"worker-status-{agent}.md"
    if not path.is_file():
        matches = sorted(runs.glob(f"worker-status-{agent}*.md"))
        if not matches:
            return None
        try:
            path = max(matches, key=lambda p: p.stat().st_mtime)
        except OSError:
            path = matches[-1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    tokens = seconds = None
    for line in text.splitlines():
        match = _TOKEN_RE.match(line)
        if match:
            tokens = float(match.group(1))
        match = _SECONDS_RE.match(line)
        if match:
            seconds = float(match.group(1))
    if tokens is None and seconds is None:
        return None
    return tokens, seconds


def _step_wall_seconds(ws, agent: str) -> float | None:
    """Wall seconds over the step ledger rows carrying this agent
    identity (``session_id`` or ``agent_id``). None = no measured rows."""
    if not agent:
        return None
    try:
        from rlvr import step_ledger as _sl  # noqa: PLC0415 — lazy sibling
        total_ms = 0.0
        for row in _sl.read_steps(ws):
            if str(row.get("session_id") or "") != agent \
                    and str(row.get("agent_id") or "") != agent:
                continue
            value = row.get("duration_ms")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            if math.isfinite(float(value)) and float(value) >= 0.0:
                total_ms += float(value)
        return total_ms / 1000.0 if total_ms > 0.0 else None
    except Exception as exc:  # noqa: BLE001 — telemetry read, never a gate
        warn("rlvr.settlement_feed.step", f"{type(exc).__name__}: {exc}")
        return None


def settle_cost(ws, dispatch_row) -> tuple[float | None, str | None]:
    """The settled dispatch's spend as ``(cost_t, source)``.

    Sources, in order: the dispatch row's own ``cost_t``/``cost``; its
    ``usage`` mapping (tokens/seconds); the worker's terminal status file
    (with the step ledger filling a missing duration); the step ledger's
    wall time alone. ``(None, None)`` when nothing measured spend —
    absence stays visible, never a fabricated number."""
    row = dispatch_row if isinstance(dispatch_row, dict) else {}
    for key in ("cost_t", "cost"):
        value = row.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        if math.isfinite(float(value)) and float(value) >= 0.0:
            return coerce_cost(value, "dispatch")
    usage = row.get("usage")
    if isinstance(usage, dict):
        tokens = usage.get("tokens")
        seconds = usage.get("seconds")
        measured = [v for v in (tokens, seconds)
                    if isinstance(v, (int, float))
                    and not isinstance(v, bool)]
        if measured:
            cost = (max(0.0, float(tokens or 0.0)) / COST_TOKENS_DIV
                    + max(0.0, float(seconds or 0.0)) / COST_SECONDS_DIV)
            return coerce_cost(cost, "dispatch-usage")
    agent = str(row.get("agent") or "").strip()
    status = _worker_status_spend(ws, agent)
    if status is not None:
        tokens, seconds = status
        if seconds is None:
            seconds = _step_wall_seconds(ws, agent)
        cost = ((tokens or 0.0) / COST_TOKENS_DIV
                + (seconds or 0.0) / COST_SECONDS_DIV)
        return coerce_cost(cost, "worker-status")
    seconds = _step_wall_seconds(ws, agent)
    if seconds is not None:
        return coerce_cost(seconds / COST_SECONDS_DIV, "step-ledger")
    return None, None


def effective_arm_dims(meta, recipe_view, tier) -> tuple:
    """The EFFECTIVE arm-key dims as ``(recipe, verif, tier, defaulted)``.

    The recipe dim is the executed tool-chain arm (the recipe view's id —
    the sampler's accepted draw or the dispatch's declared arm); the
    envelope context recipe is the fallback only for the none gap. The
    verification mode is the envelope's; the tier is the dispatch's real
    tier (the receipt) with the envelope value as fallback. Every missing
    v2 action field serves the schema default and lands in ``defaulted``
    so the write face can mark the row loudly."""
    meta = meta if isinstance(meta, dict) else {}
    view = recipe_view if isinstance(recipe_view, dict) else {}
    defaulted = []
    recipe = str(view.get("recipe_id") or "").strip()
    if not recipe:
        recipe = str(meta.get("context_recipe") or "").strip()
        if not recipe:
            recipe = "facts_snapshot"
            defaulted.append("context_recipe")
    verif = str(meta.get("verification_mode") or "").strip()
    if not verif:
        verif = "none"
        defaulted.append("verification_mode")
    real_tier = tier if tier is not None else meta.get("tier")
    if real_tier is None:
        real_tier = 0
        defaulted.append("tier")
    for field in ("action_type", "control"):
        if not str(meta.get(field) or "").strip():
            defaulted.append(field)
    return recipe, verif, real_tier, sorted(defaulted)


def bank_cost(ws, dispatch_row, explicit_cost=None) -> tuple:
    """``(cost_t, source)`` for one settled dispatch: the caller's
    explicit cost (the fixture override) wins; else the measured spend.
    An absent source is ONE canonical warn and ``(None, None)`` — cost is
    never fabricated."""
    if explicit_cost is not None:
        return coerce_cost(explicit_cost, "caller")
    cost, source = settle_cost(ws, dispatch_row)
    if cost is None:
        warn("rlvr.settlement_feed.cost_missing",
             "settled credit has no measured spend source — cost_t "
             "stays unset (never fabricated)")
    return cost, source


def emit_settle_event(ws, row) -> None:
    """Feed one banked settlement credit to the event loop.

    Quiet without an event-loop document (no loop, no consumer) and for
    a receipt with no credit. The emit is fail-open (one warn) and never
    touches the settle receipt."""
    try:
        if not isinstance(row, dict) or row.get("credit") is None:
            return
        ws_path = Path(ws)
        if not (ws_path / _EVENT_REL).is_file():
            return
        import event_loop  # noqa: PLC0415 — scripts/ on the q-cell path
        receipt = {key: row.get(key) for key in RECEIPT_KEYS if key in row}
        event_loop.emit(ws_path, "settle.appended", {"row": receipt})
    except Exception as exc:  # noqa: BLE001 — telemetry, never the settle
        warn("rlvr.settlement_feed.event", f"{type(exc).__name__}: {exc}")
