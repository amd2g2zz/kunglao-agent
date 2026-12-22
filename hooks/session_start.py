#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hooks/session_start.py — SessionStart hook entry.

Fires on Claude Code SessionStart (startup / resume / clear). Ensures:
1. always_arm(): completion_gate is permanently armed
2. renew(): TTL refreshed on session restart
3. THE CONSTITUTION (event-wakeup topology, issue 434): the loop's static
   decision semantics inject HERE, once per session — the cron heartbeat
   no longer re-injects the operating manual every interval. The injection
   lands on stdout (SessionStart context) and is recorded as ONE
   constitution_injected ledger row (the once-per-session contract is
   auditable, not self-declared).
4. STRATEGY RESUME: the last round strategy re-attaches through the
   versioned seam (runs/round-strategy.json) when the object exists; an
   absent object renders nothing, cleanly (the producer lands later).
5. AUTO-ARM: an analysis workspace with no live event-loop listener gets
   a DETACHED `event_loop.py <ws> listen --session <session_id>` runner
   (the runner self-registers its pid — process liveness is the
   credential; no cron). Idempotent (a live listener is never duplicated)
   and fail-open (a spawn failure warns; SessionStart never breaks).

Usage in .claude/settings.json (registered by hook_activation
--wire-up; payload arrives on stdin like every hook event):
  {"hooks": [{"type": "command",
    "command": "uv run --project <skill_root> hooks/session_start.py"}]}
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

from _path_hygiene import ensure_scripts_path  # #671 sys.path hygiene authority

# Add scripts/ to path for hook_activation (#671: idempotent, position-stable
# membership via the hygiene authority — was a bare leaking insert).
_SKILL_ROOT = Path(__file__).resolve().parents[1]
ensure_scripts_path()

from hook_activation import always_arm, renew  # noqa: E402

CONSTITUTION_MARK = "constitution"


def session_start(workspace: Path) -> int:
    """SessionStart handler: arm completion_gate and refresh TTL.

    The legacy direct-call face (kept verbatim — the workspace-notice
    contract is pinned by an older suite). The constitution/strategy
    injection lives in the payload face (main_with_payload), which has the
    event's source + resolved workspace markers.

    #533 F-C5: SessionStart re-arms enforcement hooks on session restart.
    #25 D4: hooks-only-in-workspace is a silent assumption failure — when
    this entry runs WITHOUT a kunglao workspace (user-level registration,
    a half-initialized dir, or a path passed by hand), the gates will not
    fire, so say so loudly instead of quietly skipping: one line, hooks
    NOT active + the activation hint.
    """
    try:
        ws = workspace / ".kunglao"
        if not ws.exists():
            print(f"[session_start] kunglao hooks are NOT active in this "
                  f"session — no kunglao workspace at {workspace} "
                  f"(hooks are workspace-scoped: they deploy to and fire "
                  f"only inside <ws>/.claude/settings.json). To activate: "
                  f"cd into the workspace and run /kunglao-agent:init")
            return 0

        # F-S1: ensure completion_gate is always armed
        state = always_arm(ws)
        print(f"[session_start] always_arm: active={state.get('active_hooks', [])}")

        # Refresh TTL
        renew(ws)
        print(f"[session_start] renewed TTL")

        return 0
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # FAIL_OPEN, recorded
        from kunglao_log import warn
        warn("session_start_error", f"{type(exc).__name__}: {exc}")
        return 0  # non-fatal: don't block session


def _resolve_ws(payload: dict) -> Path | None:
    """Pure delegation to scripts/ws_layout.py (#863 Family C)."""
    from ws_layout import resolve_payload_ws
    return resolve_payload_ws(payload)


LISTENER_LOG_REL = Path("runs") / "event-loop-listener.log"
#: bounded wait for the detached listener's self-registration (the spawn
#: returns before the child reaches register_listener; the hook must not
#: return UNARMED while the liveness credential is still landing)
LISTENER_ARM_WAIT_S = 5.0
LISTENER_WAIT_STEP_S = 0.05


def _is_analysis_workspace(ws: Path) -> bool:
    """An analysis workspace carries a claim register (layout-aware)."""
    from env_manifest import layout_conventions
    return (ws / layout_conventions(ws).claim_register).is_file()


def _listener_session(payload: dict) -> str:
    return str(payload.get("session_id") or "").strip() or "default"


