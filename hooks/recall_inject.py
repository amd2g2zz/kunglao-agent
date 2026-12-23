#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""recall_inject.py - PreToolUse runtime knowledge recall injection (#268).

WHY: the kunglao knowledge base (references/_INDEX.md + references_recall.py +
the re-library) was NEVER recalled at runtime — the hooks injected status /
gates / failures but 0 knowledge. Workers were dispatched for claims with no
idea that languages-go.md or tools-dynamic.md existed. This hook closes the
gap at the ONE point every claim enters the loop: the Agent dispatch.

Design (mirrors dispatch_gate / env_check_gate, inject-only):
  - PreToolUse hook on Agent. Reads the dispatch description from the tool
    input (prompt / description / task / input — the same shapes dispatch_gate
    accepts). Matches the v1 canonical dispatch envelope
    `{"kunglao_dispatch": {"version": 1, "claim": "C-NN", ...}}` (the v0
    text prefix is retired).
  - Injection admission (owner directive): recall queries are NEED-DRIVEN — derived
    from the dispatch question's keywords (queries_for_question); the
    category tables (GO_SIGNALS / WEB_SIGNALS / WEB_QUERIES) and the
    tier fallbacks are retired. Injected items carry FRESH section
    anchors `path:L<start>~L<end>` (anchored on headings at query
    time), and the injection is budget-capped (<= 3 files, <= 5 items,
    <= 1200 chars). The face is supply: ON by default; an arm declares
    the exact "0" ablation. A keywordless question closes the demand gate.
  - All queries of a dispatch are answered IN-PROCESS: the layered index
    is parsed once per process and memoized (first recall in a process
    pays ~2.5 s, every later query is milliseconds), and the per-query
    file tuples come straight from the recall engine — no subprocess on
    the fast path. History: per-query children re-parsed the index every
    time and individually blew their wall-clock windows under CI xdist
    contention (the recall-injection flake); even one batched child per
    dispatch kept a window around a parse, and CI-class 2-4 core runners
    pushed that parse to 10-30 s. A window around a parse is load-fragile
    by construction; memoized in-process recall has no window to blow.
    The batched child (`references_recall.py --queries`) survives as the
    fail-open fallback when the in-process path cannot run. FAIL_OPEN at
    every layer: any failure -> no injection, exit 0 pass-through — recall
    must NEVER block dispatch.
  - On a match it emits the hookSpecificOutput.additionalContext JSON shape
    (same as dispatch_gate.py:137-142 / env_check_gate main()) with a
    "Before dispatching, read: <files>" guidance. rc is ALWAYS 0: this hook
    injects knowledge, it never rejects.
  - Fires only in a kunglao workspace (claim-register.yaml present), so the
    globally-wired hook stays silent in unrelated projects. NO activation
    check: recall injection is knowledge, not enforcement — it helps whether
    or not the enforcement hooks are activated.

