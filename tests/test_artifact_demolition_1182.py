# -*- coding: utf-8 -*-
"""Removal guard for the process-artifact sweep and the dead-seed finish.

The demolition program deletes process artifacts (audit records,
matrices, completed plans, retired specs) rather than keeping them in
the tree, and finishes the gc dead-seed table so it names existing
files only. These pins prove the removal is complete and harmless:

1. every deleted path is absent;
2. no live surface, registry, index pin or manifest still names one;
3. the retained statusline hook keeps its registrations and is not a
   dead seed;
4. the shipped gc seed table resolves entirely to files on disk.
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()

# Paths removed by the sweep. Kept as full paths: the existence pin and
# the reference scan both key on them.
DELETED_PATHS = [
    "docs/agent-tooling-matrix.md",
    "docs/v0.1.3-milestone-issues.md",
    "docs/distill-wave2-tool-gap.md",
    "docs/architecture/rl-closing-program-plan.md",
    "docs/architecture/rl-value-experiment-plan.md",
    "docs/architecture/wiring-census.md",
    "docs/design/1104-terminal-trigger-breaks.md",
    "docs/design/expert-v2-crosswalk.md",
    "docs/design/kunglao-closeout-plan.md",
    "docs/design/external-smdp-phase-b.md",
    "references/contracts/rubrics/llm-verdict-scorer-rubric.md",
    "tools/auxiliary/audit_legacy_proven.py",
    "tests/test_audit_legacy_proven.py",
    "tests/test_audit_traceability.py",
]

# Tokens that must not survive in a live surface. The CLI/tool appears in
# both identifier and registry-name spellings.
DELETED_TOKENS = [
    "agent-tooling-matrix",
    "v0.1.3-milestone-issues",
    "distill-wave2-tool-gap",
    "rl-closing-program-plan",
    "rl-value-experiment-plan",
    "wiring-census",
    "1104-terminal-trigger-breaks",
    "expert-v2-crosswalk",
    "kunglao-closeout-plan",
    "external-smdp-phase-b",
    "llm-verdict-scorer-rubric",
    "audit_legacy_proven",
    "audit-legacy-proven",
]

# Live surfaces: code, docs, registries, manifests, teaching surfaces.
# openspec/ is the archived change record and CHANGELOG is release
# history; both state the past by design and are exempt.
LIVE_DIRS = [
    "scripts", "hooks", "tools", "devkit", "references", "agents",
    "skills", "templates", "docs", "specs", "tests", ".github",
]
LIVE_FILES = [
    "README.md", "SKILL.md", "AGENTS.md", "pyproject.toml",
    "release-manifest.yaml", "deploy-manifest.yaml", "conftest.py",
]
SCAN_SUFFIXES = (".py", ".md", ".yaml", ".yml", ".json", ".toml", ".ini", ".tmpl")

RETAINED_HOOK = "hooks/heartbeat_touch.py"
HOOK_REGISTRATIONS = [
    "scripts/wire_up_settings.py",
    "scripts/hook_activation.py",
    "scripts/mechanisms.yaml",
    "scripts/hooks_selfcheck.py",
]


def test_deleted_paths_are_absent() -> None:
    present = [rel for rel in DELETED_PATHS if (ROOT / rel).exists()]
    assert not present, f"process artifacts still in the tree: {present}"


def _live_files() -> list[Path]:
    files: list[Path] = []
    for rel in LIVE_FILES:
        p = ROOT / rel
        if p.is_file():
            files.append(p)
    for d in LIVE_DIRS:
        base = ROOT / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix in SCAN_SUFFIXES:
                files.append(p)
    return files


def test_no_live_surface_names_a_deleted_artifact() -> None:
    hits: list[str] = []
    for p in _live_files():
        if p.resolve() == SELF:
            continue  # this guard carries the tokens as its fixture
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for token in DELETED_TOKENS:
                if token in line:
                    hits.append(
                        f"{p.relative_to(ROOT).as_posix()}:{lineno}: "
                        f"{token}: {line.strip()[:120]}")
                    break
    assert not hits, "live references to deleted artifacts:\n" + "\n".join(hits)


def test_tools_registry_drops_the_deleted_cli() -> None:
    data = yaml.safe_load((ROOT / "tools" / "_INDEX.yaml").read_text(encoding="utf-8"))
    names = [str(t.get("name", "")) for t in data.get("tools", [])]
    assert "audit-legacy-proven" not in names, names
    sources = " ".join(str(t) for t in data.get("tools", []))
    assert "audit_legacy_proven" not in sources


def test_manifests_and_reference_pins_drop_the_deleted_paths() -> None:
    release = (ROOT / "release-manifest.yaml").read_text(encoding="utf-8")
    deploy = (ROOT / "deploy-manifest.yaml").read_text(encoding="utf-8")
    pins = (ROOT / "references" / "_INDEX.yaml").read_text(encoding="utf-8")
    for rel in DELETED_PATHS:
        assert rel not in release, f"release manifest still lists {rel}"
        assert rel not in deploy, f"deploy manifest still lists {rel}"
        assert rel not in pins, f"references pins still list {rel}"


def test_retained_hook_keeps_registrations() -> None:
    assert (ROOT / RETAINED_HOOK).is_file(), "retained statusline hook vanished"
    for rel in HOOK_REGISTRATIONS:
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "heartbeat_touch" in text, f"{rel} lost the hook registration"


def _seed_paths() -> list[str]:
    cfg = yaml.safe_load(
        (ROOT / "devkit" / "gc" / "config.yaml").read_text(encoding="utf-8"))
    code = (cfg or {}).get("code") or {}
    return [str(s) for s in (code.get("dead_seeds") or [])]


def test_gc_seed_table_names_existing_files_only() -> None:
    missing = [rel for rel in _seed_paths() if not (ROOT / rel).is_file()]
    assert not missing, f"dead_seeds names absent files: {missing}"


def test_gc_seed_table_does_not_name_the_retained_hook() -> None:
    seeds = _seed_paths()
    assert RETAINED_HOOK not in seeds, seeds
