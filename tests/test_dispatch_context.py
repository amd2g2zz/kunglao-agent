#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_dispatch_context.py — issue #527 派单 context 块机械化.

Covers:
- build_dispatch_context() shapes a structured context block from claim + workspace
- context block carries: claim_id, tier, tools, priority context, evidence slice,
  validated_capability, fact_count, plan_ref, sibling-claim hints
- context injection happens at the worker_budget pre_check lifecycle point
- context shape validation against dispatch_context schema (mandatory keys +
  value constraints)
- context integrates with dispatch_linkage (same lifecycle event but context
  is an ADDITIONAL artifact, not a replacement)

Issue #527: 派单 context 块机械化 — the worker channel MUST receive a
structured context block on every passing dispatch. Pre-#527 the worker got
the raw dispatch prompt alone; structural context (evidence snapshot,
priority state, validated capability) had to be re-derived by the worker.
Now: the orchestrator builds the block at the pre_check point (alongside
dispatch_linkage, #461) and the worker consumes the block directly.

RED phase: these tests fail against baseline (no dispatch_context module).
GREEN phase: implement scripts/dispatch_context.py + integration in
worker_budget.pre_check.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"

# ---- loader: dispatch_context is a fresh module — load it explicitly ----

def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_dc = _load("_dispatch_context_for_test",
            SCRIPTS_DIR / "dispatch_context.py")


# ---------- fixture helpers ----------

@pytest.fixture
def tmp_ws(tmp_path: Path) -> Path:
    """Build a minimal workspace with claim_register + facts dir + plan."""
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "runs").mkdir()
    claims_yaml = (
        "claims:\n"
        "- id: C-001\n"
        "  status: OPEN\n"
        "  boundary_type: positive_observation\n"
        "  evidence_tier_attempted: 1\n"
        "  promotion_attempts: 0\n"
        "  statement: verify PE file is signed\n"
        "- id: C-002\n"
        "  status: OPEN\n"
        "  boundary_type: positive_observation\n"
        "  evidence_tier_attempted: 0\n"
        "  promotion_attempts: 0\n"
        "  obstacle_for: C-001\n"
        "  statement: enumerate imports\n"
        "  depends_on: []\n"
    )
    (ws / "claim-register.yaml").write_text(claims_yaml, encoding="utf-8")
    facts = ws / "facts"
    facts.mkdir()
    (facts / "F001.md").write_text("# fact 1\n", encoding="utf-8")
    (facts / "F002.md").write_text("# fact 2\n", encoding="utf-8")
    (facts / "F003.md").write_text("# fact 3\n", encoding="utf-8")
    (ws / "facts").joinpath("_INDEX.md").write_text(
        "# _INDEX\n\n- F001: signed PE\n- F002: imports\n- F003: strings\n",
        encoding="utf-8")
    (ws / "task_spec.yaml").write_text(
        "constraints:\n  vm_detonation: allowed\n",
        encoding="utf-8")
    plan = (
        "goal: verify the PE signature\n"
        "preflight: tools available\n"
        "steps:\n"
        "  - read peheader\n"
        "  - check signature\n"
        "fallback: try certutil\n"
    )
    (ws / "runs" / "plan-C001.md").write_text(plan, encoding="utf-8")
    return ws


# ---------- A: context block shape ----------

