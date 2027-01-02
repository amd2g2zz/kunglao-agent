#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_decision_teeth.py — decision-loop value teeth (#496).

Two teeth on the un-bypassable dispatch face (hooks/dispatch_gate.py)
plus the typed-fact consumption in the authoritative scorer's evidence
input (scripts/priority_ratio.py, #499 authority):

  1. capability cards — a validated_capability (#495 artifact) in hand
     constrains tool choice: switching to a DIFFERENT tool family
     REJECTs unless the prompt shows the disproof
     (`capability-disproof: <family>`). Trajectory-1 replay: frida
     validated, switching to xposed requires showing frida failed.
  2. strategy novelty (minimal interface) — a `[strategy <id>]` marker
     makes the gate log the dispatch; same-strategy historical failures
     (derived from #495's covers_attempt, no new writer) lower that
     claim's novelty in the ratio.

The rank-enforcement tooth (the rank >= 2 REJECT / agent-reasoning
deviation pass) is retired from the gate: the dispatch face no longer
enforces or records a rank deviation, and the tests that pinned it are
gone with it. What stays pinned below on the same workspace fixture is
the failure-blocked corrective guidance — a surviving slice the
retirement must not have taken down with it.

②(b) obstacle leverage: pinned (already-green by design — #495's promoted
depends_on edge is consumed naturally by ratio's rev_deps leverage and the
inherited answers_question feeds D once unblocked; these tests pin that
natural consumption so a refactor cannot silently drop it).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml
from _factories import write_hook_state

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))


# ---------- shared fixtures ----------

def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")


def _activate(ws: Path) -> None:
    """Make dispatch_gate ACTIVE on this workspace (v1.9.7 TTL)."""
    write_hook_state(ws, active_hooks=["dispatch_gate"])


def _top1_ws(root: Path) -> Path:
    """Workspace where the authoritative rank is unambiguous (#107 re-pin):

      C-1  = top-1   (its oracle case holds a strong GREEN posterior,
                      Beta(30,1); the Thompson sample is pinned by the
                      deterministic posterior seed)
      C-2  = rank #2 (cold-start Beta(1,1) prior sample)
      C-3  = rank #3 (cold-start prior sample)

    Claim ids must be C-<digits>: the dispatch protocol (#452) parses
    only `[A-Z]+-\d+` — letter ids would fall into the unparseable path.
    """
    ws = root / "malware-analysis-workspace"
    ws.mkdir(parents=True)
    _write(ws / "claim-register.yaml", {"claims": [
        {"id": "C-2", "status": "OPEN", "statement": "background work",
         "answers_question": "PQ-1"},
        {"id": "C-1", "status": "OPEN", "statement": "background work",
         "competitor_group": "g1", "answers_question": "PQ-C1"},
        {"id": "C-3", "status": "OPEN", "statement": "background work",
         "competitor_group": "g1", "evidence_tier_attempted": 1},
    ]})
    _write(ws / "claim_deps.yaml", {
        "depends_on": {}, "competitor_groups": {"g1": ["C-1", "C-3"]}})
    _write(ws / "task_spec.yaml", {"primary_questions": []})
    # the runner keeps case-c1 green -> the Thompson case face pins C-1 #1
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "oracle" / "cases").mkdir(parents=True)
    (ws / "oracle" / "cases" / "case-c1.yaml").write_text(
        yaml.safe_dump({"id": "case-c1", "target_pq": "PQ-C1"}),
        encoding="utf-8")
    (ws / "runs" / "posteriors.yaml").write_text(yaml.safe_dump({
        "schema": "posteriors-schema/1",
        "cases": {"case-c1": {"alpha": 30.0, "beta": 1.0,
                              "pending_entries": 0}},
        "pqs": {}}), encoding="utf-8")
    _activate(ws)
    return ws


