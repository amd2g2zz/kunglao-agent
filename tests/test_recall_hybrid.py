# -*- coding: utf-8 -*-
"""tests/test_recall_hybrid.py — the hybrid retrieval face (rc7 s0b, #1264).

Covers Task 0.4③ of .claude/PRPs/plans/rc7-self-learning-closure.plan.md:
  - no index -> search builds it; build impossible -> lexical fallback
  - embedding: null header -> tfidf-only hybrid still works
  - the embedding leg actually moves the ranking (alpha blend, scored on
    the decomposable scorer with hand-built vectors)
  - the reranker consumes recall_ledger.rank (the production wiring that
    retires the s0a wiring-allowlist entry for rank)
  - same query + same index -> same order (the #1264 determinism pin)
  - live workspace knowledge enters the candidate pool (notes/*.md
    frontmatter fields + runs/*-report.md — Task 0.4②)
  - the 12-24 docker-run acceptance pin: the 5-term query
    "mach-o objc license rejection static" must NOT return Frida
    templates / Android hardened-dispatch / malware-sandbox workflow in
    its top-8 (holds on BOTH legs: encoder available or tfidf-only)
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import recall_index  # noqa: E402
import references_recall as rr  # noqa: E402


class _FakeEncoder:
    """Deterministic 2-dim stand-in: sha256 byte parity over the text maps
    every text to one of two orthogonal unit vectors (cosine 0.0 or 1.0,
    stable across processes — builtin hash() is salted and is NOT used)."""

    name = "fake/parity-2"
    dim = 2

    def encode(self, texts):
        out = []
        for t in texts:
            bit = hashlib.sha256(t.encode("utf-8")).digest()[0] % 2
            v = np.zeros(2, dtype="float32")
            v[bit] = 1.0
            out.append(v)
        return np.stack(out)


def _refs(tmp_path: Path) -> Path:
    refs = tmp_path / "refs"
    (refs / "re-library").mkdir(parents=True)
    (refs / "re-library" / "mach-o.md").write_text(
        "# Mach-O format\n\nmach-o load commands segments\n"
        "## ObjC runtime\n\nobjc class dumps runtime\n",
        encoding="utf-8")
    (refs / "re-library" / "license.md").write_text(
        "# License checks\n\nlicense rejection static verification\n",
        encoding="utf-8")
    (refs / "re-library" / "frida-templates.md").write_text(
        "# Frida templates\n\nfrida injection templates hooking\n",
        encoding="utf-8")
    (refs / "_INDEX.md").write_text("# catalog\n", encoding="utf-8")
    (refs / "_INDEX.yaml").write_text("schema: x\n", encoding="utf-8")
    return refs


def _wire_refs(monkeypatch, refs: Path) -> None:
    monkeypatch.setattr(recall_index, "default_refs_dir", lambda: refs)


def _rows(ws: Path) -> list[dict]:
    out = []
    for p in sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl")):
        out.extend(json.loads(line)
                   for line in p.read_text(encoding="utf-8").splitlines()
                   if line.strip())
    return out


class TestBuildAndFallback:
    def test_no_index_search_builds_it(self, tmp_path, monkeypatch) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", _FakeEncoder)
        assert not (ws / "runs" / ".recall-index").exists()
        result = rr.search(ws, "mach-o")
        assert (ws / "runs" / ".recall-index" / "index.json").is_file()
        assert result.kind == "scored" and result.scored
        assert result.scored[0].entry.path == "re-library/mach-o.md"

    def test_build_impossible_still_answers(
            self, tmp_path, monkeypatch) -> None:
        """references unavailable -> the face degrades to the lexical
        recall (never a raise, never an empty shell)."""
        ws = tmp_path / "ws"
        ws.mkdir()
        gone = tmp_path / "gone-refs"
        gone.mkdir()
        _wire_refs(monkeypatch, gone)
        result = rr.search(ws, "mach-o")
        assert result.kind in ("none", "scored", "scene")

    def test_tfidf_only_when_encoder_null(self, tmp_path, monkeypatch) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", lambda: None)
        result = rr.search(ws, "objc runtime class dumps")
        doc = json.loads((ws / "runs" / ".recall-index" / "index.json")
                         .read_text(encoding="utf-8"))
        assert doc["header"]["model"] is None, "encoder gone -> embedding null"
        assert result.scored
        assert result.scored[0].entry.path == "re-library/mach-o.md"

    def test_tfidf_only_when_model_download_fails(
            self, tmp_path, monkeypatch) -> None:
        """A raise INSIDE the encoder (cold machine, offline first build)
        degrades to tfidf-only with embedding: null — never out of the face."""

        class _Boom:
            name = "boom/1"
            dim = 3

            def encode(self, texts):
                raise OSError("offline: model download failed")

        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", _Boom)
        result = rr.search(ws, "mach-o")
        doc = json.loads((ws / "runs" / ".recall-index" / "index.json")
                         .read_text(encoding="utf-8"))
        assert doc["header"]["model"] is None
        assert result.scored and result.scored[0].entry.path \
            == "re-library/mach-o.md"


class TestHybridMath:
    def test_embedding_leg_moves_ranking(self) -> None:
        """A zero-TF-IDF-overlap candidate overtakes a lexical match when
        the embedding leg fully agrees with the query and the lexical leg
        only partially does (alpha=0.5 blend)."""
        q_tfidf = {"mach": 1.0, "o": 0.5}
        q_emb = np.array([0.0, 1.0], dtype="float32")
        lexical_partial = {"mach": 1.0, "o": 0.0}        # tfidf cos = 0.6
        emb_only = {"unrelated": 1.0}                    # tfidf cos = 0.0
        cand_tfidf = [lexical_partial, emb_only]
        cand_embs = np.array([[1.0, 0.0], [0.0, 1.0]],
                             dtype="float32")            # cos: 0.0, 1.0
        scores = rr.HybridSearch.hybrid_scores(q_tfidf, q_emb, cand_tfidf,
                                               cand_embs, rr.HYBRID_ALPHA)
        assert scores[1] > scores[0], \
            "the embedding-agreeing candidate must outrank pure lexical"

    def test_lexical_leg_moves_ranking(self) -> None:
        """Symmetric face: an embedding-orthogonal candidate with full
        TF-IDF overlap outranks an embedding-only candidate when alpha=0.5
        gives both legs equal weight."""
        q_tfidf = {"mach": 1.0}
        q_emb = np.array([1.0, 0.0], dtype="float32")
        lexical_match = {"mach": 1.0}
        emb_partial = {"noise": 1.0}
        scores = rr.HybridSearch.hybrid_scores(q_tfidf, q_emb,
                                               [lexical_match, emb_partial],
                                               np.array([[0.0, 1.0], [1.0, 1.0]],
                                                        dtype="float32"),
                                               rr.HYBRID_ALPHA)
        assert scores[0] > scores[1]


class TestRerank:
    def test_ledger_useful_boosts_and_misleading_drops(
            self, tmp_path, monkeypatch) -> None:
        """recall_ledger.rank is the rerank feature (s0a's rank face gets
        its production caller here — the wiring-allowlist entry dies)."""
        from rlvr import recall_ledger
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", lambda: None)
        card = "re-library/license.md"
        base = {se.entry.path: se.score
                for se in rr.search(ws, "license static").scored}
        recall_ledger.append(ws, {"card": card, "verdict": "useful",
                                  "dispatch_id": "d1"})
        recall_ledger.append(ws, {"card": card, "verdict": "useful",
                                  "dispatch_id": "d2"})
        boosted = {se.entry.path: se.score
                   for se in rr.search(ws, "license static").scored}
        assert boosted[card] > base[card]
        for did in ("d3", "d4", "d5"):
            recall_ledger.append(ws, {"card": card, "verdict": "misleading",
                                      "dispatch_id": did})
        dropped = {se.entry.path: se.score
                   for se in rr.search(ws, "license static").scored}
        assert dropped[card] < base[card]

    def test_same_query_same_order_pin(self, tmp_path, monkeypatch) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", _FakeEncoder)
        r1 = [se.entry.path for se in rr.search(ws, "mach-o license").scored]
        r2 = [se.entry.path for se in rr.search(ws, "mach-o license").scored]
        assert r1 == r2, "same query + same index -> same order (#1264 pin)"


class TestLiveDocs:
    def test_notes_enter_candidates(self, tmp_path, monkeypatch) -> None:
        """ws/notes/*.md (frontmatter structural fields only) and
        runs/*-report.md join the candidate pool (Task 0.4②)."""
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", lambda: None)
        (ws / "notes").mkdir()
        (ws / "notes" / "C-007.md").write_text(
            "---\nclaim: C-007\nstatus: PROVEN\nstatement: mach-o section "
            "recovery ran through the dyld shared cache first\n---\n\n"
            "# body ignored (frontmatter only)\n", encoding="utf-8")
        (ws / "runs").mkdir()
        (ws / "runs" / "eng-report.md").write_text(
            "# dyld cache findings\n\nthe dyld shared cache holds the "
            "objc data\n", encoding="utf-8")
        paths = [se.entry.path for se in rr.search(ws, "dyld cache").scored]
        assert "notes/C-007.md" in paths, paths
        assert "runs/eng-report.md" in paths, paths


class TestEmit:
    def test_search_emits_recall_hybrid(self, tmp_path, monkeypatch) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        _wire_refs(monkeypatch, _refs(tmp_path))
        monkeypatch.setattr(recall_index, "encoder", lambda: None)
        rr.search(ws, "mach-o")
        hits = [r for r in _rows(ws) if r.get("action") == "recall_hybrid"]
        assert hits, "every search emits one recall_hybrid row"
        row = hits[0]
        assert row["actor"] == "orchestrator"
        detail = json.loads(row["detail"])
        assert detail["alpha"] == rr.HYBRID_ALPHA
        assert detail["n_candidates"] >= 3
        assert detail["top_k"] and "card" in detail["top_k"][0]


class TestAcceptancePin:
    """The 12-24 docker-run query, pinned against the REAL references
    library (issue #1264 acceptance). Runs on whichever leg the
    environment provides — the pin holds on tfidf-only AND hybrid."""

    QUERY = "mach-o objc license rejection static"
    BANNED = (
        "re-library/tools/dynamic/tools-dynamic.md",       # Frida templates
        "re-library/android/case-hardened-dispatch-recovery.md",
        "re-library/malware/workflow/malware-dynamic-analysis.md",
        "re-library/malware/workflow/malware-analysis-workflow.md",
    )

    @pytest.fixture(scope="class")
    def real_ws(self, tmp_path_factory):  # noqa: N805 — pytest fixture method
        ws = tmp_path_factory.mktemp("real-ws")
        rr.search(ws, TestAcceptancePin.QUERY)   # build once for the class
        return ws

    def test_top8_excludes_irrelevant_cards(self, real_ws) -> None:
        result = rr.search(real_ws, self.QUERY)
        assert result.kind == "scored" and len(result.scored) >= 1
        top8 = [se.entry.path for se in result.scored][:8]
        for banned in self.BANNED:
            assert banned not in top8, \
                f"12-24 irrelevant card {banned} must stay out of the top-8"

    def test_top8_stays_deterministic(self, real_ws) -> None:
        a = [se.entry.path for se in rr.search(real_ws, self.QUERY).scored]
        b = [se.entry.path for se in rr.search(real_ws, self.QUERY).scored]
        assert a == b
