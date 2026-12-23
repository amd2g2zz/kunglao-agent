# devkit/gc/semantic_gc.py — semantic-staleness census (Issue 1091 —).
# Report-only and deliberately NOT a keyword deleter: the declared terms only
# NOMINATE lines. A line carrying a prohibition / negative-ruling marker is
# classified "prohibition" and kept — deleting by keyword would erase the
# record of why a design is forbidden. Unmarked mentions become
# stale-suspect REVIEW candidates with a review-only disposition; there is
# no apply path and nothing is ever removed.
#
# Limits (recorded): classification is line-local — a prohibition stated in a
# section heading or a neighbouring paragraph is not inherited, so its lines
# can still appear as review candidates. The error direction is safe: an
# unmarked negative ruling can be reviewed, never removed automatically.
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

LEG = "semantic_gc"
DEFAULT_TERMS = ("ε-greedy", "critic")
DEFAULT_SURFACES = ("docs/**/*.md", "scripts/**/*.py", "agents/*.md")
#: negative-ruling signals. Any one on the line keeps it, whatever the term.
PROHIBITION_MARKERS = (
    "no critic", "not a critic", "not its critic", "not the critic",
    "不加", "不训", "禁止", "出局", "对照", "不具备", "只活在实验面", "冻结",
    "frozen", "control group", "control arm", "is a control",
    "not a product", "不是产品", "never", "banned", "forbidden",
    "rejected", "retired", "superseded", "out of scope", "do not",
    "don't", "不得", "不要", "零新模型",
)


def _term_re(term: str) -> re.Pattern:
    """Whole-token match for ASCII terms: `critic` must not hit `critical`."""
    body = r"\s+".join(re.escape(part) for part in term.split())
    if re.match(r"^\w", term):
        body = r"(?<![A-Za-z0-9_])" + body
    if re.search(r"\w$", term):
        body += r"(?![A-Za-z0-9_])"
    return re.compile(body, re.IGNORECASE)


def _surfaces(root: Path, patterns: list[str]) -> list[str]:
    out: set[str] = set()
    for pattern in patterns:
        try:
            for path in root.glob(pattern):
                if path.is_file() and "__pycache__" not in path.parts:
                    out.add(path.relative_to(root).as_posix())
        except (ValueError, OSError):
            continue
    return sorted(out)


def _classify(line: str) -> tuple[str, str]:
    low = line.lower()
    for marker in PROHIBITION_MARKERS:
        if marker in low:
            return "prohibition", marker
    return "stale-suspect", ""


def scan(root: Path, as_json: bool) -> int:
    cfg = C.load_config(root).get("semantic") or {}
    terms = cfg.get("terms")
    if not (isinstance(terms, list) and terms
            and all(isinstance(t, str) and t for t in terms)):
        terms = list(DEFAULT_TERMS)
    patterns = cfg.get("surfaces")
    if not (isinstance(patterns, list) and patterns
            and all(isinstance(s, str) and s for s in patterns)):
        patterns = list(DEFAULT_SURFACES)
    matchers = [(term, _term_re(term)) for term in terms]
    candidates: list[dict] = []
    kept: list[dict] = []
    seen: set[tuple[str, int, str]] = set()
    files = _surfaces(root, patterns)
    for rel in files:
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for term, matcher in matchers:
                if not matcher.search(line):
                    continue
                key = (rel, lineno, term)
                if key in seen:
                    continue
                seen.add(key)
                classification, marker = _classify(line)
                if classification == "prohibition":
                    kept.append({
                        "path": rel, "line": lineno, "term": term,
                        "classification": classification, "marker": marker,
                        "evidence": line.strip()[:160],
                    })
                else:
                    candidates.append({
                        "class": "stale_mention", "tier": "SUSPECT",
                        "path": rel, "line": lineno, "symbol": term,
                        "disposition": "review only (report-only; no removal path)",
                        "evidence": f"no prohibition marker on the line: "
                                    f"{line.strip()[:140]}",
                    })
    counts = {
        "hits": len(kept) + len(candidates),
        "prohibition": len(kept),
        "stale_suspect": len(candidates),
    }
    head = C.git(root, "rev-parse", "HEAD").stdout.strip()
    if as_json:
        print(json.dumps({
            "leg": LEG, "generated": C.today(), "head": head,
            "terms": list(terms), "scanned_files": len(files),
            "counts": counts, "candidates": candidates, "kept": kept,
        }, ensure_ascii=False, indent=2))
        return 0
    for entry in kept:
        print(f"KEEP (prohibition): {entry['path']}:{entry['line']} "
              f"[{entry['term']}] marker={entry['marker']!r}")
    for cand in candidates:
        print(f"REVIEW (stale-suspect, report-only): {cand['path']}:"
              f"{cand['line']} [{cand['symbol']}]")
    print(f"semantic: {counts['prohibition']} prohibition line(s) kept, "
          f"{counts['stale_suspect']} review candidate(s) — report-only, "
          "nothing is removed")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="semantic_gc",
        description="semantic-staleness census (report-only; never deletes)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="report stale-term mentions; writes nothing")
    sp.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    if a.cmd == "scan":
        return scan(C.repo_root(), a.as_json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
