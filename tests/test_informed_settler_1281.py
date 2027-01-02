# -*- coding: utf-8 -*-
"""tests/test_informed_settler_1281.py — the INFORMED settler contract
(#1281) and the verify single record (#1303 verify face).

The input doc carries the worker's raw steps, the redteam verification
result, the q-cell history aggregates (the pricing reference) and the
rules table — and NEVER the producer narrative or the arm-identity
face. Pricing DIVERGES by verification result and by q-cell history at
the doc level (the mechanical guarantee the LLM pricing needs); the
canonical verification record collapses to the single redteam surface
(a stale FAIL note never shadows a fresh verdict).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import verifier_integrity as vi  # noqa: E402
from rlvr import settlement_gate as gate  # noqa: E402
from rlvr import settlement_scorer as scorer  # noqa: E402


def _ws(tmp_path):
    import _rl_e2e
    return _rl_e2e.build_workspace(tmp_path, seed=2, n_claims=1)


# ------------------------------------------------ the informed doc shape

class TestInformedDoc:
    def test_doc_carries_verification_and_cell_history(self, tmp_path):
        ws = _ws(tmp_path)
        art = ws / "evidence" / "step.bin"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_bytes(b"bytes")
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: CONFIRMED\nclaim: C-001\n", encoding="utf-8")
        doc = scorer.informed_input(ws, claim="C-001", step_id="s1",
                                    artifact_paths=["evidence/step.bin"])
        assert doc["schema"] == "informed-settlement-input/1"
        assert doc["verification"]["path"] == "runs/verify-redteam-C-001.md"
        assert isinstance(doc["cell_history"], list)
        # the rules pin rides when the repo table is resolvable (the
        # schema is nullable — a sandbox without the repo tree pins none)
        from rlvr import settlement_park as park
        if park.default_rules_path() is not None:
            assert doc["rules"], "the repo rules table must pin"

    def test_cell_history_aggregates_carry_no_arm_keys(self, tmp_path):
        import json
        from rlvr import q_cells
        ws = _ws(tmp_path)
        art = ws / "evidence" / "step.bin"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_bytes(b"bytes")
        sig = q_cells.scenario_signature(ws)
        q_cells.observe_step_reward(ws, sig, "static-symbolic"
                                    "|facts_snapshot|none|1", 0.5, 0.1,
                                    claim="C-000", dispatch_id="prior-1")
        hist = scorer.cell_history(ws)
        assert hist and all(set(h) == {"signature_hash", "n",
                                       "mean_reward"} for h in hist), hist
        text = json.dumps(scorer.informed_input(
            ws, claim="C-001", step_id="s1",
            artifact_paths=["evidence/step.bin"]))
        assert "static-symbolic" not in text, "arm identity leaked"

    def test_pricing_reference_diverges_by_history(self, tmp_path):
        # same artifacts, different q-cell history -> different doc bytes
        import json
        from rlvr import q_cells
        ws = _ws(tmp_path)
        art = ws / "evidence" / "step.bin"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_bytes(b"bytes")
        sig = q_cells.scenario_signature(ws)
        before = scorer.informed_input(ws, claim="C-001", step_id="s1",
                                       artifact_paths=["evidence/step.bin"])
        q_cells.observe_step_reward(ws, sig, "static-symbolic"
                                    "|facts_snapshot|none|1", 1.5, 0.0,
                                    claim="C-000", dispatch_id="prior-2")
        after = scorer.informed_input(ws, claim="C-001", step_id="s1",
                                      artifact_paths=["evidence/step.bin"])
        assert json.dumps(before["cell_history"]) != \
            json.dumps(after["cell_history"])

    def test_redteam_record_is_now_a_legal_input_face(self, tmp_path):
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: CONFIRMED\n", encoding="utf-8")
        assert scorer.excluded_face("runs/verify-redteam-C-001.md") is None
        assert scorer.excluded_face("runs/verification-C-001.md") \
            is not None
        assert scorer.excluded_face("runs/worker-status-C-001.md") \
            is not None


# ------------------------------------------------------ verify single record

class TestVerifySingleRecord:
    def test_canonical_records_is_the_single_redteam_face(self):
        assert vi.canonical_records("C-9") == \
            ("runs/verify-redteam-C-9.md",)

    def test_stale_fail_note_never_shadows(self, tmp_path):
        # the old FAIL note (runs/verification-*) is no longer a
        # canonical surface: a fresh redteam REFUTED resolves, and a
        # stale PASSED note cannot mask a fresh REFUTED verdict
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verification-C-001.md").write_text(
            "verdict: verified\n", encoding="utf-8")
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: REFUTED\nclaim: C-001\n", encoding="utf-8")
        passed, word, detail = vi.resolve_verification(ws, "C-001", "")
        assert passed is False and word == "refuted", (passed, word, detail)

    def test_confirmed_resolves_passed(self, tmp_path):
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: CONFIRMED\nclaim: C-001\n", encoding="utf-8")
        passed, word, _d = vi.resolve_verification(ws, "C-001", "")
        assert passed is True and word == "confirmed"

    def test_missing_record_fails_closed(self, tmp_path):
        ws = _ws(tmp_path)
        passed, word, _d = vi.resolve_verification(ws, "C-001", "")
        assert passed is False and word == ""


# --------------------------------------------------- the pricing floor

class TestPricingFloor:
    def test_refuted_floor_maps_to_compute_reward(self, tmp_path):
        # a FAIL verdict word floors the completion at zero: the priced
        # step equals compute_reward(0, 0, cost) — the low-return quadrant
        from rlvr import reward_signal as rs
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: REFUTED\nclaim: C-001\n", encoding="utf-8")
        priced = gate.price_step(ws, claim="C-001", step_id="s1",
                                 credit=0.99, cost_tokens=1000.0,
                                 cost_seconds=1.0, family="static-symbolic",
                                 tier=1,
                                 verification="runs/verify-redteam-C-001.md")
        expect = rs.compute_reward(0.0, 0.0, 1000.0, 1.0)
        assert priced["r_step"] == expect, priced
        assert priced["r_step"] <= 0.0

    def test_confirmed_keeps_the_settler_credit(self, tmp_path):
        from rlvr import reward_signal as rs
        ws = _ws(tmp_path)
        (ws / "runs").mkdir(exist_ok=True)
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "verdict: CONFIRMED\nclaim: C-001\n", encoding="utf-8")
        priced = gate.price_step(ws, claim="C-001", step_id="s1",
                                 credit=0.8, family="static-symbolic",
                                 tier=1,
                                 verification="runs/verify-redteam-C-001.md")
        assert priced["r_step"] == rs.compute_reward(0.8, 0.0, 0.0, 0.0)

    def test_arm_key_carries_the_chain_family(self, tmp_path):
        ws = _ws(tmp_path)
        priced = gate.price_step(ws, claim="C-001", step_id="s1",
                                 credit=0.5, family="strings-first",
                                 tier=2)
        assert priced["arm_key"].startswith("strings-first|"), priced
        assert priced["arm_key"].endswith("|2"), priced


# ------------------------------------------------- the superseded wall

class TestSupersededContract:
    def test_blind_schema_is_gone(self):
        text = (ROOT / "scripts" / "rlvr" / "settlement_scorer.py").read_text(
            encoding="utf-8")
        assert "blind-settlement-input/1" not in text
        assert "settler_input(" not in text

    def test_wire_module_is_gone(self):
        assert not (ROOT / "scripts" / "rlvr" / "settlement_wire.py") \
            .is_file()
