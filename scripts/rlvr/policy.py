#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/policy.py — THE agent policy: one Beta posterior, one update
rule, one seedable draw.

The policy layer over the single posterior store (rlvr.q_cells):

  - ``sample(state)``  draws ``theta ~ Beta(a, b)`` per candidate with
    ``a = alpha + kappa·p_llm_mean, b = beta + kappa·(1 − p_llm_mean)``
    (the sampled-argmax law the envelope draw already runs — the LLM
    support prior enters as pseudo-observations at its normalised mean
    and fades with the data-gated credit authority) and takes the
    argmax; ties resolve name-ascending. The policy holds its OWN
    ``random.Random`` — a fixed seed replays the identical draw
    sequence and no read face can move it (read-only operations never
    advance or rewrite the sampler).
  - ``observe(steps)``  the ONLY update path: one append per settled
    step reward through ``q_cells.observe_step_reward`` (one row = one
    step reward: scenario key, arm key, signed r_step, measured cost).
    The update rule itself lives on the READ face (the single fold
    banks p = (r+1)/3 mapped mass, γ-recency weighted) — no advantage
    or EMA-baseline transform: the scenario key supplies the
    granularity, the γ weight supplies the nonstationarity, and the
    ledger stores the measured reward, never a policy-internal one.
  - the receipt: every workspace-backed ``sample`` appends the FULL
    selection receipt (decision_id, seed, code version, per-candidate
    alpha/beta/theta/probability) to the decision ledger
    (``policy-decision-receipt/1`` in the telemetry family) so a
    settlement can join by ``decision_id``. The alpha/beta numbers are
    ledger-only: they never enter a prompt — the receipt is the belief
    record, the worker brief carries only the decision.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Iterable, Mapping

if __package__ in (None, ""):
    # direct-path execution: the package parent (scripts/) is NOT on
    # sys.path — insert it BEFORE the sibling imports (the q_cells
    # precedent)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import warn  # canonical warn: ONE implementation

from rlvr import consolidated_ledger as _cl  # the ledger append face
from rlvr import learning_seal as _seal  # every ledger row seals
from rlvr import q_cells  # the single posterior store

RECEIPT_SCHEMA = "policy-decision-receipt/1"


def _code_version() -> str:
    """The receipt's code version (the join key's provenance stamp)."""
    try:
        import template_version  # noqa: PLC0415 — scripts-top leaf
        return str(template_version.read_skill_version())
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        warn("rlvr.policy.code_version",
             f"{type(exc).__name__}: {exc}")
        return "unknown"


