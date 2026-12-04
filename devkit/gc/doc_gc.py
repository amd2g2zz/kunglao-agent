# devkit/gc/doc_gc.py — the doc-rot sweep leg (demolition round v1).
# Report-only: scans the markdown faces for references to faces that no
# longer exist in the tree, and emits file:line candidates with a
# disposition hint. Never edits anything.
#
# The deleted-face vocabulary is EXPORTED MECHANICALLY (no hand-written
# name list lives in this file):
#   1. every *.py path git history records as deleted whose file is also
#      absent from the current tree -> its stem is a token;
#   2. for the most recently deleted of those, the last-content blobs are
#      mined for top-level def/class names, UPPER_SNAKE constants and
#      quoted string literals — the identifiers a surviving document can
#      still name;
#   3. phrase tokens: multi-word literals from those blobs (the retired
#      topology's own wording, e.g. cron-loop operating phrases).
# Seed discipline: the demolition ruling's seeds (heartbeat_tick /
# loop_scheduler / TICK_GATE / the stale loop-engineering sections) must
# surface as candidates; a seed the scanner misses is a RULE BUG — fix the
# export/scan rules, never hand-patch the report.
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

LEG = "doc_gc"
SCAN_PATTERNS = ("references/**/*.md", "docs/**/*.md", "*.md", "skills/**/*.md")
#: content mining is bounded: the N most recently deleted files are mined
#: for symbols/literals (full-history blobs would be unbounded).
MINE_CAP = 60
MIN_SYMBOL_LEN = 6
MIN_LITERAL_LEN = 8

_DEF_RE = re.compile(
    r"^(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]{%d,})" % (MIN_SYMBOL_LEN - 1),
    re.M)
_CONST_RE = re.compile(
    r"^([A-Z][A-Z0-9_]{%d,})\s*=" % (MIN_SYMBOL_LEN - 1), re.M)
_STR_RE = re.compile(
    r'["\']([A-Za-z0-9_/. :<>-]{%d,})["\']' % (MIN_LITERAL_LEN - 1))
_WORD_PATH_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_-]*\.py)\b")


def _deleted_py_paths(root: Path) -> list[str]:
    """Every *.py path git history deleted AND the current tree lacks.
    Mechanically exported from history — no hand-written list."""
    seen: set[str] = set()
    r = C.git(root, "log", "--diff-filter=D", "--name-only",
              "--format=", "--", "*.py")
    for line in (r.stdout or "").splitlines():
        rel = line.strip().replace("\\", "/")
        if rel.endswith(".py") and rel and not (root / rel).is_file():
            seen.add(rel)
    return sorted(seen)


def _last_blob(root: Path, rel: str) -> str:
    """The last content blob of a deleted file (the deletion commit's
    parent version)."""
    r = C.git(root, "log", "--diff-filter=D", "--format=%H", "-n", "1",
              "--", rel)
    sha = (r.stdout or "").strip()
    if not sha:
        return ""
    parent = C.git(root, "rev-parse", f"{sha}~1")
    psha = (parent.stdout or "").strip()
    if not psha:
        return ""
    return (C.git(root, "show", f"{psha}:{rel}").stdout or "")


def _mine_tokens(root: Path, deleted: list[str]) -> dict[str, set[str]]:
    """token class -> the set of tokens mined from deleted-file blobs."""
    stems: set[str] = set()
    symbols: set[str] = set()
    literals: set[str] = set()
    # stems are collected over the FULL deletion list (cheap, and the
    # seed contract depends on them); blob mining stays capped
    for rel in deleted:
        stem = Path(rel).stem
        if len(stem) >= MIN_SYMBOL_LEN or "_" in stem:
            stems.add(stem)
    for rel in deleted[-MINE_CAP:]:
        blob = _last_blob(root, rel)
        if not blob:
            continue
        symbols.update(m.group(1) for m in _DEF_RE.finditer(blob))
        symbols.update(m.group(1) for m in _CONST_RE.finditer(blob))
        literals.update(m.group(1).strip() for m in _STR_RE.finditer(blob))
    # a bare single English word ('sequence', 'byte-exact') is not a
    # face reference — literals must carry composite structure (a
    # separator or snake_case) or be long enough to be a phrase
    literals = {s for s in literals
                if s and not s.endswith(".py")
                and (len(s) >= 14 or re.search(r"[_. /]", s)
                     and len(s) >= MIN_LITERAL_LEN + 2)}
    return {"stems": stems, "symbols": symbols, "literals": literals}


