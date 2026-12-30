# -*- coding: utf-8 -*-
"""Contract tests for the settlement key factory (single-point arm-key
wire: settlement ledger signals ride the dispatch row's arm_key, the
learner read addresses the same cell the bank wrote, unattributable
rows never count as warm value, and the ledger lint refuses a
settlement row whose dispatch carried a key the signals dropped).

Fixtures are SYNTHETIC (privacy rule): no real workspace bytes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (SCRIPTS,):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import state_signature as ssig  # noqa: E402
from rlvr import credit_keys as ck  # noqa: E402
from rlvr import key_freeze  # noqa: E402
from rlvr import ledger as rl  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import strategy_store as store_mod  # noqa: E402
from rlvr import triples as tp  # noqa: E402

TS = "2026-01-01T00:00:00Z"
FAM = "red-team-verification"
#: a synthetic store-row key for the faces that never build a dispatch row.
STORE_KEY = f"{FAM}|facts_snapshot|none|1"


def _arm_ctx(row: dict) -> dict:
    """The learner read's arm context: the dispatch row's own effective
    dims (recipe/verif/tier), never an envelope default."""
    parts = str(row["arm_key"]).split("|")
    return {"context_recipe": parts[1], "verification_mode": parts[2],
            "tier": int(parts[3])}


# --------------------------------------------------------------- fixtures

def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    return ws


def _dispatch_row(ws: Path, dispatch_id: str, claim: str = "C-1") -> dict:
    """The ALLOW-tail row: a pending dispatch observation keyed at the
    task-open signature with the envelope dims and the gate's own
    sampler receipt (the real ALLOW-tail shape). Returns the row."""
    out = q_cells.record_dispatch_observation(
        ws, "prompt", envelope_meta={"version": 2, "method_family": FAM,
                                     "claim": claim,
                                     "context_recipe": "facts_snapshot",
                                     "verification_mode": "none",
                                     "tier": 0},
        claim=claim, dispatch_id=dispatch_id,
        sampler_view={"sampled_family": FAM, "propensity": 1.0,
                      "prior_source": "history",
                      "candidates": {FAM: {"weight": 1.0}},
                      "candidate_sources": {FAM: ["history"]},
                      "probability_source": "selection_law_exact"})
    assert out.get("appended") is True, out
    return q_cells.JSONLQStore(ws).observations()[-1]


def _bank_one(ws: Path, dispatch_id: str, credit: float) -> None:
    """Bank one signed micro credit into the dispatch's own cell (the
    learner draw's feed — the scalar ladder is audit-only there)."""
    out = q_cells.observe_signed_step_credit(ws, dispatch_id, credit,
                                             reason="unit")
    assert out.get("matched") and out.get("appended"), out


def _seed_round(ws: Path, dispatch_id: str) -> None:
    """The settlement pass (record + settle one round_credit rollout
    for the dispatch — zero artifacts, r = 0.0)."""
    from rlvr.scalar import settle_round_credit as _settle
    _settle(ws, [{"dispatch_id": dispatch_id}], [])


def _round_row(ws: Path) -> dict:
    rows = rl.settled(ws, kind="round_credit")
    assert rows, "round_credit row missing"
    return rows[-1]


def _extract_rows(ws: Path) -> list[dict]:
    tp.extract(ws)
    return tp.read_csv(ws)


def _store_rows(ws: Path, rows: list[dict]) -> None:
    """Stage raw rows into the workspace's own posterior store."""
    store_file = ws / "runs" / "posterior" / "knowledge-store.jsonl"
    store_file.parent.mkdir(parents=True, exist_ok=True)
    store_file.write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _stage_warm_source(ws: Path, rows: list[dict]) -> None:
    """Stage rows in the eval staging layout (the store file at the
    source dir's top level — what the materializer copies)."""
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "knowledge-store.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _store_row(family: str, **over) -> dict:
    row = {"schema": "posterior-store/1", "ts": TS, "workspace_id": "other",
           "arm_key": f"{family}|facts_snapshot|none|1",
           "method_family": family, "feature_key": "none",
           "fingerprint": "fp000011112222", "status": "ROUND_CREDIT",
           "credit": 0.9, "censored": False, "facts_citing": 2,
           "propensity": None, "phi_delta": None,
           "provenance": {"dispatch_id": "C-x"}}
    row.update(over)
    return row


# --------------------------------------------------- face 1: the key wire

