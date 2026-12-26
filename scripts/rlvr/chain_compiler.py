# -*- coding: utf-8 -*-
"""rlvr/chain_compiler.py — the typed actionType chain compiler.

One chain plan is compiled from the task-open decision into
``chain-plan/1``:

  * typed steps — every step action is a member of the
    ``action_space.ACTIONS`` vocabulary (the operator steps draw from
    the claim category's operator metadata plus ``orchestration.distill``
    — distill is thereby choosable; ``orchestration.dispatch`` opens the
    chain, ``orchestration.verify`` checks it, ``orchestration.close_loop``
    closes it). No natural-language step prose, no hardcoded lifecycle
    tuple: the typed sequence is drawn per decision;
  * per-step method combos — every step carries its own
    ``method_combo`` (family tokens; anonymous until repeated success —
    the skill-merge axiom: this compiler never registers a name). The
    dispatch step keeps the decision's sampled family as its combo; the
    later steps draw their OWN combos from the candidate support, so the
    chain is never bound to one family;
  * the single-track dispatch envelope — the dispatch step's ``envelope``
    IS the ``dispatch_context.build_dispatch_context`` output (the s0a
    observability trio — fact_digest / trajectory_index / prior_notes —
    bounded at the s0a constants 12 / 60 / 4) merged with the dispatch
    action-tuple fields (version / action_type / context_recipe /
    verification_mode / control) and the sampled route / skill arm. The
    coordinates block (``read_targets``) is the authoritative read
    declaration; the recall-side blocks stay in the envelope — the two
    are complementary, never mutually exclusive.
"""
from __future__ import annotations

import hashlib
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

CHAIN_PLAN_SCHEMA = "chain-plan/1"

#: the typed chain's structural actions (vocabulary members)
DISPATCH_ACTION = "orchestration.dispatch"
VERIFY_ACTION = "orchestration.verify"
CLOSE_ACTION = "orchestration.close_loop"
DISTILL_ACTION = "orchestration.distill"
#: the operator-step pool fallback when the claim category declares none
DEFAULT_OPERATOR_ACTIONS = ("operator.observe", "operator.derive")
#: the operator-step length arm (the length-tier axis of the option)
LENGTH_ARMS = (1, 2)
#: the agent the compiled dispatch step targets
WORKER_AGENT = "kunglao-worker"
#: the read-targets fallback rule for the compiler's file-level coordinates
READ_FALLBACK = "exact-or-gap"
#: the opt-out declaration when the context has no coordinates
READ_TARGETS_OPT_OUT = (
    "none (reasoning: no claim coordinates declared in the compiled "
    "context)")
#: the value-model provenance text (the plan's mechanical prior)
VALUE_PROVENANCE = (
    "prior estimate — anchor posterior x negative knowledge x dependency "
    "readiness x evidence strength x budget headroom; refine at "
    "execution, never treat as measured")
VALUE_SOURCES = ("posterior.anchor_cell", "negative_knowledge",
                 "dependencies.ready", "evidence.verified_count",
                 "budget.fraction")


def _now_z() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _combo_families(families) -> tuple[str, ...]:
    """Sorted, de-duplicated method-family tokens of one per-step combo
    (combos stay anonymous token lists until repeated success names a
    family — the skill-merge axiom; nothing here writes the family
    registry)."""
    return tuple(sorted({str(f).strip() for f in (families or ())
                         if str(f).strip()}))


@dataclass(frozen=True)
class TypedStep:
    """One compiled chain step: a typed actionType member (+ the
    per-step method combo, the parameter class and the dependency edge)."""

    seq: int
    action: str
    action_level: str
    cost: float
    expected_value: float
    depends_on: tuple[int, ...]
    method_combo: tuple[str, ...]
    param_class: str
    envelope: dict | None = None

    def to_row(self) -> dict:
        row: dict[str, Any] = {
            "seq": self.seq,
            "action": self.action,
            "action_level": self.action_level,
            "cost": self.cost,
            "expected_value": self.expected_value,
            "depends_on": list(self.depends_on),
            "method_combo": list(self.method_combo),
            "param_class": self.param_class,
        }
        if self.envelope is not None:
            row["envelope"] = self.envelope
        return row