def _alive_vocabulary(root: Path) -> set[str]:
    """Every def/class/constant/string-literal token and file/dir stem that
    exists in the CURRENT tree — a token still defined/used by live code,
    or naming a live file, is not a deleted-face reference. Mechanical
    exclusion (no hand list): anything alive is not rot."""
    alive: set[str] = set()
    for base in ("scripts", "hooks", "tools", "devkit"):
        for p in (root / base).rglob("*.py"):
            if "__pycache__" in p.parts:
                continue
            try:
                blob = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            alive.update(m.group(1) for m in _DEF_RE.finditer(blob))
            alive.update(m.group(1) for m in _CONST_RE.finditer(blob))
            # string literals are deliberately NOT absorbed: a live
            # module's quoted mention of a deleted face is itself a
            # demolition target (the word-table strings die with the
            # ruling), so it must not exempt the token
    for p in root.rglob("*"):
        if "__pycache__" in p.parts:
            continue  # orphan .pyc of deleted sources is demolition debris
        if p.is_file():
            if p.suffix == ".pyc":
                continue  # never a liveness witness
            alive.add(p.stem)
        elif p.is_dir() and p.name not in (".git", "__pycache__", ".venv"):
            alive.add(p.name)
    return alive


def _scan_files(root: Path) -> list[Path]:
    out: set[Path] = set()
    for pattern in SCAN_PATTERNS:
        for p in root.glob(pattern):
            if p.is_file() and p.suffix == ".md":
                out.add(p)
    return sorted(out)


def _line_hits(line: str, tokens: dict[str, set[str]]) -> list[tuple[str, str]]:
    """(kind, token) hits on one line, longest-token-wins per kind with
    substring tokens folded into their longer winners."""
    hits: list[tuple[str, str]] = []
    for m in _WORD_PATH_RE.finditer(line):
        stem = Path(m.group(1)).stem
        if stem in tokens["stems"]:
            hits.append(("deleted-stem", m.group(1)))
    low = line.lower()
    for tok in tokens["symbols"]:
        if tok.lower() in low:
            hits.append(("symbol", tok))
    for tok in tokens["literals"]:
        if tok.lower() in low:
            hits.append(("literal", tok))
    # longest-token-wins per kind: fold substring noise
    winners: list[tuple[str, str]] = []
    for kind, tok in sorted(hits, key=lambda h: -len(h[1])):
        if any(k == kind and (t.lower() in tok.lower()) for k, t in winners):
            continue
        winners.append((kind, tok))
    return winners


def scan(root: Path, as_json: bool = False) -> int:
    deleted = _deleted_py_paths(root)
    tokens = _mine_tokens(root, deleted)
    alive = _alive_vocabulary(root)
    # the mechanical exclusion: a token the live tree still defines, uses
    # or names is not a deleted-face reference
    for klass in ("stems", "symbols", "literals"):
        tokens[klass] = {tok for tok in tokens[klass] if tok not in alive}
    candidates: list[dict] = []
    scanned = 0
    for path in _scan_files(root):
        scanned += 1
        try:
            lines = path.read_text(
                encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        rel = path.relative_to(root).as_posix()
        agg: dict[tuple[str, str], dict] = {}
        for lineno, line in enumerate(lines, 1):
            for kind, tok in _line_hits(line, tokens):
                key = (kind, tok)
                entry = agg.setdefault(key, {"first_line": lineno,
                                             "lines": 0})
                entry["lines"] += 1
        for (kind, tok), entry in sorted(agg.items(),
                                         key=lambda kv: kv[1]["first_line"]):
            candidates.append({
                "path": rel, "line": entry["first_line"],
                "lines": entry["lines"], "token": tok, "kind": kind,
                "disposition": "repaint to the event-loop face, or "
                               "delete the section (the referenced "
                               "face no longer exists)",
            })
    if as_json:
        head = C.git(root, "rev-parse", "HEAD").stdout.strip()
        print(json.dumps({
            "leg": LEG, "generated": C.today(), "head": head,
            "scanned_files": scanned,
            "deleted_face_tokens": {
                "stems": len(tokens["stems"]),
                "symbols": len(tokens["symbols"]),
                "literals": len(tokens["literals"]),
            },
            "candidates": candidates,
            "counts": {"candidates": len(candidates)},
        }, ensure_ascii=False, indent=2))
        return 0
    for c in candidates:
        print(f"DOC-ROT: {c['path']}:{c['line']} [{c['kind']}] {c['token']!r}")
    print(f"doc_gc: {len(candidates)} candidate(s) over {scanned} file(s); "
          f"deleted-face tokens: stems={len(tokens['stems'])} "
          f"symbols={len(tokens['symbols'])} literals={len(tokens['literals'])}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="doc_gc — the doc-rot sweep leg (deleted-face references)")
    p.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    return scan(C.repo_root(), a.as_json)


if __name__ == "__main__":
    sys.exit(main())
