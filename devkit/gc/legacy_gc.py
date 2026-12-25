# devkit/gc/legacy_gc.py — the legacy-content census leg (rc7 s0gc).
# Report-only: the census NOMINATES sites; it writes, moves and deletes
# nothing. It mechanizes the 2026-12-24 dual-surface audit's judgment:
# every legacy-vocabulary site is graded into one of three tiers so the
# purge segment (s0c/s0d) consumes a ranked list, not a keyword dump.
#
# Tiers (mechanical, AST + tokenize based):
#   live_path    the vocabulary participates in runtime control flow: a
#                legacy-prefixed identifier defined or read, a retired-era
#                literal ("legacy" / "v0" / "x/N") driving a value, a
#                retire/migrate-named callable, or a legacy-word runtime
#                string in executable position.
#   dead_entry   an element of a registry whose own line carries the
#                no-live-emitter comment shape, or an element of a
#                legacy-prefixed registry that no dispatch/production
#                surface names.
#   vocabulary   the mention lives only in a comment or docstring — the
#                record of why a design is retired; review-and-delete
#                territory, never an automatic cut.
#
# Recall contract: the leg must hit every site the audit already confirmed
# by hand (tests/test_gc_legacy_leg.py RECALL_PINS); a site it misses is a
# rule bug — fix the rules, never hand-patch the report.
from __future__ import annotations

import argparse
import ast
import io
import json
import re
import shutil
import subprocess
import sys
import tokenize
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

LEG = "legacy_gc"
SURFACES = ("scripts", "hooks", "tools")
#: identifiers carrying the legacy segment (DEFAULT_LEGACY, LEGACY_ACTORS,
#: _legacy_candidate_support, legacyEra) — start-or-underscore bounded so
#: plain words (legal_edge, allegory) never match.
LEGACY_NAME_RE = re.compile(r"(?:^|_)legacy", re.IGNORECASE)
#: retired-era literals only — "v1" is the live protocol and is NOT census
#: vocabulary (precision rule recorded in the batch handoff).
ERA_VALUE_RE = re.compile(r"^(?:legacy|v0|x/\d+)$", re.IGNORECASE)
#: callable names that ARE the legacy machinery (retire/migrate vocabulary)
MACHINE_NAME_RE = re.compile(r"(?:retire|migrat)", re.IGNORECASE)
#: the retired tick UNIT (rc7 s0c 漏报案例: the stale-verify threshold
#: rode wall-clock multiples named *_TICKS and "N ticks" prose that no
#: legacy/migrate word contains). Identifier face: names ENDING in the
#: unit suffix; prose face: the threshold phrasing. The LIVE tick faces
#: (the loop cadence, cadence_advisor.ticks_since_eval) name a COUNT of
#: scheduling cycles, not a wall-clock multiple — they never end in
#: bare TICKS. Precision line: the UNIT-bearing declarations are the
#: ALL-CAPS policy constants (VERIFY_STALE_TICKS, PREMISE_EXPIRY_TICKS);
#: camelCase/locals (max_ticks, stall_ticks, ticks_since_eval) are COUNT
#: faces of loop cycles — live mechanics, not the retired unit.
TICKS_NAME_RE = re.compile(r"^[A-Z_0-9]*TICKS$")
TICKS_PROSE_RE = re.compile(
    r"\bin ticks\b|\bper tick\b|\btick unit\b|\bticks away\b", re.IGNORECASE)
#: prose vocabulary for comments/docstrings/strings
PROSE_RE = re.compile(
    r"\b(?:legacy|retire[sd]?|retirement|migrat(?:e|es|ed|ion|ions)|"
    r"deprecated)\b", re.IGNORECASE)
#: the dead-entry comment shapes (the no-live-emitter family)
DEAD_COMMENT_RE = re.compile(
    r"\b(?:legacy rows|no live emitter|retired|dead entry)\b", re.IGNORECASE)
TIER_RANK = {"live_path": 0, "dead_entry": 1, "vocabulary": 2,
             "semgrep_hit": 3}


