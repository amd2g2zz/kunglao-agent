# -*- coding: utf-8 -*-
"""tests/test_actions_760.py — distill joins the fixed action
vocabulary (issue 760, component A).

The MDP contract: the action set is FIXED and total — the vocabulary
admits every action and the boundary validates it like any other.
The learning mechanism is proven at the planner level: outcomes
recorded under a belief state re-price that state's distill cell and
the sampled policy follows — in both directions, with real
state-conditioning (a miskeyed observation cannot lift the wrong
cell).

The live per-claim candidate set is deliberately UNCHANGED: with no
production executor recording distill-kind returns, a cold distill
candidate in the advisory path would be permanent rank noise, not
exploration. It joins the live sets when the executor card lands.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from rlvr import belief  # noqa: E402


def _ws(tmp_path: Path, declared=None) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    doc = {"claims": [{"id": "C-900", "status": "OPEN"}]}
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump(doc), encoding="utf-8")
    if declared:
        meta = {"id": "F-900", "status": "PROVEN", "claim_id": "C-900",
                "unknown": list(declared)}
        (ws / "facts" / "F-900.md").write_text(
            f"---\n{yaml.safe_dump(meta)}---\n\nsynthetic\n",
            encoding="utf-8")
    return ws


def _seed_belief(ws: Path, claim: str, declared) -> None:
    """A settled belief row without the full settle ceremony."""
    belief.record_belief(ws, claim=claim, step_ref="s1",
                         evidence=[{"id": "F-900", "status": "PROVEN",
                                    "unknown": list(declared or [])}])














