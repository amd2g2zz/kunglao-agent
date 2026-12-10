#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/l1_cells.py — the L1 value-cell store and fold (read face).

The L1 planner's read layer: append-order observation rows keyed by
(state_signature, action_kind), the DTS-discounted Beta-fold over the
history that exists, the posterior/draw faces, the deterministic seed
source, and the offline cell table.

The rollout-return recording hook and its return arithmetic were retired
with the frozen trajectory-credit layer; no production face appends new
terminal observations. The store's append face stays a library call (the
fold's input shape and the eval/test seeding surface).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

if __package__ in (None, ""):
    # direct-path execution: the package parent (scripts/) is inserted
    # BEFORE the sibling imports.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import iter_jsonl, warn

from rlvr import learning_seal as _seal
from rlvr import state as ssig

OBS_SCHEMA = "l1-value-obs/1"
TABLE_SCHEMA = "l1-value-table/1"
OBS_REL = "runs/l1-value-log.jsonl"

# Beta(1,1) — the one aggregate uniform base.
BASE_ALPHA = 1.0
BASE_BETA = 1.0

# The L1 action vocabulary: the closed list of WHAT the planner may
# choose — the owner ruling's five actions plus the acquisition arm.
ACTION_KINDS = ("dispatch", "park", "split", "verify", "reuse",
                "distill")


class L1Store(Protocol):
    """The thin store seam — any append-order observation feed."""

    def observations(self) -> list[dict]: ...


class InMemoryStore:
    """The protocol stub — composition/tests, no filesystem."""

    def __init__(self, rows: Iterable[dict] | None = ()):
        self._rows = [dict(r) for r in (rows or ())]

    def observations(self) -> list[dict]:
        return list(self._rows)


class JSONLStore:
    """The default day-one store: runs/l1-value-log.jsonl (tolerant)."""

    def __init__(self, root):
        self.path = Path(root) / OBS_REL

    def observations(self) -> list[dict]:
        if not self.path.is_file():
            return []
        try:
            text = self.path.read_text(encoding="utf-8",
                                       errors="replace")
        except OSError as exc:
            from kunglao_log import warn  # noqa: PLC0415
            warn("l1_cells_log_read",
                 f"{type(exc).__name__}: {exc} — log reads as empty")
            return []
        return [row for row in iter_jsonl(text.splitlines())
                if isinstance(row, dict)]


def default_store(ws) -> L1Store:
    return JSONLStore(ws)


def has_observations(store: L1Store) -> bool:
    """True once the store carries at least one numeric return — the
    advisory face's dormancy gate. Non-mapping rows are skipped."""
    return any(isinstance(r, dict) and _return_of(r) is not None
               for r in store.observations())


def _return_of(row: dict):
    """A row's numeric return; absent/non-numeric/bool/NaN -> None."""
    r = row.get("return")
    if isinstance(r, bool) or not isinstance(r, (int, float)):
        return None
    r = float(r)
    if r != r or r in (float("inf"), float("-inf")):
        return None
    return r


def _now() -> str:
    from harness_common import utc_now_z  # noqa: PLC0415
    return utc_now_z()


