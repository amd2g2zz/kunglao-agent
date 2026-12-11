#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill_cue_gate.py — PreToolUse gate on the Skill tool (#1138 task 4.x, D3).

The gate is MECHANICAL: it resolves the invoked skill inside the session
workspace (payload cwd) as ``<cwd>/.claude/skills/<skill>/SKILL.md`` and
runs that skill's executable cue through ``rlvr.skill_store.evaluate_cue``
— the store's one cue implementation, never a second one. Deny = exit 2 +
stderr; the model receives the stderr text verbatim (probe: s11 handoff).

Verdict matrix (fail-closed wherever the event cannot be adjudicated):

  - unreadable payload, unresolvable cwd, or missing ``tool_input.skill``
    -> DENY (an unevaluable event is not a pass);
  - the skill does not resolve under ``<cwd>/.claude/skills/`` -> ALLOW:
    built-in and plugin (``plugin:skill``) names are not workspace skills,
    and a staged candidate is unknown to the loader, so the harness itself
    refuses that invocation;
  - the resolved dir IS the deployed product package root (the
    manifest's ``SKILL_PACKAGE_DEST``: router SKILL.md + the package
    subtree carrying the router registry) -> ALLOW: product placed by
    deployment, not a learned skill; structure-keyed, never name-only;
  - the skill resolves there but its cue fails, is missing, times out or
    faults -> DENY naming the skill, the cue and the workspace;
  - a declared ``conflicts_with`` target that is active AND applicable
    (its own cue passes) -> DENY; two active skills declaring the same
    ``scope`` with both cues passing -> DENY (ambiguous applicability);
  - any exception while adjudicating -> DENY.

Registration: ``scripts/wire_up_settings.WIRE_UP_HOOK_WIRING`` row
``("PreToolUse", "Skill", "skill_cue_gate.py")`` — the registry every
wire-up/selfcheck derives from.

Usage recording: the ALLOW tail of an in-scope, cue-passing workspace
skill calls ``rlvr.skill_usage.record_use`` — the sanctioned writer that
appends one ``skill-outcome/1`` row through
``rlvr.skill_store.record_outcome``. The claim is resolved from the
workspace's live chain context (open chain, live pending decision, else
unsettled dispatch stash); absent or ambiguous context records nothing.
A recording fault is one canonical warn and never changes the verdict.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from _path_hygiene import ensure_scripts_path

ensure_scripts_path()

RC_ALLOW = 0
RC_DENY = 2


def _trace_fault(op: str, reason: str) -> None:
    """The canonical warn, with a stderr lifeline for a partial deploy
    (the hook must never crash on its telemetry face)."""
    try:
        from kunglao_log import warn
    except Exception:  # noqa: BLE001 — partial-deploy lifeline
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
        return
    warn(op, reason)


_NO_IDENTITY = (
    "skill_cue_gate: DENY — the PreToolUse Skill payload carries no "
    "tool_input.skill; the invocation cannot be adjudicated (fail-closed).")

#: the deployed product skill package root — the basename of the
#: manifest's SKILL_PACKAGE_DEST (scripts/deploy_manifest.py); the ONE
#: name whose invocation is exempt from the cue gate. The pin test
#: (test_gate_package_root_constant_pins_the_deploy_manifest) refuses
#: drift between this constant and the manifest.
_PRODUCT_PACKAGE_ROOT_NAME = "kunglao-agent"

#: the structural proof that a resolved dir IS the deployed package:
#: the package subtree (deploy_manifest._skill_entries mirrors the
#: repo's skills/** into <package-root>/skills/**) carrying the router
#: registry. The exemption is structure-keyed, never name-only (owner
#: ruling 2026-12-09, option 2): a same-named dir without the package
#: subtree stays under the fail-closed rule.
_PACKAGE_TREE_REL = "skills"
_PACKAGE_REGISTRY_REL = "skills/subcommands.yaml"


def _is_product_package(skill_md: Path) -> bool:
    """The resolved dir is the deployed product package: the router
    SKILL.md beside the package subtree carrying the router registry."""
    root = skill_md.parent
    return ((root / _PACKAGE_TREE_REL).is_dir()
            and (root / _PACKAGE_REGISTRY_REL).is_file())


def _resolve(store, ws: Path, skill: str) -> Path | None:
    """The skill's SKILL.md when the name is a plain token resolving under
    <ws>/.claude/skills/; None = out of scope (nothing to gate)."""
    if (not skill or "/" in skill or "\\" in skill
            or ".." in skill or skill == "."):
        return None
    skill_md = store.active_root(ws) / skill / store.SKILL_FILE
    return skill_md if skill_md.is_file() else None


