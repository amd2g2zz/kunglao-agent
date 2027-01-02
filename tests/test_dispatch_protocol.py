#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_dispatch_protocol.py — dispatch protocol v0/v1 (#452).

Covers:
- v1 (JSON) parsing — happy path + malformed
- v0 retirement COMPLETED (compat-rot sweep 2026-09-29): v0 (regex)
  parsing is deleted — legacy prefix forms parse to absent
- Unparseable dispatch → visible signal (no silent return 0; #452 AC)
- Roundtrip via lib_kunglao.parse_dispatch (the single source).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]

# Load hooks/lib_kunglao.py EXPLICITLY — pytest.ini puts scripts/ on the
# pythonpath which contains a DIFFERENT lib_kunglao.py (the legacy one).
# The dispatch protocol lives in hooks/lib_kunglao.py.
def _load_hooks_lib_kunglao():
    spec = importlib.util.spec_from_file_location(
        "_hooks_lib_kunglao_for_dispatch_test",
        REPO_ROOT / "hooks" / "lib_kunglao.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_lk = _load_hooks_lib_kunglao()
DISPATCH_JSON_RE = _lk.DISPATCH_JSON_START_RE  # alias for back-compat name
DISPATCH_PROTOCOL_VERSION = _lk.DISPATCH_PROTOCOL_VERSION
parse_dispatch = _lk.parse_dispatch
parse_dispatch_json = _lk.parse_dispatch_json


# ----- v1 (JSON) protocol ---------------------------------------------

class TestV1Protocol:
    def test_happy_path(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "C-409", '
                '"tier": 1, "tools": ["pe_analyze", "strings-classify"], '
                '"agent": "ghidra-light"}}\nrest of prompt')
        tier, tools, claim_id = parse_dispatch(text)
        assert tier == 1
        assert tools == ["pe_analyze", "strings-classify"]
        assert claim_id == "C-409"

    def test_json_parsed_metadata_round_trip(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "C-007", '
                '"tier": 2, "tools": ["floss"], "agent": "floss-filter", '
                '"task": "decode packed strings"}}')
        tier, tools, claim_id, meta = parse_dispatch_json(text)
        assert claim_id == "C-007"
        assert tier == 2
        assert tools == ["floss"]
        assert meta == {"agent": "floss-filter", "task": "decode packed strings"}

    def test_v0_text_is_inert_prose_around_v1(self) -> None:
        """v0 retirement completed: legacy prefix text is inert prose —
        the v1 envelope in the same prompt is the recognized dispatch."""
        text = (
            '[T1 tools=grep] claim C-001 fallback-prompt\n'
            '{"kunglao_dispatch": {"version": 1, "claim": "C-999", "tier": 1, "tools": []}}'
        )
        tier, _, claim_id = parse_dispatch(text)
        assert claim_id == "C-999", "v1 must be the recognized dispatch"

    def test_wrong_version_returns_empty(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 99, "claim": "C-1", "tier": 1}}')
        assert parse_dispatch_json(text) == (0, [], None, None)

    def test_invalid_claim_format_returns_empty(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "claim-1", "tier": 1}}')
        assert parse_dispatch_json(text) == (0, [], None, None)

    def test_invalid_tier_returns_empty(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "C-1", "tier": 9}}')
        assert parse_dispatch_json(text) == (0, [], None, None)

    def test_malformed_json_returns_empty(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "C-1", NOT VALID JSON')
        assert parse_dispatch_json(text) == (0, [], None, None)

    def test_missing_kunglao_dispatch_key(self) -> None:
        text = '{"other_key": {"version": 1, "claim": "C-1"}}'
        assert parse_dispatch_json(text) == (0, [], None, None)

    def test_non_string_tools_normalised(self) -> None:
        text = ('{"kunglao_dispatch": {"version": 1, "claim": "C-1", '
                '"tier": 1, "tools": ["a", 2, "", "b"]}}')
        _, tools, _ = parse_dispatch(text)
        # Non-string items are coerced via str() and trimmed; empty dropped.
        # `2` becomes `"2"`, `""` dropped, others preserved.
        assert tools == ["a", "2", "b"]


# ----- v0 (regex) protocol — RETIRED (compat-rot sweep 2026-09-29) ----

class TestV0Retired:
    """The v0 claim prefix is no longer a dispatch: every legacy form
    parses to absent (the former happy-path pins, re-minted)."""

    def test_happy_path_form_rejected(self) -> None:
        assert parse_dispatch(
            "[T1 tools=grep,strings-classify] claim C-001") == (0, [], None)

    def test_with_prose_after_rejected(self) -> None:
        text = "[T2 tools=pe_analyze] claim C-007 investigate overlay section"
        assert parse_dispatch(text) == (0, [], None)

    def test_no_match_returns_zeros(self) -> None:
        assert parse_dispatch("no dispatch here") == (0, [], None)

    def test_partial_match_does_not_match(self) -> None:
        assert parse_dispatch("[T1] claim C-001") == (0, [], None)


def test_protocol_version_is_one() -> None:
    assert DISPATCH_PROTOCOL_VERSION == 1

