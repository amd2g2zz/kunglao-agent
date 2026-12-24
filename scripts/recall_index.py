#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""recall_index — the recall compile step (rc7 s0b, issue #1264).

Compiles the retrieval index ONCE at init/upgrade so per-query retrieval
never recomputes it (owner ruling: hybrid recall — embedding + TF-IDF,
then a simple reranker; vectors + vocabulary compiled at init/upgrade):

  * section-level TF-IDF over the references cards: the vocabulary, the
    IDF vector and per-section sparse (binary-tf) rows — the analyzer is
    references_recall._tokenize REUSED verbatim (the CJK tokenizer is
    never replaced). All math is numpy-vectorized (bincount df/norms,
    array IDF, CSR matvec scoring); the only per-token work left is the
    string->index marshaling itself.
  * per-section embedding vectors from a local, CPU-cheap encoder
    (model2vec potion-base-8M — selection rationale lives in
    pyproject.toml next to the dependency). Encoder unavailable (not
    installed / offline cold / any load failure) -> TF-IDF-only index
    with ``model: null`` in the header; retrieval works on either leg.
  * the index lives under the workspace (gitignored runs/), never under
    references/ (which ships read-only in the plugin): one JSON doc at
    runs/.recall-index/index.json whose header carries the schema stamp,
    the newline-normalized references content hash (the
    re_pin_references trigger) and the model name/dim — a hash or model
    mismatch invalidates the index and the next reader rebuilds LOUD.
  * no wall clock, no random: the index is a deterministic function of
    the references content (no built_at stamp — same refs -> byte-
    identical index).

Layout (owner 12-24 OOP ruling): ``TfidfBlock`` (vocabulary + IDF + CSR
rows: compile / project / scores), ``EmbeddingBlock`` (matrix + cosine
scores), ``RecallIndex`` (the workspace artifact lifecycle: build / load
/ ensure). Module-level ``build/load/ensure/file_sections/references_
hash`` are the compat wrappers over a default ``RecallIndex`` — the
callers (kunglao-init, kunglao_upgrade, references_recall.search, the
operator CLI) keep their entry points.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np

from _common import atomic_write_text
from kunglao_log import warn

try:  # the embedding leg is a declared dependency; degrade to tfidf-only
    from model2vec import StaticModel
except ImportError:  # pragma: no cover
    StaticModel = None

INDEX_SCHEMA = "recall-index/1"
INDEX_DIR = Path("runs") / ".recall-index"
INDEX_FILE = "index.json"
ENCODER_MODEL = "minishlab/potion-base-8M"
ENCODER_NAME = "model2vec/potion-base-8M"
#: query-time cap on ws live docs (notes + reports) encoded per search —
#: steady-state per-query latency stays inside the 50 ms budget
MAX_LIVE_DOCS = 64

#: index docs whose names are metadata re-exports (catalog rows duplicating
#: card content), not content: their sections would double-count
_SKIP_NAMES = ("_INDEX.md", "_INDEX.yaml", "_mapping.yaml")

_MODEL_CACHE: dict = {}


def default_refs_dir() -> Path:
    """The skill's references/ dir (read-only in the plugin; the index
    about it lives under the workspace's runs/)."""
    return Path(__file__).resolve().parent.parent / "references"


def encoder():
    """The lazy encoder singleton — a model2vec StaticModel or None when
    the embedding leg is unavailable. ONE canonical warn on the
    degradation; the None is cached so a broken environment never
    re-attempts per query. Module-level so tests and hosts can pin it."""
    if "obj" in _MODEL_CACHE:
        return _MODEL_CACHE["obj"]
    obj = None
    try:
        if StaticModel is None:
            raise ImportError("model2vec not installed")
        obj = StaticModel.from_pretrained(ENCODER_MODEL)
    except (ImportError, OSError, ValueError, TypeError, KeyError,
            AttributeError, RuntimeError) as exc:
        warn("recall_index.encoder",
             f"embedding leg unavailable ({type(exc).__name__}: {exc}) "
             f"— index builds tfidf-only")
    _MODEL_CACHE["obj"] = obj
    return obj


