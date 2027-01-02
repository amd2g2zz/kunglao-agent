# -*- coding: utf-8 -*-
"""tests/test_valueproof_1319_results.py — pins for the committed
value-proof results: schema integrity, pre-registration byte stability,
deterministic projection, the verdict book, and the trajectory bundle."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "tests"),
           str(ROOT / "hooks")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _valueproof1319 as vp  # noqa: E402

RESULTS = ROOT / "docs" / "benchmarks" / "value-proof-1319-results.json"
BUNDLE = ROOT / "docs" / "benchmarks" / "value-proof-1319-trajectory-bundle.json"
REPORT = ROOT / "docs" / "benchmarks" / "value-proof-1319-report.md"

TIMESTAMP_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _load() -> dict:
    return json.loads(RESULTS.read_text(encoding="utf-8"))


class TestResultsDocument:
    def test_schema_and_prereg_stability(self):
        doc = _load()
        prereg = vp.Preregistration()
        assert doc["schema"] == "value-proof-results/1"
        assert doc["issue"] == 1319
        assert doc["prereg_sha256"] == prereg.sha256
        assert doc["base_commit"] == prereg.section("base_commit")

    def test_verdict_book_is_consistent(self):
        doc = _load()
        verdicts = doc["verdicts"]
        checks = verdicts["checks"]
        assert verdicts["total"] == len(checks)
        assert verdicts["passed"] + verdicts["failed"] == verdicts["total"]
        assert verdicts["failed_ids"] == [
            c["id"] for c in checks if c["verdict"] == "FAIL"]
        for row in checks:
            assert row["verdict"] in ("PASS", "FAIL")
            assert row["hypothesis"]
            assert row["description"]
            assert "observed" in row and "threshold" in row
        for hid, block in doc["hypotheses"].items():
            assert block["passed"] + block["failed"] == len(block["checks"])
            assert block["verdict"] in ("PASS", "FAIL", "MIXED")

    def test_every_hypothesis_is_evaluated(self):
        doc = _load()
        prereg = vp.Preregistration()
        expected = set(prereg.section("hypotheses"))
        assert expected <= set(doc["hypotheses"])

    def test_sections_present(self):
        doc = _load()
        sections = doc["sections"]
        for name in ("h1a_l1", "h1b", "h2a", "matrix", "h3b",
                     "h2b_scripted", "faults", "l2"):
            assert name in sections, name
        assert sections["l2"]["bundle"]["byte_identical_replay"] is True
        assert sections["l2"]["bundle"]["schema"] == "trajectory-bundle/1316"
        assert sections["l2"]["h1c"]["n_pairs"] >= 12
        assert sections["faults"]["operational"]["crash_resume"][
            "no_lost_or_double_credit"] is True

    def test_deterministic_projection(self):
        text = RESULTS.read_text(encoding="utf-8")
        assert not TIMESTAMP_RE.search(text)
        assert not UUID_RE.search(text)
        for needle in ("/Users/", "/tmp/", "/var/"):
            assert needle not in text

    def test_failures_and_surprises_are_explained(self):
        doc = _load()
        report = REPORT.read_text(encoding="utf-8")
        for check_id in doc["verdicts"]["failed_ids"]:
            assert check_id in report, check_id
        for sid in doc["surprises"]:
            assert sid in report, sid
        prereg = vp.Preregistration()
        for hidden in prereg.section("hypotheses"):
            assert hidden in report, hidden


class TestTrajectoryBundle:
    def test_bundle_matches_digest_and_projection(self):
        text = BUNDLE.read_text(encoding="utf-8")
        bundle = json.loads(text)
        doc = _load()
        carrier = doc["sections"]["l2"]["bundle"]
        assert bundle["schema"] == carrier["schema"] == "trajectory-bundle/1316"
        assert hashlib.sha256(text.strip().encode("utf-8")).hexdigest() \
            == carrier["digest"]
        for key in ("chains", "steps", "selection_receipts",
                    "policy_receipts", "settlement_rows", "regret_curve",
                    "posterior_evolution"):
            assert key in bundle, key
        assert len(bundle["steps"]) == 3
        assert bundle["regret_curve"]["n_decisions"] == 3
        assert not TIMESTAMP_RE.search(text)
        assert not UUID_RE.search(text)
        for needle in ("/Users/", "/tmp/", "/var/"):
            assert needle not in text
