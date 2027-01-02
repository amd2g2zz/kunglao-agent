# -*- coding: utf-8 -*-
"""rlvr/agent_runner.py — THE headless agent spawn (``claude -p``).

One module owns the subprocess boundary every role dispatch goes
through: the prompt rides a file, the child runs IN the workspace (the
agent must read/write the claim register, facts and target material —
never in the repo), the JSON output parses into an ``AgentRunResult``
(result text, session id, cost, timing), and the hard timeout comes
back as ``ok=False, timed_out=True`` — recorded, never retried by the
runner (the caller's cage owns containment).

Extracted from ``scripts/e2e/llm_faces.py`` (the e2e runner keeps its
thin wrapper: audit emission + the act vocabulary) so the environment
and the e2e faces share ONE spawn implementation. Zero policy and zero
ledger writes here: the runner executes a prompt and reports facts.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

import runtime_switches

#: the default tool rack for a dispatch act (byte-compatible with the
#: pre-extraction history); a role brief may name its own rack verbatim
DEFAULT_RACK = ("Read", "Write", "Edit", "Bash", "Grep", "Glob")

#: the read-mostly rack the settle/verdict roles run under
READER_RACK = ("Read", "Write", "Grep", "Glob")

#: the runtime-switch default (the same registry the e2e act timeout
#: reads); invalid or non-positive values resolve to the declared default
_ACT_TIMEOUT_SWITCH = "KUNGLAO_E2E_ACT_TIMEOUT_S"


def default_timeout_s() -> int:
    """The act timeout, parsed by the runtime-switch registry."""
    try:
        declared = runtime_switches.SWITCHES[_ACT_TIMEOUT_SWITCH]
        value = runtime_switches.get_int(declared.name)
        return value if value > 0 else declared.default
    except (KeyError, ValueError, TypeError):
        return 600


@runtime_checkable
class RunnerProtocol(Protocol):
    """The role-act seam ChainEnvironment codes against (duck-typed).

    Three backends satisfy it:
      - PRODUCTION: ``CCDispatchRunner`` — the Claude Code Agent-tool
        dispatch face (kunglao-worker subagent), a thin adapter over the
        existing dispatch machinery; no new spawn path.
      - BENCH/EVAL: ``AgentRunner`` — the headless ``claude -p`` spawn
        (the eval/bench backend where no CC session exists to dispatch
        subagents through).
      - TESTS: a deterministic mock runner.

    ``run`` returns a mapping with at least ``ok`` (bool), ``rc`` (int),
    ``session_id`` (str), ``result_text`` (str), ``cost_tokens`` /
    ``cost_seconds`` (floats) and ``timed_out`` (bool).
    """

    def run(self, *, prompt: str, workspace: Path,
            timeout_s: int | None = None, role: str = "",
            claim: str = "", family: str = "", step_id: str = "") -> dict:
        """Execute one role act; never raises into the environment."""
        ...


@dataclass(frozen=True)
class AgentRunResult:
    """One dispatched role act's facts — no judgment, no retry."""

    rc: int
    ok: bool
    session_id: str
    result_text: str
    timed_out: bool
    duration_ms: int
    cost_tokens: float = 0.0
    cost_seconds: float = 0.0
    stdout_tail: str = ""
    stderr_tail: str = ""
    blocked: bool = False
    detail: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """The mapping face the environment records into the chain state."""
        return {"rc": self.rc, "ok": self.ok,
                "session_id": self.session_id,
                "result_text": self.result_text[:400],
                "timed_out": self.timed_out,
                "duration_ms": self.duration_ms,
                "cost_tokens": self.cost_tokens,
                "cost_seconds": self.cost_seconds}

    def status(self) -> str:
        """The e2e act vocabulary (DISPATCHED/BLOCKED/TIMEOUT/ERROR) —
        word-boundary case-insensitive blocked scan (``Blocked:`` parses,
        ``unblocked`` does not)."""
        if self.ok and self.blocked:
            return "BLOCKED"
        if self.timed_out:
            return "TIMEOUT"
        if self.ok:
            return "DISPATCHED"
        return "ERROR"


