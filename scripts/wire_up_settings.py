# -*- coding: utf-8 -*-
"""wire_up_settings.py - THE hook registry.

Issue #445 (2026-08-18): the WRITER that used to live here moved to
hook_activation.register_hooks (THE canonical registration entry, with the
post-write layer self-check). This module keeps the REGISTRY
  1. the REGISTRY (WIRE_UP_HOOK_WIRING — the (event, matcher, file) rows
     WIRE_UP_HOOK_FILES derives from — plus HOOK_DEPLOYMENT_TARGETS,
     hook_deployment_targets, derive_hook_subset) — the data source every
     checker/writer derives from (#372/#381/#410/#683 contracts). It is not
     a registration entry; moving it would churn four importers for zero
     convergence.

Issue #258 (2026-08-12): hook deployment is PROJECT-scoped. The pre-#258
hardcoded `Path.home()/.claude/settings.json` wrote hooks globally; in a
worktree (<HOME>/.claude/.wt-*/) that binds the hook commands to a path
that dies with the worktree — deleting the worktree silently killed all 8
hooks and blocked every session's tool calls. Project-level deployment makes
hooks live and die WITH the workspace: no global pollution, no stale
worktree-bound commands.

Issue #269/#752 (2026-08-13/27): hook COMMAND paths are absolute and point
at the EXECUTING INSTALL's hooks dir — any durable ~/.claude/skills/<name>/
package resolves to itself (production OR a long-lived dev co-install);
ephemeral checkouts/.wt-* worktrees fall back to the production install so
a worktree-bound command never outlives its checkout (#228 lesson). The
single resolution authority is hook_activation.canonical_install_root /
_canonical_hooks_dir — no second hardcoded kunglao-agent path exists.
"""
from __future__ import annotations



# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
_IMPORT_DEGRADED: list[str] = []
# #534: observability lifeline — module-level emit on load.
import kunglao_log  # noqa: E402

# #534: observability lifeline — module-level emit on load.
try:
    kunglao_log.emit(ws, actor="wire_up_settings", action="write_blocked",
                                detail="module wired")
except NameError as exc:
    _IMPORT_DEGRADED.append(f"module: {type(exc).__name__}: {exc}")

from collections.abc import Iterable
from pathlib import Path

# #683: the MCP host-channel matcher — part of the WIRING rows below, so it
# lives HERE (the registry's home) with one definition; hook_activation
# re-exports it for its historical consumers (#601).
ORCHESTRATOR_MCP_MATCHER = (
    "mcp__ghidra__.*|mcp__x64dbg__.*|mcp__frida__.*")

# #683: THE wiring table — (event, matcher, hook file) rows, the single
# source BOTH the deployed writer (hook_activation._DEPLOYED_WIRING) and
# this registry's file set consume. Pre-#683 the row table lived in
# hook_activation while WIRE_UP_HOOK_FILES was a hand-kept second list;
# step_record_capture.py + cost_input_capture.py sat in the rows only, so
# the canonical register_hooks never wrote them and the self-check stayed
# GREEN (its expected set was the smaller list — a missing hook was
# invisible by construction).
WIRE_UP_HOOK_WIRING = (
    # (event, matcher, hook_file)
    ("PreToolUse", "Agent", "env_check_gate.py"),
    ("PreToolUse", "Agent", "worker_budget.py"),
    ("PreToolUse", "Agent", "dispatch_gate.py"),
    ("PreToolUse", "Agent", "recall_inject.py"),
    ("PreToolUse", "Bash", "heartbeat_touch.py"),
    ("PreToolUse", "Bash", "orchestrator_tool_guard.py"),
    ("PreToolUse", ORCHESTRATOR_MCP_MATCHER, "orchestrator_tool_guard.py"),  # #601
    ("PreToolUse", "Edit|Write|MultiEdit", "write_guard.py"),
    ("PreToolUse", "Bash", "write_guard.py"),  # #516 register Bash face
    ("PreToolUse", "Read|Glob|Grep|Bash|Agent", "rt_read_barrier.py"),
    ("PreToolUse", "Edit|Write|MultiEdit", "evidence_pin_guard.py"),
    ("PreToolUse", "Bash", "evidence_pin_guard.py"),  # mutation idioms
    ("PreToolUse", "Skill", "skill_cue_gate.py"),  # #1138 cue-gated invocation
    ("PostToolUse", "Agent", "worker_budget.py"),   # #675 double registration
    ("PostToolUse", "Agent", "worker_pulse.py"),
    ("PostToolUse", "Agent", "state_anchor.py"),
    ("PostToolUse", "Bash", "violation_capture.py"),
    ("PostToolUse", "Bash", "bash_fact_guard.py"),  # #809 Post wiring
    ("PostToolUse", "Edit|Write|MultiEdit|Agent",
     "cost_input_capture.py"),  # #873 cost input capture
    ("PostToolUse", "Bash|Read|Glob|Grep|Edit|Write|MultiEdit|mcp__",
     "step_record_capture.py"),  # the shadow step ledger (#670/#683)
    ("Stop", "", "completion_gate.py"),
    ("Stop", "", "workguard_gate.py"),        # issue 434 WORKGUARD
    ("SubagentStop", "", "round_closure.py"),      # issue 434 closure feed
    ("SessionStart", "", "session_start.py"),      # issue 434 constitution
    ("PreCompact", "", "compact_continuity.py"),   # issue 434 continuity
    ("UserPromptSubmit", "", "user_signal_capture.py"),  # issue 434 observation
    ("UserPromptSubmit", "", "rt_read_barrier.py"),      # RT arming face
)

