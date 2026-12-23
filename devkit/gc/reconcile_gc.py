# devkit/gc/reconcile_gc.py — declaration <-> producer/consumer reconciliation
# (Issue 1091 —). Report-only: scans declarations and reports, with the
# evidence that failed, three mechanically decidable gaps:
#
#   event_no_producer        a declared event kind that no production emit
#                            site (emit / _emit_quiet / _append_event) carries
#   event_producer_mismatch  a declared producer file is not among the emit
#                            sites (the declaration names the wrong owner)
#   event_declared_pending   a kind declared "pending" that IS emitted
#   config_key_unread        a declared YAML leaf key that no production
#                            module names (code hardcodes another value)
#   declared_consumer_missing a declared path (mechanism entry/owner, hook
#                            wiring row, event producer) with no file on disk
#
# Limits (recorded, not silent): the emitter scan is static — a kind composed
# at runtime from non-literal, non-constant fragments is invisible; and a
# config key accessed through a dynamically built string is reported although
# a reader exists. Both directions are review candidates, never deletions.
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path

import yaml  # type: ignore  # narrow catch faces reference yaml.YAMLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common as C  # noqa: E402

LEG = "reconcile_gc"
CODE_SUBDIRS = ("scripts", "hooks", "tools")
EMIT_FUNCS = ("emit", "_emit_quiet", "_append_event")
#: YAML keys whose value names a repo-relative consumer path
PATH_KEYS = ("entry", "owner", "producer", "script")
DEFAULT_RECONCILE = {
    "taxonomy": "scripts/event_loop.py",
    "taxonomy_var": "EVENTS",
    "mechanisms": "scripts/mechanisms.yaml",
    "hook_wiring": "scripts/wire_up_settings.py",
    "hook_wiring_var": "WIRE_UP_HOOK_WIRING",
    "config_surfaces": ["docs/design/*.yaml"],
    # structural stamps: a schema declaration is validated by the reader's
    # schema gate, not by a literal key lookup — not a "read" key.
    "config_key_ignore": ["schema", "schema_version"],
}


def _cfg(root: Path) -> dict:
    declared = C.load_config(root).get("reconcile")
    merged = dict(DEFAULT_RECONCILE)
    if isinstance(declared, dict):
        merged.update({k: v for k, v in declared.items() if v is not None})
    return merged


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _code_files(root: Path) -> list[str]:
    out: list[str] = []
    for sub in CODE_SUBDIRS:
        base = root / sub
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if p.is_file() and "__pycache__" not in p.parts:
                out.append(p.relative_to(root).as_posix())
    return out


def _literal_node(node: ast.AST):
    """Read a literal AST node without executing anything."""
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Dict):
        return {_literal_node(k): _literal_node(v)
                for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.List):
        return [_literal_node(e) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_literal_node(e) for e in node.elts)
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)):
        return -node.operand.value
    raise ValueError(f"non-literal node: {type(node).__name__}")


def _literal_assign(tree: ast.Module, name: str) -> tuple[object, tuple[int, int] | None]:
    """The literal value assigned to module-level `name` + its line span."""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            targets = [node.target]
        else:
            continue
        if any(t.id == name for t in targets):
            try:
                return _literal_node(node.value), (node.lineno, node.end_lineno)
            except ValueError:
                return None, (node.lineno, node.end_lineno)
    return None, None


def _taxonomy(root: Path, rel: str, var: str) -> tuple[dict, tuple[int, int] | None]:
    text = _read(root / rel)
    if text is None:
        return {}, None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}, None
    value, span = _literal_assign(tree, var)
    return (value if isinstance(value, dict) else {}), span


