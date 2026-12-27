# -*- coding: utf-8 -*-
"""tests/test_qa_scenarios_e2e.py — the scenario library's e2e battery.

Runs the FULL scenario library through the real faces (the giant TDD
baseline): every scenario's verdict must match its declaration
(intended-red / intended-green, never `unexpected`, never a program
error), the green baseline's liveness must be fully green, the red
scenarios must each name at least one violation, and the seed replay
must reproduce a scenario's verdict byte-identically. This is the
suite the R1a/R1b/R1c/R2 segments re-run: their fixes turn the red
scenarios green one by one.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.testsuites.dst_harness import DstHarness, _cli_list  # noqa: E402
from devkit.testsuites.scenario import list_scenarios  # noqa: E402


@pytest.fixture(scope="module")
def results():
    """One run per scenario (the library is deterministic — one pass
    proves the verdicts; the replay test re-runs one scenario)."""
    out = {}
    for doc in list_scenarios():
        out[doc.scenario_id] = DstHarness(doc).run()
    return out


def test_every_verdict_matches_expectation(results) -> None:
    for sid, result in results.items():
        assert result.error is None, f"{sid}: {result.error}"
        assert result.verdict == result.expect, (
            f"{sid}: expected {result.expect}, got {result.verdict} "
            f"({result.verdict_class}) violations={result.violations}")
        assert result.verdict_class != "unexpected", sid


def test_red_scenarios_each_name_a_violation(results) -> None:
    for sid, result in results.items():
        if result.expect == "red":
            assert result.violations, f"{sid}: red without a violation"
            assert result.violations[0]["reason"], sid


def test_green_baseline_liveness_is_green(results) -> None:
    rep = results["green-baseline-seven-steps"].liveness
    assert rep["ok"] is True
    assert rep["settled_count"] >= 1
    assert rep["promotion_count"] >= 1
    assert rep["posterior_bump"] >= 1
    assert rep["identity_rate"] == 1.0


def test_self_settlement_form_is_detected(results) -> None:
    v = results["fi-01-self-settlement"].violations[0]
    assert v["invariant"] == "settlement-identity"
    assert "without a named grader" in v["reason"]


def test_session_settlement_form_is_detected(results) -> None:
    v = results["fi-08-session-conflict"].violations[0]
    assert v["invariant"] == "settlement-identity"
    assert "without a named grader" in v["reason"]


def test_oracle_starvation_form_is_detected(results) -> None:
    v = results["fi-07-oracle-missing"].violations[0]
    assert v["invariant"].startswith("liveness-")


def test_dts_sampling_diversity_holds(results) -> None:
    """rc7 R1b1: the sampling seam runs the real DTS selection
    law — two same-round draws advance (no fixed-order replay), so the
    form holds green."""
    result = results["fi-05-dts-replay"]
    assert result.verdict == "green"
    assert result.violations == []
    draws = [t["detail"]["sampled"] for t in result.trace
             if t["op"] in ("sample", "resample")]
    assert len(set(draws)) >= 2, draws


def test_stranded_scaffold_form_holds_green(results) -> None:
    """rc7 r1b2a: the loop dispatch authority runs the loop's own DTS
    draw + dispatch transaction — the scaffold claim is dispatched and
    the dispatch-covers-dispatchable property holds."""
    result = results["fi-09-scaffold-undispatched"]
    assert result.verdict == "green"
    assert result.violations == []
    dispatched = [t["detail"] for t in result.trace
                  if t["op"] == "loop_dispatch"]
    assert any(d.get("dispatched") for d in dispatched)


def test_typed_chain_compile_holds(results) -> None:
    """rc7 R1b1: the chain is compiled from the action_space
    vocabulary (typed actionType steps + typed plan) and minted with the
    typed dispatch action, so the typed-steps form holds green."""
    result = results["fi-06-steps-nonvocab"]
    assert result.verdict == "green"
    assert result.violations == []
    compiled = [t["detail"] for t in result.trace
                if t["op"] == "chain_compile"]
    assert compiled and all(a.startswith(("operator.", "orchestration."))
                            for a in compiled[0]["actions"])


def test_blind_settler_form_is_detected(results) -> None:
    v = results["fi-04-blind-settler"].violations[0]
    assert v["invariant"] == "settlement-identity"
    assert "blind-settler form" in v["reason"]


def test_failed_credit_form_is_detected(results) -> None:
    reasons = " | ".join(v["reason"]
                         for v in results["fi-03-failed-positive-credit"]
                         .violations)
    assert "trace cap" in reasons


def test_seed_replay_reproduces_verdict(results) -> None:
    doc = next(d for d in list_scenarios()
               if d.scenario_id == "fi-01-self-settlement")
    fresh = DstHarness(doc, seed=doc.seed).run()
    assert fresh.verdict == "red"
    assert fresh.verdict_class == "intended-red"
    assert [t["op"] for t in fresh.trace] == [
        t["op"] for t in results["fi-01-self-settlement"].trace]


def test_cli_list_prints_the_library(capsys) -> None:
    assert _cli_list() == 0
    out = capsys.readouterr().out
    assert "scenarios: 13" in out
    assert "green-baseline-seven-steps" in out