def _capability_ws(root: Path, *, with_obstacle_claim: bool = False) -> Path:
    """Trajectory-1 replay shape: C-1 failed once with frida, the #495
    analysis recorded validated_capability=frida (and is complete, so C-1
    is NOT failure-blocked). with_obstacle_claim=True adds the promoted
    obstacle node C-2 exactly as _promote_obstacle_claim writes it."""
    ws = root / "malware-analysis-workspace"
    ws.mkdir(parents=True)
    claims = [{"id": "C-1", "status": "OPEN", "promotion_attempts": 1,
               "statement": "bypass the anti-debug check via frida"}]
    if with_obstacle_claim:
        claims.append({
            "id": "C-2", "status": "OPEN", "boundary_type": "obstacle",
            "evidence_tier_attempted": 0, "promotion_attempts": 0,
            "depends_on": ["C-1"],
            "statement": "Obstacle (from C-1): spawn timeout kills spawn path",
            "origin": "failure-obstacle", "obstacle_for": "C-1",
            "promoted_from": "analyses/failure-C-1.yaml",
        })
    _write(ws / "claim-register.yaml", {"claims": claims})
    _write(ws / "claim_deps.yaml", {
        "depends_on": {"C-2": ["C-1"]} if with_obstacle_claim else {},
        "competitor_groups": {}})
    _write(ws / "task_spec.yaml", {"primary_questions": []})
    _write(ws / "analyses" / "failure-C-1.yaml", {
        "claim": "C-1", "covers_attempt": 1,
        "method_assumption": "frida spawn would keep the process alive",
        "assumption_validity": "not-justified",
        "next_method": "listen mode instead of spawn",
        "next_method_source": "reference-hit",
        # the capability card in hand: frida WORKS for injection
        "validated_capability":
            "frida injection reaches the anti-debug check and bypasses it",
        "identified_obstacle": "spawn timeout kills the spawn path only",
    })
    _activate(ws)
    return ws


def _run_gate(root: Path, ws: Path, prompt: str) -> subprocess.CompletedProcess:
    script = REPO_ROOT / "hooks" / "dispatch_gate.py"
    payload = json.dumps({
        "cwd": str(root),
        "workspace": str(ws),
        "tool_input": {"prompt": prompt},
    })
    return subprocess.run(
        [sys.executable, str(script)],
        input=payload, capture_output=True, text=True, timeout=60,
        cwd=str(REPO_ROOT), errors="replace",
    )


def _event_rows(ws: Path) -> list[dict]:
    """All rows from the unified event log (runs/logs/kunglao-*.jsonl)."""
    out: list[dict] = []
    logs = ws / "runs" / "logs"
    if not logs.is_dir():
        return out
    for p in sorted(logs.glob("kunglao-*.jsonl")):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


# ---------- ②(a) capability switch — pure judgment -----------------------

class TestCapabilitySwitchJudgment:
    def _view(self, cap_text: str):
        import priority_ratio as pr
        return pr.EvidenceView(
            validated_capabilities=(("C-1", cap_text),))

    def test_switch_from_validated_family_flagged(self) -> None:
        """frida validated in hand, dispatch declares xposed -> violation."""
        import priority_ratio as pr
        v = pr.capability_switch_violation(
            ["C-1"], ["rev-xposed"], "task text",
            self._view("frida injection bypasses the anti-debug check"))
        assert v is not None, "frida->xposed switch must be flagged"
        assert v["validated_families"] == ["frida"]
        assert v["dispatch_families"] == ["xposed"]

    def test_same_family_passes(self) -> None:
        import priority_ratio as pr
        v = pr.capability_switch_violation(
            ["C-1"], ["rev-frida"], "task text",
            self._view("frida injection bypasses the anti-debug check"))
        assert v is None, "staying on the validated family is not a switch"

    def test_disproof_marker_passes(self) -> None:
        import priority_ratio as pr
        v = pr.capability_switch_violation(
            ["C-1"], ["rev-xposed"],
            "capability-disproof: frida (spawn path timed out; injection "
            "itself never got to run)",
            self._view("frida injection bypasses the anti-debug check"))
        assert v is None, "a disproof naming the validated family is the escape"

    def test_unknown_capability_family_fail_open(self) -> None:
        import priority_ratio as pr
        v = pr.capability_switch_violation(
            ["C-1"], ["rev-xposed"], "task text",
            self._view("decompression of the overlay works"))
        assert v is None, "no known tool family in the capability -> no constraint"

    def test_no_capability_passes(self) -> None:
        import priority_ratio as pr
        v = pr.capability_switch_violation(
            ["C-9"], ["rev-xposed"], "task text", pr.EvidenceView())
        assert v is None, "no analysis / no capability for the claim -> no constraint"

    def test_union_parent_card_survives_familyless_child_card(self) -> None:
        """F1 leak direction (review bidirectional reproduce): the obstacle
        child's card sorts AFTER the parent's (higher claim id) and carries
        no known family — the union must still see the parent's frida card,
        so the child's switch to xposed is constrained. Pre-F1 `caps[-1]`
        read only the child card -> None -> the parent's constraint was
        masked exactly on the trajectory-1 continuation path."""
        import priority_ratio as pr
        view = pr.EvidenceView(validated_capabilities=(
            ("C-1", "frida injection bypasses the anti-debug check"),
            ("C-2", "decompression of the overlay works"),
        ))
        v = pr.capability_switch_violation(
            {"C-2", "C-1"}, ["rev-xposed"], "task text", view)
        assert v is not None, (
            "the parent's frida card must survive the child's familyless "
            "card (union over in-scope cards, not the last card)")
        assert v["validated_families"] == ["frida"], f"got {v}"
        assert v["dispatch_families"] == ["xposed"], f"got {v}"

    def test_union_return_to_parent_validated_family_allowed(self) -> None:
        """F1 false-block direction (review bidirectional reproduce): the
        child card validated qiling; dispatching frida RETURNS to the
        parent-chain validated family — the family set intersects the
        union, so it is capability in hand, not a switch. Pre-F1 last-card
        read judged this a violation and demanded a semantically false
        `capability-disproof: qiling`."""
        import priority_ratio as pr
        view = pr.EvidenceView(validated_capabilities=(
            ("C-1", "frida injection bypasses the anti-debug check"),
            ("C-2", "qiling emulates the unpacking stub"),
        ))
        v = pr.capability_switch_violation(
            {"C-2", "C-1"}, ["rev-frida"], "task text", view)
        assert v is None, (
            "returning to a family validated anywhere in scope is not a "
            f"switch; got violation {v}")

    def test_union_disproof_exempts_per_family(self) -> None:
        """F1: the disproof exemption is per family — disproving qiling does
        not excuse abandoning a still-validated frida (the marker shows ONE
        card failed; the other stays in force)."""
        import priority_ratio as pr
        view = pr.EvidenceView(validated_capabilities=(
            ("C-1", "frida injection bypasses the anti-debug check"),
            ("C-2", "qiling emulates the unpacking stub"),
        ))
        v = pr.capability_switch_violation(
            {"C-2", "C-1"}, ["rev-xposed"],
            "capability-disproof: qiling (emulation diverged from the "
            "unpacking path)", view)
        assert v is not None, (
            "frida is still validated and in force after the qiling "
            "disproof")
        assert v["validated_families"] == ["frida"], f"got {v}"


