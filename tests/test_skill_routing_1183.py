# -*- coding: utf-8 -*-
"""Progressive-disclosure routing pins for the main skill surface.

Three mechanical guarantees:

1. ``skills/kunglao-agent/SKILL.md`` carries a ``## Routing table`` whose
   every Read target is a repo-relative path that resolves on disk.
2. No inline-code repo path anywhere in the skill body dangles (the
   "see X" pointers must be readable, never a dead end).
3. The ``references/_INDEX`` domain names the skill cites resolve: the
   cited ``_index-<domain>.md`` file exists and the generated index
   lists it.

The skill is a deployed surface; a pointer to a moved/deleted file is a
disclosure failure, not a cosmetic one.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "kunglao-agent" / "SKILL.md"
INDEX = ROOT / "references" / "_INDEX.md"

ROUTING_HEADING = "## Routing table"
REPO_PREFIXES = ("references/", "scripts/", "hooks/", "agents/",
                 "skills/", "rules/", "tools/", "templates/")
INLINE_CODE = re.compile(r"`([^`\n]+)`")
PLACEHOLDER_CHARS = ("<", ">", "*", "{", "}", " ")

#: the moved-detail destinations the routing table must expose
REQUIRED_TARGETS = (
    "references/_INDEX.md",
    "references/orchestration/operational-mechanics.md",
    "references/orchestration/rl-learning-system.md",
    "references/orchestration/skill-lifecycle.md",
    "references/orchestration/dispatch-protocol.md",
    "references/schemas/schema.md",
)


def _body() -> str:
    text = SKILL.read_text(encoding="utf-8")
    parts = text.split("---", 2)
    return parts[2] if len(parts) == 3 else text


def _routing_section() -> str:
    body = _body()
    start = body.find(ROUTING_HEADING)
    assert start >= 0, "main skill must carry a '## Routing table' section"
    tail = body[start + len(ROUTING_HEADING):]
    nxt = re.search(r"(?m)^##\s", tail)
    return tail[: nxt.start()] if nxt else tail


def _routing_rows() -> list[list[str]]:
    rows: list[list[str]] = []
    for line in _routing_section().splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not cells or set("".join(cells)) <= set("-: "):
            continue  # separator row
        if cells[0].lower().startswith("when"):
            continue  # header row
        rows.append(cells)
    return rows


def _token_path(token: str) -> str | None:
    """Normalize an inline-code token to a repo-relative path, or None
    when it is not a repo-relative path claim (workspace state, command
    fragments, placeholders)."""
    token = token.strip()
    if not token.startswith(REPO_PREFIXES):
        return None
    if any(ch in token for ch in PLACEHOLDER_CHARS):
        return None
    path = token.split("#", 1)[0]
    path = path.split(":", 1)[0]
    return path.rstrip(".,;")


def _resolve(token: str, where: str) -> None:
    path = _token_path(token)
    if path is None:
        return
    target = ROOT / path
    assert target.exists(), f"{where}: dangling target {token!r} ({path})"


def test_routing_table_targets_resolve() -> None:
    """Every Read target in the routing table exists on disk."""
    rows = _routing_rows()
    assert len(rows) >= 10, (
        f"routing table needs at least 10 when->read rows, got {len(rows)}")
    for cells in rows:
        assert len(cells) >= 2, f"malformed routing row: {cells}"
        assert cells[0], f"routing row missing its 'when' cell: {cells}"
        targets = [t for t in INLINE_CODE.findall(cells[1])
                   if t.strip().startswith(REPO_PREFIXES)]
        assert targets, (
            f"routing row has no repo-relative Read target: {cells}")
        for token in targets:
            _resolve(token, "routing table")


def test_routing_table_exposes_the_moved_detail() -> None:
    """The table routes the long-form destinations moved out of the skill."""
    section = _routing_section()
    missing = [t for t in REQUIRED_TARGETS if t not in section]
    assert not missing, f"routing table missing moved-detail targets: {missing}"


def test_no_dangling_repo_paths_in_the_skill_body() -> None:
    """Every repo path named in the skill body resolves (no dead 'see X')."""
    body = _body()
    dangling: list[str] = []
    for token in INLINE_CODE.findall(body):
        path = _token_path(token)
        if path is None:
            continue
        if not (ROOT / path).exists():
            dangling.append(token)
    assert not dangling, f"skill body names missing repo paths: {dangling}"


def test_cited_reference_index_domain_names_resolve() -> None:
    """Cited references/_index-<domain>.md files exist and are indexed."""
    body = _body()
    cited = sorted({
        t for t in INLINE_CODE.findall(body)
        if re.fullmatch(r"references/_index-[a-z-]+\.md", t.strip())
    })
    for rel in cited:
        assert (ROOT / rel).is_file(), f"cited domain index missing: {rel}"
        name = Path(rel).name
        assert name in INDEX.read_text(encoding="utf-8"), (
            f"references/_INDEX.md does not list {name}")
    # Every domain name the generated index lists resolves to a file.
    for name in sorted(set(re.findall(r"`(_index-[a-z-]+\.md)`",
                                      INDEX.read_text(encoding="utf-8")))):
        assert (ROOT / "references" / name).is_file(), (
            f"references/_INDEX.md lists a missing domain index: {name}")