class TestContextBlockShape:
    def test_returns_dict_with_required_keys(self, tmp_ws: Path) -> None:
        """The context block MUST carry the #527 contract: claim_id, tier,
        tools, dispatch_ts, workspace_ref, priority_context, fact_snapshot,
        validated_capability, plan_ref, sibling_claims. Missing keys = the
        worker has to re-derive them — the regression we are closing."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws,
            claim_id="C-001",
            tier=1,
            tools=["pe_analyze"],
            agent_name="kunglao-worker",
        )
        assert isinstance(ctx, dict)
        required = {
            "claim_id", "tier", "tools", "agent", "dispatch_ts",
            "workspace_ref", "priority_context", "fact_snapshot",
            "validated_capability", "plan_ref", "sibling_claims",
            # rc7 s0a: the observability trio — additive, never mandatory
            # for validate_context_shape (pre-change readers stay byte-
            # compatible); presence here pins the envelope assembly.
            "fact_digest", "trajectory_index", "prior_notes",
        }
        missing = required - set(ctx.keys())
        assert not missing, f"context missing required keys: {missing}"

    def test_claim_id_round_trip(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        assert ctx["claim_id"] == "C-001"

    def test_tier_round_trip(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=2, tools=["x"],
            agent_name="kunglao-worker")
        assert ctx["tier"] == 2

    def test_tools_round_trip(self, tmp_ws: Path) -> None:
        tools = ["pe_analyze", "strings-classify", "grep"]
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=tools,
            agent_name="kunglao-worker")
        assert ctx["tools"] == tools

    def test_agent_round_trip(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="ghidra-light")
        assert ctx["agent"] == "ghidra-light"

    def test_dispatch_ts_is_iso_utc(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        # ISO-8601 with Z suffix (UTC)
        ts = ctx["dispatch_ts"]
        assert isinstance(ts, str)
        assert ts.endswith("Z")
        # roundtrip parse
        from datetime import datetime
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        assert parsed is not None

    def test_workspace_ref_is_string(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        assert isinstance(ctx["workspace_ref"], str)
        assert "ws" in ctx["workspace_ref"]  # path string


# ---------- B: fact_snapshot pulls from facts/ ----------

class TestFactSnapshot:
    def test_fact_snapshot_counts_facts(self, tmp_ws: Path) -> None:
        """The #527 contract: worker sees HOW MANY facts are present at
        dispatch time. facts-snapshot marker (worker_budget) is the liveness
        cue; the context block is the structured form."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        snap = ctx["fact_snapshot"]
        assert isinstance(snap, dict)
        assert snap["count"] == 3  # F001, F002, F003
        assert "files" in snap
        assert sorted(snap["files"]) == ["F001.md", "F002.md", "F003.md"]

    def test_fact_snapshot_handles_empty(self, tmp_ws: Path) -> None:
        empty = tmp_ws / "facts"
        for f in empty.glob("F0*.md"):
            f.unlink()
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        assert ctx["fact_snapshot"]["count"] == 0
        assert ctx["fact_snapshot"]["files"] == []

    def test_fact_snapshot_handles_missing_facts_dir(self, tmp_ws: Path) -> None:
        import shutil
        shutil.rmtree(tmp_ws / "facts")
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        # FAIL_OPEN: missing facts dir -> empty snapshot, NOT crash
        assert ctx["fact_snapshot"]["count"] == 0


# ---------- C: priority_context ----------

class TestPriorityContext:
    def test_priority_context_carries_top_claim(self, tmp_ws: Path) -> None:
        """priority_context tells the worker which claim is the ranked #1
        (for context — they were not dispatched, but it's the audit anchor)."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        pc = ctx["priority_context"]
        assert isinstance(pc, dict)
        # keys: dispatched, top_rank, ratio (FAIL_OPEN -> no scorer -> None)
        assert "dispatched" in pc
        assert pc["dispatched"] == "C-001"

    def test_priority_context_handles_no_scorer(self, tmp_ws: Path) -> None:
        """If the priority scorer is unavailable, the context must still
        build — priority_context ratio is None, never raises."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        pc = ctx["priority_context"]
        # ratio is None OR a numeric — both legal
        assert pc.get("ratio") is None or isinstance(pc["ratio"], (int, float))


# ---------- D: validated_capability ----------

class TestValidatedCapability:
    def test_returns_empty_when_no_evidence(self, tmp_ws: Path) -> None:
        """No validated capability -> empty dict (FAIL_OPEN — worker still
        runs, the absence of capability is itself a signal)."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        assert isinstance(ctx["validated_capability"], dict)


# ---------- E: plan_ref ----------

class TestPlanRef:
    def test_plan_ref_points_to_runs_plan(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        assert ctx["plan_ref"] == "runs/plan-C001.md"

    def test_plan_ref_none_when_missing(self, tmp_ws: Path) -> None:
        (tmp_ws / "runs" / "plan-C001.md").unlink()
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        # None means "no plan" — the worker knows to ask for one
        assert ctx["plan_ref"] is None


# ---------- F: sibling_claims ----------

class TestSiblingClaims:
    def test_sibling_includes_obstacle_for(self, tmp_ws: Path) -> None:
        """C-002 has obstacle_for=C-001 — the context block for C-001 must
        list C-002 as a sibling (the parent obstacle is in flight)."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        sibs = ctx["sibling_claims"]
        assert isinstance(sibs, list)
        ids = [s.get("id") for s in sibs]
        # C-002 obstacle_for=C-001 means C-002 IS a sibling of C-001
        assert "C-002" in ids


