# -*- coding: utf-8 -*-
"""tests/test_regret_scoreboard_1290.py — the belief-regret scoreboard.

Pins:

  a. receipt persistence: every ``dispatch-selection/1`` decision appends
     its full receipt to the telemetry ledger with decision_id, seed and
     code version — the pending store is newest-wins, so the ledger is
     the only place a superseded decision's receipt survives;
  b. belief regret + calibration error: per decision from the receipt's
     shrunk (alpha, beta) at decision time; realized p reads RAW
     settlement rows (r_step of the settlement ledger through the one
     (r+1)/3 update-rule image) joined by decision_id;
  c. monotone convergence: the same reward repeated moves the predicted
     posterior mean monotonically toward its p;
  d. isolation: rows from other scenario_sig / anchor / family / claim
     keys never move a decision's regret numbers;
  e. synthetic trio:
     e1 greedy picker per-episode regret non-increasing vs the uniform
        picker's linear cumulative curve;
     e2 confidently-wrong: calibration error rises while belief regret
        stays flat;
     e3 true regret against a preset true-p table per claim;
  f. real-path simulation: ``Policy.sample`` + ``select_claims`` with
     preset true p, multiple seeds, both initial states (a good claim
     underestimated and a bad claim overestimated);
  g. cold/warm split: cold cells read the flat Beta(1,1), warm cells the
     real shrunk posterior; the face reports the two curves separately;
  h. determinism: the curve face is a pure projection — byte-identical
     JSON across two runs on the same ledger (no wall clock, no uuid,
     no absolute paths);
  i. prompt purity: no estimator output token appears in any
     prompt-construction face (the segment-2 grep pin, extended);
  j. facade: ``rlvr.regret`` is exported.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(SCRIPTS),):
    if p not in sys.path:
        sys.path.insert(0, p)

import event_loop  # noqa: E402
from rlvr import dispatch_selection as ds  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import regret  # noqa: E402
from rlvr import rollout_chain  # noqa: E402
from rlvr.policy import Policy  # noqa: E402

FAM = "static-decompile"
FAM_B = "dynamic-trace"

_TASK_SPEC = (
    "family: native-signature\nlane: binary\n"
    "verification_method: replay-evidence\n"
    "constraints:\n  dynamic_re: allowed\n"
    "primary_questions:\n  - id: PQ1\n    q: derive the result\n"
    "    candidates: [static-decompile, dynamic-trace]\n"
)


def _ws(tmp_path: Path, name: str = "ws", *, claims=("C-001", "C-002")):
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    rows = [{"id": cid, "status": "OPEN", "answers_question": "PQ1"} for cid in claims]
    (ws / "claim-register.yaml").write_text(yaml.safe_dump({"claims": rows}), encoding="utf-8")
    (ws / "task_spec.yaml").write_text(_TASK_SPEC, encoding="utf-8")
    priors.seed_intake_prior(ws, families=[FAM, FAM_B])
    return ws


def _anchor(ws: Path) -> str:
    return qc.scenario_signature(ws)


def _arm_key(family: str = FAM) -> str:
    return qc.arm_key(family, "facts_snapshot", "none", 0)


def _bank(
    ws: Path,
    claim: str,
    r: float,
    *,
    dispatch_id: str,
    family: str = FAM,
    anchor: str | None = None,
) -> dict:
    """One raw settlement row (r_step on the reward rail) — the
    ``q_cells.settlement_rows`` read face's substrate."""
    sig = anchor or _anchor(ws)
    out = qc.observe_step_reward(ws, sig, _arm_key(family), r, dispatch_id=dispatch_id, claim=claim)
    assert out["appended"], out
    return out["row"]


def _wire_chain(
    ws: Path, claim: str, decision_id: str, *, family: str = FAM, dispatch_id: str
) -> None:
    res = rollout_chain.open(
        ws,
        claim,
        family,
        "dispatch",
        {},
        dispatch_id=dispatch_id,
        agent="fixture",
        decision_id=decision_id,
    )
    assert res["appended"], res