# #372: THE hook registry — every consumer derives from this frozenset.
# Pre-#372 env_check.py mirrored the list by hand and drifted (6 vs the 8
# files wire_up_settings actually registers — recall_inject/completion_gate
# silently invisible to the env_check deployment gate). The registrations
# below MUST keep this set in sync; tests/test_hook_registry_singlesource.py
# pins the set-equality so drift is loud. Deliberate narrow subsets
# (hooks_selfcheck.KONG_HOOK_FILES, external_kicker.KUNGLAO_HOOK_ENTRIES)
# pin their file sets to this registry via derive_hook_subset() below (#381).
# #683: derived from WIRE_UP_HOOK_WIRING — the file set can no longer drift
# from the row table (it WAS the drift: two files in the rows, not here).
WIRE_UP_HOOK_FILES = frozenset(f for _, _, f in WIRE_UP_HOOK_WIRING)

# #675: hooks registered on MORE THAN ONE event slot by
# hook_activation.register_hooks (worker_budget rides both
# PreToolUse/Agent and PostToolUse/Agent). A fresh full wire-up writes
# exactly len(WIRE_UP_HOOK_FILES) + len(DOUBLE_REGISTERED_HOOKS &
# WIRE_UP_HOOK_FILES) command entries — tests derive their count anchors
# from this pair instead of hand-pinned integers (the #608 anchor-drift
# class: one registry addition broke three test files at once). The
# scripts-side subset consumers already loud-fail via derive_hook_subset
# (#381); this export gives the tests-side the same single source.
# #601: orchestrator_tool_guard joins — same FILE, second PreToolUse
# matcher row (MCP host-channel face beside the Bash face).
# #516: write_guard joins — same FILE, second PreToolUse matcher row (the
# Bash register face beside the Edit|Write|MultiEdit face).
DOUBLE_REGISTERED_HOOKS = frozenset({"worker_budget.py",
                                     "orchestrator_tool_guard.py",
                                     "write_guard.py",
                                     # the RT barrier: PreToolUse
                                     # Read|Glob|Grep|Bash + UserPromptSubmit
                                     # (the arming face)
                                     "rt_read_barrier.py",
                                     # the evidence freeze: PreToolUse
                                     # Write|Edit|MultiEdit + PreToolUse Bash
                                     # (the mutation idioms)
                                     "evidence_pin_guard.py"})


# #810 (audit B5 CONFIRMED): canonical Claude Code hook EVENT keys. The
# deployed writer historically promoted matchers ("Agent"/"Bash") into the
# key slot; env_check scanned only real events (blind) while both selfchecks
# scanned agnostically (PASS) — three checkers, three answers. The shape
# contract single-source lives here: the writer emits it, all three checkers
# assert it.
HOOK_EVENTS = frozenset({
    "PreToolUse", "PostToolUse", "Stop", "UserPromptSubmit",
    "Notification", "PreCompact", "SessionStart", "SessionEnd",
    "SubagentStop",
})


