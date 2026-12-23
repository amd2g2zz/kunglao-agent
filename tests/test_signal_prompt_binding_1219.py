# -*- coding: utf-8 -*-
"""tests/test_signal_prompt_binding_1219.py — the signal -> prompt hop.

The two-round differential: round 1 gives family A negative signed step
credit; round 2's dispatch prompt for the SAME claim must differ — the
family draw flips away from A, the family playbook text changes, the
read targets gain the negative-knowledge record, and the prompt carries
an explicit "do not retry A" prohibition plus a plan change off the
stagnant macro reward. The empty-signal control (same workspace bytes
minus the signed credit rows) must produce the identical round-1 prompt
— the difference comes from the signal, not the fixture.

The decision ledger also carries the causal provenance row
("signal input -> selection -> prompt fields").
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (SCRIPTS, SCRIPTS.parent / "hooks"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import event_loop  # noqa: E402
from rlvr import family_playbook  # noqa: E402
from rlvr import priors  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import reward_signal as rs  # noqa: E402
from rlvr import signal_binding  # noqa: E402

FAM = "static-decompile"
FAM_B = "dynamic-trace"


def _playbooks(tmp_path: Path) -> Path:
    root = tmp_path / "playbooks"
    root.mkdir()
    for family, line in ((FAM, "use the radare2 disasm core first"),
                         (FAM_B, "trace the dynamic calls before patching")):
        doc = family_playbook.parse(
            f"# playbook: {family}\n"
            f"### matching state\n{line}\n"
            f"evidence: prior rollouts\n", family=family)
        family_playbook.save(doc, root / f"{family}.md")
    return root


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "facts").mkdir()
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": "C-001",
                                    "status": "IN_PROGRESS"}]}),
        encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "primary_questions:\n"
        "- id: pq1\n"
        "  question: derive the key transform\n"
        "  candidates: [static-decompile, dynamic-trace]\n",
        encoding="utf-8")
    priors.seed_intake_prior(ws, families=[FAM, FAM_B])
    return ws


def _dispatch(ws: Path, family: str = FAM) -> dict:
    out = qc.record_dispatch_observation(
        ws, "dispatch envelope",
        envelope_meta={"method_family": family, "action_type": "dispatch",
                       "context_recipe": "facts_snapshot",
                       "verification_mode": "static", "tier": 1,
                       "control": "continue"},
        claim="C-001")
    assert out["appended"], out
    return out


def _redteam_record(ws: Path) -> None:
    (ws / "runs" / "verify-redteam-C-001.md").write_text(
        "RED-TEAM VERDICT: REFUTED\n"
        "verifier-identity: kunglao-redteam\n", encoding="utf-8")


def _sample_family(ws: Path, seed: int) -> tuple[str, dict]:
    receipt = qc.sample_method_family(
        qc.task_open_signature(ws), {FAM: 1.0, FAM_B: 1.0},
        qc.default_store(ws), rng=random.Random(seed))
    return str(receipt["family"]), receipt


@pytest.fixture()
def differential(tmp_path, monkeypatch):
    """The round-1 signal workspace and its empty-signal control."""
    root = _playbooks(tmp_path)
    monkeypatch.setenv(family_playbook.ENV_PLAYBOOK_ROOT, str(root))
    signal_ws = _ws(tmp_path / "signal")
    control_ws = _ws(tmp_path / "control")
    for ws in (signal_ws, control_ws):
        _dispatch(ws, FAM)
        _redteam_record(ws)
    # round 1: family A earns negative signed step credit; the claim's
    # macro reward is non-positive (stagnant).
    for _ in range(3):
        assert qc.observe_signed_step_credit(
            signal_ws, "C-001", -0.9)["appended"]
    rs.settle_claim_reward(signal_ws, "C-001", status="IN_PROGRESS")
    return {"signal": signal_ws, "control": control_ws, "root": root}


def _flip_seed(signal_ws: Path, control_ws: Path) -> tuple[int, str, str]:
    """Deterministic seed where the control draws family A and the
    signal run draws family B — the signal alone flips the draw."""
    for seed in range(500):
        sig_family, _ = _sample_family(signal_ws, seed)
        ctl_family, _ = _sample_family(control_ws, seed)
        if ctl_family == FAM and sig_family == FAM_B:
            return seed, sig_family, ctl_family
    raise AssertionError("no seed flips the family draw under the signal")


def test_round_two_prompt_differs_from_round_one(differential):
    ws = differential["signal"]
    control = differential["control"]
    seed, sig_family, ctl_family = _flip_seed(ws, control)
    assert sig_family != FAM, "negative credit must move the family draw"
    assert ctl_family == FAM, "the empty-signal control keeps family A"
    _, sig_receipt = _sample_family(ws, seed)
    _, ctl_receipt = _sample_family(control, seed)
    signal_prompt = signal_binding.binding(
        ws, "C-001", sig_family, sampler=sig_receipt)
    control_prompt = signal_binding.binding(
        control, "C-001", ctl_family, sampler=ctl_receipt)
    # same claim, different family + playbook text
    assert signal_prompt["claim"] == control_prompt["claim"] == "C-001"
    assert signal_prompt["prompt_fields"]["family"] \
        != control_prompt["prompt_fields"]["family"]
    assert signal_prompt["prompt_fields"]["playbook"] \
        != control_prompt["prompt_fields"]["playbook"]
    assert "dynamic calls" in signal_prompt["prompt_fields"]["playbook"]
    # the dead path is an explicit prohibition
    assert signal_prompt["micro"]["dead_families"] == [FAM]
    prohibitions = signal_prompt["prompt_fields"]["negative_prohibitions"]
    assert any(FAM in p and "do not retry" in p for p in prohibitions), \
        prohibitions
    assert control_prompt["prompt_fields"]["negative_prohibitions"] == []
    # the read targets gain the negative-knowledge record
    sig_paths = {t["path"] for t in
                 signal_prompt["prompt_fields"]["read_targets"]}
    ctl_paths = {t["path"] for t in
                 control_prompt["prompt_fields"]["read_targets"]}
    neg = "runs/verify-redteam-C-001.md"
    assert neg in sig_paths and neg not in ctl_paths
    assert any(t.get("kind") == "negative_knowledge"
               for t in signal_prompt["prompt_fields"]["read_targets"])
    # the stagnant macro reward escalates the verification strategy too
    assert signal_prompt["prompt_fields"]["verification_mode"] \
        == "replay_probe"
    assert signal_prompt["prompt_fields"]["verification_reason"]
    assert control_prompt["prompt_fields"]["verification_mode"] == "static"
    # the trajectory channel is CLOSED (#1236): reward-derived plan
    # instructions never reach the worker's prompt fields — the reward
    # routes the verification MODE only; provenance keeps the audit
    assert "plan_change" not in signal_prompt["prompt_fields"]
    assert "plan_change" not in control_prompt["prompt_fields"]
    # the provenance links signal rows -> selection -> prompt fields
    prov = signal_prompt["provenance"]
    assert prov["signal_inputs"]["macro"]["r"] == pytest.approx(0.0)
    assert prov["signal_inputs"]["micro"]["dead_families"] == [FAM]
    assert prov["selection"]["family_weights"]
    assert "read_targets" in prov["prompt_fields_emitted"]


def test_empty_signal_control_is_byte_identical_across_rounds(differential):
    control = differential["control"]
    _, first_receipt = _sample_family(control, 11)
    first = signal_binding.binding(control, "C-001", first_receipt["family"],
                                   sampler=first_receipt)
    _, second_receipt = _sample_family(control, 11)
    second = signal_binding.binding(control, "C-001",
                                    second_receipt["family"],
                                    sampler=second_receipt)
    assert json.dumps(first, sort_keys=True) == \
        json.dumps(second, sort_keys=True), (
        "with no signal the next round's prompt is unchanged")
    assert first["prompt_fields"]["negative_prohibitions"] == []
    assert first["micro"]["dead_families"] == []


def test_cli_brief_carries_the_signal_binding_and_worker_cards(
        differential):
    """The REAL brief-building CLI (the only non-test dispatch-context
    caller) reads the pending decision and emits the signal binding plus
    the applicable strategy cards — the worker-brief hop is wired, not
    merely callable."""
    import dispatch_context as dc
    import state_signature
    from rlvr import compose

    ws = differential["signal"]
    state = event_loop.LoopState(ws)
    state.dispatchable = 1
    assert event_loop.decide_chain(
        ws, state, {"run_chain": lambda w, a, s: None}, seed=5) is True
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-001.json")
        .read_text(encoding="utf-8"))
    family = str(pending["family"])
    fp = state_signature.signature_hash(state_signature.snapshot(ws))
    card = compose.mint_card(
        kind="success_recipe", scope_fingerprint=fp,
        method_family=family,
        text="prefer this family for matching states; verify first",
        backing_refs=["task/card-1"], minted_tick=1,
        minted_settlements=2)
    compose.save_card(ws, card)
    assert dc.main([str(ws), "--claim", "C-001", "--write"]) == 0
    ctx = json.loads(
        (ws / "runs" / "dispatch-context-C001.json").read_text(
            encoding="utf-8"))
    binding = ctx["signal_binding"]
    assert binding["schema"] == signal_binding.SCHEMA
    assert binding["prompt_fields"]["family"] == family
    assert binding["provenance"]["selection"]["family_weights"], (
        "the CLI must carry the decision's own draw weights")
    cards = (ctx.get("worker_cards") or {}).get("cards") or []
    assert any(c.get("method_family") == family for c in cards), (
        "the applicable strategy card must reach the worker brief")


def test_decision_ledger_carries_the_causal_provenance_row(differential):
    ws = differential["signal"]
    state = event_loop.LoopState(ws)
    state.dispatchable = 1
    executors = {"run_chain": lambda w, a, s: None}
    assert event_loop.decide_chain(ws, state, executors, seed=5) is True
    pending = json.loads(
        (ws / "runs" / ".chain-decisions" / "pending-C-001.json")
        .read_text(encoding="utf-8"))
    binding = pending["prompt_binding"]
    assert binding["schema"] == signal_binding.SCHEMA
    assert binding["claim"] == pending["claim"] == "C-001"
    assert binding["prompt_fields"]["family"] == pending["family"]
    prov = binding["provenance"]
    assert prov["schema"] == signal_binding.PROVENANCE_SCHEMA
    assert prov["signal_inputs"]["micro"]["dead_families"] == [FAM]
    assert "prompt_fields_emitted" in prov
    # the klog carries the same causal row (auditable beside the
    # decision snapshot even when the full plan line is truncated)
    rows = []
    for path in sorted((ws / "runs" / "logs").glob("kunglao-*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            doc = json.loads(line)
            if doc.get("action") == "signal_binding":
                rows.append(doc)
    assert rows, "the signal_binding provenance row must be emitted"
    detail = json.loads(rows[-1]["detail"])
    assert detail["signal_inputs"]["micro"]["dead_families"] == [FAM]
    assert "read_targets" in detail["prompt_fields_emitted"]