def _spawn_listener(ws: Path, session: str) -> subprocess.Popen:
    """Spawn the DETACHED loop listener; `listen` self-registers its pid.
    Detached = its own session/process group, stdin closed, stdout+stderr
    appended to runs/event-loop-listener.log — the hook's exit never
    signals the loop."""
    log_path = ws / LISTENER_LOG_REL
    log_path.parent.mkdir(parents=True, exist_ok=True)
    detached: dict = {}
    if os.name == "nt":
        detached["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        detached["start_new_session"] = True
    with open(log_path, "ab") as log:
        return subprocess.Popen(
            [sys.executable,
             str(_SKILL_ROOT / "scripts" / "event_loop.py"),
             str(ws), "listen", "--session", session],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            cwd=str(ws), close_fds=True, **detached)


def _await_listener(ws: Path, timeout_s: float | None = None) -> bool:
    """Poll for the child's self-registration (the liveness credential)."""
    import event_loop
    wait = LISTENER_ARM_WAIT_S if timeout_s is None else timeout_s
    deadline = time.monotonic() + wait
    while True:
        if event_loop.listening(ws):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(LISTENER_WAIT_STEP_S)


def _auto_arm_listener(ws: Path, payload: dict) -> None:
    """Start the detached listener when this analysis workspace has none:
    idempotent (a live listener is never duplicated) and fail-open (a
    spawn failure is a canonical warn; SessionStart never breaks)."""
    try:
        if not _is_analysis_workspace(ws):
            return
        import event_loop
        if event_loop.listening(ws):
            return
        session = _listener_session(payload)
        try:
            proc = _spawn_listener(ws, session)
        except (OSError, ValueError, TypeError, AttributeError,
                subprocess.SubprocessError) as exc:  # spawn failure is fail-open
            from kunglao_log import warn
            warn("session_start_listener_spawn",
                 f"{type(exc).__name__}: {exc}")
            return
        if _await_listener(ws):
            print(f"[session_start] event loop auto-armed: detached listener "
                  f"pid {proc.pid} (session {session})")
        elif proc.poll() == 0:
            # the loop settled cleanly (refs-empty) — nothing to arm
            return
        else:
            from kunglao_log import warn
            warn("session_start_listener_unregistered",
                 f"detached listener pid {proc.pid} did not register within "
                 f"{LISTENER_ARM_WAIT_S:g}s (exit={proc.poll()}) — "
                 f"{LISTENER_LOG_REL}")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # the arm face is fail-open
        from kunglao_log import warn
        warn("session_start_listener_arm", f"{type(exc).__name__}: {exc}")


def _inject_strategy(ws: Path) -> None:
    """Strategy-resume seam; an absent object renders nothing, cleanly."""
    try:
        import strategy_sections
        sections = strategy_sections.render(ws)
        if sections:
            print("[session_start] last round strategy (resume via the "
                  "strategy seam):")
            print(sections)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError) as exc:  # seam renders nothing
        from kunglao_log import warn
        warn("session_start_strategy_seam",
             f"{type(exc).__name__}: {exc}")


def main_with_payload(payload: dict) -> int:
    """The registered SessionStart face: arm + renew + auto-arm the event
    loop + inject the constitution (once per session event) + the last
    strategy through the seam. FAIL_OPEN: any error -> rc 0 (a session
    must never be blocked by its own bootstrap), with the error on
    stderr."""
    try:
        ws = _resolve_ws(payload)
        if ws is None:
            # not a kunglao workspace session — the direct-call notice face
            # owns the loud guidance; payload face stays silent-exit-0
            return 0
        state = always_arm(ws)
        print(f"[session_start] always_arm: "
              f"active={state.get('active_hooks', [])}")
        renew(ws)
        print("[session_start] renewed TTL")

        from convergence_check import constitution
        print(constitution(str(ws)))

        _inject_strategy(ws)

        if str(payload.get("source") or "") == "compact":
            # #630: the PreCompact hook cannot carry additionalContext in
            # this harness build — it stashes the compact-continuity note
            # and THIS face (the supported stdout channel) delivers it,
            # consuming it exactly once.
            try:
                from compact_continuity import consume_stashed_note
                note = consume_stashed_note(ws)
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError, RecursionError) as exc:  # fail-open
                from kunglao_log import warn
                warn("session_start_compact_note",
                     f"{type(exc).__name__}: {exc}")
                note = None
            if note:
                print(note)

        _auto_arm_listener(ws, payload)

        try:
            import kunglao_log
            kunglao_log.emit(ws, actor="hook:session_start",
                             action="constitution_injected",
                             detail=str(payload.get("source") or "startup"))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as exc:  # recording never blocks
            from kunglao_log import warn
            warn("session_start_record",
                 f"{type(exc).__name__}: {exc}")
        return 0
    except Exception as exc:  # noqa: BLE001 — FAIL_OPEN body level
        print(f"[session_start] ERROR: {exc}", file=sys.stderr)
        return 0


def main(stdin_stream=None) -> int:
    """SessionStart entry: JSON payload on stdin (the registered shape)."""
    try:
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        data = stream.read()
    except OSError:
        data = ""
    if not data:
        return 0
    try:
        payload = json.loads(data)
    except (json.JSONDecodeError, ValueError):
        # Input-shape dispatch, never a swallowed fault: a non-JSON
        # payload is not a SessionStart event.
        return 0
    if isinstance(payload, dict):
        return main_with_payload(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