class SemgrepObserver:
    """Structural legacy-pattern observer over the census surfaces.

    Deviation posture (recorded): the engine is a dev dependency — when it
    is absent or fails, the observer reports the degradation loudly
    ("semgrep unavailable ...") and yields zero findings; the leg stays
    report-only and NEVER turns red on tool absence."""

    RULES_PATH = Path(__file__).resolve().parent / "semgrep-rules" / \
        "legacy-patterns.yaml"
    #: the full-tree semgrep face measured ~4min on an idle box; a loaded
    #: dev machine runs hotter, so the cap stays generous
    TIMEOUT = 1200
    SCOPES = SURFACES

    def __init__(self, root: Path, rules: Path | None = None) -> None:
        self.root = root
        self.rules = rules or self.RULES_PATH

    def engine_command(self) -> list[str] | None:
        exe = shutil.which("semgrep")
        if exe:
            return [exe]
        return None

    def engine_available(self, cmd: list[str] | None = None) -> tuple[bool, str]:
        cmd = cmd or self.engine_command()
        if cmd is None:
            return False, "semgrep binary not on PATH (dev dependency; " \
                          "run `uv sync` to install)"
        try:
            probe = subprocess.run(cmd + ["--version"], capture_output=True,
                                   text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return False, f"semgrep probe failed: {type(exc).__name__}"
        if probe.returncode != 0:
            return False, f"semgrep probe rc={probe.returncode}"
        return True, ""

    def run(self) -> tuple[list[dict], list[str]]:
        """(findings, notes) — findings carry tier 'semgrep_hit'."""
        cmd = self.engine_command()
        if cmd is None:
            return [], ["note: semgrep unavailable — binary not on PATH "
                        "(dev dependency; run `uv sync` to install); the "
                        "structural rule pack did not run (degraded, "
                        "report-only)"]
        ok, why = self.engine_available(cmd=cmd)
        if not ok:
            return [], [f"note: semgrep unavailable — {why}; the structural "
                        "rule pack did not run (degraded, report-only)"]
        if not self.rules.is_file():
            return [], [f"note: semgrep rule pack missing: {self.rules}"]
        scopes = [s for s in self.SCOPES if (self.root / s).is_dir()]
        if not scopes:
            return [], ["note: semgrep found no census surface on this tree"]
        try:
            proc = subprocess.run(
                [*cmd, "--json", "--config", str(self.rules), *scopes],
                cwd=str(self.root), capture_output=True, text=True,
                timeout=self.TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return [], [f"note: semgrep run failed ({type(exc).__name__}: "
                        f"{exc}) — degraded, report-only"]
        try:
            doc = json.loads(proc.stdout or "{}")
        except ValueError:
            return [], ["note: semgrep emitted no usable JSON — degraded"]
        findings: list[dict] = []
        for result in doc.get("results") or []:
            check_id = str(result.get("check_id") or "")
            # the engine suffixes ids with the file that declared the rule
            rule = check_id.split(".")[-1] if "." in check_id else check_id
            path = str(result.get("path") or "").replace("\\", "/")
            start = result.get("start") or {}
            findings.append({
                "path": path, "line": int(start.get("line") or 0),
                "symbol": rule, "tier": "semgrep_hit",
                "evidence": str((result.get("extra") or {}).get("message")
                                or rule)[:160],
            })
        notes = [f"note: semgrep rule pack ran ({len(findings)} hit(s), "
                 f"rules={self.rules.name})"]
        return findings, notes


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _iter_py(root: Path) -> list[str]:
    out = []
    for sub in SURFACES:
        base = root / sub
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if p.is_file() and "__pycache__" not in p.parts:
                out.append(p.relative_to(root).as_posix())
    return out


def _walk_source(root: Path, sub: str, suffixes: tuple[str, ...]) -> list[str]:
    out = []
    base = root / sub
    if not base.is_dir():
        return out
    for suffix in suffixes:
        for p in sorted(base.rglob(f"*{suffix}")):
            if p.is_file() and "__pycache__" not in p.parts:
                out.append(p.relative_to(root).as_posix())
    return out


def _tokens_from_text(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_-]+", text))


class LegacyCensus:
    """Three-tier census of legacy vocabulary over scripts/ hooks/ tools/."""

    #: dispatch/production token surfaces — an entry named here is REACHED
    #: (the dispatch-surface-liveness rule). The text surfaces are the
    #: dispatch face: wiring, mechanisms, agent/skill teaching, registries.
    DISPATCH_TEXT_SURFACES = (
        ("scripts", (".yaml", ".yml")),
        ("agents", (".md",)),
        ("skills", (".md", ".yaml")),
        ("tools", (".yaml",)),
        (".github/workflows", (".yml", ".yaml")),
    )

    def __init__(self, root: Path) -> None:
        self.root = root
        self._dispatch_tokens: set[str] | None = None
        self._lines: dict[str, list[str]] = {}

    # ---------- public API -----------------------------------------------------

    def findings(self) -> list[dict]:
        rels = _iter_py(self.root)
        texts = {rel: (_read(self.root / rel) or "") for rel in rels}
        self._lines = {rel: text.splitlines() for rel, text in texts.items()}
        trees: dict[str, ast.Module | None] = {}
        for rel, text in texts.items():
            try:
                trees[rel] = ast.parse(text)
            except SyntaxError:
                trees[rel] = None
        names_index = self._name_index(trees)
        out: list[dict] = []
        for rel in rels:
            tree = trees.get(rel)
            if tree is None:
                continue
            docstrings = self._docstring_nodes(tree)
            out.extend(self._prose_face(rel, texts[rel]))
            out.extend(self._docstring_face(rel, tree))
            out.extend(self._node_face(rel, tree, docstrings))
            out.extend(self._registry_face(rel, tree, names_index))
        best: dict[tuple[str, int, str], dict] = {}
        for f in out:
            key = (f["path"], f["line"], f["symbol"])
            held = best.get(key)
            if held is None or TIER_RANK.get(f["tier"], 3) < TIER_RANK.get(
                    held["tier"], 3):
                best[key] = f
        return sorted(best.values(),
                      key=lambda f: (f["path"], f["line"], f["symbol"]))

    def summary(self) -> dict:
        found = self.findings()
        counts = {"total": len(found)}
        for tier in ("live_path", "dead_entry", "vocabulary"):
            counts[tier] = sum(1 for f in found if f["tier"] == tier)
        return {"leg": LEG, "generated": C.today(),
                "head": C.git(self.root, "rev-parse", "HEAD").stdout.strip(),
                "scopes": list(SURFACES),
                "counts": counts, "candidates": found}

    # ---------- faces -----------------------------------------------------------

    def _prose_face(self, rel: str, text: str) -> list[dict]:
        """Comment mentions: the vocabulary tier."""
        out: list[dict] = []
        stream = io.BytesIO(text.encode("utf-8"))
        try:
            for tok in tokenize.tokenize(stream.readline):
                if tok.type == tokenize.COMMENT \
                    and (PROSE_RE.search(tok.string)
                         or TICKS_PROSE_RE.search(tok.string)):
                    out.append({
                        "path": rel, "line": tok.start[0], "symbol": "comment",
                        "tier": "vocabulary",
                        "evidence": tok.string.strip()[:160],
                    })
        except (tokenize.TokenError, IndentationError, SyntaxError):
            pass
        return out

    def _docstring_face(self, rel: str, tree: ast.AST) -> list[dict]:
        """Docstring mentions: the vocabulary tier (comments are covered by
        the prose face; docstrings need the AST face)."""
        out: list[dict] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.ClassDef,
                                     ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            body = getattr(node, "body", [])
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                    and (PROSE_RE.search(body[0].value.value)
                         or TICKS_PROSE_RE.search(body[0].value.value))):
                out.append({
                    "path": rel, "line": body[0].lineno, "symbol": "docstring",
                    "tier": "vocabulary",
                    "evidence": body[0].value.value.strip()[:160],
                })
        return out

    def _node_face(self, rel: str, tree: ast.AST,
                   docstrings: set[int]) -> list[dict]:
        out: list[dict] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and MACHINE_NAME_RE.search(node.name):
                out.append({
                    "path": rel, "line": node.lineno, "symbol": node.name,
                    "tier": "live_path",
                    "evidence": f"legacy-machinery callable: {node.name}",
                })
            elif isinstance(node, ast.Name) \
                    and (LEGACY_NAME_RE.search(node.id)
                         or TICKS_NAME_RE.search(node.id)):
                out.append({
                    "path": rel, "line": node.lineno, "symbol": node.id,
                    "tier": "live_path",
                    "evidence": f"legacy-prefixed identifier: {node.id}",
                })
            elif isinstance(node, ast.Attribute) \
                    and LEGACY_NAME_RE.search(node.attr):
                out.append({
                    "path": rel, "line": node.lineno, "symbol": node.attr,
                    "tier": "live_path",
                    "evidence": f"legacy-prefixed member: {node.attr}",
                })
            elif isinstance(node, ast.Constant) \
                    and isinstance(node.value, str) \
                    and id(node) not in docstrings:
                value = node.value.strip()
                if ERA_VALUE_RE.fullmatch(value):
                    out.append({
                        "path": rel, "line": node.lineno, "symbol": value,
                        "tier": "live_path",
                        "evidence": f"retired-era literal: {value!r}",
                    })
                elif PROSE_RE.search(node.value):
                    out.append({
                        "path": rel, "line": node.lineno, "symbol": "string",
                        "tier": "live_path",
                        "evidence": "legacy-word runtime string: "
                                    f"{node.value.strip()[:140]}",
                    })
        return out

    def _registry_face(self, rel: str, tree: ast.AST,
                       names_index: dict[str, set[str]]) -> list[dict]:
        """Two dead-entry rules:
        (a) any quoted element whose own line carries the no-live-emitter
            comment shape;
        (b) elements of a legacy-prefixed registry with no dispatch or
            cross-module token (dead-registry-entry shape)."""
        out: list[dict] = []
        lines = self._lines.get(rel, [])
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) \
                    and isinstance(node.value, str) \
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",
                                     node.value.strip()):
                line_no = node.lineno
                if line_no <= len(lines):
                    line = lines[line_no - 1]
                    if "#" in line and DEAD_COMMENT_RE.search(line):
                        out.append({
                            "path": rel, "line": line_no,
                            "symbol": node.value.strip(),
                            "tier": "dead_entry",
                            "evidence": "registry element carries a "
                                        "no-live-emitter comment",
                        })
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets
                           if isinstance(t, ast.Name)]
                if not any(LEGACY_NAME_RE.search(n) for n in targets):
                    continue
                for elem in self._collection_strings(node.value):
                    users = names_index.get(elem, set())
                    if any(u != rel for u in users) \
                            or elem in self.dispatch_tokens():
                        continue
                    out.append({
                        "path": rel, "line": node.lineno, "symbol": elem,
                        "tier": "dead_entry",
                        "evidence": "element of a legacy-prefixed registry "
                                    f"with no dispatch token ({elem})",
                    })
        return out

    # ---------- helpers -----------------------------------------------------------

    @staticmethod
    def _docstring_nodes(tree: ast.AST) -> set[int]:
        """id() of the string constants that ARE docstrings — the vocabulary
        tier owns them; the executable-string face must skip them."""
        out: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                body = getattr(node, "body", [])
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    out.add(id(body[0].value))
        return out

    @staticmethod
    def _name_index(trees: dict[str, ast.AST | None]) -> dict[str, set[str]]:
        index: dict[str, set[str]] = {}
        for rel, tree in trees.items():
            if tree is None:
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Name):
                    index.setdefault(node.id, set()).add(rel)
                elif isinstance(node, ast.Attribute):
                    index.setdefault(node.attr, set()).add(rel)
        return index

    def _collection_strings(self, value: ast.AST) -> list[str]:
        out: list[str] = []
        for node in ast.walk(value):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",
                                     node.value.strip()):
                out.append(node.value.strip())
        return out

    def dispatch_tokens(self) -> set[str]:
        if self._dispatch_tokens is not None:
            return self._dispatch_tokens
        tokens: set[str] = set()
        for sub, suffixes in self.DISPATCH_TEXT_SURFACES:
            for rel in _walk_source(self.root, sub, suffixes):
                text = _read(self.root / rel)
                if text:
                    tokens.update(_tokens_from_text(text))
        self._dispatch_tokens = tokens
        return tokens


