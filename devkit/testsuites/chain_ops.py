# -*- coding: utf-8 -*-
"""devkit/testsuites/chain_ops.py — the DST typed-chain op helper.

One production-face call: the decide face's chain-plan production
(``decide_face.chain_plan_doc`` -> ``rlvr.chain_compiler.ChainCompiler``)
compiled into typed ``action_space`` steps (per-step method combos + the
single-track dispatch envelope) and minted through ``rollout_chain.open``
with the typed dispatch action + typed plan steps. Split out of
dst_harness (the 800-line disposition).
"""
from __future__ import annotations

from pathlib import Path


def compile_chain(ws: Path | str, *, claim: str, family: str,
                  dispatch_id: str, agent: str, ts: str,
                  decision_id: str | None = None) -> dict:
    """Compile one decision's typed chain plan and mint the chain row.
    Returns ``{appended, chain_id, reason, actions}`` — ``actions`` is the
    typed step sequence from the compiled chain-plan/1 doc."""
    import decide_face
    from rlvr import rollout_chain
    plan = {
        "decision_id": decision_id or f"dst-{claim}",
        "claim": claim, "family": family, "signature": "",
        "decision_context": {
            "schema": "decision-context/1", "posterior": {},
            "negative_knowledge": {}, "dependencies": {},
            "evidence": {}, "budget": {"fraction": 1.0}},
    }
    values = {"chain_probability": 0.5, "evidence_factor": 1.0,
              "budget_factor": 1.0, "posterior_mean": 0.5,
              "deps_factor": 1.0}
    doc = decide_face.chain_plan_doc(
        ws, plan, "runs/.chain-decisions/pending-dst.json", values)
    actions = [str(row.get("action") or "") for row in doc["actions"]]
    res = rollout_chain.open(
        ws, claim=claim, method_family=family, action=actions[0],
        params={}, dispatch_id=dispatch_id, agent=agent, plan=actions, ts=ts)
    return {"appended": bool(res.get("appended")),
            "chain_id": str(res.get("chain_id") or ""),
            "reason": res.get("reason"), "actions": actions}
