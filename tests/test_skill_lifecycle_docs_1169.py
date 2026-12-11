# -*- coding: utf-8 -*-
"""Worker-facing skill lifecycle instruction and context budget.

The worker brief must teach both halves of the loop: consult an active
workspace skill when a procedure-shaped step matches (the cue gate is
the mechanical backstop), and author a missing procedure through the
skill-create capability into staging only. The brief addition is held to
the context-budget ratchet, so it must be paid for by compression
elsewhere. The skill contract text states the workspace-scoped promotion
criterion (no cross-workspace pooling).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import context_budget  # noqa: E402

WORKER = REPO / "agents" / "kunglao-worker.md"
ROUTER = REPO / "skills" / "kunglao-agent" / "SKILL.md"
ANALYSIS = REPO / "skills" / "analysis" / "SKILL.md"
CARD = REPO / "references" / "orchestration" / "skill-lifecycle.md"


def test_worker_brief_teaches_skill_use_and_authoring():
    text = WORKER.read_text(encoding="utf-8")
    for fragment in (".claude/skills", "Skill", "skill_create.py",
                     ".claude/skill-staging", "cue"):
        assert fragment in text, f"worker brief must name {fragment!r}"


def test_worker_brief_names_the_gate_as_the_backstop():
    text = WORKER.read_text(encoding="utf-8")
    assert "cue gate" in text


def test_worker_brief_stays_under_the_context_budget_ratchet():
    m = context_budget.measure()
    assert m["total_bytes"] <= context_budget.WS1_STANDING_TOTAL_BYTES, (
        f"context budget grew: {m['total_bytes']}B > "
        f"{context_budget.WS1_STANDING_TOTAL_BYTES}B")


def test_contract_text_states_the_workspace_scope():
    for path in (ROUTER, ANALYSIS, CARD):
        text = path.read_text(encoding="utf-8").lower()
        assert "distinct workspaces" not in text, path
        assert ("same workspace" in text or "this workspace" in text), path


def test_contract_text_keeps_the_owner_approval_boundary():
    for path in (ROUTER, ANALYSIS, CARD):
        text = path.read_text(encoding="utf-8")
        assert "owner approval" in text, path


def test_card_documents_the_usage_and_authoring_faces():
    text = CARD.read_text(encoding="utf-8")
    for fragment in ("skill_cue_gate.py", "skill_create.py",
                     "skill-outcome/1", "owner_approval"):
        assert fragment in text, f"lifecycle card must document {fragment!r}"
