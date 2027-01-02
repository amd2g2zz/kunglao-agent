# -*- coding: utf-8 -*-
"""rlvr/chain_env.py — THE environment: ``run_chain`` is a callable
step (issue 1303).

One call executes the WHOLE inner loop synchronously, per step:

    ROLLOUT  the worker runs (the AgentRunner spawn, workspace cwd)
    VERIFY   the redteam runs and writes the sole canonical record
    SETTLE   the informed input parks, the settler rules through the
             sanctioned writer, and rlvr.settlement_gate.settle — the
             ONE write-side entrance — books the ruling and prices the
             step ONCE

Multi-step chains loop until the claim turns terminal or the step cap
hits; the reward is ONE number (the settled steps' mean) returned to
the caller, and every priced step lands exactly one ``q-cell-obs`` row
through ``q_cells.observe_step_reward``. A REFUTED verification still
prices its step (the settle face prices failures too) and mints the
terminal register state through ``claims_store.apply``.

Crash recovery: the phase persists per chain
(``runs/.chain-env/state-<chain id>.json``); ``state()`` projects the
open/terminal chains and ``terminal(state)`` answers whether anything
is still in flight.

The policy is consumed through the EAGER face: the arm draw rides
``rlvr.policy.Policy`` and the dispatch record projects through
``rlvr.policy.method_decision`` (module-level imports — the lazy seam
allowlist entry retired with this segment).

Fail-open cage: every role act and every face-level failure is ONE
canonical warn — never a raise into the host path.

The runner is INJECTED (the ``run_chain(action, runner)`` seam) and
codes against ``rlvr.agent_runner.RunnerProtocol`` only. Three backends
satisfy it: PRODUCTION = ``CCDispatchRunner`` (the CC Agent-tool
dispatch face — kunglao-worker subagent, no new spawn path), BENCH/EVAL
= ``AgentRunner`` (the headless ``claude -p`` spawn, the eval/bench
backend), TESTS = a deterministic mock. No backend is hardwired here.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from kunglao_log import warn

from rlvr.policy import Policy, method_decision  # the EAGER face

#: the phase vocabulary
PHASE_ROLLOUT = "ROLLOUT"
PHASE_VERIFY = "VERIFY"
PHASE_SETTLE = "SETTLE"
PHASE_TERMINAL = "TERMINAL"

#: the chain-state document (crash recovery)
STATE_SCHEMA = "chain-env-state/1"
STATE_DIR_REL = "runs/.chain-env"

#: the settled-roles order, one per chain step
ROLE_ORDER = ("worker", "redteam", "settler")

#: the step cap of one run_chain call (the loop's own chain-length
#: policy lives above; the synchronous call refuses to run away)
DEFAULT_MAX_STEPS = 4

#: the worker dispatch envelope's tier default
DEFAULT_TIER = 1

_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _now_z() -> str:
    return datetime.now(timezone.utc).strftime(_TS_FMT)


def _terminal_of(status: str) -> str | None:
    """The chain terminal for one register status (None = not terminal)."""
    st = str(status or "").strip().upper()
    if st in ("PROVEN", "VERIFIED"):
        return "solved"
    if st in ("NEGATIVE", "REFUTED", "DEAD"):
        return "failed"
    return None


class ChainEnvironment:
    """The synchronous inner-loop environment over one workspace."""

    def __init__(self, ws, *, max_steps: int = DEFAULT_MAX_STEPS,
                 seed: int | None = None) -> None:
        self.ws = Path(ws)
        self.max_steps = max(1, int(max_steps))
        self._seed = seed

    # -------------------------------------------------- the policy face

    def _draw(self, claim: str, declared: str | None) -> tuple[str, dict]:
        """The chain's arm: the action's declared family, else one
        sampled-argmax draw (``Policy.sample`` through the EAGER face).
        Returns (family, dispatch record). An empty support or a failed
        draw degrades to the declared/empty family with ONE warn — the
        environment never raises into the host path."""
        family = str(declared or "").strip()
        receipt: dict = {}
        if not family:
            try:
                from rlvr import q_cells as _qc
                sig = _qc.scenario_signature(self.ws)
                receipt = Policy(self.ws, seed=self._seed).sample(
                    sig, decision_id=f"ce-{claim}-{uuid.uuid4().hex[:8]}")
                family = str(receipt.get("family") or "")
            except (ImportError, OSError, ValueError, KeyError,
                    TypeError, AttributeError) as exc:
                warn("rlvr.chain_env.draw",
                     f"{claim}: {type(exc).__name__}: {exc}")
                receipt = {}
        return family, method_decision(receipt, family or None)

    # ------------------------------------------------- the state faces

    def _state_path(self, chain_id: str) -> Path:
        return self.ws / STATE_DIR_REL / f"state-{chain_id}.json"

    def _persist(self, state: dict) -> None:
        """One atomic state write per phase transition (crash recovery)."""
        try:
            from _common import atomic_write_text
            state["updated_ts"] = _now_z()
            path = self._state_path(str(state.get("chain_id") or ""))
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_text(
                path, json.dumps(state, ensure_ascii=False,
                                 sort_keys=True) + "\n", unique=True)
        except (ImportError, OSError, ValueError, TypeError, KeyError) as exc:
            warn("rlvr.chain_env.state",
                 f"{state.get('chain_id')}: {type(exc).__name__}: {exc}")

    def _open_claims(self) -> list[str]:
        """The OPEN (dispatchable) claim ids from the claim register —
        the outer loop's work projection. Absent or unreadable reads as
        the empty list; never a raise."""
        try:
            import yaml
            doc = yaml.safe_load((self.ws / "claim-register.yaml")
                                 .read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, yaml.YAMLError):
            return []
        rows = doc.get("claims") if isinstance(doc, dict) else doc
        out: list[str] = []
        for row in (rows or []):
            if not isinstance(row, dict):
                continue
            cid = str(row.get("id") or "").strip()
            if not cid:
                continue
            status = str(row.get("status") or "OPEN").strip().upper()
            if status == "OPEN":
                out.append(cid)
        return sorted(out)

    def state(self) -> dict:
        """The work + crash-recovery projection: the open chains (phase,
        step index, settled steps), the closed count and the OPEN
        (dispatchable) claims the outer policy samples over. An absent
        or unreadable state degrades to the empty projection — never a
        raise."""
        out: dict = {"open_chains": {}, "terminal_chains": 0, "claims": []}
        try:
            d = self.ws / STATE_DIR_REL
            if d.is_dir():
                for p in sorted(d.glob("state-*.json")):
                    try:
                        doc = json.loads(p.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    if not isinstance(doc, dict) \
                            or doc.get("schema") != STATE_SCHEMA:
                        continue
                    cid = str(doc.get("chain_id") or "")
                    if not cid:
                        continue
                    if doc.get("phase") == PHASE_TERMINAL:
                        out["terminal_chains"] += 1
                    else:
                        out["open_chains"][cid] = {
                            "claim": doc.get("claim"),
                            "family": doc.get("family"),
                            "phase": doc.get("phase"),
                            "step_index": doc.get("step_index"),
                            "steps": doc.get("steps") or []}
        except (OSError, ValueError) as exc:
            warn("rlvr.chain_env.state", f"{type(exc).__name__}: {exc}")
        out["claims"] = self._open_claims()
        out["converged"] = self._converged()
        return out

    def _converged(self) -> bool:
        """The read-only convergence predicate (``convergence_check.
        converged``) over the workspace — fail-open to False when the
        face is unavailable: an unprovable convergence is not converged."""
        try:
            import convergence_check as _cc
            return bool(_cc.converged(self.ws))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RecursionError) as exc:
            warn("rlvr.chain_env.converged",
                 f"{self.ws}: {type(exc).__name__}: {exc}")
            return False

    @staticmethod
    def terminal(state: dict) -> bool:
        """True when the environment reached its terminal judgment: no
        chain in flight, no dispatchable claim, and the read-only
        convergence predicate (``converged``, stamped by ``state()``)
        agrees no work is owed. A projection without the key keeps the
        work-only reading."""
        state = state or {}
        if state.get("open_chains") or state.get("claims"):
            return False
        return bool(state.get("converged", True))

    # ---------------------------------------------------- the roles

    def _brief(self, role: str, *, claim: str, family: str,
               step_id: str, tier: int) -> str:
        """The role's dispatch prompt: the contract reference, the
        envelope (the shape the hooks parse) and the workspace face —
        the agent reads its own contract file for the full protocol."""
        import json as _json
        envelope = {"kunglao_dispatch": {
            "version": 1, "claim": claim, "tier": int(tier),
            "tools": ["Read", "Write", "Edit", "Bash", "Grep", "Glob"],
            "method_family": family, "action_type": "dispatch",
            "role": role, "step_id": step_id}}
        contract = {"worker": "kunglao-worker.md",
                    "redteam": "kunglao-redteam.md",
                    "settler": "kunglao-settler.md"}.get(role, role)
        lines = [
            f"# {role} dispatch — claim {claim} step {step_id}",
            f"workspace: {self.ws.resolve()}",
            f"contract: {contract} (read it first; follow it exactly)",
            "",
            "```json",
            _json.dumps(envelope, ensure_ascii=False, sort_keys=True),
            "```",
        ]
        if role == "settler":
            from rlvr import settlement_gate as gate
            lines += [
                f"input doc: {gate.input_rel(step_id)} (path + sha pinned)",
                f"verdict lands ONLY through: kunglao.py seal "
                f"verdict-write <workspace> {step_id} (stdin JSON)",
            ]
        return "\n".join(lines)

    def _role_ok(self, runner, role: str, *, claim: str, family: str,
                 step_id: str, tier: int, cost: dict) -> dict | None:
        """One role act inside the fail-open cage: a raising runner or a
        failed act is ONE canonical warn and None (the chain prices
        failed — no settle runs on a failed act)."""
        prompt = self._brief(role, claim=claim, family=family,
                             step_id=step_id, tier=tier)
        try:
            res = runner.run(prompt=prompt, role=role, claim=claim,
                             family=family, workspace=self.ws,
                             step_id=step_id, timeout_s=600) or {}
        except (KeyboardInterrupt, SystemExit):
            raise  # operator interrupts propagate
        except Exception as exc:  # the act cage (broad_except ledger)
            warn("rlvr.chain_env.role",
                 f"{claim}/{step_id}: {role} act raised "
                 f"{type(exc).__name__}: {exc} — the step prices failed")
            return None
        cost["cost_tokens"] += float(res.get("cost_tokens") or 0.0)
        cost["cost_seconds"] += float(res.get("cost_seconds") or 0.0)
        if not res.get("ok"):
            warn("rlvr.chain_env.role",
                 f"{claim}/{step_id}: {role} act failed "
                 f"(rc={res.get('rc')}) — the step prices failed")
            return None
        return res

    # ----------------------------------------------------- the machine

    def run_chain(self, action: dict, runner) -> dict:
        """One synchronous environment step: ROLLOUT -> VERIFY -> SETTLE
        per chain step, looping until the claim is terminal or the cap
        hits. Returns ``{chain_id, claim, family, terminal, steps,
        reward, dispatch}`` — the reward is the settled steps' mean (0.0
        when nothing priced)."""
        claim = str((action or {}).get("claim") or "").strip()
        if not claim:
            raise ValueError(
                "rlvr.chain_env.run_chain: action carries no claim")
        tier = (action or {}).get("tier") or DEFAULT_TIER
        decision_id = str((action or {}).get("decision_id") or "").strip() \
            or None
        family, dispatch = self._draw(claim, (action or {}).get("family"))
        did = f"ce-{uuid.uuid4().hex[:12]}"
        chain_id = self._mint_chain(claim, family, did, tier,
                                    decision_id=decision_id)
        if not self._dispatch_claim(runner, claim, family, tier, did):
            state = {"schema": STATE_SCHEMA, "chain_id": chain_id,
                     "claim": claim, "family": family,
                     "phase": PHASE_TERMINAL, "step_index": 0,
                     "steps": [], "dispatch_id": did}
            self._persist(state)
            return {"chain_id": chain_id, "claim": claim, "family": family,
                    "terminal": "failed", "steps": [], "reward": 0.0,
                    "dispatch": dispatch}
        state = {"schema": STATE_SCHEMA, "chain_id": chain_id,
                 "claim": claim, "family": family, "phase": PHASE_ROLLOUT,
                 "step_index": 0, "steps": [], "dispatch_id": did}
        self._persist(state)
        steps: list[dict] = []
        terminal: str | None = None
        for step_no in range(1, self.max_steps + 1):
            step_id = f"{chain_id}-s{step_no}"
            priced, terminal = self._run_step(runner, claim, family, tier,
                                              state, step_no, step_id)
            steps.extend(priced)
            if terminal is not None:
                break
        state["steps"] = [s.get("step_id") for s in steps]
        if terminal is not None:
            state["phase"] = PHASE_TERMINAL
            self._close_chain(chain_id, terminal)
        self._persist(state)
        reward = (sum(s["r_step"] for s in steps) / len(steps)) \
            if steps else 0.0
        return {"chain_id": chain_id, "claim": claim, "family": family,
                "terminal": terminal, "steps": steps, "reward": reward,
                "dispatch": dispatch}

    # ---------------------------------------------------- the phases

    def _run_step(self, runner, claim: str, family: str, tier, state: dict,
                  step_no: int, step_id: str) -> tuple[list, str | None]:
        """One chain step (ROLLOUT -> VERIFY -> SETTLE). Returns
        (priced steps, chain terminal or None). A failed role act
        closes the chain failed and unwinds the dispatch."""
        started = _now_z()
        cost = {"cost_tokens": 0.0, "cost_seconds": 0.0}
        state["phase"], state["step_index"] = PHASE_ROLLOUT, step_no
        self._persist(state)
        worker = self._role_ok(runner, "worker", claim=claim, family=family,
                               step_id=step_id, tier=tier, cost=cost)
        if worker is None:
            self._abort_dispatch(claim)
            return [], "failed"
        state["phase"] = PHASE_VERIFY
        self._persist(state)
        redteam = self._role_ok(runner, "redteam", claim=claim,
                                family=family, step_id=step_id, tier=tier,
                                cost=cost)
        if redteam is None:
            self._abort_dispatch(claim)
            return [], "failed"
        state["phase"] = PHASE_SETTLE
        self._persist(state)
        priced, act_failed = self._settle_phase(
            claim, step_id, started, family, tier, cost, runner, state)
        if act_failed:
            return priced, "failed"
        return priced, _terminal_of(self._register_status(claim))

    def _settle_phase(self, claim: str, step_id: str, started: str,
                      family: str, tier, cost: dict, runner,
                      state: dict) -> tuple[list, bool]:
        """SETTLE: park the informed input, dispatch the settler, verify
        the ruling through the ONE gate, price the step once. A failed
        settler act unwinds the dispatch and reports the failure back
        (``act_failed`` True)."""
        try:
            from rlvr import settlement_gate as gate
            artifacts = gate.step_window_artifacts(self.ws, started)
            gate.park_input(self.ws, claim, step_id, artifacts)
            sess = self._role_ok(runner, "settler", claim=claim,
                                 family=family, step_id=step_id,
                                 tier=tier, cost=cost)
            if sess is None:
                self._abort_dispatch(claim)
                return [], True
            gate.record_settler_launch(self.ws, claim,
                                       str(sess.get("session_id") or ""),
                                       step_id=step_id)
            word = self._redteam_word(claim)
            receipt = gate.settle(
                self.ws, claim, step_id=step_id, oracle_verdict=word,
                family=family, tier=tier,
                cost_tokens=cost["cost_tokens"],
                cost_seconds=cost["cost_seconds"])
            return [s for s in (receipt.get("steps") or [])
                    if isinstance(s, dict) and s.get("appended")], False
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # the cage: ONE warn
            warn("rlvr.chain_env.settle",
                 f"{claim}/{step_id}: {type(exc).__name__}: {exc}")
            return [], False

    def _dispatch_claim(self, runner, claim: str, family: str, tier: int,
                        did: str) -> bool:
        """The dispatch transaction for NON-dispatch-carrying runners
        (bench/eval + test backends): the register flips
        OPEN -> IN_PROGRESS through ``claims_store``, the q-cell dispatch
        row records the arm. The PRODUCTION adapter (CCDispatchRunner)
        carries the dispatch itself — this face stands down for it (one
        dispatch per chain, never two). A refused transaction is ONE
        warn — the chain prices failed."""
        if getattr(runner, "carries_dispatch", False):
            return True
        try:
            import json as _json
            import claims_store
            from rlvr import q_cells as _qc
            meta = {"method_family": family, "action_type": "dispatch",
                    "tier": int(tier)}
            prompt = ("# dispatch\n\n```json\n"
                      + _json.dumps({"kunglao_dispatch": meta}) + "\n```\n")
            intent = claims_store.begin_dispatch(
                self.ws, claim, actor="chain-env", tier=int(tier),
                prompt=prompt, method_family=family,
                branch_budget={"wall_s": 3600, "retries": 1})
            if not intent.ok:
                warn("rlvr.chain_env.dispatch",
                     f"{claim}: begin_dispatch refused ({intent.reason})")
                return False
            commit = claims_store.commit_dispatch(self.ws, claim)
            if not commit.ok:
                warn("rlvr.chain_env.dispatch",
                     f"{claim}: commit_dispatch refused ({commit.reason})")
                return False
            obs = _qc.record_dispatch_observation(
                self.ws, prompt, envelope_meta=meta, claim=claim,
                dispatch_id=commit.journal_id)
            if not obs.get("appended"):
                warn("rlvr.chain_env.dispatch",
                     f"{claim}: dispatch row not appended")
            return True
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("rlvr.chain_env.dispatch",
                 f"{claim}: {type(exc).__name__}: {exc}")
            return False

    def _mint_chain(self, claim: str, family: str, did: str,
                    tier: int, *, decision_id: str | None = None) -> str:
        """The chain ledger's mint row (fail-open: a refused mint is ONE
        warn and a locally-minted id — the chain still runs). The
        decision id rides the open row when the action carries one."""
        try:
            from rlvr import rollout_chain as rc
            res = rc.open(self.ws, claim=claim, method_family=family
                          or "unknown", action="run_chain",
                          params={"tier": tier}, dispatch_id=did,
                          agent="kunglao-worker", decision_id=decision_id)
            if res.get("appended"):
                return str(res.get("chain_id"))
            warn("rlvr.chain_env.mint",
                 f"{claim}: chain mint refused ({res.get('reason')})")
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("rlvr.chain_env.mint",
                 f"{claim}: {type(exc).__name__}: {exc}")
        return f"ce-{uuid.uuid4().hex[:8]}"

    def _abort_dispatch(self, claim: str) -> None:
        """The dispatch unwind on a failed act: the reject face inverts
        the journalled commit (register/stash/anchor) and clears the
        journal, so the claim returns to the dispatchable set and a
        same-process re-dispatch is not refused as intent-in-flight.
        Fail-open."""
        try:
            import claims_store
            res = claims_store.abort_dispatch(self.ws, claim,
                                              actor="chain-env")
            if not res.ok:
                warn("rlvr.chain_env.abort",
                     f"{claim}: abort_dispatch refused ({res.reason})")
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("rlvr.chain_env.abort",
                 f"{claim}: {type(exc).__name__}: {exc}")

    def _close_chain(self, chain_id: str, terminal: str) -> None:
        try:
            from rlvr import rollout_chain as rc
            rc.close(self.ws, chain_id, terminal)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("rlvr.chain_env.close",
                 f"{chain_id}: {type(exc).__name__}: {exc}")

    def _register_status(self, claim: str) -> str:
        try:
            import yaml
            doc = yaml.safe_load((self.ws / "claim-register.yaml")
                                 .read_text(encoding="utf-8")) or {}
        except (OSError, ValueError, yaml.YAMLError):
            return ""
        for row in (doc.get("claims") or []):
            if isinstance(row, dict) \
                    and str(row.get("id") or "") == claim:
                return str(row.get("status") or "")
        return ""

    def _redteam_word(self, claim: str) -> str:
        """The redteam record's oracle face: CONFIRMED-class -> pass,
        REFUTED-class -> fail, anything else -> no decisive verdict."""
        try:
            import verifier_integrity as vi
            rel = f"runs/verify-redteam-{claim}.md"
            if not (self.ws / rel).is_file():
                return ""
            _passed, word, _detail = vi.resolve_verification(
                self.ws, claim, rel)
            if word in vi.PASS_VERDICTS:
                return "pass"
            if word in vi.FAIL_VERDICTS:
                return "fail"
            return ""
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            warn("rlvr.chain_env.redteam_word",
                 f"{claim}: {type(exc).__name__}: {exc}")
            return ""


def main(argv: list[str] | None = None) -> int:
    del argv  # no CLI yet: the loop wires the class directly
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
