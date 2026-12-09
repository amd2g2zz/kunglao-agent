# -*- coding: utf-8 -*-
"""tests/test_mock_round_harness.py — the mock-loop release-gate instrument.

Each test names the defect it catches:

  - success-scenario wiring defects: any loop face the harness fails to
    drive (dispatch observation, blind settlement, q-cell bank, growth
    mints, cadence) leaves an S-criterion FAIL row;
  - wall-clock leakage into verdicts: a same-seed replay must produce
    byte-identical round-verdict docs;
  - silent-zero stop faces: an F1-silenced round must leave the launch
    stash visible AND the dispatch barrier rejecting (ringing), never a
    quiet zero;
  - silently swallowed ledger faults: an F2 append fault must surface a
    loud bank receipt and reconcile once the fault lifts;
  - pending-masquerading-green: an F3 broken oracle client must route
    infra-dead with zero green counts;
  - censored-data pollution: an F4 dead worker must bank NO posterior
    mass and its terminal claim must carry a loud (failing) S1 row;
  - learning-is-decorative: the on/off ablation must reproducibly
    separate the selection distributions (the S3 audit finding).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mock_round_harness as mh  # noqa: E402


@pytest.fixture()
def unit(tmp_path: Path) -> Path:
    return mh.fixture_unit()


# ------------------------------------------------------- success scenario

class TestSuccessScenario:
    def test_two_round_success_sets_s1_s2_s4_s5_pass(self, unit,
                                                     tmp_path):
        """A wiring defect in any driven face (dispatch observation,
        blind settlement, q-cell bank, mints, cadence) leaves the
        round-verdict rows FAIL — this is the instrument's own GREEN."""
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=2)
        r1, r2 = run["rounds"]
        assert run["growth"]["mint_claim"].get("minted"), run["growth"]
        assert run["growth"]["mint_oracle"].get("armed") is True
        cad = run["growth"]["cadence"]
        assert cad.get("reason") == "ok" and cad.get("ran") is True
        for r in (r1, r2):
            assert r["verdict"]["S1"] is True, r
            assert r["verdict"]["S2"] is True, r
            assert r["verdict"]["S4"] is True, r
            assert r["verdict"]["S5"] is True, r

    def test_negative_settlement_lands_in_sampler_pools(self, unit,
                                                        tmp_path):
        """The growth-loop acceptance, assertion three: a dispatched claim settling NEGATIVE
        records ONE class-level dead end into the pools the
        method-family sampler reads (read back via negative_pools — the
        sampler's own duck type). Isolated micro-workspace: the refuted
        settlement must not touch the measurement workspace's mass."""
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=2)
        neg = run["growth"]["negative_pool"]
        assert neg.get("row") is True, neg
        assert neg.get("pool") is True, neg
        assert neg.get("settled") is True, neg
        assert neg.get("transition_to") in ("NEGATIVE", "REFUTED"), neg
        # the negative face settles its OWN minted claim in its own
        # micro-workspace — never one of the scenario rounds' claims
        settled_claims = {str(r["settle"].get("claim_transition", {})
                              .get("claim") or "")
                          for r in run["rounds"]}
        assert neg.get("claim") not in (settled_claims - {""}), neg

    def test_failing_ruling_still_settles_polarity(self, unit, tmp_path):
        """A refuted round (oracle fail) settles a polarity row too — a
        NEGATIVE result is a settlement, not a NEUTRAL one."""
        scenario = tmp_path / "scenario.yaml"
        scenario.write_text(
            "schema: mock-round-scenario/1\n"
            "rounds:\n"
            "- round: 1\n  claim: C-001\n  act: fail\n  oracle: fail\n",
            encoding="utf-8")
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=1,
                               scenario_path=scenario)
        assert run["rounds"][0]["verdict"]["S1"] is True
        settle = run["rounds"][0]["settle"]
        assert settle.get("settled") is True
        assert settle.get("claim_transition", {}).get("to") == "REFUTED"

    def test_same_seed_replay_is_byte_identical(self, unit, tmp_path):
        """Wall-clock leakage into verdicts: a same-seed replay must
        reproduce byte-identical round-verdict docs."""
        docs = []
        for i in (1, 2):
            out = tmp_path / f"replay-{i}"
            mh.run_scenarios(unit, out, rounds=2, seed=7)
            ws = out / "ws-seed-7"
            docs.append([
                (p.relative_to(ws), p.read_bytes())
                for p in sorted((ws / "runs" / "round-verdict")
                                .glob("round-*.json"))])
        assert docs[0] == docs[1]


# ------------------------------------------------------------- faults