def test_dispatch_row_key_joins_the_dispatch_face(tmp_path):
    """The factory join resolves the pending dispatch row's cell key by
    dispatch id and by claim id alike."""
    ws = _ws(tmp_path)
    row = _dispatch_row(ws, "d0d0d0d0d0d0")

    # Act
    by_did = ck.dispatch_row_key(ws, "d0d0d0d0d0d0")
    by_claim = ck.dispatch_row_key(ws, "C-1")

    # Assert
    assert by_did is not None and by_claim is not None
    assert by_did.arm_key == row["arm_key"]
    assert by_did.method_family == FAM
    assert by_did.signature_hash == by_claim.signature_hash
    # the ONE learning key: the dispatch write side keys its rows at
    # the scenario signature
    assert by_did.signature_hash == q_cells.scenario_signature(ws)


def test_dispatch_row_key_falls_back_to_the_banked_row(tmp_path):
    """A pruned dispatch row never orphans the join: the banked
    settlement row's own key is the fallback address."""
    ws = _ws(tmp_path)
    q_cells.append_observation(
        ws, "f00d00000000", FAM, 1.0, source="settlement",
        claim="C-1", dispatch_id="d0d0d0d0d0d0", arm_key_col=STORE_KEY)

    # Act
    key = ck.dispatch_row_key(ws, "C-1")

    # Assert
    assert key is not None and key.arm_key == STORE_KEY
    assert key.method_family == FAM


def test_learning_key_is_the_scenario_signature(tmp_path):
    """The learning key's ONE address is the scenario signature: the
    dispatch write side and the learner draw both resolve it, and a
    state change that moves a scenario dim (a fact landing moves the
    fact bucket) re-keys the posterior."""
    ws = _ws(tmp_path)
    base = q_cells.scenario_signature(ws)
    assert base == q_cells.scenario_signature(ws)
    (ws / "facts").mkdir()
    (ws / "facts" / "F001.md").write_text(
        "---\nid: F001\nclaim: C-1\nstatus: OPEN\n---\nbody\n",
        encoding="utf-8")
    moved = q_cells.scenario_signature(ws)
    assert moved != base, (
        "the scenario key must move when a scenario dim moves")


def test_settlement_row_signals_carry_dispatch_arm_key(tmp_path):
    """The settlement pass joins the dispatch row and rides its key on
    the ledger row: an arm_key signal + a method_choices signal, and the
    settlement doc names the witness explicitly."""
    ws = _ws(tmp_path)
    dispatch = _dispatch_row(ws, "d0d0d0d0d0d0")
    _seed_round(ws, "d0d0d0d0d0d0")
    row = _round_row(ws)

    # Assert
    sig_arm = [s for s in row.get("signals") or []
               if str(s.get("type")) == "arm_key"]
    assert sig_arm, "no arm_key signal on the settlement row"
    assert str(sig_arm[-1].get("value")) == dispatch["arm_key"]
    witness = (row.get("settlement") or {}).get("arm_key")
    assert witness == dispatch["arm_key"]
    assert (row.get("settlement") or {}).get("arm_key_none_reason") \
        in (None, "no-dispatch-row")


def test_settlement_without_dispatch_row_stays_honest_gap(tmp_path):
    """No dispatch row, no fabricated key: the settlement rides the
    explicit-none witness and carries no arm_key signal."""
    ws = _ws(tmp_path)
    _seed_round(ws, "d1d1d1d1d1d1")
    row = _round_row(ws)

    # Assert
    assert not [s for s in row.get("signals") or []
                if str(s.get("type")) == "arm_key"]
    st = row.get("settlement") or {}
    assert st.get("arm_key") is None
    assert st.get("arm_key_none_reason") == "no-dispatch-row"


def test_triples_a_columns_non_empty_on_real_shape(tmp_path):
    """The RED acceptance: a real-shape workspace's round triples carry
    a_arm (the dispatch row's key) and a_choices (the sampler's choice
    set) — never the empty columns."""
    ws = _ws(tmp_path)
    dispatch = _dispatch_row(ws, "d0d0d0d0d0d0")
    _seed_round(ws, "d0d0d0d0d0d0")

    # Act
    rows = _extract_rows(ws)

    # Assert
    round_rows = [r for r in rows if r["grain"] == "round"]
    assert round_rows, "no round triples extracted"
    assert all(r["a_arm"] == dispatch["arm_key"] for r in round_rows)
    assert all(r["a_choices"] for r in round_rows)


# ------------------------------------------- face 2: the learner read key

