# -*- coding: utf-8 -*-
"""tests/test_skill_operator_surface_1304.py — the operator-interface skill
contract (#1304 4.5).

Pins:
  - the shipped instruction surfaces (root SKILL.md, skills/**, rules/**)
    carry none of the retired loop-driving instructions: ``register
    --session``, ``SATURATED``, ``0 free slots``, ``settler drain``,
    ``CronCreate``;
  - the session is an OPERATOR INTERFACE over the resident four-step
    loop: the skill teaches ``event_loop.py <ws> listen`` (start) and
    ``event_loop.py <ws> status`` (query) and never a per-turn decide
    drive.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BANNED = ("register --session", "SATURATED", "0 free slots",
          "settler drain", "CronCreate")


def _shipped_surfaces() -> list[Path]:
    out = [ROOT / "SKILL.md", ROOT / "rules" / "kunglao-convergence-loop.md"]
    for pattern in ("skills/**/*.md",):
        out.extend(sorted(ROOT.glob(pattern)))
    return [p for p in out if p.is_file()]


def test_shipped_skills_carry_no_retired_loop_instructions():
    hits: list[str] = []
    for path in _shipped_surfaces():
        text = path.read_text(encoding="utf-8", errors="replace")
        for token in BANNED:
            if token in text:
                hits.append(f"{path.relative_to(ROOT).as_posix()}: {token}")
    assert not hits, f"retired instructions in shipped skills: {hits}"


def test_skill_teaches_the_operator_surface():
    main = (ROOT / "skills" / "kunglao-agent" / "SKILL.md").read_text(
        encoding="utf-8")
    analysis = (ROOT / "skills" / "analysis" / "SKILL.md").read_text(
        encoding="utf-8")
    rules = (ROOT / "rules" / "kunglao-convergence-loop.md").read_text(
        encoding="utf-8")
    for name, text in (("kunglao-agent", main), ("analysis", analysis),
                       ("rules", rules)):
        assert "event_loop.py" in text, f"{name}: operator surface missing"
        assert "listen" in text, f"{name}: start command missing"
    assert "status" in main and "status" in analysis and "status" in rules
    # the four-step loop is the one loop the contract teaches
    for token in ("policy.sample", "run_chain", "policy.observe",
                  "env.state"):
        assert token in main, f"kunglao-agent SKILL.md missing {token}"
        assert token in rules, f"rules file missing {token}"
    # the retired decide drive and manual role-drain instructions are gone
    for gone in ("decide --session", "plan_reviser", "THINK seat",
                 "think_seat"):
        assert gone not in main, f"{gone} still taught"
        assert gone not in analysis, f"{gone} still taught"
