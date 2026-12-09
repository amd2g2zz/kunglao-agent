#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_rollout_worker_topology_1135.py — chain-decision-execution-binding: the single-worker
execution topology (openspec rollout-worker-topology).

The owner ruling (2026-12-05) the change implements:
  - ONE analysis worker: `kunglao-worker` executes EVERY rollout chain — the
    five stage-specialist analysis agents (floss-filter / ghidra-light /
    go-symbols / pefile-signature / web-re-worker) exist only as method
    playbooks under `references/methods/`, never as dispatchable agents.
  - Method guidance lives as playbooks indexed by `references/methods/_INDEX.md`
    (family → playbook routing); the worker's plan SHALL name the playbook its
    chain's method family selects, and one chain SHALL follow one family (a
    different approach mid-chain is a NEW chain — a new decision — never a
    fork inside the current one).
  - Role agents (kunglao-redteam / kunglao-settler / kunglao-init-worker /
    verdict-scorer) remain available only at their own protocol gates, never
    for claim execution.

Router/gate retirement is pinned by test_route_capability.py +
test_specialist_gate.py; the ROLE_DISPATCH roster mirror and its fail-closed
drift check are pinned by test_claudemd_handbook_920.py. This file pins the
roster + playbook surfaces themselves.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
AGENTS_DIR = ROOT / "agents"
METHODS_DIR = ROOT / "references" / "methods"
METHODS_INDEX = METHODS_DIR / "_INDEX.md"

#: the single executor + the four gate-only role agents (spec: the roster)
ROSTER = ("kunglao-worker", "kunglao-redteam", "kunglao-settler",
          "kunglao-init-worker", "verdict-scorer")
ROLE_AGENTS = ("kunglao-redteam", "kunglao-settler", "kunglao-init-worker",
               "verdict-scorer")

#: the retired specialists — analysis agents NO MORE; method playbooks only
RETIRED_SPECIALISTS = ("floss-filter", "ghidra-light", "go-symbols",
                       "pefile-signature", "web-re-worker")

#: the closed family vocabulary the plan's playbook pick addresses
FAMILIES_REGISTRY = ROOT / "scripts" / "method_families.yaml"


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"\A---\s*\n(.*?)\n---", text, re.DOTALL)
    assert m, f"{path.name}: no frontmatter"
    data = yaml.safe_load(m.group(1))
    assert isinstance(data, dict), path.name
    return data


# ------------------------------------------------- one analysis worker

def test_agents_roster_is_the_single_worker_plus_role_agents():
    """The roster: kunglao-worker + the four gate-only role agents — nothing
    else. No stage-specialist analysis agent exists or is dispatched."""
    stems = {p.stem for p in AGENTS_DIR.glob("*.md")}
    assert stems == set(ROSTER), (
        f"agents/ drifted: {sorted(stems ^ set(ROSTER))} — the single-worker "
        f"topology allows exactly {sorted(ROSTER)}")


def test_no_specialist_analysis_agent_remains_in_agents():
    for name in RETIRED_SPECIALISTS:
        assert not (AGENTS_DIR / f"{name}.md").exists(), (
            f"agents/{name}.md must not exist — the specialist is a "
            f"references/methods/ playbook, never a dispatchable agent")


# ------------------------------------------------- the playbooks

def test_the_five_playbooks_live_under_methods():
    """The retired specialists' method guidance moved VERBATIM: each playbook
    keeps its frontmatter (name) and the contract markers Gate 6 lints."""
    for name in RETIRED_SPECIALISTS:
        p = METHODS_DIR / f"{name}.md"
        assert p.is_file(), f"missing playbook: {p}"
        fm = _frontmatter(p)
        assert fm.get("name") == name, p.name
        text = p.read_text(encoding="utf-8")
        for marker in ("<!-- contract: plan-to-execute -->",
                       "<!-- contract: status-sync -->",
                       "<!-- contract: tool-discovery -->"):
            assert marker in text, f"{p.name}: lost contract marker {marker}"


def test_methods_index_maps_families_to_playbooks():
    """`references/methods/_INDEX.md` is the playbook index: every playbook is
    routed, and the index keys the mapping on the closed family registry
    (scripts/method_families.yaml) — the worker's family pick resolves to a
    playbook through THIS file."""
    text = METHODS_INDEX.read_text(encoding="utf-8")
    for name in RETIRED_SPECIALISTS:
        assert name in text, f"_INDEX.md does not name playbook {name}"
    families = yaml.safe_load(
        FAMILIES_REGISTRY.read_text(encoding="utf-8"))["families"]
    tokens = {f["token"] for f in families}
    assert tokens, "the family registry is empty"
    # every playbook row routes at least one registered family token
    for row in re.findall(r"^\| `[^`]+` \|([^|]+)\|", text, re.M):
        routed = {t for t in tokens if t in row}
        assert routed, (
            f"_INDEX.md playbook row routes no registered family: {row!r}")


# ------------------------------------------------- the executor contract

def test_worker_is_the_rollout_chain_executor():
    """kunglao-worker is THE rollout-chain executor: it reads the chain's
    claim + method family from the decision/relay, picks the playbook its
    family names through the methods index, and its plan names that playbook.
    One chain = one family; a different approach is a NEW chain (a new
    decision), never a fork inside the current one."""
    text = (AGENTS_DIR / "kunglao-worker.md").read_text(encoding="utf-8")
    assert "rollout-chain executor" in text.lower(), (
        "kunglao-worker.md must name itself THE rollout-chain executor")
    assert "references/methods/" in text, (
        "kunglao-worker.md must point at the methods/ playbook index")
    assert "playbook" in text.lower(), (
        "kunglao-worker.md must carry the family→playbook pick face")
    assert "one chain" in text.lower() and "one family" in text.lower(), (
        "kunglao-worker.md must state the one-chain-one-family rule")
    assert "new chain" in text.lower(), (
        "kunglao-worker.md must route a different approach to a new chain, "
        "never a mid-chain fork")


def test_worker_keeps_the_maker_and_files_contract():
    """The topology change is executional, not epistemic: the worker stays
    the MAKER (never a checker) and MUST write files (worker-status first,
    facts immediately, artifacts declared)."""
    text = (AGENTS_DIR / "kunglao-worker.md").read_text(encoding="utf-8")
    assert "MAKER" in text and "CHECKER" in text
    assert "worker-status" in text and "facts/" in text
    fm = _frontmatter(AGENTS_DIR / "kunglao-worker.md")
    assert "rollout-chain executor" in str(fm.get("description", "")).lower()


def test_role_agents_stay_gate_only():
    """The four role agents remain dispatchable AT THEIR OWN GATES (verify /
    settle / init / verdict) and no role agent claims claim-execution."""
    worker = (AGENTS_DIR / "kunglao-worker.md").read_text(encoding="utf-8")
    assert "role agent" in worker.lower(), (
        "kunglao-worker.md must state role agents are gate-only")
    for name in ROLE_AGENTS:
        assert (AGENTS_DIR / f"{name}.md").is_file(), (
            f"role agent must stay in the roster: {name}")
