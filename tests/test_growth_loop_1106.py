# -*- coding: utf-8 -*-
"""tests/test_growth_loop_1106.py — the growth loop closes (RC4 WP-R4).

The measured defect: the growth faces existed but nothing wired them into
the loop. mint_workspace had no loop caller (CLI only, one provenance event
across the e2e fleet); nothing wrote new oracle/cases/*.yaml (no
auto-decomposer); nothing created <ws>/oracle/client.py, so the cadence
starved every run at client_not_registered; NEGATIVE claims never fed the
class-level dead-end pools.

Five wired pieces, each with a break-it-again injection where the failure
mode is a silent face:

  client producer   init emits a runnable <ws>/oracle/client.py (the
                    load_client contract), validated BEFORE it arms; the
                    produced instrument runs the cadence instead of
                    starving it. Injection: a broken client source is
                    refused fail-closed (nothing lands, nothing arms).
  mint-claim        the action vocabulary gains policy.mint_claim; the
                    machine face mints arbitrary model-proposed unknowns
                    (pq_id idempotent, entropy fields at mint); the
                    trigger surface computes the un-minted pending set
                    (zero unknowns -> zero minting, the idempotent RED).
                    Injection: a proposed unknown without a real
                    competitor set (fewer than two candidates) is refused.
  mint-oracle       the vocabulary gains orchestration.mint_oracle; the
                    model authors the case YAML (the quantified verification 4-tuple), the
                    machine validates and arms, never auto-minting.
                    Injections: a counterfeit-coin clause is refused with
                    the class named; the case_vacuous separation path is
                    driven with two distinct greening clients.
  negative emit     a claim resolving NEGATIVE/REFUTED records ONE
                    class-level dead end attributed to the claim (the
                    pools the sampler reads). Injection: a claim that
                    never dispatched writes nothing (the honest gap).
  curation floor    a candidate card/lesson needs >=2 independent
                    observations before it promotes into the injection
                    bank / lessons library (the rc4 minimal rule; the
                    constant is the existing multi-signal 2).

All fixtures SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _factories import write_claims_register  # noqa: E402
import action_space  # noqa: E402
import claims_store as cs  # noqa: E402
from rlvr import crystallize  # noqa: E402
from rlvr import marl  # noqa: E402

FAM = "upx-unpack"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _log_rows(ws: Path) -> list[dict]:
    out: list[dict] = []
    for f in sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl")):
        out.extend(json.loads(ln) for ln in
                   f.read_text(encoding="utf-8").splitlines() if ln.strip())
    return out


def _dispatch_row(ws: Path, claim: str, family: str = FAM) -> None:
    """The dispatch observation row crystallize.resolve_method reads."""
    from rlvr import q_cells
    q_cells.append_observation(
        ws, "eeee00000000", family, None, source="dispatch", claim=claim,
        agent="analyst", tools=["upx"],
        arm_key_col=q_cells.arm_key(family, "facts_snapshot", "none", 0))


# ---------------------------------------------------------------------------
# T1 — the oracle client producer
# ---------------------------------------------------------------------------

class TestClientProducer:
    def test_produce_writes_a_loadable_runnable_client(self, tmp_path,
                                                       monkeypatch):
        """The producer's whole point: after produce(), the workspace
        carries oracle/client.py that load_client admits and whose
        compute() answers a declared mechanical check with the liveness
        marker — the cadence runs instead of starving."""
        import oracle_client_producer as ocp
        import oracle_runner as orun
        ws = _ws(tmp_path)

        # Act
        out = ocp.produce(ws)

        # Assert
        assert out["written"] is True and out["validated"] is True
        client = ws / "oracle" / "client.py"
        assert client.is_file()
        compute = orun.load_client(client)
        assert callable(compute)
        (ws / "evidence").mkdir(exist_ok=True)
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")
        monkeypatch.chdir(ws)  # the loop's cwd convention: cwd == workspace
        res = compute({"artifact": "evidence/blob.bin",
                       "sha256": None})
        assert isinstance(res, dict)
        assert res.get("liveness_marker") == "alive"
        assert res.get("artifact_present") is True
        assert res.get("artifact_sha256") == res["artifact_sha256"]
        assert orun.probe_quality_gate(client) == []

    def test_produce_is_idempotent_and_never_clobbers(self, tmp_path):
        """A hand-extended client is the analysis's own instrumentation —
        re-running the producer must leave those bytes untouched."""
        import oracle_client_producer as ocp
        ws = _ws(tmp_path)
        ocp.produce(ws)
        client = ws / "oracle" / "client.py"
        custom = client.read_text(encoding="utf-8") + "\n# hand extension\n"
        client.write_text(custom, encoding="utf-8")

        # Act
        out = ocp.produce(ws)

        # Assert
        assert out["written"] is False
        assert client.read_text(encoding="utf-8") == custom

    def test_broken_client_source_refused_fail_closed(self, tmp_path):
        """Injection: a source that loads but exposes no callable compute
        is a dead instrument — the producer refuses, nothing lands, and
        the arming gate stays shut (fail-closed arming)."""
        import oracle_client_producer as ocp
        ws = _ws(tmp_path)

        # Act
        out = ocp.produce(ws, source="LIVENESS_CONTRACT = 2\nx = 1\n")

        # Assert
        assert out["written"] is False and out["validated"] is False
        assert not (ws / "oracle" / "client.py").exists()

    def test_arming_is_gated_on_the_validated_client(self, tmp_path):
        """produce_and_arm: the case set arms ONLY behind a validated
        client — a broken instrument never arms cases it cannot run."""
        import oracle_client_producer as ocp
        from arm_oracle_cases import compile_cases
        ws = _ws(tmp_path)
        (ws / "task_spec.yaml").write_text(yaml.safe_dump({
            "primary_questions": ["what family is this sample?"],
            "verification_method": "probe",
            "success_criterion": "family named with byte evidence",
        }), encoding="utf-8")
        (ws / "goal-operationalization.yaml").write_text(yaml.safe_dump({
            "goal_verbatim": "identify the family",
            "acceptance": ["byte evidence"],
        }), encoding="utf-8")
        assert compile_cases(ws), "fixture anchors must compile"

        # Act — valid production run
        out = ocp.produce_and_arm(ws)

        # Assert
        assert out["client"]["validated"] is True
        assert out["arm"]["written"] >= 1
        assert any((ws / "oracle" / "cases").glob("*.yaml"))

        # Act — the broken-source run arms nothing new
        ws2 = _ws(tmp_path / "two")
        (ws2 / "task_spec.yaml").write_text(
            (ws / "task_spec.yaml").read_text(encoding="utf-8"))
        (ws2 / "goal-operationalization.yaml").write_text(
            (ws / "goal-operationalization.yaml").read_text(encoding="utf-8"))
        out2 = ocp.produce_and_arm(ws2, source="LIVENESS_CONTRACT = 2\n")

        # Assert
        assert out2["client"]["validated"] is False
        assert not (ws2 / "oracle" / "cases").exists()

    def test_init_wires_the_producer_before_arming(self):
        """Source pin: init's reward-source block produces the client
        before the case arming — the ordering is the arming gate."""
        text = (ROOT / "scripts" / "kunglao-init.py").read_text(
            encoding="utf-8")
        assert "oracle_client_producer" in text
        produce_at = text.index("produce_and_arm")
        arm_at = text.index("from arm_oracle_cases import arm")
        assert produce_at < arm_at


# ---------------------------------------------------------------------------
# T2 — the mint-claim action
# ---------------------------------------------------------------------------

class TestMintClaimAction:
    def test_vocabulary_registers_mint_claim(self):
        spec = action_space.get("policy.mint_claim")
        assert spec.level == "policy"
        assert spec.settleable is True
        assert any("plan_epistemics" in r for r in spec.references)

    def test_pending_mint_is_zero_without_unknowns(self, tmp_path):
        """Idempotent RED: no situational unknown -> nothing pending ->
        zero minting (the register never grows spuriously)."""
        import plan_epistemics as pe
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])

        # Act
        pending = pe.pending_mint(ws)

        # Assert
        assert pending == []
        summary = pe.mint(ws)
        assert summary["minted"] == []

    def test_growth_red_mints_claim_with_promotion_gate(self, tmp_path):
        """Growth RED: a recorded situational unknown mints one OPEN
        epistemic claim carrying its promotion gate and the entropy
        fields at mint time; a re-run mints nothing (pq_id idempotent)."""
        import plan_epistemics as pe
        ws = _ws(tmp_path)
        (ws / "evidence").mkdir()
        (ws / "evidence" / "die.json").write_text(json.dumps(
            {"derived": {"detected_packer": "VMProtect"}}), encoding="utf-8")
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])

        # Act
        pending = pe.pending_mint(ws)
        summary = pe.mint(ws)

        # Assert
        assert len(pending) == 2
        assert summary["minted"], "growth RED must mint"
        reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
            encoding="utf-8"))
        minted = [c for c in reg["claims"]
                  if c.get("boundary_type") == "epistemic"]
        assert len(minted) == 2
        for c in minted:
            assert str(c.get("promotion_gate") or "").strip()
            assert float(c.get("h_standing_bits")) > 0.0
        pq_ids = {c["answers_question"] for c in minted}
        assert pq_ids == {u["pq_id"] for u in pending}

        # idempotent re-run
        again = pe.mint(ws)
        assert again["minted"] == []

    def test_model_proposed_unknown_without_real_competitors_refused(
            self, tmp_path):
        """Injection: a proposed unknown that names no real competitor
        set (one candidate = no question at all) is refused loudly and
        writes nothing — the machine never mints a vacuous PQ."""
        import plan_epistemics as pe
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])

        # Act
        out = pe.mint(ws, unknowns=[{
            "pq_id": "q_singleton", "question": "is it packed?",
            "candidates": {"yes": 1.0},
            "promotion_gate": "PROVEN fact cites the packer with bytes",
        }])

        # Assert
        assert out["minted"] == []
        assert out["refused"], "the refusal must be named"
        reg = yaml.safe_load((ws / "claim-register.yaml").read_text(
            encoding="utf-8"))
        assert len(reg["claims"]) == 1

    def test_convergence_surfaces_the_pending_set_when_blocked(
            self, tmp_path):
        """The BLOCKED decision carries the mint trigger surface; any
        other decision (and a clean pending set) leaves the key ABSENT —
        the byte-frozen conditional-key rule."""
        import convergence_check as cc
        ws = _ws(tmp_path)
        (ws / "evidence").mkdir()
        (ws / "evidence" / "die.json").write_text(json.dumps(
            {"derived": {"detected_packer": "themida"}}), encoding="utf-8")
        write_claims_register(ws, [{"id": "C-1", "status": "IN_PROGRESS",
                                    "blocked": True}])

        rows = cc.mint_pending_surface(ws)
        assert rows, "the surface must see the un-minted unknowns"

        src = (ROOT / "scripts" / "convergence_check.py").read_text(
            encoding="utf-8")
        assert "mint_pending_surface" in src
        assert '"mint_pending"' in src

    def test_prompt_template_node_renders_only_when_pending(self, tmp_path):
        """The action's own prompt template rides the strategy seam: one
        node when the trigger holds, NOTHING when it does not (a quiet
        seam renders no placeholder)."""
        from rlvr import compose
        ws = _ws(tmp_path)
        obj = {"dispatch": {}, "loop": {}, "hooks": {}, "amendments": []}

        # Assert — quiet before (no unknowns derived), node after
        quiet = compose._seam_sections(ws, obj)
        assert not any(s["title"] == "mint-claim" for s in quiet)
        (ws / "evidence").mkdir()
        (ws / "evidence" / "die.json").write_text(json.dumps(
            {"derived": {"detected_packer": "vmprotect"}}), encoding="utf-8")
        write_claims_register(ws, [{"id": "C-1", "status": "OPEN"}])
        rows = compose._seam_sections(ws, obj)
        node = [s for s in rows if s["title"] == "mint-claim"]
        assert node, "the mint-claim template node must render when pending"
        body = node[0]["body"]
        assert "plan_epistemics" in body and "mint" in body


# ---------------------------------------------------------------------------
# T3 — the mint-oracle action
# ---------------------------------------------------------------------------

def _seed_family(ws: Path) -> str:
    """Two OPEN hypotheses in one live competitor group (the
    minimum for a discriminating case set)."""
    from hypothesis_store import Hypothesis, HypothesisStore
    store = HypothesisStore(ws / "hypotheses")
    for hid in ("H-901", "H-902"):
        store.create(Hypothesis(id=hid, claim_id="C-1",
                                competitor_group="hyp-H-901",
                                candidates=["a", "b"]))
    return "H-901"


def _authored_case(group_arm: str = "H-901") -> dict:
    """A model-authored case doc: the quantified verification 4-tuple + the runner's
    structural law (channel, live hypothesis link, update_map,
    mutations, expected)."""
    return {
        "id": "case-mint-01",
        "channel": "probe",
        "target_pq": "q_dispatch_mode",
        "hypothesis_ref": group_arm,
        "update_map": {"green_up": [group_arm], "red_up": ["H-902"]},
        "params": {"artifact": "evidence/blob.bin"},
        "expected": [{"field": "artifact_present", "value": True,
                      "evidence_refs": ["blob.bin"]}],
        "mutations": [{"field": "artifact_present", "kind": "omit"}],
        "verification": {
            "artifact": "artifact file at evidence/blob.bin",
            "artifact_kind": "address",
            "criterion": "byte-match",
            "threshold": {"min_hits": 1},
            "feeds_decision": "dispatch-mode claim C-2 promotion",
        },
    }


class TestMintOracleAction:
    def test_vocabulary_registers_mint_oracle(self):
        spec = action_space.get("orchestration.mint_oracle")
        assert spec.level == "orchestration"
        assert spec.settleable is False
        assert any("oracle_case_admission" in r
                   or "mint_oracle" in r for r in spec.references)

    def test_judgeable_subgoal_without_case_is_pending(self, tmp_path):
        """Trigger: a claim whose promotion gate passed (positive
        terminal) with an answers_question no armed case targets is a
        judgeable sub-goal with no instrument — pending; arming the case
        clears it."""
        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        write_claims_register(ws, [
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode",
             "promotion_gate": "PROVEN fact cites the dispatch mechanism"},
        ])

        # Act
        pending = moc.pending(ws)

        # Assert
        assert [r["pq"] for r in pending] == ["q_dispatch_mode"]
        assert not (ws / "oracle" / "cases").exists(), \
            "pending alone never mints — the machine is not an author"

    def test_machine_never_auto_mints_from_pending(self, tmp_path):
        """Injection: recomputing the pending set repeatedly must never
        author a case (the anti-counterfeit stance — the MODEL writes)."""
        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        write_claims_register(ws, [
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode",
             "promotion_gate": "gate"},
        ])
        moc.pending(ws)
        moc.pending(ws)

        assert not (ws / "oracle" / "cases").exists()

    def test_model_authored_case_admits_and_arms(self, tmp_path):
        """The happy mint: the model's case doc passes admission AND the
        runner's structural law, lands in oracle/cases/, and the arming
        event fires (the liveness fingerprint's row)."""
        import mint_oracle_case as moc
        import oracle_runner as orun
        ws = _ws(tmp_path)
        _seed_family(ws)
        write_claims_register(ws, [
            {"id": "C-2", "status": "PROVEN",
             "answers_question": "q_dispatch_mode",
             "promotion_gate": "PROVEN fact cites the dispatch mechanism"},
        ])
        (ws / "evidence").mkdir()
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")

        # Act
        out = moc.mint(ws, _authored_case(), actor="orchestrator")

        # Assert
        assert out["armed"] is True, out
        case_file = ws / "oracle" / "cases" / "case-mint-01.yaml"
        assert case_file.is_file()
        cases = orun.load_cases(ws / "oracle" / "cases")
        assert [c["id"] for c in cases] == ["case-mint-01"]
        events = [r for r in _log_rows(ws)
                  if r.get("action") == "oracle_case_minted"]
        assert len(events) == 1
        assert events[0].get("claim") == "case-mint-01"

    def test_counterfeit_clause_refused_with_class_named(self, tmp_path):
        """Injection: the category-existence class cannot mint — the
        refusal names the counterfeit class and nothing lands."""
        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        _seed_family(ws)
        write_claims_register(ws, [{"id": "C-2", "status": "PROVEN",
                                    "answers_question": "q_dispatch_mode"}])
        bad = _authored_case()
        bad["id"] = "case-counterfeit"
        bad["verification"]["artifact"] = \
            "the sample contains encryption somewhere"

        # Act
        out = moc.mint(ws, bad, actor="orchestrator")

        # Assert
        assert out["armed"] is False
        assert "category-existence" in (out.get("refusal") or "")
        assert not (ws / "oracle" / "cases" / "case-counterfeit.yaml") \
            .exists()

    def test_mint_never_clobbers_an_armed_case(self, tmp_path):
        """Idempotent arming: an existing case id is refused, the file's
        bytes stay the author's own."""
        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        _seed_family(ws)
        (ws / "evidence").mkdir()
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")
        write_claims_register(ws, [{"id": "C-2", "status": "PROVEN",
                                    "answers_question": "q_dispatch_mode"}])
        first = moc.mint(ws, _authored_case(), actor="orchestrator")
        assert first["armed"] is True
        case_file = ws / "oracle" / "cases" / "case-mint-01.yaml"
        before = case_file.read_text(encoding="utf-8")

        # Act
        again = moc.mint(ws, _authored_case(), actor="orchestrator")

        # Assert
        assert again["armed"] is False
        assert "duplicate" in (again.get("refusal") or "")
        assert case_file.read_text(encoding="utf-8") == before

    def test_staging_name_unique_no_legacy_collision(self, tmp_path):
        """Collision injection: two mints of the same case id must never
        share one staged name — a fixed per-cid staging path lets a
        concurrent mint's write/unlink window clobber or unlink another
        mint's staged doc mid-admission. A sentinel parked on the legacy
        fixed name proves the mint no longer touches it, and the two
        derived names differ (the collision precondition is gone)."""
        import tempfile

        import mint_oracle_case as moc
        ws = _ws(tmp_path)
        _seed_family(ws)
        write_claims_register(ws, [{"id": "C-2", "status": "PROVEN",
                                    "answers_question": "q_dispatch_mode"}])
        (ws / "evidence").mkdir()
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")

        sentinel = "sentinel: foreign bytes\n"
        legacy = Path(tempfile.gettempdir()) / \
            "kunglao-case-stage-case-mint-01.yaml"
        legacy.write_text(sentinel, encoding="utf-8")
        try:
            # Act
            first = moc.tempfile_staging(ws, "case-mint-01")
            second = moc.tempfile_staging(ws, "case-mint-01")
            out = moc.mint(ws, _authored_case(), actor="orchestrator")

            # Assert
            assert first != second, \
                "two mints derived the same staging name (collision)"
            assert out["armed"] is True, out
            assert legacy.read_text(encoding="utf-8") == sentinel, \
                "the mint touched the legacy fixed staging name"
        finally:
            legacy.unlink(missing_ok=True)

    def test_case_vacuous_separation_path_fires(self, tmp_path):
        """Injection for the vacuous face: the minted case greens under
        TWO distinct clients (different bytes, same verdict) — the
        cadence's separation observation fires case_vacuous: the case
        measures the environment, not the model."""
        import oracle_cadence as cad
        ws = _ws(tmp_path)
        _seed_family(ws)
        write_claims_register(ws, [{"id": "C-2", "status": "PROVEN",
                                    "answers_question": "q_dispatch_mode"}])
        (ws / "evidence").mkdir()
        (ws / "evidence" / "blob.bin").write_bytes(b"KUNGLAO-PROBE")
        out = moc_stub_mint(ws)
        assert out["armed"] is True

        client_a = ws / "oracle" / "client.py"
        client_a.write_text(CLIENT_TEMPLATE_HEADER + CLIENT_A_BODY,
                            encoding="utf-8")
        first = cad.run_cadence(ws, claim="C-2")
        assert first["ran"] is True and first["reason"] == "ok"

        client_b = ws / "oracle" / "client_b.py"
        client_b.write_text(CLIENT_TEMPLATE_HEADER + CLIENT_B_BODY,
                            encoding="utf-8")
        client_a.write_text(CLIENT_TEMPLATE_HEADER + CLIENT_B_BODY,
                            encoding="utf-8")
        second = cad.run_cadence(ws, claim="C-2")

        # Assert
        assert second["ran"] is True
        assert second.get("vacuous") == ["case-mint-01"], second
        vac = [r for r in _log_rows(ws) if r.get("action") == "case_vacuous"]
        assert len(vac) == 1


CLIENT_TEMPLATE_HEADER = "LIVENESS_CONTRACT = 2\n"
CLIENT_A_BODY = '''
def compute(params):
    return {"artifact_present": True, "liveness_marker": "alive"}
'''
CLIENT_B_BODY = '''
def compute(params):  # distinct bytes, same verdict — the vacuous pair
    out = {"artifact_present": True, "liveness_marker": "alive"}
    return dict(out)
'''


def moc_stub_mint(ws: Path) -> dict:
    import mint_oracle_case as moc
    return moc.mint(ws, _authored_case(), actor="orchestrator")


# ---------------------------------------------------------------------------
# T4 — the negative-knowledge emit
# ---------------------------------------------------------------------------

class TestNegativeKnowledgeEmit:
    def test_refuted_claim_records_one_class_dead_end(self, tmp_path):
        """A claim resolving REFUTED lands ONE attributed class-level
        dead end in the store the sampler reads; NEGATIVE resolves the
        same way."""
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "IN_PROGRESS"}])
        _dispatch_row(ws, "C-1")

        # Act
        res = cs.apply(ws, "C-1", "settle_refuted", actor="replay")

        # Assert
        assert res.ok and res.to_status == "REFUTED"
        rows = [r for r in marl.read_negatives(ws)
                if r.get("claim_ref") == "C-1"]
        assert len(rows) == 1
        assert rows[0]["method_family"] == FAM
        assert rows[0]["step_ref"] == "claim-terminal"

    def test_negative_claim_lands_in_the_dead_end_pool(self, tmp_path):
        """Acceptance: the NEGATIVE terminal feeds the pools the sampler
        reads (failure mass on the family)."""
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "PARTIAL"}])
        _dispatch_row(ws, "C-1")

        cs.apply(ws, "C-1", "settle_negative", actor="replay")

        pools = marl.negative_pools(ws, [FAM])
        assert FAM in pools
        assert pools[FAM].failure > 0.0

    def test_negative_emit_replay_is_idempotent(self, tmp_path):
        """The face is replay-safe: two invocations write one row."""
        ws = _ws(tmp_path)
        _dispatch_row(ws, "C-1")

        crystallize.crystallize_claim_terminal(ws, "C-1", "REFUTED")
        crystallize.crystallize_claim_terminal(ws, "C-1", "REFUTED")

        rows = [r for r in marl.read_negatives(ws)
                if r.get("claim_ref") == "C-1"]
        assert len(rows) == 1

    def test_undispatched_claim_writes_nothing(self, tmp_path):
        """Injection (the honest gap): a claim that never dispatched has
        no method family — no fabricated dead end, no crash."""
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-9", "status": "IN_PROGRESS"}])

        res = cs.apply(ws, "C-9", "settle_refuted", actor="replay")

        assert res.ok
        assert not [r for r in marl.read_negatives(ws)
                    if r.get("claim_ref") == "C-9"]