class TestFaultHooks:
    def test_f1_silenced_stop_rings_visible_and_rejects(self, unit,
                                                        tmp_path):
        """A silent-zero stop face: the silenced round must leave the
        launch stash visible (pending_step names the claim) AND the
        dispatch barrier rejecting the next dispatch."""
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=1,
                               faults={"f1"})
        checks = run["rounds"][0]["f1_checks"]
        assert checks["pending_step"] == "C-001"
        assert checks["barrier_allowed"] is False
        assert checks["ringing"] is True

    def test_f2_append_fault_is_loud_then_reconciles(self, unit,
                                                     tmp_path):
        """A silently swallowed ledger fault: the bank receipt under the
        append fault is loud (appended=false + reason), and the shipped
        ledger-correction face (q_cells.amend_settlement) moves the
        dispatch's banked mass to the settled value once the fault
        lifts."""
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=1,
                               faults={"f2"})
        f2 = run["rounds"][0]["f2"]
        assert f2["loud"] is True, f2
        assert f2["during"]["appended"] is False, f2
        assert f2["during"]["reason"], f2
        assert f2["reconcile"]["appended"] is True, f2
        assert f2["reconcile"]["beta_updated"] is True, f2
        did = run["rounds"][0]["dispatch_id"]
        from rlvr import q_cells
        ws = Path(run["workspace"])
        success, _failure, n = q_cells.banked_mass(ws, did)
        assert success > 0.0 and n > 0

    def test_f3_broken_client_routes_infra_dead_never_green(
            self, unit, tmp_path):
        """Pending-masquerading-green: a broken oracle client must be a
        loud infra-dead cadence with zero green counts."""
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=1,
                               faults={"f3"})
        cad = run["growth"]["cadence"]
        assert cad.get("reason") == "client_broken", cad
        assert cad.get("ran") is True
        counts = cad.get("counts") or {}
        assert counts.get("green") == 0, counts

    def test_f4_dead_worker_banks_no_mass_and_s1_fails(self, unit,
                                                       tmp_path):
        """Censored-data pollution: the dead worker's claim censors
        (DEFERRED), banks zero posterior mass, and its terminal state
        carries a loud FAILING S1 row (a polarity row is still owed)."""
        scenario = tmp_path / "scenario.yaml"
        scenario.write_text(
            "schema: mock-round-scenario/1\n"
            "rounds:\n"
            "- round: 1\n  claim: C-001\n  act: die\n",
            encoding="utf-8")
        run = mh.run_scenarios(unit, tmp_path / "run", rounds=1,
                               scenario_path=scenario)
        import yaml
        doc = yaml.safe_load(
            (Path(run["workspace"]) / "claim-register.yaml")
            .read_text(encoding="utf-8"))
        status = {str(c.get("id")): str(c.get("status"))
                  for c in doc["claims"]}
        assert status["C-001"] == "DEFERRED"
        assert mh._cell_mass(Path(run["workspace"])) == 0.0
        assert run["rounds"][0]["verdict"]["S1"] is False
        assert run["rounds"][0]["verdict"]["S2"] is False


# ------------------------------------------------------------- ablation

class TestAblation:
    def test_learning_on_off_reproducibly_separate(self, unit, tmp_path):
        """The learning-is-decorative defect (S3): the same scenario
        under the armed sampler vs the uniform scheduler must give
        different selection weight vectors, identically on replay."""
        first = mh.run_ablation(unit, tmp_path / "a1", rounds=2)
        assert first["differ"] is True, first["delta"]
        second = mh.run_ablation(unit, tmp_path / "a2", rounds=2,
                                 seed=first["seed"])
        assert second["distribution_on"] == first["distribution_on"]
        assert second["distribution_off"] == first["distribution_off"]
        assert second["delta"] == first["delta"]

    def test_ablation_completes_the_s3_row_in_place(self, unit,
                                                    tmp_path):
        """A lost ablation result: after the ablation pass the S3 rows
        in both workspaces' round docs carry the delta verdict (the
        pre-ablation rows recorded the honest pending gap)."""
        summary = mh.run_ablation(unit, tmp_path / "ab", rounds=2)
        for key in ("on", "off"):
            ws = Path(summary[key]["workspace"])
            doc = json.loads(
                (ws / "runs" / "round-verdict" / "round-1.json")
                .read_text(encoding="utf-8"))
            s3 = [c for c in doc["criteria"]
                  if c["criterion"] == "S3"]
            assert s3 and s3[0]["passed"] is True, doc
            assert "delta" in s3[0]["detail"]


# ---------------------------------------------------------- fixture/tick

class TestFixtureAndJoin:
    def test_fixture_stages_a_verdictable_workspace(self, unit, tmp_path):
        """Fixture rot against the intake contract: the staged
        workspace must pass convergence decide's non-degenerate gate
        (a rotted template would hard-exit as an empty workspace)."""
        import convergence_check
        ws = mh.seed_workspace(unit, tmp_path / "ws")
        decision = convergence_check.decide(ws)
        assert decision.get("decision") in {"DISPATCH", "BLOCKED",
                                            "DRAIN", "CONVERGED",
                                            "STALE", "DRAIN-STALLED"}

    def test_tick_summary_join_is_explicit_while_pending(self, unit,
                                                         tmp_path):
        """A silent join: the harness's join receipt must always be
        explicit — the live row now that the tick-summary face has
        merged (executed true/false, never silent), the explicit
        pending row before that (never a silent success, never a
        missing receipt)."""
        out = tmp_path / "run"
        run = mh.run_scenarios(unit, out, rounds=1)
        ts = run["rounds"][0]["tick_summary"]
        assert ts == {"executed": True, "reason": ""}
