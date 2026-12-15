# -*- coding: utf-8 -*-
"""rlvr/skill_exemption.py — the product-skill exemption predicate.

The deployed product skill package root (``<ws>/.claude/skills/
kunglao-agent`` — the manifest's ``SKILL_PACKAGE_DEST`` basename — with
its ``skills/**`` package subtree + ``skills/subcommands.yaml`` router
registry) is placed by deployment, not learned. The cue gate exempts it
from cue adjudication and use recording; the skill-arm sampler excludes
it from the learnable candidate set. One predicate, two consumers; the
exemption is structure-keyed, never name-only.
"""
from __future__ import annotations

from pathlib import Path

#: the deployed product package root (deploy_manifest.SKILL_PACKAGE_DEST
#: basename; pinned by test)
PRODUCT_PACKAGE_ROOT_NAME = "kunglao-agent"

_PACKAGE_TREE_REL = "skills"
_PACKAGE_REGISTRY_REL = "skills/subcommands.yaml"


def _is_product_package(skill_md: Path) -> bool:
    """The resolved dir is the deployed product package: the router
    SKILL.md beside the package subtree carrying the router registry."""
    root = Path(skill_md).resolve().parent
    return ((root / _PACKAGE_TREE_REL).is_dir()
            and (root / _PACKAGE_REGISTRY_REL).is_file())


def is_exempt_skill(ws, name) -> bool:
    """True for the deployed product package root under ``ws``'s active
    skill home (name + structural package proof)."""
    if str(name or "").strip() != PRODUCT_PACKAGE_ROOT_NAME:
        return False
    from rlvr import skill_store as _store  # noqa: PLC0415 — lazy leaf
    skill_md = (_store.active_root(ws) / PRODUCT_PACKAGE_ROOT_NAME
                / _store.SKILL_FILE)
    return skill_md.is_file() and _is_product_package(skill_md)