def _name_list(value) -> list[str]:
    """A frontmatter name reference as a list of plain names. A malformed
    declaration raises (the caller denies — fail-closed)."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        names: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"invalid conflicts_with member: {item!r}")
            names.append(item.strip())
        return names
    raise ValueError(f"invalid conflicts_with declaration: {value!r}")


def _conflict_denial(store, ws: Path, skill: str, frontmatter: dict,
                     active: list[str]) -> str | None:
    """A declared conflicts_with target that is active AND applicable."""
    for other in _name_list(frontmatter.get("conflicts_with")):
        if other == skill or other not in active:
            continue
        if store.evaluate_cue(ws, other).get("ok"):
            return (f"skill_cue_gate: DENY — skill '{skill}' declares "
                    f"conflicts_with '{other}', and '{other}' is active and "
                    f"applicable (its cue passes) in workspace {ws}; "
                    f"refusing an ambiguous invocation (#1138 D3).")
    return None


def _scope_denial(store, ws: Path, skill: str, frontmatter: dict,
                  active: list[str]) -> str | None:
    """Two active skills declaring one scope, both cues passing."""
    scope = frontmatter.get("scope")
    if scope is None:
        return None
    if not isinstance(scope, str) or not scope.strip():
        return (f"skill_cue_gate: DENY — skill '{skill}' declares a "
                f"non-string scope ({scope!r}) in workspace {ws}; the "
                f"applicability cannot be adjudicated (fail-closed).")
    scope = scope.strip()
    for other in active:
        if other == skill:
            continue
        other_md = store.active_root(ws) / other / store.SKILL_FILE
        other_doc = store.parse_frontmatter(
            other_md.read_text(encoding="utf-8")) or {}
        other_scope = other_doc.get("scope")
        if not (isinstance(other_scope, str)
                and other_scope.strip() == scope):
            continue
        if store.evaluate_cue(ws, other).get("ok"):
            return (f"skill_cue_gate: DENY — skills '{skill}' and '{other}' "
                    f"both declare scope '{scope}' and both cues pass in "
                    f"workspace {ws}; applicability is ambiguous "
                    f"(#1138 D3).")
    return None


def _record_use(ws: Path, skill: str, payload: dict) -> None:
    """Record one usage row at the gate's ALLOW tail through the store's
    sanctioned writer (the claim comes from the workspace's live chain
    decision or dispatch context). Fail-open: a recording fault is one
    canonical warn and never changes the verdict."""
    try:
        from rlvr import skill_usage  # noqa: PLC0415 — lazy sibling leaf
        skill_usage.record_use(
            ws, skill,
            session_id=str(payload.get("session_id") or ""))
    except Exception as exc:  # noqa: BLE001 — the gate verdict stands
        _trace_fault("skill_cue_gate.record_use",
                     f"{type(exc).__name__}: {exc}")


def adjudicate(payload, *, store=None) -> tuple[int, str, str | None]:
    """The verdict: (rc, stderr_text, additional_context)."""
    if not isinstance(payload, dict):
        return RC_DENY, (
            "skill_cue_gate: DENY — the PreToolUse payload is not a JSON "
            "object; the Skill invocation cannot be adjudicated "
            "(fail-closed)."), None
    tool = str(payload.get("tool_name") or "")
    if tool and tool != "Skill":
        return RC_ALLOW, "", None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return RC_DENY, _NO_IDENTITY, None
    raw_skill = tool_input.get("skill")
    if not isinstance(raw_skill, str) or not raw_skill.strip():
        return RC_DENY, _NO_IDENTITY, None
    skill = raw_skill.strip()
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd.strip() or not Path(cwd).is_dir():
        return RC_DENY, (
            f"skill_cue_gate: DENY — the PreToolUse Skill payload carries "
            f"no resolvable cwd (got {cwd!r}); the skill's workspace cannot "
            f"be resolved (fail-closed)."), None
    ws = Path(cwd)

    if store is None:  # lazy: an import fault must deny, not crash (rc 1)
        from rlvr import skill_store as store  # noqa: PLC0415

    skill_md = _resolve(store, ws, skill)
    if skill_md is None:
        # out of scope: built-in, plugin `plugin:skill`, staged candidate
        return RC_ALLOW, "", None

    if (skill == _PRODUCT_PACKAGE_ROOT_NAME
            and _is_product_package(skill_md)):
        # the deployed product package root (the manifest's
        # SKILL_PACKAGE_DEST) is product placed by deployment, not a
        # learned skill: the mis-recall gate does not apply; the
        # structure check above earns the exemption, never the name.
        return RC_ALLOW, "", None

    cue = store.evaluate_cue(ws, skill)
    if not cue.get("ok"):
        return RC_DENY, (
            f"skill_cue_gate: DENY — skill '{skill}' is refused in "
            f"workspace {ws}: cue {cue.get('check') or '<no cue>'!r} did not "
            f"pass (reason: {cue.get('reason')}). An unevaluable cue is not "
            f"a pass; the executable cue must succeed in this workspace "
            f"before the skill may be invoked (#1138 D3)."), None

    frontmatter = store.parse_frontmatter(
        skill_md.read_text(encoding="utf-8")) or {}
    active = store.list_active(ws)
    denial = (_conflict_denial(store, ws, skill, frontmatter, active)
              or _scope_denial(store, ws, skill, frontmatter, active))
    if denial:
        return RC_DENY, denial, None
    _record_use(ws, skill, payload)
    return RC_ALLOW, "", None


def evaluate(payload) -> tuple[int, str, str | None]:
    """The testable adjudication face: every fault denies, never allows."""
    try:
        return adjudicate(payload)
    except Exception as exc:  # noqa: BLE001 — an adjudication fault denies
        return RC_DENY, (
            f"skill_cue_gate: DENY — cue adjudication faulted "
            f"({type(exc).__name__}: {exc}); refusing fail-closed."), None


def _read_payload() -> dict:
    buf = getattr(sys.stdin, "buffer", None)
    raw = buf.read() if buf is not None else sys.stdin.read()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return json.loads(raw or "{}")


def main() -> int:
    try:
        payload = _read_payload()
    except Exception as exc:  # noqa: BLE001 — an unreadable event denies
        print(f"skill_cue_gate: DENY — unreadable PreToolUse payload "
              f"({type(exc).__name__}: {exc}); the Skill invocation cannot "
              f"be adjudicated (fail-closed).", file=sys.stderr)
        return RC_DENY
    rc, stderr_text, context = evaluate(payload)
    if stderr_text:
        print(stderr_text, file=sys.stderr)
    if context:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": context}}, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
