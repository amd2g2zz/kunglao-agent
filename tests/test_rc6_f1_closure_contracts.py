# -*- coding: utf-8 -*-
"""rc6 fix wave F1 — closure-tail contracts & idempotency (K1/K2/K6/K7/K24).

Contract pins:
  1. K1 — the kunglao-redteam record template carries the machine-parseable
     `verdict:` + `verifier-identity:` lines the mint / write_gate require.
  2. K2 — a duplicate settlement (identical re-apply) still mints the claim
     (IN_PROGRESS -> PROVEN once verification lands) without double-banking.
  3. K6/K7/K24 — verifier-role dispatches never ride the producer dispatch
     transaction (no register flip, no producer committed dispatch, no
     to:null provenance row); non-blind PROVEN promotion writes provenance.
"""
from __future__ import annotations

import json
import re
import sys
import textwrap
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
HOOKS = ROOT / "hooks"
for p in (SCRIPTS, ROOT / "tests", HOOKS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from _factories import seed_difficulty, seed_verifier_dispatch, write_claims_register  # noqa: E402
import claims_store as cs  # noqa: E402
import kunglao_record  # noqa: E402
import verifier_identity as vident  # noqa: E402
import verifier_integrity as vi  # noqa: E402
import write_gate as wg  # noqa: E402
from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import scalar as rlvr_scalar  # noqa: E402
from rlvr import settlement_gate as wire  # noqa: E402 — the gate

T0 = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
T1 = datetime(2026, 12, 14, 12, 1, 0, tzinfo=timezone.utc)


# ================================================================ K1

def _redteam_template_block() -> str:
    text = (ROOT / "agents" / "kunglao-redteam.md").read_text(
        encoding="utf-8")
    m = re.search(
        r"Write `runs/verify-redteam-<target>\.md`[^\n]*\n\s*```[^\n]*\n"
        r"(.*?)\n```",
        text, re.DOTALL)
    assert m, "redteam agent must carry the runs/verify-redteam-<target>.md template"
    return m.group(1)


def test_redteam_template_record_parses_as_verification_contract(tmp_path):
    """K1: a record written from the template's required shape must
    resolve as PASSED (verifier_integrity) and satisfy write_gate R1."""
    tpl = _redteam_template_block()
    assert re.search(r"^verdict:\s*\S+", tpl, re.M), (
        "template lacks the machine-parseable `verdict:` line")
    assert re.search(r"^verifier-identity:\s*\S+", tpl, re.M), (
        "template lacks the `verifier-identity:` line")
    assert tpl.index("verdict:") < tpl.index("## Claim under attack"), (
        "the verdict: line belongs in the record header")
    assert tpl.index("verifier-identity:") < tpl.index("## Claim under attack")
    assert vident.extract_from_md(tpl) is None, (
        "an unfilled angle-bracket placeholder is not a verifier identity")

    record = re.sub(r"^verdict:.*$", "verdict: CONFIRMED", tpl, flags=re.M)
    record = re.sub(r"^verifier-identity:.*$",
                    "verifier-identity: rt-f1-test", record, flags=re.M)
    record = record.replace("<claim/target description>", "C-1 (F-1)")
    record = record.replace("<the claim, as given by the orchestrator>",
                            "C-1 F-1")

    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "runs" / "verify-redteam-C-1.md").write_text(record,
                                                       encoding="utf-8")
    ok, word, detail = vi.resolve_verification(
        ws, "C-1", "runs/verify-redteam-C-1.md")
    assert ok is True and word == "confirmed", (ok, word, detail)
    wok, why = wg._fact_runs_records("F-1", ws)
    assert wok is True, why


def test_redteam_agent_states_write_gate_contract():
    """K1 drift guard: the agent contract names the write_gate mint
    requirement (CONFIRMED + verifier-identity citing the fact)."""
    text = (ROOT / "agents" / "kunglao-redteam.md").read_text(
        encoding="utf-8")
    assert "write_gate" in text
    assert "verifier-identity" in text
    assert "verdict:" in text
    assert "CONFIRMED" in text


# ================================================================ K2

