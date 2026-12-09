# -*- coding: utf-8 -*-
"""Issue 1136 — docs-contract tests: the skill surface states the rollout-chain
contract in the code's own vocabulary.

rc4 shipped the chain mechanism (decide_chain / the ACTION_SPACE step
actions / the Stop-gate completion requirement) without stating it on
the production instruction surface — the exact drift this module pins
shut. The checker compares the shipped skill texts against the
constants imported from the enforcing code, so a vocabulary change
there (schema bump, action rename, member removal) reddens here until
the surface names the new term.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from event_loop import ACTION_SPACE, CHAIN_DECISION_SCHEMA  # noqa: E402

SKILL_MAIN = ROOT / "skills" / "kunglao-agent" / "SKILL.md"
SKILL_ANALYSIS = ROOT / "skills" / "analysis" / "SKILL.md"

#: the cold-start source marker `chain_decision` records when the family
#: draw falls back to the registered vocabulary (scripts/event_loop.py).
COLD_REGISTRY = "cold_registry"

#: the prior-chain evidence field every chain-decision row carries.
PRIOR_CHAINS = "prior_chains"


def check(text_main: str, text_analysis: str) -> list[str]:
    """Chain-vocabulary terms the instruction surface is missing.

    Empty = the surface names the same schema, action members and
    consumption step as the enforcing code. Pure: takes texts, returns
    names — callers decide what to assert.
    """
    missing: list[str] = []
    for term in (CHAIN_DECISION_SCHEMA, PRIOR_CHAINS, COLD_REGISTRY):
        if term not in text_main:
            missing.append(term)
    for member in ACTION_SPACE:
        if not re.search(rf"\b{re.escape(member)}\b", text_main):
            missing.append(member)
    if "chain_decision" not in text_analysis:
        missing.append("chain_decision (analysis consumption)")
    return missing


def test_instruction_surface_names_chain_vocabulary() -> None:
    """The shipped skills state the chain contract in the code's own
    vocabulary (the rc4 drift: mechanism shipped, surface silent)."""
    # Arrange
    text_main = SKILL_MAIN.read_text(encoding="utf-8")
    text_analysis = SKILL_ANALYSIS.read_text(encoding="utf-8")
    # Act
    missing = check(text_main, text_analysis)
    # Assert
    assert not missing, f"instruction surface missing chain terms: {missing}"


def test_stripped_prior_chains_fails_check_naming_the_term() -> None:
    """The checker has teeth: stripping `prior_chains` from a compliant
    surface reddens naming exactly that term (a checker that passed a
    drifted surface would make the pin above vacuous)."""
    # Arrange: the shipped surface with prior_chains blanked out
    text_main = (SKILL_MAIN.read_text(encoding="utf-8")
                  .replace(PRIOR_CHAINS, ""))
    # Act
    missing = check(text_main, SKILL_ANALYSIS.read_text(encoding="utf-8"))
    # Assert
    assert missing == [PRIOR_CHAINS], (
        f"checker must name the stripped term and only it: {missing}")