def _module_constants(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            out[node.targets[0].id] = node.value.value
    return out


def _call_name(node: ast.Call) -> str:
    fn = node.func
    if isinstance(fn, ast.Attribute):
        return fn.attr
    return fn.id if isinstance(fn, ast.Name) else ""


def _call_kind_literals(node: ast.Call, constants: dict[str, str]) -> set[str]:
    """Kind strings passed to one emit-like call (literals + module constants)."""
    found: set[str] = set()
    for arg in list(node.args) + [kw.value for kw in node.keywords]:
        for sub in ast.walk(arg):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                found.add(sub.value)
            elif isinstance(sub, ast.Name) and sub.id in constants:
                found.add(constants[sub.id])
    return found


def _module_emit_sites(text: str, kinds: set[str],
                       skip_span: tuple[int, int] | None,
                       allow_fallback: bool) -> list[tuple[str, int]]:
    """(kind, line) emit sites inside one module. `allow_fallback` accepts a
    module-level kind literal in a module that emits (the dict-driven
    emitter shape)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    constants = _module_constants(tree)
    out: list[tuple[str, int]] = []
    has_emit = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or _call_name(node) not in EMIT_FUNCS:
            continue
        has_emit = True
        if skip_span and skip_span[0] <= node.lineno <= skip_span[1]:
            continue
        for kind in _call_kind_literals(node, constants) & kinds:
            out.append((kind, node.lineno))
    if has_emit and allow_fallback:
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and node.value in kinds):
                out.append((node.value, node.lineno))
    return out


def _emit_sites(root: Path, rels: list[str], kinds: set[str],
                skip_rel: str, skip_span: tuple[int, int] | None) -> dict[str, list]:
    """kind -> [(rel, line)] for emit-like calls across the code surface."""
    sites: dict[str, list] = {k: [] for k in kinds}
    for rel in rels:
        text = _read(root / rel)
        if text is None:
            continue
        found = _module_emit_sites(
            text, kinds,
            skip_span if rel == skip_rel else None,
            allow_fallback=rel != skip_rel)
        for kind, line in found:
            sites[kind].append((rel, line))
    for kind in sites:
        sites[kind] = sorted(set(sites[kind]))
    return sites


def _event_findings(root: Path, cfg: dict, notes: list[str]) -> list[dict]:
    taxonomy_rel = str(cfg["taxonomy"])
    events, span = _taxonomy(root, taxonomy_rel, str(cfg["taxonomy_var"]))
    if not events:
        notes.append(f"warn: no {cfg['taxonomy_var']} table readable in "
                     f"{taxonomy_rel} — event reconciliation skipped")
        return []
    kinds = set(events)
    rels = _code_files(root)
    sites = _emit_sites(root, rels, kinds, taxonomy_rel, span)
    out: list[dict] = []
    for kind in sorted(events):
        spec = events.get(kind) if isinstance(events.get(kind), dict) else {}
        producer = str(spec.get("producer") or "")
        here = sites.get(kind) or []
        if not here:
            out.append({
                "class": "event_no_producer", "tier": "SUSPECT",
                "path": taxonomy_rel, "line": None, "symbol": kind,
                "evidence": f"declared producer: {producer or '(none)'}; "
                            "no production emit site",
            })
        elif producer.startswith("pending"):
            out.append({
                "class": "event_declared_pending", "tier": "SUSPECT",
                "path": taxonomy_rel, "line": None, "symbol": kind,
                "evidence": f"declared pending, but emitted at {here[0][0]}:"
                            f"{here[0][1]}",
            })
        elif producer not in {rel for rel, _ in here}:
            shown = ", ".join(f"{rel}:{line}" for rel, line in here[:3])
            out.append({
                "class": "event_producer_mismatch", "tier": "SUSPECT",
                "path": taxonomy_rel, "line": None, "symbol": kind,
                "evidence": f"declared producer {producer or '(none)'}; "
                            f"emit site(s): {shown}",
            })
    producers = sorted({str((events[k] or {}).get("producer") or "")
                        for k in events if isinstance(events[k], dict)})
    for producer in producers:
        if "/" in producer and producer.endswith(".py") \
                and not (root / producer).is_file():
            out.append({
                "class": "declared_consumer_missing", "tier": "CONFIRMED",
                "path": taxonomy_rel, "line": None, "symbol": producer,
                "evidence": f"event producer file {producer} does not exist",
            })
    return out


def _yaml_line(text: str, needle: str) -> int | None:
    pattern = re.compile(rf"^\s*{re.escape(needle)}\s*:")
    for lineno, line in enumerate(text.splitlines(), 1):
        if pattern.match(line):
            return lineno
    return None


def _leaf_paths(doc, prefix: tuple[str, ...] = ()):
    if isinstance(doc, dict):
        for key, value in doc.items():
            yield from _leaf_paths(value, prefix + (str(key),))
    elif isinstance(doc, list):
        for value in doc:
            yield from _leaf_paths(value, prefix)
    elif prefix:
        yield prefix, doc


def _config_findings(root: Path, cfg: dict, notes: list[str]) -> tuple[list[dict], int]:
    patterns = cfg.get("config_surfaces") or []
    if not isinstance(patterns, list):
        return [], 0
    ignore = {str(k) for k in (cfg.get("config_key_ignore") or [])}
    blob = "\n".join(_read(root / rel) or "" for rel in _code_files(root))
    out: list[dict] = []
    scanned = 0
    for pattern in patterns:
        if not isinstance(pattern, str):
            continue
        try:
            paths = sorted(root.glob(pattern))
        except (ValueError, OSError):
            continue
        for path in paths:
            if not path.is_file() or path.suffix not in (".yaml", ".yml"):
                continue
            text = _read(path)
            if text is None:
                continue
            try:
                doc = yaml.safe_load(text)
            except (yaml.YAMLError, RecursionError) as exc:
                # unreadable declaration
                notes.append(f"warn: {path.relative_to(root).as_posix()} "
                             f"unparseable ({type(exc).__name__}) — skipped")
                continue
            scanned += 1
            rel = path.relative_to(root).as_posix()
            for parts, value in _leaf_paths(doc):
                leaf = parts[-1]
                if leaf in ignore:
                    continue
                if re.search(rf"\b{re.escape(leaf)}\b", blob):
                    continue
                out.append({
                    "class": "config_key_unread", "tier": "SUSPECT",
                    "path": rel, "line": _yaml_line(text, leaf),
                    "symbol": ".".join(parts),
                    "evidence": f"declared value {value!r}; no production "
                                f"module names the key {leaf!r}",
                })
    return out, scanned


def _mechanism_findings(root: Path, cfg: dict, notes: list[str]) -> list[dict]:
    rel = str(cfg["mechanisms"])
    text = _read(root / rel)
    if text is None:
        return []
    try:
        doc = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as exc:
        # unreadable declaration
        notes.append(f"warn: {rel} unparseable ({type(exc).__name__}) — skipped")
        return []
    out: list[dict] = []
    for entry in (doc or {}).get("mechanisms") or []:
        if not isinstance(entry, dict):
            continue
        for key in PATH_KEYS:
            value = entry.get(key)
            if not (isinstance(value, str) and "/" in value):
                continue
            if (root / value).is_file():
                continue
            out.append({
                "class": "declared_consumer_missing", "tier": "CONFIRMED",
                "path": rel, "line": _yaml_line(text, key),
                "symbol": f"{entry.get('name')}.{key}",
                "evidence": f"{key}: {value} does not exist",
            })
    return out


def _hook_wiring_findings(root: Path, cfg: dict) -> list[dict]:
    rel = str(cfg["hook_wiring"])
    text = _read(root / rel)
    if text is None:
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    value, _span = _literal_assign(tree, str(cfg["hook_wiring_var"]))
    if not isinstance(value, (list, tuple)):
        return []
    out: list[dict] = []
    for row in value:
        if not (isinstance(row, tuple) and len(row) >= 3):
            continue
        name = str(row[2])
        if (root / "hooks" / name).is_file():
            continue
        out.append({
            "class": "declared_consumer_missing", "tier": "CONFIRMED",
            "path": rel, "line": None, "symbol": name,
            "evidence": f"hook wiring row names hooks/{name} (missing)",
        })
    return out


def scan(root: Path, as_json: bool) -> int:
    cfg = _cfg(root)
    notes: list[str] = []
    candidates: list[dict] = []
    candidates.extend(_event_findings(root, cfg, notes))
    config_cands, config_files = _config_findings(root, cfg, notes)
    candidates.extend(config_cands)
    candidates.extend(_mechanism_findings(root, cfg, notes))
    candidates.extend(_hook_wiring_findings(root, cfg))
    candidates.sort(key=lambda c: (c["class"], c["path"], c["line"] or 0,
                                   c["symbol"]))
    counts: dict[str, int] = {}
    for cand in candidates:
        counts[cand["class"]] = counts.get(cand["class"], 0) + 1
    counts["total"] = len(candidates)
    head = C.git(root, "rev-parse", "HEAD").stdout.strip()
    if as_json:
        print(json.dumps({
            "leg": LEG, "generated": C.today(), "head": head,
            "scanned": {"code_files": len(_code_files(root)),
                        "config_files": config_files},
            "candidates": candidates, "counts": counts,
        }, indent=2))
        for note in notes:
            print(note, file=sys.stderr)
        return 0
    for cand in candidates:
        where = cand["path"] + (f":{cand['line']}" if cand["line"] else "")
        print(f"{cand['class'].upper()}: {where} {cand['symbol']} "
              f"({cand['evidence']})")
    for note in notes:
        print(note, file=sys.stderr)
    print(f"reconcile: {counts['total']} candidate(s) — "
          "report-only, no changes made")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="reconcile_gc",
        description="declaration <-> producer/consumer reconciliation "
                    "(report-only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("scan", help="report reconciliation gaps; writes nothing")
    sp.add_argument("--json", action="store_true", dest="as_json")
    a = p.parse_args(argv)
    if a.cmd == "scan":
        return scan(C.repo_root(), a.as_json)
    return 2


if __name__ == "__main__":
    sys.exit(main())
