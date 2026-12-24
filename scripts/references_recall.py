#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""references_recall — scored progressive-disclosure recall over the layered references index (#275).

#261 renamed the flat references/INDEX.md into a layered index:
  references/_INDEX.md          top-level domain index (domain table +
                                scenario->domain table + full catalog rows)
  references/_index-<domain>.md per-domain file-level indexes
  references/_INDEX.yaml        machine-readable manifest (file sha256s) +
                                symptom->file map

This module rebuilds the #229 recall contract on top of the layered index:

  * structured parse — the domain table, scenario->domain table, per-domain
    index files, full catalog rows and the symptom map are all parsed from
    their structural forms (markdown tables / YAML). No grep over reference
    file bodies.
  * scored retrieval — query tokens (ASCII words + CJK unigrams/bigrams, CJK
    and English weighted equally) score each entry: filename > category/domain
    > symptom tag > purpose/summary > when-to-read. Results return top-K
    sorted by score, each with its score and the matched fields.
  * query semantics — scenario label -> Scene(primary, supplementary) rebuilt
    from the scenario->domain expression: a domain name expands to its file
    list; an explicit file short-name is primary; the remaining files of the
    owning domain(s) become supplementary.

CLI surface is unchanged for downstream callers (SKILL.md / hooks / workers):
  python references_recall.py <query>            # scene / scored recall
  python references_recall.py --list-categories  # category -> file counts
  python references_recall.py --scene-map        # scenario -> primary/supplementary
  python references_recall.py --help

Exit codes: 0 = matches found; 1 = no match (closest categories listed);
2 = usage error or _INDEX.md unreadable.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np  # rc7 s0b: the hybrid scorer (both legs are np math)

from _common import atomic_write_text
from _hooks_path import load_module_by_path  # #863 Family B: loader delegation (#671 authority)

try:  # PyYAML is a repo dependency; degrade gracefully when absent.
    import yaml as _yaml
except ImportError:  # pragma: no cover
    _yaml = None

from kunglao_log import emit, warn  # canonical warn: ONE implementation

SECTION_DOMAIN = "## Domain table"
SECTION_INDEXFILES = "## Per-domain index files"
SECTION_TOP = "## Top-level references"
SECTION_RELIB = "## re-library"

# Cells used to skip table header rows (CJK + English catalog headers).
_HEADER_CELLS = {"文件", "场景", "file", "files", "domain", "scenario", "purpose"}

USAGE = (
    "Usage: references_recall.py <query>\n"
    "       references_recall.py --queries <query> [<query> ...] [--ws <ws>]\n"
    "       references_recall.py --list-categories\n"
    "       references_recall.py --scene-map\n"
    "       references_recall.py --joint <workspace> [--joint-limit N]\n"
    "       references_recall.py --record-feedback <ws> term=verdict[,term=verdict...]\n"
    "       references_recall.py --harvest-feedback <ws>\n"
    "       references_recall.py --feedback-stats <ws>\n"
    "Scored recall over the layered references index (references/_INDEX.md +\n"
    "per-domain _index-<domain>.md): scenario label -> primary/supplementary\n"
    "files; otherwise top-K entries ranked by relevance score. Output rows\n"
    "carry path + purpose + when-to-read + score (never file contents).\n"
    "#761 J4: verdict feedback statistics (runs/.recall-stats.json, demotion\n"
    "SUGGESTIONS only) and the joint claim+facts-index query construction for\n"
    "the #759 THINK seat."
)

# ---- scoring weights (filename > category/domain > symptom > purpose > when) ----
W_NAME = 3.0
W_NAME_EXACT = 5.0
W_CAT_DOMAIN = 2.0
W_SYMPTOM = 1.5
W_PURPOSE = 1.0
W_WHEN = 0.5

# #814 打分去污染：purpose/when 单字段碰撞（泛文档单词蹭分）阻尼乘子；
# name/category/domain/symptom 任一强字段命中则不受阻尼。
W_SINGLE_FIELD = 0.3
# #814 demotion 闭环：.recall-stats.json streak≥3 的词按此乘子压分
#（demotion_map(ws) 生成；乘子连乘，命中即衰减）。
DEMOTION_W = 0.25
# #814 注入门槛：阻尼/demotion 乘子后低于此分的条目不进 top-K
MIN_SCORE = 0.1

# ---- rc7 s0b (#1264): the hybrid retrieval face ----
# score = α·emb_cos + (1−α)·tfidf_cos（α=0.5 模块常量，A/B 可调；score
# scale 实测可齐——两腿都已 L2 归一，若 A/B 发现 scale 不齐再改 RRF）
HYBRID_ALPHA = 0.5
RERANK_N = 30            # hybrid 进 rerank 的候选文件数
RERANK_K = 8             # rerank 最终 top-K
RERANK_LEX_W = 0.5       # 字段分特征（log1p 缩放；filename>category>symptom
                         # 优先级经 _score_entry 保留为 rerank 特征，非预过滤）
RERANK_LEDGER_W = 0.5    # recall_ledger.rank 命中率特征（s0a rank 的生产消费者）
RERANK_PIN_W = 0.25      # _INDEX.yaml symptom_map 质量 pin 特征
RERANK_HEADING_W = 1.0   # heading 精确命中 boost
MIN_HYBRID_SCORE = 0.05  # 低于此分视为无匹配（12-24 的 0.05 弱蹭分类噪声）


@dataclass(frozen=True)
class Entry:
    """One file row of the full catalog (top-level + re-library tables)."""

    path: str            # repo-relative, e.g. "guardrails.md" | "re-library/tools-crypto.md"
    category: str
    purpose: str
    when: str
    domain: str = ""                     # domain(s) this file belongs to (comma-joined)
    summary: str = ""                    # CJK one-line summary from _index-<domain>.md
    symptoms: tuple[str, ...] = ()       # symptom/F-row tags from _INDEX.yaml

    def tokens(self) -> set[str]:
        """All searchable tokens: filename, category, domain, summary/purpose, when, symptoms."""
        text = " ".join((
            Path(self.path).stem, self.category, self.domain,
            self.purpose, self.summary, self.when, " ".join(self.symptoms),
        ))
        return set(_tokenize(text))


@dataclass(frozen=True)
class Scene:
    """One row of the scenario->domain map: scenario-label | domain (expression)."""

    label: str
    primary: tuple[str, ...]             # resolved file paths
    supplementary: tuple[str, ...]
    domain_expr: str = ""


@dataclass(frozen=True)
class ScoredEntry:
    entry: Entry
    score: float
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecallResult:
    query: str
    kind: str                            # "scene" | "scored" | "none"
    scenes: tuple[Scene, ...] = ()
    scored: tuple[ScoredEntry, ...] = ()

    @property
    def files(self) -> tuple[str, ...]:
        """All matched file paths in deterministic order, deduped."""
        if self.kind == "scene":
            seen: set[str] = set()
            out: list[str] = []
            for s in self.scenes:
                for p in (*s.primary, *s.supplementary):
                    if p not in seen:
                        seen.add(p)
                        out.append(p)
            return tuple(out)
        return tuple(se.entry.path for se in self.scored)

    @property
    def entries(self) -> tuple[Entry, ...]:
        """Scored entries (kept for callers that consume Entry rows)."""
        return tuple(se.entry for se in self.scored)


