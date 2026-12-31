# -*- coding: utf-8 -*-
"""tests/test_scenario_obstacle_key_1302.py — the scenario learning
key's obstacle READ path: the producer file feeds the `ob=` dimension.

The environment's obstacle producer (``rlvr.obstacles``) writes one
row per attributed failure; ``rlvr.state.scenario_signature`` consumes
the registry's kind digest. The pins:

  - a recorded obstacle moves the signature (the kinds ride the `ob=`
    dimension);
  - the absent-registry workspace degrades to the stable no-obstacle
    signature (same bytes on a repeat call);
  - an invalid row is never a raise into the state face (the digest
    skips it — the tolerant read face);
  - a retracted row leaves the signature (the repair sweep's own
    semantics — the signature tracks LIVE obstacles only).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"),):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rlvr import obstacles, state  # noqa: E402


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "ws"
    (root / "runs").mkdir(parents=True)
    return root


def _record_one(ws: Path, kind: str) -> None:
    evidence = ws / "runs" / f"probe-{kind}.txt"
    evidence.write_text(
        "probe: which frida-server -> rc=1 (no server)\n",
        encoding="utf-8")
    out = obstacles.record(
        ws, kind=kind, cause=f"probe-face {kind}",
        evidence_path=str(evidence.relative_to(ws)),
        method_family="static_recovery", ts="2026-01-01T00:00:00Z")
    assert out.get("appended") is True, out


def test_recorded_obstacle_moves_the_scenario_signature(ws):
    base = state.scenario_signature(ws)
    _record_one(ws, "tool_limit")
    with_obstacle = state.scenario_signature(ws)
    assert with_obstacle != base
    snap = state.scenario_snapshot(ws)
    assert snap["obstacles"]["kinds"] == ("tool_limit",)
    assert "ob=tool_limit" in state.scenario_str(snap)


def test_absent_registry_is_a_stable_degraded_signature(ws):
    assert state.scenario_signature(ws) == state.scenario_signature(ws)
    snap = state.scenario_snapshot(ws)
    assert snap["obstacles"]["kinds"] == ()
    assert "ob=-" in state.scenario_str(snap)


def test_invalid_row_never_raises_into_the_state_face(ws):
    base = state.scenario_signature(ws)
    evidence = ws / "runs" / "probe-x.txt"
    evidence.write_text("probe: uname -> rc=0\n", encoding="utf-8")
    out = obstacles.record(
        ws, kind="not-a-kind", cause="bad vocabulary",
        evidence_path=str(evidence.relative_to(ws)),
        method_family="static_recovery", ts="2026-01-01T00:00:00Z")
    assert out.get("appended") is False
    assert state.scenario_signature(ws) == base


def test_retracted_row_leaves_the_signature(ws):
    _record_one(ws, "missing_env_entry")
    base = state.scenario_signature(ws)
    rows = obstacles.read(ws)
    obstacles.retract(ws, str(rows[0]["id"]), reason="env restored")
    after = state.scenario_signature(ws)
    assert after != base
    assert state.scenario_signature(ws) == after