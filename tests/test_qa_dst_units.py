# -*- coding: utf-8 -*-
"""tests/test_qa_dst_units.py — the DST-suite unit battery (fast, pure).

Covers the harness machinery itself (clock / variable resolution / stub
script / scenario model validation / property dispatch), the invariant
set against synthetic ledgers (each invariant's violation AND its
clean pass), and the liveness audit's quantities + stdlib fold. This is
the mutation-testing selection file (pyproject [tool.mutmut]) — it must
stay fast (no scenario e2e runs here; those live in
tests/test_qa_scenarios_e2e.py).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.testsuites.dst_harness import (  # noqa: E402
    HarnessClock, HarnessError, DstHarness)
from devkit.testsuites.invariants import InvariantSet  # noqa: E402
from devkit.testsuites.liveness import LivenessAudit  # noqa: E402
from devkit.testsuites.scenario import (  # noqa: E402
    ScenarioError, load_scenario, list_scenarios)


# ---- controlled clock -------------------------------------------------------


class TestHarnessClock:
    def test_fixed_origin_and_tick(self) -> None:
        clock = HarnessClock()
        assert clock.now_z() == "2026-12-25T00:00:00Z"
        assert clock.advance() == "2026-12-25T00:01:00Z"

    def test_advance_minutes(self) -> None:
        clock = HarnessClock()
        clock.advance(minutes=90)
        assert clock.now_z() == "2026-12-25T01:30:00Z"

    def test_no_wall_reads(self) -> None:
        clock = HarnessClock()
        first = clock.now()
        second = clock.now()
        assert first == second  # frozen between advances


# ---- harness variable resolution -------------------------------------------


class _HarnessShim:
    """The variable-resolution surface DstHarness.var needs (vars only)."""

    def __init__(self, vars: dict) -> None:
        self.vars = vars


class TestVarResolution:
    def test_template_resolves(self) -> None:
        h = _HarnessShim({"claim": "C-7"})
        assert DstHarness.var(h, "{claim}") == "C-7"

    def test_literal_passthrough(self) -> None:
        h = _HarnessShim({})
        assert DstHarness.var(h, "C-1") == "C-1"

    def test_unset_template_fails_loud(self) -> None:
        h = _HarnessShim({})
        with pytest.raises(HarnessError, match="undefined variable"):
            DstHarness.var(h, "{nope}")

    def test_none_is_empty(self) -> None:
        h = _HarnessShim({})
        assert DstHarness.var(h, None) == ""


# ---- scenario model ---------------------------------------------------------


class TestScenarioModel:
    def test_library_loads_and_is_sorted(self) -> None:
        docs = list_scenarios()
        assert len(docs) == 13
        ids = [d.scenario_id for d in docs]
        assert ids == sorted(ids)

    def test_library_profile(self) -> None:
        """5 fault scenarios expect red (the tr-air derived forms still
        open) + fi-02 / fi-05 / fi-06 / fi-09 (already-held pins: replay
        dedupe, DTS sampling diversity, typed chain compile, loop
        dispatch coverage) + the green baseline + the rc7 s0d
        env-overrides observability pin (a non-hook face) + the rc7 r1a2
        watcher-fault and declaration-completeness pins."""
        docs = {d.scenario_id: d for d in list_scenarios()}
        assert len(docs) == 13
        reds = [d for d in docs.values() if d.expect == "red"]
        greens = [d for d in docs.values() if d.expect == "green"]
        assert len(reds) == 5
        assert len(greens) == 8
        assert "green-baseline-seven-steps" in docs
        assert docs["green-baseline-seven-steps"].kind == "green"
        assert docs["env-overrides-nonempty"].kind == "green"
        assert docs["watcher-fault-react"].kind == "green"
        assert docs["seven-step-declaration-missing"].kind == "green"
        assert docs["fi-05-dts-replay"].expect == "green"
        assert docs["fi-06-steps-nonvocab"].expect == "green"
        assert docs["fi-09-scaffold-undispatched"].expect == "green"

    def test_every_scenario_declares_real_hooks(self) -> None:
        """Every hook-chain scenario deploys the real chain; the s0d
        observability pin and the r1a2 harness-face pins are the
        sanctioned non-hook exceptions (their faces are the overrides
        observer / the harness subscription + watcher surfaces, not the
        enforcement chain)."""
        non_hook = {
            "env-overrides-nonempty",
            "watcher-fault-react",
            "seven-step-declaration-missing",
        }
        for doc in list_scenarios():
            assert doc.hooks or doc.scenario_id in non_hook

    def test_bad_schema_refuses(self, tmp_path: Path) -> None:
        p = tmp_path / "s.yaml"
        p.write_text("schema: other/1\nid: x\nkind: fault\nops: []\n"
                     "expect: red\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="schema"):
            load_scenario(p)

    def test_unknown_op_refuses(self, tmp_path: Path) -> None:
        p = tmp_path / "s.yaml"
        p.write_text("schema: dst-scenario/1\nid: x\nkind: fault\n"
                     "expect: red\n"
                     "ops:\n  - {op: not_an_op}\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="unknown op"):
            load_scenario(p)

    def test_unknown_property_refuses(self, tmp_path: Path) -> None:
        p = tmp_path / "s.yaml"
        p.write_text("schema: dst-scenario/1\nid: x\nkind: fault\n"
                     "expect: red\nproperties: [made-up]\n"
                     "ops:\n  - {op: sample}\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="unknown property"):
            load_scenario(p)

    def test_unknown_hook_refuses(self, tmp_path: Path) -> None:
        p = tmp_path / "s.yaml"
        p.write_text("schema: dst-scenario/1\nid: x\nkind: fault\n"
                     "expect: red\nhooks: [nope]\n"
                     "ops:\n  - {op: sample}\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="unknown hook"):
            load_scenario(p)

    def test_bad_expect_refuses(self, tmp_path: Path) -> None:
        p = tmp_path / "s.yaml"
        p.write_text("schema: dst-scenario/1\nid: x\nkind: fault\n"
                     "expect: purple\nops:\n  - {op: sample}\n",
                     encoding="utf-8")
        with pytest.raises(ScenarioError, match="expect"):
            load_scenario(p)


# ---- invariants over synthetic ledgers ---------------------------------------


def _append(ws: Path, family: str, row: dict) -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    from rlvr import consolidated_ledger
    consolidated_ledger.append(ws, family, row)


def _base_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - {id: C-1, status: OPEN}\n", encoding="utf-8")
    return ws


def _wire_row(claim: str, *, settled=True, identity="kunglao-settler",
              oracle="pass", digest="d1") -> dict:
    return {"schema": "settlement-wire/1", "ts": "2026-12-25T00:00:00Z",
            "claim": claim, "identity": identity, "settled": settled,
            "oracle_verdict": oracle, "digest": digest}


class TestInvariants:
    def test_clean_ledger_passes_everything(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        assert InvariantSet().check(ws) == []

    def test_settlement_identity_empty_identity(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1", identity=""))
        vs = InvariantSet().check_one(ws, "settlement-identity")
        assert any("empty settler identity" in v.reason for v in vs)

    def test_settlement_identity_mismatch(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "runs" / "settlement-input-C-1.json").write_text(
            json.dumps({"identity": "kunglao-settler"}), encoding="utf-8")
        _append(ws, "settlement", _wire_row("C-1", identity="w-stub"))
        vs = InvariantSet().check_one(ws, "settlement-identity")
        assert any("blind wall was bypassed" in v.reason for v in vs)

    def test_credit_without_named_grader(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "experience", {
            "schema": "q-cell-obs/1", "ts": "2026-12-25T00:00:00Z",
            "claim": "C-1", "credit": 0.5})
        vs = InvariantSet().check_one(ws, "settlement-identity")
        assert any("without a named grader" in v.reason for v in vs)

    def test_credit_with_grader_passes(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "experience", {
            "schema": "q-cell-obs/1", "ts": "2026-12-25T00:00:00Z",
            "claim": "C-1", "credit": 0.5})
        _append(ws, "settlement", _wire_row("C-1"))
        vs = InvariantSet().check_one(ws, "settlement-identity")
        assert not [v for v in vs if "grader" in v.reason]

    def test_replayed_wire_digest(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1", digest="dup"))
        _append(ws, "settlement", _wire_row("C-1", digest="dup"))
        vs = InvariantSet().check_one(ws, "settlement-idempotent")
        assert any("replayed" in v.reason for v in vs)

    def test_failed_reward_above_trace_cap(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1", oracle="fail"))
        _append(ws, "settlement", {
            "schema": "rollout-ledger/1", "ts": "2026-12-25T00:00:00Z",
            "rollout_id": "round_credit/C-1", "reward": 0.9,
            "settlement": {"reward": 0.9}})
        vs = InvariantSet().check_one(ws, "failed-credit-sign")
        assert any("trace cap" in v.reason for v in vs)

    def test_failed_capped_trace_passes(self, tmp_path: Path) -> None:
        """The sanctioned refuted-with-evidence trace (≤ 0.05) passes."""
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1", oracle="fail"))
        _append(ws, "settlement", {
            "schema": "rollout-ledger/1", "ts": "2026-12-25T00:00:00Z",
            "rollout_id": "round_credit/C-1", "reward": 0.01,
            "settlement": {"reward": 0.01}})
        assert InvariantSet().check_one(ws, "failed-credit-sign") == []

    def test_untyped_chain_action(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-1", "status": "open", "claim": "C-1",
            "family": "static_recovery",
            "action": "read the listing and find the packer",
            "dispatch_id": "d1", "agent": "w-stub"})
        vs = InvariantSet().check_one(ws, "decision-receipt-typed")
        assert any("vocabulary member" in v.reason for v in vs)

    def test_typed_chain_action_passes(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-1", "status": "open", "claim": "C-1",
            "family": "static_recovery", "action": "operator.observe",
            "dispatch_id": "d1", "agent": "w-stub"})
        assert InvariantSet().check_one(ws, "decision-receipt-typed") == []

    def test_chain_without_receipt(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "chains", {
            "schema": "rollout-chain/1", "ts": "2026-12-25T00:00:00Z",
            "chain_id": "rl-2", "status": "open", "claim": "C-1",
            "family": "static_recovery", "action": "operator.observe",
            "dispatch_id": "", "agent": "w-stub"})
        vs = InvariantSet().check_one(ws, "decision-receipt-typed")
        assert any("no dispatch receipt" in v.reason for v in vs)

    def test_promotion_without_fact(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "claim-register.yaml").write_text(
            "claims:\n  - {id: C-1, status: PROVEN}\n", encoding="utf-8")
        vs = InvariantSet().check_one(ws, "promotion-traceable")
        assert any("promoting fact id invisible" in v.reason for v in vs)

    def test_promotion_with_fact_passes(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "claim-register.yaml").write_text(
            "claims:\n  - {id: C-1, status: PROVEN}\n", encoding="utf-8")
        facts = ws / "facts"
        facts.mkdir()
        (facts / "F001.md").write_text(
            "---\nid: F001-fact\nclaim_id: C-1\nstatus: PROVEN\n---\n",
            encoding="utf-8")
        assert InvariantSet().check_one(ws, "promotion-traceable") == []

    def test_posterior_ts_regression(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "knowledge", {
            "schema": "posterior-store/1", "ts": "2026-12-25T01:00:00Z",
            "arm_key": "a", "fingerprint": "f", "credit": 0.4})
        _append(ws, "knowledge", {
            "schema": "posterior-store/1", "ts": "2026-12-25T00:00:00Z",
            "arm_key": "a", "fingerprint": "f", "credit": 0.5})
        vs = InvariantSet().check_one(ws, "posterior-monotone")
        assert any("regressed" in v.reason for v in vs)

    def test_posterior_credit_out_of_band(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "knowledge", {
            "schema": "posterior-store/1", "ts": "2026-12-25T00:00:00Z",
            "arm_key": "a", "fingerprint": "f", "credit": 1.5})
        vs = InvariantSet().check_one(ws, "posterior-monotone")
        assert any("clamp wall" in v.reason for v in vs)

    def test_failed_posterior_cap(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1", oracle="fail"))
        _append(ws, "knowledge", {
            "schema": "posterior-store/1", "ts": "2026-12-25T00:00:00Z",
            "arm_key": "a", "fingerprint": "f", "credit": 0.9,
            "claim": "C-1"})
        vs = InvariantSet().check_one(ws, "posterior-monotone")
        assert any("above the trace cap" in v.reason for v in vs)

    def test_alpha_moved_without_observation(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        (ws / "runs" / "posteriors.yaml").write_text(
            "cases:\n  case-9:\n    alpha: 3.0\n    beta: 1.0\n",
            encoding="utf-8")
        _append(ws, "experience", {
            "schema": "case-observation/1", "ts": "2026-12-25T00:00:00Z",
            "case_id": "case-9", "claim_id": "C-1", "passed": False})
        vs = InvariantSet().check_one(ws, "posterior-monotone")
        assert any("alpha-reversal" in v.reason for v in vs)

    def test_session_identity_settlement(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row(
            "C-1", identity="session:s-123"))
        vs = InvariantSet().check_one(ws, "settler-session-registration")
        assert any("session-process identity" in v.reason for v in vs)

    def test_unknown_invariant_refuses(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        with pytest.raises(ValueError, match="unknown invariant"):
            InvariantSet().check_one(ws, "made-up")


# ---- liveness audit ----------------------------------------------------------


class TestLivenessAudit:
    def test_starved_workspace_is_red(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        warns: list[str] = []
        report = LivenessAudit(ws, warn_sink=warns.append).audit()
        assert not report.ok
        assert report.settled_count == 0
        assert report.promotion_count == 0
        assert report.engine == "stdlib-fold"
        assert warns  # the fold degradation is LOUD, never silent

    def test_healthy_workspace_is_green(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1"))
        _append(ws, "knowledge", {
            "schema": "posterior-store/1", "ts": "2026-12-25T00:00:00Z",
            "arm_key": "a", "fingerprint": "f", "credit": 0.4})
        (ws / "claim-register.yaml").write_text(
            "claims:\n  - {id: C-1, status: PROVEN}\n", encoding="utf-8")
        report = LivenessAudit(ws, warn_sink=lambda _m: None).audit()
        assert report.ok
        assert report.settled_count == 1
        assert report.promotion_count == 1
        assert report.posterior_bump == 1
        assert report.identity_rate == 1.0

    def test_identity_rate_counts_anonymous(self, tmp_path: Path) -> None:
        ws = _base_ws(tmp_path)
        _append(ws, "settlement", _wire_row("C-1"))
        _append(ws, "settlement", _wire_row("C-2", identity="",
                                            digest="d2"))
        report = LivenessAudit(ws, warn_sink=lambda _m: None).audit()
        assert report.identity_rate == 0.5
        assert not report.ok


# ---- harness verdict machinery ------------------------------------------------


class TestHarnessVerdicts:
    def _mini_scenario(self, tmp_path: Path, expect: str) -> Path:
        p = tmp_path / "mini.yaml"
        p.write_text(
            "schema: dst-scenario/1\nid: mini\nkind: fault\n"
            f"expect: {expect}\nproperties: []\n"
            "ops:\n  - op: advance_clock\n    minutes: 1\n",
            encoding="utf-8")
        return p

    def test_green_run(self, tmp_path: Path) -> None:
        doc = load_scenario(self._mini_scenario(tmp_path, "green"))
        result = DstHarness(doc).run()
        assert result.verdict == "green"
        assert result.verdict_class == "intended-green"
        assert result.error is None

    def test_expect_mismatch_is_unexpected(self, tmp_path: Path) -> None:
        doc = load_scenario(self._mini_scenario(tmp_path, "red"))
        result = DstHarness(doc).run()
        assert result.verdict == "green"  # nothing declared -> holds
        assert result.verdict_class == "unexpected"

    def test_unknown_property_fails_loud(self, tmp_path: Path) -> None:
        """The scenario model refuses unknown properties at load, so the
        harness face raises only for a programmatic misuse."""
        doc = load_scenario(self._mini_scenario(tmp_path, "green"))
        h = DstHarness(doc)
        with pytest.raises(HarnessError, match="unknown property"):
            h.check_property("made-up")

    def test_seed_replay_is_deterministic(self, tmp_path: Path) -> None:
        doc = load_scenario(self._mini_scenario(tmp_path, "green"))
        r1 = DstHarness(doc, seed=7).run()
        r2 = DstHarness(doc, seed=7).run()
        assert r1.verdict == r2.verdict
        assert r1.trace == r2.trace


# ---- scenario validation edge branches (s0d mutation strengthening) --------

class TestScenarioValidationEdges:
    def _write(self, tmp_path: Path, text: str) -> Path:
        p = tmp_path / "s.yaml"
        p.write_text(text, encoding="utf-8")
        return p

    def test_unreadable_and_non_mapping_refuse(self, tmp_path: Path) -> None:
        from devkit.testsuites.scenario import ScenarioError, load_scenario

        with pytest.raises(ScenarioError, match="unreadable"):
            load_scenario(tmp_path / "absent.yaml")
        p = tmp_path / "list.yaml"
        p.write_text("- not\n- a\n- mapping\n", encoding="utf-8")
        with pytest.raises(ScenarioError, match="not a mapping"):
            load_scenario(p)

    def test_missing_id_bad_kind_empty_ops_refuse(self, tmp_path: Path) -> None:
        from devkit.testsuites.scenario import ScenarioError, load_scenario

        p = self._write(tmp_path, "schema: dst-scenario/1\nkind: fault\n"
                                  "expect: red\nops:\n  - {op: sample}\n")
        with pytest.raises(ScenarioError, match="missing id"):
            load_scenario(p)
        p = self._write(tmp_path, "schema: dst-scenario/1\nid: x\n"
                                  "kind: maybe\nexpect: red\n"
                                  "ops:\n  - {op: sample}\n")
        with pytest.raises(ScenarioError, match="kind must be"):
            load_scenario(p)
        p = self._write(tmp_path, "schema: dst-scenario/1\nid: x\n"
                                  "kind: fault\nexpect: red\nops: []\n")
        with pytest.raises(ScenarioError, match="empty op program"):
            load_scenario(p)

    def test_minimal_scenario_defaults_and_seed(self, tmp_path: Path) -> None:
        from devkit.testsuites.scenario import load_scenario

        p = self._write(tmp_path, "schema: dst-scenario/1\nid: x\n"
                                  "kind: green\nexpect: green\n"
                                  "ops:\n  - {op: advance_clock}\n")
        doc = load_scenario(p)
        assert doc.scenario_id == "x"
        assert doc.hooks == () and doc.properties == ()
        assert doc.faults == {} and doc.seed == 0
        p.write_text(p.read_text(encoding="utf-8") + "seed: 9\n",
                     encoding="utf-8")
        assert load_scenario(p).seed == 9

    def test_scenario_dir_is_the_library_and_listing_sorts(
            self, tmp_path: Path) -> None:
        from devkit.testsuites.scenario import (
            list_scenarios, scenario_dir)

        assert scenario_dir().name == "scenarios"
        assert any(p.suffix == ".yaml" for p in scenario_dir().iterdir())
        for name, sid in (("b.yaml", "b-id"), ("a.yaml", "a-id")):
            (tmp_path / name).write_text(
                "schema: dst-scenario/1\nid: " + sid + "\nkind: green\n"
                "expect: green\nops:\n  - {op: advance_clock}\n",
                encoding="utf-8")
        docs = list_scenarios(tmp_path)
        assert [d.scenario_id for d in docs] == ["a-id", "b-id"]
