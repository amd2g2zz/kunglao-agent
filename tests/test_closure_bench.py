# -*- coding: utf-8 -*-
"""tests/test_closure_bench.py — the closure-bench experiment (pytest face).

The experiment drives the REAL orchestration faces end-to-end in a temp
workspace: init -> intake/feeder -> decide (DTS) -> dispatch (v2 envelope
+ the admission battery) -> worker -> settle -> bank -> select -> verdict
-> completion -> task reward.

The single substituted seam is the subagent spawn: the in-process scripted
executor in ``tests/_closure_bench_core.py`` performs the sanctioned
worker writes (the claims transaction through the real approval point,
the PostToolUse/SubagentStop hook faces, worker-status, the runnable
generator artifact, the two-layer fact files, and the deterministic
checker's verification records). Everything else is production code; the
fixture task (``tests/fixtures/closure_bench/``) supplies the local
checker, the generator templates and the captured oracle client. No
network, no LLM, fixed seed.

The report (``closure-bench/1`` JSON + human summary) is the truth:
every assertion carries PASS/FAIL, its owning card and the evidence (or
the missing mechanism). The module runs only in the dedicated
release-check job (``KUNGLAO_CLOSURE_BENCH=1``); the default pytest legs
skip it.

Exit surface: this module FAILS while any assertion is red — that is the
TDD driver for the closure fixes, never an xfail.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "tests", ROOT / "scripts", ROOT / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from _closure_bench_core import ASSERTION_IDS, OWNERS, TITLES  # noqa: E402
from _closure_bench_harness import ClosureBench  # noqa: E402

pytestmark = [pytest.mark.bench]


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    root = tmp_path_factory.mktemp("closure-bench")
    return ClosureBench(root).run()


@pytest.mark.parametrize("aid", ASSERTION_IDS)
def test_closure_bench_assertion(bench, aid):
    result = bench.results.get(aid) or {}
    assert result.get("status") == "PASS", (
        f"{aid} [{OWNERS[aid]}] {TITLES[aid]}: "
        f"{result.get('reason', 'assertion never evaluated')}")


def test_closure_bench_report_schema(bench):
    report = bench.report()
    assert report["schema"] == "closure-bench/1"
    assert bench.report_path.is_file(), "the machine report was not written"
    ids = [a["id"] for a in report["assertions"]]
    assert ids == list(ASSERTION_IDS)
    for row in report["assertions"]:
        assert row["status"] in ("PASS", "FAIL")
        assert row["owner"]
        assert row["reason"]
    assert report["summary"]["total"] == len(ASSERTION_IDS)
