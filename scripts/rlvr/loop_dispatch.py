# -*- coding: utf-8 -*-
"""rlvr/loop_dispatch.py — the event looper's role-dispatch corridor.

The event looper is the dispatcher (the session is an operator surface):
its policy-step actions dispatch the three subagent roles — the worker
(run_chain), the blind red-team verifier (verify) and the settler
(settle). Every loop-built envelope rides the SAME corridor the
Agent-tool hooks apply:

  * the v2 dispatch-envelope parse (claim/tier/tools/meta),
  * the ``read_targets`` coordinates contract (ok or explicit opt-out),
  * the MCP-prefix check over the declared tools rack,
  * the blind-context isolation — a blind role envelope may never carry
    orchestrator-side context (priority_context / sibling surfaces) and
    the verifier's blind slice is the ``verifier_dispatch_view`` output.

A passing envelope lands ONE ``dispatch.launched`` event (agent +
action_type + role on the detail) plus ONE actor=event_loop dispatch
ledger row; a refused envelope lands ``dispatch.rejected`` and never a
launch. Production faces never raise out of a dispatch (fail loud on the
observability channels, never a dead loop).
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

WORKER_AGENT = "kunglao-worker"
REDTEAM_AGENT = "kunglao-redteam"
SETTLER_AGENT = "kunglao-settler"

#: role -> the v2 action_type of the role's dispatch envelope
ROLE_ACTION_TYPES = {"worker": "dispatch", "verifier": "verify",
                     "settler": "settle"}
#: orchestrator-side context a blind envelope may never carry
BLIND_FORBIDDEN_KEYS = ("priority_context", "sibling_claims", "sibling",
                        "priority_ranking")
#: the blind roles' coordinate opt-out (they read raw evidence only)
BLIND_READ_TARGETS_OPT_OUT = (
    "none (reasoning: blind act reads raw evidence only - its declared "
    "blind slice is the input, never orchestrator coordinates)")

LAUNCHED_KIND = "dispatch.launched"
REFUSED_KIND = "dispatch.rejected"


@dataclass(frozen=True)
class GateVerdict:
    """One corridor check result: ok, or the refusal reason."""
    ok: bool
    reason: str = ""


@dataclass(frozen=True)
class DispatchAttempt:
    """One built role envelope ready for the corridor: the payload, the
    prompt carrying it (the envelope JSON is the parse face), and the
    role identity the observability row names."""
    role: str
    claim: str
    agent: str
    action_type: str
    envelope: dict
    prompt: str
    source: str
    blind: bool
    family: str = ""
    decision_id: str = ""
    new_chain: bool = False


class EnvelopeGate:
    """The structural corridor the loop dispatch shares with the hooks."""

    def __init__(self, ws: Path | str):
        self.ws = Path(ws)

    def check(self, attempt: Any) -> GateVerdict:
        """Validate one attempt's envelope; a refused verdict names the
        failed contract (never a silent pass)."""
        if not isinstance(attempt, Mapping):
            attempt = {"role": getattr(attempt, "role", ""),
                       "claim": getattr(attempt, "claim", ""),
                       "envelope": getattr(attempt, "envelope", None),
                       "prompt": getattr(attempt, "prompt", ""),
                       "blind": getattr(attempt, "blind", False)}
        try:
            from _hooks_path import load_hooks_lib  # noqa: PLC0415
            lib = load_hooks_lib()
        except (ImportError, OSError, SyntaxError, ValueError) as exc:
            return GateVerdict(False, f"hooks lib unavailable: "
                                      f"{type(exc).__name__}: {exc}")
        return self._check(lib, attempt)

    def _check(self, lib: Any, attempt: Mapping[str, Any]) -> GateVerdict:
        envelope = attempt.get("envelope")
        if not isinstance(envelope, dict):
            return GateVerdict(False, "envelope: not a mapping")
        prompt = str(attempt.get("prompt") or "")
        tier, tools, cid, meta = lib.parse_dispatch_json(prompt)
        if cid is None or not isinstance(meta, dict):
            return GateVerdict(
                False, "envelope: unparseable dispatch envelope (v2 "
                       "action-tuple required)")
        if str(cid) != str(attempt.get("claim") or ""):
            return GateVerdict(
                False, f"envelope: claim {cid!r} != dispatch claim "
                       f"{attempt.get('claim')!r}")
        status, errors = lib.read_targets_status(meta, self.ws)
        if status in ("missing", "malformed"):
            detail = "; ".join(errors[:3]) or "read_targets is missing"
            return GateVerdict(False, f"read_targets: {detail}")
        for tool in tools:
            allowed, reason = lib.check_mcp_prefix(tool)
            if not allowed:
                return GateVerdict(False, f"mcp_prefix: {reason}")
        if bool(attempt.get("blind")):
            for key in BLIND_FORBIDDEN_KEYS:
                if key in envelope:
                    return GateVerdict(
                        False, f"blind envelope carries orchestrator "
                               f"context: {key}")
        if str(attempt.get("role") or "") == "verifier":
            from dispatch_context import verifier_dispatch_view  # noqa: PLC0415
            view = verifier_dispatch_view(self.ws,
                                          str(attempt.get("claim") or ""))
            if envelope.get("blind_slice") != view:
                return GateVerdict(
                    False, "verifier blind_slice does not match "
                           "verifier_dispatch_view")
        return GateVerdict(True, "")


class LoopDispatcher:
    """Builds the three role envelopes and pushes each through the gate
    corridor + the dispatch event face (actor=event_loop)."""

    def __init__(self, ws: Path | str, *, gate: EnvelopeGate | None = None,
                 emit: Callable[[str, dict], Any] | None = None,
                 log: Callable[[dict], Any] | None = None):
        self.ws = Path(ws)
        self.gate = gate if gate is not None else EnvelopeGate(self.ws)
        self._emit = emit
        self._log = log

    # -- the three role envelopes -----------------------------------------

    def worker(self, plan: Mapping[str, Any] | None) -> DispatchAttempt:
        """The worker envelope: the compiled chain plan's single-track
        dispatch envelope (its dispatch step already carries the
        build_dispatch_context output + read_targets)."""
        plan = dict(plan or {})
        env = dict(self._plan_envelope(plan))
        claim = str(plan.get("claim") or env.get("claim") or "")
        env.setdefault("version", 2)
        env.setdefault("claim", claim)
        env.setdefault("tier", 1)
        env.setdefault("action_type", ROLE_ACTION_TYPES["worker"])
        env.setdefault("agent", WORKER_AGENT)
        env.setdefault("context_recipe", "facts_snapshot")
        env.setdefault("verification_mode", "none")
        env.setdefault("control", "continue")
        family = str(env.get("method_family") or plan.get("family") or "")
        if family:
            env.setdefault("method_family", family)
        return self._attempt("worker", claim, env, source="chain-plan",
                             blind=False, family=family,
                             decision_id=str(plan.get("decision_id") or ""),
                             new_chain="rollout_id" not in plan)

    def verifier(self, claim: str, family: str = "") -> DispatchAttempt:
        """The blind red-team envelope: the verifier_dispatch_view slice
        is the context (no orchestrator-side surfaces)."""
        claim = str(claim or "")
        from dispatch_context import verifier_dispatch_view  # noqa: PLC0415
        env = {
            "version": 2, "claim": claim, "tier": 1,
            "action_type": ROLE_ACTION_TYPES["verifier"],
            "agent": REDTEAM_AGENT,
            "context_recipe": "facts_snapshot",
            "verification_mode": "red_team",
            "control": "continue",
            "read_targets": BLIND_READ_TARGETS_OPT_OUT,
            "blind_slice": verifier_dispatch_view(self.ws, claim),
        }
        if family:
            env["method_family"] = str(family)
        return self._attempt("verifier", claim, env,
                             source="verifier_dispatch_view", blind=True,
                             family=str(family or ""))

    def settler(self, claim: str, family: str = "") -> DispatchAttempt:
        """The blind settler envelope (the settlement closure rides the
        settle gate; this face is the dispatch only)."""
        claim = str(claim or "")
        env = {
            "version": 2, "claim": claim, "tier": 1,
            "action_type": ROLE_ACTION_TYPES["settler"],
            "agent": SETTLER_AGENT,
            "context_recipe": "facts_snapshot",
            "verification_mode": "none",
            "control": "continue",
            "read_targets": BLIND_READ_TARGETS_OPT_OUT,
        }
        if family:
            env["method_family"] = str(family)
        return self._attempt("settler", claim, env,
                             source="settler-dispatch", blind=True,
                             family=str(family or ""))

    # -- the corridor + observability --------------------------------------

    def dispatch(self, attempt: DispatchAttempt) -> dict:
        """Push one attempt through the corridor and the event face.
        Returns {dispatched, reason, role, agent, action_type}; never
        raises out of the dispatch."""
        verdict = self.gate.check(attempt)
        if not verdict.ok:
            return self._refuse(attempt, verdict.reason)
        txn = self._dispatch_transaction(attempt)
        if not txn["ok"]:
            return self._refuse(attempt, f"dispatch transaction refused: "
                                         f"{txn['reason']}")
        detail = {"task": attempt.claim, "agent": attempt.agent,
                  "action_type": attempt.action_type, "role": attempt.role,
                  "blind": bool(attempt.blind),
                  "source": attempt.source}
        self._emit_event(LAUNCHED_KIND, detail)
        self._log_row(attempt, detail)
        return {"dispatched": True, "reason": None, "role": attempt.role,
                "agent": attempt.agent, "action_type": attempt.action_type,
                "dispatch_id": txn.get("dispatch_id")}

    def _refuse(self, attempt: DispatchAttempt, reason: str) -> dict:
        detail = {"task": attempt.claim, "agent": attempt.agent,
                  "action_type": attempt.action_type,
                  "role": attempt.role, "reason": reason}
        self._emit_event(REFUSED_KIND, detail)
        return {"dispatched": False, "reason": reason,
                "role": attempt.role, "agent": attempt.agent,
                "action_type": attempt.action_type}

    def _dispatch_transaction(self, attempt: DispatchAttempt) -> dict:
        """The real dispatch transaction the hook ALLOW tail runs: the
        claims_store begin -> commit -> confirm (claim OPEN->IN_PROGRESS
        for the worker role + the dispatch-ledger row + the launch stash),
        the q-cell dispatch observation (the pending row the settlement
        arm attribution reads), and the rollout-chain mint for a NEW
        worker chain."""
        claim = str(attempt.claim or "")
        env = attempt.envelope if isinstance(attempt.envelope, dict) else {}
        try:
            import claims_store  # noqa: PLC0415 — lazy (host)
            budget = env.get("branch_budget")
            began = claims_store.begin_dispatch(
                self.ws, claim, "event_loop", tier=int(env.get("tier") or 1),
                prompt=attempt.prompt, agent=attempt.agent,
                method_family=attempt.family,
                branch_budget=budget if isinstance(budget, dict) else None)
            if not began.ok:
                return {"ok": False,
                        "reason": str(began.reason or "begin refused")}
            committed = claims_store.commit_dispatch(self.ws, claim)
            if not committed.ok:
                claims_store.abort_dispatch(self.ws, claim,
                                            actor="event_loop")
                return {"ok": False,
                        "reason": str(committed.reason or "commit refused")}
            claims_store.confirm_dispatch(self.ws, claim)
            did = str(committed.journal_id or began.journal_id or "")
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
        self._record_observation(attempt, env, did)
        if attempt.role == "worker" and attempt.new_chain:
            self._open_chain(attempt, did)
        return {"ok": True, "reason": None, "dispatch_id": did}

    def _record_observation(self, attempt: DispatchAttempt, env: dict,
                            did: str) -> None:
        try:
            from rlvr import q_cells  # noqa: PLC0415 — lazy (cycle)
            tools = env.get("tools")
            q_cells.record_dispatch_observation(
                self.ws, attempt.prompt, envelope_meta=dict(env),
                claim=attempt.claim, agent=attempt.agent,
                dispatch_id=did or None,
                tier=int(env.get("tier") or 1),
                tools=tools if isinstance(tools, list) else None)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            print(f"[loop_dispatch] dispatch observation FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    def _open_chain(self, attempt: DispatchAttempt, did: str) -> None:
        try:
            from rlvr import rollout_chain  # noqa: PLC0415 — lazy (cycle)
            if not attempt.family:
                return
            if any(str(v.get("claim") or "") == attempt.claim
                   for v in rollout_chain.chains(self.ws, status="open")):
                return  # the chain is already open — continuation segment
            rollout_chain.open(
                ws=self.ws, claim=attempt.claim,
                method_family=attempt.family, action="dispatch",
                params=None, dispatch_id=did, agent=attempt.agent,
                decision_id=attempt.decision_id or None)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            print(f"[loop_dispatch] chain open FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    def _attempt(self, role: str, claim: str, envelope: dict, *,
                 source: str, blind: bool, family: str = "",
                 decision_id: str = "",
                 new_chain: bool = False) -> DispatchAttempt:
        prompt = json.dumps({"kunglao_dispatch": envelope},
                            ensure_ascii=False, sort_keys=True)
        return DispatchAttempt(role=role, claim=claim,
                               agent=str(envelope.get("agent") or ""),
                               action_type=str(envelope.get("action_type")
                                               or ""),
                               envelope=envelope, prompt=prompt,
                               source=source, blind=blind, family=family,
                               decision_id=decision_id,
                               new_chain=new_chain)

    def _plan_envelope(self, plan: Mapping[str, Any]) -> dict:
        doc = self._compiled_plan_doc(plan)
        if isinstance(doc, dict):
            for row in doc.get("actions") or []:
                if isinstance(row, dict) and isinstance(
                        row.get("envelope"), dict):
                    return dict(row["envelope"])
        from rlvr import chain_compiler  # noqa: PLC0415 — lazy (cycle)
        return dict(chain_compiler.ChainCompiler(self.ws).dispatch_envelope(
            plan, route=plan.get("route_arms"),
            skill_arm=plan.get("skill_arm")))

    def _compiled_plan_doc(self, plan: Mapping[str, Any]) -> dict | None:
        if isinstance(plan.get("actions"), list):
            return dict(plan)
        dec = str(plan.get("decision_id") or "")
        if not dec:
            return None
        path = self.ws / "runs" / "chain-plan" / f"{dec}.yaml"
        try:
            import yaml  # noqa: PLC0415 — lazy
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError):
            return None
        return doc if isinstance(doc, dict) else None

    def _emit_event(self, kind: str, detail: dict) -> None:
        try:
            if self._emit is not None:
                self._emit(kind, detail)
                return
            import event_loop  # noqa: PLC0415 — lazy (cycle)
            event_loop._emit_quiet(self.ws, kind, detail)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            print(f"[loop_dispatch] emit {kind} FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)

    def _log_row(self, attempt: DispatchAttempt, detail: dict) -> None:
        try:
            if self._log is not None:
                self._log(detail)
                return
            import kunglao_log  # noqa: PLC0415 — lazy
            kunglao_log.emit(self.ws, actor="event_loop", action="dispatch",
                             claim=attempt.claim,
                             detail=json.dumps(detail, ensure_ascii=False,
                                               sort_keys=True)[:300])
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:
            print(f"[loop_dispatch] log row FAILED "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
