# -*- coding: utf-8 -*-
"""tests/test_exploration_tripwire_1077.py — the exploration tripwire
(Issue 1077).

Two owner rulings about exploration were prose-only, so reintroducing
what they forbid would pass every gate silently:

  1. ε-greedy is a CONTROL arm (``scripts/rlvr/policy_compare.py``),
     never a production sampling feature. The production sampler draws
     proportionally (``weights = prior * theta * multiplier``) — no
     epsilon coin, no argmax exploitation branch.
  2. The explicit exploration slot in ``scripts/priority_ratio.py`` is
     a deterministic periodic coverage promotion, not an epsilon slot:
     it promotes the best unlinked claim every Nth round and labels it
     ``exploration_arm``, leaving value scores untouched.

This file pins ruling 1 structurally: no production path outside the
control arm may import its ``EPSILON`` (import or attribute shape), and
no production path may compare a random draw against an epsilon-named
threshold (the ε-greedy branch shape). Ruling 2's default-off state is
pinned by ``tests/test_ranker_determinism_792.py``.

The scan is a literal tripwire, not a data-flow wall: a threshold
carried through a variable with no epsilon name is out of its reach.
The sanctioned simulation faces compare random draws against plain
probability constants and stay clean; the negative synthetic test below
pins that a legitimate proportional draw is not flagged.

Non-vacuity is pinned by the synthetic-snippet tests: each one feeds
the checker a violation the real tree does not contain.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: production trees the ruling governs; tests/ and devkit/ are out of
#: the sampling surface, the control arm itself is the sanctioned
#: exception.
PRODUCTION_ROOTS = ("scripts", "hooks", "tools", "experiments",
                    "kunglao_agent_cli")
CONTROL_ARM_REL = "scripts/rlvr/policy_compare.py"

#: an identifier that names an exploration probability: epsilon, eps,
#: or an underscore-joined suffix/prefix (EPSILON, EXPLORE_EPS, ...).
#: Plain words that merely contain the letters (steps) never match.
_EPS_NAME_RE = re.compile(r"(?:^|_)eps(?:ilon)?(?:_|$)", re.IGNORECASE)
#: call names that draw a uniform coin; a comparison against one of
#: these is the ε-greedy decision point.
_RANDOM_DRAW_NAMES = frozenset({"random", "uniform"})


def _dotted(node: ast.AST) -> str:
    """Dotted path of an attribute chain, '' when it is not one."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _is_random_draw(node: ast.AST) -> bool:
    """True for a call that draws a uniform coin (random(), uniform())."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = (func.attr if isinstance(func, ast.Attribute)
            else getattr(func, "id", ""))
    return name in _RANDOM_DRAW_NAMES


def _identifiers(node: ast.AST) -> list[str]:
    out: list[str] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            out.append(sub.id)
        elif isinstance(sub, ast.Attribute):
            out.append(sub.attr)
    return out


def _epsilon_named(node: ast.AST) -> bool:
    return any(_EPS_NAME_RE.search(name) for name in _identifiers(node))


def _epsilon_coin_compare(node: ast.Compare) -> bool:
    """True when one side of a comparison draws a random coin and the
    other side names an epsilon probability (either operand order)."""
    operands = [node.left] + list(node.comparators)
    for left, right in zip(operands, operands[1:]):
        if ((_is_random_draw(left) and _epsilon_named(right))
                or (_is_random_draw(right) and _epsilon_named(left))):
            return True
    return False








def _scan_text(rel: str, source: str) -> list[str]:
    """The tripwire: violation lines for one source text."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []  # unparseable production files fail other gates
    out = [f"{rel}:{lineno}: control-arm EPSILON reference ({what})"
           for lineno, what in _control_arm_references(tree)]
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and _epsilon_coin_compare(node):
            out.append(
                f"{rel}:{node.lineno}: random draw compared against an "
                "epsilon-named threshold (the ε-greedy decision shape)")
    return out


def _production_files(root: Path = ROOT) -> list[Path]:
    files: list[Path] = []
    for rel_root in PRODUCTION_ROOTS:
        base = root / rel_root
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            if path.relative_to(root).as_posix() == CONTROL_ARM_REL:
                continue
            files.append(path)
    return files


# ---------- non-vacuity: the checker flags injected violations ----------











# ---------- the real tree is clean ----------

def test_control_arm_is_the_only_exempt_production_file() -> None:
    """The scan set excludes exactly the control arm and still covers
    the ranking sampler (guards the exemption from silently widening)."""
    scanned = {p.relative_to(ROOT).as_posix()
               for p in _production_files()}
    assert CONTROL_ARM_REL not in scanned
    assert "scripts/priority_ratio.py" in scanned
    assert "scripts/rlvr/q_cells.py" in scanned