def _model_identity(obj) -> dict | None:
    """The header identity {name, dim} of a loadable encoder (None when
    the encoder is absent or its probe encode fails — the identity then
    reads tfidf-only, which is what the build can actually deliver)."""
    if obj is None:
        return None
    try:
        probe = np.asarray(obj.encode(["probe"]), dtype="float32")
    except (OSError, ValueError, TypeError, KeyError, AttributeError,
            RuntimeError):
        return None
    return {"name": ENCODER_NAME, "dim": int(probe.shape[1])}


class TfidfBlock:
    """The lexical leg: vocabulary + IDF + per-section CSR rows.

    Rows are binary-presence TF x smoothed IDF, L2-normalized at build,
    so a dot against a normalized query IS the cosine. ``compile`` is
    numpy-vectorized after the token marshaling (bincount df, array IDF,
    bincount row norms); ``project`` turns any text into a dense
    L2-normalized vector over the vocabulary (query / live docs);
    ``scores`` is the CSR matvec (bincount — empty rows score 0)."""

    def __init__(self, vocab: list[str], idf: np.ndarray,
                 indptr: np.ndarray, indices: np.ndarray,
                 data: np.ndarray) -> None:
        self.vocab = vocab
        self.vocab_pos = {t: i for i, t in enumerate(vocab)}
        self.idf = idf
        self.indptr = indptr
        self.indices = indices
        self.data = data
        self.n_rows = max(len(indptr) - 1, 0)
        lens = np.diff(indptr)
        self._row_of = (np.repeat(np.arange(self.n_rows, dtype=np.int64),
                                  lens) if len(indices) else
                        np.zeros(0, dtype=np.int64))

    @classmethod
    def compile(cls, texts: list[str]) -> "TfidfBlock":
        """Vectorized compile from the shared analyzer (binary presence
        tf, smoothed IDF, per-row L2). Vocabulary is sorted -> the block
        is a deterministic function of the texts."""
        from references_recall import _tokenize  # lazy: analyzer, no cycle
        toks = [set(_tokenize(t)) for t in texts]
        vocab = sorted({t for ts in toks for t in ts})
        vpos = {t: i for i, t in enumerate(vocab)}
        lens = np.fromiter((len(ts) for ts in toks), dtype=np.int64,
                           count=len(toks))
        cols = np.fromiter((vpos[t] for ts in toks for t in sorted(ts)),
                           dtype=np.int64, count=int(lens.sum()))
        df = np.bincount(cols, minlength=len(vocab)).astype("float64")
        idf = np.log((len(toks) + 1) / (df + 1)) + 1.0
        weights = idf[cols]
        rows = np.repeat(np.arange(len(toks), dtype=np.int64), lens)
        sq = np.bincount(rows, weights=weights * weights,
                         minlength=len(toks))
        norms = np.sqrt(sq)
        norms[norms == 0.0] = 1.0
        data = np.round(weights / norms[rows], 6)
        indptr = np.concatenate(
            (np.zeros(1, dtype=np.int64), np.cumsum(lens)))
        return cls(vocab, idf, indptr, cols, data)

    @classmethod
    def from_doc(cls, doc: dict) -> "TfidfBlock":
        """Rehydrate from the compiled artifact (vocab/idf/tfidf keys)."""
        tf = doc["tfidf"]
        return cls(list(doc["vocab"]), np.asarray(doc["idf"],
                                                  dtype="float64"),
                   np.asarray(tf["indptr"], dtype=np.int64),
                   np.asarray(tf["indices"], dtype=np.int64),
                   np.asarray(tf["data"], dtype="float32"))

    def to_doc(self) -> dict:
        """The artifact's vocab/idf/tfidf payload (6-decimal rounded —
        byte-identical for identical inputs)."""
        return {
            "vocab": list(self.vocab),
            "idf": [round(v, 6) for v in self.idf.tolist()],
            "tfidf": {"indptr": [int(v) for v in self.indptr.tolist()],
                      "indices": [int(v) for v in self.indices.tolist()],
                      "data": [round(v, 6) for v in self.data.tolist()]},
        }

    def project(self, text: str) -> np.ndarray:
        """Dense L2-normalized vector over the compiled vocabulary for
        any text (query or live doc); out-of-vocabulary tokens are
        skipped (the vocab is the analyzer's closed world)."""
        from references_recall import _tokenize  # lazy: analyzer, no cycle
        vec = np.zeros(len(self.vocab), dtype="float32")
        idx = [self.vocab_pos[t] for t in set(_tokenize(text))
               if t in self.vocab_pos]
        if not idx:
            return vec
        pos = np.asarray(idx, dtype=np.int64)
        w = self.idf[pos]
        norm = float(np.sqrt(np.sum(w * w))) or 1.0
        vec[pos] = (w / norm).astype("float32")
        return vec

    def scores(self, q_dense: np.ndarray) -> np.ndarray:
        """Per-row cosine against the compiled CSR rows (bincount matvec;
        rows with no query overlap score 0)."""
        if self.n_rows == 0 or not len(self.indices):
            return np.zeros(self.n_rows, dtype="float32")
        vals = np.asarray(q_dense, dtype="float32")[self.indices] \
            * self.data
        return np.bincount(self._row_of, weights=vals,
                           minlength=self.n_rows).astype("float32")


