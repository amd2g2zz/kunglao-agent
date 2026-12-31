# -*- coding: utf-8 -*-
"""tests/test_case_prior_779.py — the decision-side consumption faces of
the case-prior bridge file.

The case-source fold into the sampler's proposal chain retired with the
strategy-store segment; what survives is the reconciliation view and
its dispatch-row recording:

  - ``rlvr.policy.method_decision`` over a ``Policy.sample`` receipt
    names the sampled family with the honest unknown face on a declared
    dispatch;
  - the dispatch observation row carries the view's ``sampled_family``
    and ``prior_source`` through THE substrate append.

All fixtures are SYNTHETIC (privacy rule).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

FAM_A = "kdf-chain-reconstruction"   # registered


def _ws(tmp_path, name="ws"):
    ws = tmp_path / name
    (ws / "runs").mkdir(parents=True)
    return ws


def _join_row(ws, sig: str) -> None:
    """One settled dispatch observation row at the anchor — the draw's
    substrate is live before the view is projected."""
    from rlvr import q_cells

    q_cells.append_observation(
        ws, sig, FAM_A, None, source="dispatch", claim="C-1",
        agent="w-test",
        arm_key_col=q_cells.arm_key(FAM_A, "facts_snapshot", "none", 0))


def _view(ws):
    from rlvr.policy import Policy, method_decision

    receipt = Policy(ws, seed=7).sample(
        _sig(ws), candidates=[FAM_A], decision_id="dec-779")
    return method_decision(receipt, FAM_A)


def _sig(ws):
    from rlvr import state as rlvr_state

    return rlvr_state.signature_hash(rlvr_state.snapshot(ws))


def test_reconcile_view_names_the_sampled_family(tmp_path):
    """The reconciliation view over the policy draw names the sampled
    family with the honest unknown face on a declared dispatch — the
    view is non-empty where the draw works, and a declared dispatch
    never stamps a fabricated propensity."""
    ws = _ws(tmp_path)
    _join_row(ws, _sig(ws))
    view = _view(ws)
    assert view["sampled_family"] == FAM_A
    assert view["propensity"] is None
    assert view["probability_source"] == "unknown"
    assert view["conditional_sampler_weight"] > 0.0
    assert view["sampled_conditional_weight"] > 0.0


def test_dispatch_row_records_nonempty_sampled_family(tmp_path):
    """The acceptance metric: dispatch observation rows carry a
    non-empty ``sampled_family`` once the draw works — written through
    THE substrate append with the reconciliation view."""
    from rlvr import q_cells

    ws = _ws(tmp_path)
    _join_row(ws, _sig(ws))
    view = _view(ws)
    assert view["sampled_family"], view

    # the dispatch ALLOW tail records the reconciliation view (the
    # sampled exit is durable on the dispatch row)
    q_cells.record_dispatch_observation(
        ws, "synthesize the envelope",
        envelope_meta={"method_family": FAM_A}, sampler_view=view,
        claim="C-1", agent="w-test")
    rows = q_cells.JSONLQStore(ws).observations()
    assert rows and rows[-1]["sampled_family"] == FAM_A
    # the recorded source is the reconciliation view's OWN label — the
    # ride is the pin, not the chain position
    assert rows[-1]["prior_source"] == view.get("prior_source")