def test_learner_read_addresses_the_banked_cell(tmp_path):
    """Misalignment regression injection: the learner read resolves to
    the SAME (signature, arm_key) cell the bank wrote — even after the
    workspace state moved past the task-open anchor (the frozen anchor
    must win over the live snapshot hash)."""
    ws = _ws(tmp_path)
    anchor = q_cells.scenario_signature(ws)
    dispatch = _dispatch_row(ws, "d0d0d0d0d0d0")
    _bank_one(ws, "d0d0d0d0d0d0", 1.0)
    _bank_one(ws, "d0d0d0d0d0d0", -1.0)

    # Act: the production learner draw at the scenario key
    prior = {FAM: 1.0}
    from rlvr import dts_stream
    before = dts_stream.DecisionStream(ws).load()["decisions"]
    receipt = ck.learner_draw(ws, prior, arm_context=_arm_ctx(dispatch))
    assert dts_stream.DecisionStream(ws).load()["decisions"] == before + 1, \
        "the learner draw rides the continuous decision stream"

    # Assert: receipt cell == extracted cell at the frozen anchor
    fold_view = q_cells.fold(q_cells.JSONLQStore(ws))
    alpha, beta = q_cells.cell_posterior(
        fold_view, anchor, FAM, arm_key=dispatch["arm_key"])
    cand = receipt["candidates"][FAM]
    assert cand["arm_key"] == dispatch["arm_key"]
    assert cand["alpha"] == alpha and cand["beta"] == beta


def test_reconcile_declaration_draws_at_the_scenario_key(tmp_path):
    """The reconcile face (the gate's own draw) reads the scenario
    learning key: the banked cell moves its posterior."""
    ws = _ws(tmp_path)
    anchor = q_cells.scenario_signature(ws)
    dispatch = _dispatch_row(ws, "d0d0d0d0d0d0")
    _bank_one(ws, "d0d0d0d0d0d0", 1.0)
    _bank_one(ws, "d0d0d0d0d0d0", -1.0)

    # Act
    from rlvr.strategy_store import reconcile_declaration
    view = reconcile_declaration(ws, None,
                                 arm_context=_arm_ctx(dispatch))

    # Assert
    receipt_cands = view["candidates"]
    assert receipt_cands, "no candidates on the reconcile view"
    cand = receipt_cands[FAM]
    fold_view = q_cells.fold(q_cells.JSONLQStore(ws))
    alpha, beta = q_cells.cell_posterior(fold_view, anchor, FAM,
                                         arm_key=dispatch["arm_key"])
    assert cand["alpha"] == alpha and cand["beta"] == beta


def test_propensity_lands_on_the_read_key(tmp_path):
    """The declared family's propensity is its share under the SAME
    keyed draw the learner read: the propensity pairs with the family
    whose receipt candidate carries the read's arm_key, never a foreign
    arm."""
    ws = _ws(tmp_path)
    dispatch = _dispatch_row(ws, "d0d0d0d0d0d0")
    from rlvr.strategy_store import reconcile_declaration
    view = reconcile_declaration(ws, FAM,
                                 arm_context=_arm_ctx(dispatch))

    # Assert
    cand = view["candidates"][FAM]
    assert cand["arm_key"] == dispatch["arm_key"]
    assert view["sampled_family"] == FAM
    # the declared face keeps the honest-unknown propensity (the
    # attribution-consistency rule); the dispatched family's ACTUAL
    # selection share rides the labelled conditional weight on the same
    # keyed candidate
    assert view["propensity"] is None
    assert view["conditional_sampler_weight"] == pytest.approx(1.0)


# --------------------------------------- face 3: the warm store's honesty

def test_warm_pool_excludes_unattributable_rows(tmp_path):
    """Unkeyed and attribution-inconsistent store rows are EXCLUDED and
    NAMED — never counted as warm value."""
    ws = _ws(tmp_path)
    good = _store_row(FAM)
    unkeyed = _store_row(FAM, arm_key=FAM)          # bare-family shape
    inconsistent = _store_row(
        FAM, sampled_family="hypothesis-falsification",
        arm_key=f"{FAM}|facts_snapshot|none|1")
    _store_rows(ws, [good, unkeyed, inconsistent])

    # Act
    pools = store_mod.warm_pools(ws, [FAM])
    excluded = store_mod.warm_exclusions(ws, [FAM])

    # Assert: only the good row's tempered mass pools
    pool = pools.get(FAM)
    assert pool is not None and pool.rows == 1
    assert pool.success == pytest.approx(0.9 * 0.25, abs=1e-9)
    reasons = {str(e.get("reason")) for e in excluded}
    assert "unkeyed" in reasons and "inconsistent" in reasons
    assert len(excluded) == 2