def _blocked_scan(text: str) -> bool:
    return bool(re.search(r"\bblocked\b", str(text or ""), re.IGNORECASE))


class AgentRunner:
    """The BENCH/EVAL runner backend: the ``claude -p`` spawn —
    workspace cwd, prompt file, JSON parse, hard timeout. Implements
    ``RunnerProtocol``; the production binding is ``CCDispatchRunner``
    (the CC Agent-tool dispatch face). The subprocess call is the one
    boundary — tests inject a runner double, never a live spawn."""

    def __init__(self, *, timeout_s: int | None = None,
                 allowed_tools: tuple[str, ...] = DEFAULT_RACK) -> None:
        self.timeout_s = int(timeout_s) if timeout_s else default_timeout_s()
        self.allowed_tools = tuple(allowed_tools) or DEFAULT_RACK

    def build_command(self, prompt: str) -> list[str]:
        """The spawn command: prompt body inline, JSON output, tool rack."""
        return ["claude", "-p", str(prompt), "--output-format", "json",
                "--allowedTools", ",".join(self.allowed_tools)]

    def run(self, *, prompt: str, workspace: Path,
            timeout_s: int | None = None, role: str = "",
            claim: str = "", family: str = "", step_id: str = ""
            ) -> AgentRunResult:
        """Execute one role act IN the workspace. A spawn that cannot
        start is ``ok=False`` with the reason on stderr — the caller's
        cage owns containment; the runner never raises into the
        environment. The role context (role/claim/family/step_id) rides
        the result's detail dict — audit facts, never policy."""
        timeout = int(timeout_s) if timeout_s else self.timeout_s
        ws = Path(workspace)
        started = time.monotonic()
        try:
            proc = subprocess.run(
                self.build_command(prompt), cwd=str(ws),
                capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired as exc:
            tail = f"{(exc.stdout or '')[-400:]}" if exc.stdout else ""
            return AgentRunResult(
                rc=-1, ok=False, session_id="", result_text=tail,
                timed_out=True, duration_ms=int((time.monotonic()
                                                 - started) * 1000),
                stderr_tail=f"TIMEOUT after {timeout}s",
                detail={"role": role, "claim": claim, "family": family,
                        "step_id": step_id})
        except OSError as exc:
            return AgentRunResult(
                rc=-1, ok=False, session_id="", result_text="",
                timed_out=False, duration_ms=int((time.monotonic()
                                                  - started) * 1000),
                stderr_tail=f"OSERROR {type(exc).__name__}: {exc}",
                detail={"role": role, "claim": claim, "family": family,
                        "step_id": step_id})
        doc = self._parse(outcome_rc=proc.returncode, stdout=proc.stdout)
        return AgentRunResult(
            rc=proc.returncode, ok=proc.returncode == 0,
            session_id=str(doc.get("session_id") or ""),
            result_text=str(doc.get("result") or ""),
            timed_out=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            cost_tokens=self._tokens(doc),
            cost_seconds=round(
                float(doc.get("duration_ms") or 0.0) / 1000.0, 3),
            stdout_tail=proc.stdout[-400:],
            stderr_tail=proc.stderr[-400:],
            blocked=_blocked_scan(doc.get("result")),
            detail={"cost_usd": doc.get("total_cost_usd"), "role": role,
                    "claim": claim, "family": family, "step_id": step_id})

    @staticmethod
    def _parse(outcome_rc: int, stdout: str) -> dict:
        """The claude -p JSON doc; unparseable output parses as {} (rc
        still carries the spawn truth)."""
        del outcome_rc
        try:
            doc = json.loads(stdout) if stdout.strip() else {}
        except ValueError:
            return {}
        return doc if isinstance(doc, dict) else {}

    @staticmethod
    def _tokens(doc: dict) -> float:
        usage = doc.get("usage")
        if not isinstance(usage, dict):
            return 0.0
        total = 0.0
        for k in ("input_tokens", "output_tokens"):
            v = usage.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                total += float(v)
        return total



class CCDispatchRunner:
    """The PRODUCTION runner backend: a thin adapter over the EXISTING
    CC Agent-tool dispatch face. The orchestrator (the CC host session)
    dispatches the kunglao-worker subagent through the Agent tool with
    the dispatch envelope; this adapter runs the real dispatch
    transaction (claims_store begin/commit + the q-cell dispatch row —
    the same faces worker_budget_sinks and the loop's dispatch producer
    drive) and hands the envelope to the host. NO spawn path of its own:
    the role act itself is carried by the CC host session, so the
    outcome reports the async handoff (``ok=True`` with
    ``dispatched_async=True``) and the workspace artifacts are the
    role's deliverables when the environment reads them back.

    ``carries_dispatch = True``: this backend IS the dispatch — the
    environment's own transaction stands down when the runner carries
    it (one dispatch per chain, never two)."""
    carries_dispatch = True

    def __init__(self) -> None:
        # one dispatch per claim: the chain's ROLLOUT act runs the real
        # transaction; the VERIFY/SETTLE acts of the same chain-step are
        # continuation handoffs (no fresh txn — one dispatch, never two)
        self._dispatched: set[str] = set()

    @staticmethod
    def _txn(workspace: Path, claim: str, prompt: str, family: str):
        """The real dispatch transaction (claims_store journal + commit;
        commit_dispatch parks the launch stash itself). Returns
        (commit, None) or (None, failure-reason)."""
        try:
            import claims_store
            intent = claims_store.begin_dispatch(
                workspace, claim, actor="chain-env", tier=1,
                prompt=prompt, method_family=family,
                branch_budget={"wall_s": 3600, "retries": 1})
            if not intent.ok:
                return None, str(intent.reason)
            commit = claims_store.commit_dispatch(workspace, claim)
            if not commit.ok:
                return None, str(commit.reason)
            return commit, None
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            return None, f"{type(exc).__name__}: {exc}"

    def run(self, *, prompt: str, workspace: Path,
            timeout_s: int | None = None, role: str = "",
            claim: str = "", family: str = "", step_id: str = ""
            ) -> dict:
        if claim in self._dispatched:
            # the continuation handoff (the same dispatch, later role)
            return {"ok": True, "rc": 0, "session_id": "",
                    "result_text": prompt, "cost_tokens": 0.0,
                    "cost_seconds": 0.0, "timed_out": False,
                    "dispatched_async": True}
        started = time.monotonic()
        commit, failure = self._txn(workspace, claim, prompt, family)
        if failure is not None:
            return {"ok": False, "rc": 1, "session_id": "",
                    "result_text": failure,
                    "cost_tokens": 0.0, "cost_seconds": 0.0,
                    "timed_out": False}
        # the ALLOW-tail face (the same envelope-declaration worker_
        # budget_sinks drives at the real dispatch): the q-cell dispatch
        # observation keys the settle face's arm join
        try:
            from rlvr import q_cells as _qc
            meta = {"method_family": family, "action_type": "dispatch",
                    "tier": 1}
            _qc.record_dispatch_observation(
                workspace, prompt, envelope_meta=meta, claim=claim,
                dispatch_id=commit.journal_id)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # telemetry, never the dispatch
            from kunglao_log import warn as _warn
            _warn("agent_runner.cc_dispatch",
                  f"{claim}: dispatch row {type(exc).__name__}: {exc}")
        self._dispatched.add(str(claim))
        return {"ok": True, "rc": 0, "session_id": "",
                "result_text": prompt, "cost_tokens": 0.0,
                "cost_seconds": round((time.monotonic() - started), 3),
                "timed_out": False, "dispatched_async": True,
                "journal_id": str(commit.journal_id)}