Wiring (in .claude/settings.json PreToolUse, Agent matcher — registered
idempotently by scripts/hook_activation.py --wire-up (the canonical
registration entry, #445) alongside dispatch_gate):
  {"matcher": "Agent", "hooks": [{"type": "command",
    "command": "uv run --project <skill_root> <skill_root>/hooks/recall_inject.py"}]}
"""
from __future__ import annotations
# The canonical warn — ONE implementation (process-wide
# dedupe per (op, reason) + the ledger face). The stderr-only fallback is
# the partial-deploy lifeline (scripts/ not importable here); production
# imports kunglao_log.
try:
    from _path_hygiene import ensure_scripts_path as _esp406
    _esp406()
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
    from kunglao_log import warn
except (ImportError, OSError, SyntaxError):  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml  # narrow catch faces reference yaml.YAMLError

from _path_hygiene import (  # #671 sys.path hygiene authority
    load_hooks_lib,
    load_module_by_path,
)

SKILL_DIR = Path(__file__).resolve().parent.parent  # kunglao-agent/
RECALL_SCRIPT = SKILL_DIR / "scripts" / "references_recall.py"

# The recall ablation switch (the five-arm capability matrix's no-L1 arm):
# recall is a SUPPLY face — it defaults ON; an arm declares the exact "0"
# to disable the recall-history dispatch face for the whole session
# (every evaluate() call short-circuits to pass-through). The switch only
# ever removes knowledge supply, never rejects a dispatch.
RECALL_DISABLE_ENV = "KUNGLAO_RECALL"

try:
    _RUNTIME_SWITCHES = load_module_by_path(
        "runtime_switches", SKILL_DIR / "scripts" / "runtime_switches.py")
except (ImportError, OSError, SyntaxError, ValueError, TypeError,
        KeyError, AttributeError) as exc:  # partial-deploy lifeline
    warn("recall_inject.runtime_switches", f"{type(exc).__name__}: {exc}")
    _RUNTIME_SWITCHES = None


def recall_enabled() -> bool:
    """The supply switch: ON unless the arm (or operator) declares the
    exact "0" ablation. A partial deploy without scripts/ keeps the
    supply default rather than silently starving recall."""
    if _RUNTIME_SWITCHES is None:
        return True
    return _RUNTIME_SWITCHES.get_bool(RECALL_DISABLE_ENV)
# Fallback window for the batched child (see _run_recall_batch): the
# fast path is in-process memoized recall with NO window; the child only
# runs when the in-process path cannot. One window with real headroom,
# bounded by the old serial envelope (len(queries) x 5 s).
RECALL_BATCH_TIMEOUT = 20.0
# Recall engine, loaded once per process; parsed index memoized per
# (resolved path, mtime_ns, size) so a changed index file re-parses.
_RECALL_MODULE = None
_INDEX_CACHE: dict = {}
# NOTE (#357): ranking below is token-overlap scoring, which is
# language-sensitive — translating a recall data source (references/_INDEX.md,
# references/_index-<domain>.md) shifts scores. Guarded by
# tests/test_recall_inject.py + tests/test_vm_claim_injects_recall_guidance.py
# (the recall-ranking pin); move data source and pin in the same commit.

def _is_claim_dispatch(text: str) -> bool:
    """v1-first claim-dispatch detection — single source (#861).

    Routes through lib_kunglao.parse_dispatch (v1 canonical envelope takes
    precedence, v0 prefix retained for legacy-replay only). Replaces the
    local v0-only regex copy that silently missed v1 dispatches (B1)."""
    lib = load_hooks_lib()
    return lib.parse_dispatch(text)[2] is not None


# ---- injection admission: need-driven, section-located, budgeted ----
# Owner directives on record (rc2 feedback): recall must be NEED-DRIVEN
# (queries derived from the active claim's question keywords — the category
# tables GO_SIGNALS / WEB_SIGNALS / WEB_QUERIES and the tier fallbacks are
# RETIRED: a category query the question never asked for is noise),
# SECTION-LOCATED (items carry path:L<start>~L<end>, anchored on headings
# FRESH at query time — never a stale stored offset) and BUDGET-CAPPED
# (MAX_INJECT_* below). Demand gate: no extractable question keywords ->
# no queries -> no injection.

REDTEAM_RE = re.compile(r"(?:red[\s_-]*team|redteam|verify-redteam)", re.IGNORECASE)

_STOPWORDS = frozenset((
    "a", "all", "an", "and", "any", "are", "as", "at", "be", "but", "by",
    "can", "did", "do", "does", "for", "from", "had", "has", "have",
    "how", "in", "into", "is", "it", "its", "may", "might", "must",
    "no", "not", "of", "on", "or", "our", "per", "shall", "should",
    "so", "than", "that", "the", "their", "then", "there", "this",
    "to", "was", "were", "what", "when", "which", "who", "why",
    "will", "with", "without", "would", "you", "your",
))

MAX_INJECT_FILES = 3          # distinct files per injection
MAX_INJECT_ITEMS = 5          # located section items per injection
MAX_INJECT_CHARS = 1200       # chars for the whole recall block

_WORD_RE = re.compile(r"[a-z0-9_][a-z0-9_.-]*|[一-鿿]+")
_SECTION_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}|[一-鿿]")


def _question_text(prompt_text: str) -> str:
    """The question half of a dispatch: the v1 JSON envelope line and the
    red-team role marker are dispatch META, not question content."""
    lines = prompt_text.splitlines()
    if lines and lines[0].lstrip().startswith("{") \
            and "kunglao_dispatch" in lines[0]:
        lines = lines[1:]
    return REDTEAM_RE.sub(" ", "\n".join(lines))


def queries_for_question(prompt_text: str) -> list[str]:
    """Need-driven query derivation: ONE query — the distilled
    question. ASCII keywords (len>=3, stopword-filtered, dispatch meta
    stripped) plus CJK runs, original order, capped at 8 tokens. Empty
    when nothing extractable: the demand gate closes and the dispatch
    gets no injection (no category defaults, no tier fallbacks)."""
    words = _WORD_RE.findall(_question_text(prompt_text).lower())
    keep: list[str] = []
    for w in words:
        if any("一" <= c <= "鿿" for c in w):
            keep.append(w)
        else:
            w = w.strip("._-")
            if len(w) >= 3 and w not in _STOPWORDS and w not in keep:
                keep.append(w)
        if len(keep) >= 8:
            break
    if not keep:
        return []
    return [" ".join(keep)]


def _section_anchor(rel_path: str, query: str) -> str:
    """`path:L<start>~L<end>` of the heading-delimited section that best
    matches the query — computed FRESH at query time (never a stored
    offset; a revised file re-anchors on the next dispatch). Fail-open:
    unreadable file -> bare path; no headings -> whole file; no overlap
    -> earliest section (stable)."""
    try:
        lines = (REFERENCES_DIR / rel_path).read_text(
            encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return rel_path
    if not lines:
        return f"{rel_path}:L1~L1"
    qtok = set(_SECTION_TOKEN_RE.findall(query.lower()))
    heads = [i for i, l in enumerate(lines) if re.match(r"#{1,6}\s", l)]
    starts = heads if heads and heads[0] == 0 else [0] + heads
    sections = [(starts[i], (starts[i + 1] - 1) if i + 1 < len(starts)
                 else len(lines) - 1) for i in range(len(starts))]

    def hits(sec: tuple[int, int]) -> int:
        text = "\n".join(lines[sec[0]:sec[1] + 1]).lower()
        return len(qtok & set(_SECTION_TOKEN_RE.findall(text)))

    best = max(range(len(sections)),
               key=lambda i: (hits(sections[i]), -sections[i][0]))
    a, b = sections[best]
    return f"{rel_path}:L{a + 1}~L{b + 1}"

# tier_rules is the single source for T3/T2 feature detection (#241) —
# consumed by dispatch_gate; recall_inject no longer maps tiers to
# queries (recall is need-driven; tier fallbacks retired).


# ---- H1a (autoresearch thin-base): dispatch-scoped recall + content dedup --
# Recall is DISPATCH-SCOPED: every dispatched agent gets recall (any role —
# a dispatch's context needs are determined by the dispatch itself, never by
# whether a clock tick or an event fired; events are the control variable
# for the continuous observability faces, not for dispatch context). The
# calibration's 115 injection rows were per-tick re-injections of UNCHANGED
# content — that was the tax form. So re-injection is deduped by CONTENT:
# per worker (claim id for claim dispatches, text hash otherwise), the hash
# of the injected file set lives in runs/.recall-inject.json and a repeat
# dispatch with the SAME recall set is silent. No role exemptions: a
# special-case table for redteam would be the #294 misfire's disease
# (special cases instead of an algorithm) recurring in a new organ — a fresh
# workspace passes naturally because a first injection is always new content.
RECALL_DEDUP_STATE = Path("runs") / ".recall-inject.json"

# Digest base for the recalled file paths (#380 Package 4 F2): recall
# returns references/-relative paths (e.g. `re-library/tools/dynamic/
# tools-dynamic.md`), so content identity resolves against the skill's
# references dir. A module constant so tests can point it at a fixture
# library without touching the real re-library.
REFERENCES_DIR = SKILL_DIR / "references"


def _worker_key(prompt_text: str) -> str:
    """Stable per-worker dispatch identity (#380 Package 4 F1): the claim id
    via lib_kunglao.parse_dispatch — the #861 single source (v1 JSON
    envelope takes precedence, v0 prefix retained), so v1 dispatches key
    dedup state by CLAIM, not by text hash — else (text parses as no
    dispatch at all) a short hash of the dispatch text (redteam plans,
    one-off verifiers). The retired local prose regex (`claim[ \\t]+C-NN`)
    only saw v0 dispatches and silently re-injected unchanged recall to
    re-dispatched v1 workers whose prompt tail had moved."""
    _tier, _tools, claim_id = load_hooks_lib().parse_dispatch(prompt_text)
    if claim_id:
        return "claim:" + claim_id.upper()
    return "text:" + hashlib.sha256(
        prompt_text.encode("utf-8")).hexdigest()[:16]


def _file_digest(rel_path: str) -> str:
    """sha256 of a recalled reference file's bytes — the content half of the
    dedup pair (#380 Package 4 F2: name-only hashing never noticed a
    reference file revised in place, so the same worker starved of the new
    doctrine). Fail-open posture for unreadable paths (deleted file,
    injected fixtures): a FIXED sentinel '-' — stable across runs, so
    dedup still works, and distinct from any real sha256 hex, so a file
    that appears or changes after being unreadable shifts the set hash
    (the re-inject direction: recall must never starve a dispatch)."""
    try:
        return hashlib.sha256(
            (REFERENCES_DIR / rel_path).read_bytes()).hexdigest()
    except OSError:
        return "-"


def _recall_set_hash(files: list[str]) -> str:
    """Content-aware dedup hash (#380 Package 4 F2): sha256 over one
    `<path>:<content-sha256>` line per recalled file. Collision behavior:
    inner digests and the outer hash are both sha256 (second-preimage
    resistant); the PATH is part of every line, so two distinct files with
    byte-identical content never collapse into one pair, and the hash
    changes whenever a path is added, removed, or its content moves. File
    order follows the recall engine's deterministic per-query order."""
    return hashlib.sha256("\n".join(
        f"{f}:{_file_digest(f)}" for f in files).encode("utf-8")).hexdigest()


def _content_unchanged(ws: Path, key: str, files: list[str]) -> bool:
    """True when this worker's last injection carried the SAME file set
    (content dedup — the recall knowledge did not move). Fail-open:
    unreadable state -> False (inject; recall must never starve a
    dispatch)."""
    try:
        state = json.loads(
            (Path(ws) / RECALL_DEDUP_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (state.get("workers") or {}).get(key) == _recall_set_hash(files)


def _record_injection(ws: Path, key: str, files: list[str]) -> None:
    """Persist the injected-set hash for the worker — plus the injected
    FILE LIST under the same key (rc7 s0a Task 0.4①: the hash alone
    cannot name the cards a later ``recall_useful`` verdict refers to;
    references_recall.harvest_feedback books the recall-ledger rows from
    this list). Telemetry — never breaks the dispatch (fail-open)."""
    try:
        path = Path(ws) / RECALL_DEDUP_STATE
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        workers = state.get("workers") or {}
        workers[key] = _recall_set_hash(files)
        files_map = state.get("files")
        if not isinstance(files_map, dict):
            files_map = {}
        files_map[key] = list(files)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema": 1, "workers": workers,
                                    "files": files_map}),
                        encoding="utf-8")
    except OSError as exc:
        warn("recall_dedup_state_write", f"{type(exc).__name__}: {exc}")


def _resolve_workspace(payload: dict) -> Path | None:
    """Delegate to hooks.lib_kunglao.resolve_workspace_canonical (#865).

    Pre-#865: hardcoded `cwd / malware-analysis-workspace` — silently
    bypassed env-manifest overrides (B2 substance CONFIRMED). The
    canonical helper reads `layout.workspace_dir` via `_env_layout` so
    the same resolution now applies here, in dispatch_gate, and in
    env_check_gate — three hooks previously drifted apart.
    """
    from _path_hygiene import load_hooks_lib
    return load_hooks_lib().resolve_workspace_canonical(payload)


def _dispatch_text(payload: dict) -> str | None:
    """Extract the dispatch description (prompt / description / task / input
    field; falls back to the first string value). Mirrors dispatch_gate."""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    for key in ("prompt", "description", "task", "input"):
        v = tool_input.get(key)
        if isinstance(v, str) and v.strip():
            return v
    for v in tool_input.values():
        if isinstance(v, str) and v.strip():
            return v
    return None


def _parse_files(stdout: str) -> tuple[str, ...]:
    """File paths from references_recall.py stdout (scored and scene formats
    both print rows as `<path> | <category> | ...`; dedup, order-preserving)."""
    files: list[str] = []
    seen: set[str] = set()
    for line in stdout.splitlines():
        line = line.strip()
        if " | " not in line:
            continue
        candidate = line.split(" | ", 1)[0].strip()
        if candidate.endswith(".md") and candidate not in seen:
            seen.add(candidate)
            files.append(candidate)
    return tuple(files)


_BATCH_QUERY_SEP = "# ==== query: "


def _run_recall_batch(queries: list[str],
                      cwd: Path | None = None) -> tuple[int, str]:
    """#194: ALL of a dispatch's recall queries in ONE child subprocess
    (`references_recall.py --queries ...`) — the layered index is parsed
    once instead of once per query. Returns (rc, stdout); any failure
    (missing script, timeout, usage error) -> (rc != 0, '')."""
    if not queries:
        return 0, ""
    cmd = [sys.executable, str(RECALL_SCRIPT), "--queries", *queries]
    if cwd is not None:
        cmd += ["--ws", str(cwd)]
    try:
        r = subprocess.run(
            cmd,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(cwd) if cwd else None, timeout=RECALL_BATCH_TIMEOUT,
        )
        return r.returncode, r.stdout or ""
    except (subprocess.SubprocessError, OSError, ValueError,
            TypeError) as exc:  # recall must NEVER block dispatch
        warn("recall_inject.batch_run", f"{type(exc).__name__}: {exc}")
        return 1, ""


def _split_batch_stdout(stdout: str, queries: list[str]) -> dict[str, str]:
    """Per-query stdout sections from a --queries batch run. Each section
    starts at its exact `# ==== query: <q>` separator line; a query with
    no section parses as empty (equivalent to no match)."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in stdout.splitlines():
        if line.startswith(_BATCH_QUERY_SEP):
            current = line[len(_BATCH_QUERY_SEP):].strip()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return {q: "\n".join(sections.get(q, [])) for q in queries}


def _recall_module():
    """The references_recall engine, loaded by explicit path once per
    process (the loader understands the hooks/scripts module split; the
    module object is memoized so repeated dispatches skip the import)."""
    global _RECALL_MODULE
    if _RECALL_MODULE is None:
        _RECALL_MODULE = load_module_by_path(
            "kunglao_references_recall", RECALL_SCRIPT)
    return _RECALL_MODULE


def _memoized_index(mod):
    """Parsed layered index, memoized per (resolved path, mtime_ns, size).
    The parse is the cost (~2.5 s CPU unloaded, 10-30 s on loaded CI-class
    runners) — it must happen once per process, never once per dispatch
    and never once per query. A stat change on the index file invalidates
    the memo (tests and live index regeneration both rely on that)."""
    path = mod.default_index_path()
    st = path.stat()
    key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    idx = _INDEX_CACHE.get(key)
    if idx is None:
        idx = mod.build_index(path)
        _INDEX_CACHE.clear()  # keep only the current generation
        _INDEX_CACHE[key] = idx
    return idx


def _inprocess_batch(queries: list[str],
                     cwd: Path | None = None) -> list[tuple[str, ...]]:
    """All of a dispatch's queries answered IN-PROCESS against the
    memoized index. Raises on any problem (missing module, unreadable
    index, stat failure) — the caller owns the fail-open ladder."""
    if not queries:
        return []
    mod = _recall_module()
    idx = _memoized_index(mod)
    entries, scenes = list(idx.entries), list(idx.scenes)
    ws = Path(cwd) if cwd is not None else None
    demotions = mod.demotion_map(ws) if ws is not None else None
    out: list[tuple[str, ...]] = []
    for q in queries:
        result = mod.recall(entries, scenes, q, demotions=demotions)
        files = tuple(result.files)
        if ws is not None and files:
            files = _utility_rerank(files, ws)
        out.append(files)
    return out


def _utility_rerank(files: tuple[str, ...], ws: Path) -> tuple[str, ...]:
    """#881 wiring 2: post-recall utility rerank — recall was pure query-match
    with no value signal; reference docs whose filename names a tool with a
    high pooled runtime utility rise, low-utility ones sink. Files naming no
    tool keep a neutral score and their original relative order (stable sort).
    FAIL_OPEN at every layer: missing/corrupt table or any error -> the
    original order — rerank must never break recall (it is guidance only)."""
    try:
        from tool_value import line_tool_hits, load_table, pooled_utilities
        table = load_table(ws)
        if not table:
            return files
        pooled = pooled_utilities(table)
        if not pooled:
            return files
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError) as exc:  # recall must NEVER block dispatch
        warn("recall_inject.utility_rerank", f"{type(exc).__name__}: {exc}")
        return files

    def score(path: str) -> float:
        best = 0.5  # neutral: no tool named in the filename
        for name in line_tool_hits(Path(path).name, pooled):
            if pooled[name]["utility"] > best:
                best = pooled[name]["utility"]
        return best

    return tuple(sorted(files, key=lambda f: -score(f)))


def recall_files(query: str, cwd: Path | None = None,
                 recall_runner=None) -> tuple[str, ...]:
    """Matched reference files for one query (empty on any failure). Public so
    siblings (failure_analysis_gate #268 item 3) reuse the same recall path.

    #881 wiring 2: when a workspace is supplied (cwd != None — the claim-dispatch
    face) and a tool-value table exists, the result is reranked by pooled tool
    utility. Callers without a workspace (failure_analysis_gate._failure_modes_recall)
    are structurally unaffected. Fail-open: no table / corrupt table / any
    error -> the original query-match order.

    #194: the runner-less path rides the in-process memoized face (one
    parse per process, no window); the batched child is only the
    fail-open fallback. An injected recall_runner keeps its exact
    per-query contract."""
    if recall_runner is None:
        return recall_files_batch([query], cwd=cwd)[0]
    try:
        rc, stdout = recall_runner(query)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # FAIL_OPEN at every layer
        warn("recall_inject.recall_runner", f"{type(exc).__name__}: {exc}")
        return ()
    if rc != 0 or not stdout:
        return ()
    files = _parse_files(stdout)
    if cwd is not None:
        files = _utility_rerank(files, Path(cwd))
    return tuple(files)


def recall_files_batch(queries: list[str], cwd: Path | None = None,
                       recall_runner=None) -> list[tuple[str, ...]]:
    """Per-query file tuples for one dispatch. Fast path: IN-PROCESS
    against the memoized layered index — the parse happens once per
    process, every later dispatch is milliseconds, and no subprocess is
    spawned (a wall-clock window around a parse is load-fragile by
    construction; the batched child's window was exactly that, and it is
    what kept the flake alive on CI-class runners). Fail-open ladder:
      - recall_runner injected (pure tests, sibling callers): delegated to
        the per-query recall_files path — one runner call per query, same
        shapes as before.
      - no runner: in-process first; if that raises for any reason, fall
        back to the batched child (`--queries`, RECALL_BATCH_TIMEOUT);
        rc != 0 or empty stdout there -> all tuples empty (no injection),
        rc stays 0, never a raise.
      - rerank: when cwd is supplied, each non-empty query result is
        utility-reranked exactly like recall_files does.
    """
    if recall_runner is not None:
        return [recall_files(q, cwd=cwd, recall_runner=recall_runner)
                for q in queries]
    try:
        return _inprocess_batch(queries, cwd)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:  # fail-open ladder: child fallback next
        warn("recall_files_batch", f"{type(exc).__name__}: {exc}")
    rc, stdout = _run_recall_batch(queries, cwd)
    if rc != 0 or not stdout:
        return [() for _ in queries]
    sections = _split_batch_stdout(stdout, queries)
    out: list[tuple[str, ...]] = []
    for q in queries:
        files = _parse_files(sections.get(q, ""))
        if cwd is not None and files:
            files = _utility_rerank(files, Path(cwd))
        out.append(files)
    return out


def _guidance(queries: list[str], files: list[str]) -> str:
    # #55 XML injection standard: the recall is INTERNAL kunglao knowledge
    # (references/_INDEX.md + the re-library), so the producer tag is
    # <kunglao-facts> — never <external-tools>. Marks, never gates:
    # rc stays 0 and the payload shape is unchanged
    # (references/contracts/xml-injection-standard.md).
    # Injection budget: one located item per file, at most MAX_INJECT_FILES
    # files / MAX_INJECT_ITEMS items, whole block <= MAX_INJECT_CHARS —
    # over-budget items are DROPPED whole, never truncated mid-item.
    query = " ".join(queries)
    items: list[str] = []
    for f in files[:MAX_INJECT_FILES]:
        items.append(_section_anchor(f, query))
        if len(items) >= MAX_INJECT_ITEMS:
            break

    def render(rows: list[str]) -> str:
        return (
            f"<kunglao-facts>\n"
            f"recall_inject: need-driven recall - query: {query}\n"
            f"Before dispatching, read: {', '.join(rows)}\n"
            f"If a range no longer matches (the file changed), re-anchor "
            f"these reference cards by heading (`rg -n '^#{{1,6}} ' <path>`) "
            f"and read the best-overlap section; if the file is gone, stop "
            f"and report the GAP - never search the tree for a substitute.\n"
            f"</kunglao-facts>"
        )

    while len(items) > 1 and len(render(items)) > MAX_INJECT_CHARS:
        items.pop()
    return render(items)


def _collect_gap_notes(ws: Path, claim_id: str) -> list[tuple[str, str]]:
    """#391 settlement gap-notes: the prior FAILED attempts of THIS unit
    (claim-keyed read face — different units are unaffected). Fail-open:
    any problem -> [] (reflection must never block dispatch)."""
    try:
        import gap_notes as _gn
        return _gn.read_notes(ws, claim_id)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError) as exc:  # reflection never blocks
        warn("gap_note_collect", f"{type(exc).__name__}: {exc}")
        return []


def _gap_note_guidance(notes: list[tuple[str, str]]) -> str:
    """#391 advisory gap-note block. The notes quote machine-recorded
    settlement signals (oracle verdict, checker sub-scores, decoy walls,
    evidence class, cost vs class reference) — context supply for a
    same-unit retry, NEVER a reward signal: the settlement matcher
    provably ignores advisory carriers."""
    inner = "\n".join(
        f'<prior-attempt-note file="{label}">\n{text}\n'
        f"</prior-attempt-note>"
        for label, text in notes)
    return (
        f'<kunglao-facts advisory="true">\n'
        f"recall_inject: settlement gap-notes (#391) - prior FAILED "
        f"attempts on this same unit.\n"
        f"ADVISORY context only: derived from machine-recorded settlement "
        f"signals; never a reward signal — the settlement matcher ignores "
        f"advisory carriers.\n"
        f"{inner}\n"
        f"</kunglao-facts>"
    )


def _trace(ws: Path, kind: str, action: str, detail: str, files: int = 0
           ) -> None:
    """#814: fail-open ≠ fail-silent — every recall path leaves a trace
    (kunglao_log emit + recall_metrics record). Telemetry must never block
    dispatch: any error is swallowed. Modules load by explicit file path
    (this hook has no scripts/ sys.path injection of its own) — #863
    Family B: via the canonical loader, fail-open wrappers unchanged."""
    try:
        mod = load_module_by_path(
            "kunglao_log_recall814", SKILL_DIR / "scripts" / "kunglao_log.py")
        mod.emit(ws, "hook:recall_inject", action, tool="Agent", detail=detail)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError, RuntimeError) as exc:
        warn("recall_inject.trace_emit", f"{type(exc).__name__}: {exc}")
    try:
        mod = load_module_by_path(
            "recall_metrics_recall814",
            SKILL_DIR / "scripts" / "recall_metrics.py")
        mod.record(ws, kind=kind, query=detail[:80], files=files,
                   reason=action)
    except (ImportError, SyntaxError, OSError, ValueError, TypeError,
            KeyError, AttributeError, RuntimeError) as exc:
        warn("recall_inject.trace_metrics", f"{type(exc).__name__}: {exc}")


def _gap_notes_for_claim(ws: Path, prompt_text: str,
                         is_claim: bool) -> list[tuple[str, str]]:
    """#391: prior gap-notes for the dispatch's unit, [] for non-claim
    dispatches and non-claim-shaped prompts."""
    if not is_claim:
        return []
    _tier, _tools, claim_id = load_hooks_lib().parse_dispatch(prompt_text)
    if not claim_id:
        return []
    return _collect_gap_notes(ws, claim_id)


def _injection_context(ws: Path, prompt_text: str, is_claim: bool,
                       queries: list[str],
                       files: list[str]) -> str | None:
    """Dedup gate + block assembly for one dispatch: the recall guidance
    plus, for same-unit retries, the #391 settlement gap-note block.

    H1a content dedup: the SAME (recall + gap-note) set for the SAME
    worker is not new knowledge — silent skip (no row, no payload).
    Gap-note files are digest-named and immutable, so a new attempt's
    note is a new set member: the retry re-dispatch re-injects. Every
    role goes through this one gate — there are no exemptions.
    """
    notes = _gap_notes_for_claim(ws, prompt_text, is_claim)
    note_labels = [label for label, _text in notes]
    if not files and not note_labels:
        _trace(ws, "no_match", "recall_skip", "no_recall_results: "
               + ",".join(queries[:3]))
        return None  # no knowledge to inject
    key = _worker_key(prompt_text)
    injected_set = files + note_labels
    if _content_unchanged(ws, key, injected_set):
        return None
    _record_injection(ws, key, injected_set)
    blocks: list[str] = []
    if files:
        blocks.append(_guidance(queries, files))
        _trace(ws, "injected", "recall_injected",
               "files:" + ",".join(files), files=len(files))
    if notes:
        blocks.append(_gap_note_guidance(notes))
        _trace(ws, "injected", "gap_notes_injected",
               "notes:" + ",".join(note_labels), files=len(note_labels))
    return "\n".join(blocks)


def evaluate(payload: dict, recall_runner=None) -> tuple[int, str, str | None]:
    """Hook decision for a PreToolUse(Agent) dispatch payload (#268/#761 J4).

    Returns (exit_code, stderr_text, additional_context_or_None):
      - (0, "", None) — not a kunglao workspace / not a claim or red-team
        dispatch / recall failed or matched nothing (FAIL_OPEN: dispatch
        proceeds)
      - (0, "", ctx)  — recall matched: guidance naming the reference files
    rc is ALWAYS 0 — this hook injects knowledge, never rejects.
    Trigger faces: claim dispatch (`[T<N> tools=...] claim C-NN`, #268) and
    red-team verification dispatch (#761 J4 — adversarial knowledge BEFORE
    the checker plans its attacks). H1a: recall is DISPATCH-SCOPED for every
    role (no exemptions), deduped by content — a repeat dispatch whose
    injected set is unchanged for that worker (runs/.recall-inject.json,
    per-worker injected-set hash) is silent; a changed set re-injects.
    #391: a same-unit retry claim dispatch additionally injects the prior
    FAILED attempts' settlement gap-notes (runs/gap-notes/<claim>/) as an
    advisory <kunglao-facts> block — context supply only, never a reward
    kind; the settlement matcher ignores advisory carriers.

    Supply default ON + demand gate: RECALL_DISABLE_ENV="KUNGLAO_RECALL"
    is a supply switch (registry default ON) — an arm declares the exact
    "0" to ablate recall for the whole session (the H2H receipt demoted
    the face; the ws5 no-L1 arm declares "0", the warm arms declare "1").
    Armed, queries derive from the dispatch question's keywords ONLY; a
    keywordless question closes the demand gate (recall_skip trace, no
    injection). Every injected item carries a fresh
    `path:L<start>~L<end>` section anchor, and the block is budget-capped
    (<= 3 files / <= 5 items / 1200 chars).
    """
    if not recall_enabled():
        # The declared ablation face (exact "0"): silent fast path, no
        # workspace or dispatch parsing.
        return 0, "", None
    ws = _resolve_workspace(payload)
    if ws is None:
        return 0, "", None
    prompt_text = _dispatch_text(payload)
    if not prompt_text:
        return 0, "", None

    is_claim = _is_claim_dispatch(prompt_text)
    is_redteam = bool(REDTEAM_RE.search(prompt_text))
    if not is_claim and not is_redteam:
        # #814: fail-open ≠ fail-silent — 留痕后放行
        _trace(ws, "skipped", "recall_skip",
               "not_a_claim_or_redteam_dispatch")
        return 0, "", None  # neither a claim nor a red-team dispatch

    # Demand gate: the question IS the query source. No extractable
    # question keywords -> no queries -> no injection (no category
    # defaults, no tier fallbacks — the retired GO_SIGNALS / WEB_QUERIES
    # expansions and "static analysis" tier fallback lived here).
    queries = queries_for_question(prompt_text)
    if not queries:
        _trace(ws, "skipped", "recall_skip",
               "demand_gate_closed_no_question_keywords")
        return 0, "", None

    files: list[str] = []
    seen: set[str] = set()
    per_query = recall_files_batch(queries, cwd=ws,
                                   recall_runner=recall_runner)
    for batch_files in per_query:
        for f in batch_files:
            if len(files) >= MAX_INJECT_FILES:
                break
            if f not in seen:
                seen.add(f)
                files.append(f)
    # H1a dedup + #391 same-unit retry gap-notes: one gate, one payload
    # (see _injection_context). Advisory context supply only — never a
    # reward kind; the settlement matcher ignores advisory carriers.
    return 0, "", _injection_context(ws, prompt_text, is_claim, queries,
                                     files)


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0

    rc, stderr_text, context = evaluate(payload)
    if stderr_text:
        print(stderr_text, file=sys.stderr)
    if context:
        # mirror dispatch_gate.py:137-142 / env_check_gate main() — the model
        # receives the recall guidance before the dispatch is processed
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": context,
            }
        }, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
