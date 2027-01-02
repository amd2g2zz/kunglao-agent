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

import math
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
        ``cost`` rides when supplied, else the measured
        ``cost_tokens``/``cost_seconds`` price through the reward
        formula's normalisers. Malformed steps fail fast — the caller
        owns its own telemetry cage.

        A step the settlement gate already priced (the environment's
        returned steps carry ``step_id`` and ``appended``) is a no-op —
        one step id books exactly one row, so the four-step loop may
        observe the environment's steps without double-counting."""
        root = getattr(self._store, "root", None)
        if root is None:
            raise ValueError(
                "rlvr.policy.observe: the store must be workspace-backed "
                "(the ledger is the posterior's only substrate)")
        booked = self._booked_step_ids(root)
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
            sid = str(step.get("step_id") or step.get("dispatch_id") or "")
            if bool(step.get("appended")) or sid in booked:
                out.append({"appended": False, "duplicate": True,
                            "step_id": sid})
                continue
            out.append(q_cells.observe_step_reward(
                root, str(step["signature_hash"]), str(step["arm_key"]),
                step["r_step"], self._step_cost(step),
                dispatch_id=(str(step["dispatch_id"])
                             if step.get("dispatch_id") else None),
                claim=(str(step["claim"]) if step.get("claim") else None),
                agent=(str(step["agent"]) if step.get("agent") else None)))
        return out

    @staticmethod
    def _step_cost(step: Mapping):
        """The measured step cost: the explicit ``cost`` when supplied,
        else the token/seconds pair priced through the reward formula's
        normalisers; None when the step carries neither."""
        cost = step.get("cost")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool):
            return cost
        tokens = step.get("cost_tokens")
        seconds = step.get("cost_seconds")
        if not isinstance(tokens, (int, float)) or isinstance(tokens, bool):
            tokens = None
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            seconds = None
        if tokens is None and seconds is None:
            return None
        from rlvr import reward_signal as _rs  # noqa: PLC0415 — lazy leaf
        return round(float(tokens or 0.0) / _rs.COST_TOKENS_NORM
                     + float(seconds or 0.0) / _rs.COST_SECONDS_NORM, 6)

    @staticmethod
    def _booked_step_ids(root) -> set[str]:
        """The step ids already carrying a step-reward row in the ledger
        (the one-row-per-step identity). Fail-open: an unreadable ledger
        reads as empty (the append face still refuses on write)."""
        try:
            rows = _cl.read(root, "experience")
        except (OSError, ValueError):
            return set()
        return {str(r.get("dispatch_id") or "") for r in rows
                if isinstance(r, dict)
                and str(r.get("credit_kind") or "")
                == q_cells.CREDIT_KIND_STEP_REWARD
                and r.get("dispatch_id")}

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


class PolicyStore:
    """The compose seam over the single posterior store: the learned
    context layer reads the SAME faces the draw reads. ``decayed_weight``
    is the γ ladder over the settled stream (input order, the shipped
    default schedule; ``weight_i = Π_{k>i} γ_k`` — no peeking, each row
    is decayed once per LATER row, at THAT row's event γ); ``cell_count``
    is the q-cell rows at one signature (credit-amendment rows
    excluded — a correction is not a new observation). One instance per
    decision event: the ladder caches per instance, so a long-lived
    instance would serve stale weights after settlements land — compose
    constructs a fresh store per decision exactly for this."""

    def __init__(self, ws) -> None:
        self.ws = Path(ws)
        self._weights: dict[str, float] | None = None

    def decayed_weight(self, row_id: str) -> float:
        """γ-decayed weight of one settled backing row (unit weight for
        rows outside the settled stream)."""
        if self._weights is None:
            self._weights = self._decayed_weights()
        return float(self._weights.get(str(row_id), 1.0))

    def cell_count(self, state_fingerprint: str) -> int | None:
        """Q-cell rows at this signature; None while the spine has no
        data at all (compose falls back to the settled-ledger total)."""
        qstore = q_cells.default_store(self.ws)
        rows = _seal.trusted_rows(qstore.observations(),
                                  op="policy.cell_count")
        if not rows:
            return None
        fp = str(state_fingerprint)
        return sum(1 for row in rows
                   if isinstance(row, dict)
                   and str(row.get("signature_hash") or "") == fp
                   and str(row.get("credit_kind") or "")
                   != "credit_amendment")

    def _decayed_weights(self) -> dict[str, float]:
        """The γ ladder over the settled stream, keyed by rollout id.
        Only rows on the bounded [0,1] reward rail feed the outcome EMA:
        a provenance sum or a signed ΔV is not an outcome in [0,1], so
        those rows are excluded from the ladder — never silently
        clamped into a maximum reward."""
        from rlvr import ledger as rl  # noqa: PLC0415 — the settled face
        from rlvr import posteriors as dts  # noqa: PLC0415 — the γ face
        rows: list[dict] = []
        gammas: list[float] = []
        schedule = dts.default_schedule()
        for row in rl.settled(self.ws):
            rail = rl.reward_rail_of(row)
            if rail != rl.REWARD_RAIL_BOUNDED:
                continue
            rows.append(row)
            gammas.append(schedule.gamma())
            schedule.observe(_settled_outcome(row))
        weights: dict[str, float] = {}
        w = 1.0
        for i in range(len(rows) - 1, -1, -1):
            rid = str(rows[i].get("rollout_id") or "")
            weights[rid] = w
            if i > 0:
                w *= gammas[i]
        return weights