def registration_shape_issues(settings: dict) -> list:
    """#810 shape contract: every hooks-map key must be a canonical event
    name. Returns human-readable issue lines (empty = the written shape is
    readable by every standard event-keyed checker)."""
    issues: list = []
    for key in ((settings or {}).get("hooks") or {}):
        if key not in HOOK_EVENTS:
            issues.append(
                f"non-event key {key!r} in hooks map (matcher promoted "
                f"into the event-key slot is the #810 bug shape)")
    return issues


# #410: THE deployment-target registry — where kunglao hooks are written and
# read. --wire-up writes the WORKSPACE-level file (the #258 PROJECT-scoped
# target), while the external_kicker's dead-session recovery reads/re-writes
# the WORKSPACE-PARENT file (D2: the gitignored settings carrying env secrets
# + mcpServers + block_malware_exec). env_check must accept BOTH — before
# #410 it checked only the ws-level file while the kicker re-registered the
# parent-level one, so a parent-wired workspace was reported 'hooks missing'
# (FAIL) with 'leave unwired' guidance — a self-contradiction. Every consumer
# derives its target set from this tuple (never a hand-mirrored path list);
# tests/test_hook_registry_singlesource.py pins the pair.
HOOK_DEPLOYMENT_TARGETS = (
    lambda ws: Path(ws).resolve() / ".claude" / "settings.json",          # #258 --wire-up target
    lambda ws: Path(ws).resolve().parent / ".claude" / "settings.json",   # external_kicker D2 target
)


def hook_deployment_targets(ws: Path | None) -> tuple[Path, Path]:
    """Resolve the project-level settings.json targets for a workspace.

    Issue #410: single source for hook deployment targets — the writer
    (wire_up_settings._settings_target / external_kicker D2) and the checker
    (env_check.check_hooks) must agree on where hooks live. Applies the
    HOOK_DEPLOYMENT_TARGETS registry and returns both project-level
    candidates, ws-level first (the #258 --wire-up target), then the
    workspace-parent (external_kicker D2 read/write target).
    """
    w = Path(ws).resolve()
    return tuple(fn(w) for fn in HOOK_DEPLOYMENT_TARGETS)


def derive_hook_subset(registry: Iterable[str], include: Iterable[str],
                       skip: Iterable[str], owner: str) -> frozenset[str]:
    """#381: validate a deliberate hook subset's tables against the registry.

    Subset mirrors (hooks_selfcheck's liveness chain, external_kicker's
    re-registration set) are DELIBERATELY narrower than WIRE_UP_HOOK_FILES,
    so they cannot be the registry by identity like env_check.HOOK_FILES.
    Instead each subset owns two semantic tables — `include` (the files it
    covers) and `skip` (the registry files it deliberately omits, with why) —
    and this validator pins the FILE SETS to the registry with loud
    invariants:

      - every `include` file must exist in the registry (a registry rename
        without a conscious mirror update raises);
      - every registry file must be accounted for by `include` | `skip` (a
        registry growth without a conscious table update raises);
      - every `skip` file must exist in the registry (a skip entry naming a
        file the registry no longer has is a stale deliberate omission);
      - `include` and `skip` must not overlap (a file cannot be both covered
        and deliberately omitted).

    Called at import time in both consumer modules, so a drifted registry
    fails loudly on every import instead of silently checking or
    re-registering a stale file set. Pure — validates and returns the
    `include` set as a frozenset, mutates nothing.
    """
    registry = frozenset(registry)
    include = frozenset(include)
    skip = frozenset(skip)
    unknown = include - registry
    unaccounted = registry - include - skip
    stale_skip = skip - registry   # skip names a file the registry no longer has
    overlap = include & skip       # covered AND deliberately omitted — contradiction
    if unknown or unaccounted or stale_skip or overlap:
        raise ValueError(
            f"{owner}: hook-subset tables drifted from the registry — table "
            f"files not in registry: {sorted(unknown)}; registry files in no "
            f"table: {sorted(unaccounted)}; skip files absent from registry: "
            f"{sorted(stale_skip)}; files in both include and skip: "
            f"{sorted(overlap)}. Update the subset tables deliberately "
            f"(issue #381).")
    return include