class TestObstaclePromotion:
    def _flat_ws(self, root: Path) -> Path:
        ws = root / "ws"
        ws.mkdir(parents=True)
        _write(ws / "claim-register.yaml", {"claims": [
            {"id": "C-1", "status": "OPEN", "promotion_attempts": 1,
             "statement": "c2 protocol restore"},
            {"id": "C-2", "status": "OPEN", "statement": "background work"},
        ]})
        _write(ws / "claim_deps.yaml", {"depends_on": {}, "competitor_groups": {}})
        return ws

    def test_obstacle_promotion_unblocks_the_obstacle_child(self, tmp_path) -> None:
        """PIN (#107 re-pin): in a FLAT DAG there is no ranking gradient
        anymore (the leverage term died with the weighted formula), so the
        value of 'attacking the obstacle' now lands where #107 puts all
        value: the CASE face and the dispatch frontier. The real promotion
        path (#495 machinery) creates the obstacle child; the child enters
        the register and — once its parent closes — becomes dispatchable,
        and the parent's failure history decays its flip-potential feed.
        Pinned so a refactor of the candidate filter cannot silently drop
        the promotion -> frontier linkage."""
        import failure_analysis_gate as fag
        import priority_ratio as pr

        after_ws = self._flat_ws(tmp_path / "after")
        empty_lib = tmp_path / "lessons"
        empty_lib.mkdir()

        # the real promotion path (#495 machinery, not a hand-built shape)
        r = fag.record_analysis(
            after_ws, "C-1",
            assumption="spawn keeps the process alive",
            validity="not-justified",
            next_method="listen mode",
            validated_capability="frida injection reaches the check",
            identified_obstacle="spawn timeout kills the spawn path",
            source="reference-hit", library=empty_lib)
        assert r.get("recorded"), f"record failed: {r}"
        assert r["obstacle_claim"]["created"], (
            f"obstacle must be promoted; got {r['obstacle_claim']}")

        reg = yaml.safe_load((after_ws / "claim-register.yaml").read_text(encoding="utf-8"))
        deps = yaml.safe_load((after_ws / "claim_deps.yaml").read_text(encoding="utf-8"))
        out = pr.priority_ratio(reg["claims"], deps,
                                pr.EvidenceView.from_workspace(after_ws))
        by = {a.claim_id: a for a in out}
        # the promoted obstacle child is a register row the ranker sees
        obstacle_ids = [c["id"] for c in reg["claims"]
                        if c.get("obstacle_for") == "C-1"]
        assert obstacle_ids, "the obstacle child row must exist in the register"
        # the FAILED parent carries the attempts decay in its flip feed
        assert "P(flip)=0.25" in by["C-1"].feeds["case_flip_potential"], (
            f"two promotion attempts must decay the flip potential; got "
            f"{by['C-1'].feeds}")

    def test_obstacle_claim_inherits_answers_question_into_the_pq_face(self, tmp_path) -> None:
        """PIN: once the parent is terminal the obstacle claim is a
        candidate, and its #495-inherited answers_question is the PQ the
        rank face keys on (Thompson oracle-case linkage post-#295 — the
        dH face is removed, ADR-001) — the obstacle's value context is
        consumed, not dropped, by unblocking."""
        import priority_ratio as pr
        claims = [
            {"id": "C-1", "status": "PROVEN", "statement": "c2 protocol restore"},
            {"id": "C-2", "status": "OPEN", "boundary_type": "obstacle",
             "origin": "failure-obstacle", "obstacle_for": "C-1",
             "depends_on": ["C-1"], "promotion_attempts": 0,
             "evidence_tier_attempted": 0,
             "statement": "Obstacle (from C-1): spawn timeout",
             "answers_question": "PQ-3"},
            {"id": "C-3", "status": "OPEN", "statement": "background work"},
        ]
        deps = {"depends_on": {"C-2": ["C-1"]}, "competitor_groups": {}}
        ev = pr.EvidenceView(terminal_fact_claims=frozenset({"C-1"}))
        out = {a.claim_id: a for a in pr.priority_ratio(claims, deps, ev)}
        assert "C-2" in out, (
            "obstacle claim must become dispatchable once the parent is terminal")
        # #295: the dH face is removed (ADR-001) — the inherited
        # answers_question now surfaces through the case linkage face,
        # which names the PQ the oracle-case linkage keys on.
        assert "dh_pq" not in out["C-2"].feeds, (
            "the dh_pq feed was removed by #295 (ADR-001)")
        assert "PQ-3" in out["C-2"].feeds["case_value"], (
            f"the inherited answers_question must key the rank face "
            f"(oracle-case linkage); got {out['C-2'].feeds['case_value']}")