def _settled_outcome(row: dict) -> float:
    """One BOUNDED-rail settled row's outcome for the schedule's EMA
    face: the settled reward clamped into [0, 1] (unparseable rewards
    fold as the neutral 0.5). Callers filter by the ledger's
    ``reward_rail_of`` first — non-bounded rows never reach here."""
    try:
        reward = float((row.get("settlement") or {}).get("reward"))
    except (TypeError, ValueError):
        return 0.5
    return max(0.0, min(1.0, reward))


def method_constraint_violation(ws, family: str) -> str | None:
    """The one draw-authorization face: ``dynamic-trace`` requires an
    explicit task_spec grant (``constraints.dynamic_re: allowed``);
    unknown authorization degrades to a violation only when support
    material exists (a day-one workspace has drawn nothing yet — there
    is nothing to authorize)."""
    import yaml  # noqa: PLC0415

    if family != "dynamic-trace":
        return None
    unknown = _support_material_present(ws)
    try:
        spec = yaml.safe_load((Path(ws) / "task_spec.yaml").read_text(
            encoding="utf-8"))
    except (OSError, UnicodeError, TypeError, yaml.YAMLError):
        return ("dynamic_re authorization unknown: task_spec unreadable"
                if unknown else None)
    constraints = spec.get("constraints") if isinstance(spec, dict) else None
    if not isinstance(constraints, dict):
        return ("dynamic_re authorization unknown: constraints missing"
                if unknown else None)
    permission = str(constraints.get("dynamic_re") or "").strip().lower()
    if permission == "forbidden":
        return "task_spec forbids dynamic_re"
    return ("dynamic_re authorization unknown"
            if unknown and permission != "allowed" else None)


def _support_material_present(ws) -> bool:
    """Recorded but invalid/withdrawn evidence must not enable a
    fallback."""
    from rlvr import priors  # noqa: PLC0415
    import method_families  # noqa: PLC0415

    if (Path(ws) / priors.SUPPORT_MODE_REL).exists():
        return True
    return any((Path(ws) / rel).exists() for rel in (
        priors.SEED_REL, method_families.DISCOVERED_REL))


#: the flat-scheduler receipt token (the explicit flat-draw face the
#: eval/harness ablations pass directly — no env switch)
SCHEDULER_UNIFORM = "uniform"


def _method_shares(candidates: dict) -> dict[str, float]:
    """The law's per-family selection probability on this draw: the
    receipt's exact selection_probability values (normalized) when every
    candidate carries one, else the weight share; {} when neither is a
    usable support."""
    weights: dict[str, float] = {}
    for family, candidate in candidates.items():
        weight = candidate.get("weight") if isinstance(candidate, dict) else None
        if (isinstance(weight, bool) or not isinstance(weight, (int, float))
                or not math.isfinite(weight) or weight <= 0):
            weights = {}
            break
        weights[family] = float(weight)
    law: dict[str, float] = {}
    for family, candidate in candidates.items():
        prob = (candidate.get("selection_probability")
                if isinstance(candidate, dict) else None)
        if (isinstance(prob, bool) or not isinstance(prob, (int, float))
                or not math.isfinite(prob) or prob < 0.0 or prob > 1.0):
            law = {}
            break
        law[family] = float(prob)
    law_total = sum(law.values())
    if law and len(law) == len(candidates) and law_total > 0.0:
        return {family: prob / law_total for family, prob in law.items()}
    total = sum(weights.values())
    if weights and total > 0.0 and math.isfinite(total):
        return {family: weight / total for family, weight in weights.items()}
    return {}


def method_decision(receipt: dict, declared: str | None) -> dict:
    """Project one draw and the actual choice into a dispatch record.

    An automatic adoption stamps the sampler's exact selection
    probability (else the weight share) — the ``selection_law_exact``
    token; declared and overridden rows and the flat scheduler arm stay
    on the honest unknown face."""
    sampled = str(receipt.get("family") or "").strip() or None
    actual = declared or sampled
    candidates = receipt.get("candidates") or {}
    sources = receipt.get("candidate_sources") or {}
    shares = _method_shares(candidates)
    deviates = bool(declared and sampled and declared != sampled)
    cond_weight = (shares.get(sampled, 0.0)
                   if shares and sampled else None)
    method_source = ("override" if deviates else "declared" if declared
                     else "sampled-adoption" if sampled else None)
    exact_law = (method_source == "sampled-adoption"
                 and receipt.get("scheduler") != SCHEDULER_UNIFORM
                 and bool(cond_weight))
    return {
        "actual_method_family": actual,
        "method_source": method_source,
        "sampled_family": sampled,
        "propensity": cond_weight if exact_law else None,
        "probability_source": ("selection_law_exact" if exact_law
                               else "unknown"),
        "conditional_sampler_weight": (shares.get(actual, 0.0)
                                       if shares else None),
        "sampled_conditional_weight": cond_weight,
        "supported": actual in sources,
        "candidates": candidates,
        "candidate_sources": sources,
        "prior_source": receipt.get("prior_source"),
        "deviates": deviates,
        "sampled_propensity": None,
    }


def main(argv: list[str] | None = None) -> int:
    del argv  # no CLI yet: the loop wires the class directly
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
