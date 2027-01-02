# -*- coding: utf-8 -*-
"""#595 STUCK_WORKERS_PRESENT gate on the read-only convergence predicate.

A worker-status file backdated past STUCK_MINUTES (20) blocks CONVERGED:
the decision face reports the firing gate and names the stuck worker; a
fresh worker does not fire the gate.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import convergence_check as cc  # noqa: E402


def _ws(base: Path) -> Path:
    ws = base / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _reg(ws: Path, claims: list[dict]) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": claims}, sort_keys=False, allow_unicode=True),
        encoding="utf-8")


def _ts(ws: Path) -> None:
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n  - id: q1\n    q: what is it\n    need: model_selection\n",
        encoding="utf-8")


def _stuck_worker(ws: Path, name: str, age_min: int) -> Path:
    """Write a worker-status file whose mtime is backdated by age_min minutes."""
    p = ws / "runs" / f"worker-status-{name}.md"
    p.write_text(
        f"claim C-{name} | step x | status: in-progress\n", encoding="utf-8")
    old = time.time() - age_min * 60
    os.utime(p, (old, old))
    return p


def test_stuck_worker_blocks_convergence(tmp_path: Path) -> None:
    """A drained claim face with a backdated in-progress worker does not
    converge: STUCK_WORKERS_PRESENT fires and the worker is named."""
    ws = _ws(tmp_path)
    _reg(ws, [{"id": "C-1", "status": "PROVEN"}])
    _ts(ws)
    _stuck_worker(ws, "w1", age_min=25)
    d = cc.decision_face(ws)
    assert d["decision"] == "DISPATCH", d["decision"]
    assert "STUCK_WORKERS_PRESENT" in d["gates"], d["gates"]
    assert [w["worker"] for w in d["stuck_workers"]] == ["worker-status-w1"]
    assert "worker-status-w1" in d["action"]
    assert cc.converged(ws) is False


def test_fresh_worker_does_not_fire_the_gate(tmp_path: Path) -> None:
    """Control: a fresh in-progress worker does not fire the stuck gate."""
    ws = _ws(tmp_path)
    _reg(ws, [{"id": "C-1", "status": "PROVEN"}])
    _ts(ws)
    p = ws / "runs" / "worker-status-w1.md"
    p.write_text("claim C-1 | step x | status: in-progress\n", encoding="utf-8")
    d = cc.decision_face(ws)
    assert "STUCK_WORKERS_PRESENT" not in d["gates"], d["gates"]
    assert d["stuck_workers"] == []


def test_active_worker_gate_is_reported_at_close(tmp_path: Path) -> None:
    """#98 DRAIN leg: a live worker on a drained claim surface reports the
    ACTIVE_WORKERS_PRESENT gate (work in flight, never deliver)."""
    ws = _ws(tmp_path)
    _reg(ws, [{"id": "C-1", "status": "PROVEN"}])
    _ts(ws)
    (ws / "runs" / "worker-status-w1.md").write_text(
        "claim C-1 | step x | status: in-progress\n", encoding="utf-8")
    d = cc.decision_face(ws)
    assert d["active_workers"] == 1
    assert "ACTIVE_WORKERS_PRESENT" in d["gates"], d["gates"]
    assert cc.converged(ws) is False