# ---------- G: schema validation ----------

class TestShapeValidation:
    def test_valid_block_passes(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        # validate_context returns None on success, raises on failure
        assert _dc.validate_context_shape(ctx) is None

    def test_missing_claim_id_fails(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        ctx.pop("claim_id")
        with pytest.raises(Exception):
            _dc.validate_context_shape(ctx)

    def test_bad_tier_fails(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        ctx["tier"] = 9  # not in {1,2,3}
        with pytest.raises(Exception):
            _dc.validate_context_shape(ctx)

    def test_bad_claim_id_format_fails(self, tmp_ws: Path) -> None:
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        ctx["claim_id"] = "claim-1"  # not C-NN
        with pytest.raises(Exception):
            _dc.validate_context_shape(ctx)


# ---------- G2: rc7 s0a observability trio ----------
# (plan rc7-self-learning-closure: Task 0.1 / 0.2 / 0.5)

def _write_fact(ws: Path, name: str, fm: str, body: str,
                mtime: float | None = None) -> None:
    p = ws / "facts" / name
    p.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
    if mtime is not None:
        import os
        os.utime(p, (mtime, mtime))


class TestFactDigest:
    """Task 0.1: _fact_digest — bounded, mtime-ranked fact summaries."""

    def test_empty_ws_empty_digest(self, tmp_ws: Path) -> None:
        for f in (tmp_ws / "facts").glob("F0*.md"):
            f.unlink()
        assert _dc._fact_digest(tmp_ws) == {"count": 0, "digest": []}

    def test_three_facts_frontmatter_ranked_by_mtime(
            self, tmp_ws: Path) -> None:
        for f in (tmp_ws / "facts").glob("F0*.md"):
            f.unlink()
        _write_fact(tmp_ws, "F001.md",
                    "id: F001\nclaim_id: C-001\nverified: true\n"
                    "statement: the key lives at offset 0x40\n"
                    "reproduce: peheader --dump-cert",
                    "# F001\n\nbody\n", mtime=1000.0)
        _write_fact(tmp_ws, "F002.md",
                    "id: F002\nclaim_ids: [C-001, q1]\n"
                    "reproduce: strings -a x | head",
                    "# F002\n\nsecond body line is the summary fallback\n",
                    mtime=2000.0)
        _write_fact(tmp_ws, "F003.md", "not yaml at all: [",
                    "# F003\n\nbroken frontmatter -> skipped\n", mtime=3000.0)
        block = _dc._fact_digest(tmp_ws)
        assert block["count"] == 3
        # F003's frontmatter is unparsable — the fact is skipped (bad yaml
        # must not crash the envelope build; facts may be hand-written)
        assert [d["file"] for d in block["digest"]] == ["F002.md", "F001.md"]
        newest = block["digest"][0]
        assert newest["claim"] == "C-001"
        assert newest["verified"] is None
        assert "second body line" in newest["summary"]
        assert newest["reproduce"] == "strings -a x | head"
        older = block["digest"][1]
        assert older["verified"] is True
        assert older["summary"] == "the key lives at offset 0x40"

    def test_summary_truncated_at_200(self, tmp_ws: Path) -> None:
        for f in (tmp_ws / "facts").glob("F0*.md"):
            f.unlink()
        _write_fact(tmp_ws, "F001.md", "id: F001\n",
                    "# F001\n\n" + ("x" * 400) + "\n")
        block = _dc._fact_digest(tmp_ws)
        assert len(block["digest"][0]["summary"]) <= 200

    def test_top_k_caps_digest_rows(self, tmp_ws: Path) -> None:
        for f in (tmp_ws / "facts").glob("F0*.md"):
            f.unlink()
        for i in range(15):
            _write_fact(tmp_ws, f"F1{i:02d}.md", f"id: F1{i:02d}\n",
                        f"# F1{i:02d}\n\nfact {i}\n", mtime=1000.0 + i)
        block = _dc._fact_digest(tmp_ws, top_k=12)
        assert block["count"] == 15
        assert len(block["digest"]) == 12
        # newest first
        assert block["digest"][0]["file"] == "F114.md"


class TestTrajectoryIndex:
    """Task 0.2: _trajectory_index — the full-engagement chain ledger view."""

    def _relay(self, ws: Path, rid: str, claim: str, ts: str,
               family: str = "static-analysis") -> None:
        import json
        (ws / "runs" / "rollouts").mkdir(parents=True, exist_ok=True)
        (ws / "runs" / "rollouts" / f"{rid}.json").write_text(json.dumps({
            "schema": "rollout-relay/1", "rollout_id": rid, "ts": ts,
            "claim": claim, "family": family, "decision_id": None,
            "handoffs": [], "settled": False, "settled_ts": None,
        }), encoding="utf-8")

    def _a1(self, ws: Path, claim: str, did: str, r: float,
            completion: float, milestone: float, ts: str) -> None:
        import json
        exp = ws / "runs" / "experience.jsonl"
        exp.parent.mkdir(parents=True, exist_ok=True)
        with exp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "schema": "q-cell-obs/1", "ts": ts, "claim": claim,
                "dispatch_id": did, "source": "a1",
                "reward_block": {"completion": completion,
                                 "milestone_progress": milestone,
                                 "cost_term": 1.0, "r": r},
            }) + "\n")

    def _disp(self, ws: Path, claim: str, disposition: str) -> None:
        import json
        tel = ws / "runs" / "telemetry.jsonl"
        tel.parent.mkdir(parents=True, exist_ok=True)
        with tel.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "schema": "disposition/1", "episode_id": f"ep-{claim}",
                "claim": claim, "disposition": disposition, "gate": "hard",
                "ts": "2026-12-24T00:00:00Z",
            }) + "\n")

    def test_empty_ws_empty_rows(self, tmp_ws: Path) -> None:
        assert _dc._trajectory_index(tmp_ws) == {"rows": [], "total": 0,
                                                 "truncated": False}

    def test_three_chains_full_engagement(self, tmp_ws: Path) -> None:
        ws = tmp_ws
        for f in (ws / "facts").glob("F0*.md"):
            f.unlink()
        # chain 1: settled FAILED, zero progress (r negative)
        self._relay(ws, "rl-1", "C-001", "2026-12-24T00:00:00Z")
        self._a1(ws, "C-001", "d-1", r=-0.4, completion=0.0, milestone=0.0,
                 ts="2026-12-24T00:01:00Z")
        self._disp(ws, "C-001", "FAILED")
        # chain 2: milestone 0.3, one verified fact (r positive), open
        self._relay(ws, "rl-2", "C-002", "2026-12-24T00:02:00Z")
        self._a1(ws, "C-002", "d-2", r=0.6, completion=0.0, milestone=0.3,
                 ts="2026-12-24T00:03:00Z")
        fact = ws / "facts" / "F101.md"
        fact.write_text(
            "---\nid: F101\nclaim_id: C-002\nverified: true\n---\n"
            "# F101\n\nbody\n", encoding="utf-8")
        # chain 3: open — no reward row, no disposition for C-003
        self._relay(ws, "rl-3", "C-003", "2026-12-24T00:04:00Z")
        block = _dc._trajectory_index(ws)
        assert block["total"] == 3
        assert block["truncated"] is False
        rows = {r["chain_id"]: r for r in block["rows"]}
        # full engagement: no claim filter — all chains observable
        assert set(rows) == {"rl-1", "rl-2", "rl-3"}
        failed = rows["rl-1"]
        assert failed["disposition"] == "FAILED"
        assert failed["completion"] == 0.0
        assert failed["milestone_progress"] == 0.0
        assert failed["r_sign"] == "-"
        assert failed["facts"] == 0
        assert failed["redteam"] == "none"
        progressed = rows["rl-2"]
        assert progressed["disposition"] == "open"
        assert progressed["milestone_progress"] == 0.3
        assert progressed["r_sign"] == "+"
        assert progressed["facts"] == 1
        assert progressed["verified"] == 1
        assert progressed["files"]["facts_dir"] == "facts"
        assert progressed["files"]["report"] == "runs/rollouts/rl-2.json"
        open_row = rows["rl-3"]
        assert open_row["disposition"] == "open"
        assert open_row["completion"] is None
        assert open_row["r_sign"] is None
        # newest ts first
        assert block["rows"][0]["chain_id"] == "rl-3"

    def test_rows_truncated_at_max_rows(self, tmp_ws: Path) -> None:
        ws = tmp_ws
        for i in range(4):
            self._relay(ws, f"rl-{i}", "C-001",
                        f"2026-12-24T00:0{i}:00Z")
        block = _dc._trajectory_index(ws, max_rows=2)
        assert block["total"] == 4
        assert block["truncated"] is True
        assert len(block["rows"]) == 2
        assert block["rows"][0]["chain_id"] == "rl-3"

    def test_redteam_diff_classified(self, tmp_ws: Path) -> None:
        ws = tmp_ws
        (ws / "runs" / "verify-redteam-C-001.md").write_text(
            "# Red-team verification: C-001\n\nRED-TEAM VERDICT: REFUTED\n",
            encoding="utf-8")
        self._relay(ws, "rl-1", "C-001", "2026-12-24T00:00:00Z")
        block = _dc._trajectory_index(ws)
        assert block["rows"][0]["redteam"] == "diff"

    def test_row_is_single_line_compact_fields(self, tmp_ws: Path) -> None:
        ws = tmp_ws
        self._relay(ws, "rl-1", "C-001", "2026-12-24T00:00:00Z")
        block = _dc._trajectory_index(ws)
        row = block["rows"][0]
        # the grounding axiom: rows carry only ledger fields + file paths —
        # zero system narrative
        allowed = {"chain_id", "claim", "family", "disposition", "completion",
                   "milestone_progress", "cost_term", "r_sign", "facts",
                   "verified", "redteam", "files"}
        assert set(row) <= allowed
        assert set(row["files"]) <= {"report", "facts_dir", "redteam",
                                     "settlement"}


