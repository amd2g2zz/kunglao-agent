# -*- coding: utf-8 -*-
"""rlvr/signal_binding.py — the signal -> prompt binding (the last hop).

The learning signals are only worth their ledger rows if the NEXT
dispatch's input changes because of them. This module turns the two
feeds into the concrete prompt fields the worker reads:

  MACRO (A1 reward): the claim's latest episode reward (completion +
  verified milestones - cost) and the claim-selection context. A
  non-positive reward marks the plan stagnant -> change the plan
  (switch claim when another dispatchable claim exists, else reanchor).

  MICRO (signed step credit): the per-family signed mass at the task
  anchor. A family whose failure mass outweighs its success mass is a
  DEAD PATH: the prompt carries an explicit prohibition ("do not retry
  family X; switch to Y; reason: negative signed step credit") and the
  negative-knowledge record joins the read targets.

The binding also carries the strategy-card text (``family_playbook``)
and the applicable compose cards, and a provenance block that ties
"signal rows -> selection parameters -> emitted prompt fields" together
for the decision receipt (auditable in the klog / pending record).

Deterministic: same workspace bytes + same family -> identical binding.
Pure read; fail-open at every face (a broken sub-read degrades to the
empty face, never a raise into the decision).
"""
from __future__ import annotations

from pathlib import Path

from kunglao_log import warn

from rlvr import rubric as _rubric

SCHEMA = "prompt-binding/1"
PROVENANCE_SCHEMA = "signal-binding-provenance/1"

#: the read-target cap (the coordinates-first block stays bounded)
READ_TARGET_CAP = 8

#: the dispatch envelope's verification-mode ladder (the closed
#: vocabulary's evidence strength). A stagnant macro reward escalates a
#: weak mode to the replay probe — the strategy follows the signal.
_VERIFICATION_RANK = {"none": 0, "static": 0, "replay_probe": 1,
                      "static_replay": 1, "oracle_case": 2,
                      "red_team": 3}


def _verification_mode(mode, reward: dict | None) -> tuple[str, str]:
    """(mode, reason): a non-positive macro reward escalates a weak
    verification mode to ``replay_probe``; a stronger requested mode
    stands, and a positive reward leaves the caller's mode untouched."""
    chosen = str(mode or "none")
    r = (reward or {}).get("r") if isinstance(reward, dict) else None
    if isinstance(r, (int, float)) and not isinstance(r, bool) and r <= 0:
        if _VERIFICATION_RANK.get(chosen, 0) < 1:
            return ("replay_probe",
                    f"macro reward r={r} is non-positive — escalation to "
                    f"a replay probe")
    return chosen, ""


def _latest_a1(ws, claim: str) -> dict | None:
    """The claim's latest A1 reward row (append order), or None."""
    latest = None
    for row in _rubric.a1_rows(ws):
        if str(row.get("claim") or "") == claim:
            latest = row
    return latest


def _macro_block(ws, claim: str) -> dict:
    row = _latest_a1(ws, claim)
    reward = None
    if row is not None:
        block = row.get("reward_block")
        block = block if isinstance(block, dict) else {}
        reward = {
            "r": row.get("credit"),
            "completion": block.get("completion"),
            "milestone_progress": block.get("milestone_progress"),
            "cost_term": block.get("cost_term"),
            "rubric_version": row.get("rubric_version"),
            "rubric_triggers": [str(t) for t in
                                (row.get("rubric_triggers") or [])],
            "ts": str(row.get("ts") or ""),
        }
    return {"reward": reward,
            "rubric_version": _rubric.current_version(ws)}


def _micro_family_mass(ws) -> dict:
    """Per-family signed masses at the task-open anchor (the micro
    fold's own read — the arm-grain credit feed, restricted to the
    anchor's signature cells)."""
    try:
        from rlvr import q_cells  # noqa: PLC0415 — the learning store
        anchor = q_cells.task_open_signature(Path(ws))
        fold = q_cells.micro_fold(q_cells.default_store(Path(ws)))
        out: dict[str, dict] = {}
        for (sig, action), cell in fold.cells.items():
            if sig != anchor:
                continue
            family = q_cells.family_of_action(str(action))
            entry = out.setdefault(family, {"success": 0.0, "failure": 0.0,
                                            "n_pending": 0})
            entry["success"] += float(cell.success)
            entry["failure"] += float(cell.failure)
            entry["n_pending"] += int(cell.n_pending)
        return {fam: {"success": round(v["success"], 6),
                      "failure": round(v["failure"], 6),
                      "n_pending": v["n_pending"]}
                for fam, v in sorted(out.items())}
    except Exception as exc:  # noqa: BLE001 — a read face, never a raise
        warn("rlvr.signal_binding.micro", f"{type(exc).__name__}: {exc}")
        return {}


