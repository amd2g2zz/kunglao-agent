# -*- coding: utf-8 -*-
"""tests/_closure_bench_seams_base.py — shared helpers for the rc6
closure-bench seam assertions (A15-A25).

Every seam runs in a fresh workspace cloned from the bench's bootstrap
snapshot so the main A1-A14 state is never mutated; the helpers here are
the scripted-worker seam the assertion mixins share (sanctioned writes,
real PreToolUse/PostToolUse/SubagentStop hook faces, the sealed verdict
writer, and the pending-decision prompt/envelope builders).
"""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from _closure_bench_core import _newest_pending


class SeamAssertionBase:
    # -- shared seam helpers ----------------------------------------
    def _seam_clone(self, name: str):
        """Fresh workspace cloned from the post-bootstrap snapshot with a
        live event-loop listener in this process."""
        import event_loop  # noqa: PLC0415
        clone = self._from_snapshot(self.root / name)
        try:
            event_loop.register_listener(
                clone.ws, session=f"seam-{name}-{int(time.time())}")
        except Exception:  # noqa: BLE001 — the snapshot listener is live
            pass
        return clone

    def _seam_clone_main_ws(self, name: str) -> Path:
        target = self.root / name
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(self.ws, target)
        return target

    def _seam_decide(self, b, seed: int | None = None):
        import decide_face  # noqa: PLC0415
        rc = decide_face.decide_once(b.ws, seed=b.seed if seed is None
                                     else seed)
        pend = _newest_pending(b.ws)
        return (rc, str(pend.get("claim") or ""),
                str(pend.get("family") or ""), pend)

    def _seam_admit(self, b, payload: dict) -> dict:
        return b._admit(payload)

    def _seam_post(self, b, payload: dict, accepted: dict, *,
                   tool_name: str | None = None,
                   agent_id: str | None = None) -> int:
        import worker_budget_sinks  # noqa: PLC0415
        response = {"content": [{"type": "text", "text": "worker done"}]}
        if agent_id:
            response["agentId"] = agent_id
        post = {**payload, "tool_input": accepted,
                "hook_event_name": "PostToolUse", "tool_response": response}
        if tool_name:
            post["tool_name"] = tool_name
        return worker_budget_sinks.post_check(post, b._paths())

    def _seam_admit_post(self, b, payload: dict, *,
                         tool_name: str | None = None,
                         agent_id: str | None = None):
        admit = self._seam_admit(b, payload)
        if admit.get("wb_rc") != 0 or admit.get("dg_rc") != 0:
            return admit, None, None
        accepted = admit.get("updated_input") or payload["tool_input"]
        rc_post = self._seam_post(b, payload, accepted, tool_name=tool_name,
                                  agent_id=agent_id)
        return admit, accepted, rc_post

    def _seam_wait_window(self, b, claim: str) -> None:
        """Ensure the worker artifact mtime falls strictly after the
        launch ts (second precision) so the step window sees it."""
        from datetime import datetime, timezone  # noqa: PLC0415
        stash = b.ws / "runs" / f"dispatch-launch-{claim}.json"
        try:
            doc = json.loads(stash.read_text(encoding="utf-8"))
            since = datetime.strptime(
                str(doc.get("ts") or ""), "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc).timestamp()
        except (OSError, ValueError):
            return
        wait = since + 1.05 - time.time()
        if 0.0 < wait <= 2.0:
            time.sleep(wait)

    def _seam_write_fact(self, b, claim: str, *, status: str = "PROVEN",
                         verify_status: str = "passes",
                         reproduce: str | None = "python checker.py",
                         slug: str = "keygen"):
        number = claim.split("-")[1]
        fid = f"F{number}-{slug}"
        boundary = "confirmed" if status == "PROVEN" else "pure_negative"
        lines = [
            "---", f"id: {fid}", "type: fact",
            f"title: {slug} round artifact for {claim}",
            "created: 2026-12-11", "last_reviewed: 2026-12-11",
            f"boundary_type: {boundary}", "promotion_gate:",
            "provenance:", "- role: public_doc", "  path: checker.py",
            f"  content_sha256: {'0' * 64}", "  credibility: B2",
            "claim: keygen transform",
        ]
        if reproduce:
            lines.append(f"reproduce: {reproduce}")
        lines += [
            "expected: exit 0", "verified: verified",
            f"verify_status: {verify_status}", f"claim_id: {claim}",
            "source: static-decompile", "confidence: high",
            f"status: {status}", f"creator: {claim}", "---", "",
            f"{slug} round body", "",
        ]
        path = b.ws / "facts" / f"{fid}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines), encoding="utf-8")
        return fid, path

    def _seam_write_artifact(self, b, claim: str, *, wait: bool = True,
                             name: str | None = None) -> str:
        if wait:
            self._seam_wait_window(b, claim)
        rel = f"runs/{name or f'verify-{claim}.py'}"
        path = b.ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("print(1)\n", encoding="utf-8")
        return rel

    def _seam_record_steps(self, b, claim: str) -> None:
        from rlvr import step_ledger  # noqa: PLC0415
        for i in range(2):
            step_ledger.record_step(b.ws, step_ledger.build_step_row(
                session_id="kunglao-worker", tool="Bash",
                tool_input={"command": f"seam-{claim}-{i}"},
                tool_response={"stdout": "ok"}, duration_ms=120000,
                ts="2026-12-11T00:00:00Z"))

    def _seam_stop(self, b, claim: str, *, agent_id: str = "",
                   session_id: str = "kunglao-worker",
                   round_no: int = 1) -> int:
        import round_closure  # noqa: PLC0415
        payload = {
            "cwd": str(b.ws), "session_id": session_id,
            "transcript_path": str(
                b.ws / "runs" / f"transcript-{claim}-{round_no}.jsonl"),
        }
        if agent_id:
            payload["agent_id"] = agent_id
            payload["agent_type"] = "kunglao-worker"
        return round_closure.main_with_payload(payload)

    def _seam_verifier_payload(self, b, claim: str, *,
                               agent: str = "kunglao-redteam",
                               family: str = "red-team-verification",
                               tool_id: str = "toolu_seam_verify") -> dict:
        meta = {
            "version": 2, "claim": claim, "tier": 1, "tools": ["Read"],
            "agent": agent, "method_family": family,
            "action_type": "verify", "context_recipe": "facts_snapshot",
            "verification_mode": "static", "control": "continue",
            "branch_budget": {"wall_s": 600, "retries": 9},
            "read_targets": [{"path": "checker.py", "lines": [1, 3]}],
            "read_fallback": "symbol-first",
        }
        prompt = (
            "facts-snapshot: 1 facts at 2026-12-11T00:00:00Z\n"
            "agent-reasoning: maker-checker pass (closure-bench seam)\n"
            + json.dumps({"kunglao_dispatch": meta}) + "\n")
        return {
            "cwd": str(b.ws), "hook_event_name": "PreToolUse",
            "tool_use_id": tool_id,
            "tool_input": {"name": agent,
                           "description": "Verify the fact",
                           "prompt": prompt},
        }

    def _seam_plan_payload(self, b, pend: dict, round_no: int) -> dict:
        """Build the dispatch prompt from the pending decision's chain-plan
        action envelope (the sampled route + skill arm), with the
        tool_use_id the bench's scripted executor correlates on."""
        import yaml  # noqa: PLC0415
        env: dict = {}
        plan_file = str(pend.get("chain_plan_file") or "")
        if plan_file and (b.ws / plan_file).is_file():
            plan = yaml.safe_load((b.ws / plan_file).read_text(
                encoding="utf-8")) or {}
            actions = plan.get("actions") or [{}]
            env = dict((actions[0] or {}).get("envelope") or {})
        claim = str(pend.get("claim") or "")
        family = str(pend.get("family") or "")
        agent = str(env.get("agent") or "kunglao-worker")
        meta = {
            "version": 2, "claim": claim, "tier": 1,
            "tools": ["Read", "Bash", "Write"], "agent": agent,
            "method_family": family,
            "action_type": str(env.get("action_type") or "dispatch"),
            "context_recipe": str(env.get("context_recipe")
                                  or "facts_snapshot"),
            "verification_mode": str(env.get("verification_mode")
                                     or "none"),
            "control": str(env.get("control") or "continue"),
            "branch_budget": {"wall_s": 600, "retries": 9},
            "read_targets": [{"path": "checker.py", "lines": [1, 3]}],
            "read_fallback": "symbol-first",
        }
        for key in ("context_recipe_propensity",
                    "verification_propensity", "recipe_id",
                    "recipe_propensity", "skill_arm"):
            if env.get(key) is not None:
                meta[key] = env[key]
        prompt = (
            f"facts-snapshot: 1 facts at 2026-12-11T00:00:00Z\n"
            "agent-reasoning: the DTS selection law drew this claim at "
            "the task-open anchor (closure-bench)\n"
            + json.dumps({"kunglao_dispatch": meta}) + "\n")
        return {
            "cwd": str(b.ws), "hook_event_name": "PreToolUse",
            "tool_use_id": f"toolu_closure_{round_no:02d}",
            "tool_input": {"name": agent,
                           "description": "Run the keygen generator check",
                           "prompt": prompt},
        }

    def _seam_seal_verdict(self, ws: Path, claim: str, *,
                           credit: float = 0.5,
                           step_id: str | None = None,
                           settler: str = "closure-bench-settler") -> dict:
        """The gate's sanctioned verdict writer: record the environment's
        settler launch for the identity gate, then seal the ruling doc
        over the parked informed input's pinned artifact."""
        from rlvr import settlement_gate as gate  # noqa: PLC0415
        step = str(step_id or claim)
        inp = gate.load_input(ws, step) or {}
        arts = inp.get("artifacts") or []
        if not arts:
            raise ValueError("parked input carries no artifacts")
        gate.record_settler_launch(ws, claim, settler, step_id=step)
        doc = {
            "schema": "settlement-verdict/1",
            "identity": f"settler:{settler}",
            "claim": claim,
            "step_id": step,
            "question": "",
            "actions": [{"action_id": step, "credit": credit,
                         "evidence": [str(arts[0]["path"])]}],
            "trajectory_credit": credit,
        }
        return gate.write_sealed_verdict(ws, step, doc)

    def _seam_claim_status(self, ws: Path, claim: str) -> str:
        import yaml  # noqa: PLC0415
        try:
            doc = yaml.safe_load(
                (Path(ws) / "claim-register.yaml").read_text(
                    encoding="utf-8")) or {}
        except (OSError, ValueError):
            return ""
        for row in doc.get("claims") or []:
            if isinstance(row, dict) and str(row.get("id") or "") == claim:
                return str(row.get("status") or "")
        return ""
