# -*- coding: utf-8 -*-
"""tests/test_gc_code_leg_dispatch.py — the CLI-face witness (rc7 s0gc).

The owner finding: code leg's unwired-module verdicts misreport the CLI
tool face (trajectory_query / bench_* / eval_* class) — modules carrying
a __main__ entry point that the discovery catalog (tools/_INDEX.yaml,
tools/_INDEX.ext.yaml) registers are agent-dispatchable by construction
(Gate 9's discovery face), so the catalog row is a dispatch witness for
exactly that class. Non-CLI modules keep the stricter Issue-1091
semantics: a catalog row alone never clears them.

Also pins: a stale GitNexus index yields an explicit re-index
recommendation (safe path) on the report.
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "devkit" / "gc"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


code_gc = _load_module("gc_code_under_test", HARNESS / "code_gc.py")


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, env=env, check=check)


def _write(repo: Path, rel: str, text: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _new_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "dev")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    return repo


def _scan(repo: Path) -> dict:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    proc = subprocess.run(
        [sys.executable, str(HARNESS / "code_gc.py"), "scan", "--json"],
        cwd=str(repo), capture_output=True, text=True, env=env, timeout=300)
    assert proc.returncode == 0, proc.stderr[-1500:]
    return json.loads(proc.stdout)


def _committed(repo: Path) -> None:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "tree")


def _witness_surface(repo: Path) -> None:
    """The minimal dispatch face the tmp repo needs (the CI/devkit runner
    row keeps the harness's own surfaces non-empty)."""
    _write(repo, ".github/workflows/ci.yml", "run: devkit/gc/code_gc.py scan\n")


def test_cli_tool_with_discovery_row_is_wired(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    _witness_surface(repo)
    _write(repo, "scripts/query_cli.py",
           "def main() -> int:\n    return 0\n\n"
           'if __name__ == "__main__":\n    raise SystemExit(main())\n')
    _write(repo, "tools/_INDEX.ext.yaml",
           'ext:\n  - name: "query_cli"\n    source: "scripts/query_cli.py"\n'
           '    usage: "python scripts/query_cli.py"\n'
           '    description: "query_cli.py - the query CLI."\n')
    _committed(repo)
    doc = _scan(repo)
    suspects = [c for c in doc["candidates"]
                if c["class"] == "orphan_module"]
    assert suspects == [], suspects


def test_non_cli_module_with_discovery_row_stays_suspect(tmp_path: Path) -> None:
    """Without a __main__ guard the catalog row is registration evidence
    only (the Issue-1091 rule) — the module stays SUSPECT."""
    repo = _new_repo(tmp_path)
    _witness_surface(repo)
    _write(repo, "scripts/library_mod.py", "def helper() -> int:\n    return 1\n")
    _write(repo, "tools/_INDEX.ext.yaml",
           'ext:\n  - name: "library_mod"\n    source: "scripts/library_mod.py"\n'
           '    usage: "import library_mod"\n'
           '    description: "library_mod.py - imported helper."\n')
    _committed(repo)
    doc = _scan(repo)
    suspects = [c for c in doc["candidates"] if c["class"] == "orphan_module"]
    assert [c["path"] for c in suspects] == ["scripts/library_mod.py"], suspects


def test_cli_tool_without_discovery_row_stays_suspect(tmp_path: Path) -> None:
    repo = _new_repo(tmp_path)
    _witness_surface(repo)
    _write(repo, "scripts/lost_cli.py",
           'def main() -> int:\n    return 0\n\n'
           'if __name__ == "__main__":\n    raise SystemExit(main())\n')
    _committed(repo)
    doc = _scan(repo)
    suspects = [c for c in doc["candidates"] if c["class"] == "orphan_module"]
    assert [c["path"] for c in suspects] == ["scripts/lost_cli.py"], suspects


def test_stale_index_carries_reindex_recommendation(tmp_path: Path) -> None:
    """A stale index must produce the explicit safe-path recommendation —
    the owner asked for the prompt, never for a silent stale verdict."""
    repo = _new_repo(tmp_path)
    _witness_surface(repo)
    _write(repo, "scripts/subject.py",
           "def witnessed() -> int:\n    return 0\n")
    _write(repo, "scripts/wire.py", "witnessed()\n")
    _write(repo, ".gitnexus/meta.json",
           json.dumps({"lastCommit": "0" * 40}))
    _committed(repo)
    doc = _scan(repo)
    notes = (doc.get("notes") or []) + [doc.get("index", {}).get("label", "")]
    blob = json.dumps(doc) + "\n".join(notes)
    assert "re-index" in blob.lower(), blob[:800]
    assert "--skip-agents-md" in blob, blob[:800]