def _dead_families(masses: dict) -> list[str]:
    return sorted(fam for fam, m in masses.items()
                  if m["failure"] > m["success"] and m["failure"] > 0.0)


def _plan_ref(ws, claim: str) -> str | None:
    key = claim.replace("-", "")
    runs = Path(ws) / "runs"
    if not runs.is_dir():
        return None
    for pat in (f"plan-{key}.md", f"plan-{key}-*.md",
                f"plan-{key.lower()}.md", f"plan-{key.lower()}-*.md"):
        hits = sorted(runs.glob(pat))
        if hits:
            return hits[0].relative_to(Path(ws)).as_posix()
    return None


def _read_targets(ws, claim: str, dead: list[str]) -> list[dict]:
    """The bounded coordinates-first read targets: the claim's plan, its
    fact files, and — when a family is a dead path — the redteam record
    as negative knowledge. The signal changes this list (a dead path
    adds its evidence), so a new dispatch never repeats a blind retry."""
    targets: list[dict] = []
    plan = _plan_ref(ws, claim)
    if plan:
        targets.append({"path": plan, "kind": "plan"})
    for rel in _rubric.claim_fact_files(ws, claim)[:READ_TARGET_CAP]:
        targets.append({"path": rel, "kind": "fact"})
    if dead:
        rel = _rubric.REDTEAM_REL.format(claim=claim)
        if (Path(ws) / rel).is_file():
            targets.append({"path": rel, "kind": "negative_knowledge",
                            "families": list(dead)})
    return targets


def _playbook(family: str) -> tuple[str, str]:
    try:
        from rlvr import family_playbook  # noqa: PLC0415 — lazy
        text = family_playbook.session_block(family)
        path = family_playbook.playbook_path(family)
        source = (str(path) if path is not None and path.is_file() else "")
        return text, source
    except Exception as exc:  # noqa: BLE001 — a read face, never a raise
        warn("rlvr.signal_binding.playbook", f"{type(exc).__name__}: {exc}")
        return "", ""


def _plan_change(ws, claim: str, reward: dict | None) -> dict:
    """A stagnant macro reward changes the PLAN: switch claim when the
    workspace still has another dispatchable claim, else reanchor the
    approach (never a silent repeat)."""
    r = None
    if isinstance(reward, dict):
        r = reward.get("r")
    if isinstance(r, bool) or not isinstance(r, (int, float)) or float(r) > 0:
        return {"action": "none", "reason": ""}
    try:
        from rlvr import dispatch_selection  # noqa: PLC0415 — lazy
        others = [c for c in dispatch_selection.dispatchable_claims(ws)
                  if str(c) != claim]
    except Exception:  # noqa: BLE001 — a read face, never a raise
        others = []
    if others:
        return {"action": "switch_claim",
                "reason": (f"macro reward r={r} is non-positive — switch "
                           f"to another dispatchable claim")}
    return {"action": "reanchor",
            "reason": (f"macro reward r={r} is non-positive — reanchor the "
                       f"plan instead of repeating the same approach")}


def _prohibitions(family: str, dead: list[str], masses: dict) -> list[str]:
    out: list[str] = []
    for fam in dead:
        m = masses.get(fam) or {}
        if fam == family:
            out.append(
                f"family {fam}: net-negative signed credit "
                f"(failure={m.get('failure', 0.0):.2f} > "
                f"success={m.get('success', 0.0):.2f}) — dead path, do not "
                f"retry; reanchor the plan; reason: negative signed step "
                f"credit")
            continue
        out.append(
            f"family {fam}: net-negative signed credit "
            f"(failure={m.get('failure', 0.0):.2f} > "
            f"success={m.get('success', 0.0):.2f}) — dead path, do not "
            f"retry; switch to {family}; reason: negative signed step "
            f"credit")
    return out


