# -*- coding: utf-8 -*-
"""tests/test_recall_ledger.py — the recall-ledger bookkeeping face (rc7 s0a).

Covers Task 0.3 of .claude/PRPs/plans/rc7-self-learning-closure.plan.md:
  - append -> read round trip over runs/recall-ledger.jsonl
  - rank(ws, card_ids) = (useful - misleading) / max(1, total) per card
  - empty ledger -> rank 0.0 (never a raise)
  - useful=3 / misleading=1 -> 0.5
  - hook-path rows carry operator_class/step_idx null and hybrid_rank /
    rerank_rank null (the s0b fields are in the schema from day one)
  - a row without a valid verdict is refused loud (one warn, not appended)
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ledger = _load("_recall_ledger_for_test",
                REPO_ROOT / "scripts" / "rlvr" / "recall_ledger.py")


def _row(card="references/x.md", verdict="useful", did="claim:C-001",
         **kw) -> dict:
    out = {"card": card, "verdict": verdict, "dispatch_id": did}
    out.update(kw)
    return out


class TestAppendRead:
    def test_append_read_round_trip(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        receipt = _ledger.append(ws, _row())
        assert receipt["appended"] is True
        rows = _ledger.read(ws)
        assert len(rows) == 1
        assert rows[0]["card"] == "references/x.md"
        assert rows[0]["verdict"] == "useful"
        assert rows[0]["dispatch_id"] == "claim:C-001"
        # hook-path nulls: no step info on this path, s0b fields present
        assert rows[0]["operator_class"] is None
        assert rows[0]["step_idx"] is None
        assert rows[0]["hybrid_rank"] is None
        assert rows[0]["rerank_rank"] is None

    def test_append_refuses_bad_verdict(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        receipt = _ledger.append(ws, _row(verdict="maybe"))
        assert receipt["appended"] is False
        assert receipt["reason"]
        assert _ledger.read(ws) == []

    def test_append_refuses_empty_card(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        receipt = _ledger.append(ws, _row(card=""))
        assert receipt["appended"] is False

    def test_append_refuses_missing_dispatch_id(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        receipt = _ledger.append(ws, {"card": "a.md", "verdict": "useful"})
        assert receipt["appended"] is False

    def test_operator_class_rides_when_given(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _ledger.append(ws, _row(operator_class="decompile", step_idx=2,
                                situation="f1|p-|b0"))
        row = _ledger.read(ws)[0]
        assert row["operator_class"] == "decompile"
        assert row["step_idx"] == 2
        assert row["situation"] == "f1|p-|b0"


class TestRank:
    def test_rank_empty_ledger_zero(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        scores = _ledger.rank(ws, ["references/x.md"])
        assert scores == {"references/x.md": 0.0}

    def test_rank_three_useful_one_misleading(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        for _ in range(3):
            _ledger.append(ws, _row())
        _ledger.append(ws, _row(verdict="misleading"))
        scores = _ledger.rank(ws, ["references/x.md"])
        assert scores["references/x.md"] == 0.5

    def test_rank_counts_only_the_named_card(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _ledger.append(ws, _row(card="a.md", verdict="useful"))
        _ledger.append(ws, _row(card="b.md", verdict="misleading"))
        scores = _ledger.rank(ws, ["a.md"])
        assert scores == {"a.md": 1.0}

    def test_rank_with_operator_class_filters_rows(
            self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _ledger.append(ws, _row(operator_class="decompile"))
        _ledger.append(ws, _row(verdict="misleading"))
        scores = _ledger.rank(ws, ["references/x.md"],
                              operator_class="decompile")
        assert scores["references/x.md"] == 1.0

    def test_rank_tolerates_dirty_ledger_lines(
            self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _ledger.append(ws, _row())
        path = ws / "runs" / "recall-ledger.jsonl"
        path.write_text(path.read_text(encoding="utf-8")
                        + "not-json-at-all\n", encoding="utf-8")
        rows = _ledger.read(ws)
        assert len(rows) == 1