def _settle_ws(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "evidence").mkdir()
    (ws / "evidence" / "raw-step.bin").write_bytes(b"raw-step-artifact-bytes")
    (ws / "claim-register.yaml").write_text(
        "claims:\n  - id: C-9\n    status: IN_PROGRESS\n", encoding="utf-8")
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: synthetic-settlement-rules\n", encoding="utf-8")
    return ws, rules


STEP = "rl-9-s1"
SESSION = "sess-9"


def _wire_verdict(ws: Path) -> None:
    """The sanctioned writer lands the ruling (identity + step bound)."""
    wire.record_settler_launch(ws, "C-9", SESSION, step_id=STEP)
    wire.write_sealed_verdict(ws, STEP, {
        "schema": "settlement-verdict/1",
        "identity": f"settler:{SESSION}",
        "claim": "C-9",
        "step_id": STEP,
        "actions": [{"action_id": STEP, "credit": 0.5,
                     "evidence": ["evidence/raw-step.bin"]}],
        "trajectory_credit": 0.5,
    })


def _wire_rows(ws: Path) -> list[dict]:
    return [r for r in cl.read(ws, "settlement")
            if str(r.get("schema") or "") == "settlement-gate/1"]


def _rollout_rows(ws: Path) -> list[dict]:
    p = ws / "runs" / "settlement.jsonl"
    if not p.is_file():
        return []
    return [r for r in (json.loads(ln) for ln in
                        p.read_text(encoding="utf-8").splitlines() if ln.strip())
            if str(r.get("schema") or "") == "rollout-ledger/1"]


def test_duplicate_settlement_mints_claim_without_double_banking(tmp_path):
    """K2: first settle passes the oracle but mints nothing (no
    verification record); a later verification + re-settle returns the
    ledger duplicate — the claim must still mint IN_PROGRESS -> PROVEN."""
    ws, rules = _settle_ws(tmp_path)
    wire.park_input(ws, "C-9", STEP, ["evidence/raw-step.bin"],
                    rules_path=rules)
    _wire_verdict(ws)

    first = wire.settle(ws, "C-9", step_id=STEP, oracle_verdict="pass", now=T0)
    assert first["settled"] is True, first
    assert first["claim_transition"]["ok"] is False
    assert "verification" in first["claim_transition"]["reason"]
    reg = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    assert reg["claims"][0]["status"] == "IN_PROGRESS"

    # the verification record lands late — the production order
    (ws / "runs" / "verify-redteam-C-9.md").write_text(
        "verifier-identity: v-1\nverdict: CONFIRMED\nclaim: C-9\n",
        encoding="utf-8")
    exp_file = ws / "runs" / "experience.jsonl"
    exp_before = exp_file.read_bytes() if exp_file.is_file() else b""
    rollouts_before = len(_rollout_rows(ws))

    second = wire.settle(ws, "C-9", step_id=STEP, oracle_verdict="pass", now=T1)
    assert second["settled"] is False, second
    assert second.get("duplicate") is True, second
    mint = second["claim_transition"]
    assert mint["ok"] is True, mint
    assert (mint["from"], mint["to"]) == ("IN_PROGRESS", "PROVEN")
    reg = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    assert reg["claims"][0]["status"] == "PROVEN"
    assert any(r["claim_transition"]["ok"] is True
               for r in _wire_rows(ws) if r.get("claim") == "C-9")

    # no double credit / q-cell row on the duplicate path
    assert len(_rollout_rows(ws)) == rollouts_before
    exp_after = exp_file.read_bytes() if exp_file.is_file() else b""
    assert exp_after == exp_before, "duplicate settlement re-banked"