def _append_row(path: Path, row: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        import os
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
        return True
    except OSError as exc:
        warn("l1_cells.append", f"{type(exc).__name__}: {exc}")
        return False


def record_observation(ws, state_signature, action_kind, ret, *,
                       claim: str | None = None, source: str = "manual",
                       steps: int | None = None,
                       components: dict | None = None,
                       ts: str | None = None) -> dict:
    """Append one observation row. The action vocabulary is a closed wall
    (a bad kind is a caller bug — fail fast); the signature must be a
    12-hex state hash or a snapshot mapping; store I/O is fail-open."""
    sig = _coerce_signature(state_signature)
    kind = str(action_kind or "")
    if kind not in ACTION_KINDS:
        raise ValueError(
            f"action_kind must be one of {ACTION_KINDS}: {action_kind!r}")
    if isinstance(ret, bool) or not isinstance(ret, (int, float)) \
            or float(ret) != float(ret) \
            or float(ret) in (float("inf"), float("-inf")):
        raise ValueError(f"return must be a finite number: {ret!r}")
    row = {
        "schema": OBS_SCHEMA,
        "ts": ts or _now(),
        "source": str(source),
        "claim": (str(claim) if claim else None),
        "state_signature": sig,
        "action_kind": kind,
        "return": round(float(ret), 6),
        **({"steps": int(steps)} if steps is not None else {}),
        **({"components": dict(components)} if components else {}),
    }
    row = _seal.sign_row(row)
    appended = _append_row(Path(ws) / OBS_REL, row)
    return {"appended": appended,
            "reason": None if appended else "write-failed",
            "row": row}


_SIG_HASH_RE = None


def _coerce_signature(state_signature) -> str:
    """Snapshot dict -> canonical hash; 12-hex string passes through;
    anything else is a caller bug (the q_cells boundary face)."""
    global _SIG_HASH_RE
    if isinstance(state_signature, dict):
        return ssig.signature_hash(dict(state_signature))
    if isinstance(state_signature, str):
        if _SIG_HASH_RE is None:
            import re
            _SIG_HASH_RE = re.compile(r"^[0-9a-f]{12}$")
        if _SIG_HASH_RE.fullmatch(state_signature):
            return state_signature
    raise ValueError(
        f"state_signature must be a state_signature snapshot dict or a "
        f"12-hex signature hash; got {state_signature!r:.80}")


def state_signature_of(ws) -> str:
    """The workspace's canonical pre-decision state hash."""
    return ssig.signature_hash(ssig.snapshot(ws))


@dataclass(frozen=True)
class ValueCounts:
    """One cell's gamma-discounted masses."""
    state_signature: str
    action_kind: str
    success: float = 0.0
    failure: float = 0.0
    n: int = 0

    @property
    def evidence(self) -> float:
        return self.success + self.failure


@dataclass(frozen=True)
class ValueFold:
    """The gamma-discounted read view over a store's observations."""
    cells: dict[tuple[str, str], ValueCounts] = field(default_factory=dict)

    def cell(self, signature_hash: str, action_kind: str) -> ValueCounts:
        return self.cells.get(
            (signature_hash, action_kind),
            ValueCounts(signature_hash, action_kind))


class GammaSchedule(Protocol):
    def gamma(self) -> float: ...

    def observe(self, outcome) -> None: ...


def _resolve_schedule(gamma) -> GammaSchedule:
    """The gamma face resolution delegates to the canonical q_cells face
    (one implementation, one boundary contract — the L1 cells mirror the
    L2 machinery rather than re-declaring it)."""
    from rlvr.q_cells import _resolve_schedule as _canonical  # noqa: PLC0415
    return _canonical(gamma)


def fold(store: L1Store, gamma=None) -> ValueFold:
    """DTS-discounted fold over the return stream: each row is decayed
    once per LATER row at that row's event-time gamma (no peeking). A
    row's return splits into the two Beta masses: success += w*max(R, 0),
    failure += w*max(-R, 0); 0.0 banks no mass but still counts. Rows
    without a numeric return are the honest gap: skipped."""
    schedule = _resolve_schedule(gamma)
    rows = [r for r in _seal.trusted_rows(store.observations(),
                                          op="rlvr.l1_cells.fold")
            if isinstance(r, dict) and _return_of(r) is not None]
    n = len(rows)
    gammas = [0.0] * n
    for i, row in enumerate(rows):
        gammas[i] = schedule.gamma()
        schedule.observe(max(_return_of(row), 0.0))
    weights = [1.0] * n
    w = 1.0
    for i in range(n - 2, -1, -1):
        w *= gammas[i + 1]
        weights[i] = w
    cells: dict[tuple[str, str], ValueCounts] = {}
    for i, row in enumerate(rows):
        ret = _return_of(row)
        weight = weights[i]
        key = (str(row.get("state_signature") or ""),
               str(row.get("action_kind") or ""))
        cell = cells.get(key) or ValueCounts(key[0], key[1])
        cells[key] = ValueCounts(
            key[0], key[1],
            success=cell.success + weight * max(ret, 0.0),
            failure=cell.failure + weight * max(-ret, 0.0),
            n=cell.n + 1)
    return ValueFold(cells)


def cell_posterior(fold_view: ValueFold, signature_hash: str,
                   action_kind: str) -> tuple[float, float]:
    """The cell's Beta posterior (alpha, beta). A nowhere-observed cell
    is the wide Beta(1,1)."""
    cell = fold_view.cell(signature_hash, action_kind)
    return (BASE_ALPHA + cell.success, BASE_BETA + cell.failure)


def sample_value(fold_view: ValueFold, signature_hash: str,
                 action_kind: str, rng: random.Random) -> float:
    """One DTS draw theta ~ Beta(cell posterior)."""
    alpha, beta = cell_posterior(fold_view, signature_hash, action_kind)
    return rng.betavariate(alpha, beta)


def seed_state(ws) -> tuple[random.Random, int]:
    """The planner's seed source: a digest over the canonical fold payload
    PLUS the round axis; no wall clock."""
    from priority_ratio import round_index  # noqa: PLC0415
    rnd = round_index(ws)
    store = default_store(ws)
    schedule = _resolve_schedule(None)
    fold_view = fold(store, gamma=schedule)
    payload = {
        "cells": sorted(
            [sig, kind, round(c.success, 9), round(c.failure, 9), c.n]
            for (sig, kind), c in fold_view.cells.items()),
        "gamma_schedule": {"floor": schedule.gamma_floor,
                           "ema_lambda": schedule.ema_lambda},
        "round": rnd,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True,
                   ensure_ascii=False).encode("utf-8")).hexdigest()
    return random.Random(int(digest[:16], 16)), rnd


def value_table(ws, gamma=None) -> dict:
    """The cell-table report over one workspace's L1 value log."""
    schedule = _resolve_schedule(gamma)
    fold_view = fold(default_store(ws), gamma=schedule)
    cells = []
    for c in sorted(fold_view.cells.values(),
                    key=lambda c: (c.state_signature, c.action_kind)):
        alpha, beta = cell_posterior(fold_view, c.state_signature,
                                     c.action_kind)
        cells.append({
            "state_signature": c.state_signature,
            "action_kind": c.action_kind,
            "success": round(c.success, 9),
            "failure": round(c.failure, 9),
            "n": c.n,
            "alpha": round(alpha, 6),
            "beta": round(beta, 6),
            "mean": round(alpha / (alpha + beta), 6),
        })
    return {"schema": TABLE_SCHEMA, "workspace": str(ws),
            "gamma": float(schedule.gamma()), "cells": cells}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="rlvr.l1_cells",
        description="L1 value store — rollout-return table (the live "
                    "faces are library calls: the planner for choices)")
    ap.add_argument("--table", metavar="WS",
                    help="the (state, action) value-cell table")
    args = ap.parse_args(argv)
    if args.table:
        print(json.dumps(value_table(args.table), ensure_ascii=False,
                         indent=2))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