def scan(root: Path, as_json: bool, use_semgrep: bool = True) -> int:
    census = LegacyCensus(root)
    doc = census.summary()
    notes: list[str] = []
    if use_semgrep:
        hits, notes = SemgrepObserver(root).run()
    else:
        hits = []
        notes = ["note: semgrep skipped by --no-semgrep (fast observation "
                 "path) — structural rule pack did not run"]
    doc["candidates"].extend(hits)
    doc["counts"]["total"] += len(hits)
    doc["counts"]["semgrep_hit"] = len(hits)
    doc["semgrep_notes"] = notes
    if as_json:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0
    for c in doc["candidates"]:
        print(f"CENSUS [{c['tier']}]: {c['path']}:{c['line']} "
              f"{c['symbol']} ({c['evidence']})")
    for note in notes:
        print(note, file=sys.stderr)
    counts = doc["counts"]
    print(f"legacy: {counts['total']} site(s) — live_path={counts['live_path']} "
          f"dead_entry={counts['dead_entry']} "
          f"vocabulary={counts['vocabulary']} "
          f"semgrep_hit={counts['semgrep_hit']} — report-only, "
          "nothing is removed")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="legacy_gc",
        description="legacy-content census, three tiers (report-only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="report the legacy census; writes nothing")
    sp.add_argument("--json", action="store_true", dest="as_json")
    sp.add_argument("--no-semgrep", action="store_true", dest="no_semgrep",
                    help="skip the structural rule pack (fast observation path)")
    a = p.parse_args(argv)
    if a.cmd == "scan":
        return scan(C.repo_root(), a.as_json, use_semgrep=not a.no_semgrep)
    return 2


if __name__ == "__main__":
    sys.exit(main())