class Policy:
    """The Beta posterior policy over (scenario signature, arm family).

    ``ws`` (a workspace path) or ``store`` (any ``QCellStore``) backs
    the posterior; ``seed`` pins the policy's OWN ``random.Random``
    (deterministic replay, immune to read faces and to the workspace's
    continuous decision stream); ``gamma`` selects the read schedule
    (None = the shipped adaptive DTS default).
    """

    def __init__(self, ws=None, *, store=None, seed: int | None = None,
                 gamma=None, rng: random.Random | None = None) -> None:
        if store is not None:
            self._store = store
        elif ws is not None:
            self._store = q_cells.JSONLQStore(ws)
        else:
            self._store = q_cells.InMemoryStore()
        self._rng = rng if rng is not None else random.Random(seed)
        self._seed = seed
        self._gamma = gamma

    @property
    def store(self):
        return self._store

    def sample(self, state, *, candidates=None,
               arm_context: Mapping | None = None,
               decision_id: str | None = None,
               features: Mapping | None = None,
               feature_table=None) -> dict:
        """One sampled-argmax draw over the candidate arms at ``state``
        (the scenario signature — a 12-hex hash or a snapshot dict).

        ``candidates``: an arm-token sequence (uniform support prior) or
        a ``{token: p_llm}`` mapping. None = the OPEN candidate support
        (registered families ∪ arms observed in q_cells ∪ arms declared
        by the running rollout) with a uniform prior — the vocabulary is
        open, a rollout can introduce a new strategy arm.

        A workspace-backed draw REQUIRES ``decision_id`` (the receipt's
        join key — a settlement correlates by it; a caller bug fails
        fast). The receipt rides the returned dict
        (``decision_id``/``receipt_appended``) and — workspace-backed —
        appends whole into the decision ledger."""
        root = getattr(self._store, "root", None)
        ws_backed = root is not None
        if ws_backed and not str(decision_id or "").strip():
            raise ValueError(
                "rlvr.policy.sample: a workspace-backed draw requires a "
                "decision_id (the receipt's settlement join key)")
        if candidates is None:
            from method_families import candidate_support  # noqa: PLC0415
            support = candidate_support(root)
            if not support:
                raise ValueError(
                    "rlvr.policy.sample: the candidate support is empty "
                    "(no registered families, no observed arms, no "
                    "declared arms)")
            prior = {arm: 1.0 for arm in sorted(support)}
        else:
            prior = self._normalize(candidates)
        receipt = q_cells.sample_method_family(
            state, prior, self._store, rng=self._rng, gamma=self._gamma,
            features=features, feature_table=feature_table,
            arm_context=dict(arm_context) if arm_context else None)
        receipt["decision_id"] = str(decision_id) if decision_id else None
        receipt["seed"] = self._seed
        receipt["receipt_appended"] = False
        if ws_backed:
            receipt["receipt_appended"] = self._append_receipt(root, receipt)
        return receipt

    def observe(self, steps: Iterable[Mapping]) -> list[dict]:
        """THE ONLY update path: append one settled step-reward row per
        step through ``q_cells.observe_step_reward``. Each step mapping
        must carry ``signature_hash`` (the scenario key the step settled
        at), ``arm_key`` and ``r_step`` (the signed reward rail [-1, 2]);
        ``cost`` rides when supplied. Malformed steps fail fast — the
        caller owns its own telemetry cage."""
        root = getattr(self._store, "root", None)
        if root is None:
            raise ValueError(
                "rlvr.policy.observe: the store must be workspace-backed "
                "(the ledger is the posterior's only substrate)")
        out = []
        for step in steps:
            if not isinstance(step, Mapping):
                raise ValueError(
                    f"rlvr.policy.observe: each step must be a mapping, "
                    f"got {type(step).__name__}")
            missing = [k for k in ("signature_hash", "arm_key", "r_step")
                       if step.get(k) is None]
            if missing:
                raise ValueError(
                    f"rlvr.policy.observe: step is missing {missing} — "
                    f"keys {sorted(step)}")
            out.append(q_cells.observe_step_reward(
                root, str(step["signature_hash"]), str(step["arm_key"]),
                step["r_step"], step.get("cost"),
                dispatch_id=(str(step["dispatch_id"])
                             if step.get("dispatch_id") else None),
                claim=(str(step["claim"]) if step.get("claim") else None),
                agent=(str(step["agent"]) if step.get("agent") else None)))
        return out

    @staticmethod
    def _normalize(candidates) -> dict[str, float]:
        """Arm tokens -> a prior mapping (uniform for a sequence,
        validated floats for a mapping); same canonical token merges to
        one arm."""
        if isinstance(candidates, Mapping):
            items = list(candidates.items())
        else:
            items = [(str(token), 1.0) for token in candidates]
        prior: dict[str, float] = {}
        for arm, p in items:
            token = str(arm).strip()
            if not token:
                raise ValueError(
                    "rlvr.policy.sample: candidate arms must be "
                    "non-empty tokens")
            if isinstance(p, bool) or not isinstance(p, (int, float)) \
                    or float(p) != float(p) or float(p) < 0.0:
                raise ValueError(
                    f"rlvr.policy.sample: P_LLM({token}) must be a "
                    f"non-negative finite number, got {p!r}")
            prior[token] = float(p)
        if not prior:
            raise ValueError("rlvr.policy.sample: candidates is empty")
        if sum(prior.values()) <= 0.0:
            raise ValueError(
                "rlvr.policy.sample: at least one candidate must carry "
                "P_LLM > 0")
        return prior

    def _append_receipt(self, root, receipt: Mapping) -> bool:
        """Append the FULL selection receipt into the decision ledger
        (the telemetry family — decision-side audit, never a posterior
        row). Fail-open: a receipt the ledger cannot take is one
        rate-limited warn, never a broken draw."""
        try:
            row = {
                "schema": RECEIPT_SCHEMA,
                "decision_id": str(receipt.get("decision_id") or ""),
                "seed": self._seed,
                "code_version": _code_version(),
                "signature_hash": receipt.get("signature_hash"),
                "family": receipt.get("family"),
                "gamma": receipt.get("gamma"),
                "candidates": dict(receipt.get("candidates") or {}),
            }
            row = _seal.sign_row(row)
            return bool(_cl.append(root, "telemetry", row))
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("rlvr.policy.receipt",
                 f"{type(exc).__name__}: {exc}")
            return False


def main(argv: list[str] | None = None) -> int:
    del argv  # no CLI yet: the loop wires the class directly
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
