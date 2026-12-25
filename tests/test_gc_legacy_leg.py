# -*- coding: utf-8 -*-
"""tests/test_gc_legacy_leg.py — the legacy-content census leg (rc7 s0gc).

Two faces:
  * fixture face — tier classification is mechanical and unit-tested on a
    tmp repo (live consumption / dead entry / vocabulary reference);
  * recall face — the census must hit every site the 2026-12-24 dual-surface
    audit already confirmed by hand (the census mechanizes that judgment;
    a site the leg misses is a RULE BUG, never a hand-patched report).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS = ROOT / "devkit" / "gc"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


legacy_gc = _load_module("gc_legacy_under_test", HARNESS / "legacy_gc.py")


# ---------- fixture face ------------------------------------------------------

def _write(repo: Path, rel: str, text: str) -> Path:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _census(repo: Path) -> list[dict]:
    return legacy_gc.LegacyCensus(repo).findings()


def test_live_consumption_assignment_with_consumer(tmp_path: Path) -> None:
    """A LEGACY_* constant that other code READS is live-path consumption."""
    repo = tmp_path
    _write(repo, "scripts/lane_a.py",
           'DEFAULT_LEGACY = "malware"\n')
    _write(repo, "scripts/lane_b.py",
           "from lane_a import DEFAULT_LEGACY\n"
           "def pick(v):\n"
           "    if v != DEFAULT_LEGACY:\n"
           "        return v\n"
           "    return DEFAULT_LEGACY\n")
    findings = _census(repo)
    hits = [f for f in findings if f["path"] == "scripts/lane_a.py"]
    assert hits, findings
    assert hits[0]["tier"] == "live_path"


def test_dead_entry_when_registry_name_absent_from_dispatch(tmp_path: Path) -> None:
    """An entry inside a LEGACY_* registry whose name no dispatch/production
    surface mentions is a dead-entry candidate, not live consumption."""
    repo = tmp_path
    _write(repo, "scripts/actors.py",
           "ACTORS = frozenset({\n"
           "    'live_worker',\n"
           "    'gone_face',  # legacy rows only - no live emitter\n"
           "})\n"
           "def ok(a):\n"
           "    return a in ACTORS\n")
    _write(repo, "scripts/production.py",
           "def run():\n"
           "    emit(actor='live_worker')\n")
    findings = _census(repo)
    dead = [f for f in findings
            if f["tier"] == "dead_entry" and f["symbol"] == "gone_face"]
    assert dead, findings
    assert dead[0]["path"] == "scripts/actors.py"


def test_vocabulary_reference_in_comment(tmp_path: Path) -> None:
    """A legacy/retire mention that lives only in a comment is a vocabulary
    reference — reported, never deleted automatically."""
    repo = tmp_path
    _write(repo, "tools/note.py",
           "# The retired whitelist (29 frozen names) is retired - the\n"
           "# tolerated set is empty.\n"
           "def run():\n    return 1\n")
    findings = _census(repo)
    vocab = [f for f in findings
             if f["tier"] == "vocabulary" and f["path"] == "tools/note.py"]
    assert vocab, findings


def test_retire_vocabulary_function_flagged(tmp_path: Path) -> None:
    repo = tmp_path
    _write(repo, "scripts/ledger.py",
           "def retire_legacy_rows(ws):\n    return ws\n")
    findings = _census(repo)
    hits = [f for f in findings
            if f["tier"] == "live_path" and "retire" in str(f["symbol"])]
    assert hits, findings


def test_negative_no_false_positive_on_normal_words(tmp_path: Path) -> None:
    """'allegory'/'legacys' substrings and ordinary code must not match."""
    repo = tmp_path
    _write(repo, "scripts/plain.py",
           "def allegory():\n    return 1\n"
           "FLAG = 'legal_edge'\n"
           "def run():\n    return allegory() and FLAG\n")
    findings = _census(repo)
    assert [f for f in findings if f["path"] == "scripts/plain.py"] == []


def test_scan_cli_writes_nothing_and_exits_zero(tmp_path: Path, capsys) -> None:
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    # the CLI contract rides the --no-semgrep fast path: the full-tree
    # semgrep face is load-dependent (4min idle, >20min on a loaded dev
    # box) and is pinned at fixture scale by test_gc_semgrep_rules.py —
    # same doctrine as the observe path, which also runs --no-semgrep
    proc = subprocess.run(
        [sys.executable, str(HARNESS / "legacy_gc.py"), "scan", "--json",
         "--no-semgrep"],
        cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=900)
    assert proc.returncode == 0, proc.stderr[-2000:]
    doc = json.loads(proc.stdout)
    assert doc["leg"] == "legacy_gc"
    assert doc["counts"]["total"] == len(doc["candidates"])
    assert isinstance(doc["counts"]["live_path"], int)


# ---------- recall face: the 2026-12-24 census pins --------------------------

#: the dual-surface audit's confirmed sites (path, tier the census must give).
#: Tier freedom: a pin may also be reported on an adjacent line of the same
#: statement/docstring block, so matching is by file + tier-class coverage.
RECALL_PINS = (
    # rc7 s0c: the purge removed the confirmed sites in lane_spec /
    # lane_profile / toolchain — the census now confirms their residual
    # vocabulary tier (the honest record of the retired design)
    ("scripts/lane_spec.py", "vocabulary"),
    ("scripts/lane_profile.py", "vocabulary"),
    ("scripts/toolchain.py", "vocabulary"),
    ("scripts/oracle_runner.py", "live_path"),
    ("scripts/oracle_runner.py", "vocabulary"),
    ("scripts/kunglao-init.py", "vocabulary"),
    ("scripts/consolidate_ledgers.py", "live_path"),
    ("scripts/kunglao_log.py", "live_path"),
    ("scripts/kunglao_log.py", "dead_entry"),
    ("hooks/dispatch_gate.py", "live_path"),
    ("hooks/dispatch_gate.py", "vocabulary"),
    ("tools/validate_index.py", "vocabulary"),
    # rc7 s0c: the tick-unit vocabulary the census learned (the stale-
    # verify threshold's *_TICKS policy constants + the "tick unit" prose)
    ("scripts/liveness_policy.py", "live_path"),
    ("scripts/convergence_check.py", "vocabulary"),
)


def test_recall_pins_all_hit() -> None:
    findings = legacy_gc.LegacyCensus(ROOT).findings()
    by_path: dict[str, set[str]] = {}
    for f in findings:
        by_path.setdefault(f["path"], set()).add(f["tier"])
    missed = [pin for pin in RECALL_PINS
              if pin[1] not in by_path.get(pin[0], set())]
    assert not missed, f"census missed confirmed sites: {missed}"


def test_scan_is_report_only(tmp_path: Path) -> None:
    """The leg writes, moves and deletes nothing — its CLI has no apply face."""
    repo = tmp_path
    _write(repo, "scripts/x.py", "LEGACY_MAP = {'a': 1}\n")
    before = {p: p.read_bytes() for p in repo.rglob("*.py")}
    legacy_gc.LegacyCensus(repo).findings()
    after = {p: p.read_bytes() for p in repo.rglob("*.py")}
    assert before == after
