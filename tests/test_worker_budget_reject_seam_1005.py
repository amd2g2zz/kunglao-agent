# -*- coding: utf-8 -*-
"""The worker_budget reject seam feeds the decision machine (WP-R1 box 1).

The dispatch-gate hook lands its durable reject rows and the decision
machine already consumes them (the S8 face of the same card). This file
pins the remaining half of the acceptance box: a REJECT from the
worker_budget hook — the chokepoint that refused the audited beike
dispatches (heartbeat / drift / backtrack / plan) — produces the SAME
state transition, instead of a silent gate-telemetry row while the
decision re-emits the verifier verdict forever.

Faces pinned here:

  1. WRITER — a worker_budget rc=2 reject lands exactly ONE
     ``dispatch-reject/1`` row in the unified experience ledger
     (claim_ref + ``worker_budget.<gate>`` reason + identity ts), the
     pre-existing gate-telemetry face stays unchanged, an ALLOWED
     dispatch lands no reject row, a claim-less reject scopes to the
     audit marker the feedback face ignores, and a failed row write
     never changes the verdict (rc=2 still returned, fail-open).
  2. CONSUMER — the hook-produced row is decision-visible: one reject
     parks the loop with a backoff note naming claim + gate reason
     (never the verifier verdict whose dispatch just bounced); the
     same claim + reason at the pinned retry max goes terminal
     BLOCKED carrying the disposition word.
  3. WAKE — the reject also lands the scheduler wake event (kind
     ``gate-reject``), mirroring the dispatch-gate seam's durable-row
     first, wake-second order.

Row harness: the real hooks run as subprocesses against a real
workspace shape (no gate mocks); seeded rows go through the public
rlvr faces only.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _p in (str(ROOT), str(SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import convergence_check as cc  # noqa: E402
import rlvr.consolidated_ledger as consolidated_ledger  # noqa: E402
import rlvr.dispatch_reject as dispatch_reject  # noqa: E402
import scheduler_events  # noqa: E402
import worker_budget_sinks as sinks  # noqa: E402

TS = "2026-11-05T12:00:00Z"
STAMP = "dispatch-reject/1"
REASON = "worker_budget.snapshot"
ENVELOPE = ('{"kunglao_dispatch": {"version": 1, "claim": "C-1",'
            ' "tier": 1, "tools": [%s]}}\n')
ALLOW_PROMPT = ("facts-snapshot: 1 facts at 2026-11-30T00:00Z\n"
                + ENVELOPE % '"grep"'
                + "tool-catalog: grep\n")
REJECT_PROMPT = ENVELOPE % '"grep"'


# ---------- workspace + hook harness (the audited stuck shape) ----------

def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml_dump(data), encoding="utf-8")


def yaml_dump(data: dict) -> str:
    import yaml
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False)


def _stuck_ws(root: Path, *, status: str = "IN_PROGRESS",
              with_fact: bool = True) -> Path:
    """The audited stuck shape: one live in-flight claim, one PARTIAL
    fact row, zero workers — the surface whose decide() face repeats
    DISPATCH_VERIFIER forever while the gate keeps refusing it."""
    ws = root / "malware-analysis-workspace"
    ws.mkdir(parents=True, exist_ok=True)
    _write_yaml(ws / "claim-register.yaml", {"claims": [
        {"id": "C-1", "status": status, "statement": "background work",
         "promotion_attempts": 1},
    ]})
    _write_yaml(ws / "claim_deps.yaml",
                {"depends_on": {}, "competitor_groups": {}})
    _write_yaml(ws / "task_spec.yaml", {
        "primary_questions": [],
        "goal_verbatim": "retrieve the family config",
        "success_criterion": "family named with evidence",
        "verification_method": "static",
    })
    if with_fact:
        fdir = ws / "facts"
        fdir.mkdir(exist_ok=True)
        (fdir / "_INDEX.md").write_text(
            "F001 | PARTIAL | C-1 | a partial finding\n", encoding="utf-8")
        (fdir / "F001.md").write_text(
            "---\nid: F001\ntype: fact\nstatus: INFERRED\n"
            "created: 2026-11-01\nclaim_id: C-1\n---\n\nbody.\n",
            encoding="utf-8")
    (ws / "runs").mkdir(exist_ok=True)
    from _factories import write_hook_state
    write_hook_state(ws, active_hooks=["dispatch_gate", "worker_budget"])
    return ws


def _run_hook(root: Path, ws: Path, prompt: str,
              description: str = "dispatch C-1") -> subprocess.CompletedProcess:
    payload = json.dumps({
        "cwd": str(root),
        "workspace": str(ws),
        "tool_input": {"prompt": prompt, "description": description,
                       "name": "kunglao-worker"},
    })
    return subprocess.run(
        [sys.executable, str(ROOT / "hooks" / "worker_budget.py")],
        input=payload, capture_output=True, text=True, timeout=120,
        cwd=str(ROOT), errors="replace",
    )


def _experience_rows(ws: Path, stamp: str = STAMP) -> list[dict]:
    return consolidated_ledger.read(ws, "experience", schema_prefix=stamp)


def _seed_reject(ws: Path, *, claim: str = "C-1", reason: str = REASON,
                 base_ts: str = TS, n: int = 1) -> list[dict]:
    """Append n reject rows through the module face (the setup helper)."""
    rows = []
    for i in range(n):
        row = dispatch_reject.build_reject_row(
            claim=claim, reason=reason, detail="gate said no",
            trace_id=None, ts=base_ts)
        assert dispatch_reject.append_reject(ws, row)["appended"] is True
        rows.append(row)
    return rows


# ---------- 1. the writer at the worker_budget chokepoint ----------

class TestWorkerBudgetRejectWritesTheRow:
    def test_snapshot_reject_writes_exactly_one_row(self, tmp_path) -> None:
        """A hard rc=2 worker_budget reject on a live claim lands exactly
        ONE dispatch-reject row carrying claim_ref + the refusing gate's
        namespaced reason + the identity ts."""
        root = tmp_path
        ws = _stuck_ws(root)
        r = _run_hook(root, ws, REJECT_PROMPT)
        assert r.returncode == 2, f"the dispatch must hard-reject: {r.stderr!r}"
        rows = _experience_rows(ws)
        assert len(rows) == 1, f"exactly one row, got {rows}"
        row = rows[0]
        assert row["schema"] == STAMP
        assert row["claim_ref"] == "C-1"
        assert row["dispatch_id"] == "C-1"
        assert row["action_type"] == "dispatch"
        assert row["o"]["status"] == "rejected"
        assert row["o"]["class"] == REASON
        datetime.strptime(row["ts"], "%Y-%m-%dT%H:%M:%SZ")

    def test_row_shape_matches_the_seam_reference(self, tmp_path) -> None:
        """The worker_budget row's key set is byte-identical to the
        dispatch-gate seam's (ONE row vocabulary, not a second shape)."""
        root = tmp_path
        ws = _stuck_ws(root)
        assert _run_hook(root, ws, REJECT_PROMPT).returncode == 2
        rows = _experience_rows(ws)
        assert len(rows) == 1
        reference = dispatch_reject.build_reject_row(
            claim="C-1", reason="x", ts=TS)
        assert sorted(rows[0].keys()) == sorted(reference.keys())

    def test_gate_telemetry_row_still_lands(self, tmp_path) -> None:
        """The pre-existing durable face is unchanged: the reject still
        appends its gate-telemetry row (gate=worker_budget.<gate>,
        rc=2 hard_block) next to the new experience row."""
        root = tmp_path
        ws = _stuck_ws(root)
        assert _run_hook(root, ws, REJECT_PROMPT).returncode == 2
        telemetry = (ws / "runs" / "gate-telemetry.jsonl").read_text(
            encoding="utf-8").splitlines()
        assert any(
            json.loads(line)["gate"] == REASON
            and json.loads(line)["rc"] == 2
            for line in telemetry
        ), f"gate-telemetry row missing: {telemetry}"

    def test_allowed_dispatch_writes_no_row(self, tmp_path) -> None:
        """The seam fires on rc=2 only: a passing dispatch lands no
        dispatch-reject row."""
        root = tmp_path
        ws = _stuck_ws(root)
        r = _run_hook(root, ws, ALLOW_PROMPT)
        assert r.returncode == 0, (
            f"the allow shape must pass the battery: {r.stderr!r}")
        assert _experience_rows(ws) == []

    def test_claimless_reject_scopes_to_the_audit_marker(
            self, tmp_path) -> None:
        """A reject whose dispatch never parsed to a claim id lands its
        audit row under the explicit marker the feedback face scopes
        out — the row exists (never silent), the retry counter never
        sees it."""
        root = tmp_path
        ws = _stuck_ws(root)
        r = _run_hook(root, ws, "not a dispatch envelope at all\n",
                      description="")
        assert r.returncode == 2, f"must still hard-reject: {r.stderr!r}"
        rows = _experience_rows(ws)
        assert len(rows) == 1
        assert rows[0]["claim_ref"] == dispatch_reject.UNPARSED_CLAIM
        face = dispatch_reject.feedback_face(ws)
        assert face["by_claim"][dispatch_reject.UNPARSED_CLAIM][
            "count"] == 1, "the audit row lands and is visible"
        assert face["active"] == [] and face["exhausted"] == [], (
            "the marker is never a live claim — audit only")

    def test_fail_open_writer_keeps_the_reject(self, tmp_path,
                                               monkeypatch) -> None:
        """A failed row append must never change the verdict: the gate
        still returns 2 (loud degradation, the bookkeeping posture)."""
        ws = _stuck_ws(tmp_path)

        def _boom(*a, **k):
            raise RuntimeError("ledger disk gone")

        monkeypatch.setattr(dispatch_reject, "append_reject", _boom)
        rc = sinks._reject("probe_gate", "probe message",
                           {"workspace": str(ws)}, claim="C-1")
        assert rc == 2
        assert _experience_rows(ws) == []