def test_settle_face_rerun_after_proven_writes_no_more_provenance(tmp_path):
    """K2/review: settle_face reruns every stop while the parked docs
    persist — the duplicate re-settle after PROVEN must be idempotent
    (already-applied receipt, no new to:null refused provenance rows)."""
    ws, rules = _settle_ws(tmp_path)
    wire.park_input(ws, "C-9", STEP, ["evidence/raw-step.bin"],
                    rules_path=rules)
    _wire_verdict(ws)
    (ws / "runs" / "verify-redteam-C-9.md").write_text(
        "verifier-identity: v-1\nverdict: CONFIRMED\nclaim: C-9\n",
        encoding="utf-8")

    first = [wire.settle(ws, "C-9", step_id=STEP, oracle_verdict="pass",
                         now=T0)]
    assert len(first) == 1 and first[0]["claim_transition"]["ok"] is True
    reg = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    assert reg["claims"][0]["status"] == "PROVEN"
    prov_after_first = _prov(ws)
    assert len(prov_after_first) == 1

    second = [wire.settle(ws, "C-9", step_id=STEP, oracle_verdict="pass",
                          now=T1)]
    assert len(second) == 1
    mint = second[0]["claim_transition"]
    assert mint["ok"] is True, mint
    assert mint["reason"] == "already-applied"
    assert (mint["from"], mint["to"]) == ("PROVEN", "PROVEN")
    assert _prov(ws) == prov_after_first, _prov(ws)
    assert not any(r.get("to") is None for r in _prov(ws))


# ================================================================ K6/K7/K24

def _claims_ws(tmp_path: Path, status: str = "IN_PROGRESS") -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    write_claims_register(ws, [{"id": "C-1", "status": status,
                                "dispatch_count": 0}])
    return ws


def _reg_status(ws: Path, claim: str = "C-1") -> str | None:
    doc = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
    for c in (doc.get("claims") or []):
        if str(c.get("id") or "") == claim:
            return str(c.get("status") or "")
    return None


def _prov(ws: Path) -> list[dict]:
    p = ws / cs.PROVENANCE_REL
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _ledger(ws: Path) -> list[dict]:
    p = ws / cs.DISPATCH_LEDGER_REL
    if not p.is_file():
        return []
    return [json.loads(ln) for ln in
            p.read_text(encoding="utf-8").splitlines() if ln.strip()]


def test_verifier_role_dispatch_skips_producer_transaction(tmp_path):
    """K6: a verifier-role dispatch on an IN_PROGRESS claim records a
    ledger liveness row but never flips the register, never counts as a
    producer committed dispatch, and writes no to:null provenance row."""
    ws = _claims_ws(tmp_path, "IN_PROGRESS")
    began = cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-redteam", role="verifier")
    assert began.ok, began
    done = cs.commit_dispatch(ws, "C-1")
    assert done.ok, done

    assert _reg_status(ws) == "IN_PROGRESS"
    doc = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    assert doc["claims"][0].get("dispatch_count", 0) == 0
    assert cs.committed_dispatch_ids(ws, "C-1") == []
    assert cs.latest_committed_dispatch(ws, "C-1") is None
    assert not (ws / "runs" / "dispatch-launch-C-1.json").exists()
    assert not any(r.get("to") is None for r in _prov(ws))
    ledger = _ledger(ws)
    assert any(r.get("dispatch_id") == began.journal_id
               and r.get("state") == "verifier" for r in ledger), ledger
    assert cs.confirm_dispatch(ws, "C-1") is True


def test_claims_store_infers_verifier_role_from_agent_name(tmp_path):
    """K6: a redteam/settler agent name resolves to the verifier-role
    transaction even when the caller does not pass the role explicitly."""
    ws = _claims_ws(tmp_path, "IN_PROGRESS")
    began = cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-redteam")
    assert began.ok and cs.commit_dispatch(ws, "C-1").ok
    assert _reg_status(ws) == "IN_PROGRESS"
    assert cs.committed_dispatch_ids(ws, "C-1") == []
    assert any(r.get("state") == "verifier" for r in _ledger(ws))


def test_failed_producer_dispatch_writes_no_to_null_provenance(tmp_path):
    """K7: a producer dispatch transaction that fails its register step
    records the failure on the dispatch ledger, never as a to:null
    provenance row."""
    ws = _claims_ws(tmp_path, "IN_PROGRESS")
    assert cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-worker").ok is True
    done = cs.commit_dispatch(ws, "C-1")
    assert done.ok is False and "register" in done.reason
    assert _reg_status(ws) == "IN_PROGRESS"
    assert not any(r.get("to") is None for r in _prov(ws)), _prov(ws)
    failed = [r for r in _ledger(ws) if r.get("state") == "failed"]
    assert failed and failed[-1].get("reason") == "step-register-failed", (
        failed)


