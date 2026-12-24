# devkit/gc/outface_gc.py — the runtime-output #NNN detection face (rc7 s0gc).
# Report-only: counts the diary signal in formal code's OUTPUT surface —
# issue references inside the strings code PRINTS, RAISES, WARNS or EMITS,
# inside argparse description/help text, and inside the message slots
# (detail/reason/message/body kwargs, (ok, reason) tuple returns,
# message-named assignments) that later reach the user's eyes.
#
# Owner ruling: formal code's output carries no diary signal — a refusal
# reason names the MECHANISM, never the ticket. Existing debt is frozen by
# the gc ratchet (shrink-only); cleanup belongs to the purge segment.
#
# Not scanned: comments and docstrings (the comment_hygiene/formal_code
# territory), schema stamps ('posterior-store/1') and protocol guards
# ('== "1"') — they are functional strings, not narration, and carry no
# issue-reference shape anyway.
from __future__ import annotations

import argparse
import ast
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

LEG = "outface_gc"
SURFACES = ("scripts", "hooks", "devkit")
#: the issue-reference shape in an output string
DIARY_RE = re.compile(r"#\d{2,}")
#: call faces that speak at runtime (Name or attribute)
OUTPUT_CALL_NAMES = frozenset({
    "print", "warn", "warning", "error", "fail", "fatal",
    "emit", "notify", "note", "info", "debug",
})
#: argparse text slots (any call)
ARGPARSE_SLOTS = frozenset({"description", "help"})
#: message slots on non-output calls / assignments / dict keys
MESSAGE_SLOTS = frozenset({
    "detail", "reason", "message", "body", "error", "err", "why", "hint",
})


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


class OutputFaceScan:
    """AST scan of the runtime-output face for issue-reference strings."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def findings(self) -> list[dict]:
        out: list[dict] = []
        for rel in _iter_py(self.root):
            text = _read(self.root / rel)
            if text is None:
                continue
            try:
                tree = ast.parse(text)
            except SyntaxError:
                continue
            lines = text.splitlines()
            for node in ast.walk(tree):
                out.extend(self._node_findings(rel, node, lines))
            out.extend(self._statement_slot_findings(rel, tree, lines))
        out.sort(key=lambda f: (f["path"], f["line"], f["face"]))
        return out

    def summary(self) -> dict:
        found = self.findings()
        by_face: dict[str, int] = {}
        for f in found:
            by_face[f["face"]] = by_face.get(f["face"], 0) + 1
        return {"leg": LEG, "generated": C.today(),
                "head": C.git(self.root, "rev-parse", "HEAD").stdout.strip(),
                "scopes": list(SURFACES),
                "counts": {"total": len(found), "by_face": by_face},
                "candidates": found}

    # ---------- faces -----------------------------------------------------------

    def _node_findings(self, rel: str, node: ast.AST,
                       lines: list[str]) -> list[dict]:
        if isinstance(node, ast.Raise):
            out: list[dict] = []
            for part in (node.exc, node.cause):
                if part is not None:
                    out.extend(self._string_sites(
                        rel, part, lines, "raise"))
            return out
        if not isinstance(node, ast.Call):
            return []
        name = self._call_name(node)
        keywords = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        out = []
        if name in OUTPUT_CALL_NAMES:
            for arg in list(node.args) + list(keywords.values()):
                out.extend(self._string_sites(rel, arg, lines, "output_call"))
        for slot in ARGPARSE_SLOTS:
            if slot in keywords:
                out.extend(self._string_sites(
                    rel, keywords[slot], lines, "argparse"))
        if name not in OUTPUT_CALL_NAMES:
            for slot, value in keywords.items():
                if slot in MESSAGE_SLOTS:
                    out.extend(self._string_sites(
                        rel, value, lines, "message_slot"))
        return out

    def _string_sites(self, rel: str, target: ast.AST, lines: list[str],
                      face: str) -> list[dict]:
        """Every string constant under `target` carrying the diary shape,
        plus the message-slot shapes only reachable through statement
        context (tuple returns, message-named assignments)."""
        out: list[dict] = []
        for sub in ast.walk(target):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) \
                    and DIARY_RE.search(sub.value):
                out.append(self._finding(rel, sub.lineno, face, sub.value,
                                         lines))
        return out

    def _finding(self, rel: str, line: int, face: str, value: str,
                 lines: list[str]) -> dict:
        raw = lines[line - 1].strip() if line <= len(lines) else value
        return {
            "path": rel, "line": line, "face": face,
            "evidence": raw[:160],
        }

    @staticmethod
    def _call_name(node: ast.Call) -> str:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id
        if isinstance(func, ast.Attribute):
            return func.attr
        return ""

    # ---------- statement-level message slots ------------------------------------

    def _statement_slot_findings(self, rel: str, tree: ast.AST,
                                 lines: list[str]) -> list[dict]:
        """The statement-level message slots: (ok, reason) tuple returns,
        message-named assignments and message dicts — shapes that reach the
        user's eyes without a print at the same line."""
        out: list[dict] = []
        for target, _slot in self.statement_slots(tree):
            for sub in ast.walk(target):
                if isinstance(sub, ast.Constant) \
                        and isinstance(sub.value, str) \
                        and DIARY_RE.search(sub.value):
                    raw = lines[sub.lineno - 1].strip() \
                        if sub.lineno <= len(lines) else sub.value
                    out.append({
                        "path": rel, "line": sub.lineno,
                        "face": "message_slot", "evidence": raw[:160],
                    })
        return out

    def statement_slots(self, tree: ast.AST) -> list[tuple[ast.AST, str]]:
        """(node, slot-name) pairs where a Return carries the (ok, reason)
        tuple convention or an assignment targets a message-named name."""
        pairs: list[tuple[ast.AST, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Return) \
                    and isinstance(node.value, ast.Tuple) \
                    and len(node.value.elts) >= 2:
                for element in node.value.elts[1:]:
                    pairs.append((element, "return_tuple"))
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    name = target.id if isinstance(target, ast.Name) else ""
                    if name in MESSAGE_SLOTS:
                        pairs.append((node.value, f"assign:{name}"))
            elif isinstance(node, ast.Dict):
                for key in node.keys:
                    if (isinstance(key, ast.Constant)
                            and isinstance(key.value, str)
                            and key.value in MESSAGE_SLOTS):
                        pairs.append((node, f"dict:{key.value}"))
        return pairs


def scan(root: Path, as_json: bool) -> int:
    dedup = OutputFaceScan(root).findings()
    by_face: dict[str, int] = {}
    for f in dedup:
        by_face[f["face"]] = by_face.get(f["face"], 0) + 1
    if as_json:
        print(json.dumps({
            "leg": LEG, "generated": C.today(),
            "head": C.git(root, "rev-parse", "HEAD").stdout.strip(),
            "scopes": list(SURFACES),
            "counts": {"total": len(dedup), "by_face": by_face},
            "candidates": dedup,
        }, ensure_ascii=False, indent=2))
        return 0
    for c in dedup:
        print(f"OUT-REF [{c['face']}]: {c['path']}:{c['line']} "
              f"{c['evidence']}")
    print(f"outface: {len(dedup)} diary-signal site(s) in the runtime-output "
          f"face ({by_face}) — report-only, ratchet shrink-only; "
          "cleanup belongs to the purge segment")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="outface_gc",
        description="runtime-output issue-reference face (report-only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="report output-face diary signals")
    sp.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    if a.cmd == "scan":
        return scan(C.repo_root(), a.as_json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