def _clone_ws(tmp_path: Path, ws: Path, name: str) -> Path:
    """A second workspace with the same ledger rows (the same anchor)."""
    out = tmp_path / name
    (out / "runs").mkdir(parents=True)
    for name_file in (
        "claim-register.yaml",
        "task_spec.yaml",
        "runs/telemetry.jsonl",
        "runs/experience.jsonl",
        "runs/rollout-chains.jsonl",
    ):
        src = ws / name_file
        if src.exists():
            dst = out / name_file
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
    return out


# ------------------------------------------------- a. receipt persistence


def test_every_decision_receipt_appends_to_the_decision_ledger(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec1 = ds.select_claims(ws, anchor, FAM, seed=3)
    rec2 = ds.select_claims(ws, anchor, FAM, seed=4)
    ledger = regret.ReceiptLedger(ws)
    assert ledger.append(rec1, decision_id="dec-1", seed=3) is True
    assert ledger.append(rec2, decision_id="dec-2", seed=4) is True
    rows = ledger.rows()
    assert [r["decision_id"] for r in rows] == ["dec-1", "dec-2"]
    assert [r["seed"] for r in rows] == [3, 4]
    for row, rec in zip(rows, (rec1, rec2)):
        assert row["schema"] == regret.RECEIPT_SCHEMA
        assert row["code_version"]
        assert row["chosen"] == rec["chosen"]
        assert row["candidates"] == rec["candidates"]
        assert row["anchor"] == rec["anchor"]
        assert row["family"] == rec["family"]


def test_append_refuses_garbage_without_raising(tmp_path):
    ws = _ws(tmp_path)
    ledger = regret.ReceiptLedger(ws)
    assert ledger.append({"not": "a receipt"}, decision_id="dec-x") is False
    assert ledger.append({}, decision_id="") is False
    assert ledger.rows() == []


def test_superseded_pending_decision_keeps_both_ledger_receipts(tmp_path):
    """The pending store is newest-wins (one record per claim); the
    append face is the fix: both decisions stay joinable."""
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec_a = ds.select_claims(ws, anchor, FAM, seed=1)
    rec_b = ds.select_claims(ws, anchor, FAM, seed=2)
    claim = rec_a["chosen"]
    for did, rec in (("dec-a", rec_a), ("dec-b", rec_b)):
        event_loop._persist_chain_decision(
            ws,
            {
                "decision_id": did,
                "claim": claim,
                "family": FAM,
                "signature": anchor,
                "selection": rec,
            },
        )
    pending = rollout_chain.read_pending(ws, claim)
    assert pending["decision_id"] == "dec-b"
    assert pending.get("supersedes") == "dec-a"
    rows = regret.ReceiptLedger(ws).rows()
    assert [r["decision_id"] for r in rows] == ["dec-a", "dec-b"]


# --------------------------------------- b. estimator + settlement join


def test_single_candidate_belief_regret_is_exactly_zero(tmp_path):
    ws = _ws(tmp_path, claims=("C-001",))
    rec = ds.select_claims(ws, _anchor(ws), FAM, seed=5)
    block = regret.BeliefRegretEstimator().per_decision(rec, decision_id="dec-1")
    assert block["n_candidates"] == 1
    assert block["mode"] == "cold"
    assert block["belief_regret"] == pytest.approx(0.0, abs=1e-9)
    assert block["predicted_mean"] == pytest.approx(0.5)


def test_belief_regret_positive_when_the_belief_leader_is_not_chosen(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    _bank(ws, "C-001", 2.0, dispatch_id="d-pre-1")
    _bank(ws, "C-001", 2.0, dispatch_id="d-pre-2")
    rec = ds.select_claims(ws, anchor, FAM, seed=2)
    leader = max(
        rec["candidates"],
        key=lambda c: (
            rec["candidates"][c]["calibration"]["alpha"]
            / (
                rec["candidates"][c]["calibration"]["alpha"]
                + rec["candidates"][c]["calibration"]["beta"]
            )
        ),
    )
    assert leader == "C-001"
    other = "C-002"
    forced = {
        "schema": rec["schema"],
        "anchor": rec["anchor"],
        "family": rec["family"],
        "seed": rec["seed"],
        "chosen": other,
        "candidates": rec["candidates"],
    }
    block = regret.BeliefRegretEstimator().per_decision(forced, decision_id="dec-forced")
    assert block["belief_regret"] > 0.01


def test_curve_face_joins_settlement_by_decision_id_through_the_chain(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec = ds.select_claims(ws, anchor, FAM, seed=6)
    chosen = rec["chosen"]
    regret.ReceiptLedger(ws).append(rec, decision_id="dec-1")
    _wire_chain(ws, chosen, "dec-1", dispatch_id="d-1")
    _bank(ws, chosen, 1.0, dispatch_id="d-1")
    face = regret.RegretCurve(ws).build()
    assert face["schema"] == regret.CURVE_SCHEMA
    assert face["n_decisions"] == 1 and face["n_settled"] == 1
    row = face["decisions"][0]
    assert row["decision_id"] == "dec-1"
    assert row["realized_p"] == pytest.approx(2.0 / 3.0, abs=1e-6)
    assert row["calibration_error"] == pytest.approx(row["predicted_mean"] - 2.0 / 3.0, abs=1e-6)
    assert row["belief_regret"] == pytest.approx(face["cold"]["mean_belief_regret"], abs=1e-9)


def test_realized_p_ignores_credit_amendment_deltas(tmp_path):
    """A credit-amendment row carries a signed bookkeeping delta, not a
    rail reward: realized p reads the raw settlement reward only."""
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec = ds.select_claims(ws, anchor, FAM, seed=6)
    chosen = rec["chosen"]
    regret.ReceiptLedger(ws).append(rec, decision_id="dec-am")
    _wire_chain(ws, chosen, "dec-am", dispatch_id="d-am")
    _bank(ws, chosen, 1.0, dispatch_id="d-am")
    amend = qc.amend_settlement(ws, "d-am", 0.0)
    assert amend["appended"], amend
    assert amend["credit_kind"] == qc.CREDIT_KIND_CREDIT_AMENDMENT
    face = regret.RegretCurve(ws).build()
    row = face["decisions"][0]
    assert row["realized_p"] == pytest.approx(2.0 / 3.0, abs=1e-6)
    assert row["n_settled_rows"] == 1


# -------------------------------------------- c. monotone convergence


def test_same_reward_repeated_moves_predicted_mean_monotonically_to_p(tmp_path):
    ws = _ws(tmp_path, claims=("C-001",))
    anchor = _anchor(ws)
    est = regret.BeliefRegretEstimator()
    means = []
    for n in range(1, 31):
        rec = ds.select_claims(ws, anchor, FAM, seed=n)
        means.append(est.per_decision(rec, decision_id=f"dec-{n}")["predicted_mean"])
        _bank(ws, "C-001", 1.0, dispatch_id=f"d-{n}")
    p = 2.0 / 3.0
    assert means[0] == pytest.approx(0.5)
    assert all(x < y for x, y in zip(means, means[1:])), means
    assert means[-1] == pytest.approx(p, abs=0.06)
    assert abs(means[-1] - p) < abs(means[1] - p)


# ------------------------------------------------------ d. isolation


def test_foreign_rows_never_move_a_decisions_regret_numbers(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    rec = ds.select_claims(ws, anchor, FAM, seed=8)
    chosen = rec["chosen"]
    regret.ReceiptLedger(ws).append(rec, decision_id="dec-1")
    _wire_chain(ws, chosen, "dec-1", dispatch_id="d-1")
    _bank(ws, chosen, 1.0, dispatch_id="d-1")
    base = regret.RegretCurve(ws).build()

    foreign = _clone_ws(tmp_path, ws, "ws-foreign")
    _bank(foreign, chosen, -1.0, dispatch_id="d-foreign-claim-other-did")
    _bank(foreign, "C-foreign", -1.0, dispatch_id="d-1-other-claim")
    _bank(foreign, chosen, -1.0, dispatch_id="d-foreign-anchor", anchor="f" * 12)
    _bank(foreign, chosen, -1.0, dispatch_id="d-foreign-family", family=FAM_B)
    moved = regret.RegretCurve(foreign).build()
    assert moved == base


# --------------------------------------------------- e. synthetic trio


def _true_r(p: float) -> float:
    """The rail reward whose (r+1)/3 image is p."""
    return round(3.0 * p - 1.0, 6)


def _uniform_true_regrets(n: int, true_p: dict) -> list[float]:
    """The uniform picker's per-episode TRUE regret: cycles claims in
    order regardless of belief; with the best claim always the max."""
    best = max(true_p.values())
    claims = sorted(true_p)
    return [round(best - true_p[claims[i % len(claims)]], 6) for i in range(n)]


def test_synthetic_trio_greedy_non_increasing_vs_uniform_linear(tmp_path):
    """e1: the greedy picker (belief-mean argmax over the real posterior)
    has non-increasing per-episode true regret; the uniform picker's
    cumulative regret grows linearly."""
    ws = _ws(tmp_path, claims=("C-001", "C-002"))
    anchor = _anchor(ws)
    true_p = {"C-001": 5.0 / 6.0, "C-002": 1.0 / 6.0}
    for i in range(2):
        _bank(ws, "C-001", -1.0, dispatch_id=f"pre-g-{i}")
        _bank(ws, "C-002", 1.0, dispatch_id=f"pre-b-{i}")
    est = regret.BeliefRegretEstimator()
    greedy = []
    for ep in range(10):
        rec = ds.select_claims(ws, anchor, FAM, seed=500 + ep)
        means = {
            claim: cand["calibration"]["alpha"]
            / (cand["calibration"]["alpha"] + cand["calibration"]["beta"])
            for claim, cand in rec["candidates"].items()
        }
        pick = min(means, key=lambda c: (-means[c], c))
        forced = dict(rec, chosen=pick)
        greedy.append(est.per_decision(forced, decision_id=f"g-{ep}", true_p=true_p)["true_regret"])
        _bank(ws, pick, _true_r(true_p[pick]), dispatch_id=f"d-{ep}")
    assert all(b <= a + 1e-9 for a, b in zip(greedy, greedy[1:])), greedy
    assert greedy[0] == pytest.approx(2.0 / 3.0)
    assert greedy[-1] == pytest.approx(0.0)
    uniform = _uniform_true_regrets(10, true_p)
    assert not all(b <= a + 1e-9 for a, b in zip(uniform, uniform[1:])), (
        "the uniform picker never learns: its per-episode regret is not non-increasing"
    )
    assert sum(uniform) / len(uniform) == pytest.approx(1.0 / 3.0)
    cumulative = [sum(uniform[: i + 1]) for i in range(len(uniform))]
    even = cumulative[1::2]
    assert even == pytest.approx([2.0 * k / 3.0 for k in range(1, len(even) + 1)]), (
        "the uniform picker's cumulative regret is linear"
    )


def test_synthetic_trio_confidently_wrong_calibration_rises_regret_flat(tmp_path):
    """e2: a confidently-high claim realizes falling p: calibration error
    rises while the belief regret stays flat."""
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    for i in range(10):
        _bank(ws, "C-001", 2.0, dispatch_id=f"d-conf-{i}")
    decisions = []
    for i, seed in enumerate((11, 12, 13)):
        rec = ds.select_claims(ws, anchor, FAM, seed=seed)
        assert rec["chosen"] == "C-001"
        did = f"conf-{i}"
        regret.ReceiptLedger(ws).append(rec, decision_id=did, seed=seed)
        _wire_chain(ws, "C-001", did, dispatch_id=f"ds-{i}")
        decisions.append(did)
    for i, r in enumerate((1.0, 0.0, -1.0)):
        _bank(ws, "C-001", r, dispatch_id=f"ds-{i}")
    face = regret.RegretCurve(ws).build()
    rows = face["decisions"]
    assert [r["decision_id"] for r in rows] == decisions
    assert [r["realized_p"] for r in rows] == pytest.approx([2.0 / 3.0, 1.0 / 3.0, 0.0], abs=1e-6)
    errors = [r["calibration_error"] for r in rows]
    assert errors[0] < errors[1] < errors[2], errors
    regrets = [r["belief_regret"] for r in rows]
    assert max(regrets) - min(regrets) < 0.08, regrets


def test_synthetic_trio_true_regret_with_preset_true_p(tmp_path):
    """e3: with the true p preset per claim, the true regret is the
    oracle gap max p − p_chosen."""
    ws = _ws(tmp_path)
    rec = ds.select_claims(ws, _anchor(ws), FAM, seed=21)
    true_p = {"C-001": 0.8, "C-002": 0.3}
    chosen = "C-002"
    forced = {
        "schema": rec["schema"],
        "anchor": rec["anchor"],
        "family": rec["family"],
        "seed": rec["seed"],
        "chosen": chosen,
        "candidates": rec["candidates"],
    }
    block = regret.BeliefRegretEstimator().per_decision(
        forced, decision_id="dec-true", true_p=true_p
    )
    assert block["true_regret"] == pytest.approx(0.5, abs=1e-9)
    best_forced = dict(forced, chosen="C-001")
    assert regret.BeliefRegretEstimator().per_decision(
        best_forced, decision_id="dec-best", true_p=true_p
    )["true_regret"] == pytest.approx(0.0, abs=1e-9)
    assert (
        regret.BeliefRegretEstimator().per_decision(rec, decision_id="dec-none")["true_regret"]
        is None
    )


# ------------------------------------------------ f. real-path simulation


def test_real_path_sim_good_underestimated_and_bad_overestimated(tmp_path):
    """The real ``Policy.sample`` + ``select_claims`` path with preset
    true p and multiple seeds — both initial states present."""
    ws = _ws(tmp_path, claims=("C-001", "C-002"))
    anchor = _anchor(ws)
    true_p = {"C-001": 5.0 / 6.0, "C-002": 1.0 / 6.0}
    for i in range(2):
        _bank(ws, "C-001", -1.0, dispatch_id=f"pre-g-{i}")
        _bank(ws, "C-002", 1.0, dispatch_id=f"pre-b-{i}")

    def _cal_mean(rec, claim):
        cal = rec["candidates"][claim]["calibration"]
        return cal["alpha"] / (cal["alpha"] + cal["beta"])

    first_family = Policy(ws, seed=100).sample(anchor, candidates={FAM: 1.0}, decision_id="fam-0")[
        "family"
    ]
    assert first_family == FAM
    rec0 = ds.select_claims(ws, anchor, FAM, seed=1000)
    assert _cal_mean(rec0, "C-001") < _cal_mean(rec0, "C-002"), (
        "initial state: the good claim must start underestimated and the bad claim overestimated"
    )

    ledger = regret.ReceiptLedger(ws)
    chosen_seq = []
    for ep in range(12):
        fam = Policy(ws, seed=100 + ep).sample(
            anchor, candidates={FAM: 1.0}, decision_id=f"fam-{ep}"
        )["family"]
        assert fam == FAM
        rec = ds.select_claims(ws, anchor, fam, seed=1000 + ep)
        chosen = rec["chosen"]
        did = f"sim-{ep}"
        ledger.append(rec, decision_id=did, seed=1000 + ep)
        _wire_chain(ws, chosen, did, dispatch_id=f"d-{ep}")
        _bank(ws, chosen, _true_r(true_p[chosen]), dispatch_id=f"d-{ep}")
        chosen_seq.append(chosen)
    assert "C-002" in chosen_seq, chosen_seq
    assert chosen_seq[-3:].count("C-001") >= 2, chosen_seq
    final_family = Policy(ws, seed=200).sample(
        anchor, candidates={FAM: 1.0}, decision_id="fam-final"
    )["family"]
    assert final_family == FAM
    rec_end = ds.select_claims(ws, anchor, FAM, seed=3000)
    assert _cal_mean(rec_end, "C-001") > _cal_mean(rec0, "C-001")
    assert _cal_mean(rec_end, "C-002") < _cal_mean(rec0, "C-002")
    face = regret.RegretCurve(ws).build()
    assert face["n_decisions"] == 12 and face["n_settled"] == 12
    assert face["warm"]["n_decisions"] == 12
    late = [r["calibration_error"] for r in face["decisions"][-3:]]
    assert all(abs(e) < 0.25 for e in late), late


# ------------------------------------------------ g. cold / warm split


def test_cold_and_warm_curves_are_reported_separately(tmp_path):
    ws = _ws(tmp_path, claims=("C-001",))
    anchor = _anchor(ws)
    est = regret.BeliefRegretEstimator()
    for n in range(1, 4):
        rec = ds.select_claims(ws, anchor, FAM, seed=n)
        block = est.per_decision(rec, decision_id=f"dec-{n}")
        assert block["mode"] == ("cold" if n == 1 else "warm")
        regret.ReceiptLedger(ws).append(rec, decision_id=f"dec-{n}")
        _wire_chain(ws, "C-001", f"dec-{n}", dispatch_id=f"d-{n}")
        _bank(ws, "C-001", 1.0, dispatch_id=f"d-{n}")
    face = regret.RegretCurve(ws).build()
    assert face["cold"]["n_decisions"] == 1
    assert face["warm"]["n_decisions"] == 2
    assert face["cold"]["n_settled"] == 1
    assert face["warm"]["n_settled"] == 2
    assert face["cold"]["mean_belief_regret"] == pytest.approx(0.0, abs=1e-9)
    assert face["warm"]["mean_belief_regret"] is not None
    assert [r["mode"] for r in face["decisions"]] == ["cold", "warm", "warm"]


# -------------------------------------------------- h. determinism


def test_curve_face_is_byte_identical_across_runs(tmp_path):
    ws = _ws(tmp_path)
    anchor = _anchor(ws)
    for i, seed in enumerate((31, 32, 33)):
        rec = ds.select_claims(ws, anchor, FAM, seed=seed)
        did = f"det-{i}"
        regret.ReceiptLedger(ws).append(rec, decision_id=did, seed=seed)
        _wire_chain(ws, rec["chosen"], did, dispatch_id=f"d-det-{i}")
        _bank(ws, rec["chosen"], 1.0, dispatch_id=f"d-det-{i}")
    a = regret.RegretCurve(ws).build()
    b = regret.RegretCurve(ws).build()
    ja = regret.to_json(a)
    jb = regret.to_json(b)
    assert ja == jb
    assert json.loads(ja) == a
    assert str(tmp_path) not in ja
    assert "minted_ts" not in ja
    keys = set()

    def _walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                keys.add(str(k))
                _walk(v)
        elif isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(a)
    assert not ({"ts", "timestamp", "uuid", "path", "out", "now"} & keys)
    assert "2026-" not in ja and "2027-" not in ja


# --------------------------------------------------- i. prompt purity


def test_no_estimator_outputs_in_prompt_construction_faces():
    faces = (
        "scripts/rlvr/compose.py",
        "scripts/strategy_sections.py",
        "scripts/rlvr/decision_context.py",
    )
    pattern = re.compile(
        r"""(\bbelief_regret\b|\bpredicted_mean\b|\bcalibration_error\b|"""
        r"""\bexpected_best\b|\bexpected_chosen\b|\btrue_regret\b)"""
    )
    hits: list[str] = []
    for rel in faces:
        text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        if pattern.search(text):
            hits.append(rel)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "rlvr":
                names = [a.name for a in node.names]
                if "regret" in names:
                    hits.append(f"{rel}:from-rlvr-import-regret")
            if isinstance(node, ast.Import):
                if any(a.name == "rlvr.regret" for a in node.names):
                    hits.append(f"{rel}:import-rlvr.regret")
    assert not hits, f"estimator outputs referenced in prompt-construction faces: {hits}"


# ------------------------------------------------------------ j. facade


def test_regret_is_exported_by_the_rlvr_facade():
    import rlvr

    assert "regret" in rlvr.__all__
    assert getattr(rlvr, "regret", None) is regret
