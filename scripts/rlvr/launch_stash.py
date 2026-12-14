#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/launch_stash.py — the mechanical dispatch-launch stash.

One stash doc per (claim, action_type) under ``runs/``: written by the
dispatch transaction, read by the step settle and the Stop barrier,
consumed by the settle, and swept at the end of a run.

The stash is worker-writable, so every path component is a single token
(stash paths never leave ``runs/``); the learning-channel seal is
verified when armed. The former trajectory columns (``phi`` / ``a`` /
``s`` / ``propensity``) remain in the doc shape as mechanical residue —
their consumer was retired with the frozen trajectory-credit layer.

Fail-open telemetry: every face warns and returns a neutral value rather
than raising into the dispatch/stop path.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from _common import utc_now_z

from rlvr import learning_seal as _seal
from rlvr import transition_ledger as _tl

LAUNCH_REL = "runs/dispatch-launch-{claim}.json"
#: action-type-scoped stashes — a verify/redact act keeps its own stash
#: so it never clobbers a pending dispatch stash for the same claim.
LAUNCH_REL_TYPED = "runs/dispatch-launch-{claim}--{action_type}.json"
#: the stash namespace is owned by this shape; a foreign schema or a
#: status-bearing envelope is never launch state.
LAUNCH_SCHEMA = "dispatch-launch/1"
#: claim/action_type format into the stash FILENAME, so both must be
#: single path tokens (traversal payloads never match).
_STASH_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def launch_path(ws, claim: str, action_type: str) -> Path:
    """The stash path for one action type: ""/"dispatch" keeps the
    untyped filename; any other type lands the scoped sibling. The token
    wall refuses unsafe path components (ValueError) so a worker-writable
    stash can never resolve outside ``runs/``."""
    for name, value in (("claim", claim), ("action_type", action_type)):
        if value in ("", None):
            continue
        if not _STASH_TOKEN_RE.match(str(value)):
            raise ValueError(
                f"unsafe launch-stash {name} {value!r}: not a single "
                f"path token (stash paths never leave runs/)")
    base = Path(ws)
    if action_type in ("", "dispatch"):
        return base / LAUNCH_REL.format(claim=claim)
    return base / LAUNCH_REL_TYPED.format(claim=claim,
                                          action_type=action_type)


def safe_stash_token(value) -> bool:
    """One stash path component is safe iff it is a single token: starts
    alnum, then alnum / ``.`` / ``_`` / ``-`` only, bounded length."""
    return bool(_STASH_TOKEN_RE.match(str(value or "")))


def record_launch(ws, claim: str, action_key: str, phi: float | None = None,
                  s_hash: str = "", propensity: float | None = None,
                  action_type: str = "dispatch", variant: str = "",
                  branch_budget: dict | None = None,
                  dispatch_id: str | None = None) -> dict | None:
    """Stash the launch-side state at dispatch time. Fail-open telemetry:
    never raises into the dispatch path. A fresh ``attempt_id`` is
    stamped so a settle that outlived a re-dispatch can be refused.
    ``branch_budget`` rides the stash for the barrier/waste faces;
    ``dispatch_id`` rides when supplied."""
    try:
        ws = Path(ws)
        p = launch_path(ws, claim, action_type)
        p.parent.mkdir(parents=True, exist_ok=True)
        doc = {
            "schema": LAUNCH_SCHEMA,
            "ts": utc_now_z(),
            "claim": str(claim),
            "a": str(action_key),
            "s": str(s_hash),
            "phi": 0.0 if phi is None else float(phi),
            "action_type": str(action_type or "dispatch"),
            "attempt_id": uuid.uuid4().hex[:12],
            **({"variant": str(variant)} if variant else {}),
            **({"propensity": float(propensity)}
               if propensity is not None else {}),
            **({"branch_budget": {str(k): v for k, v in
                                  dict(branch_budget).items()}}
               if branch_budget else {}),
            **({"dispatch_id": str(dispatch_id)}
               if str(dispatch_id or "").strip() else {}),
        }
        doc = _seal.sign_row(doc)
        p.write_text(json.dumps(doc), encoding="utf-8")
        return doc
    except (OSError, ValueError) as exc:
        from kunglao_log import warn  # noqa: PLC0415
        warn("launch_stash.record_launch", f"{type(exc).__name__}: {exc}")
        return None


