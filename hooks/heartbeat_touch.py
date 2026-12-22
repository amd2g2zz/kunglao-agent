#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""heartbeat_touch hook — the per-tool-use face of the event-loop
topology.

The LIVE duty: refresh the statusline snapshot on every tool call
(event-driven writes — the cockpit face reads it, zero spawn). Trigger
wiring: PreToolUse matcher=Bash plus a Stop slot (hook_activation
--wire-up deploys both).

The retired duties — runs/.heartbeat.json activity_ts maintenance and
the durable sidecar pulse — died with the credential face (demolition
round); this hook no longer touches either file. Liveness is process
liveness: the orchestrator's listener registration
(scripts/event_loop.py register) is the monitoring credential.
"""
# The canonical warn — ONE implementation (process-wide
# dedupe per (op, reason) + the ledger face). The stderr-only fallback is
# the partial-deploy lifeline (scripts/ not importable here); production
# imports kunglao_log.
try:
    from _path_hygiene import ensure_scripts_path as _esp406
    _esp406()
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
    from kunglao_log import warn
except (ImportError, OSError):  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import shutil
import subprocess
import sys
from pathlib import Path

# #618: durable-sidecar access via the #671 path-hygiene authority (same
# pattern as completion_gate) — the hook lands its pulse in the #830
# append-only substrate, not just the cache file.
from _path_hygiene import (  # noqa: E402
    ensure_scripts_path, load_module_by_path, scripts_on_path)

# #863 Family F: the harness-wide time-stamp util lives in scripts/;
# reach it through the #671 path-hygiene authority (no second def).
ensure_scripts_path()
import harness_common

# #618: minimum seconds between durable sidecar appends from THIS hook —
# PreToolUse/Bash + Stop fire often; the sidecar is a liveness substrate,
# not a tool-call trace (growth stays ~cadence-shaped, not tool-shaped).
PULSE_DEDUP_SECONDS = 60


def _write_statusline_snapshot(ws: Path) -> None:
    """#212: the statusline data plane is the DEPLOYED workspace copy.

    Resolution order (each tier fail-open, each strictly more capable):

      1. ``<ws>/.claude/scripts/statusline_snapshot.py`` — THE data plane
         (workspace-relative, self-contained against skill upgrades),
         loaded by resolved path, never by sys.path order (#671/#770);
      2. the ambient scripts/ import (non-deployed hook mode);
      3. the canonical install's env via one bounded subprocess — the
         #783 deployed-mode `uv run --project <ws>` command runs on a bare
         interpreter when the workspace carries no pyproject.toml, so a
         yaml-importing data plane would silently never write. The env
         degradation lands here, in the cosmetic face, and never touches
         the heartbeat / analysis path.

    Callers wrap this — the statusline never blocks a tool call.
    """
    deployed = ws / ".claude" / "scripts" / "statusline_snapshot.py"
    if deployed.is_file():
        try:
            mod = load_module_by_path("statusline_snapshot_ws", deployed)
            mod.write_snapshot(ws)
            return
        except (ImportError, OSError, RuntimeError, ValueError, KeyError,
                TypeError, AttributeError, RecursionError) as exc:
            # degrade, never block the tool
            warn("heartbeat_touch.statusline_deployed_load", f"{type(exc).__name__}: {exc}")
    try:
        import statusline_snapshot  # scripts/ on path via #671 boot
        statusline_snapshot.write_snapshot(ws)
        return
    except ImportError as exc:
        warn("heartbeat_touch.statusline_ambient_import", f"{type(exc).__name__}: {exc}")
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError):
        # statusline never blocks tools — token-zero pin: a failed refresh
        # must stay silent on BOTH streams (hook output enters context =
        # token cost); the bare return keeps the handler out of the
        # silent-swallow class
        return
    try:
        with scripts_on_path():
            import hook_activation
        root = hook_activation.canonical_install_root()
        uv = shutil.which("uv")
        # the CODE stays the workspace data plane (deployed copy, else the
        # skill-root script); the canonical install only supplies the ENV
        # (yaml et al.) the bare `uv run --project <ws>` interpreter lacks.
        script = deployed if deployed.is_file() \
            else root / "scripts" / "statusline_snapshot.py"
        if uv is None or not script.is_file():
            return
        subprocess.run(
            [uv, "run", "--project", str(root), "python", str(script),
             str(ws)],
            capture_output=True, timeout=60, check=False)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError,
            KeyError, TypeError, AttributeError) as exc:
        # cosmetic face, never blocks tools
        warn("heartbeat_touch.statusline_uv_fallback", f"{type(exc).__name__}: {exc}")


utc_now = harness_common.utc_now_z  # #863 Family F: single source


def main() -> int:
    """The per-tool-use hook face, event-loop topology: the LIVE duty is
    the statusline snapshot refresh (the cockpit face, event-driven
    writes). The retired duties — runs/.heartbeat.json activity_ts
    maintenance and the durable sidecar pulse — died with the credential
    face; this hook no longer touches either file."""
    ws = Path.cwd()
    # statusline refresh: the cockpit face is event-driven (per tool use)
    try:
        _write_statusline_snapshot(ws)
    except Exception as exc:  # noqa: BLE001 — display never breaks the tool
        warn("heartbeat_touch.statusline_refresh", f"{type(exc).__name__}: {exc}")
    return 0



if __name__ == "__main__":
    sys.exit(main())
