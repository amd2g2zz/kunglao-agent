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


def _control_arm_bindings(tree: ast.AST) -> set[str]:
    """Names bound to the policy_compare module by an import."""
    bindings: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in ("rlvr.policy_compare", "policy_compare"):
                    bindings.add(alias.asname
                                 or alias.name.rsplit(".", 1)[-1])
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if not module or module == "rlvr" or node.level:
                for alias in node.names:
                    if alias.name == "policy_compare":
                        bindings.add(alias.asname or "policy_compare")
    return bindings


def _control_arm_eps_imports(tree: ast.AST) -> list[tuple[int, str]]:
    """Direct name/star imports of the control arm's EPSILON."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        if (node.module or "") not in ("rlvr.policy_compare",
                                       "policy_compare"):
            continue
        for alias in node.names:
            if alias.name in ("EPSILON", "*"):
                found.append((node.lineno, alias.name))
    return found


def _control_arm_references(tree: ast.AST) -> list[tuple[int, str]]:
    """EPSILON reaches of the control arm: direct name imports, star
    imports, and ``<binding>.EPSILON`` attribute reads."""
    found = _control_arm_eps_imports(tree)
    bindings = _control_arm_bindings(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "EPSILON":
            dotted = _dotted(node)
            if dotted.endswith("policy_compare.EPSILON") or (
                    isinstance(node.value, ast.Name)
                    and node.value.id in bindings):
                found.append((node.lineno, dotted))
    return found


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

def test_tripwire_flags_a_synthetic_epsilon_greedy_branch() -> None:
    """An injected epsilon branch (epsilon-named threshold, either
    operand order) is caught — the pin is not vacuous."""
    snippet = """
import random

EPS = 0.2

def choose(weights):
    if random.random() < EPS:
        return random.choice(sorted(weights))
    return max(weights, key=weights.get)
"""
    found = _scan_text("synthetic/epsilon_greedy.py", snippet)
    assert found, ("random() compared against EPS must be flagged as the "
                   "ε-greedy decision shape")


def test_tripwire_flags_a_reversed_operand_epsilon_branch() -> None:
    """The coin/epsilon comparison is caught with the operands swapped
    or the threshold wrapped in an expression."""
    snippet = """
import random

def explore(epsilon):
    return 1.0 - epsilon > random.random()
"""
    found = _scan_text("synthetic/reversed_epsilon.py", snippet)
    assert found, "an epsilon threshold on the left operand must be caught"


def test_tripwire_flags_the_control_arm_epsilon_import() -> None:
    """The control arm's EPSILON cannot ride a production import."""
    snippet = "from rlvr.policy_compare import EPSILON\n"
    found = _scan_text("synthetic/control_import.py", snippet)
    assert found, "from rlvr.policy_compare import EPSILON must be flagged"


def test_tripwire_flags_the_control_arm_epsilon_attribute() -> None:
    """Module-import + attribute read of the control arm's EPSILON is
    the same violation in another shape."""
    snippet = ("from rlvr import policy_compare\n\n"
               "RATE = policy_compare.EPSILON\n")
    found = _scan_text("synthetic/control_attribute.py", snippet)
    assert found, "policy_compare.EPSILON must be flagged"


def test_tripwire_clears_a_legitimate_proportional_draw() -> None:
    """The production sampling law — one proportional draw, no coin —
    is not flagged (no false positive on the sanctioned shape)."""
    snippet = """
import random

def sample(weights):
    total = sum(weights.values())
    u = random.Random(0).random() * total
    chosen = None
    cumulative = 0.0
    for name in sorted(weights):
        cumulative += weights[name]
        if u <= cumulative:
            chosen = name
            break
    return chosen
"""
    assert not _scan_text("synthetic/proportional.py", snippet), (
        "a legitimate weighted draw must stay clean — the tripwire is "
        "narrowed to the epsilon coin, not to randomness itself")


# ---------- the real tree is clean ----------

def test_control_arm_is_the_only_exempt_production_file() -> None:
    """The scan set excludes exactly the control arm and still covers
    the ranking sampler (guards the exemption from silently widening)."""
    scanned = {p.relative_to(ROOT).as_posix()
               for p in _production_files()}
    assert CONTROL_ARM_REL not in scanned
    assert "scripts/priority_ratio.py" in scanned
    assert "scripts/rlvr/q_cells.py" in scanned


def test_no_production_path_samples_with_epsilon_greedy() -> None:
    """Ruling pin: every production path outside the control arm keeps
    the proportional selection law — no epsilon coin, no control-arm
    EPSILON import."""
    files = _production_files()
    assert len(files) >= 400, (
        f"the tripwire scanned only {len(files)} production files — the "
        "production roots are mis-rooted and this pin would be vacuous")
    offenders: list[str] = []
    for path in files:
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        offenders.extend(
            _scan_text(path.relative_to(ROOT).as_posix(), source))
    assert not offenders, (
        "ε-greedy is a CONTROL arm (scripts/rlvr/policy_compare.py), not "
        "a production sampling feature; production paths must keep the "
        "proportional draw and the deterministic coverage promotion:\n"
        + "\n".join(offenders))
