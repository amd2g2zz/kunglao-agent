# -*- coding: utf-8 -*-
"""tests/test_rc6_env_update_gate.py — the environment-update gate and
the verdict-delivered emit.

The gate rules ONE settlement increment before it flips the claim's
posterior. Its hard checks are: the claim exists in the register, and the
incoming verdict is decisive (a non-decisive word is not an event). Fact
citation is EVIDENCE STRENGTH, not a gate — the amendment leg's own
design reads verified-but-uncited facts as trace, so the reason carries
whether the increment was evidence-backed or UNBACKED for the audit
trail. A crashed gate refuses the increment loud and never raises into
the settlement pass; the delivered event fires only for amendments that
actually landed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import event_loop as el  # noqa: E402


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "facts").mkdir(parents=True)
    return ws


def _register(ws: Path, claim: str, status: str) -> None:
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{"id": claim, "status": status}]}),
        encoding="utf-8")


def _citing_fact(ws: Path, claim: str, fid: str = "F001") -> None:
    (ws / "facts" / f"{fid}.md").write_text(
        f"---\nid: {fid}\nclaim_id: {claim}\nstatus: verified\n---\n"
        f"the fact body\n", encoding="utf-8")


class TestEnvironmentUpdateGate:
    def test_admits_a_change_with_a_citing_fact(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, "C-1", "OPEN")
        _citing_fact(ws, "C-1")
        ruling = el.environment_update_gate(ws, "C-1", "VERIFIED")
        assert ruling["admit"] is True
        assert "evidence-backed" in ruling["reason"]

    def test_admits_without_a_citing_fact_but_marks_unbacked(self, tmp_path):
        """Citation is evidence strength, not a gate — a bare increment
        still admits, and the reason records it as UNBACKED for audit."""
        ws = _ws(tmp_path)
        _register(ws, "C-1", "OPEN")
        ruling = el.environment_update_gate(ws, "C-1", "VERIFIED")
        assert ruling["admit"] is True
        assert "UNBACKED" in ruling["reason"]

    def test_refuses_an_absent_claim(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, "C-1", "OPEN")
        _citing_fact(ws, "C-2")
        ruling = el.environment_update_gate(ws, "C-2", "VERIFIED")
        assert ruling["admit"] is False
        assert "absent" in ruling["reason"]

    def test_refuses_a_non_decisive_verdict(self, tmp_path):
        ws = _ws(tmp_path)
        _register(ws, "C-1", "OPEN")
        _citing_fact(ws, "C-1")
        ruling = el.environment_update_gate(ws, "C-1", "MAYBE")
        assert ruling["admit"] is False
        assert "not decisive" in ruling["reason"]

    def test_an_unreadable_fact_degrades_to_unbacked_without_raising(
            self, tmp_path, monkeypatch):
        """A per-fact read crash is one loud warn + the increment still
        admits (UNBACKED); the gate never raises into the pass."""
        ws = _ws(tmp_path)
        _register(ws, "C-1", "OPEN")
        _citing_fact(ws, "C-1")
        import lint_facts

        def _boom(*_a, **_k):
            raise OSError("fact scan exploded")

        monkeypatch.setattr(lint_facts, "_load_fact", _boom)
        ruling = el.environment_update_gate(ws, "C-1", "VERIFIED")
        assert ruling["admit"] is True
        assert "UNBACKED" in ruling["reason"]


class TestVerdictDeliveredEmit:
    def test_the_kind_is_registered(self):
        from event_loop import VERDICT_DELIVERED_KIND
        assert VERDICT_DELIVERED_KIND == "verdict.delivered"
