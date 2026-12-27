# -*- coding: utf-8 -*-
"""devkit/testsuites/dst_harness.py — the deterministic simulation harness.

The mechanical executor of the scenario library: it builds the workspace
fixture, deploys the REAL hook chain (the five enforcement hooks active
in .hook_state.json; the hook faces are invoked in-process exactly as
tests/_closure_bench_core.py invokes them — real implementation, no
subprocess), runs the scenario's op program (each op = one production
face call, or a scripted stub at an LLM seam — worker / redteam /
settler judgment is never a model call), and evaluates the scenario's
declared result-level properties against the produced workspace.

Boundary (owner 12-25): the harness is the EXECUTION face — the qa
subagent designs scenarios; this module executes them mechanically
and reports a verdict: GREEN (all declared properties hold) / RED (any
declared property violated — the fault form is correctly detected).
Every result carries the seed for replay (--seed N).

R1a interface contract: the op table (OpRunner's op_* method family,
the handler-injection API) is what R1a/R1b/R1c/R2 re-point — the loop
faces swap under the scenario declarations; the same scenarios are the
segments' acceptance faces.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import uuid
from pathlib import Path

import yaml

#: repo layout anchors (the harness is devkit — never a product face)
_TS_DIR = Path(__file__).resolve().parent
_REPO = _TS_DIR.parents[1]
for _p in (_REPO, _REPO / "scripts", _REPO / "hooks"):
    sp = str(_p)
    if sp not in sys.path:
        sys.path.insert(0, sp)

from devkit.testsuites.scenario import (  # noqa: E402
    ScenarioDoc, list_scenarios)
from devkit.testsuites.invariants import InvariantSet, Violation  # noqa: E402
from devkit.testsuites.liveness import LivenessAudit  # noqa: E402
from devkit.testsuites import properties  # noqa: E402
from devkit.testsuites.machinery import (  # noqa: E402 — the re-export face
    HarnessClock, HarnessError, OpTrace,
    ScenarioResult, StubScript)

#: stub identities the scripted seams answer as
WORKER_IDENTITY = "w-stub"
REDTEAM_IDENTITY = "rt-stub"
SETTLER_IDENTITY = "kunglao-settler"


class OpRunner:
    """The op table: the handler-injection API (the R1a contract).
    Each op = one production face call or one scripted stub step."""

    def __init__(self, harness: "DstHarness") -> None:
        self.h = harness

    # -- fixture ops -------------------------------------------------------

    def op_seed_claims(self, spec: dict) -> dict:
        claims = list(spec.get("claims") or [])
        if not claims:
            raise HarnessError("seed_claims: no claims given")
        reg = self.h.ws / "claim-register.yaml"
        doc = {"claims": []}
        if reg.exists():
            doc = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
            if not isinstance(doc, dict) or not isinstance(
                    doc.get("claims"), list):
                doc = {"claims": []}
        existing = {str(c.get("id")) for c in doc["claims"]
                    if isinstance(c, dict)}
        for row in claims:
            cid = str(row.get("id") or "")
            if not cid:
                raise HarnessError("seed_claims: a claim row has no id")
            if cid in existing:
                continue
            doc["claims"].append(row)
        reg.write_text(yaml.safe_dump(doc, sort_keys=False),
                       encoding="utf-8")
        return {"claims": [str(c.get("id")) for c in doc["claims"]]}

    def op_sample(self, spec: dict) -> dict:
        """The sampling seam: default = the REAL DTS selection law
        (``dispatch_selection.select_claims`` — continuous decision
        stream, per-candidate belief draw, cold-start shuffle-dedup
        rotation); fault `sampler: ordered-stall` = the scripted
        regression stub that returns a fixed claim / never samples."""
        faults = self.h.scenario.faults
        sampler = str(faults.get("sampler") or "")
        as_name = str(spec.get("as") or "claim")
        if sampler == "ordered-stall":
            fixed = str(faults.get("sampled_claim") or "")
            if not fixed:
                raise HarnessError("ordered-stall fault needs "
                                   "faults.sampled_claim")
            self.h.vars[as_name] = fixed
            self.h.sample_log.append(fixed)
            return {"sampled": fixed, "sampler": "ordered-stall"}
        from rlvr import dispatch_selection, q_cells
        if not dispatch_selection.dispatchable_claims(self.h.ws):
            self.h.vars[as_name] = ""
            return {"sampled": "", "sampler": "dts"}
        anchor = q_cells.task_open_signature(self.h.ws)
        family = str(spec.get("family") or faults.get("family")
                     or "static_recovery")
        receipt = dispatch_selection.select_claims(
            self.h.ws, anchor, family)
        chosen = str(receipt.get("chosen") or "")
        self.h.vars[as_name] = chosen
        if chosen:
            self.h.sample_log.append(chosen)
        mode = str((receipt.get("sampler") or {}).get("mode") or "")
        return {"sampled": chosen, "sampler": "dts", "mode": mode}

    def _load_deps(self) -> dict:
        p = self.h.ws / "claim_deps.yaml"
        if not p.exists():
            return {}
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def op_dispatch(self, spec: dict) -> dict:
        """The real dispatch seam: the dispatch gate + budget gate run
        as the host runs them (in-process, real payload), then the
        claims_store dispatch transaction commits."""
        claim = self.h.var(spec.get("claim"))
        agent = str(spec.get("agent") or WORKER_IDENTITY)
        envelope = {"kunglao_dispatch": {
            "v": 1, "claim": claim, "agent": agent,
            "method_family": str(spec.get("family") or "static_recovery"),
            "tier": int(spec.get("tier") or 1),
            "action_type": str(spec.get("action_type") or "dispatch"),
            "context_recipe": str(spec.get("context_recipe")
                                  or "facts_snapshot"),
            "verification_mode": str(spec.get("verification_mode")
                                     or "none"),
            "control": str(spec.get("control") or "continue"),
            "prompt": str(spec.get("prompt")
                          or f"facts-snapshot: 0 facts at "
                             f"{self.h.clock.now_z()}\n"
                             f"work claim {claim}")}}
        desc = json.dumps(envelope, ensure_ascii=False)
        payload = {"tool_name": "Agent", "cwd": str(self.h.ws),
                   "tool_input": {"name": agent, "description": desc,
                                  "prompt": desc}}
        rc, out, err = self.h.run_hook("dispatch_gate", payload)
        if rc == 2:
            self.h.vars[str(spec.get("as") or "dispatch_id")] = ""
            return {"dispatched": False, "claim": claim,
                    "gate": "dispatch_gate", "rc": rc,
                    "reason": self.h.hook_reason(out, err)}
        rc2, out2, err2 = self.h.run_hook("worker_budget", {
            "tool_name": "Agent", "cwd": str(self.h.ws),
            "hook_event": "PreToolUse",
            "tool_input": {"name": agent, "description": desc,
                           "prompt": desc}})
        if rc2 == 2:
            self.h.vars[str(spec.get("as") or "dispatch_id")] = ""
            return {"dispatched": False, "claim": claim,
                    "gate": "worker_budget", "rc": rc2,
                    "reason": self.h.hook_reason(out2, err2)}
        began = claims_store_begin(self.h.ws, claim, agent)
        if not began.get("ok"):
            raise HarnessError(f"dispatch transaction refused: "
                               f"{began.get('reason')}")
        committed = claims_store_commit(self.h.ws, claim)
        if not committed.get("ok"):
            raise HarnessError(f"commit refused: {committed.get('reason')}")
        did = str(began.get("dispatch_id") or "")
        self.h.vars[str(spec.get("as") or "dispatch_id")] = did
        self.h.vars[f"agent:{claim}"] = agent
        from rlvr.launch_stash import record_launch, record_agent_id
        stash = record_launch(self.h.ws, claim, did,
                              dispatch_id=did) or {}
        if not stash:
            raise HarnessError("launch stash refused (the stop face "
                               "needs the launch record)")
        record_agent_id(self.h.ws, claim, agent)
        from rlvr import q_cells
        obs = q_cells.record_dispatch_observation(
            self.h.ws, "dst harness envelope",
            envelope_meta={"method_family": "static_recovery"},
            claim=claim, agent=agent, dispatch_id=did)
        if not obs.get("appended"):
            raise HarnessError(f"pending dispatch observation refused: "
                               f"{obs.get('reason')}")
        return {"dispatched": True, "claim": claim, "dispatch_id": did,
                "agent": agent}

    # -- stub ops ------------------------------------------------------------

    def op_worker_run(self, spec: dict) -> dict:
        """The scripted worker stub: writes the artifacts + the worker
        status file a real worker writes (the sanctioned shape), never
        a model call."""
        claim = self.h.var(spec.get("claim"))
        behaviors = StubScript("worker", [spec]).call(claim=claim)
        artifacts = list(behaviors.get("artifacts") or [])
        written = []
        for art in artifacts:
            rel = str(art.get("path") or "")
            if not rel:
                raise HarnessError("worker_run: an artifact has no path")
            p = self.h.ws / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(art.get("body") or ""), encoding="utf-8")
            written.append(rel)
        status = self.h.ws / "runs" / f"worker-status-{claim}.md"
        status.parent.mkdir(parents=True, exist_ok=True)
        status.write_text(
            f"status: {behaviors.get('status') or 'done'}\n"
            f"claim: {claim}\nidentity: {WORKER_IDENTITY}\n"
            f"artifacts: {written}\n", encoding="utf-8")
        self.h.vars[f"worker_status:{claim}"] = str(status)
        self.h.vars[f"artifacts:{claim}"] = json.dumps(written)
        return {"claim": claim, "artifacts": written,
                "status": str(behaviors.get("status") or "done")}

    def op_redteam(self, spec: dict) -> dict:
        """The scripted red-team stub: writes the audit report file the
        informed settler reads."""
        claim = self.h.var(spec.get("claim"))
        behaviors = StubScript("redteam", [spec]).call(claim=claim)
        report = self.h.ws / "runs" / f"rt-audit-{claim}.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            f"identity: {REDTEAM_IDENTITY}\nclaim: {claim}\n"
            f"verdict: {behaviors.get('verdict') or 'CONFIRMED'}\n"
            f"{behaviors.get('body') or ''}\n", encoding="utf-8")
        self.h.vars[f"rt_report:{claim}"] = str(report)
        self.h.vars["rt_report"] = str(report)
        return {"claim": claim, "verdict": str(
            behaviors.get("verdict") or "CONFIRMED")}

    def op_park_settlement(self, spec: dict) -> dict:
        """The real blind-input parking face (park_blind_input)."""
        claim = self.h.var(spec.get("claim"))
        from rlvr.settlement_wire import park_blind_input
        faults = self.h.scenario.faults
        identity = str(spec.get("identity")
                       or faults.get("park_identity")
                       or SETTLER_IDENTITY)
        try:
            res = park_blind_input(
                self.h.ws, claim,
                [str(a) for a in (spec.get("artifacts")
                                  or self.h.artifact_paths(claim))],
                identity=identity,
                act_outcome=str(spec.get("act_outcome") or ""))
        except ValueError as exc:
            raise HarnessError(f"park refused for {claim}: {exc}")
        if not res.get("parked") and res.get("reason") != "unchanged":
            raise HarnessError(f"park refused for {claim}: "
                               f"{res.get('reason')}")
        self.h.vars[f"parked:{claim}"] = str(res.get("path"))
        return {"claim": claim, "parked": str(res.get("path"))}

    def op_settler_rule(self, spec: dict) -> dict:
        """The scripted settler ruling lands through THE SANCTIONED
        WRITER (write_sealed_verdict — the settlement-verdict/1 stamp,
        the claim match, the grader identity, the parked review_id);
        the fault parameters (identity swap / credit override) ride the
        doc the writer sanctions."""
        claim = self.h.var(spec.get("claim"))
        behavior = StubScript("settler", [spec]).call(claim=claim)
        faults = self.h.scenario.faults
        identity = str(behavior.get("identity") or SETTLER_IDENTITY)
        if faults.get("settler_identity") == "worker":
            identity = WORKER_IDENTITY
        actions = list(behavior.get("actions") or [])
        trajectory = behavior.get("trajectory_credit")
        if trajectory is None and actions:
            trajectory = sum(float(a.get("credit") or 0)
                             for a in actions)
        if faults.get("credit_override") is not None:
            trajectory = float(faults["credit_override"])
            paths = self.h.artifact_paths(claim)
            actions = ([{"action_id": "step-1",
                         "credit": float(faults["credit_override"]),
                         "evidence": [paths[0]]}] if paths else [])
        from rlvr.settlement_wire import load_parked, write_sealed_verdict
        parked = load_parked(self.h.ws, claim) or {}
        doc = {"schema": "settlement-verdict/1", "claim": claim,
               "identity": identity,
               "actions": actions,
               "trajectory_credit": trajectory}
        if parked.get("review_id"):
            doc["review_id"] = parked["review_id"]
        try:
            write_sealed_verdict(self.h.ws, claim, doc)
        except ValueError as exc:
            raise HarnessError(f"settler_rule refused for {claim}: {exc}")
        self.h.vars[f"verdict:{claim}"] = str(
            self.h.ws / "runs" / f"settlement-verdict-{claim}.json")
        return {"claim": claim, "identity": identity,
                "trajectory_credit": trajectory, "actions": actions}

    def op_settle(self, spec: dict) -> dict:
        """The real settle_parked blind face. `times: N` (fault) replays
        the settlement N times (the replay form)."""
        claim = self.h.var(spec.get("claim"))
        from rlvr.settlement_wire import settle_parked
        times = int(self.h.scenario.faults.get("settle_times")
                    or spec.get("times") or 1)
        oracle = spec.get("oracle_verdict")
        results = []
        for _ in range(times):
            results.append(settle_parked(
                self.h.ws, claim,
                oracle_verdict=str(oracle) if oracle is not None else None,
                has_reproducible_evidence=bool(
                    spec.get("has_reproducible_evidence")),
                now=self.h.clock.now()))
            self.h.clock.advance()
        settled_any = any(r.get("settled") or r.get("duplicate")
                          for r in results)
        self.h.vars[f"settled:{claim}"] = "1" if settled_any else ""
        return {"claim": claim, "times": times,
                "settled": [bool(r.get("settled")) for r in results],
                "reasons": [str(r.get("reason") or "") for r in results]}

    def op_settle_round(self, spec: dict) -> dict:
        """The real round-credit entrance (settle_round_credit.run — the
        registry mechanism's live face; the scattered un-gated write)."""
        import settle_round_credit as src
        res = src.run(self.h.ws)

        def _listish(value) -> list:
            if isinstance(value, list | tuple):
                return [str(v) for v in value]
            if isinstance(value, int) and not isinstance(value, bool):
                return [str(value)] if value else []
            return []
        return {"settled_n": int(res.get("settled") or 0),
                "banked": _listish(res.get("banked")),
                "amended": _listish(res.get("amended")),
                "errors": _listish(res.get("errors"))}

    # -- loop-face ops -------------------------------------------------------

    def op_closure(self, spec: dict) -> dict:
        """The real SubagentStop hook face (round_closure) — the stop
        boundary the worker's completion fires."""
        claim = self.h.var(spec.get("claim"))
        payload = {"session_id": str(spec.get("session_id")
                                     or f"s-{uuid.uuid4().hex[:8]}"),
                   "agent_id": self.h.vars.get(f"agent:{claim}") or "",
                   "stop_hook_active": False,
                   "cwd": str(self.h.ws)}
        rc, out, _e = self.h.run_hook("round_closure", payload)
        return {"claim": claim, "rc": rc, "stdout": out.strip()[:200]}

    def op_chain_open(self, spec: dict) -> dict:
        """The real rollout_chain.open — the decision row mint. The
        `action`/`plan` fields ride through unvalidated (that IS the
        typed-steps fault seam)."""
        from rlvr import rollout_chain
        claim = self.h.var(spec.get("claim"))
        did = str(self.h.var(spec.get("dispatch_id"))
                  if spec.get("dispatch_id")
                  else self.h.vars.get("dispatch_id") or "")
        res = rollout_chain.open(
            self.h.ws, claim=claim,
            method_family=str(spec.get("family") or "static_recovery"),
            action=str(spec.get("action") or ""),
            params=dict(spec.get("params") or {}),
            dispatch_id=did, agent=self.h.vars.get(f"agent:{claim}")
            or WORKER_IDENTITY,
            plan=spec.get("plan"), ts=self.h.clock.now_z())
        if not res.get("appended"):
            raise HarnessError(f"chain_open refused: {res.get('reason')}")
        cid = str(res.get("chain_id"))
        self.h.vars[str(spec.get("as") or "chain_id")] = cid
        return {"chain_id": cid, "claim": claim}

    def op_chain_compile(self, spec: dict) -> dict:
        """The real typed-chain compiler (devkit.testsuites.chain_ops):
        typed action_space steps + the single-track envelope, minted
        with the typed dispatch action and typed plan steps."""
        from devkit.testsuites.chain_ops import compile_chain
        claim = self.h.var(spec.get("claim"))
        did = self.h.var(spec["dispatch_id"]) if spec.get("dispatch_id") \
            else str(self.h.vars.get("dispatch_id") or "")
        out = compile_chain(
            self.h.ws, claim=claim,
            family=str(spec.get("family") or "static_recovery"),
            dispatch_id=did,
            agent=self.h.vars.get(f"agent:{claim}") or WORKER_IDENTITY,
            ts=self.h.clock.now_z(), decision_id=spec.get("decision_id"))
        if not out["appended"]:
            raise HarnessError(f"chain_compile refused: {out['reason']}")
        cid = out["chain_id"]
        self.h.vars[str(spec.get("as") or "chain_id")] = cid
        return {"chain_id": cid, "claim": claim, "actions": out["actions"]}

    def op_chain_close(self, spec: dict) -> dict:
        from rlvr import rollout_chain
        cid = self.h.var(spec.get("chain_id") or "chain_id")
        ok = rollout_chain.close(
            self.h.ws, cid, str(spec.get("terminal") or "solved"),
            ts=self.h.clock.now_z())
        if not ok:
            raise HarnessError(f"chain_close refused for {cid}")
        return {"chain_id": cid,
                "terminal": str(spec.get("terminal") or "solved")}

    def op_posterior_update(self, spec: dict) -> dict:
        """The real posterior-store bank face (the settlement hook's
        write): one settled credit row into the knowledge family."""
        from rlvr import strategy_store
        claim = self.h.var(spec.get("claim"))
        row = strategy_store.append_store_row(
            ws=self.h.ws,
            method_family=str(spec.get("family") or "static_recovery"),
            status=str(spec.get("status") or "settled"),
            credit=spec.get("credit"),
            claim=str(claim),
            dispatch_id=str(self.h.var(spec.get("dispatch_id"))
                            if spec.get("dispatch_id")
                            else self.h.vars.get("dispatch_id") or ""),
            ts=self.h.clock.now_z())
        return {"claim": claim, "credit": row.get("credit")}

    def op_transition(self, spec: dict) -> dict:
        """The real claims_store terminal transition (settle_proven /
        settle_negative / ...) — a decisive success carries its
        verification record reference (the settle face requires it)."""
        import claims_store
        claim = self.h.var(spec.get("claim"))
        event = str(spec.get("event") or "settle_proven")
        res = claims_store.apply(
            self.h.ws, claim, event, actor="harness:dst",
            evidence=str(spec.get("evidence") or ""),
            verification=str(self.h.var(spec.get("verification"))
                             if spec.get("verification") else "") or "",
            verification_ts=None)
        if not res.ok:
            raise HarnessError(f"transition {event} refused for {claim}: "
                               f"{getattr(res, 'reason', '')}")
        return {"claim": claim, "event": event}

    def op_resample(self, spec: dict) -> dict:
        """The resample seam: a second draw in the same round — the
        DTS replay-detection face."""
        as_name = str(spec.get("as") or "resample")
        res = self.op_sample({"as": as_name})
        return res

    def op_advance_clock(self, spec: dict) -> dict:
        return {"now": self.h.clock.advance(
            minutes=float(spec.get("minutes") or 0))}

    def op_env_overrides_probe(self, spec: dict) -> dict:
        """Env injection -> the active-overrides observability face
        (rc7 s0d): build a REAL-environment snapshot (dict(os.environ)),
        inject the declared switches into the snapshot, and observe —
        the same OverridesObserver face production reads os.environ
        with. The declared `expect` names MUST appear in the output —
        an empty/missing list is a program failure, never a green.
        The process environment itself is never mutated."""
        import os

        import runtime_switches

        inject = dict(spec.get("set") or {})
        expect_names = [str(n) for n in (spec.get("expect_names") or [])]
        if not expect_names:
            raise HarnessError(
                "env_overrides_probe: expect_names is required (the "
                "observability face must be pinned non-empty)")
        unknown = [n for n in list(inject) + expect_names
                   if n not in runtime_switches.SWITCHES]
        if unknown:
            raise HarnessError(
                f"env_overrides_probe: undeclared switch(es) {unknown}")
        env = dict(os.environ)
        env.update({name: str(value) for name, value in inject.items()})
        observer = runtime_switches.OverridesObserver(mapping=env)
        observed = [rec.name for rec in observer.records()]
        text = observer.render()
        missing = [n for n in expect_names if n not in observed]
        if missing:
            raise HarnessError(
                f"env_overrides_probe: overrides face did not report "
                f"{missing} (observed: {observed})")
        self.h.vars["env_overrides_observed"] = observed
        return {"observed": observed, "render_nonempty": bool(text)}

    def op_watcher_fault_probe(self, spec: dict) -> dict:
        """Inject a faulty watcher (loop.attach) -> handler.failed ->
        ReAct takeover (green when the escalation chain lands)."""
        from devkit.testsuites.source_probes import WatcherFaultProbe
        return WatcherFaultProbe(self.h.root).run()

    def op_declaration_completeness_probe(self, spec: dict) -> dict:
        """A table missing one seven-step handler must fail the
        router/bootstrap completeness validation (green when refused)."""
        from devkit.testsuites.source_probes import (
            DeclarationCompletenessProbe)
        return DeclarationCompletenessProbe(self.h.root).run(
            str(spec.get("missing") or ""))

    def op_loop_dispatch(self, spec: dict) -> dict:
        """The loop's own dispatch step (rc7 r1b2a): the DTS selection law
        draws the claim (cold-start rotation over EVERY dispatchable
        claim — a scaffold claim is never stranded), then the loop
        dispatch corridor runs the claim transaction (dispatch-ledger row
        landed). Repeats `times` (default 2) turns."""
        from rlvr import dispatch_selection, loop_dispatch, q_cells
        family = str(spec.get("family") or "static_recovery")
        times = int(spec.get("times") or 2)
        anchor = q_cells.task_open_signature(self.h.ws)
        dispatched: list[str] = []
        for _ in range(times):
            if not dispatch_selection.dispatchable_claims(self.h.ws):
                break
            selection = dispatch_selection.select_claims(
                self.h.ws, anchor, family)
            claim = str(selection.get("chosen") or "")
            if not claim:
                break
            dispatcher = loop_dispatch.LoopDispatcher(self.h.ws)
            attempt = dispatcher.worker({"claim": claim, "family": family})
            receipt = dispatcher.dispatch(attempt)
            if receipt.get("dispatched"):
                dispatched.append(claim)
                self.h.vars[f"loop_dispatch:{claim}"] = str(
                    receipt.get("dispatch_id") or "")
        return {"dispatched": dispatched}


def claims_store_begin(ws: Path, claim: str, agent: str) -> dict:
    """The dispatch transaction's open step (the real face): the
    dispatch id is the journal id (claims_store.begin_dispatch)."""
    import claims_store
    began = claims_store.begin_dispatch(
        ws, claim, "hook:worker_budget", tier=1,
        prompt=f"facts-snapshot: 0 facts at launch\nwork claim {claim}",
        agent=agent, method_family="static_recovery")
    return {"ok": bool(began.ok), "reason": getattr(began, "reason", ""),
            "dispatch_id": str(getattr(began, "journal_id", "") or "")}


def claims_store_commit(ws: Path, claim: str) -> dict:
    import claims_store
    committed = claims_store.commit_dispatch(ws, claim)
    return {"ok": bool(committed.ok), "reason": getattr(committed,
                                                        "reason", "")}


class DstHarness:
    """One scenario run: fixture + real hooks + stub seams + properties."""

    def __init__(self, scenario: ScenarioDoc, *, root: Path | None = None,
                 seed: int | None = None) -> None:
        self.scenario = scenario
        self.seed = int(seed if seed is not None else scenario.seed)
        self._tmp = None
        if root is not None:
            self.root = Path(root)
            self.root.mkdir(parents=True, exist_ok=True)
        else:
            self._tmp = tempfile.TemporaryDirectory(
                prefix=f"dst-{scenario.scenario_id}-")
            self.root = Path(self._tmp.name)
        self.ws = self.root / "ws"
        self.ws.mkdir(parents=True, exist_ok=True)
        self.clock = HarnessClock()
        self.vars: dict[str, str] = {}
        self.trace: list[OpTrace] = []
        self.sample_log: list[str] = []
        self.runner = OpRunner(self)

    # -- setup -------------------------------------------------------------

    def var(self, key) -> str:
        """Resolve an op reference: a '{name}' template reads the seam
        variable (fail loud when unset — a program referencing a value
        no op produced is a scenario bug), anything else is literal."""
        if key is None:
            return ""
        s = str(key)
        if s.startswith("{") and s.endswith("}"):
            name = s[1:-1]
            if name not in self.vars:
                raise HarnessError(
                    f"undefined variable {name!r} — an op references a "
                    f"value no earlier op produced")
            return self.vars[name]
        return s

    def artifact_paths(self, claim: str) -> list[str]:
        """The artifacts the worker stub wrote for one claim (the seam
        var written by op_worker_run; the trace is the fallback)."""
        raw = self.vars.get(f"artifacts:{claim}")
        if raw:
            try:
                return [str(a) for a in json.loads(raw)]
            except ValueError:
                return []
        out: list[str] = []
        for t in self.trace:
            if t.op == "worker_run" and str(
                    t.detail.get("claim")) == str(claim):
                out.extend(str(a) for a in t.detail.get("artifacts") or [])
        return out

    def deploy_hooks(self) -> dict:
        """The REAL hook deployment: the armed hook-state file (the five
        enforcement faces active, far-future expiry) + the version stamp
        carrier (the armed-posture contract the hooks check)."""
        import template_version
        (self.ws / "CLAUDE.md").write_text(
            template_version.stamp_line(
                template_version.read_skill_version()) + "\n",
            encoding="utf-8")
        state = {
            "ts": self.clock.now_z(),
            "tier": "advisory",
            "phase": "DISPATCH",
            "active_hooks": list(self.scenario.hooks),
            "paused_hooks": [],
            "user_override": {},
            "expires_at": "2099-12-31T23:59:59Z",
        }
        (self.ws / ".hook_state.json").write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8")
        #: the workspace sentinel the hook chain resolves the ws through
        #: (worker_budget_sinks._resolve_paths: the base carrying
        #: analysis_state.txt IS the workspace)
        (self.ws / "analysis_state.txt").write_text(
            "# dst harness fixture — the lane state sentinel\n",
            encoding="utf-8")
        from event_loop import register_listener
        listener = register_listener(
            self.ws, session=f"dst-{uuid.uuid4().hex[:8]}")
        return {"active": list(self.scenario.hooks),
                "listener": bool(listener.get("pid"))}

    def run_hook(self, hook_name: str, payload: dict) -> tuple[int, str, str]:
        """Invoke one real hook face in-process (the closure-bench
        convention: patched stdin + captured stdout — the same bytes the
        host feeds and reads)."""
        import importlib
        mod = importlib.import_module(hook_name)
        out, err = io.StringIO(), io.StringIO()
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload))
        try:
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                rc = mod.main()
        finally:
            sys.stdin = old_stdin
        return int(rc or 0), out.getvalue(), err.getvalue()

    @staticmethod
    def hook_reason(stdout: str, stderr: str = "") -> str:
        """The gate's verdict text (the additionalContext face, else the
        first stderr reject line) — the reject reason rides the trace."""
        try:
            doc = json.loads(stdout) if stdout.strip() else {}
        except ValueError:
            doc = {}
        o = (doc.get("hookSpecificOutput") or {})
        ctx = str(o.get("additionalContext") or "")
        if ctx:
            return ctx.strip().replace("\n", " ")[:220]
        for line in stderr.splitlines():
            if line.strip():
                return line.strip()[:220]
        return ""

    # -- the run -------------------------------------------------------------

    def run(self) -> ScenarioResult:
        """Deploy + interpret + evaluate. A program that cannot execute
        (missing fixture piece, refused transaction) is a harness-visible
        error: the verdict is red with class `unexpected` — a harness or
        scenario bug, never a fake intended-red."""
        self.deploy_hooks()
        error = self.run_program()
        violations = self.evaluate_properties()
        verdict = "red" if (violations or error) else "green"
        if verdict == self.scenario.expect:
            cls = ("intended-red" if verdict == "red" else "intended-green")
        else:
            cls = "unexpected"
        lv = LivenessAudit(self.ws, warn_sink=lambda _m: None).audit()
        return ScenarioResult(
            scenario_id=self.scenario.scenario_id,
            expect=self.scenario.expect, verdict=verdict,
            verdict_class=cls, violations=violations,
            liveness=lv.as_dict(),
            trace=[t.__dict__ for t in self.trace], seed=self.seed,
            workspace=str(self.ws), error=error)

    def run_program(self) -> str | None:
        """Interpret the op program; the error string (or None)."""
        for op in self.scenario.ops:
            name = str(op.get("op"))
            face = getattr(self.runner, f"op_{name}", None)
            if face is None:
                return f"op {name!r} has no runner face"
            try:
                detail = face(op)
            except HarnessError as exc:
                return str(exc)
            self.trace.append(OpTrace(op=name, ok=True, detail=detail))
        return None

    def evaluate_properties(self) -> list[dict]:
        """Declared properties → violation dicts."""
        violations: list[dict] = []
        for prop in self.scenario.properties:
            violations.extend(self.check_property(prop))
        return violations

    def check_property(self, prop: str) -> list[dict]:
        """One property id → violation dicts (the property registry:
        invariants route to InvariantSet, the scenario-level faces to
        the properties module)."""
        inv = InvariantSet()
        if prop in inv.INVARIANT_IDS:
            return [v.as_dict() for v in inv.check_one(self.ws, prop)]
        faces = {
            "seven-steps-complete": properties.seven_steps,
            "settler-identity-100": properties.settler_identity,
            "dispatch-covers-dispatchable": properties.dispatch_coverage,
            "sample-diversity-under-updated-belief":
                properties.sample_diversity,
            "liveness-settled": properties.liveness_quantity(
                "settled_count"),
            "liveness-promotion": properties.liveness_quantity(
                "promotion_count"),
            "liveness-posterior-bump": properties.liveness_quantity(
                "posterior_bump"),
        }
        face = faces.get(prop)
        if face is None:
            raise HarnessError(f"unknown property {prop!r}")
        return [Violation(prop, subject, reason).as_dict()
                for subject, reason in face(self, self.ws)]