class TestPriorNotes:
    """Task 0.5: _prior_notes — supersedes-aware, claim-family scoped."""

    def _note(self, ws: Path, stem: str, fm: str, body: str,
              mtime: float | None = None) -> None:
        (ws / "notes").mkdir(parents=True, exist_ok=True)
        p = ws / "notes" / f"{stem}.md"
        p.write_text(f"---\n{fm}\n---\n\n{body}\n", encoding="utf-8")
        if mtime is not None:
            import os
            os.utime(p, (mtime, mtime))

    def test_empty_ws_no_notes(self, tmp_ws: Path) -> None:
        assert _dc._prior_notes(tmp_ws, "C-001") == {"notes": []}

    def test_superseded_note_dropped(self, tmp_ws: Path) -> None:
        self._note(tmp_ws, "N-001",
                   "id: N-001\nclaim_id: C-001\nstatus: note\n"
                   "verify_status: pending", "# N-001\n\nold conclusion\n",
                   mtime=1000.0)
        self._note(tmp_ws, "N-002",
                   "id: N-002\nclaim_id: C-001\nclaim: C-001\n"
                   "verify_status: pending\nsupersedes: N-001",
                   "# N-002\n\nnew conclusion\n", mtime=2000.0)
        block = _dc._prior_notes(tmp_ws, "C-001")
        stems = [n["file"] for n in block["notes"]]
        assert "N-001" not in stems  # superseded -> dropped
        assert "N-002" in stems

    def test_family_scope_parent_and_child_claims(
            self, tmp_ws: Path) -> None:
        self._note(tmp_ws, "N-100",
                   "id: N-100\nclaim_id: C-002\nstatus: note\n",
                   "# N-100\n\nchild insight\n")
        self._note(tmp_ws, "N-200",
                   "id: N-200\nclaim_id: C-003\nstatus: proven\n",
                   "# N-200\n\nunrelated claim -> excluded\n")
        block = _dc._prior_notes(tmp_ws, "C-001")
        stems = [n["file"] for n in block["notes"]]
        assert "N-100" in stems  # C-002 obstacle_for C-001 -> family
        assert "N-200" not in stems

    def test_k_caps_rows(self, tmp_ws: Path) -> None:
        for i in range(6):
            self._note(tmp_ws, f"N-1{i:02d}",
                       f"id: N-1{i:02d}\nclaim_id: C-001\nstatus: note\n",
                       f"# N-1{i:02d}\n\nnote {i}\n", mtime=1000.0 + i)
        block = _dc._prior_notes(tmp_ws, "C-001", k=4)
        assert len(block["notes"]) == 4

    def test_note_row_shape(self, tmp_ws: Path) -> None:
        self._note(tmp_ws, "N-001",
                   "id: N-001\nclaim_id: C-001\nstatus: note\n"
                   "verify_status: pending",
                   "# N-001\n\nthe first body line is the excerpt\n")
        block = _dc._prior_notes(tmp_ws, "C-001")
        row = block["notes"][0]
        assert row == {"file": "N-001", "claim": "C-001", "status": "note",
                       "excerpt": "the first body line is the excerpt"}


