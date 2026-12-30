# -*- coding: utf-8 -*-
"""tests/test_admission_760.py — the sampled policy's output cardinality
(issue 760, component π).

The policy's output is one-or-more actions, never a fixed count and
never unbounded: with a budget, plan() admits candidates greedily in
sampled-ratio order while the budget lasts; without a budget, plan()
keeps today's single-winner shape byte-for-byte. Park is the
always-fits floor; an all-negative decision set falls to it.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import sys
from pathlib import Path


import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)



def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    return ws


def _hinted(claim: str, hint: float, cost: float) -> object:
    """A value-hinted candidate: deterministic ratio = hint / cost —
    no Thompson draw (the hint is graded known value)."""
    return lp.candidate("reuse", claim, cost=cost, value_hint=hint)




