def record_agent_id(ws, claim: str, agent_id: str,
                    action_type: str = "dispatch") -> dict | None:
    """Bind the host-assigned subagent id (the Agent PostToolUse tool
    response's ``agentId``) onto the pending launch stash. The
    SubagentStop payload carries that same id, so the round-closure
    face can prove a stop belongs to this launch (a phantom/foreign
    stop must not consume the launch or park for it). Additive key +
    re-seal; fail-open (None + ONE warn). When the seal channel is
    armed (or the row carries a seal block) the existing row must
    verify — a missing or invalid seal is refused loudly, NEVER
    re-signed over tamper."""
    try:
        aid = str(agent_id or "").strip()
        if not aid or not safe_stash_token(claim):
            return None
        p = launch_path(Path(ws), claim, action_type)
        if not p.is_file():
            return None
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return None
        if _seal.armed() or isinstance(doc.get("seal"), dict):
            ok, why = _seal.verify_row(doc)
            if not ok:
                from kunglao_log import warn  # noqa: PLC0415
                warn("launch_stash.record_agent_id",
                     f"launch stash seal invalid or missing ({why}) — "
                     f"refusing to bind agent id")
                return None
        if str(doc.get("agent_id") or "") == aid:
            return doc
        body = {k: v for k, v in doc.items() if k != "seal"}
        body["agent_id"] = aid
        body = _seal.sign_row(body)
        if _seal.armed() and not isinstance(body.get("seal"), dict):
            from kunglao_log import warn  # noqa: PLC0415
            warn("launch_stash.record_agent_id",
                 "seal mint refused — the row stays untouched")
            return None
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(body), encoding="utf-8")
        tmp.replace(p)
        return body
    except (OSError, ValueError) as exc:
        from kunglao_log import warn  # noqa: PLC0415
        warn("launch_stash.record_agent_id", f"{type(exc).__name__}: {exc}")
        return None


def current_dispatch_id(ws, claim: str,
                        action_type: str = "dispatch") -> str | None:
    """The dispatch currently executing ``claim``, read from the stash.
    The stash is worker-writable, so its ``dispatch_id`` is trusted only
    after the seal check when the channel is armed. None names the
    degradation (a pre-stamp or untrusted stash), never a guess."""
    try:
        p = launch_path(Path(ws), claim, action_type)
        if not p.is_file():
            return None
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            return None
        if _seal.armed() or isinstance(doc.get("seal"), dict):
            ok, why = _seal.verify_row(doc)
            if not ok:
                from kunglao_log import warn  # noqa: PLC0415
                warn("launch_stash.current_dispatch_id",
                     f"launch stash seal invalid ({why}) — the dispatch "
                     f"id is not trusted")
                return None
        did = str(doc.get("dispatch_id") or "").strip()
        return did or None
    except (OSError, ValueError):
        return None


def stash_identity(path: Path) -> tuple[str, str] | None:
    """(claim, action_type) for one stash file. The doc wins when it
    carries the fields; otherwise the filename is decoded. None when
    neither yields a claim (not a stash shape — skipped, never guessed)."""
    claim = action_type = ""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = None
    if isinstance(doc, dict):
        claim = str(doc.get("claim") or "").strip()
        action_type = str(doc.get("action_type") or "").strip()
    if not claim:
        rest = path.stem
        prefix = "dispatch-launch-"
        if rest.startswith(prefix):
            rest = rest[len(prefix):]
        if "--" in rest:
            rest, action_type = rest.rsplit("--", 1)
        claim = rest.strip()
    if not claim:
        return None
    return claim, (action_type or "dispatch")


def sweep_orphan_launches(ws) -> list[dict]:
    """The end-of-run sweep over the launch-stash namespace: every
    ``runs/dispatch-launch-*.json`` with no committed transition row for
    its (claim, action_type) is an orphan. Emits exactly ONE warn trace
    when orphans exist; returns the orphan list for the caller. The
    transition history is read-only, so the sweep never writes."""
    orphans: list[dict] = []
    try:
        ws = Path(ws)
        runs = ws / "runs"
        if not runs.is_dir():
            return orphans
        settled = {(str(r.get("dispatch_id") or ""),
                    str(r.get("action_type") or "dispatch"))
                   for r in _tl.read_transitions(ws)}
        for path in sorted(runs.glob("dispatch-launch-*.json")):
            ident = stash_identity(path)
            if ident is None or ident in settled:
                continue
            orphans.append({"claim": ident[0], "action_type": ident[1],
                            "path": str(path), "ts": _stash_ts(path)})
        if orphans:
            from kunglao_log import warn  # noqa: PLC0415
            listing = ", ".join(f"{o['claim']}/{o['action_type']}"
                                for o in orphans[:5])
            more = f" (+{len(orphans) - 5} more)" if len(orphans) > 5 else ""
            warn("launch_stash.sweep_orphan_launches",
                 f"{len(orphans)} orphan launch stash(es) with no "
                 f"transitions row: {listing}{more}")
    except OSError as exc:
        from kunglao_log import warn  # noqa: PLC0415
        warn("launch_stash.sweep_orphan_launches",
             f"{type(exc).__name__}: {exc}")
        return []
    return orphans


def _stash_ts(path: Path) -> str:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(doc.get("ts") or "") if isinstance(doc, dict) else ""
