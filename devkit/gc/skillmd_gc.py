# devkit/gc/skillmd_gc.py — the SKILL.md diary-signal face (rc7 s0gc).
# Report-only: an issue reference (#NNN) inside a SKILL.md is the diary
# shape — the contract file carries the short contract only; the process
# narrative lives in PRs/issues (the owner's "SKILL.md is not a diary"
# ruling).
#
# Scope discipline (CI determinism): the GOVERNED surface is the
# git-tracked SKILL.md files. The machine-local `.claude/skills/` face is
# untracked — it is scanned as an environment-bound observation (reported
# with surface="local", excluded from the governed count), so local and CI
# counts stay comparable for the shrink-only ratchet.
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

#: self-dir sys.path guard (guarded APPEND — never insert(0), #671 twin
#: shadow discipline) so the bridge import resolves in every process
#: shape: script run / ratchet subprocess / test by-path load.
_gc_dir = str(Path(__file__).resolve().parent)
if _gc_dir not in sys.path:
    sys.path.append(_gc_dir)
#: #863 Family B: _common loads through the delegated by-path loader
#: (hooks/_path_hygiene, via the devkit/gc bridge — the private
#: "_gc_common" name keeps the scripts/_common twin from shadowing)
from _hooks_bridge import C  # noqa: E402  (delegated loader, see above)


LEG = "skillmd_gc"
#: the issue-reference shape (two digits or more — single-digit anchors
#: like a level-1 heading followed by a word never match)
DIARY_RE = re.compile(r"#[0-9]{2,}")
GOVERNED_PATTERNS = ("skills/**/SKILL.md",)
LOCAL_PATTERNS = (".claude/skills/**/SKILL.md",
                  ".claude/agents/**/SKILL.md")


def _expand(root: Path, pattern: str) -> list[Path]:
    if pattern.endswith("/**"):
        base = root / pattern[:-3]
        if not base.is_dir():
            return []
        return [p for p in sorted(base.rglob("SKILL.md"))
                if p.is_file() and "__pycache__" not in p.parts]
    exact = root / pattern
    if exact.is_file():
        return [exact]
    try:
        return [p for p in sorted(root.glob(pattern)) if p.is_file()]
    except (ValueError, OSError):
        return []


class SkillDiaryScan:
    """Issue-reference scan over SKILL.md contract files."""

    def __init__(self, repo: Path, tracked_only: bool = True,
                 surfaces: tuple[str, ...] | None = None,
                 local_patterns: tuple[str, ...] | None = None) -> None:
        self.repo = repo
        self.tracked_only = tracked_only
        self.governed_patterns = surfaces or GOVERNED_PATTERNS
        self.local_patterns = local_patterns if local_patterns is not None \
            else LOCAL_PATTERNS

    # ---------- public API ------------------------------------------------------

    def tracked_files(self) -> set[str]:
        """rel paths git tracks (a git-less tree tracks nothing)."""
        proc = C.git(self.repo, "ls-files", "--", "skills/")
        if proc.returncode != 0:
            return set()
        return {line.strip().replace("\\", "/")
                for line in proc.stdout.splitlines() if line.strip()}

    def findings(self) -> list[dict]:
        tracked = self.tracked_files() if self.tracked_only else None
        out: list[dict] = []
        for rel in self._candidate_files():
            if tracked is not None and rel not in tracked:
                continue
            path = self.repo / rel
            try:
                lines = path.read_text(
                    encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, 1):
                if DIARY_RE.search(line):
                    out.append({
                        "path": rel, "line": lineno,
                        "surface": "governed",
                        "evidence": line.strip()[:160],
                    })
        return out

    def local_findings(self) -> list[dict]:
        """The untracked machine-local face — observed, labeled, and never
        part of the governed count."""
        tracked = self.tracked_files() if self.tracked_only else None
        out: list[dict] = []
        for pattern in self.local_patterns:
            for path in _expand(self.repo, pattern):
                rel = path.relative_to(self.repo).as_posix()
                if tracked is not None and rel in tracked:
                    continue
                try:
                    lines = path.read_text(
                        encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                for lineno, line in enumerate(lines, 1):
                    if DIARY_RE.search(line):
                        out.append({
                            "path": rel, "line": lineno,
                            "surface": "local",
                            "evidence": line.strip()[:160],
                        })
        return out

    def summary(self) -> dict:
        governed = self.findings()
        local = self.local_findings()
        return {
            "leg": LEG, "generated": C.today(),
            "head": C.git(self.repo, "rev-parse", "HEAD").stdout.strip(),
            "counts": {"governed": len(governed), "local": len(local),
                       "total": len(governed) + len(local)},
            "candidates": governed + local,
        }

    # ---------- internals ---------------------------------------------------------

    def _candidate_files(self) -> list[str]:
        rels: list[str] = []
        for pattern in self.governed_patterns:
            for path in _expand(self.repo, pattern):
                rels.append(path.relative_to(self.repo).as_posix())
        return sorted(set(rels))


def scan(root: Path, as_json: bool) -> int:
    doc = SkillDiaryScan(root).summary()
    if as_json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    for c in doc["candidates"]:
        tag = "GOVERNED" if c["surface"] == "governed" else "local-only"
        print(f"SKILL-DIARY [{tag}]: {c['path']}:{c['line']} {c['evidence']}")
    counts = doc["counts"]
    print(f"skillmd: {counts['governed']} governed + {counts['local']} "
          f"local-only diary site(s) — report-only; the local face is "
          "untracked and environment-bound (never in the ratchet count)")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="skillmd_gc",
        description="SKILL.md diary-signal face (report-only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="report SKILL.md issue references")
    sp.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    if a.cmd == "scan":
        return scan(C.repo_root(), a.as_json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