class EmbeddingBlock:
    """The semantic leg: per-section vectors (L2-normalized at build) +
    the query-side cosine scorer. ``vectors is None`` = tfidf-only."""

    def __init__(self, vectors: np.ndarray | None) -> None:
        self.vectors = vectors

    @classmethod
    def compile(cls, enc, texts: list[str]) -> "EmbeddingBlock":
        """One batched encode pass, L2-normalized; any encode failure
        degrades the whole leg to tfidf-only with ONE canonical warn."""
        if enc is None:
            return cls(None)
        try:
            embs = np.asarray(enc.encode(texts), dtype="float32")
            norms = np.linalg.norm(embs, axis=1, keepdims=True)
            norms[norms == 0.0] = 1.0
            return cls(np.round(embs / norms, 6))
        except (OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError) as exc:
            warn("recall_index.encoder",
                 f"encode failed ({type(exc).__name__}: {exc}) — "
                 f"tfidf-only index")
            return cls(None)

    def to_doc(self) -> list | None:
        """The artifact's vector payload (None = tfidf-only build)."""
        if self.vectors is None:
            return None
        return np.round(self.vectors, 6).tolist()

    def scores(self, q_emb: np.ndarray | None,
               block: np.ndarray | None = None) -> np.ndarray | None:
        """Per-row cosine against ``block`` (defaults to the compiled
        vectors); None when either leg is missing."""
        matrix = self.vectors if block is None else block
        if q_emb is None or matrix is None or not len(matrix):
            return None
        qe = np.asarray(q_emb, dtype="float32")
        qe = qe / (float(np.linalg.norm(qe)) or 1.0)
        ce = np.asarray(matrix, dtype="float32")
        norms = np.linalg.norm(ce, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        return ((ce / norms) @ qe).astype("float32")


class RecallIndex:
    """The compiled-index lifecycle over one workspace: build (compile +
    atomic write), load (stale-check + memoized parse), ensure (either).
    Deterministic: same references -> byte-identical index.json."""

    def __init__(self, ws, refs_dir: Path | None = None) -> None:
        self.ws = Path(ws)
        self.refs_dir = Path(refs_dir) if refs_dir else default_refs_dir()

    # ---- lifecycle --------------------------------------------------

    def build(self, force: bool = False) -> dict | None:
        """Compile the index under ``ws`` and return its header (None
        when the references dir carries no content at all). Idempotent:
        a current index is kept unless ``force``."""
        if not force:
            current = self.load()
            if current is not None:
                return current["header"]
        sections = self._collect_sections()
        if not sections:
            return None
        enrich = self._catalog_enrichment(self.refs_dir)
        texts = [f"{s['heading']}\n{s['text']}\n{enrich.get(s['file'], '')}"
                 for s in sections]
        tfidf = TfidfBlock.compile(texts)
        enc = encoder()
        emb = EmbeddingBlock.compile(enc, texts)
        doc = {
            "header": {"schema": INDEX_SCHEMA,
                       "refs_hash": self.references_hash(self.refs_dir),
                       "model": _model_identity(enc),
                       "sections": len(sections)},
            "sections": [{k: s[k] for k in
                          ("file", "heading", "start", "end")}
                         for s in sections],
            **tfidf.to_doc(),
            "vectors": emb.to_doc(),
        }
        out = self.ws / INDEX_DIR
        try:
            out.mkdir(parents=True, exist_ok=True)
            atomic_write_text(out / INDEX_FILE,
                              json.dumps(doc, ensure_ascii=False))
        except OSError as exc:
            warn("recall_index.build", f"{type(exc).__name__}: {exc}")
            return None
        return doc["header"]

    def load(self) -> dict | None:
        """The compiled index doc, or None when absent/stale/corrupt.
        Stale = schema mismatch, references-hash mismatch, or the
        recorded model differing from the CURRENT encoder identity (an
        encoder upgrade invalidates stale vectors). A loadable-encoder
        index stays valid when the encoder is transiently unavailable —
        the query face then just scores tfidf-only against the stored
        vectors. The parsed doc is memoized per process keyed by the
        file stat — a ~4 MB JSON parse per query would eat the 50 ms
        retrieval budget; the memo is consulted BEFORE the checks so a
        references drift still invalidates."""
        path = self.ws / INDEX_DIR / INDEX_FILE
        if not path.is_file():
            return None
        try:
            st = path.stat()
            memo_key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
            doc = _DOC_CACHE.get(memo_key)
            if doc is None:
                doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warn("recall_index.load",
                 f"{path}: {type(exc).__name__}: {exc} — index stale")
            return None
        header = doc.get("header") if isinstance(doc, dict) else None
        if not isinstance(header, dict) or \
                header.get("schema") != INDEX_SCHEMA:
            warn("recall_index.load",
                 f"{path}: schema stamp mismatch — rebuild")
            return None
        if header.get("refs_hash") != self.references_hash(self.refs_dir):
            warn("recall_index.load",
                 f"{path}: references content-hash mismatch — rebuild")
            return None
        enc = encoder()
        if enc is not None and header.get("model") != _model_identity(enc):
            warn("recall_index.load",
                 f"{path}: model {header.get('model')!r} != current "
                 f"{_model_identity(enc)!r} — rebuild")
            return None
        if memo_key not in _DOC_CACHE:
            _DOC_CACHE.clear()
            _DOC_CACHE[memo_key] = doc
        return doc

    def ensure(self) -> dict | None:
        """load-or-build: the one entry the retrieval face consumes.
        None = retrieval falls back to the lexical scorer (init never
        HARD-fails on the embedding leg; a build write failure degrades,
        never raises)."""
        doc = self.load()
        if doc is not None:
            return doc
        self.build()
        return self.load()

    # ---- content faces ----------------------------------------------

    @staticmethod
    def file_sections(path: Path) -> list[dict]:
        """Sections of one markdown file at the recall_inject granularity:
        heading + body until the next heading. YAML frontmatter is
        stripped so it never pollutes the first section's text. Line
        numbers are 1-based against the raw file (headings anchor)."""
        try:
            lines = path.read_text(encoding="utf-8", errors="replace") \
                .splitlines()
        except OSError as exc:
            warn("recall_index.sections",
                 f"{path}: {type(exc).__name__}: {exc}")
            return []
        while lines and lines[0].strip() == "---":
            end = next((i for i, ln in enumerate(lines[1:], 1)
                        if ln.strip() == "---"), None)
            if end is None:
                break
            lines = lines[end + 1:]
        sections: list[dict] = []
        cur: dict | None = None
        for i, line in enumerate(lines):
            if re.match(r"#{1,6} ", line):
                if cur is not None:
                    cur["end"] = i
                    sections.append(cur)
                cur = {"heading": line.lstrip("#").strip(),
                       "text": "", "start": i + 1, "end": len(lines)}
            elif cur is not None:
                cur["text"] += line + "\n"
        if cur is not None:
            sections.append(cur)
        return sections

    def _collect_sections(self) -> list[dict]:
        """All reference-card sections, catalog order determinism (sorted
        rel paths), index/catalog re-export docs skipped."""
        sections: list[dict] = []
        for p in self._md_files(self.refs_dir):
            for s in self.file_sections(p):
                sections.append({
                    "file": p.relative_to(self.refs_dir).as_posix(),
                    "heading": s["heading"],
                    "text": s["text"],
                    "start": s["start"],
                    "end": s["end"],
                })
        return sections

    @staticmethod
    def _md_files(refs_dir: Path) -> list[Path]:
        """Content cards: every .md under the references dir except the
        index/catalog re-export docs, sorted by rel path (determinism)."""
        if not refs_dir.is_dir():
            return []
        return sorted(p for p in refs_dir.rglob("*.md")
                      if p.name not in _SKIP_NAMES and not p.name
                      .startswith("_index-"))

    _HASH_CACHE: dict[Path, tuple[tuple, str]] = {}

    @staticmethod
    def _tree_sig(refs_dir: Path) -> tuple:
        """Cheap freshness probe for the hash memo: (file count, newest
        mtime_ns) over the tree. A content edit moves one of the two, so
        the memo can never serve a stale hash to the staleness check."""
        files = [p for p in refs_dir.rglob("*") if p.is_file()]
        newest = max((p.stat().st_mtime_ns for p in files), default=0)
        return (len(files), newest)

    def references_hash(self, refs_dir: Path | None = None) -> str:
        """Newline-normalized sha256 over every file under refs_dir (the
        re_pin_references.py trigger: a content drift -> new hash -> the
        stale check rebuilds). Memoized per process keyed by a tree
        (count, mtime) signature — a per-query full rehash would eat the
        50 ms retrieval budget, and the signature keeps the staleness
        check honest (an edit invalidates the memo)."""
        refs_dir = Path(refs_dir) if refs_dir else self.refs_dir
        if not refs_dir.is_dir():
            return hashlib.sha256().hexdigest()
        key = refs_dir.resolve()
        sig = self._tree_sig(refs_dir)
        cached = self._HASH_CACHE.get(key)
        if cached is not None and cached[0] == sig:
            return cached[1]
        rows = []
        for p in sorted(refs_dir.rglob("*")):
            if p.is_file():
                data = p.read_bytes()
                norm = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                rows.append(f"{p.relative_to(refs_dir).as_posix()}:"
                            f"{hashlib.sha256(norm).hexdigest()}")
        value = hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()
        self._HASH_CACHE[key] = (sig, value)
        return value

    @staticmethod
    def _catalog_enrichment(refs_dir: Path) -> dict[str, str]:
        """Card catalog metadata as section-text enrichment (the SAME
        text universe the lexical face's Entry.tokens() searches:
        filename stem, category, domain, purpose, summary, when,
        symptoms — the analyzer never changes, the section just carries
        the card's own catalog words). Empty when the layered index is
        absent (fixture libraries)."""
        try:
            idx = RecallIndex._cached_catalog(refs_dir / "_INDEX.md")
        except (ImportError, OSError, ValueError, TypeError, KeyError,
                AttributeError, RuntimeError, RecursionError) as exc:
            if (refs_dir / "_INDEX.md").is_file():
                warn("recall_index.enrich",
                     f"{type(exc).__name__}: {exc} — sections unenriched")
            return {}
        out: dict[str, str] = {}
        for e in idx.entries:
            out[e.path] = " ".join((Path(e.path).stem, e.category,
                                    e.domain, e.purpose, e.summary,
                                    e.when, " ".join(e.symptoms)))
        return out

    _CATALOG_CACHE: dict[tuple, object] = {}

    @staticmethod
    def _cached_catalog(path: Path):
        """The layered-index parse memoized per process keyed by file
        stat — the parse is the build's single biggest cost (~2.5 s) and
        every rebuild in one process would otherwise pay it again."""
        st = path.stat()
        key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
        if key in RecallIndex._CATALOG_CACHE:
            return RecallIndex._CATALOG_CACHE[key]
        from references_recall import build_index
        idx = build_index(path)
        RecallIndex._CATALOG_CACHE.clear()
        RecallIndex._CATALOG_CACHE[key] = idx
        return idx


_DOC_CACHE: dict[Path, tuple[tuple, dict]] = {}


# ---- module-level compat wrappers (the s0b public face) ----------------

def build(ws, refs_dir: Path | None = None,
          force: bool = False) -> dict | None:
    """Compile the index under ``ws`` (kunglao-init / kunglao_upgrade /
    the operator CLI entry point)."""
    return RecallIndex(ws, refs_dir).build(force)


def load(ws, refs_dir: Path | None = None) -> dict | None:
    """Load-or-None (kunglao_upgrade status probe entry point)."""
    return RecallIndex(ws, refs_dir).load()


def ensure(ws, refs_dir: Path | None = None) -> dict | None:
    """Load-or-build (references_recall.search entry point)."""
    return RecallIndex(ws, refs_dir).ensure()


def file_sections(path: Path) -> list[dict]:
    """Sections of one markdown file (references_recall live-docs face)."""
    return RecallIndex.file_sections(path)


_BLOCK_CACHE: dict[int, tuple[dict, "TfidfBlock"]] = {}


_EMB_CACHE: dict[int, tuple[dict, np.ndarray | None]] = {}


def emb_for(doc: dict) -> np.ndarray | None:
    """The embedding matrix for a loaded doc, memoized per process
    keyed by the doc object identity (same contract as block_for): the
    nested-list -> ndarray conversion is ~40 ms on the real library —
    paying it per query would eat the 50 ms budget."""
    pair = _EMB_CACHE.get(id(doc))
    if pair is not None and pair[0] is doc:
        return pair[1]
    vectors = doc.get("vectors")
    matrix = None if not vectors else \
        np.asarray(vectors, dtype="float32")
    _EMB_CACHE.clear()
    _EMB_CACHE[id(doc)] = (doc, matrix)
    return matrix


def block_for(doc: dict) -> "TfidfBlock":
    """The parsed TfidfBlock for a loaded doc, memoized per process keyed
    by the doc object identity (the doc lives in _DOC_CACHE, so its id is
    stable while valid; the identity check makes an id reuse after a
    cache clear impossible to mis-serve). Rebuilding the block per query
    would convert three ~200k-element arrays every search."""
    pair = _BLOCK_CACHE.get(id(doc))
    if pair is not None and pair[0] is doc:
        return pair[1]
    block = TfidfBlock.from_doc(doc)
    _BLOCK_CACHE.clear()
    _BLOCK_CACHE[id(doc)] = (doc, block)
    return block


def references_hash(refs_dir: Path) -> str:
    """Newline-normalized references content hash (utility callers)."""
    return RecallIndex(Path(".")).references_hash(refs_dir)


if __name__ == "__main__":
    # The operator/compile face: `recall_index.py <ws> [--force]` builds or
    # refreshes the workspace index (the same face init/upgrade/search ride)
    # so an rc6->rc7 workspace can compile without a full init/upgrade run.
    from _boot import reconfigure_stdout

    reconfigure_stdout()
    args = [a for a in sys.argv[1:] if a != "--force"]
    force = "--force" in sys.argv
    if len(args) < 1 or "--help" in sys.argv or "-h" in sys.argv:
        print("Usage: recall_index.py <workspace> [--force]")
        print("  Build/refresh the compiled recall index under "
              "<workspace>/runs/.recall-index/ (rc7 #1264). rc: 0 = built "
              "or already current; 2 = usage; 3 = no reference content "
              "(nothing to index).")
        raise SystemExit(2)
    header = build(Path(args[0]), force=force)
    if header is None:
        warn("recall_index.cli", "no reference content to index")
        raise SystemExit(3)
    leg = header["model"]["name"] if header.get("model") else "tfidf-only"
    print(f"recall index built ({leg}, {header['sections']} sections)")
    raise SystemExit(0)
