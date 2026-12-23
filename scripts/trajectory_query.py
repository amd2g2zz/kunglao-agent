#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trajectory_query.py — the on-demand chain query CLI (rc7 s0a Task 0.2b).

The observability model's CONTENT leg (owner 12-24 裁决: 可观测 ≠ 全暴露):
the dispatch envelope carries the bounded per-chain INDEX
(``dispatch_context._trajectory_index``); any chain's full product set is
pulled HERE, on demand. Over-observation pays: every invocation emits the
``trajectory_query`` action so the A1 cost face sees the call.

Faces:
    trajectory_query <ws> <chain_id>            the path set + ledger
                                                fields (one JSON doc)
    trajectory_query <ws> <chain_id> --full     + facts body heads and
                                                the redteam DIFF head
                                                (bounded, the agent Reads
                                                the files for the rest)
    trajectory_query <ws> <chain_id> --compare B
                                                both chains' reward blocks
                                                side by side

Exit codes mirror evidence_dag.py: 0 ok, 2 = no such workspace / no such
chain (nothing queried, nothing owed). S2 will move the backend onto the
execution graph; until the graph exists this reads the ledgers directly
(the same glob projection ``_trajectory_index`` performs — one source).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml  # module-level: the except tuple references yaml.YAMLError

from kunglao_log import emit, warn  # canonical warn: ONE implementation

MAX_FULL_FACTS = 12
MAX_FULL_CHARS = 200

_FM_RE = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def _fact_refs(text: str) -> set[str]:
    """The claim refs a fact file names (claim_id / claim_ids / claims)."""
    m = _FM_RE.match(text)
    if not m:
        return set()
    try:
        fm = yaml.safe_load(m.group(1))
    except (ValueError, yaml.YAMLError, RecursionError, AttributeError):
        return set()
    if not isinstance(fm, dict):
        return set()
    refs: set[str] = set()
    single = fm.get("claim_id")
    if isinstance(single, str) and single.strip():
        refs.add(single.strip())
    for key in ("claim_ids", "claims"):
        val = fm.get(key)
        if isinstance(val, list):
            refs.update(str(v).strip() for v in val if str(v).strip())
    return refs


def chain_row(ws: Path, chain_id: str) -> dict | None:
    """One chain's index row (the shared JOIN projection), None when the
    chain does not exist."""
    from dispatch_context import _trajectory_index  # noqa: PLC0415 — sibling
    block = _trajectory_index(Path(ws))
    for row in block.get("rows") or []:
        if str(row.get("chain_id") or "") == chain_id:
            return row
    return None


def _full_block(ws: Path, row: dict) -> dict:
    """Bounded content heads for --full: facts body first paragraph and
    the redteam DIFF head. Paths, not conclusions, stay the contract —
    this is convenience reading, the agent Reads files for the rest."""
    claim = str(row.get("claim") or "")
    facts: list[dict] = []
    facts_dir = Path(ws) / "facts"
    if claim and facts_dir.is_dir():
        try:
            paths = sorted(facts_dir.glob("*.md"))
        except OSError:
            paths = []
        for p in paths:
            if p.name.startswith("_"):
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if claim not in _fact_refs(text):
                continue
            body = text.split("\n---\n", 1)[-1]
            para = next((ln.strip() for ln in body.splitlines()
                         if ln.strip() and not ln.startswith("#")), "")
            facts.append({"file": p.name,
                          "head": para[:MAX_FULL_CHARS]})
            if len(facts) >= MAX_FULL_FACTS:
                break
    redteam_ref = (row.get("files") or {}).get("redteam")
    diff_head = None
    if redteam_ref:
        p = Path(ws) / redteam_ref
        try:
            diff_head = p.read_text(encoding="utf-8",
                                    errors="replace")[:800]
        except OSError:
            diff_head = None
    return {"facts": facts, "redteam_diff_head": diff_head}


def _reward_face(ws: Path, row: dict | None) -> dict | None:
    """The A1 reward block face for --compare (null when the chain has no
    settled reward row)."""
    if not row:
        return None
    from dispatch_context import chain_reward_blocks  # noqa: PLC0415 — sibling
    blocks = chain_reward_blocks(Path(ws))
    block = blocks.get(str(row.get("claim") or "")) or {}
    return {"completion": block.get("completion"),
            "milestone_progress": block.get("milestone_progress"),
            "cost_term": block.get("cost_term"),
            "r": block.get("r")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="trajectory_query.py",
        description="query one rollout chain's product paths + ledger "
                    "fields (rc7 s0a)")
    ap.add_argument("workspace")
    ap.add_argument("chain_id")
    ap.add_argument("--full", action="store_true",
                    help="append bounded facts heads + redteam DIFF head")
    ap.add_argument("--compare", metavar="CHAIN_B",
                    help="side-by-side reward blocks for chain and CHAIN_B")
    args = ap.parse_args(argv)
    ws = Path(args.workspace)
    if not ws.is_dir():
        print(f"no such workspace: {ws}", file=sys.stderr)
        return 2
    row = chain_row(ws, args.chain_id)
    if row is None:
        print(f"no such chain: {args.chain_id}", file=sys.stderr)
        return 2
    doc: dict = dict(row)
    if args.full:
        doc["full"] = _full_block(ws, row)
    if args.compare:
        other = chain_row(ws, args.compare)
        if other is None:
            print(f"no such chain: {args.compare}", file=sys.stderr)
            return 2
        doc["compare"] = {args.chain_id: _reward_face(ws, row),
                          args.compare: _reward_face(ws, other)}
    try:
        emit(ws, actor="trajectory_query", action="trajectory_query",
             claim=str(row.get("claim") or "") or None,
             detail=json.dumps({"chain_id": args.chain_id,
                                "full": bool(args.full),
                                "compare": args.compare},
                               ensure_ascii=False, sort_keys=True))
    except (ImportError, OSError, ValueError, TypeError, KeyError,
            AttributeError, RuntimeError) as exc:  # telemetry never gates
        warn("trajectory_query.emit", f"{type(exc).__name__}: {exc}")
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