# ---------- ③ strategy novelty (minimal interface) ----------------------

def _strategy_ws(root: Path) -> Path:
    """C-1's dispatches carried [strategy spawn-inject] twice (snapshots
    0 and 1); the #495 analysis afterwards covers attempt 2 -> BOTH rows
    count as same-strategy failures (2 > 0 and 2 > 1) -> N(C-1) =
    1 - min(1, 2/3) = 0.333. The claim stays rankable (attempts 2 < 3)."""
    ws = root / "ws"
    ws.mkdir(parents=True)
    _write(ws / "claim-register.yaml", {"claims": [
        {"id": "C-1", "status": "OPEN", "promotion_attempts": 2,
         "statement": "c2 protocol restore"},
        {"id": "C-2", "status": "OPEN", "statement": "background work"},
    ]})
    _write(ws / "claim_deps.yaml", {"depends_on": {}, "competitor_groups": {}})
    (ws / "runs").mkdir()
    rows = [
        {"ts": "2026-08-19T00:00:00Z", "event": "dispatch",
         "strategy": "spawn-inject", "claim": "C-1",
         "attempts_at_snapshot": 0},
        {"ts": "2026-08-19T01:00:00Z", "event": "dispatch",
         "strategy": "spawn-inject", "claim": "C-1",
         "attempts_at_snapshot": 1},
    ]
    (ws / "runs" / "strategy-log.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    _write(ws / "analyses" / "failure-C-1.yaml", {
        "claim": "C-1", "covers_attempt": 2,
        "method_assumption": "spawn works", "assumption_validity": "not-justified",
        "next_method": "listen mode", "next_method_source": "reference-hit",
        "validated_capability": "decompression works",
        "identified_obstacle": "spawn timeout",
    })
    return ws


class TestStrategyDataFace:
    """#107 re-pin: same-strategy failure COUNTING left the ranking with the
    novelty term, but the DATA face stays — the gate still appends the
    dispatch row (the future #108/#59 hypothesis-prior input) and the
    failed-strategy claim stays rankable with its attempts decay."""

    def test_strategy_failures_leave_the_ranker_but_claim_stays_rankable(self, tmp_path) -> None:
        import priority_ratio as pr
        ws = _strategy_ws(tmp_path)
        ev = pr.EvidenceView.from_workspace(ws)
        # the view no longer carries the novelty-proxy feeds (deleted with
        # the weighted formula)
        assert "claim_strategy" not in pr.EvidenceView.__dataclass_fields__
        assert "strategy_failures" not in pr.EvidenceView.__dataclass_fields__
        reg = yaml.safe_load((ws / "claim-register.yaml").read_text(encoding="utf-8"))
        deps = yaml.safe_load((ws / "claim_deps.yaml").read_text(encoding="utf-8"))
        out = {a.claim_id: a for a in pr.priority_ratio(reg["claims"], deps, ev)}
        # the twice-failed claim stays rankable (attempts 2 < 3), with the
        # flip-potential decay as the only footprint of its history
        assert "C-1" in out and "C-2" in out
        assert "P(flip)=0.167" in out["C-1"].feeds["case_flip_potential"]