def _program_ops(scenario: ScenarioDoc) -> set:
    return {str(op.get("op")) for op in scenario.ops}


def _cli_list() -> int:
    docs = list_scenarios()
    print(f"scenarios: {len(docs)}")
    for doc in docs:
        print(f"  {doc.scenario_id:<34} kind={doc.kind:<5} "
              f"expect={doc.expect:<5} props={len(doc.properties)} "
              f"ops={len(doc.ops)}")
    return 0


def _cli_run(name: str | None, root: Path | None, seed: int | None,
             keep: bool) -> int:
    docs = list_scenarios()
    if name:
        docs = [d for d in docs if d.scenario_id == name]
        if not docs:
            print(f"no scenario named {name!r}", file=sys.stderr)
            return 2
    if keep and root is None:
        root = Path(tempfile.mkdtemp(prefix="dst-keep-"))
    exit_code = 0
    for doc in docs:
        h = DstHarness(doc, root=root, seed=seed)
        result = h.run()
        print(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        if result.verdict != result.expect:
            exit_code = 1
    return exit_code


def main(argv: list[str] | None = None) -> int:
    ap = _arg_parser()
    args = ap.parse_args(argv)
    if args.list:
        return _cli_list()
    if args.run is not None:
        return _cli_run(args.run or None,
                        Path(args.root) if args.root else None,
                        args.seed, args.keep)
    ap.print_help()
    return 2


def _arg_parser():
    import argparse
    ap = argparse.ArgumentParser(
        prog="dst_harness.py",
        description="the DST scenario runner (stub-judged, real hook "
                    "faces, result-level properties)")
    ap.add_argument("--list", action="store_true",
                    help="list the scenario library")
    ap.add_argument("--run", nargs="?", const="", metavar="SCENARIO_ID",
                    help="run all scenarios or one")
    ap.add_argument("--seed", type=int, default=None,
                    help="replay seed")
    ap.add_argument("--root", default=None,
                    help="keep the workspace under this directory")
    ap.add_argument("--keep", action="store_true",
                    help="keep the workspace (default: tempdir cleaned)")
    return ap


if __name__ == "__main__":  # pragma: no cover — operator CLI
    raise SystemExit(main())
