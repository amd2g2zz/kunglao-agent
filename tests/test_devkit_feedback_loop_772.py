# -*- coding: utf-8 -*-
"""tests/test_devkit_feedback_loop_772.py — the development mechanism's
feedback edge, as executable acceptance (issue #772).

Covers: the fingerprint spec's shape, the liveness gate in both
directions (a LIVE fixture workspace passes; an empty workspace — the
ctf-1 2026-10-18 shape, zero admissions and zero posterior movement —
must read RED), the verification and deferral gates' verdicts, the
escape-rate partition math, the invariant registry's cross-references,
and Gate 10's registration.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEVKIT = ROOT / "devkit"
for p in (str(ROOT), str(DEVKIT)):
    if p not in sys.path:
        sys.path.insert(0, p)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        name, DEVKIT / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def lg():
    return _load("liveness_gate")


def _live_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True)
    # issue-1004 R2b: the strategy-log rows live in the telemetry family
    # file, stamped (the fingerprint's ledger retargeted with the move)
    (ws / "runs" / "telemetry.jsonl").write_text(
        json.dumps({"schema": "strategy-log/1", "event": "dispatch",
                    "strategy": "sampled",
                    "claim": "C-001"}) + "\n" +
        # rollout chain Card C: the sub-skill bank's admitted-write row
        # (the subskill-bank-admitted fingerprint's fired evidence)
        json.dumps({"schema": "rollout-subskill-distill/1",
                    "family": "tf-snake", "ops": 1,
                    "observations": 2, "version": "0123456789abcdef"}) + "\n",
        encoding="utf-8")
    (logs / "kunglao-2026-10-18.jsonl").write_text(
        json.dumps({"action": "dispatch", "admitted": ["dispatch/C-001"],
                    "claim": "C-001"}) + "\n" +
        json.dumps({"action": "task_terminal_settlement",
                    "claim": "C-001"}) + "\n" +
        # issue 805: the closure battery's T2 + distill faces ride the
        # unified stream as their fired evidence
        json.dumps({"action": "t2_queue_built", "queued": 1}) + "\n" +
        json.dumps({"action": "distill_attempt", "phase": "triggered"})
        + "\n", encoding="utf-8")
    # issue-1004 R2c: the posterior-movement evidence rides the
    # knowledge family file under the guarded root — seeded through the
    # REAL bank face (the moved IO), never a hand-written file
    import rlvr.strategy_store as _ss772
    _ss772.append_store_row(ws, method_family="static",
                            status="DISPATCHED", credit=1.0)
    (ws / "runs" / "plan-receipts.jsonl").write_text(
        json.dumps({"schema": "plan-receipt/1", "claim": "C-001",
                    "admitted": ["dispatch/C-001"],
                    "chosen": "dispatch/C-001"}) + "\n", encoding="utf-8")
    # #769: the round close projects the policy-state surface — the
    # live-workspace contract grew the policy-state-fresh fingerprint.
    (ws / "runs" / "policy-state.json").write_text(
        json.dumps({"schema": "policy-state/1", "round": 1,
                    "claim": "C-001", "candidates": {},
                    "admitted": ["dispatch/C-001"],
                    "chosen": "dispatch/C-001",
                    "posterior": {}, "ts": "2026-10-18T00:00:00Z"})
        + "\n", encoding="utf-8")
    # issue-802: the live-workspace contract grew the
    # blind-settlement-wired fingerprint — a settlement-wire/1 row
    # carrying the settler identity (the blind face fired)
    (ws / "runs" / "settlement.jsonl").write_text(
        json.dumps({"schema": "settlement-wire/1",
                    "ts": "2026-10-24T00:00:00Z", "claim": "C-001",
                    "identity": "kunglao-settler", "settled": True})
        + "\n", encoding="utf-8")
    # the trigger-bus faces (the terminal-trigger slice): the store-minted
    # settlement event, the pending-set sweep, the stop-face orphan scan,
    # and the q-cell settlement bank each carry their fired evidence
    with (logs / "kunglao-2026-10-18.jsonl").open("a",
                                                  encoding="utf-8") as fh:
        fh.write(
            json.dumps({"action": "claim_settled", "claim": "C-001",
                        "actor": "claims_store:settle_refuted"}) + "\n" +
            json.dumps({"action": "rollup_sweep", "claim": "C-001",
                        "actor": "rollup"}) + "\n" +
            json.dumps({"action": "warn", "actor": "telemetry",
                        "detail": "hooks: incremental_reward."
                                  "sweep_orphan_launches: 1 orphan launch "
                                  "stash(es) with no transitions row"})
            + "\n")
    (ws / "runs" / "experience.jsonl").write_text(
        json.dumps({"schema": "q-cell-obs/1", "source": "settlement",
                    "dispatch_id": "d-001", "credit": 1.0})
        + "\n"
        # the reject seam's fired evidence: one dispatch-reject/1 row
        # with the worker_budget reason token (the chokepoint's
        # feedback write)
        + json.dumps({"schema": "dispatch-reject/1",
                      "ts": "2026-10-18T00:00:00Z",
                      "claim_ref": "C-001", "dispatch_id": "C-001",
                      "action_type": "dispatch",
                      "o": {"status": "rejected",
                            "class": "worker_budget.snapshot"},
                      "detail": None, "trace_id": None})
        + "\n", encoding="utf-8")
    # the judge capped-bonus face (WP-R7): the bonus bank carries its
    # fired evidence through the REAL bank faces (the dispatch row the
    # arm_key join matches, then the judge_bonus credit row) — never a
    # hand-written row
    import rlvr.q_cells as _qc772
    _qc772.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": "static-symbolic",
                       "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "none", "tier": 0},
        claim="C-001")
    _qc772.observe_judge_bonus(ws, "C-001", 0.3,
                               reason="judge-bonus:judge-agent-1")
    # the tick-summary observability family: the join row, the gate
    # skip, the refused promotion and the landed register write each
    # carry their fired evidence in the unified stream
    with (logs / "kunglao-2026-10-18.jsonl").open("a",
                                                  encoding="utf-8") as fh:
        fh.write(
            json.dumps({"action": "tick_summary", "host": "decide"})
            + "\n" +
            json.dumps({"action": "dispatch_skipped",
                        "matched_rule": "tier"}) + "\n" +
            json.dumps({"action": "promotion_refused", "claim": "C-001"})
            + "\n" +
            json.dumps({"action": "register_mutated",
                        "artifact": "claim-register.yaml"}) + "\n")
    # the growth-loop faces (WP-R4): the produced client, the minted
    # epistemic claim and the minted oracle case each carry their fired
    # evidence through their REAL faces (never a hand-written row)
    import oracle_client_producer as _ocp772
    _ocp772.produce(ws)
    import plan_epistemics as _pe772
    _pe772.mint(ws, unknowns=[{
        "pq_id": "q_dispatch_mode",
        "question": "Is dispatch static or dynamic?",
        "candidates": {"static": 1.0, "dynamic": 1.0},
        "promotion_gate": "PROVEN fact cites the dispatch mechanism",
    }])
    from hypothesis_store import Hypothesis as _Hyp772
    from hypothesis_store import HypothesisStore as _HS772
    _hs = _HS772(ws / "hypotheses")
    for _hid in ("H-771", "H-772"):
        _hs.create(_Hyp772(id=_hid, claim_id="C-001",
                           competitor_group="hyp-H-771",
                           candidates=["a", "b"]))
    (ws / "evidence").mkdir(exist_ok=True)
    (ws / "evidence" / "blob.bin").write_bytes(b"LIVE-FIXTURE-PROBE")
    import mint_oracle_case as _moc772
    _moc772.mint(ws, {
        "id": "case-mint-live",
        "channel": "probe",
        "target_pq": "q_dispatch_mode",
        "hypothesis_ref": "H-771",
        "update_map": {"green_up": ["H-771"], "red_up": ["H-772"]},
        "params": {"artifact": "evidence/blob.bin"},
        "expected": [{"field": "artifact_present", "value": True,
                      "evidence_refs": ["blob.bin"]}],
        "mutations": [{"field": "artifact_present", "kind": "omit"}],
        "verification": {
            "artifact": "artifact file at evidence/blob.bin",
            "artifact_kind": "address",
            "criterion": "byte-match",
            "threshold": {"min_hits": 1},
            "feeds_decision": "dispatch-mode promotion",
        },
    })
    # the dark-modules observability faces: the four analysis-critical
    # rlvr modules exercise their REAL emit faces (never a hand-written
    # row), so the settlement_ruled / rollout_budget_* / slot_decision /
    # triples_regenerated fingerprints prove themselves on this fixture
    (ws / "claim-register.yaml").write_text("claims: []\n",
                                            encoding="utf-8")
    (ws / "evidence" / "raw-step.bin").write_bytes(b"RAW-STEP-ARTIFACT")
    import rlvr.ledger as _rl772
    _rl772.record(ws, kind="task", anchor="C-001", signals=[
        {"type": "oracle_verdict", "source": "oracle_runner",
         "value": "pass", "ts": "2026-10-18T00:00:00Z"}])
    import rlvr.settlement_scorer as _bss772
    _blind772 = _bss772.settle_blind(
        ws, "task/C-001",
        {"actions": [{"action_id": "step-1", "credit": 1.0,
                      "evidence": ["evidence/raw-step.bin"]}],
         "trajectory_credit": 1.0},
        input_doc=_bss772.settler_input(
            ws, claim="C-001", identity="kunglao-settler",
            artifact_paths=["evidence/raw-step.bin"]),
        oracle_verdict="pass", has_reproducible_evidence=False,
        claim="C-001")
    assert _blind772["settled"] is True, _blind772
    from datetime import datetime as _dt772, timedelta as _td772
    from datetime import timezone as _tz772
    import rlvr.rollout_timer as _timer772
    _now772 = _dt772(2026, 10, 18, 12, 0, 0, tzinfo=_tz772.utc)
    _timer772.arm(ws, "r-live", claim="C-001", kind="claim",
                  difficulty="hard", now=_now772, base_estimate_min=30.0)
    _timer772.cancel(ws, "r-live", now=_now772, reason="done")
    # the expiry face needs a timer that reaches its deadline
    _timer772.arm(ws, "r-live-expired", claim="C-001", kind="claim",
                  difficulty="hard", now=_now772, base_estimate_min=30.0)
    _timer772.fire(ws, "r-live-expired",
                   now=_now772 + _td772(minutes=30))
    import rlvr.pool_scheduler as _ps772
    _ps772.select_batch(
        [{"task_id": "t-live", "family": "f", "tools": []}],
        1, deps={}, tiers={"t-live": 1}, tool_load={}, ws=ws)
    import rlvr.triples as _triples772
    _triples772.extract(ws)
    # the growth faces emitted through kunglao_log, which owns its own
    # timestamped files; the fixture collapses every log stream back
    # into the seeded file so the runs/logs/latest reads see ALL rows
    # the mock-round gate instrument: the checklist emitter's fired
    # evidence — one round-verdict/1 doc (five criteria rows, seed +
    # round stamped) under runs/round-verdict/
    (ws / "runs" / "round-verdict").mkdir(parents=True, exist_ok=True)
    (ws / "runs" / "round-verdict" / "round-1.json").write_text(
        json.dumps({"schema": "round-verdict/1", "round": 1, "seed": 1,
                    "criteria": [
                        {"schema": "round-verdict/1", "round": 1,
                         "seed": 1, "criterion": f"S{i}",
                         "passed": True, "detail": {}}
                        for i in range(1, 6)]})
        + "\n", encoding="utf-8")
    merged: list[str] = []
    for log_f in sorted(logs.glob("kunglao-*.jsonl")):
        merged.extend(ln for ln in
                      log_f.read_text(encoding="utf-8").splitlines()
                      if ln.strip())
    for log_f in logs.glob("kunglao-*.jsonl"):
        log_f.unlink()
    seeded = logs / "kunglao-2026-10-18.jsonl"
    existing = seeded.read_text(encoding="utf-8").splitlines() \
        if seeded.exists() else []
    seeded.write_text("\n".join(existing + merged) + "\n",
                      encoding="utf-8")
    cases = ws / "oracle" / "cases"
    cases.mkdir(parents=True, exist_ok=True)
    (cases / "case-001.yaml").write_text(
        "channel: repl\nhypothesis_ref: H-001\nupdate_map: {}\n",
        encoding="utf-8")
    # issue 805: the live-workspace contract grew the HOOK battery
    # faces — ONE worker_battery pass row (every registered dispatch
    # check) is the per-check fingerprints' evidence; the closure
    # faces prove themselves on their own artifacts.
    checks = ",".join(sorted(
        ["stepsettled", "workers", "max_retries", "cap", "branchbudget",
         "tools", "hostchan", "deadline", "envelope", "tiercons", "tier",
         "selfcap", "heartbeat", "drift", "health", "envfresh",
         "envpremise", "backtrack", "zerooutput", "plan", "granularity",
         "toolfirst", "toolsearch", "handroll", "agenttype", "rotation",
         "methodfamily", "priority", "snapshot"]))
    (ws / "runs" / "gate-telemetry.jsonl").write_text(
        json.dumps({"gate": "worker_battery", "rc": 0, "msg": checks})
        + "\n", encoding="utf-8")
    (ws / "runs" / "step-ledger.jsonl").write_text(
        json.dumps({"schema": "step-record/2", "claim_ref": "C-001",
                    "outcome": "completed"}) + "\n", encoding="utf-8")
    strategy = ws / "runs" / "round-strategy"
    strategy.mkdir(parents=True)
    (strategy / "tick-0001.yaml").write_text(
        "schema: round-strategy/1\ntick: 1\n", encoding="utf-8")
    (ws / "runs" / ".rl-digest.json").write_text(
        json.dumps({"schema": "rl-digest/1", "round": 1,
                    "lead": None}) + "\n", encoding="utf-8")
    return ws


def test_fingerprints_schema_and_seeds():
    fps = json.loads(
        (DEVKIT / "liveness_fingerprints.json").read_text(encoding="utf-8"))
    assert fps["schema"] == "liveness-fingerprints/1"
    assert len(fps["fingerprints"]) >= 5
    ids = {f["id"] for f in fps["fingerprints"]}
    assert {"rl-sampler-exit", "rl-admission-consumed",
            "rl-posterior-moved"} <= ids


def test_liveness_ledger_green_on_live_fixture(lg, tmp_path):
    rc = lg.run_ledger(_live_ws(tmp_path))
    assert rc == 0


def test_liveness_ledger_red_on_decorative_workspace(lg, tmp_path):
    """The ctf-1 2026-10-18 shape: ledgers exist but zero admissions,
    zero posterior movement, default strategy — the gate MUST read
    this as RED (exit 1), never as a silent skip."""
    ws = tmp_path / "ws"
    logs = ws / "runs" / "logs"
    logs.mkdir(parents=True)
    (ws / "runs" / "telemetry.jsonl").write_text(
        json.dumps({"schema": "strategy-log/1", "event": "dispatch",
                    "strategy": "default",
                    "claim": "C-001"}) + "\n", encoding="utf-8")
    (logs / "kunglao-2026-10-18.jsonl").write_text(
        json.dumps({"action": "tick"}) + "\n", encoding="utf-8")
    rc = lg.run_ledger(ws)
    assert rc == 1


def test_posterior_sentinel_is_family_level(lg, tmp_path, monkeypatch):
    """INV-003 is a FAMILY-level signal (the liveness upgrade card).

    The production-broadcast shape (both 2026-10 runs: settlement rows
    with arm=NULL broadcast same-value mass to case cells) must NOT
    satisfy rl-posterior-moved — key-less posterior movement is exactly
    the decorative case the sentinel exists to catch. The same store
    with ONE arm-keyed row passes: family attribution is the signal.
    Both shapes seed through the REAL faces into the workspace's own
    knowledge family file (workspace-local since issue-1005 — each case
    gets its own workspace, so the evaluations stay independent).
    """
    import rlvr.strategy_store as ss772
    spec = next(f for f in lg.load_fingerprints()["fingerprints"]
                if f["id"] == "rl-posterior-moved")

    def _seed_and_check(name: str, seed, expect_ok: bool) -> None:
        monkeypatch.delenv("KUNGLAO_POSTERIOR_STORE", raising=False)
        ws = tmp_path / name
        ws.mkdir()
        seed(ws)
        ok, detail = lg.evaluate_fingerprint(ws, spec)
        assert ok is expect_ok, f"{name}: {detail}"

    # case-level movement: the row carries NO arm attribution
    def _bare(ws):
        ss772.append_row(ws, {
            "schema": "posterior-store/1", "ts": "2026-11-09T00:00:00Z",
            "workspace_id": "ws", "arm_key": "", "method_family": "",
            "feature_key": "none", "fingerprint": None, "status": "ok",
            "credit": 1.0, "censored": False, "facts_citing": 0,
            "propensity": None, "phi_delta": None,
            "provenance": {"dispatch_id": ""}, "claim": "C-001"})

    # the one arm-keyed row: family-level movement
    def _keyed(ws):
        ss772.append_store_row(ws, method_family="static", status="ok",
                               credit=1.0, claim="C-002")

    _seed_and_check("bare", _bare, False)
    _seed_and_check("keyed", _keyed, True)


def test_liveness_missing_ledger_is_fail_not_skip(lg, tmp_path):
    ws = tmp_path / "empty-ws"
    ws.mkdir()
    rc = lg.run_ledger(ws)
    assert rc == 1


def test_verification_gate_verdicts():
    vg = _load("verification_gate")
    good = vg.check_body("## Summary\nx\n\n## Verification\n\n```\n"
                         "uv run pytest tests/x.py\n```\n")
    assert good[0]
    bad = vg.check_body("## Summary\nno verification section\n")
    assert not bad[0] and "Verification" in bad[1]
    empty = vg.check_body("## Verification\n\nnothing fenced\n")
    assert not empty[0] and "fenced" in empty[1]


def test_verification_gate_fence_output_comments_are_not_headings():
    """Regression (first live body): an output comment like
    '# 10 passed' inside the fence must not terminate the section."""
    vg = _load("verification_gate")
    body = ("## Verification\n\n```\nuv run pytest tests/x.py -q\n"
            "# 10 passed in 0.38s\n```\n")
    ok, why = vg.check_body(body)
    assert ok, why


def test_deferral_guard_verdicts():
    dg = _load("deferral_guard")
    ok_none = dg.check_body("a plain body", [])
    assert ok_none[0]
    bad = dg.check_body("the executor lands later in a follow-up", [])
    assert not bad[0] and "linked issue" in bad[1]
    ok_linked = dg.check_body("the executor lands later",
                              ["#773"])
    assert ok_linked[0]


def test_escape_rate_partition():
    er = _load("escape_rate")
    issues = [
        {"createdAt": "2026-10-17T10:00:00Z", "number": 1},
        {"createdAt": "2026-10-19T10:00:00Z", "number": 2},
        {"createdAt": "2026-10-01T10:00:00Z", "number": 3},
    ]
    r = er.compute_rate(issues, "2026-10-18", since="2026-10-15")
    assert r == {"release_total": 2, "pre": 1, "post": 1,
                 "escape_rate": 50.0, "escaped_issues": [2]}


def test_invariant_registry_cross_references():
    inv = json.loads((DEVKIT / "invariants" / "registry.json")
                     .read_text(encoding="utf-8"))
    assert inv["schema"] == "invariants/1"
    assert len(inv["invariants"]) >= 8
    fps = json.loads((DEVKIT / "liveness_fingerprints.json")
                     .read_text(encoding="utf-8"))
    fp_ids = {f["id"] for f in fps["fingerprints"]}
    for i in inv["invariants"]:
        if i.get("fingerprint") is not None:
            assert i["fingerprint"] in fp_ids, i["id"]


def test_gate10_registered_in_gates():
    qg = _load("quality_gates")
    assert 10 in qg.GATES
    assert qg.GATES[10][0] == "Liveness"


def test_spec_coverage_flags_open_change_without_contract(
        tmp_path, monkeypatch):
    sc = _load("spec_coverage")
    changes = tmp_path / "changes" / "issue-900-example"
    changes.mkdir(parents=True)
    (changes / "tasks.md").write_text("- [ ] do the thing\n",
                                      encoding="utf-8")
    (changes / "proposal.md").write_text(
        "a proposal citing INV-001 but no contract section\n",
        encoding="utf-8")
    violations = sc.check_change(changes, {"INV-001"})
    assert any("Integration contract" in v for v in violations)
    assert not any("invariant citation" in v for v in violations)