@dataclass(frozen=True)
class DomainInfo:
    name: str
    files: tuple[str, ...]               # short names, e.g. ("tools", "tools-dynamic")
    purpose: str


@dataclass
class Index:
    """Fully parsed layered index."""

    index_path: Path
    entries: tuple[Entry, ...] = ()
    scenes: tuple[Scene, ...] = ()
    domains: dict[str, DomainInfo] = field(default_factory=dict)
    symptom_map: dict[str, str] = field(default_factory=dict)


def default_index_path() -> Path:
    """_INDEX.md lives next to the skill root (this script is under scripts/)."""
    return Path(__file__).resolve().parent.parent / "references" / "_INDEX.md"


# ---------- low-level table parsing ----------

def _split_table_row(line: str) -> list[str] | None:
    """Split a markdown table row; return None for non-rows and separators."""
    s = line.strip()
    if not s.startswith("|") or not s.endswith("|"):
        return None
    cells = [c.strip() for c in s.strip("|").split("|")]
    if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
        return None  # separator row
    return cells


def _is_header(cells: list[str]) -> bool:
    """True when a row looks like a header (first cell is a header label)."""
    first = cells[0].strip("`").strip().lower()
    return first in _HEADER_CELLS


# ---------- tokenization / normalization ----------

_CJK = r"一-鿿"


def _norm(text: str) -> str:
    """Case-fold and strip separators so 'dynamic analysis' == 'dynamic-analysis'
    and posix/Windows paths compare equal."""
    return re.sub(r"[\s\-_/\\]+", "", text).lower()