class TestContextManifest:
    """Task 0.5: the context manifest inventory carries the new kinds."""

    def test_manifest_inventory_carries_new_kinds(self, tmp_ws: Path) -> None:
        (tmp_ws / "notes").mkdir()
        (tmp_ws / "notes" / "N-001.md").write_text(
            "---\nid: N-001\nclaim_id: C-001\nstatus: note\n---\n"
            "# N-001\n\ninsight\n", encoding="utf-8")
        import json
        (tmp_ws / "runs" / "rollouts").mkdir(parents=True, exist_ok=True)
        (tmp_ws / "runs" / "rollouts" / "rl-1.json").write_text(json.dumps({
            "schema": "rollout-relay/1", "rollout_id": "rl-1",
            "ts": "2026-12-24T00:00:00Z", "claim": "C-001",
            "family": "static", "decision_id": None,
            "handoffs": [], "settled": False, "settled_ts": None,
        }), encoding="utf-8")
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        manifest = _dc._context_manifest(ctx)
        kinds = {item["kind"] for item in manifest["items"]}
        assert {"fact_digest", "trajectory", "note"} <= kinds


# ---------- H: dispatch_inject — serializes for prompt ----------

class TestDispatchInject:
    def test_inject_emits_structured_block(self, tmp_ws: Path) -> None:
        """dispatch_inject returns a string suitable for prompt injection —
        the worker can grep it from the prompt."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["pe_analyze"],
            agent_name="kunglao-worker")
        injected = _dc.dispatch_inject(ctx)
        assert isinstance(injected, str)
        # MUST contain a marker the worker greps for
        assert "KUNGLAO_DISPATCH_CONTEXT" in injected
        # MUST contain the JSON payload (the context itself)
        assert "C-001" in injected
        assert "pe_analyze" in injected


# ---------- I: lifecycle integration (dispatch_linkage, #461) ----------

class TestLifecycleIntegration:
    def test_apply_dispatch_context_persists_to_runs(self, tmp_ws: Path) -> None:
        """#527: the dispatch context artifact is written next to
        .hook_state.json — runs/dispatch-context-C<NN>.json — so the
        worker's status file can reference it (state-loss redundancy).

        Integration with #461 dispatch_linkage: the linkage call does NOT
        itself write the context block; the dedicated writer does, but BOTH
        are invoked from the worker_budget pre_check lifecycle point."""
        ctx = _dc.build_dispatch_context(
            ws=tmp_ws, claim_id="C-001", tier=1, tools=["x"],
            agent_name="kunglao-worker")
        path = _dc.apply_dispatch_context(tmp_ws, ctx)
        assert path.exists()
        loaded = json.loads(path.read_text(encoding="utf-8"))
        assert loaded["claim_id"] == "C-001"
        # file naming convention
        assert path.name == "dispatch-context-C001.json"

    def test_apply_dispatch_context_is_fail_open(self, tmp_ws: Path) -> None:
        """A bad ctx (missing required keys) must NOT raise in
        apply_dispatch_context — that's a validator concern, the writer is
        fail-open (pre-#527 dispatch gate stays usable on context failure)."""
        bad_ctx = {"claim_id": "C-001"}  # missing everything else
        # Should NOT raise — validate_context_shape is the strict face;
        # apply_dispatch_context is the lenient writer.
        path = _dc.apply_dispatch_context(tmp_ws, bad_ctx)
        # Either written verbatim or normalized — never raises.
        assert path is not None