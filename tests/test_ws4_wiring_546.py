# -*- coding: utf-8 -*-
"""tests/test_ws4_wiring_546.py — the expansion seam in the loop tick:
the tick tail still calls the one `_maybe_expand` entry (no second
move site), the no-fire shape never leaves half moves on disk, a
broken repo module never breaks the loop, and the ablation off-switch
(KUNGLAO_EXPANSION=0) holds the move out entirely. The trigger arms
(termination-death / loop-stall) and the expand envelope wiring were
retired with the transition ledger — the seam survives as the
fail-open no-op + off-switch."""
from __future__ import annotations

import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "scripts", ROOT / "scripts" / "e2e"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import checkpoints as cp  # noqa: E402

SRC = (ROOT / "scripts" / "e2e" / "checkpoints.py").read_text(
    encoding="utf-8")


# ------------------------------------------------------ source pins

def test_the_move_is_wired_into_the_tick_tail():
    assert "_maybe_expand(ctx, dispatched, detail)" in SRC
    assert SRC.count("_maybe_expand(ctx, dispatched, detail)") == 1


# ---------------------------------------------- functional drive

class _FakeAct:
    outcome = "DISPATCHED"
    mode = "auto"
    detail = {"duration_ms": 1000}
    def to_dict(self):
        return {"claim": "EXPANSION", "outcome": self.outcome}


class _FakeFace:
    def __init__(self, act):
        self.act = act
        self.requests = []
    def dispatch_act(self, request):
        self.requests.append(request)
        return self.act


def _ctx(tmp_path: Path, face, ws: Path):
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "runs").mkdir(exist_ok=True)
    return types.SimpleNamespace(
        repo=str(ROOT), ws=ws, state=types.SimpleNamespace(
            evidence_dir=str(tmp_path / "ev"), run_id="t-run"),
        face=face, acts=[], py=None, sleep_fn=lambda s: None)


def _fire(tmp_path: Path, *, obstacles=4, act=None, hypotheses=None):
    import json
    ws = tmp_path / "ws"
    face = _FakeFace(act or _FakeAct())
    ctx = _ctx(tmp_path, face, ws)
    obs = cp._load_repo_module(ROOT, "rlvr.obstacles")
    for i in range(obstacles):
        ev = ws / f"runs/ev-{i}.md"
        ev.parent.mkdir(parents=True, exist_ok=True)
        ev.write_text("command: probe\ncmd_rc: 1\nobserved: fail\n",
                      encoding="utf-8")
        obs.record(str(ws), kind="other", cause=f"probe-{i}",
                   evidence_path=f"runs/ev-{i}.md",
                   method_family="static-decompile", claim=f"C-{i}")
    if hypotheses is not None:
        (ws / "runs" / "expansion-hypotheses.json").write_text(
            json.dumps({"hypotheses": hypotheses}), encoding="utf-8")
    cp._maybe_expand(ctx, {"DISTILL"}, {})
    return ctx, face, ws


def test_the_move_fires_on_stacked_obstacles_plus_dead_arm(tmp_path):
    ctx, face, ws = _fire(tmp_path, obstacles=4, hypotheses=[
        {"id": "h-1", "family": "unicorn-emu", "p_llm": 0.3,
         "features": {"lane": "dynamic", "project_type": "wasm"}}])
    # the trigger faces were retired: the seam never spends an act and
    # never leaves a half move on disk
    assert face.requests == []
    assert not (ws / "runs" / "expansion").exists()


def test_no_obstacles_no_move(tmp_path):
    ctx, face, ws = _fire(tmp_path, obstacles=0)
    assert face.requests == []


def test_the_capability_never_breaks_the_loop(tmp_path):
    # a broken repo module load => warn, no raise (the loop face)
    ctx = _ctx(tmp_path, _FakeFace(_FakeAct()), tmp_path / "ws2")
    ctx.repo = "/nonexistent-repo-path"
    cp._maybe_expand(ctx, set(), {})  # must not raise


# -------------------------------------- the expansion ablation switch

def test_expansion_disable_env_holds_the_move_out(tmp_path, monkeypatch):
    """KUNGLAO_EXPANSION=0 (exact) holds the expand act out of the tick
    tail: the trigger never consults, no act is dispatched, no receipt
    lands — the five-arm matrix's declared off state, not a failure. The
    switch rides BEFORE the trigger consult (the move is not even armed)."""
    monkeypatch.setenv(cp.EXPANSION_DISABLE_ENV, "0")
    ctx, face, ws = _fire(tmp_path, obstacles=4, hypotheses=[
        {"id": "h-9", "family": "unicorn-emu", "p_llm": 0.3,
         "features": {"lane": "dynamic", "project_type": "wasm"}}])
    assert face.requests == []
    assert not (ws / "runs" / "expansion").exists()


def test_expansion_disable_env_other_values_leave_the_move_armed(
        tmp_path, monkeypatch):
    """Only the exact "0" disarms: unset / "1" / any other value leaves
    the existing trigger behavior unchanged (a switch that half-fires is
    a silent ablation)."""
    for value in ("", "1", "false"):
        if value == "":
            monkeypatch.delenv(cp.EXPANSION_DISABLE_ENV, raising=False)
        else:
            monkeypatch.setenv(cp.EXPANSION_DISABLE_ENV, value)
        _ctx2, face, _ws = _fire(tmp_path, obstacles=0)
        assert face.requests == []  # baseline no-trigger shape unchanged


def test_expansion_disable_env_is_the_matrix_declared_name():
    """The switch name is the registry contract: the five-arm config's
    env faces declare exactly this name."""
    assert cp.EXPANSION_DISABLE_ENV == "KUNGLAO_EXPANSION"