def test_dispatch_failure_reason_clears_after_applied_settlement(tmp_path):
    """K7/review: a failed commit is NOT a sticky outcome — once the
    claim applied a settlement transition later, dispatch_failure_reason
    is empty and the censoring classifier sees a strategy outcome."""
    ws = _claims_ws(tmp_path, "IN_PROGRESS")
    assert cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-worker").ok is True
    done = cs.commit_dispatch(ws, "C-1")
    assert done.ok is False
    assert cs.dispatch_failure_reason(ws, "C-1") == "step-register-failed"

    settled = cs.apply(ws, "C-1", "settle_refuted", actor="orchestrator",
                       evidence="rule-out re-verified")
    assert settled.ok is True
    reason = cs.dispatch_failure_reason(ws, "C-1")
    assert reason == "", reason
    assert rlvr_scalar.outcome_censor_class(reason) is None


def test_verifier_role_resolution_matches_agent_payload_shapes():
    """K6 single-source role check: redteam/settler/verdict-scorer agent
    names resolve across the Agent tool payload shapes; workers stay
    producers."""
    import lib_kunglao as lk
    assert lk.is_verifier_role_dispatch(
        {"tool_input": {"subagent_type": "kunglao-agent:kunglao-redteam"}})
    assert lk.is_verifier_role_dispatch(
        {"tool_input": {"subagent_type": "kunglao-redteam"}})
    assert lk.is_verifier_role_dispatch(
        {"tool_input": {"name": "kunglao-settler"}})
    assert lk.is_verifier_role_dispatch(
        {},
        '{"kunglao_dispatch": {"version": 1, "claim": "C-1", "tier": 1, '
        '"agent": "kunglao-redteam"}}')
    assert not lk.is_verifier_role_dispatch(
        {"tool_input": {"name": "kunglao-worker"}})
    assert not lk.is_verifier_role_dispatch({})


