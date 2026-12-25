# -*- coding: utf-8 -*-
"""devkit/testsuites/properties.py — the scenario-level property faces.

The property registry the harness's check_property dispatches to, split
out of dst_harness (the 800-line discipline). The invariants' ids route
to InvariantSet; these are the faces a scenario declares that are not
single-ledger invariants — lifecycle completion, settler identity rate,
dispatch coverage, sample diversity, and the liveness quantities.

Every face is a pure read over the produced workspace (+ the run's own
trace/sample log), returning (subject, reason) pairs — the harness
wraps them as violations.
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from devkit.testsuites.liveness import LivenessAudit

#: the lifecycle ops the green baseline's completion property requires
#: (a scenario declaring the property must run them all, ok in trace)
LIFECYCLE_OPS = ("sample", "dispatch", "worker_run", "closure",
                 "redteam", "park_settlement", "settler_rule",
                 "settle", "posterior_update", "transition")


def seven_steps(harness, ws: Path) -> list[tuple[str, str]]:
    """The lifecycle completed: every lifecycle op in the program
    actually ran ok (the trace is the evidence)."""
    seen = {t.op for t in harness.trace if t.ok}
    program = {str(op.get("op")) for op in harness.scenario.ops}
    missing = [op for op in LIFECYCLE_OPS
               if op in program and op not in seen]
    if missing:
        return [("lifecycle", f"steps did not complete: {missing}")]
    return []


def settler_identity(harness, ws: Path) -> list[tuple[str, str]]:
    """100% settler identity on settled wire rows."""
    rep = LivenessAudit(ws, warn_sink=lambda _m: None).audit()
    if rep.settled_count and rep.identity_rate < 1.0:
        return [("settler-identity",
                 f"identity rate {rep.identity_rate:.2f} < 1.0")]
    return []


def dispatch_coverage(harness, ws: Path) -> list[tuple[str, str]]:
    """Every dispatchable register claim received a dispatch attempt
    (the stranded-claim form: 18h zero progress)."""
    doc = yaml.safe_load((ws / "claim-register.yaml")
                         .read_text(encoding="utf-8")) or {}
    claims = [c for c in (doc.get("claims") or [])
              if isinstance(c, dict) and c.get("id")]
    dispatched = {str(row.get("claim") or "")
                  for row in _dispatch_ledger_rows(ws)}
    return [(str(c.get("id")),
             "dispatchable claim never dispatched (stranded)")
            for c in claims
            if str(c.get("id")) not in dispatched
            and _is_dispatchable(c)]


def sample_diversity(harness, ws: Path) -> list[tuple[str, str]]:
    """Two draws in the same round must not repeat when the belief
    advanced (the DTS ordered-replay form)."""
    draws = harness.sample_log
    if len(draws) >= 2 and len(set(draws)) == 1 and draws[0]:
        return [(draws[0], f"identical draw {draws[0]!r} repeated "
                 f"{len(draws)}x — the sampler replays instead of "
                 f"sampling")]
    return []


def liveness_quantity(key: str):
    """One liveness quantity > 0 (settled / promotion / posterior bump)."""
    def face(harness, ws: Path) -> list[tuple[str, str]]:
        rep = LivenessAudit(ws, warn_sink=lambda _m: None).audit()
        if int(getattr(rep, key)) <= 0:
            return [(key, f"liveness quantity {key} = 0")]
        return []
    return face


def _dispatch_ledger_rows(ws: Path) -> list[dict]:
    """The dispatch-ledger/1 rows (runs/dispatch-ledger.jsonl) — the
    dispatch attempt evidence the coverage property reads."""
    path = ws / "runs" / "dispatch-ledger.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def _is_dispatchable(claim: dict) -> bool:
    status = str(claim.get("status") or "").upper()
    return status in ("OPEN", "PARTIALLY-VERIFIED", "PARTIAL")
