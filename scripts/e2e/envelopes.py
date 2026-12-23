# -*- coding: utf-8 -*-
"""e2e.envelopes — the ONE v2 action-tuple emitter face for the e2e
dispatch paths.

The bench dispatch ledger showed lawful emitter paths shipping envelopes
without the v2 action fields. The reader keeps v1 parseable for
historical replay; every EMITTER path (worker / verifier / redteam /
distill / expand) declares all four fields here, in one place, so the
``envelope_v1_shape`` defect cannot be produced again.
"""
from __future__ import annotations

#: the synthetic-sample opt-out the e2e harness declares on v2 envelopes
READ_TARGETS_OPT_OUT = (
    "none (reasoning: e2e checkpoint harness - synthetic sample, no repo "
    "coordinate)")


def _v2_envelope(claim: str, *, agent: str, action_type: str,
                 context_recipe: str, verification_mode: str,
                 tools: list[str] | None = None, control: str = "continue",
                 extra: dict | None = None) -> dict:
    """The ONE v2 emitter face for the e2e dispatch requests."""
    envelope = {
        "version": 2, "claim": claim, "tier": 1, "agent": agent,
        "action_type": action_type,
        "context_recipe": context_recipe,
        "verification_mode": verification_mode,
        "control": control,
    }
    if tools is not None:
        envelope["tools"] = list(tools)
    if extra:
        envelope.update(extra)
    return envelope


def _worker_envelope(claim: str, method_family: str = "") -> dict:
    envelope = _v2_envelope(
        claim, agent="kunglao-worker", action_type="dispatch",
        context_recipe="facts_snapshot", verification_mode="none",
        tools=["grep", "python3"],
        extra={"read_targets": READ_TARGETS_OPT_OUT})
    if method_family:
        envelope["method_family"] = method_family
    return envelope


def _verifier_envelope(claim: str) -> dict:
    return _v2_envelope(
        claim, agent="kunglao-verifier", action_type="verify",
        context_recipe="facts_snapshot", verification_mode="replay_probe",
        tools=["Read", "Grep", "Write"],
        extra={"read_targets": READ_TARGETS_OPT_OUT})


def _redteam_envelope(claim: str) -> dict:
    return _v2_envelope(
        claim, agent="kunglao-redteam", action_type="verify",
        context_recipe="facts_snapshot", verification_mode="red_team",
        tools=["Read", "Grep", "Write"],
        extra={"read_targets": READ_TARGETS_OPT_OUT})


def _distill_envelope(attempt: str) -> dict:
    return _v2_envelope(
        f"distill-{attempt}", agent="kunglao-distill",
        action_type="distill-online", context_recipe="full_recall",
        verification_mode="none",
        tools=["Read", "Grep", "Glob", "Bash", "WebSearch"])


def _expand_envelope() -> dict:
    return _v2_envelope(
        "EXPANSION", agent="kunglao-worker", action_type="expand",
        context_recipe="facts_snapshot", verification_mode="none",
        extra={"read_targets": READ_TARGETS_OPT_OUT})