def test_pre_check_routes_verifier_dispatch_through_role_aware_txn(tmp_path):
    """K6 hook wiring: worker_budget pre_check resolves the redteam agent
    role and skips the producer transaction on an IN_PROGRESS claim."""
    import event_loop
    import worker_budget_sinks as sinks

    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "facts" / "_INDEX.md").write_text("# _INDEX\n", encoding="utf-8")
    (ws / "claim_deps.yaml").write_text("depends_on: {}\n",
                                        encoding="utf-8")
    (ws / "claim-register.yaml").write_text(yaml.safe_dump({"claims": [{
        "id": "C-1", "status": "IN_PROGRESS",
        "statement": "plain open question",
        "evidence_tier_attempted": 0, "promotion_attempts": 0,
    }]}), encoding="utf-8")
    event_loop.register_listener(ws, session="f1-t")
    paths = {"workspace": str(ws), "state": ws / "analysis_state.txt",
             "register": ws / "claim-register.yaml",
             "deps": ws / "claim_deps.yaml",
             "task_spec": ws / "task_spec.yaml"}
    prompt = ('{"kunglao_dispatch": {"version": 1, "claim": "C-1", '
              '"tier": 1, "tools": ["Read"], "agent": "kunglao-redteam", '
              '"method_family": "red-team-verification", '
              '"action_type": "verify", "context_recipe": "facts_snapshot", '
              '"verification_mode": "static", "control": "continue"}}\n'
              'facts-snapshot: 1 facts')
    payload = {"tool_input": {"subagent_type": "kunglao-redteam",
                              "description": "", "prompt": prompt}}
    rc = sinks.pre_check(payload, paths)
    assert rc == 0
    assert _reg_status(ws) == "IN_PROGRESS"
    doc = yaml.safe_load(
        (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    assert doc["claims"][0].get("dispatch_count", 0) == 0
    assert cs.committed_dispatch_ids(ws, "C-1") == []
    assert not any(r.get("to") is None for r in _prov(ws)), _prov(ws)
    assert any(r.get("state") == "verifier" for r in _ledger(ws))


def test_one_worker_plus_redteam_dispatch_credits_the_worker(tmp_path):
    """K24: committed_dispatch_ids stays producer-only; one worker plus
    one redteam dispatch resolves credit to the worker (no 'multiple
    producers' refusal)."""
    ws = _claims_ws(tmp_path, "OPEN")
    worker = cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-worker")
    assert worker.ok and cs.commit_dispatch(ws, "C-1").ok
    assert cs.confirm_dispatch(ws, "C-1") is True
    worker_id = worker.journal_id
    assert _reg_status(ws) == "IN_PROGRESS"

    redteam = cs.begin_dispatch(
        ws, "C-1", actor="hook:worker_budget", tier=1, prompt="p",
        agent="kunglao-redteam", role="verifier")
    assert redteam.ok and cs.commit_dispatch(ws, "C-1").ok
    assert redteam.journal_id != worker_id
    assert cs.committed_dispatch_ids(ws, "C-1") == [worker_id]

    (ws / "evidence").mkdir()
    (ws / "evidence" / "raw-step.bin").write_bytes(b"raw")
    rules = tmp_path / "rules.yaml"
    rules.write_text("rules: synthetic\n", encoding="utf-8")
    wire.park_input(ws, "C-1", STEP, ["evidence/raw-step.bin"],
                    rules_path=rules)
    # the parked informed doc carries the claim's committed dispatch ids
    # (the producer-only binding the worker/verifier roles resolve)
    assert wire.load_input(ws, STEP) is not None
    assert cs.committed_dispatch_ids(ws, "C-1") == [worker_id]


_VALID_SIGNOFF = textwrap.dedent("""\
    ```yaml
    verifier_sign_off:
      verifier_id: kunglao-redteam-w2
      refute_attempt: "tried grep for alt-config; not found - claim holds"
      sign_off_at: 2026-12-14T02:00:00Z
      verdict: CONFIRMED
    ```
    """)


def _promotable_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "facts").mkdir(parents=True)
    (ws / "runs").mkdir()
    (ws / "analysis_state.txt").write_text("[current_task]\n",
                                          encoding="utf-8")
    write_claims_register(ws, [{
        "id": "C-001", "status": "VERIFIED",
        "statement": "imports resolved at runtime",
    }])
    (ws / "facts" / "C-001.md").write_text(
        "---\nid: F001\ntype: fact\ntitle: t\nstatus: INFERRED\n"
        "created: 2026-12-14\nlast_reviewed: 2026-12-14\nclaim_id: C-001\n"
        "claim: imports resolved at runtime\nboundary_type: observation\n"
        "source: static-decompile\nconfidence: medium\n"
        "verify_status: partial\nreproduce: python runs/verify.py\n"
        "expected: pending\nverified: pending\nprovenance:\n"
        "  - {role: decompiled_c, path: evidence/x.c}\n---\n\n"
        "## Status\nINFERRED\n\n" + _VALID_SIGNOFF, encoding="utf-8")
    seed_difficulty(ws, "easy")
    seed_verifier_dispatch(ws, "C-001")
    return ws


def test_nonblind_proven_promotion_appends_provenance(tmp_path):
    """K24: claim_migrator's direct register rewrite appends the canonical
    claims-provenance/1 row for the applied transition."""
    ws = _promotable_ws(tmp_path)
    ok, msg = kunglao_record.claim_migrator(ws, "C-001", "PROVEN",
                                            "orchestrator")
    assert ok, msg
    rows = _prov(ws)
    hit = [r for r in rows
           if r.get("claim") == "C-001" and r.get("to") == "PROVEN"]
    assert hit, rows
    row = hit[-1]
    assert row["schema"] == "claims-provenance/1"
    assert row["outcome"] == "applied"
    assert row["event"] == "settle_proven"
    assert row["from"] == "VERIFIED"
    assert row["actor"] == "orchestrator"