class TypedStepSampler:
    """The typed-sequence draw: operator steps come from the claim
    category's operator metadata plus orchestration.distill, the length
    from the length arm — the sequence is drawn per decision, never a
    hardcoded chain template."""

    STRUCTURAL_ACTIONS = (DISPATCH_ACTION, VERIFY_ACTION, CLOSE_ACTION)

    def __init__(self, rng: random.Random):
        self.rng = rng

    def operator_pool(self, claim_row: Mapping | None) -> list[str]:
        import action_space  # lazy: the vocabulary registry
        row = dict(claim_row or {})
        category = action_space.classify_claim_action(row)
        pool = list(action_space.CATEGORY_OPERATOR_ACTIONS.get(
            category, DEFAULT_OPERATOR_ACTIONS))
        if DISTILL_ACTION not in pool:
            pool.append(DISTILL_ACTION)
        return [a for a in dict.fromkeys(pool)
                if a in action_space.ACTIONS]

    def sequence(self, claim_row: Mapping | None) -> list[str]:
        """The typed action sequence: dispatch -> drawn operator steps
        (distill choosable) -> verify -> close_loop."""
        pool = self.operator_pool(claim_row)
        length = min(int(self.rng.choice(LENGTH_ARMS)), len(pool))
        ops: list[str] = []
        remaining = list(pool)
        for _ in range(length):
            ops.append(remaining.pop(int(self.rng.randrange(len(remaining)))))
        return [DISPATCH_ACTION, *ops, VERIFY_ACTION, CLOSE_ACTION]


class MethodComboSampler:
    """The per-step method-combo draw: each step draws its OWN combo
    from the candidate support (a single family token at this slice —
    the wide cold cell is uniform over the support keys)."""

    def __init__(self, rng: random.Random, support):
        self.rng = rng
        self.support = tuple(sorted({str(f) for f in (support or ())
                                     if str(f)}))

    def draw(self, default_family: str) -> tuple[str, ...]:
        pool = self.support or ((str(default_family),)
                                if str(default_family) else ())
        if not pool:
            raise ValueError("chain_compiler: no family support to draw")
        return (pool[int(self.rng.randrange(len(pool)))],)