def _selection_block(selection, sampler) -> dict:
    """The selection parameters the prompt fields were derived under —
    the middle link of the signal -> selection -> prompt chain."""
    sel = selection if isinstance(selection, dict) else {}
    samp = sampler if isinstance(sampler, dict) else {}
    weights: dict[str, float] = {}
    for family, cand in (samp.get("candidates") or {}).items():
        if isinstance(cand, dict) and isinstance(cand.get("weight"),
                                                 (int, float)):
            weights[str(family)] = round(float(cand["weight"]), 9)
    return {"chosen_claim": sel.get("chosen"),
            "family": samp.get("family"),
            "seed": sel.get("seed"),
            "context_mean": sel.get("context_mean"),
            "family_weights": weights}


def _decision_arm_fields(route, skill_arm, verification_mode,
                         reward) -> tuple:
    """The K20 route / K21 skill-arm prompt fields + provenance block.
    A sampled route carries its own verification mode (the sampler's
    prior already encodes the macro escalation); the old deterministic
    escalation stays only for an unsampled caller."""
    route = route if isinstance(route, dict) and route else None
    if route is not None:
        context_recipe = str(route.get("context_recipe")
                             or "facts_snapshot")
        verif_mode = str(route.get("verification_mode") or "none")
        verif_reason = ""
    else:
        context_recipe = "facts_snapshot"
        verif_mode, verif_reason = _verification_mode(verification_mode,
                                                      reward)
    extra: dict = {}
    if route is not None:
        for key in ("context_recipe_propensity", "verification_propensity",
                    "recipe_id", "recipe_propensity"):
            if route.get(key) is not None:
                extra[key] = route[key]
    if isinstance(skill_arm, dict) and skill_arm:
        arm = str(skill_arm.get("arm") or "")
        if arm:
            extra["skill_arm"] = arm
            if skill_arm.get("propensity") is not None:
                extra["skill_arm_propensity"] = skill_arm["propensity"]
    arms = None
    if route is not None or isinstance(skill_arm, dict):
        arms = {"route": route,
                "skill_arm": (skill_arm if isinstance(skill_arm, dict)
                              else None)}
    return context_recipe, verif_mode, verif_reason, extra, arms


def binding(ws, claim, family, *, selection=None, sampler=None, tier=1,
            tools=None, verification_mode="static", budget=None,
            route=None, skill_arm=None) -> dict:
    """The whole signal -> prompt binding for one dispatch: macro
    reward, micro masses, selection parameters, prompt fields and the
    causal provenance block. Deterministic and pure."""
    ws = Path(ws)
    claim = str(claim or "")
    family = str(family or "")
    macro = _macro_block(ws, claim)
    masses = _micro_family_mass(ws)
    dead = _dead_families(masses)
    playbook_text, playbook_source = _playbook(family)
    reward = macro.get("reward")
    context_recipe, verif_mode, verif_reason, extra, arms = (
        _decision_arm_fields(route, skill_arm, verification_mode, reward))
    fields = {
        "family": family,
        "playbook": playbook_text,
        "playbook_source": playbook_source,
        "context_recipe": context_recipe,
        "read_targets": _read_targets(ws, claim, dead),
        "tools": [str(t) for t in (tools or [])],
        "verification_mode": verif_mode,
        "tier": int(tier),
        "budget": dict(budget or {}),
        "negative_prohibitions": _prohibitions(family, dead, masses),
        "plan_change": _plan_change(ws, claim, reward),
    }
    if verif_reason:
        fields["verification_reason"] = verif_reason
    fields.update(extra)
    provenance = {
        "schema": PROVENANCE_SCHEMA,
        "signal_inputs": {
            "macro": macro.get("reward"),
            "micro": {"family_mass": masses, "dead_families": dead},
        },
        "selection": _selection_block(selection, sampler),
        "prompt_fields_emitted": sorted(fields),
        **({"decision_arms": arms} if arms is not None else {}),
    }
    return {"schema": SCHEMA,
            "claim": claim,
            "family": family,
            "macro": macro,
            "micro": {"family_mass": masses, "dead_families": dead},
            "selection": provenance["selection"],
            "prompt_fields": fields,
            "provenance": provenance}
