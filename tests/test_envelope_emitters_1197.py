# -*- coding: utf-8 -*-
"""tests/test_envelope_emitters_1197.py — the v2 action-tuple emitter
matrix + the end-to-end decide -> dispatch -> worker-start scenario.

The bench dispatch ledger showed lawful emitter faces still shipping
envelopes that failed ``envelope_v1_shape`` (the v2 action fields
missing). The gate's read posture is unchanged (v1 remains parseable for
replay); the EMITTER side is locked to the v2 tuple. Each path is pinned
here by its own emitter face, plus one end-to-end run through the real
admission battery.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT / "scripts", ROOT / "hooks", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import blind_gate  # noqa: E402
import event_loop  # noqa: E402
import worker_budget_sinks as sinks  # noqa: E402
from rlvr import chain_compiler  # noqa: E402
from e2e import checkpoints, model  # noqa: E402

V2_FIELDS = ("action_type", "context_recipe", "verification_mode", "control")


def _missing(envelope: dict) -> list[str]:
    """The four v2 action fields, read directly off the emitter's
    envelope (the parser's C-NN claim grammar does not apply to every
    emitter label, e.g. EXPANSION / distill-*)."""
    return [f for f in V2_FIELDS if not str(envelope.get(f) or "").strip()]


def _assert_v2(envelope: dict, path: str) -> None:
    assert envelope.get("version") == 2, f"{path}: not a v2 envelope"
    assert _missing(envelope) == [], (
        f"{path}: missing v2 action field(s) {_missing(envelope)}")


# ------------------------------------------------------- chain plan face
def test_chain_plan_dispatch_action_carries_the_v2_tuple(tmp_path):
    plan = {"decision_id": "dec-1", "claim": "C-001",
            "family": "static-decompile", "signature": "sig",
            "decision_context": {"schema": "decision-context/1",
                                 "posterior": {},
                                 "negative_knowledge": {},
                                 "dependencies": {},
                                 "evidence": {},
                                 "budget": {"fraction": 1.0}}}
    doc = chain_compiler.ChainCompiler(tmp_path).compile(plan, "pending.json")
    dispatch = [a for a in doc["actions"]
                if a["action"] == "orchestration.dispatch"][0]
    _assert_v2(dispatch["envelope"], "chain_compiler.ChainCompiler")
    assert dispatch["envelope"]["fact_digest"] == {"count": 0, "digest": []}


# -------------------------------------------------------------- e2e paths
def test_worker_dispatch_emitter_carries_the_v2_tuple():
    env = checkpoints._worker_envelope("C-001", "static-decompile")
    _assert_v2(env, "e2e.worker")
    assert env["agent"] == "kunglao-worker" and env["tier"] == 1


def test_verifier_dispatch_emitter_carries_the_v2_tuple():
    _assert_v2(checkpoints._verifier_envelope("C-001"), "e2e.verifier")


def test_redteam_dispatch_emitter_carries_the_v2_tuple():
    env = checkpoints._redteam_envelope("C-001")
    _assert_v2(env, "e2e.redteam")
    assert env["agent"] == "kunglao-redteam"


def test_distill_dispatch_emitter_carries_the_v2_tuple():
    _assert_v2(checkpoints._distill_envelope("d-1"), "e2e.distill")


def test_dispatch_request_serializes_the_v2_tuple():
    req = model.DispatchRequest(claim="C-004", workspace="/ws",
                                prompt_file="p.md", run_id="r1")
    _assert_v2(req.to_dict()["kunglao_dispatch"], "e2e.DispatchRequest")


# --------------------------------------------------------- remediation face
def test_blind_gate_remediation_teaches_the_v2_tuple(tmp_path):
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    ok, reason = blind_gate.check_verifier_dispatch_evidence(ws, "C-001")
    assert ok is False
    assert '"version": 2' in reason
    for field in V2_FIELDS:
        assert f'"{field}"' in reason, (
            f"remediation sample omits {field}: {reason}")


# ------------------------------------------------- end-to-end scenario
def test_decide_dispatch_worker_start_passes_the_battery(tmp_path, capsys):
    """decide -> chain plan -> the plan's v2 envelope as the prompt ->
    the REAL admission battery allows and registers the worker."""
    import _rl_e2e
    from rlvr import chain_env
    from rlvr import priors
    ws = _rl_e2e.build_workspace(tmp_path, seed=0, n_claims=2)
    assert priors.seed_intake_prior(
        ws, families=["static-decompile", "dynamic-trace"])
    # the outer policy samples the next action; the chain compiler turns
    # it into the chain-plan/1 doc whose dispatch envelope the battery admits
    action = event_loop.OuterPolicy(ws, seed=2).sample(
        chain_env.ChainEnvironment(ws).state())
    assert action["action"] == "run_chain", action
    plan = chain_compiler.ChainCompiler(ws).compile({
        "decision_id": action["decision_id"], "claim": action["claim"],
        "family": action["family"], "signature": "sig",
        "decision_context": {"schema": "decision-context/1",
                             "posterior": {}, "negative_knowledge": {},
                             "dependencies": {}, "evidence": {},
                             "budget": {"fraction": 1.0}}},
        "runs/.chain-decisions/pending-e2e.json")
    dispatch = [a for a in plan["actions"]
                if a["action"] == "orchestration.dispatch"][0]
    env = dict(dispatch["envelope"])
    env.update({
        "claim": plan["claim"], "tier": 1,
        "tools": ["grep", "python3"], "agent": "kunglao-worker",
        "method_family": plan["family"],
        "read_targets": "none (reasoning: 1197 e2e fixture - synthetic "
                        "sample, no repo coordinate)",
    })
    prompt = (json.dumps({"kunglao_dispatch": env})
              + "\nfacts-snapshot: 1 facts"
              + "\nagent-reasoning: the decide face's DTS draw selected "
                "this claim under the chain plan; the dispatch follows "
                "the produced plan.")
    paths = {
        "workspace": str(ws),
        "state": ws / "analysis_state.txt",
        "register": ws / "claim-register.yaml",
        "deps": ws / "claim_deps.yaml",
        "task_spec": ws / "task_spec.yaml",
    }
    rc2 = sinks.pre_check(
        {"tool_input": {"name": "kunglao-worker", "description": "",
                        "prompt": prompt}}, paths)
    err = capsys.readouterr().err
    assert rc2 == 0, err[-1200:]
    assert "gate_error:envelope_v1_shape" not in err, err[-1200:]
    state = (ws / "analysis_state.txt").read_text(encoding="utf-8") \
        if (ws / "analysis_state.txt").is_file() else ""
    assert plan["claim"] in state, (
        "the ALLOW tail must register the dispatched worker")
