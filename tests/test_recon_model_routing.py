# -*- coding: utf-8 -*-
"""#1230: the recon playbook carries the S7 model-routing section
(R1 light / R2 never-light), and the routing mechanism names the
separate-session rule (grading independence)."""
from pathlib import Path

PLAYBOOK = Path(__file__).resolve().parent.parent / "references" / "methods" / "external-prior-recon.md"


def test_model_routing_section_present():
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert "Model routing" in text, "model-routing section missing"
    for needle in ("never light", "purely-mechanical",
                   "R1 research + excerpt", "R2 distillation + grading"):
        assert needle.lower() in text.lower(), f"missing: {needle}"


def test_routing_mechanism_names_separate_session():
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert "SEPARATE" in text.upper() or "separate" in text, (
        "the routing section must name the separate-session mechanism")
    assert "ANTHROPIC_DEFAULT" in text or "model env" in text.lower(), (
        "the routing mechanism must name the model env override")
    # grading independence rationale
    assert "independence" in text.lower(), (
        "grading-independence rationale missing")