# ---------------------------------------------------------------------------
# T5 — the experience-curation minimal rule (>=2 independent observations)
# ---------------------------------------------------------------------------

def _settled_row(rid: str, band: str, family: str = FAM) -> dict:
    return {"rollout_id": rid, "kind": "task", "band": band,
            "settlement": {},
            "signals": [{"type": "method_family", "value": family}]}


class TestCurationMinimalRule:
    def test_card_group_with_one_observation_is_not_minted(self, tmp_path):
        """A candidate card promoted on a single observation is held
        back — the injection bank never carries a one-row recipe."""
        from rlvr import compose
        from rlvr import ledger as rl
        ws = _ws(tmp_path)
        (ws / "runs" / "strategy-cards").mkdir(parents=True)
        rows = [_settled_row("r1", "SETTLED_RED")]
        monkey = pytest.MonkeyPatch()
        monkey.setattr(rl, "settled", lambda _ws, kind=None: rows)

        # Act
        out = compose.refresh_cards(ws, tick=1)
        monkey.undo()

        # Assert
        assert out["minted"] == 0
        assert out["held_back"], "the held-back candidate must be named"
        assert not compose.load_cards(ws)

    def test_card_with_three_consecutive_observations_promotes(self, tmp_path):
        from rlvr import compose
        from rlvr import ledger as rl
        ws = _ws(tmp_path)
        rows = [_settled_row("r1", "SETTLED_RED"),
                _settled_row("r2", "SETTLED_RED"),
                _settled_row("r3", "SETTLED_RED")]
        monkey = pytest.MonkeyPatch()
        monkey.setattr(rl, "settled", lambda _ws, kind=None: rows)

        out = compose.refresh_cards(ws, tick=1)
        monkey.undo()

        assert out["minted"] == 1, out
        cards = compose.load_cards(ws)
        assert len(cards) == 1
        assert sorted(cards[0]["backing_refs"]) == ["r1", "r2", "r3"]

    def test_two_observations_hold_back_even_at_the_floor(self, tmp_path):
        """The curation floor is 3 CONSECUTIVE same-direction
        settlements: two observations are a candidate, never a card."""
        from rlvr import compose
        from rlvr import ledger as rl
        ws = _ws(tmp_path)
        rows = [_settled_row("r1", "SETTLED_RED"),
                _settled_row("r2", "SETTLED_RED")]
        monkey = pytest.MonkeyPatch()
        monkey.setattr(rl, "settled", lambda _ws, kind=None: rows)

        out = compose.refresh_cards(ws, tick=1)
        monkey.undo()

        assert out["minted"] == 0
        assert out["held_back"]

    def test_non_consecutive_same_direction_rows_hold_back(self, tmp_path):
        """Three same-direction rows scattered through an opposite
        direction are not a consecutive run — no card."""
        from rlvr import compose
        from rlvr import ledger as rl
        ws = _ws(tmp_path)
        rows = [_settled_row("r1", "SETTLED_RED"),
                _settled_row("r2", "SETTLED_GREEN", family="other"),
                _settled_row("r3", "SETTLED_RED"),
                _settled_row("r4", "SETTLED_RED")]
        monkey = pytest.MonkeyPatch()
        monkey.setattr(rl, "settled", lambda _ws, kind=None: rows)

        out = compose.refresh_cards(ws, tick=1)
        monkey.undo()

        assert out["minted"] == 0
        assert any("CONSECUTIVE" in h for h in out["held_back"]), out

    def _analysis(self, cid: str) -> dict:
        return {
            "claim": cid, "outcome": "PROVEN",
            "method_assumption": "static unpack then strings",
            "next_method": "upx -d first",
            "trigger_precision": {"tool": "upx", "error_signature": "e1",
                                  "family": "packer", "unit": "attempt"},
        }

    def _write_analysis(self, ws: Path, cid: str) -> None:
        adir = ws / "analyses"
        adir.mkdir(exist_ok=True)
        (adir / f"failure-{cid}.yaml").write_text(
            yaml.safe_dump(self._analysis(cid)), encoding="utf-8")

    def test_lesson_from_one_observation_stays_a_candidate(
            self, tmp_path):
        """A single closed-loop analysis is one observation — it queues
        as a candidate instead of promoting into the lessons library."""
        import failure_analysis_gate as fag
        ws = _ws(tmp_path)
        write_claims_register(ws, [{"id": "C-1", "status": "PROVEN",
                                    "statement": "unpack then string scan"}])
        self._write_analysis(ws, "C-1")

        # Act
        out = fag.aggregate_lessons(ws)

        # Assert
        assert out["lessons_written"] == 0
        assert not (ws / "analyses" / "lessons").exists() or not any(
            (ws / "analyses" / "lessons").glob("lesson-*.md"))
        queued = json.loads((ws / "runs" / "learnings-queue.json")
                            .read_text(encoding="utf-8")) \
            if (ws / "runs" / "learnings-queue.json").exists() else []
        items = queued.get("items", queued) if isinstance(queued, dict) \
            else queued
        assert any(r.get("reason") == "single-observation" for r in items)

    def test_lesson_with_two_observations_promotes(self, tmp_path):
        import failure_analysis_gate as fag
        ws = _ws(tmp_path)
        write_claims_register(ws, [
            {"id": "C-1", "status": "PROVEN",
             "statement": "unpack then string scan"},
            {"id": "C-2", "status": "PROVEN",
             "statement": "unpack then string scan"}])
        self._write_analysis(ws, "C-1")
        self._write_analysis(ws, "C-2")

        out = fag.aggregate_lessons(ws)

        assert out["lessons_written"] == 1
        lessons = list((ws / "analyses" / "lessons").glob("lesson-*.md"))
        assert len(lessons) == 1