# ---------- 2. the decision consumes the hook-produced rows ----------

class TestWorkerBudgetRejectReachesTheDecision:
    def test_hook_row_flips_the_decision_to_park(self, tmp_path) -> None:
        """One hook-produced reject on the live claim: the decision
        leaves the repeat-forever verdict and parks with a backoff note
        naming the claim and the refusing gate — never a re-emitted
        DISPATCH_VERIFIER whose dispatch just bounced."""
        root = tmp_path
        ws = _stuck_ws(root)
        assert cc.decide(ws, emit_snapshot=False)["decision"] == \
            "DISPATCH_VERIFIER", "baseline: the stuck shape repeats"
        assert _run_hook(root, ws, REJECT_PROMPT).returncode == 2
        d = cc.decide(ws, emit_snapshot=False)
        assert d["decision"] == "PARK", d["action"]
        assert "C-1" in d["action"] and "worker_budget.snapshot" in d["action"]
        assert d["dispatch_rejects"]["active"] == ["C-1"]
        assert d["exit_code"] == cc.EXIT_PARK

    def test_hook_row_escalates_at_the_retry_max(self, tmp_path) -> None:
        """The audited loop's terminal face: the hook row plus repeats
        of the same claim + reason to the pinned retry max go terminal
        BLOCKED carrying the disposition word — no fourth verifier
        re-emission."""
        root = tmp_path
        ws = _stuck_ws(root)
        assert _run_hook(root, ws, REJECT_PROMPT).returncode == 2
        _seed_reject(ws, n=dispatch_reject.REJECT_RETRY_MAX - 1,
                     base_ts="2026-11-05T12:00:01Z")
        d = cc.decide(ws, emit_snapshot=False)
        assert d["decision"] == "BLOCKED", d["action"]
        assert dispatch_reject.EXHAUSTED_DISPOSITION in d["action"]
        assert REASON in d["action"]
        assert d["exit_code"] == cc.EXIT_BLOCKED
        assert d["dispatch_rejects"]["exhausted"] == ["C-1"]

    def test_dot_reason_counts_normally(self, tmp_path) -> None:
        """The namespaced reason token (dots included) is a plain count
        key: same claim + same namespaced reason groups to the retry
        max like any other reason."""
        ws = _stuck_ws(tmp_path)
        _seed_reject(ws, n=dispatch_reject.REJECT_RETRY_MAX)
        face = dispatch_reject.feedback_face(ws)
        assert face["by_claim"]["C-1"]["count"] == \
            dispatch_reject.REJECT_RETRY_MAX
        assert face["by_claim"]["C-1"]["reason"] == REASON
        assert face["exhausted"] == ["C-1"]


# ---------- 3. the wake face ----------

class TestWakeFace:
    def test_scheduler_wake_event_lands(self, tmp_path) -> None:
        """The reject also lands the scheduler wake event (kind
        gate-reject, claim + reason faces), after the durable row —
        the loop can hear the refusal, not only read it."""
        root = tmp_path
        ws = _stuck_ws(root)
        assert _run_hook(root, ws, REJECT_PROMPT).returncode == 2
        assert len(_experience_rows(ws)) == 1, "durable row first"
        events = scheduler_events.read(ws)
        wakes = [e for e in events if e.get("kind") == "gate-reject"]
        assert len(wakes) == 1, f"exactly one wake row, got {wakes}"
        assert wakes[0]["claim"] == "C-1"
        assert wakes[0]["reason"] == REASON