class ChainCompiler:
    """Compiles the decision into the typed chain-plan doc."""

    def __init__(self, ws: Path | str, *,
                 rng: random.Random | None = None):
        self.ws = Path(ws)
        self._rng = rng

    # -- public faces -----------------------------------------------------

    def compile(self, plan: Mapping[str, Any], pending_rel: str,
                values: Mapping[str, Any]) -> dict:
        """Compile one ``chain-plan/1`` doc for the decision ``plan``."""
        claim = str(plan.get("claim") or "")
        family = str(plan.get("family") or "")
        route = plan.get("route_arms")
        skill_arm = plan.get("skill_arm")
        rng = self._compile_rng(plan)
        steps = self._steps(rng, self._claim_row(claim), family, route,
                            values)
        envelope = self.dispatch_envelope(plan, route=route,
                                          skill_arm=skill_arm)
        rows: list[dict] = []
        for step in steps:
            if step.seq == 1:
                step = TypedStep(
                    seq=step.seq, action=step.action,
                    action_level=step.action_level, cost=step.cost,
                    expected_value=step.expected_value,
                    depends_on=step.depends_on,
                    method_combo=step.method_combo,
                    param_class=step.param_class, envelope=envelope)
            rows.append(step.to_row())
        doc: dict[str, Any] = {
            "schema": CHAIN_PLAN_SCHEMA,
            "decision_id": str(plan.get("decision_id") or ""),
            "claim": claim,
            "family": family,
            "created_ts": _now_z(),
            "anchor": str(plan.get("signature") or ""),
            "pending_record": pending_rel,
            "decision_context_schema":
                (plan.get("decision_context") or {}).get("schema"),
            "method_binding": "per-step",
            "actions": rows,
            "total_expected_value": round(
                float(values.get("chain_probability") or 0.0)
                * float(values.get("evidence_factor") or 1.0)
                * float(values.get("budget_factor") or 1.0), 4),
            "value_model": {
                "provenance": VALUE_PROVENANCE,
                "sources": list(VALUE_SOURCES),
                **dict(values),
            },
        }
        if isinstance(route, dict) and route:
            doc["route_arms"] = route
        if isinstance(skill_arm, dict) and skill_arm:
            doc["skill_arm"] = skill_arm
        return doc

    def dispatch_envelope(self, plan: Mapping[str, Any], *,
                          route=None, skill_arm=None) -> dict:
        """The single-track dispatch envelope: build_dispatch_context
        output (the s0a trio + slice + recall blocks) merged with the v2
        action-tuple fields and the sampled route / skill arm."""
        claim = str(plan.get("claim") or "")
        family = str(plan.get("family") or "")
        ctx_doc = (plan.get("decision_context")
                   if isinstance(plan.get("decision_context"), dict) else {})
        selection = plan.get("selection") or ctx_doc.get("selection")
        sampler = plan.get("receipt")
        from dispatch_context import build_dispatch_context  # lazy
        ctx = build_dispatch_context(
            ws=self.ws, claim_id=claim, tier=1, tools=[],
            agent_name=WORKER_AGENT, family=family,
            selection=selection if isinstance(selection, dict) else None,
            sampler=sampler if isinstance(sampler, dict) else None)
        env = dict(ctx)
        env.update({
            "version": 2, "claim": claim, "tier": 1,
            "action_type": "dispatch", "control": "continue",
            "chain_action": DISPATCH_ACTION,
            "agent": str(_route_field(route, "agent") or WORKER_AGENT),
            "context_recipe": str(_route_field(route, "context_recipe")
                                  or "facts_snapshot"),
            "verification_mode": str(_route_field(route, "verification_mode")
                                     or "none"),
        })
        for key in ("context_recipe_propensity", "verification_propensity",
                    "recipe_id", "recipe_propensity"):
            value = _route_field(route, key)
            if value is not None:
                env[key] = value
        if isinstance(skill_arm, dict):
            arm = str(skill_arm.get("arm") or "")
            if arm and arm != "none":
                env["skill_arm"] = arm
                if skill_arm.get("propensity") is not None:
                    env["skill_arm_propensity"] = skill_arm["propensity"]
        env["method_family"] = family
        env["read_targets"], env["read_fallback"] = self._read_targets(env)
        if not env["read_fallback"]:
            env.pop("read_fallback", None)
        return env

    # -- internals ---------------------------------------------------------

    def _compile_rng(self, plan: Mapping[str, Any]) -> random.Random:
        """The compile rng: an injected rng wins; an explicit decision
        seed (``decision_seed`` or the selection receipt's ``seed``) pins
        the draw domain-separated from the selection draw; otherwise the
        decision identity seeds it."""
        if self._rng is not None:
            return self._rng
        selection = plan.get("selection")
        seed = plan.get("decision_seed")
        if seed is None and isinstance(selection, dict):
            seed = selection.get("seed")
        if seed is not None:
            material = f"chain-compile:{int(seed)}"
            digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            return random.Random(int(digest[:16], 16))
        material = (f"{plan.get('decision_id') or ''}:"
                    f"{plan.get('claim') or ''}:{plan.get('family') or ''}")
        digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
        return random.Random(int(digest[:16], 16))

    def _claim_row(self, claim: str) -> Mapping:
        import yaml  # lazy
        try:
            doc = yaml.safe_load(
                (self.ws / "claim-register.yaml").read_text(
                    encoding="utf-8")) or {}
        except (OSError, ValueError, yaml.YAMLError):
            return {}
        rows = doc.get("claims") if isinstance(doc, dict) else None
        for row in (rows or []):
            if isinstance(row, dict) and str(row.get("id") or "") == claim:
                return row
        return {}

    def _family_support(self, family: str) -> list[str]:
        try:
            from rlvr import priors  # lazy: the intake prior read face
            doc = priors.read_intake_prior(self.ws)
            if isinstance(doc, dict):
                fams = [str(f) for f in (doc.get("families") or {})
                        if str(f)]
                if fams:
                    return sorted(set(fams))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:
            from kunglao_log import warn
            warn("rlvr.chain_compiler.priors", f"{type(exc).__name__}: {exc}")
        return [family] if family else []

    def _spec(self, action: str) -> Mapping[str, Any]:
        import action_space  # lazy: the vocabulary registry
        spec = action_space.ACTIONS.get(action)
        if spec is None:
            raise ValueError(
                f"chain_compiler: action {action!r} is not an "
                "action_space.ACTIONS vocabulary member")
        return {"level": str(spec.level), "cost": float(spec.cost)}

    def _steps(self, rng: random.Random, claim_row: Mapping, family: str,
               route, values: Mapping[str, Any]) -> list[TypedStep]:
        sequence = TypedStepSampler(rng).sequence(claim_row)
        combos = MethodComboSampler(rng, self._family_support(family))
        steps: list[TypedStep] = []
        for seq, action in enumerate(sequence, start=1):
            spec = self._spec(action)
            combo = ((str(family),) if seq == 1
                     else combos.draw(family))
            steps.append(TypedStep(
                seq=seq,
                action=action,
                action_level=str(spec["level"]),
                cost=round(float(spec["cost"]), 4),
                expected_value=round(
                    self._expected_value(action, values), 4),
                depends_on=() if seq == 1 else (seq - 1,),
                method_combo=_combo_families(combo),
                param_class=self._param_class(action, route),
            ))
        return steps

    @staticmethod
    def _expected_value(action: str, values: Mapping[str, Any]) -> float:
        p_chain = float(values.get("chain_probability") or 0.0)
        if action == DISPATCH_ACTION:
            return min(1.0, p_chain
                       * float(values.get("evidence_factor") or 1.0))
        if action == VERIFY_ACTION:
            return min(1.0, float(values.get("posterior_mean") or 0.0)
                       * float(values.get("deps_factor") or 1.0))
        if action == CLOSE_ACTION:
            return min(1.0, p_chain)
        return min(1.0, p_chain)

    @staticmethod
    def _param_class(action: str, route) -> str:
        if action == DISPATCH_ACTION:
            return str(_route_field(route, "context_recipe")
                       or "facts_snapshot")
        if action == DISTILL_ACTION:
            return "distill-budget"
        return "default"

    def _read_targets(self, env: Mapping[str, Any]) -> tuple[Any, str]:
        """The authoritative coordinates block from the signal binding's
        prompt fields: normalized to the validator shape ({path, lines[1,1],
        why}) for files that exist with at least one line; none valid ->
        the explicit opt-out declaration. The recall-side blocks
        (prior_notes / signal_binding / worker_cards) stay untouched."""
        binding = env.get("signal_binding")
        fields = (binding.get("prompt_fields")
                  if isinstance(binding, dict) else None)
        raw = fields.get("read_targets") if isinstance(fields, dict) else None
        targets: list[dict] = []
        for item in (raw if isinstance(raw, list) else ()):
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            target = self._coordinated_target(path, str(item.get("kind") or ""))
            if target is not None:
                targets.append(target)
        if not targets:
            return READ_TARGETS_OPT_OUT, ""
        return targets, READ_FALLBACK

    def _coordinated_target(self, path: str, kind: str) -> dict | None:
        try:
            full = (self.ws / path).resolve()
            full.relative_to(self.ws.resolve())
            if not full.is_file():
                return None
            text = full.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            return None
        if not text.splitlines():
            return None
        target = {"path": path, "lines": [1, 1]}
        if kind:
            target["why"] = kind
        return target


def _route_field(route, key: str):
    return route.get(key) if isinstance(route, dict) else None
