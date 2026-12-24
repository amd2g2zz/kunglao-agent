# -*- coding: utf-8 -*-
"""tests/test_recall_index.py — the recall compile step (rc7 s0b, #1264).

Covers Task 0.4② of .claude/PRPs/plans/rc7-self-learning-closure.plan.md:
  - section-level split (the recall_inject granularity: heading + body)
  - build writes runs/.recall-index/ with a schema stamp + references
    content hash + model name/dim in the header
  - references hash mismatch -> stale -> rebuild (loud)
  - model mismatch -> stale -> rebuild
  - encoder unavailable -> embedding: null header, tfidf-only build
  - the upgrade carry-tail item is WARN-only (never raises, never blocks)
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys_loaders = __import__("sys")
    sys_loaders.path.insert(0, str(REPO_ROOT / "scripts"))
    spec.loader.exec_module(mod)
    return mod


_recall_index = _load("_recall_index_for_test",
                      REPO_ROOT / "scripts" / "recall_index.py")


def _refs(tmp_path: Path) -> Path:
    """A three-file fixture reference library (with _INDEX files, which
    the section walker skips)."""
    refs = tmp_path / "refs"
    (refs / "re-library").mkdir(parents=True)
    (refs / "re-library" / "mach-o.md").write_text(
        "# Mach-O format\n\nmach-o load commands and segments\n"
        "## ObjC runtime\n\nobjc class dumps and method swizzle\n",
        encoding="utf-8")
    (refs / "re-library" / "license.md").write_text(
        "# License checks\n\nlicense rejection and static verification\n",
        encoding="utf-8")
    (refs / "re-library" / "frida-templates.md").write_text(
        "# Frida templates\n\nfrida injection templates\n",
        encoding="utf-8")
    (refs / "_INDEX.md").write_text("# catalog\n", encoding="utf-8")
    (refs / "_INDEX.yaml").write_text("schema: x\n", encoding="utf-8")
    return refs


class TestSections:
    def test_sections_split_by_headings(self, tmp_path: Path) -> None:
        secs = _recall_index.file_sections(_refs(tmp_path)
                                           / "re-library" / "mach-o.md")
        heads = [s["heading"] for s in secs]
        assert heads == ["Mach-O format", "ObjC runtime"]
        assert secs[0]["text"].lstrip().startswith("mach-o load commands")
        assert secs[1]["text"].lstrip().startswith("objc class dumps")

    def test_frontmatter_stripped_from_first_section(self, tmp_path) -> None:
        p = tmp_path / "doc.md"
        p.write_text("---\ntitle: x\n---\n\n# Heading\n\nbody text\n",
                     encoding="utf-8")
        secs = _recall_index.file_sections(p)
        assert len(secs) == 1
        assert "title:" not in secs[0]["text"]
        assert secs[0]["text"].lstrip().startswith("body text")


class TestBuildLoad:
    def test_build_writes_header_and_sections(self, tmp_path: Path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        header = _recall_index.build(ws, refs_dir=_refs(tmp_path))
        path = ws / "runs" / ".recall-index" / "index.json"
        assert path.is_file()
        assert header["schema"] == "recall-index/1"
        assert header["refs_hash"], "content hash over references/ present"
        assert header["sections"] >= 3
        assert header["model"] is None or (
            header["model"]["name"] and header["model"]["dim"] > 0)

    def test_build_is_deterministic(self, tmp_path: Path) -> None:
        refs = _refs(tmp_path)
        ws = tmp_path / "ws"
        ws.mkdir()
        h1 = _recall_index.build(ws, refs_dir=refs)
        h2 = _recall_index.build(ws, refs_dir=refs, force=True)
        assert h1["refs_hash"] == h2["refs_hash"]
        body1 = (ws / "runs" / ".recall-index" / "index.json").read_text(
            encoding="utf-8")
        ws2 = tmp_path / "ws2"
        ws2.mkdir()
        _recall_index.build(ws2, refs_dir=refs, force=True)
        body2 = (ws2 / "runs" / ".recall-index" / "index.json").read_text(
            encoding="utf-8")
        assert body1 == body2, "same references -> byte-identical index"

    def test_hash_mismatch_is_stale_and_rebuilds(self, tmp_path: Path) -> None:
        refs = _refs(tmp_path)
        ws = tmp_path / "ws"
        ws.mkdir()
        _recall_index.build(ws, refs_dir=refs)
        assert _recall_index.load(ws, refs_dir=refs) is not None
        # drift one reference file -> hash mismatch -> stale (loud)
        p = refs / "re-library" / "license.md"
        p.write_text("# License checks\n\nchanged body\n", encoding="utf-8")
        assert _recall_index.load(ws, refs_dir=refs) is None, \
            "hash mismatch must invalidate the index"
        doc = _recall_index.ensure(ws, refs_dir=refs)
        assert doc is not None, "ensure rebuilds a stale index"
        again = _recall_index.load(ws, refs_dir=refs)
        assert again is not None and \
            again["header"]["refs_hash"] == doc["header"]["refs_hash"]

    def test_model_mismatch_is_stale(self, tmp_path: Path) -> None:
        refs = _refs(tmp_path)
        ws = tmp_path / "ws"
        ws.mkdir()
        _recall_index.build(ws, refs_dir=refs)
        path = ws / "runs" / ".recall-index" / "index.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc["header"]["model"] = {"name": "other/model", "dim": 2}
        path.write_text(json.dumps(doc), encoding="utf-8")
        assert _recall_index.load(ws, refs_dir=refs) is None

    def test_encoder_unavailable_embedding_null(self, tmp_path,
                                                monkeypatch) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        monkeypatch.setattr(_recall_index, "encoder", lambda: None)
        header = _recall_index.build(ws, refs_dir=_refs(tmp_path))
        assert header["model"] is None, "encoder gone -> embedding: null"
        doc = json.loads((ws / "runs" / ".recall-index" / "index.json")
                         .read_text(encoding="utf-8"))
        assert doc["header"]["model"] is None
        assert doc["vectors"] is None, "tfidf-only build stores no vectors"

    def test_missing_refs_dir_build_fails_clean(self, tmp_path) -> None:
        ws = tmp_path / "ws"
        ws.mkdir()
        header = _recall_index.build(ws, refs_dir=tmp_path / "absent")
        assert header is None, "no references at all -> build reports None"


class TestUpgradeItem:
    def test_upgrade_item_reports_and_never_writes(self, tmp_path) -> None:
        """_item_recall_index rides the carry tail as a WARN-only STATUS
        REPORT: it never writes inside the transaction (a runs/ write
        would trip the iron rule on any later rollback — the build is
        upgrade()'s post-success guarded face), never raises, and the
        printed plan shows the item on dry runs."""
        spec = importlib.util.spec_from_file_location(
            "kunglao_upgrade_for_test",
            REPO_ROOT / "scripts" / "kunglao_upgrade.py")
        up = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(up)
        ws = tmp_path / "ws"
        ws.mkdir()
        detail = up._item_recall_index(ws, True)
        assert isinstance(detail, str) and detail
        detail = up._item_recall_index(ws, False)
        assert isinstance(detail, str) and detail
        assert not (ws / "runs" / ".recall-index").exists(), \
            "the plan face must not write the index (iron-rule surface)"

    def test_carry_tail_appends_recall_index_last(self, tmp_path) -> None:
        """The tail's existing pins hold (retired_agents_sweep stays
        first); the recall-index item joins the END (existing tail-order
        pins never move)."""
        spec = importlib.util.spec_from_file_location(
            "kunglao_upgrade_for_test2",
            REPO_ROOT / "scripts" / "kunglao_upgrade.py")
        up = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(up)
        ws = tmp_path / "ws"
        ws.mkdir()
        tail = up._carry_tail(ws, dry=True)
        assert tail[0] == "retired_agents_sweep(dry)", tail
        assert any("recall_index" in item for item in tail), tail
