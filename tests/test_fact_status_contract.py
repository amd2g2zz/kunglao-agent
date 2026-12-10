# -*- coding: utf-8 -*-
"""tests/test_fact_status_contract.py — the fact-status vocabulary contract.

The instruction surfaces (agents/, references/, templates/, skills/) teach
fact frontmatter by example. A status token taught there that the linter
rejects sends the worker source-diving the validator instead of doing the
work — the "skill does not understand" failure class. Three faces are
pinned:

1. Every `status:` value in a fact-schema-shaped fenced block, and every
   fact-status-shaped `status:` code span, is in lint_facts.VALID_STATUS.
   There is no annotation escape for status tokens: a verifier-side comment
   never legalizes an unknown token. Separately, a fact-schema block that
   teaches PROVEN as a write target carries the verifier-side label — the
   maker vocabulary is VERIFIED. Worker-status ledger tokens (done /
   in-progress / blocked / waiting / ...) and tool-output fields belong to
   other contracts and are out of scope.
2. The BAD_STATUS error teaches the maker vocabulary, not just the enum.
3. The two-layer gate map: a maker VERIFIED fact may still owe its
   verifier gate (pending / partial), while PROVEN stays the verifier-side
   post-verification shape and keeps expecting passes.

The canonical mapping lives in references/schemas/state-mapping.md.
"""
from __future__ import annotations

import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import lint_facts as lf

ROOT = Path(__file__).resolve().parents[1]
SURFACES = ("agents", "references", "templates", "skills")
DOC_SUFFIXES = {".md", ".yaml", ".yml", ".txt"}

_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_STATUS_LINE_RE = re.compile(r"^\s*status:\s*([\"']?)([^\s#\"']+)\1", re.M)
_SOURCE_LINE_RE = re.compile(r"^\s*source:\s*([^\n#]+)", re.M)
_INLINE_STATUS_RE = re.compile(r"`status:\s*([^`]+)`")
_VERIFIER_SIDE_RE = re.compile(r"verifier[- ]side", re.I)

# A fenced block is fact-schema-shaped when it carries fact identity or a
# fact-only field. Claim-register examples carry register-only fields and
# are excluded — their workflow vocabulary (STAMP / PARTIALLY-VERIFIED) is
# a different layer, mapped in references/schemas/state-mapping.md.
_FACT_MARKERS = ("type: fact", "boundary_type:", "provenance:",
                 "reproduce:", "expected:")
_REGISTER_MARKERS = ("answers_question:", "promotion_attempts:",
                     "evidence_tier_attempted:")


def _surface_files() -> list[Path]:
    files: list[Path] = []
    for name in SURFACES:
        base = ROOT / name
        if not base.is_dir():
            continue
        files.extend(p for p in sorted(base.rglob("*"))
                     if p.is_file() and p.suffix in DOC_SUFFIXES)
    return files


def _fact_blocks(text: str):
    """(block-start offset, block text) for fenced blocks that teach a fact
    frontmatter example."""
    for m in _FENCE_RE.finditer(text):
        block = m.group(1)
        if "status:" not in block:
            continue
        if any(marker in block for marker in _REGISTER_MARKERS):
            continue
        if not re.search(r"^\s*id:\s*F\d", block, re.M) and \
                not any(marker in block for marker in _FACT_MARKERS):
            continue
        yield m.start(), block


def _status_tokens(block: str) -> list[str]:
    return [value for _quote, value in _STATUS_LINE_RE.findall(block)]


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _verifier_side_label(text: str, start: int, block: str) -> bool:
    """The label may sit inside the block (a YAML comment) or on the
    heading/prose that introduces it (the last 400 chars before the
    fence)."""
    return bool(_VERIFIER_SIDE_RE.search(block)
                or _VERIFIER_SIDE_RE.search(text[max(0, start - 400):start]))


# ---------- 1. instruction surfaces teach only the lint enum ----------

def test_fact_schema_status_literals_stay_inside_the_lint_enum() -> None:
    violations: list[str] = []
    blocks_seen = 0
    for path in _surface_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT)
        for start, block in _fact_blocks(text):
            blocks_seen += 1
            for token in _status_tokens(block):
                if token in lf.VALID_STATUS:
                    continue
                violations.append(
                    f"{rel}:{_line_of(text, start)}: status {token!r} is not "
                    f"in lint_facts.VALID_STATUS {sorted(lf.VALID_STATUS)}")

    # A vacuous scan (extractor drift) must fail, never pass silently.
    assert blocks_seen >= 2, (
        "no fact-schema example blocks were discovered — the contract pin "
        "went blind; keep the fact markers recognizable")
    assert not violations, (
        "instruction surfaces teach fact statuses the linter rejects:\n"
        + "\n".join(violations))


def test_proven_fact_schema_examples_are_labeled_verifier_side() -> None:
    unlabeled: list[str] = []
    for path in _surface_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT)
        for start, block in _fact_blocks(text):
            if "PROVEN" not in _status_tokens(block):
                continue
            if not _verifier_side_label(text, start, block):
                unlabeled.append(
                    f"{rel}:{_line_of(text, start)}: PROVEN example lacks the "
                    "verifier-side label (the maker vocabulary is VERIFIED)")

    assert not unlabeled, (
        "unlabeled PROVEN fact-schema example (maker-facing surfaces must "
        "label it verifier-side or teach VERIFIED):\n" + "\n".join(unlabeled))