def _tokenize(text: str) -> tuple[str, ...]:
    """Extract search tokens: ASCII words (+ hyphen parts) and CJK unigrams,
    bigrams and whole runs. CJK and English end up on equal footing."""
    text = text.lower()
    toks: list[str] = []
    for m in re.finditer(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", text):
        toks.append(m.group(0))
        for part in re.split(r"[^a-z0-9]+", m.group(0)):
            if part:
                toks.append(part)
    for run in re.findall(f"[{_CJK}]+", text):
        n = len(run)
        toks.append(run)
        for i in range(n):
            toks.append(run[i])
            if i + 1 < n:
                toks.append(run[i:i + 2])
    seen: set[str] = set()
    out: list[str] = []
    for t in toks:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return tuple(out)


# ---------- per-domain index files ----------

def _parse_domain_index(path: Path) -> dict[str, tuple[str, str]]:
    """Parse one _index-<domain>.md into {rel_path: (summary, when)}.

    Rows are markdown links: | [name.md](re-library/name.md) | summary | when-to-read |.
    """
    out: dict[str, tuple[str, str]] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        cells = _split_table_row(line)
        if not cells or len(cells) < 3 or _is_header(cells):
            continue
        m = re.match(r"\[[^\]]+\]\s*\(([^)]+)\)", cells[0].strip())
        if not m:
            continue
        href = m.group(1).strip()
        summary = cells[1].strip()
        when = cells[2].strip() if len(cells) > 2 else ""
        if href and (href != "-"):
            out[href] = (summary, when)
    return out


# ---------- path resolution ----------

_MAPPING_CACHE: dict[Path, dict] = {}


def _mapping_short_faces(refs_dir: Path) -> dict:
    """Card short name -> references-relative face from the mapping (the
    destination once the move lands, the source before it). Cached per
    process; empty when the mapping is absent (legacy layouts)."""
    key = refs_dir.resolve()
    if key in _MAPPING_CACHE:
        return _MAPPING_CACHE[key]
    faces: dict = {}
    map_path = refs_dir / "re-library" / "_mapping.yaml"
    if map_path.is_file() and _yaml is not None:
        try:
            doc = _yaml.safe_load(map_path.read_text(encoding="utf-8")) or {}
            repo = refs_dir.parent  # mapping rows are repo-relative
            rows = list(doc.get("cards") or [])
            rows.extend(doc.get("population_b") or [])
            for row in rows:
                for key in ("to", "from"):
                    rel = str(row.get(key, ""))
                    if rel and (repo / rel).is_file():
                        face = (rel[len("references/"):]
                                if rel.startswith("references/") else rel)
                        stem = Path(rel).stem
                        if stem not in faces:
                            faces[stem] = face
                        break
        except (OSError, TypeError, AttributeError, _yaml.YAMLError,
                RecursionError) as exc:
            warn("recall-mapping", f"{type(exc).__name__}: {exc}")
            faces = {}
    _MAPPING_CACHE[key] = faces
    return faces


def _short_to_path(short: str, refs_dir: Path) -> str:
    """Map a short file name ("tools-crypto") to a references-relative
    path. Mapped cards resolve through the mapping face; everything else
    keeps the legacy top-level probes."""
    short = short.strip()
    if short.endswith(".md"):
        short = short[:-3]
    face = _mapping_short_faces(refs_dir).get(short)
    if face:
        return face
    for rel in (f"re-library/{short}.md", f"{short}.md"):
        if (refs_dir / rel).is_file():
            return rel
    return f"re-library/{short}.md"  # best-effort (kept for report-only tokens)


def _domain_of(short: str, domains: dict[str, DomainInfo]) -> str | None:
    """Return the domain that owns a file short name, or None."""
    for dom, info in domains.items():
        if short in info.files:
            return dom
    return None


# ---------- scenario expression resolution ----------

def _split_paren(part: str) -> tuple[str, list[str]]:
    """Split "methodology (a, b)" into ("methodology", ["a", "b"])."""
    m = re.match(r"^([^()]+?)\s*\(([^()]*)\)$", part.strip())
    if m:
        parens = [x.strip() for x in m.group(2).split(",") if x.strip()]
        return m.group(1).strip(), parens
    return part.strip(), []


def _dedupe(paths: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for p in paths:
        if p and p not in seen:
            seen.add(p)
            out.append(p)
    return tuple(out)


def _resolve_scene_expr(expr: str, domains: dict[str, DomainInfo],
                        refs_dir: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Rebuild primary/supplementary semantics from a scenario->domain expression.

    - a domain name expands to all its files  -> primary
    - an explicit file short name is primary; the remaining files of the
      owning domain(s) become supplementary
    - "domain (a, b)" selects a+b as primary and the rest of the domain as
      supplementary
    """
    primary: list[str] = []
    supplementary: list[str] = []
    for part in expr.split("+"):
        part = part.strip()
        if not part:
            continue
        base, parens = _split_paren(part)
        if base in domains:
            dom_paths = [_short_to_path(f, refs_dir) for f in domains[base].files]
            if parens:
                paren_paths = [_short_to_path(p, refs_dir) for p in parens]
                primary.extend(p for p in paren_paths if p in dom_paths)
                supplementary.extend(p for p in dom_paths if p not in paren_paths)
            else:
                primary.extend(dom_paths)
        else:
            p = _short_to_path(base, refs_dir)
            primary.append(p)
            owner = _domain_of(base, domains)
            if owner:
                for f in domains[owner].files:
                    other = _short_to_path(f, refs_dir)
                    if other != p:
                        supplementary.append(other)
    return _dedupe(primary), _dedupe(supplementary)


# ---------- _INDEX.yaml ----------

def _load_symptom_map(index_path: Path) -> dict[str, str]:
    """Parse references/_INDEX.yaml symptom_map (symptom/F-row -> file path)."""
    if _yaml is None:
        return {}
    yaml_path = index_path.with_name("_INDEX.yaml")
    if not yaml_path.is_file():
        return {}
    try:
        data = _yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        sm = data.get("symptom_map", {}) or {}
        return {str(k): str(v) for k, v in sm.items()}
    except (OSError, _yaml.YAMLError, RecursionError, AttributeError) as exc:
        warn("recall-symptom-map", f"{type(exc).__name__}: {exc}")
        return {}


# ---------- J4 recall feedback statistics (#761) ----------

STATS_FILE = ".recall-stats.json"
DEMOTION_STREAK = 3          # consecutive misleading -> demotion SUGGESTION
FEEDBACK_VERDICTS = ("yes", "no", "misleading")


def _feedback_parser():
    """The single parse point lives in hooks/lib_kunglao.py (#444 AC-1).

    NOTE: the hooks lib ``hooks/lib_kunglao.py`` (drift block's single home)
    shares the module NAME, and a caller may have already imported that one
    into sys.modules. Import by explicit FILE path so the hooks-side grammar
    owner is loaded regardless of sys.path order or module-cache pollution.

    #863 Family B: the by-path prologue collapsed into the canonical loader
    (hooks/_path_hygiene.load_module_by_path, via scripts/_hooks_path); the
    drifted sys.path.insert(0, hooks) is gone — hooks/lib_kunglao
    self-bootstraps _path_hygiene by path, so that membership was dead
    weight (and a #671 reorder hazard)."""
    mod = sys.modules.get("lib_kunglao")
    if mod is not None and hasattr(mod, "parse_recall_feedback"):
        return mod.parse_recall_feedback
    hooks_dir = Path(__file__).resolve().parents[1] / "hooks"
    return load_module_by_path(
        "kunglao_hooks_lib", hooks_dir / "lib_kunglao.py").parse_recall_feedback


def _stats_path(ws: Path) -> Path:
    return Path(ws) / "runs" / STATS_FILE


def load_stats(ws: Path) -> dict:
    p = _stats_path(ws)
    if not p.is_file():
        return {"version": 1, "terms": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "terms": {}}
    data.setdefault("version", 1)
    data.setdefault("terms", {})
    return data


def save_stats(ws: Path, stats: dict) -> None:
    """Atomic write (tmp+replace) — a crash mid-update must never corrupt."""
    stats["updated"] = datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    atomic_write_text(Path(ws) / "runs" / STATS_FILE,
                      json.dumps(stats, ensure_ascii=False, indent=2,
                                 sort_keys=True))


def record_feedback(ws: Path, pairs) -> int:
    """Accumulate (term, verdict) pairs into runs/.recall-stats.json.
    Streak counts CONSECUTIVE misleading verdicts per term; any other verdict
    resets it. Pure runtime telemetry inside the workspace's own runs/ — the
    recall DICTIONARY itself is never touched here (#761: demotion is a human
    adjudication face, lessons-nursery style #525)."""
    ws = Path(ws)
    stats = load_stats(ws)
    terms = stats["terms"]
    recorded = 0
    for raw_term, verdict in pairs:
        term = (raw_term or "").strip().lower()
        verdict = (verdict or "").strip().lower()
        if not term or verdict not in FEEDBACK_VERDICTS:
            continue
        e = terms.setdefault(term, {"yes": 0, "no": 0, "misleading": 0})
        e[verdict] += 1
        e["streak"] = e.get("streak", 0) + 1 if verdict == "misleading" else 0
        e["last_verdict"] = verdict
        recorded += 1
    if recorded:
        save_stats(ws, stats)
    return recorded


def _injected_files(ws: Path, key: str) -> list[str]:
    """The injected card list persisted for a worker key
    (runs/.recall-inject.json `files`, written by recall_inject at
    injection time — rc7 s0a Task 0.4① card attribution). Tolerant:
    absent/dirty state -> []."""
    try:
        state = json.loads(
            (Path(ws) / "runs" / ".recall-inject.json")
            .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    files = (state.get("files") or {}).get(key) if \
        isinstance(state, dict) else None
    if not isinstance(files, list):
        return []
    return [str(f) for f in files if str(f)]


LEDGER_VERDICT_MAP = {"yes": "useful", "no": "unused",
                      "misleading": "misleading"}


def _ledger_book_verdict(ws: Path, status_file: Path,
                         verdict: str) -> int:
    """rc7 s0a Task 0.4①: one declared ``recall_useful`` verdict -> one
    recall-ledger row per injected card (the injected list persists under
    the claim key in runs/.recall-inject.json, written by the recall hook
    at injection time). Verdict map: yes->useful / no->unused /
    misleading->misleading. dispatch_id carries the provenance
    (``worker-status:<stem>``) and dedupe is (dispatch_id, card) — a
    re-harvest of the same DONE line books nothing (idempotent). rc7
    s0b: each row backfills the injection-time rank — the 1-based
    position in the injected list (the retrieval face's final order at
    injection time) — into BOTH hybrid_rank and rerank_rank (the hook
    path books one ordering; the two fields stay distinct for the S3
    compile-time path where candidate rank and post-rerank rank
    genuinely diverge). No persisted card list -> nothing booked (an
    unattributable verdict is never fabricated onto a card). Fail-open
    loud: any problem is ONE canonical warn, never a raise into the
    harvest."""
    mapped = LEDGER_VERDICT_MAP.get(str(verdict or "").strip().lower())
    if mapped is None:
        return 0
    try:
        from rlvr import recall_ledger as _rl
        name = Path(status_file).name
        m = re.search(r"(C-\d+)", name)
        if m is None:
            m = re.search(r"(C-\d+)", _status_text(status_file))
        claim = m.group(1) if m else None
        if not claim:
            return 0
        cards = _injected_files(ws, f"claim:{claim.upper()}")
        if not cards:
            return 0
        did = f"worker-status:{Path(status_file).stem}"
        booked = 0
        existing = {(str(r.get("dispatch_id") or ""),
                     str(r.get("card") or "")) for r in _rl.read(ws)}
        for pos, card in enumerate(cards, 1):
            if (did, card) in existing:
                continue
            receipt = _rl.append(ws, {"card": card, "verdict": mapped,
                                      "dispatch_id": did,
                                      "hybrid_rank": pos,
                                      "rerank_rank": pos})
            if receipt.get("appended"):
                booked += 1
        return booked
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("recall-ledger-book", f"{type(exc).__name__}: {exc}")
        return 0


def _status_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def harvest_feedback(ws: Path) -> tuple[int, int]:
    """Scan runs/worker-status-*.md; attribute each file's LAST declared
    verdict to its scoped dictionary terms (parse point = lib_kunglao),
    and — rc7 s0a — book the verdict onto the injected cards in the
    recall ledger. Returns (records_written, files_scanned)."""
    parser = _feedback_parser()
    ws = Path(ws)
    runs = ws / "runs"
    if not runs.is_dir():
        return 0, 0
    pairs: list[tuple[str, str]] = []
    scanned = 0
    for status_file in sorted(runs.glob("worker-status-*.md")):
        try:
            text = status_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        scanned += 1
        verdict, scoped = parser(text)
        if verdict is None:
            continue
        for t in scoped:
            pairs.append((t, verdict))
        _ledger_book_verdict(ws, status_file, verdict)
    return (record_feedback(ws, pairs), scanned) if pairs else (0, scanned)


def demotion_suggestions(ws: Path) -> list[tuple[str, int]]:
    """Terms whose trailing consecutive-misleading streak reached
    DEMOTION_STREAK. SUGGESTIONS ONLY — applying a dictionary demotion is a
    human edit, never an automated one."""
    terms = load_stats(Path(ws))["terms"]
    return [(t, int(e.get("streak", 0)))
            for t, e in sorted(terms.items())
            if int(e.get("streak", 0)) >= DEMOTION_STREAK]


def demotion_map(ws: Path) -> dict[str, float]:
    """#814 闭环：workspace 反馈统计 → 打分乘子表（suggestion → multiplier）。
    打分侧自动生效（与字典本体的人工裁决面分离——这里只压检索分，不改词库）。"""
    return {t: DEMOTION_W for t, _ in demotion_suggestions(ws)}


def print_feedback_stats(ws: Path) -> None:
    stats = load_stats(Path(ws))
    terms = stats["terms"]
    print(f"# recall feedback stats ({len(terms)} term(s)) — {STATS_FILE}")
    print("# term | yes | no | misleading | streak")
    for t in sorted(terms):
        e = terms[t]
        print(f"{t} | {e.get('yes', 0)} | {e.get('no', 0)} | "
              f"{e.get('misleading', 0)} | {e.get('streak', 0)}")
    sugg = demotion_suggestions(ws)
    if sugg:
        print("# DEMOTION SUGGESTIONS (manual adjudication required — the "
              "dictionary is NOT auto-edited)")
        for t, streak in sugg:
            print(f"{t} = consecutive_misleading:{streak}")
    else:
        print("# DEMOTION SUGGESTIONS: none")


# ---------- J4 joint query construction (for the #759 THINK seat) ----------

def build_joint_query(claim_text: str, facts_title_lines: list[str],
                      max_titles: int = 12, max_len: int = 240) -> str:
    """Claim-text tokens UNION facts/_INDEX title tokens (first max_titles
    non-empty lines), deduped order-preserved, hard-capped so the recall
    query stays a query and never becomes a dump."""
    toks: list[str] = []
    seen: set[str] = set()

    def add_text(s: str) -> None:
        for tok in _tokenize(s):
            if tok not in seen:
                seen.add(tok)
                toks.append(tok)

    add_text(claim_text or "")
    used = 0
    for line in facts_title_lines:
        s = line.strip()
        if not s:
            continue
        add_text(s)
        used += 1
        if used >= max_titles:
            break
    out: list[str] = []
    n = 0
    for tok in toks:
        if n + len(tok) + 1 > max_len:
            break
        out.append(tok)
        n += len(tok) + 1
    return " ".join(out)


def gather_joint_inputs(ws: Path, max_titles: int) -> tuple[str, list[str]]:
    """Workspace joint-query inputs: claim-register statements + the head of
    facts/_INDEX.md. Both sources degrade to empty on any read problem."""
    ws = Path(ws)
    claims_text = ""
    reg = ws / "claim-register.yaml"
    if reg.is_file() and _yaml is not None:
        try:
            data = _yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
            stmts = [str(c.get("statement", "")).strip()
                     for c in (data.get("claims") or [])]
            claims_text = "\n".join(s for s in stmts if s)
        except (OSError, TypeError, AttributeError, _yaml.YAMLError, RecursionError) as exc:
            warn("recall-joint-claims", f"{type(exc).__name__}: {exc}")
            claims_text = ""
    lines: list[str] = []
    facts_idx = ws / "facts" / "_INDEX.md"
    if facts_idx.is_file():
        try:
            lines = facts_idx.read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
    return claims_text, lines[:max(max_titles * 4, 20)]


# ---------- rc7 s0b (#1264): the hybrid retrieval face ----------
# Owner 12-24 OOP ruling: the retrieval face is a class; the module-level
# ``search()`` keeps the s0b signature as the compat wrapper.


class HybridSearch:
    """The hybrid retrieval face (#1264, ONE retrieval path): compiled
    index (runs/.recall-index, built on demand) + live workspace docs ->
    hybrid score (numpy on both legs) -> top-N rerank (field score +
    recall_ledger rank + _INDEX quality pin) -> top-K. Same query + same
    index -> same order. No index / build impossible -> the lexical
    scorer with ONE warn (init never HARD-fails on the embedding leg).
    Every run emits the ``recall_hybrid`` action with {query, alpha,
    n_candidates, top_k}."""

    def __init__(self, ws, index: "Index | None" = None,
                 k: int = RERANK_K) -> None:
        self.ws = Path(ws)
        self.index = index
        self.k = k

    # ---- entry ------------------------------------------------------

    def run(self, query: str) -> RecallResult:
        """One hybrid retrieval (the face the CLI and the S3 compile-time
        recall consume)."""
        idx = self.index
        if idx is None:
            try:
                idx = build_index(default_index_path())
            except OSError as exc:
                warn("recall-hybrid", f"_INDEX unreadable: {exc}")
                return RecallResult(query=query, kind="none")
        entries, scenes = list(idx.entries), list(idx.scenes)
        try:
            import recall_index as _ri
            doc = _ri.ensure(self.ws)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            warn("recall-hybrid",
                 f"index ensure failed ({type(exc).__name__}: {exc}) — "
                 f"lexical fallback")
            doc = None
        if doc is None:
            warn("recall-hybrid", "no compiled index — lexical fallback")
            return recall(entries, scenes, query)

        tfidf = _ri.block_for(doc)
        enc = _ri.encoder()
        emb_block = _ri.emb_for(doc) \
            if enc is not None and doc.get("vectors") else None
        live = self._live_docs(self.ws)
        live_texts: list[str] = []
        if live:
            from recall_index import MAX_LIVE_DOCS
            live = live[:MAX_LIVE_DOCS]
            live_texts = [f"{s['heading']}\n{s['text']}" for s in live]

        # Extended space: live docs may carry terms the compiled vocab
        # never saw — projecting them through the closed vocabulary would
        # make novel self-produced knowledge invisible (the MIN_HYBRID
        # cut would then swallow every note). The live matrix + query
        # project over vocab ∪ live-terms; novel terms get the mean
        # compiled IDF (bounded default).
        q_dense, live_matrix = self._project_extended(tfidf, query,
                                                      live_texts)
        live_embs = self._encode_block(enc, live_texts) \
            if emb_block is not None and live_texts else None
        q_emb = self._encode_block(enc, [query])
        q_vec = q_emb[0] if q_emb is not None else None

        compiled = self._blend(tfidf.scores(q_dense),
                               _ri.EmbeddingBlock(emb_block).scores(q_vec)
                               if emb_block is not None else None,
                               HYBRID_ALPHA)
        blocks = [compiled]
        if live_matrix is not None:
            live_lexical = (live_matrix @ q_dense).astype("float32")
            live_semantic = _ri.EmbeddingBlock(emb_block).scores(
                q_vec, block=live_embs) \
                if emb_block is not None and live_embs is not None else None
            blocks.append(self._blend(live_lexical, live_semantic,
                                      HYBRID_ALPHA))
        elif live:
            blocks.append(np.zeros(len(live), dtype="float32"))
        scores = np.concatenate(blocks)

        all_sections = [{k2: s[k2] for k2 in ("file", "heading")}
                        for s in doc["sections"]]
        all_sections.extend({"file": s["file"], "heading": s["heading"]}
                            for s in live)
        order = sorted(range(len(all_sections)),
                       key=lambda i: (-float(scores[i]), i))
        order = [i for i in order if scores[i] > MIN_HYBRID_SCORE]
        by_file: dict[str, int] = {}
        for i in order:
            by_file.setdefault(all_sections[i]["file"], i)
            if len(by_file) >= RERANK_N:
                break
        if not by_file:
            return RecallResult(query=query, kind="none")
        scored = self._rerank(query, entries, live, all_sections, by_file,
                              scores)
        if not scored:
            return RecallResult(query=query, kind="none")
        _emit_hybrid(self.ws, query, len(all_sections), scored)
        return RecallResult(query=query, kind="scored", scored=scored)

    # ---- scoring ----------------------------------------------------

    @staticmethod
    def _blend(tfidf_scores, emb_scores, alpha: float) -> np.ndarray:
        """α·emb_cos + (1−α)·tfidf_cos; both legs L2-normalized (the
        scales align — RRF is the recorded alternative if an A/B ever
        shows divergence)."""
        lexical = np.asarray(tfidf_scores, dtype="float32")
        if emb_scores is None or len(emb_scores) != len(lexical):
            return lexical * (1.0 - alpha)
        return ((1.0 - alpha) * lexical
                + alpha * np.asarray(emb_scores, dtype="float32"))

    @staticmethod
    def hybrid_scores(q_tfidf: dict, q_emb, cand_tfidf, cand_embs,
                      alpha: float) -> np.ndarray:
        """The reference hybrid math on hand-built inputs (the math pin
        face for tests): per-candidate cosine against dict rows, fully
        vectorized (scatter + bincount — no per-element python loop).
        Rows and the query are L2-normalized here, so callers may pass
        un-normalized vectors and still get cosines."""
        universe = sorted({str(k) for row in cand_tfidf for k in row}
                          | {str(k) for k in q_tfidf})
        upos = {t: i for i, t in enumerate(universe)}
        lens = np.fromiter((len(r) for r in cand_tfidf), dtype=np.int64,
                           count=len(cand_tfidf))
        total = int(lens.sum())
        cols = np.fromiter((upos[str(k)] for row in cand_tfidf
                            for k in sorted(row, key=str)),
                           dtype=np.int64, count=total)
        vals = np.fromiter((row[k] for row in cand_tfidf for k in
                            sorted(row, key=str)), dtype="float32",
                           count=total)
        rows = np.repeat(np.arange(len(cand_tfidf), dtype=np.int64), lens)
        q_dense = np.zeros(len(universe), dtype="float32")
        if q_tfidf:
            qk = np.fromiter((upos[str(k)] for k in q_tfidf),
                             dtype=np.int64)
            qv = np.fromiter(q_tfidf.values(), dtype="float32")
            q_dense[qk] = qv
        qn = float(np.linalg.norm(q_dense)) or 1.0
        sq = np.bincount(rows, weights=vals * vals,
                         minlength=len(cand_tfidf))
        rn = np.sqrt(sq)
        rn[rn == 0.0] = 1.0
        dots = np.bincount(rows, weights=q_dense[cols] * vals,
                           minlength=len(cand_tfidf))
        scores = (1.0 - alpha) * dots / (qn * rn)
        if q_emb is not None and cand_embs is not None and len(cand_embs):
            qe = np.asarray(q_emb, dtype="float32")
            qe = qe / (float(np.linalg.norm(qe)) or 1.0)
            ce = np.asarray(cand_embs, dtype="float32")
            en = np.linalg.norm(ce, axis=1, keepdims=True)
            en[en == 0.0] = 1.0
            scores += alpha * ((ce / en) @ qe).astype("float32")
        return scores.astype("float32")

    @staticmethod
    def _project_extended(tfidf, query: str,
                          live_texts: list[str]) -> tuple[np.ndarray,
                                                          np.ndarray | None]:
        """Project the query and the live docs over the EXTENDED space
        (compiled vocab ∪ live-doc terms; novel terms take the mean
        compiled IDF). Returns (q_dense_over_extended, live_matrix |
        None) — both L2-normalized, live rows None when there are no
        live texts. numpy scatter + norm; no per-element loop."""
        from references_recall import _tokenize
        live_toks = [set(_tokenize(t)) for t in live_texts]
        all_terms = ({t for toks in live_toks for t in toks}
                     | set(_tokenize(query)))
        ext = sorted(all_terms - set(tfidf.vocab_pos))
        n_base = len(tfidf.vocab)
        mean_idf = float(np.mean(tfidf.idf)) if len(tfidf.idf) else 1.0
        width = n_base + len(ext)
        ext_pos = {t: n_base + i for i, t in enumerate(ext)}
        idf_ext = np.concatenate((tfidf.idf, np.full(len(ext), mean_idf)))

        def _project(text: str, toks: set | None = None) -> np.ndarray:
            vec = np.zeros(width, dtype="float32")
            toks = toks if toks is not None else set(_tokenize(text))
            idx = [tfidf.vocab_pos[t] if t in tfidf.vocab_pos
                   else ext_pos[t] for t in toks
                   if t in tfidf.vocab_pos or t in ext_pos]
            if not idx:
                return vec
            pos = np.asarray(idx, dtype=np.int64)
            w = idf_ext[pos]
            norm = float(np.sqrt(np.sum(w * w))) or 1.0
            vec[pos] = (w / norm).astype("float32")
            return vec

        q_dense = _project(query)
        if not live_texts:
            return q_dense, None
        rows = np.stack([_project(t, toks)
                         for t, toks in zip(live_texts, live_toks)])
        return q_dense, rows

    @staticmethod
    def _encode_block(enc, texts: list[str]) -> np.ndarray | None:
        """Batched query/live encode; None on any failure (the leg
        degrades inside the face, never raises out of it)."""
        if enc is None or not texts:
            return None
        try:
            return np.asarray(enc.encode(texts), dtype="float32")
        except (OSError, ValueError, TypeError, KeyError, AttributeError,
                RuntimeError):
            return None

    # ---- candidates -------------------------------------------------

    @staticmethod
    def _frontmatter_text(path: Path) -> str:
        """A note's frontmatter STRUCTURAL fields as searchable text
        ("k: v" lines, insertion order; the free-text body is never
        indexed — notes are agent-authored, the frontmatter is the
        ledger-grade face)."""
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            warn("recall-live-docs", f"{path}: {type(exc).__name__}: {exc}")
            return ""
        m = re.match(r"\A---\s*\n(.*?)\n---\s*(\n|\Z)", text, re.DOTALL)
        if not m or _yaml is None:
            return ""
        try:
            doc = _yaml.safe_load(m.group(1))
        except (OSError, TypeError, AttributeError, _yaml.YAMLError,
                RecursionError) as exc:
            warn("recall-live-docs", f"{path.name}: {type(exc).__name__}: "
                                     f"{exc}")
            return ""
        if not isinstance(doc, dict):
            return ""
        return "\n".join(f"{k}: {v}" for k, v in doc.items()
                         if isinstance(v, (str, int, float, bool))
                         and str(v).strip())

    def _live_docs(self, ws: Path) -> list[dict]:
        """Workspace self-produced candidates (Task 0.4② gather 索引扩展):
        notes/*.md (frontmatter structural fields only) + runs/*-report.md
        heading sections. Deterministic: sorted paths. Absent dirs -> []."""
        out: list[dict] = []
        notes = ws / "notes"
        if notes.is_dir():
            for p in sorted(notes.glob("*.md")):
                text = self._frontmatter_text(p)
                if not text:
                    continue
                m = re.search(r"^claim:\s*(\S+)", text, re.MULTILINE)
                out.append({"file": f"notes/{p.name}",
                            "heading": m.group(1) if m else p.stem,
                            "text": text, "source": "note"})
        runs = ws / "runs"
        if runs.is_dir():
            try:
                from recall_index import file_sections
            except ImportError:  # pragma: no cover
                file_sections = None
            if file_sections is not None:
                for p in sorted(runs.glob("*-report.md")):
                    for s in file_sections(p):
                        out.append({
                            "file": p.relative_to(ws).as_posix(),
                            "heading": s["heading"], "text": s["text"],
                            "source": "report"})
        return out

    # ---- rerank -----------------------------------------------------

    def _rerank(self, query: str, entries: list, live: list[dict],
                all_sections: list[dict], by_file: dict[str, int],
                scores: np.ndarray) -> list[ScoredEntry]:
        """Top-N files -> feature rerank: the lexical field score (via
        _score_entry — filename>category>symptom priority preserved as a
        FEATURE, not a pre-filter), the recall_ledger rank (s0a's rank
        face production caller — the wiring-allowlist entry died here),
        the _INDEX.yaml symptom-map quality pin and the heading-exact
        hit. Deterministic: (-rerank, first-appearance index)."""
        catalog = {e.path: e for e in entries}
        cards = list(by_file)
        try:
            from rlvr import recall_ledger as _rl
            ledger_scores = _rl.rank(self.ws, cards)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("recall-hybrid",
                 f"ledger rank unavailable ({type(exc).__name__}: {exc})")
            ledger_scores = {c: 0.0 for c in cards}
        demotions = demotion_map(self.ws)
        qset, q_norm = set(_tokenize(query)), _norm(query)

        reranked: list[tuple[float, int, tuple[str, ...]]] = []
        for card in cards:
            i = by_file[card]
            source = next((s["source"] for s in live
                           if s["file"] == card), "references")
            entry = catalog.get(card) if source == "references" else None
            if entry is None:
                entry = Entry(path=card, category=source,
                              purpose=all_sections[i]["heading"], when="")
            lex, _ = _score_entry(entry, qset, q_norm, demotions=demotions)
            boosts: list[str] = []
            rerank = float(scores[i])
            if lex > 0:
                rerank += RERANK_LEX_W * float(np.log1p(lex))
                boosts.append(f"lex:{round(float(np.log1p(lex)), 3)}")
            lr = float(ledger_scores.get(card, 0.0))
            if lr != 0.0:
                rerank += RERANK_LEDGER_W * lr
                boosts.append(f"ledger:{round(lr, 3)}")
            pin = min(1.0, len(entry.symptoms) / 3.0)
            if pin > 0:
                rerank += RERANK_PIN_W * pin
                boosts.append("pin")
            if _norm(all_sections[i]["heading"]) == q_norm:
                rerank += RERANK_HEADING_W
                boosts.append("heading-exact")
            reranked.append((rerank, i, tuple(boosts)))
        reranked.sort(key=lambda t: (-t[0], t[1]))

        scored: list[ScoredEntry] = []
        for s, i, r in reranked[:self.k]:
            sec = all_sections[i]
            card = sec["file"]
            source = next((s2["source"] for s2 in live
                           if s2["file"] == card), "references")
            scored.append(ScoredEntry(
                entry=_synthetic_or_catalog(catalog, card, sec, source),
                score=round(s, 4), reasons=r))
        return scored

def search(ws, query: str, k: int = RERANK_K,
           index: "Index | None" = None) -> RecallResult:
    """The s0b compat wrapper (CLI + tests + S3 compile-time recall):
    one HybridSearch run per query."""
    return HybridSearch(ws, index=index, k=k).run(query)


def _synthetic_or_catalog(catalog: dict, card: str, sec: dict,
                          source: str) -> Entry:
    """Catalog Entry for reference cards; a synthetic source-labeled Entry
    for live docs (print rows keep the `<path> | <category> | ...` shape
    the hook's parser and every consumer expects)."""
    entry = catalog.get(card)
    if entry is not None:
        return entry
    return Entry(path=card, category=source, purpose=sec["heading"], when="")


def _emit_hybrid(ws: Path, query: str, n_candidates: int,
                 scored: tuple) -> None:
    """The per-retrieval observability row (#1264): {query, alpha,
    n_candidates, top_k}. Telemetry never blocks retrieval."""
    try:
        emit(ws, actor="orchestrator", action="recall_hybrid",
             detail=json.dumps({
                 "query": query[:120],
                 "alpha": HYBRID_ALPHA,
                 "n_candidates": n_candidates,
                 "top_k": [{"card": se.entry.path, "rerank": se.score,
                            "boosts": list(se.reasons)}
                           for se in scored[:8]],
             }, ensure_ascii=False))
    except (ImportError, OSError, ValueError, TypeError, KeyError,
            AttributeError, RuntimeError) as exc:
        warn("recall-hybrid", f"emit failed: {type(exc).__name__}: {exc}")


# ---------- top-level index assembly ----------

def build_index(index_path: Path) -> Index:
    """Parse the layered index: domain tables, scenario map, per-domain files,
    full catalog rows and the symptom map."""
    text = index_path.read_text(encoding="utf-8")
    refs_dir = index_path.parent

    domains: dict[str, DomainInfo] = {}
    scenario_rows: list[tuple[str, str]] = []
    index_files: list[tuple[str, str]] = []       # (_index-<domain>.md, domain)
    catalog: list[Entry] = []

    section = ""
    pending_domain_header = False
    pending_scenario_header = False

    for line in text.splitlines():
        if line.startswith("## "):
            section = line
            pending_domain_header = False
            pending_scenario_header = False
            continue
        cells = _split_table_row(line)
        if not cells or not section:
            continue

        if section.startswith(SECTION_DOMAIN):
            if _is_header(cells):
                first = cells[0].strip("`").strip().lower()
                pending_domain_header = first == "domain"
                pending_scenario_header = first == "scenario"
                continue
            if pending_domain_header and len(cells) >= 3:
                name = cells[0].strip()
                files = tuple(f.strip() for f in cells[1].split(",") if f.strip())
                domains[name] = DomainInfo(name=name, files=files, purpose=cells[2].strip())
            elif pending_scenario_header and len(cells) >= 2:
                scenario_rows.append((cells[0].strip(), cells[1].strip()))

        elif section.startswith(SECTION_INDEXFILES):
            if _is_header(cells) or len(cells) < 2:
                continue
            fname = cells[0].strip("`").strip()
            dom = cells[1].strip()
            index_files.append((fname, dom))

        elif section.startswith(SECTION_TOP) or section.startswith(SECTION_RELIB):
            if _is_header(cells) or len(cells) < 4:
                continue
            path = cells[0].strip("`").strip()
            if not path.endswith(".md"):
                path += ".md"
            if section.startswith(SECTION_RELIB) and not path.startswith("re-library/"):
                path = "re-library/" + path
            catalog.append(Entry(
                path=path,
                category=cells[1],
                purpose=cells[2],
                when=cells[3],
            ))

    # per-domain summaries enrich catalog entries
    summaries: dict[str, tuple[str, str]] = {}
    for fname, _dom in index_files:
        if not fname.endswith(".md"):
            fname += ".md"
        summaries.update(_parse_domain_index(refs_dir / fname))

    # reverse short-name -> domain(s)
    short_domain: dict[str, str] = {}
    for dom, info in domains.items():
        for f in info.files:
            short_domain.setdefault(f, dom)

    # symptom_map -> symptoms per file
    sym_by_path: dict[str, list[str]] = {}
    for symptom, path in _load_symptom_map(index_path).items():
        key = path.removeprefix("references/")
        sym_by_path.setdefault(key, []).append(symptom)

    entries: list[Entry] = []
    for e in catalog:
        short = e.path.removeprefix("re-library/").removesuffix(".md")
        domain = short_domain.get(short, "")
        summary, _when = summaries.get(e.path, ("", ""))
        entries.append(Entry(
            path=e.path, category=e.category, purpose=e.purpose, when=e.when,
            domain=domain, summary=summary,
            symptoms=tuple(sorted(sym_by_path.get(e.path, ()))),
        ))

    scenes = [
        Scene(label=label, domain_expr=expr,
              primary=pp, supplementary=sp)
        for label, expr in scenario_rows
        for pp, sp in (_resolve_scene_expr(expr, domains, refs_dir),)
    ]

    return Index(index_path=index_path, entries=tuple(entries), scenes=tuple(scenes),
                 domains=domains, symptom_map=dict(sym_by_path))


# ---------- scoring ----------

def _score_entry(entry: Entry, qset: set[str], q_norm: str,
                 demotions: dict[str, float] | None = None
                 ) -> tuple[float, tuple[str, ...]]:
    """Relevance score for one entry against the query token set.

    #814: purpose/when-only 单字段碰撞乘 W_SINGLE_FIELD 阻尼；命中词命中
    demotion 乘子表时逐词连乘压分（闭环 references_recall 的反馈统计）。
    """
    stem = Path(entry.path).stem
    name_toks = set(_tokenize(stem))
    cat_toks = set(_tokenize(entry.category))
    dom_toks = set(_tokenize(entry.domain))
    sym_toks = set(_tokenize(" ".join(entry.symptoms)))
    purpose_toks = set(_tokenize(f"{entry.purpose} {entry.summary}"))
    when_toks = set(_tokenize(entry.when))

    score = 0.0
    reasons: list[str] = []
    strong = False

    name_hits = qset & name_toks
    if name_hits:
        score += W_NAME * len(name_hits)
        strong = True
        reasons.append("name:" + ",".join(sorted(name_hits)))
    if _norm(stem) == q_norm:
        score += W_NAME_EXACT
        strong = True
        reasons.append("name-exact")

    cat_hits = qset & cat_toks
    if cat_hits:
        score += W_CAT_DOMAIN * len(cat_hits)
        strong = True
        reasons.append("category:" + ",".join(sorted(cat_hits)))

    dom_hits = qset & dom_toks
    if dom_hits:
        score += W_CAT_DOMAIN * len(dom_hits)
        strong = True
        reasons.append("domain:" + ",".join(sorted(dom_hits)))

    sym_hits = qset & sym_toks
    if sym_hits:
        score += W_SYMPTOM * len(sym_hits)
        strong = True
        reasons.append("symptom:" + ",".join(sorted(sym_hits)))

    purp_hits = qset & purpose_toks
    if purp_hits:
        score += W_PURPOSE * len(purp_hits)
        reasons.append("purpose:" + ",".join(sorted(purp_hits)))

    when_hits = qset & when_toks
    if when_hits:
        score += W_WHEN * len(when_hits)
        reasons.append("when:" + ",".join(sorted(when_hits)))

    # #814 单字段碰撞阻尼：仅 purpose/when 蹭分的泛文档压分
    if score > 0 and not strong and (purp_hits or when_hits):
        score *= W_SINGLE_FIELD
        reasons.append("single-field-collision")

    # #814 demotion 闭环：命中 demoted 词逐个连乘压分
    if demotions:
        hit_demoted = sorted(t for t in qset if t in demotions)
        for t in hit_demoted:
            score *= demotions[t]
        if hit_demoted:
            reasons.append("demotion:" + ",".join(hit_demoted))

    return round(score, 3), tuple(reasons)


def _scene_score(scene: Scene, qset: set[str]) -> tuple[float, set[str]]:
    label_toks = set(_tokenize(scene.label))
    hits = qset & label_toks
    return float(len(hits)), hits


def recall(entries: list[Entry], scenes: list[Scene], query: str,
           top_k: int = 10,
           demotions: dict[str, float] | None = None) -> RecallResult:
    """Scored recall: scene label match (primary/supplementary) wins on tie or
    better; otherwise top-K entries ranked by relevance score descending.
    #814: demotions（term→乘子）透传打分，闭环反馈统计。"""
    q_tokens = _tokenize(query)
    qset = set(q_tokens)
    q_norm = _norm(query)

    scene_hits: list[tuple[float, Scene]] = []
    for s in scenes:
        sc, hits = _scene_score(s, qset)
        if sc > 0 and hits:
            scene_hits.append((sc, s))
    scene_hits.sort(key=lambda t: (-t[0], scenes.index(t[1])))

    scored: list[ScoredEntry] = []
    for e in entries:
        sc, reasons = _score_entry(e, qset, q_norm, demotions=demotions)
        if sc >= MIN_SCORE:
            scored.append(ScoredEntry(entry=e, score=sc, reasons=reasons))
    scored.sort(key=lambda se: (-se.score, entries.index(se.entry)))

    best_scene = scene_hits[0] if scene_hits else None
    best_entry = scored[0] if scored else None

    if best_scene and (best_entry is None or best_scene[0] >= best_entry.score):
        return RecallResult(query=query, kind="scene",
                            scenes=tuple(s for _, s in scene_hits))
    if best_entry:
        return RecallResult(query=query, kind="scored",
                            scored=tuple(scored[:top_k]))
    return RecallResult(query=query, kind="none")


# ---------- output ----------

def _format_entry(e: Entry) -> str:
    return f"{e.path} | {e.category} | {e.purpose} | {e.when}"


def _entry_by_path(entries: list[Entry], path: str) -> Entry:
    for e in entries:
        if e.path == path:
            return e
    return Entry(path=path, category="", purpose="", when="")


def print_result(result: RecallResult, entries: list[Entry] | None = None) -> None:
    entries = entries or []
    if result.kind == "scene":
        print(f"# references recall: {result.query} — {len(result.files)} file(s)")
        for s in result.scenes:
            print(f"## scene: {s.label}")
            print("primary:")
            for p in s.primary:
                print(_format_entry(_entry_by_path(entries, p)))
            print("supplementary:")
            for p in s.supplementary:
                print(_format_entry(_entry_by_path(entries, p)))
    else:
        print(f"# references recall: {result.query} — {len(result.scored)} file(s)")
        print("# matched by score (top-K descending)")
        for se in result.scored:
            reasons = "; ".join(se.reasons) if se.reasons else "-"
            print(f"{_format_entry(se.entry)} | score={se.score:.2f} | {reasons}")


def print_categories(entries: list[Entry]) -> None:
    counts = Counter(e.category for e in entries)
    print(f"# categories ({len(counts)}) — file count per category")
    for cat, n in sorted(counts.items()):
        print(f"{cat} ({n})")


def print_scene_map(scenes: list[Scene]) -> None:
    print(f"# scene map ({len(scenes)} scene(s)) — scenario -> primary/supplementary")
    for s in scenes:
        print(f"## {s.label}")
        print(f"primary: {', '.join(s.primary)}")
        print(f"supplementary: {', '.join(s.supplementary)}")


def print_no_match(query: str, entries: list[Entry]) -> None:
    print(f"# references recall: {query} — no match")
    print("No reference file matches the query. Closest categories:")
    counts = Counter(e.category for e in entries)
    for cat, n in sorted(counts.items()):
        print(f"  {cat} ({n})")
    print("Try a scenario keyword (--scene-map) or a file name; "
          "see references/_INDEX.md for the full domain index.")


def main(argv: list[str]) -> int:
    # _INDEX.md is UTF-8 with CJK scene labels; force UTF-8 stdout so piped
    # output (agents, CI) round-trips on Windows consoles regardless of the
    # active code page. errors="replace" per the #317 unified-stdout contract
    # (belt-and-braces for unpaired surrogates).
    from _boot import reconfigure_stdout

    reconfigure_stdout()
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(USAGE)
        return 0 if len(argv) >= 2 else 2

    # ---- #761 J4 feedback faces (no index needed) ----
    if argv[1] == "--record-feedback":
        if len(argv) < 4:
            print(USAGE, file=sys.stderr)
            return 2
        pairs = []
        for chunk in " ".join(argv[3:]).split(","):
            spec = chunk.strip()
            if not spec:
                continue
            term, _, verdict = spec.partition("=")
            pairs.append((term, verdict))
        written = record_feedback(Path(argv[2]), pairs)
        print(f"# recorded {written} feedback item(s) into "
              f"{STATS_FILE}")
        for term, streak in demotion_suggestions(Path(argv[2])):
            print(f"# suggestion: '{term}' consecutive_misleading:{streak}")
        return 0
    if argv[1] == "--harvest-feedback":
        if len(argv) < 3:
            print(USAGE, file=sys.stderr)
            return 2
        ws_path = Path(argv[2])
        written, scanned = harvest_feedback(ws_path)
        print(f"# harvested {written} verdict item(s) from {scanned} "
              f"worker-status file(s)")
        for term, streak in demotion_suggestions(ws_path):
            print(f"# suggestion: '{term}' consecutive_misleading:{streak}")
        return 0
    if argv[1] == "--feedback-stats":
        if len(argv) < 3:
            print(USAGE, file=sys.stderr)
            return 2
        print_feedback_stats(Path(argv[2]))
        return 0

    index_path = default_index_path()
    if not index_path.is_file():
        print(f"error: _INDEX.md not found at {index_path}", file=sys.stderr)
        return 2

    idx = build_index(index_path)
    entries, scenes = list(idx.entries), list(idx.scenes)

    arg = argv[1]
    if arg == "--list-categories":
        print_categories(entries)
        return 0
    if arg == "--scene-map":
        print_scene_map(scenes)
        return 0
    if arg == "--joint":  # THINK-seat joint query (#761 J4 -> #759)
        args = argv[2:]
        if not args or not Path(args[0]).is_dir():
            print(USAGE, file=sys.stderr)
            return 2
        limit = int(args[args.index("--joint-limit") + 1]) \
            if "--joint-limit" in args else 12
        claims_text, title_lines = gather_joint_inputs(Path(args[0]), limit)
        joint_query = build_joint_query(claims_text, title_lines,
                                        max_titles=limit)
        if not joint_query.strip():
            print("# joint query: (empty inputs)", )
            print_no_match("(joint: empty workspace inputs)", entries)
            return 1
        print(f"# joint query: {joint_query}")
        result = recall(entries, scenes, joint_query)
        if result.kind == "none":
            print_no_match(joint_query, entries)
            return 1
        print_result(result, entries)
        return 0

    # Batch face — ONE index parse answers N queries. The per-query
    # CLI (above) re-parses the whole layered index for every invocation
    # (~2.5 s each before scoring a token); hooks/recall_inject used to pay
    # that per query per dispatch, putting every child individually inside
    # reach of its subprocess timeout under CI xdist contention (the
    # recall-injection CI flake). Output is per-query sections, each introduced
    # by an exact `# ==== query: <q>` separator line followed by that
    # query's normal print_result/print_no_match block, so the caller can
    # split deterministically. rc: 0 = any query matched, 1 = none, 2 =
    # usage error.
    if argv[1] == "--queries":
        rest = argv[2:]
        ws_arg = None
        if "--ws" in rest:
            i = rest.index("--ws")
            if i + 1 < len(rest):
                ws_arg = Path(rest[i + 1])
                rest = rest[:i] + rest[i + 2:]
        queries = [q for q in rest if q]
        if not queries:
            print(USAGE, file=sys.stderr)
            return 2
        demotions = demotion_map(ws_arg) if ws_arg else None
        any_match = False
        for q in queries:
            print(f"# ==== query: {q}")
            # NOTE: the batch face stays LEXICAL on purpose — it is the
            # recall hook's child fallback and the hook's in-process face
            # is lexical too; the parity pin
            # (test_inprocess_results_match_subprocess_cli) holds the two
            # faces byte-identical for the injection dedupe. The hybrid
            # face is the single-query retrieval (S3 moves the hook).
            result = recall(entries, scenes, q, demotions=demotions)
            if result.kind == "none":
                print_no_match(q, entries)
            else:
                any_match = True
                print_result(result, entries)
        return 0 if any_match else 1

    # #814: optional --ws <path> → demotion 乘子闭环进打分
    ws_arg = None
    if "--ws" in argv:
        i = argv.index("--ws")
        if i + 1 < len(argv):
            ws_arg = Path(argv[i + 1])
    demotions = demotion_map(ws_arg) if ws_arg else None

    # rc7 s0b (#1264): a workspace turns the retrieval face hybrid — the
    # compiled index is loaded/built and search() owns ranking; without a
    # workspace (or on any search failure — search degrades internally)
    # the lexical scorer stays the face.
    if ws_arg is not None:
        result = search(ws_arg, arg, index=idx)
    else:
        result = recall(entries, scenes, arg, demotions=demotions)
    if result.kind == "none":
        print_no_match(arg, entries)
        return 1

    print_result(result, entries)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
