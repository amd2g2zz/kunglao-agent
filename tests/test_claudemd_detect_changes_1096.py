# -*- coding: utf-8 -*-
"""Issue 1096 — the detect_changes mandate is conditional on a tree index.

The repo-root CLAUDE.md / AGENTS.md GitNexus blocks mandated
`detect_changes()` before every commit, but a fresh chain worktree has no
`.gitnexus/`, and `detect-changes` has no cross-tree option — it only reads
the diff of the tree it runs in. Every chain hit that conflict, and agents
either skipped the mandated step or reported it unavailable with no slot to
record it in.

The generated GitNexus block stays stock (it is owned by the external
indexer); the contract lives in a hand-maintained tail section after
`<!-- gitnexus:end -->`. Contracts pinned here:
  1. the generated block is byte-identical to HEAD stock — no manual edits
     inside the generated face (anti-drift pin);
  2. the tail's commit mandate is CONDITIONAL on the committing tree
     carrying a current index; a stale-index verdict defers to the existing
     freshness requirement and is not trusted;
  3. the tail's sanctioned fallback is explicit and recorded: `impact -r
     <repo>` on each changed symbol plus a handoff record naming
     "detect_changes unavailable: no index for <tree>" — never a silent
     skip;
  4. the tail forbids overwriting the main checkout's context files and
     names the safe refresh path `analyze --skip-agents-md`;
  5. CLAUDE.md and AGENTS.md carry the same hand-maintained tail.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTEXT_FILES = ("CLAUDE.md", "AGENTS.md")

_BLOCK_RE = re.compile(
    r"<!-- gitnexus:start -->(.*?)<!-- gitnexus:end -->", re.S)
_TAIL_RE = re.compile(
    r"<!-- kunglao:gitnexus-fallback:start -->(.*?)"
    r"<!-- kunglao:gitnexus-fallback:end -->", re.S)


def _text(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def _stock_text(name: str) -> str:
    """The committed HEAD version — the generated block's stock content."""
    result = subprocess.run(
        ["git", "show", f"HEAD:{name}"],
        cwd=ROOT, check=True, capture_output=True, text=True)
    return result.stdout


def _block(text: str, name: str) -> str:
    match = _BLOCK_RE.search(text)
    assert match, f"{name} carries no generated GitNexus block"
    return match.group(1)


def _tail(text: str, name: str) -> str:
    match = _TAIL_RE.search(text)
    assert match, f"{name} carries no hand-maintained fallback tail"
    return match.group(1)


def test_generated_block_is_head_stock():
    for name in CONTEXT_FILES:
        generated = _block(_text(name), name)
        stock = _block(_stock_text(name), name)

        assert generated == stock, (
            f"{name}: the generated GitNexus block was edited by hand — "
            "regenerate it with the indexer and put contracts in the tail")


def test_tail_mandate_is_conditional_on_tree_index():
    for name in CONTEXT_FILES:
        tail = _tail(_text(name), name)

        assert "current index" in tail.lower(), (
            f"{name}: tail mandate does not name the index precondition")
        assert "when" in tail.lower(), (
            f"{name}: tail mandate is still unconditional")
        assert "stale" in tail.lower() and "not trusted" in tail.lower(), (
            f"{name}: tail mandate must defer to the existing freshness requirement")


def test_tail_records_fallback_instead_of_silent_skip():
    required = (
        "impact -r <repo>",
        "each changed symbol",
        "detect_changes unavailable: no index for <tree>",
        "handoff",
        "never silent",
    )
    for name in CONTEXT_FILES:
        tail = _tail(_text(name), name)
        for needle in required:
            assert needle in tail, (
                f"{name}: fallback contract missing {needle!r}")


def test_tail_forbids_overwriting_main_checkout_context_files():
    for name in CONTEXT_FILES:
        tail = _tail(_text(name), name)

        assert "main checkout" in tail, (
            f"{name}: tail does not forbid indexing in the main checkout")
        assert "context files" in tail.lower(), (
            f"{name}: tail does not name the regenerated context files")
        assert "overwrit" in tail.lower(), (
            f"{name}: tail does not forbid overwriting the owner's context files")


def test_tail_names_safe_refresh_path():
    for name in CONTEXT_FILES:
        tail = _tail(_text(name), name)

        assert "analyze --skip-agents-md" in tail, (
            f"{name}: tail does not name the safe refresh path")


def test_claudemd_and_agents_tails_are_identical():
    claude_tail = _tail(_text("CLAUDE.md"), "CLAUDE.md")
    agents_tail = _tail(_text("AGENTS.md"), "AGENTS.md")

    assert claude_tail == agents_tail, (
        "CLAUDE.md and AGENTS.md fallback tails drifted apart")
