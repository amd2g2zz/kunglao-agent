"""Terminal traces have an operator consumer; ledger remains authoritative -
at the terminal layer and the end-to-end LINK layer alike."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import _rl_e2e as H
from test_production_terminal_1005 import terminal_workspace
from rlvr import episode_pool, production_terminal as terminal


def test_terminal_spans_have_correlated_start_end_and_real_reader(tmp_path):
    """FROZEN (trajectory freeze): the settlement span pair closes on the
    refusal -- start/failed under one trace, mission_terminal start/retry,
    and the operator reader reports the retried checkpoint with no
    episode."""
    ws = terminal_workspace(tmp_path)
    with pytest.raises(terminal.MissionSettleFrozen):
        terminal.settle_stop(ws)
    proc = subprocess.run([sys.executable, "-m", "rlvr.production_terminal", str(ws)],
                          text=True, capture_output=True, timeout=60,
                          env=dict(os.environ, PYTHONPATH=str(
                              Path(__file__).resolve().parents[1] / "scripts")))
    assert proc.returncode == 0, proc.stderr
    read = json.loads(proc.stdout)
    assert read["checkpoint"]["status"] == "retry"
    assert read["episodes"] == 0
    assert len({r["trace_id"] for r in read["spans"]}) == 1
    for operation, closing in (("settlement", "failed"),
                               ("mission_terminal", "retry")):
        rows = [r for r in read["spans"] if r["gen_ai.operation.name"] == operation]
        assert [r["event"] for r in rows] == ["start", closing]
        assert rows[0]["span_id"] == rows[1]["span_id"]
        assert all(r["role"] == "orchestrator" and r["usage"] == "unknown" for r in rows)
    settlement = next(r for r in read["spans"]
                      if r["gen_ai.operation.name"] == "settlement")
    mission = next(r for r in read["spans"]
                  if r["gen_ai.operation.name"] == "mission_terminal")
    assert settlement["parent_span_id"] == mission["span_id"]


def test_ledger_failure_cannot_be_certified_by_an_existing_span(tmp_path, monkeypatch):
    ws = terminal_workspace(tmp_path)
    (ws / "runs" / "face-spans.jsonl").write_text(json.dumps({"event": "completed"}) + "\n")
    monkeypatch.setattr(terminal, "_require_mission_settlement",
                        lambda _: (_ for _ in ()).throw(OSError("injected")))
    with pytest.raises(OSError):
        terminal.settle_stop(ws)
    assert terminal.inspect(ws)["checkpoint"]["status"] == "retry"
    assert episode_pool.list_episodes(ws) == []


def test_span_alone_cannot_close_the_link(tmp_path, monkeypatch):
    """The same invariant at the LINK layer: one real round through the
    harness chain, then the production Stop - a pre-existing completed
    span never certifies the link's closure when the settlement line
    itself fails. The link's closed-loop assertions (``status ==
    completed``) must not pass on span-only evidence: the checkpoint
    stays ``retry`` and no episode lands."""
    monkeypatch.setenv("KUNGLAO_POSTERIOR_STORE",
                       str(tmp_path / "posterior-store"))
    sc = H.Scenario(11)
    plan = sc.plan(rounds=7)
    ws = H.build_workspace(tmp_path, seed=11, n_claims=1)
    H.run_rounds(ws, sc, plan[:1])
    H.terminalize_mission(ws)
    episodes_settled = len(episode_pool.list_episodes(ws))
    (ws / "runs" / "face-spans.jsonl").write_text(
        json.dumps({"schema": "face-span/1", "event": "completed"}) + "\n")
    monkeypatch.setattr(terminal, "_require_mission_settlement",
                        lambda _: (_ for _ in ()).throw(OSError("injected")))
    with pytest.raises(OSError):
        H.settle_mission(ws)
    checkpoint = ws / "runs" / "production-terminal.json"
    assert json.loads(checkpoint.read_text())["status"] == "retry"
    assert len(episode_pool.list_episodes(ws)) == episodes_settled, (
        "the frozen mission stop writes no further episode")


def test_span_write_failure_preserves_real_settlement(tmp_path):
    """FROZEN (trajectory freeze): with the span sink unwritable the
    settlement refusal still fires, cleanly, every time -- no episode is
    ever written behind the frozen face."""
    ws = terminal_workspace(tmp_path)
    (ws / "runs" / "face-spans.jsonl").mkdir()
    with pytest.raises(terminal.MissionSettleFrozen):
        terminal.settle_stop(ws)
    assert len(episode_pool.list_episodes(ws)) == 0
    with pytest.raises(terminal.MissionSettleFrozen):
        terminal.settle_stop(ws)
    assert len(episode_pool.list_episodes(ws)) == 0
