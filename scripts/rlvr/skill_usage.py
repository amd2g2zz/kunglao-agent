#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/skill_usage.py — the sanctioned writer for skill-usage rows.

The PreToolUse cue gate calls ``record_use`` at its ALLOW tail: one
``skill-outcome/1`` row per admitted workspace-skill invocation. The
claim is resolved from the workspace's live chain context — the open
chain first, then the live pending chain decision, then the unsettled
dispatch launch stash. An absent or ambiguous context records nothing.

The gate's verdict is never changed here: a fault is one canonical warn
and a non-recording result. Recording only ever appends to the skill's
own outcome log through ``skill_store.record_outcome``.
"""
from __future__ import annotations

import json
from pathlib import Path

from kunglao_log import warn

from rlvr import skill_store as store


def _unique_context(rows: list[dict],
                    source: str) -> tuple[dict | None, int]:
    """One live chain context off one tier of rows: exactly one distinct
    claim yields it; zero or several yield (None, count)."""
    claims = {str(row.get("claim") or "").strip() for row in rows}
    claims.discard("")
    if len(claims) != 1:
        return None, len(claims)
    claim = next(iter(claims))
    row = next(row for row in rows
               if str(row.get("claim") or "").strip() == claim)
    return {"claim": claim,
            "dispatch_id": str(row.get("dispatch_id") or "").strip() or None,
            "decision_id": str(row.get("decision_id") or "").strip() or None,
            "source": source}, 1


def _live_pending(ws_path: Path) -> list[dict]:
    """The live pending chain decisions of one workspace."""
    from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling leaf
    root = ws_path / rollout_chain.PENDING_DIR_REL
    out: list[dict] = []
    try:
        paths = sorted(root.glob("pending-*.json"))
    except OSError as exc:
        warn("rlvr.skill_usage.pending", f"{exc}")
        return out
    for path in paths:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        if doc.get("schema") != rollout_chain.PENDING_SCHEMA:
            continue
        claim = str(doc.get("claim") or "").strip()
        if not claim:
            continue
        live = rollout_chain.pending_decision(ws_path, claim)
        if live is None:
            continue
        out.append({
            "claim": str(live.get("claim") or claim),
            "dispatch_id": (str(live.get("consumed_by") or "").strip()
                            or None),
            "decision_id": (str(live.get("decision_id") or "").strip()
                            or None)})
    return out


def _launch_context(ws_path: Path) -> list[dict]:
    """The unsettled dispatch-launch stashes of one workspace."""
    from rlvr import launch_stash  # noqa: PLC0415 — lazy sibling leaf
    out: list[dict] = []
    try:
        paths = sorted((ws_path / "runs").glob("dispatch-launch-*.json"))
    except OSError as exc:
        warn("rlvr.skill_usage.launch", f"{exc}")
        return out
    for path in paths:
        ident = launch_stash.stash_identity(path)
        if ident is None or ident[1] not in ("", "dispatch"):
            continue
        claim = ident[0]
        out.append({
            "claim": claim,
            "dispatch_id": launch_stash.current_dispatch_id(ws_path, claim),
            "decision_id": None})
    return out


def resolve_use_context(ws) -> dict | None:
    """The live chain context of one workspace: the open chain's claim,
    else the live pending decision's claim, else the unsettled dispatch
    stash's claim. Exactly one distinct claim must sit in the first
    populated tier; an ambiguous tier refuses (None). The chain view is
    read only when its ledger file exists, so a workspace with no
    learning state stays silent."""
    from rlvr import consolidated_ledger  # noqa: PLC0415 — light leaf
    ws_path = Path(ws)
    opens: list[dict] = []
    ledger = ws_path / consolidated_ledger.CONSOLIDATED["chains"]
    if ledger.is_file():
        from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling leaf
        opens = [dict(row) for row in rollout_chain.chains(ws_path,
                                                           status="open")]
    for rows, source in ((opens, "open-chain"),
                         (_live_pending(ws_path), "pending-decision"),
                         (_launch_context(ws_path), "dispatch-launch")):
        ctx, claims = _unique_context(rows, source)
        if claims == 1:
            return ctx
        if claims > 1:
            return None
    return None


def record_use(ws, name, *, session_id: str = "") -> dict:
    """The sanctioned usage writer: one outcome row per admitted skill
    invocation, the claim resolved from the workspace's live chain
    context. Absent or ambiguous context records nothing; a fault is one
    canonical warn and a non-recording result. Never raises."""
    try:
        ctx = resolve_use_context(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the gate verdict stands
        warn("rlvr.skill_usage.record_use", f"{type(exc).__name__}: {exc}")
        return {"recorded": False, "reason": "resolve-fault",
                "skill": str(name)}
    if ctx is None:
        return {"recorded": False, "reason": "no-live-claim-context",
                "skill": str(name)}
    try:
        return store.record_outcome(
            ws, name, claim=ctx["claim"], outcome_ws=ws,
            verdict=store.OUTCOME_PENDING,
            dispatch_id=ctx.get("dispatch_id"), session_id=session_id)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the gate verdict stands
        warn("rlvr.skill_usage.record_use", f"{type(exc).__name__}: {exc}")
        return {"recorded": False, "reason": "record-fault",
                "skill": str(name)}