def test_warm_source_fault_counts_admissible_rows(tmp_path, monkeypatch):
    """The warm-source refusal predicate reads the admissible population
    through the same read face the child uses and refuses below the
    named floor (existence alone is not a warm claim)."""
    import eval_matrix_runner as mx
    ws = _ws(tmp_path)
    plan = mx.RunPlan(arm_id="a-warm", runner_face="loop", unit="u",
                      tier="smoke", corpus="repo", run_dir=tmp_path / "r",
                      store_kind="warm", env_extra=(),
                      store_mode="per-run", seed=0)
    monkeypatch.setattr(mx, "FAMILY_STORE_FILE", "knowledge-store.jsonl")

    # Act + Assert: no file -> the existence fault (unchanged face)
    fault = mx.warm_source_fault(plan, ws)
    assert fault and "knowledge-store.jsonl" in fault

    # unadmissible-only store -> refuse (the defect shape)
    unsealed = {"schema": "posterior-store/1", "ts": TS,
                "workspace_id": "other", "arm_key": STORE_KEY,
                "method_family": FAM, "feature_key": "none",
                "status": "ROUND_CREDIT", "credit": 0.9,
                "censored": False, "facts_citing": 1,
                "propensity": None, "phi_delta": None,
                "provenance": {"dispatch_id": "C-x"}}
    _stage_warm_source(ws, [unsealed])
    fault = mx.warm_source_fault(plan, ws)
    assert fault and "admissible" in fault

    # below the floor -> refuse, floor named
    _stage_warm_source(ws, [_store_row(FAM)
                            for _ in range(mx.WARM_ADMISSIBLE_FLOOR - 1)])
    fault = mx.warm_source_fault(plan, ws)
    assert fault and str(mx.WARM_ADMISSIBLE_FLOOR) in fault

    # at the floor -> launchable
    _stage_warm_source(ws, [_store_row(FAM)
                            for _ in range(mx.WARM_ADMISSIBLE_FLOOR)])
    assert mx.warm_source_fault(plan, ws) is None


# ------------------------------------------------- face 4: the lint guard

def test_lint_catches_settlement_row_missing_its_dispatch_key():
    """A settlement-sourced row whose dispatch carried a key (the
    witness field) must carry the matching arm_key signal — the lint
    names the gap instead of silently reading an unkeyed settlement."""
    good_signals = [
        {"type": "round_credit_signal", "source": "scalar_settlement",
         "value": {}, "ts": TS},
        {"type": "arm_key", "source": "scalar_settlement",
         "value": STORE_KEY, "ts": TS},
    ]
    base = {"schema": "rollout-ledger/1", "rollout_id": "round_credit/C-1",
            "kind": "round_credit", "anchor": "C-1", "ts": TS,
            "reward": 1.0}

    # Act
    clean = rl.row_schema_lint({
        **base, "signals": good_signals,
        "settlement": {"reward": 1.0, "band": "ROUND_CREDIT",
                       "rule_id": "r", "evidence_refs": [],
                       "arm_key": STORE_KEY}})
    missing_signal = rl.row_schema_lint({
        **base, "signals": good_signals[:1],
        "settlement": {"reward": 1.0, "band": "ROUND_CREDIT",
                       "rule_id": "r", "evidence_refs": [],
                       "arm_key": STORE_KEY}})
    mismatch = rl.row_schema_lint({
        **base, "signals": [
            {"type": "arm_key", "source": "s", "value": "other|a|b|0",
             "ts": TS}],
        "settlement": {"reward": 1.0, "band": "ROUND_CREDIT",
                       "rule_id": "r", "evidence_refs": [],
                       "arm_key": STORE_KEY}})
    signal_at_record_time = rl.row_schema_lint({
        **base, "signals": [
            {"type": "arm_key", "source": "s", "value": STORE_KEY, "ts": TS}],
        "settlement": {"reward": 1.0, "band": "ROUND_CREDIT",
                       "rule_id": "r", "evidence_refs": []}})
    legacy = rl.row_schema_lint({
        **base, "signals": good_signals[:1],
        "settlement": {"reward": 1.0, "band": "ROUND_CREDIT",
                       "rule_id": "r", "evidence_refs": []}})

    # Assert
    assert clean == []
    assert missing_signal and any("arm_key" in e for e in missing_signal)
    assert mismatch and any("arm_key" in e for e in mismatch)
    # the signal rides at RECORD time (before any settlement exists) —
    # signal-without-witness is the normal mid-flight shape, never a
    # fabricated key
    assert signal_at_record_time == []
    assert legacy == [], "legacy rows without the witness stay clean"
