#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""#1138 task 5.3 — the learned-skill lifecycle docs contract.

Pins the worker-facing instruction surfaces (skills/kunglao-agent/
SKILL.md + skills/analysis/SKILL.md) against the spec requirements
"Authoring SHALL use the existing tool surface and staging only" and
"Retirement SHALL be evidence-triggered": the paths stated must be the
store's, authoring must target staging only through the existing
skill-create capability, promotion must be the evidence gate, and the
action space must gain no new arm (authoring is tool use inside a
chain, not a policy action).

RED anchor: the lifecycle statement does not exist on either surface
today.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import skill_store as store  # noqa: E402

ROUTER = REPO / "skills" / "kunglao-agent" / "SKILL.md"
ANALYSIS = REPO / "skills" / "analysis" / "SKILL.md"

#: the lifecycle sentence fragments every surface must carry (terse
#: contract style — each fragment is a normative claim, not prose)
_MUST_STATE = (
    "skill-create",
    ".claude/skill-staging",
    ".claude/skills",
    "two independent",
    "owner approval",
)


def test_router_skill_states_the_authoring_lifecycle():
    text = ROUTER.read_text(encoding="utf-8")
    for fragment in _MUST_STATE:
        assert fragment in text, f"router SKILL.md must state {fragment!r}"


def test_analysis_skill_states_the_authoring_lifecycle():
    text = ANALYSIS.read_text(encoding="utf-8")
    for fragment in _MUST_STATE:
        assert fragment in text, f"analysis SKILL.md must state {fragment!r}"


def test_the_stated_paths_are_the_store_homes():
    """The paths the instruction states must BE the store's two homes —
    a doc that drifts from the code is a mis-recall waiting to happen."""
    text = ROUTER.read_text(encoding="utf-8")
    assert store.STAGING_REL in text
    assert store.ACTIVE_REL in text
    assert store.STAGING_REL == ".claude/skill-staging"
    assert store.ACTIVE_REL == ".claude/skills"


def test_authoring_adds_no_policy_action():
    """The no-new-action rule: skill authoring is tool use inside a
    chain — the closed action vocabulary gains no authoring arm."""
    import action_space
    names = set(action_space.ACTIONS)
    assert len(names) == 31, "the closed vocabulary is unchanged (9+12+7+3)"
    assert not [n for n in names
                if "skill" in n or "author" in n], sorted(names)
