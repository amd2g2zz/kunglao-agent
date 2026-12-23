# -*- coding: utf-8 -*-
"""tests/test_trajectory_query.py — the on-demand chain query CLI (rc7 s0a).

Covers Task 0.2b of .claude/PRPs/plans/rc7-self-learning-closure.plan.md:
  - no chain -> exit 2
  - no such workspace -> exit 2
  - a chain present -> the path set + ledger fields JSON (the index row face)
  - --full -> facts body heads + redteam DIFF head, bounded
  - --compare A B -> both chains' reward blocks side by side
  - every invocation emits the `trajectory_query` action (EMIT_ACTIONS face)
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_tq = _load("_trajectory_query_for_test",
            REPO_ROOT / "scripts" / "trajectory_query.py")


def _chain_ws(tmp_path: Path) -> Path:
    """A workspace with one relay record (chain rl-1) and one A1 reward row
    for its dispatch. The relay record is the Task 0.2 chain-node source."""
    ws = tmp_path / "ws"
    (ws / "runs" / "rollouts").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "runs" / "rollouts" / "rl-1.json").write_text(json.dumps({
        "schema": "rollout-relay/1", "rollout_id": "rl-1",
        "ts": "2026-12-24T00:00:00Z", "claim": "C-001",
        "family": "static-analysis", "decision_id": "dec-1",
        "handoffs": [], "settled": False, "settled_ts": None,
    }), encoding="utf-8")
    (ws / "runs" / "experience.jsonl").write_text(
        json.dumps({
            "schema": "q-cell-obs/1",
            "ts": "2026-12-24T00:01:00Z", "claim": "C-001",
            "dispatch_id": "d-1", "source": "a1",
            "reward_block": {"completion": 0.0, "milestone_progress": 0.3,
                             "cost_term": 1.5, "r": -0.2},
        }) + "\n", encoding="utf-8")
    return ws


class TestCli:
    def test_no_workspace_exit_2(self, tmp_path: Path,
                                 capsys: pytest.CaptureFixture) -> None:
        rc = _tq.main([str(tmp_path / "nowhere"), "rl-1"])
        assert rc == 2

    def test_unknown_chain_exit_2(self, tmp_path: Path) -> None:
        ws = _chain_ws(tmp_path)
        assert _tq.main([str(ws), "rl-404"]) == 2

    def test_known_chain_path_set(self, tmp_path: Path,
                                  capsys: pytest.CaptureFixture) -> None:
        ws = _chain_ws(tmp_path)
        assert _tq.main([str(ws), "rl-1"]) == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["chain_id"] == "rl-1"
        assert doc["claim"] == "C-001"
        assert doc["family"] == "static-analysis"
        # ledger fields — the A1 reward row joined by dispatch/claim
        assert doc["completion"] == 0.0
        assert doc["milestone_progress"] == 0.3
        assert doc["r_sign"] == "-"
        # the path set — the relay record is the chain's own record
        assert doc["files"]["report"] == "runs/rollouts/rl-1.json"
        assert doc["files"]["facts_dir"] == "facts"

    def test_open_chain_null_ledger_fields(self, tmp_path: Path,
                                           capsys: pytest.CaptureFixture
                                           ) -> None:
        ws = _chain_ws(tmp_path)
        (ws / "runs" / "experience.jsonl").unlink()
        assert _tq.main([str(ws), "rl-1"]) == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["completion"] is None
        assert doc["r_sign"] is None
        assert doc["disposition"] == "open"

    def test_full_carries_facts_head(self, tmp_path: Path,
                                     capsys: pytest.CaptureFixture) -> None:
        ws = _chain_ws(tmp_path)
        (ws / "facts" / "F001.md").write_text(
            "---\nid: F001\nclaim_id: C-001\nverified: true\n---\n"
            "# F001\n\nThe key is at offset 0x40.\n", encoding="utf-8")
        assert _tq.main([str(ws), "rl-1", "--full"]) == 0
        doc = json.loads(capsys.readouterr().out)
        heads = doc.get("full", {}).get("facts") or []
        assert len(heads) == 1
        assert "offset 0x40" in heads[0]["head"]

    def test_compare_two_reward_blocks(self, tmp_path: Path,
                                       capsys: pytest.CaptureFixture
                                       ) -> None:
        ws = _chain_ws(tmp_path)
        (ws / "runs" / "rollouts" / "rl-2.json").write_text(json.dumps({
            "schema": "rollout-relay/1", "rollout_id": "rl-2",
            "ts": "2026-12-24T00:02:00Z", "claim": "C-002",
            "family": "dynamic", "decision_id": None,
            "handoffs": [], "settled": False, "settled_ts": None,
        }), encoding="utf-8")
        (ws / "runs" / "experience.jsonl").write_text(
            json.dumps({
                "schema": "q-cell-obs/1",
                "ts": "2026-12-24T00:01:00Z", "claim": "C-001",
                "dispatch_id": "d-1", "source": "a1",
                "reward_block": {"completion": 0.0, "milestone_progress": 0.3,
                                 "cost_term": 1.5, "r": -0.2},
            }) + "\n"
            + json.dumps({
                "schema": "q-cell-obs/1",
                "ts": "2026-12-24T00:03:00Z", "claim": "C-002",
                "dispatch_id": "d-2", "source": "a1",
                "reward_block": {"completion": 1.0, "milestone_progress": 1.0,
                                 "cost_term": 0.5, "r": 0.8},
            }) + "\n", encoding="utf-8")
        assert _tq.main([str(ws), "rl-1", "--compare", "rl-2"]) == 0
        doc = json.loads(capsys.readouterr().out)
        cmp_block = doc["compare"]
        assert cmp_block["rl-1"]["r"] == -0.2
        assert cmp_block["rl-2"]["r"] == 0.8


class TestEmit:
    def test_query_emits_trajectory_query_action(
            self, tmp_path: Path, monkeypatch) -> None:
        ws = _chain_ws(tmp_path)
        events: list[dict] = []

        real_log = _load("_kunglao_log_for_tq",
                         REPO_ROOT / "scripts" / "kunglao_log.py")

        def spy(ws_arg, *a, **kw):
            events.append(kw.get("action") or (a[1] if len(a) > 1 else None))
            return real_log.emit(ws_arg, *a, **kw)

        monkeypatch.setattr(_tq, "emit", spy)
        assert _tq.main([str(ws), "rl-1"]) == 0
        assert "trajectory_query" in events

    def test_emit_action_registered_in_taxonomy(self) -> None:
        tax = _load("_event_taxonomy_for_tq",
                    REPO_ROOT / "scripts" / "event_taxonomy.py")
        actions = list(tax.EMIT_ACTIONS)
        assert "trajectory_query" in actions
        assert actions == sorted(actions)
