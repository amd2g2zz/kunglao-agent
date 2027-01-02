# -*- coding: utf-8 -*-
"""tests/test_reward_contract_1007.py — the reward-unit contract.

Issue 1007: ``round_credit`` is a PROVENANCE SUM (credit units), not a
[0,1] reward. The observed ledger row ``reward: 2.01`` is exactly
``2 x 1.0`` credited artifacts + ONE trace total for the single demotion
class present — the formula in ``references/contracts/reward-rules.yaml``,
not a rail violation.

This suite pins the contract:
  (a) task / q-cell settlement rewards live on the [0,1] bounded rail and
      are clamped there;
  (b) a round-credit row with two cited artifacts + one demotion class
      reproduces 2.01 from the formula (the value itself is NOT clamped);
  (c) a [0,1]-only consumer (the prior feed) excludes the round-credit
      row explicitly and reports the exclusion.

All fixtures are SYNTHETIC (privacy rule). The external workspace row
that motivated the issue (beike-verification, ``reward: 2.01``, credited
F004/F005 + demoted F006/F007) is replayed here by shape, never read
from the external path.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import scalar_settlement as ss  # noqa: E402
from rlvr import q_cells  # noqa: E402

RULES_PATH = ROOT / "references" / "contracts" / "reward-rules.yaml"
README_PATH = ROOT / "scripts" / "rlvr" / "README.md"
TS = "2026-11-05T00:00:00Z"

DISPATCHES = [{"dispatch_id": "C-005", "round": 4}]


def _sig(type_: str, source: str, value, ts: str = TS) -> dict:
    return {"type": type_, "source": source, "value": value, "ts": ts}


def _artifact(aid: str, creator: str = "C-005", *, status: str = "PROVEN",
              cited: bool = False) -> dict:
    return {"id": aid, "creator": creator, "status": status,
            "verify_status": "passes", "cited_by_deliverable": cited, "verified_deliverable_use": cited,
            "answers_question": False, "oracle_backed_refutation": False}


def _task_row(reward: float, anchor: str = "C-001") -> dict:
    return {"rollout_id": f"task/{anchor}", "kind": "task",
            "anchor": anchor, "ts": TS, "signals": [],
            "reward": reward,
            "settlement": {"reward": reward, "band": "SETTLED_GREEN",
                           "rule_id": "task/oracle-green",
                           "evidence_refs": []}}


class TestBoundedRewardConsumer:
    def test_clamp_helpers_keep_task_scalars_in_0_1(self):
        assert ss.clamp_credit(2.01) == 1.0
        assert ss.clamp_credit(-0.5) == 0.0
        assert ss.clamp_credit(0.4) == 0.4
        assert ss.rail_of(2.01) == "GOLD"

    def test_q_cell_append_boundary_clamps_to_0_1(self, tmp_path):
        ws = tmp_path / "ws"
        ws.mkdir()
        out = q_cells.append_observation(
            ws, "sig-hash", "chain-js", 2.01, source="settlement")
        assert out["appended"] is True
        assert out["row"]["credit"] == 1.0

    def test_readme_documents_the_two_units(self):
        text = README_PATH.read_text(encoding="utf-8")
        assert "Reward units" in text
        low = text.lower()
        assert "credit_units" in low
        assert "provenance" in low
        for token in ("2.01", "[0,1]", "round_credit"):
            assert token in text
