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
    Orchestrator (machine) spend is NOT included: the only machine face
    (``runs/.cockpit-ratio.json``) is a session-cumulative
    machine/analysis ratio sample overwritten per tool call, with no
    per-dispatch token count or window — folding it into a dispatch's
    ``cost_t`` would either double-count across settlements or fabricate
    a share (residual gap documented in the rc6 F4b handoff; an exact
    attribution needs a recorded machine-spend baseline/row per round).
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
                "cost_t", "cost_source", "reason", "action_type")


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
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # telemetry read, never a gate
        warn("rlvr.settlement_feed.step", f"{type(exc).__name__}: {exc}")
        return None


def settle_cost(ws, dispatch_row) -> tuple[float | None, str | None]:
    """The settled dispatch's spend as ``(cost_t, source)``.

    Sources, in order: the dispatch row's own ``cost_t``/``cost``; its
    ``usage`` mapping (tokens/seconds); the worker's terminal status file
    (with the step ledger filling a missing duration); the step ledger's
    wall time alone. ``(None, None)`` when nothing measured spend —
    absence stays visible, never a fabricated number. Orchestrator
    (machine) spend is excluded by design: the cockpit ratio face is
    session-cumulative, not per-dispatch (see the module docstring)."""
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


def effective_arm_dims(meta, tier) -> tuple:
    """The EFFECTIVE arm-key dims as ``(context_recipe, verif, tier,
    defaulted)``.

    The recipe dim is the envelope's dispatch CONTEXT recipe
    (``facts_snapshot`` / ``facts_anti_hints`` / ... — the CONTEXT_RECIPES
    vocabulary), never the tool-chain ``recipe_id``: the two namespaces
    stay distinct (recipe_arms.py docstring) — the tool recipe rides its
    own row column. The verification mode is the envelope's; the tier is
    the dispatch's real tier (the receipt) with the envelope value as
    fallback. Every missing v2 action field serves the schema default and
    lands in ``defaulted`` so the write face can mark the row loudly."""
    meta = meta if isinstance(meta, dict) else {}
    defaulted = []
    ctx_recipe = str(meta.get("context_recipe") or "").strip()
    if not ctx_recipe:
        ctx_recipe = "facts_snapshot"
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
    return ctx_recipe, verif, real_tier, sorted(defaulted)


def apply_route_props(row: dict, route_props) -> None:
    """Emit the K20 route-component propensity columns additively from
    the dispatch's route view: finite [0,1] numbers round to 6 dp;
    invalid input degrades to None with one warn per column (never a
    raise); an absent prop keeps every pre-K20 row byte-identical."""
    if not isinstance(route_props, dict):
        return
    for label, key in (("context_recipe_propensity",
                        "context_recipe_propensity"),
                       ("verification_propensity",
                        "verification_propensity")):
        value = route_props.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            warn("rlvr.settlement_feed.route_prop",
                 f"non-numeric {label} dropped: {value!r}")
            continue
        v = float(value)
        if v == v and 0.0 <= v <= 1.0:   # finite + in-range (NaN fails)
            row[key] = round(v, 6)
        else:
            warn("rlvr.settlement_feed.route_prop",
                 f"out-of-range {label} dropped: {value!r}")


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


def _emit_event(ws, kind: str, detail: dict) -> bool:
    """Feed one event to the event loop. Quiet without an event-loop
    document (no loop, no consumer). Fail-open (one warn) — telemetry
    never touches the settle receipt. True when a row was emitted."""
    try:
        ws_path = Path(ws)
        if not (ws_path / _EVENT_REL).is_file():
            return False
        import event_loop  # noqa: PLC0415 — scripts/ on the q-cell path
        event_loop.emit(ws_path, kind, detail)
        return True
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never the settle
        warn("rlvr.settlement_feed.event", f"{type(exc).__name__}: {exc}")
        return False


def _receipt(row) -> dict:
    return {key: row.get(key) for key in RECEIPT_KEYS if key in row}


def emit_settle_event(ws, row) -> bool:
    """Feed one banked settlement credit to the event loop.

    Quiet without an event-loop document (no loop, no consumer) and for
    a receipt with no credit. The emit is fail-open (one warn) and never
    touches the settle receipt. True when the receipt was emitted."""
    if not isinstance(row, dict) or row.get("credit") is None:
        return False
    return _emit_event(ws, "settle.appended", {"row": _receipt(row)})


def emit_credit_banked(ws, arm) -> None:
    """The credit.banked taxonomy row (the banking liveness signal). The
    credit itself rides the settle.appended receipt — this row carries
    only the arm, so one banked credit is one policy observation."""
    _emit_event(ws, "credit.banked", {"arm": str(arm or "run_chain")})


def emit_credit_clawback(ws, arm, credit, reason, row=None) -> None:
    """The credit.clawback taxonomy row: a negative settlement residual
    clawed back previously banked credit. The signed delta rides the
    event so the policy observation face can read the correction."""
    detail = {"arm": str(arm or "run_chain"),
              "reason": str(reason or "clawback")}
    if isinstance(credit, (int, float)) and not isinstance(credit, bool):
        detail["credit"] = float(credit)
    if isinstance(row, dict):
        receipt = _receipt(row)
        if receipt:
            detail["row"] = receipt
    _emit_event(ws, "credit.clawback", detail)


def emit_bank_events(ws, row) -> bool:
    """The two event faces of one banked credit row: the settle.appended
    receipt (the policy observation carrier) plus the credit.banked
    liveness row (arm only — the receipt already carries the credit, so
    one banked credit is one observation). True when settle.appended
    was emitted (the caller records it so a duplicate wake receipt does
    not observe the same credit twice)."""
    if not isinstance(row, dict) or row.get("credit") is None:
        return False
    emitted = emit_settle_event(ws, row)
    emit_credit_banked(
        ws, row.get("method_family") or row.get("arm_key") or "run_chain")
    return emitted


def emit_calibration_event(ws, res, credit, failure_delta, reason) -> None:
    """Emit credit.clawback when a banked micro-calibration residual is
    negative (a clawback); a positive top-up emits its settle receipt
    (the policy observation) plus the credit.banked liveness row.
    Classification follows the primary credit delta (the signed success
    residual, else the failure delta when credit is zero) — a mixed
    residual with positive credit is a top-up, never a clawback."""
    if not (isinstance(res, dict) and res.get("appended")):
        return
    arm = res.get("method_family") or res.get("arm_key") or "run_chain"
    credit_val = (float(credit) if isinstance(credit, (int, float))
                  and not isinstance(credit, bool) else 0.0)
    failure_val = (float(failure_delta)
                   if isinstance(failure_delta, (int, float))
                   and not isinstance(failure_delta, bool) else 0.0)
    primary = credit_val if credit_val != 0.0 else failure_val
    if primary < 0.0:
        emit_credit_clawback(ws, arm, primary,
                             reason or "micro-calibration",
                             row=res.get("row") if credit_val < 0.0
                             else None)
        return
    if primary > 0.0:
        emit_settle_event(ws, res.get("row"))
        emit_credit_banked(ws, arm)