def test_inline_fact_status_code_spans_stay_inside_the_lint_enum() -> None:
    violations: list[str] = []
    for path in _surface_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT)
        for lineno, line in enumerate(text.splitlines(), 1):
            for m in _INLINE_STATUS_RE.finditer(line):
                token = m.group(1).strip().split()[0].strip("\"'")
                # Fact statuses are uppercase by contract; lowercase tokens
                # in prose belong to the worker-status ledger or to tool
                # output fields, not to the fact frontmatter vocabulary.
                if not token or not token[0].isupper():
                    continue
                if token in lf.VALID_STATUS:
                    continue
                violations.append(
                    f"{rel}:{lineno}: inline status {token!r} is not in "
                    f"lint_facts.VALID_STATUS {sorted(lf.VALID_STATUS)}")

    assert not violations, (
        "inline code spans teach fact statuses the linter rejects:\n"
        + "\n".join(violations))


def test_pin_fails_when_a_verifier_side_comment_hides_an_invalid_status(
        tmp_path, monkeypatch) -> None:
    """No annotation escape for status tokens: a block that carries the
    verifier-side label must still fail when one of its status rows teaches
    a token outside the lint enum."""
    surface = tmp_path / "agents" / "synthetic.md"
    surface.parent.mkdir(parents=True)
    surface.write_text(
        "```yaml\n"
        "---\n"
        "type: fact\n"
        "id: F001-synthetic\n"
        "status: VERIFIED  # (verifier-side) label on a legal row\n"
        "---\n"
        "```\n"
        "\n"
        "```yaml\n"
        "---\n"
        "type: fact\n"
        "id: F002-synthetic\n"
        "status: VERIFIED-BY-W1-METHOD  # (verifier-side)\n"
        "---\n"
        "```\n",
        encoding="utf-8")
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "_surface_files", lambda: [surface])

    with pytest.raises(AssertionError) as failure:
        test_fact_schema_status_literals_stay_inside_the_lint_enum()

    assert "VERIFIED-BY-W1-METHOD" in str(failure.value)


def test_fact_schema_source_examples_use_the_lint_source_enum() -> None:
    violations: list[str] = []
    for path in _surface_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        rel = path.relative_to(ROOT)
        for start, block in _fact_blocks(text):
            for value in _SOURCE_LINE_RE.findall(block):
                for token in (t.strip().strip("\"'")
                              for t in value.split("|")):
                    if token and token not in lf.VALID_SOURCE:
                        violations.append(
                            f"{rel}:{_line_of(text, start)}: source "
                            f"{token!r} is not in lint_facts.VALID_SOURCE "
                            f"{sorted(lf.VALID_SOURCE)}")

    assert not violations, (
        "fact-schema examples teach source values the linter rejects:\n"
        + "\n".join(violations))


def test_schema_reference_documents_the_fact_verify_status_contract() -> None:
    text = (ROOT / "references" / "schemas" / "schema.md").read_text(
        encoding="utf-8")

    assert "fact does NOT use `verify_status`" not in text, (
        "schema.md must carry the two-layer contract, not deny the "
        "fact-level verify_status field")
    assert "verify_status" in text
    assert "confidence_band" in text
    assert "verifier-side" in text


# ---------- 2. the lint error teaches the maker vocabulary ----------

def _fm(**over) -> dict:
    fm = {
        "id": "F001-clean", "type": "fact", "title": "the IV source",
        "created": (date.today() - timedelta(days=3)).isoformat(),
        "last_reviewed": (date.today() - timedelta(days=1)).isoformat(),
        "boundary_type": "confirmed", "promotion_gate": None,
        "provenance": [{"role": "public_doc", "path": "facts/F001.md",
                        "content_sha256": "a" * 64, "credibility": "B2"}],
        "claim": "the claim", "reproduce": "cmd", "expected": "out",
        "verified": "pending", "claim_id": "C-001",
        "source": "vt-pivot", "confidence": "high",
        "status": "VERIFIED", "verify_status": "pending",
    }
    fm.update(over)
    return fm


def _codes(**over) -> set:
    return {code for _sev, code, _msg in lf.lint_fact("F001-clean", _fm(**over),
                                                      {"F001-clean"})}


def test_bad_status_error_teaches_the_maker_vocabulary() -> None:
    issues = lf.lint_fact("F001-clean",
                          _fm(status="VERIFIED-BY-W1-METHOD"), {"F001-clean"})
    messages = [msg for sev, code, msg in issues if code == "BAD_STATUS"]
    assert messages, "an unknown status token must draw BAD_STATUS"
    message = messages[0]

    assert "maker" in message.lower()
    for token in ("VERIFIED", "INFERRED", "NEGATIVE", "REFUTED", "OPEN",
                  "DEFERRED"):
        assert token in message
    assert "PROVEN" in message
    assert "verifier" in message.lower()


# ---------- 3. the two-layer gate map ----------

def test_maker_verified_with_a_pending_gate_has_no_drift() -> None:
    assert "VERIFY_STATUS_STATUS_DRIFT" not in _codes(
        status="VERIFIED", verify_status="pending")
    assert "VERIFY_STATUS_STATUS_DRIFT" not in _codes(
        status="VERIFIED", verify_status="partial")


def test_verifier_proven_with_passes_is_clean() -> None:
    assert _codes(status="PROVEN", verify_status="passes") == set()


def test_verifier_confidence_band_is_a_known_frontmatter_key() -> None:
    assert "UNKNOWN_KEY" not in _codes(confidence_band="PROVEN-FULL")


def test_proven_with_a_pending_gate_still_flags_drift() -> None:
    assert "VERIFY_STATUS_STATUS_DRIFT" in _codes(
        status="PROVEN", verify_status="pending")


# ---------- 4. the brief points at the single mapping home ----------

def test_maker_brief_references_the_single_state_mapping_home() -> None:
    brief = (ROOT / "agents" / "kunglao-worker.md").read_text(
        encoding="utf-8")
    schema_section = brief.split("## Fact file schema", 1)[1]

    assert "references/schemas/state-mapping.md" in schema_section
    assert "Two-layer fact-status contract" in schema_section
