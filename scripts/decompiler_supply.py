#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""decompiler_supply.py — the decompiler XOR family's supply face.

ONE family, three supply paths — exactly one satisfies it:

  1. local IDA   — the CLI ladder: IDA_HOME (bundle-aware) -> PATH names
                   (idat64/idat/ida64/ida) -> macOS <app-dir>/IDA*.app/
                   Contents/MacOS -> Linux roots (/opt, /usr/local, ~) ->
                   Windows Program Files.
  2. local Ghidra — analyzeHeadless; the CALLER passes the resolved path
                   (env_check owns the GHIDRA_HOME binding), so tests keep
                   monkeypatching the env_check global.
  3. the decompiler MCP — ghidra / ida-pro-vm / ida-pro-mcp registered on
                   any LIVE surface (workspace .mcp.json, plugin-carried,
                   user-scope ~/.claude.json — mcp_probe is the single
                   registry reader).

The Phase-0 CHOICE rides the decision_pending machinery (ONE pending
protocol, never a second one): an unsatisfied family yields a
PendingDecision document — install-ghidra / register-ida-pro-mcp /
provide-ida-path / static-only — that env_check carries into its snapshot
and stdout. Fail-open everywhere: a probe error counts as absent and never
crashes Phase 0.

This ladder is Phase 0's fast filesystem probe; init's deeper sweep
(toolchain._probe_local_ida — mdfind, brew cask) stays init's.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import decision_pending

#: CLI names a local IDA answers to, in ladder order (.exe forms are
#: appended on Windows for the literal root sweeps; shutil.which handles
#: PATHEXT on the PATH rung).
_IDA_PATH_NAMES: tuple[str, ...] = ("idat64", "idat", "ida64", "ida")

#: Probe roots — None = the platform defaults below; tests inject () to pin
#: "no IDA anywhere" (the GHIDRA_DEFAULT monkeypatch pattern).
_IDA_APP_DIRS: tuple[Path, ...] | None = None        # default: /Applications
_IDA_DIR_ROOTS: tuple[Path, ...] | None = None       # default: /opt, /usr/local, ~
_IDA_WINDOWS_ROOTS: tuple[Path, ...] | None = None   # default: Program Files (+x86)


def _is_exec_file(p: Path) -> bool:
    """A probeable executable file; probe errors are absent, never raised."""
    try:
        return p.is_file() and os.access(p, os.X_OK)
    except OSError:
        return False


def _ida_name_candidates() -> tuple[str, ...]:
    """File names a local IDA CLI can carry (ladder order)."""
    names = list(_IDA_PATH_NAMES)
    if os.name == "nt":
        names += [f"{n}.exe" for n in _IDA_PATH_NAMES]
    return tuple(names)


def _probe_ida_via_home(home_root: Path) -> Path | None:
    """IDA_HOME rung — bundle-aware: a .app bundle root resolves through
    Contents/MacOS, a bin/MacOS dir given directly resolves through itself,
    and the classic idabin shape is covered too."""
    for base in (home_root / "Contents" / "MacOS", home_root,
                 home_root / "idabin"):
        for name in _ida_name_candidates():
            cand = base / name
            if _is_exec_file(cand):
                return cand
    return None


def _probe_ida_via_path() -> Path | None:
    """PATH rung: idat64, idat, ida64, ida (first hit wins)."""
    for name in _IDA_PATH_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _probe_ida_via_bundles() -> Path | None:
    """macOS-app rung: <app-dir>/IDA*.app/Contents/MacOS/<cli>."""
    roots = _IDA_APP_DIRS if _IDA_APP_DIRS is not None \
        else (Path("/Applications"),)
    for root in roots:
        if not root.is_dir():
            continue
        for app in sorted(root.glob("IDA*.app")):
            for name in _ida_name_candidates():
                cand = app / "Contents" / "MacOS" / name
                if _is_exec_file(cand):
                    return cand
    return None


def _probe_ida_via_dirs() -> Path | None:
    """Linux-style rung: <root>/ida* install dirs carrying the CLI at the
    root, under bin/, or under idabin/ (missing roots are a no-op)."""
    roots = _IDA_DIR_ROOTS if _IDA_DIR_ROOTS is not None \
        else (Path("/opt"), Path("/usr/local"), Path.home())
    for root in roots:
        if not root.is_dir():
            continue
        for install in sorted(root.glob("ida*")):
            if not install.is_dir():
                continue
            for base in (install, install / "bin", install / "idabin"):
                for name in _ida_name_candidates():
                    cand = base / name
                    if _is_exec_file(cand):
                        return cand
    return None


def _probe_ida_via_windows_roots() -> Path | None:
    """Windows rung: Program Files/IDA*/<cli>."""
    roots = _IDA_WINDOWS_ROOTS if _IDA_WINDOWS_ROOTS is not None \
        else (Path("C:/Program Files"), Path("C:/Program Files (x86)"))
    for root in roots:
        if not root.is_dir():
            continue
        for install in sorted(root.glob("IDA*")):
            if not install.is_dir():
                continue
            for name in _ida_name_candidates():
                cand = install / name
                if _is_exec_file(cand):
                    return cand
    return None


def local_ida(home: str | None = None) -> Path | None:
    """A local IDA CLI path or None — the family's local-IDA supply.

    Ladder, first hit wins: IDA_HOME (bundle-aware) -> PATH -> macOS app
    bundles -> Linux install roots -> Windows Program Files. `home` is the
    caller-resolved IDA_HOME (env first, <ws>/.env fills gaps); None simply
    skips the rung. Fail-open: a probe error counts as absent."""
    try:
        if home and home.strip():
            hit = _probe_ida_via_home(Path(home).expanduser())
            if hit is not None:
                return hit
        hit = _probe_ida_via_path()
        if hit is not None:
            return hit
        for probe in (_probe_ida_via_bundles, _probe_ida_via_dirs,
                      _probe_ida_via_windows_roots):
            hit = probe()
            if hit is not None:
                return hit
    except (OSError, RuntimeError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        # supply info must never crash Phase 0
        from kunglao_log import warn
        warn("decompiler_supply.local_ida", f"{type(exc).__name__}: {exc}")
        return None
    return None


def mcp_decompiler_supply(ws: Path) -> bool:
    """MCP-first decompiler supply face: ghidra OR ida-pro-vm/ida-pro-mcp
    registered on ANY live surface — workspace .mcp.json, plugin-carried, or
    user-scope ~/.claude.json (where the live ida-pro-mcp entry lives; its
    deletion made a real supply invisible). Fail-open on config read
    errors. Both names accepted — the ida-pro-vm-only check was a false
    negative on a real supply."""
    try:
        import mcp_probe
        registered = mcp_probe.registered_names(ws)
        # registered is a name→config dict — setify for the intersection
        # (a dict & set raises TypeError, which the fail-open would swallow
        # into a constant False — a CI e2e failure's root cause)
        return bool(set(registered) & {"ghidra", "ida-pro-vm", "ida-pro-mcp"})
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        # supply info must never crash Phase 0
        from kunglao_log import warn
        warn("decompiler_supply.mcp", f"{type(exc).__name__}: {exc}")
        return False


def decompiler_supplies(ws: Path, ghidra_headless: Path | None,
                        ida_home: str | None = None) -> tuple[str, ...]:
    """The XOR family's SATISFIED supplies, named — single source for the
    typed row's detail AND the Phase-0 choice arming (never two drift-apart
    copies). One entry per present face:

      local Ghidra (analyzeHeadless at <path>) | local IDA at <path> |
      MCP ghidra/ida-pro-mcp
    """
    items: list[str] = []
    if ghidra_headless is not None and ghidra_headless.exists():
        items.append(f"analyzeHeadless at {ghidra_headless}")
    ida = local_ida(ida_home)
    if ida is not None:
        items.append(f"local IDA at {ida}")
    if mcp_decompiler_supply(ws):
        items.append("MCP ghidra/ida-pro-mcp")
    return tuple(items)


def lane_required(ws: Path) -> bool:
    """True when the workspace task_spec declares the decompiler lane.
    Unreadable/absent spec = not declared (fail-open to the historic
    degraded semantics; the declared contract is opt-in)."""
    try:
        import yaml as _y
        spec = _y.safe_load((Path(ws) / "task_spec.yaml").read_text(
            encoding="utf-8")) or {}
    except (OSError, ValueError):
        return False
    tools = spec.get("tools") if isinstance(spec, dict) else None
    if not isinstance(tools, dict):
        return False
    return str(tools.get("decompiler_lane", "")).lower() == "required"


# ---------- the Phase-0 decompiler CHOICE ----------
# An unsatisfied decompiler family used to degrade silently (fix prose on a
# non-blocking row). The operator is now ASKED: the choice rides the
# decision_pending machinery (the ONE pending-decision protocol, never a
# second one) into runs/.env-check.json under `pending_decisions` and a
# parseable stdout line; the analysis flow surfaces it via the native
# question capability. The T3 grading policy is untouched — the choice arms
# on the same FAIL row that already rides degraded.

#: Exact option keys (pinned by tests/test_env_check.py):
#: install-ghidra       agent-do; the platform command rides the context
#: register-ida-pro-mcp agent-do; the manifest register command rides the context
#: provide-ida-path     operator: IDA_HOME / an explicit idat64 path
#: static-only          accept the T3-restricted decompiler lane
_DECOMPILER_CHOICE_ID = "decompiler_supply"
_DECOMPILER_CHOICE_OPTIONS: tuple[str, ...] = (
    "install-ghidra", "register-ida-pro-mcp",
    "provide-ida-path", "static-only",
)

#: The re-entry guidance for the Phase-0 CHOICE. decision_pending's shared
#: template names a --resolve re-entry — env_check HAS no --resolve face;
#: the answer is applied as an action and Phase 0 re-runs.
ENV_SUPPLY_GUIDANCE = (
    "Phase 0 stays non-blocking: the decompiler lane rides T3-restricted "
    "until a supply exists. Collect the answer via the Claude Code native "
    "question capability (never script stdin), apply it — run the platform "
    "install command / register the MCP / write IDA_HOME=<ida root> into "
    "the workspace .env — then re-run env_check.")


def _ghidra_platform_install_command() -> str:
    """The per-platform Ghidra install command, EXTRACTED from the ONE
    decompiler NextAction text (single source — never a second hand-kept
    platform table; a text drift that loses the token degrades to the full
    command text, still honest)."""
    import toolchain  # lazy: the remediation text's single source
    action = toolchain._STATIC_NEXT_ACTIONS.get("decompiler")
    text = (action.command if action is not None else None) \
        or toolchain.fix_text("decompiler")
    pick = {"darwin": "brew install --cask ghidra",
            "win32": "choco install ghidra -y"}.get(
                sys.platform, "apt-get install -y ghidra")
    return pick if pick in text else text


def _ida_mcp_register_command() -> str:
    """The ida-pro-mcp registration command from the MCP manifest (the
    single source — never restated here)."""
    import mcp_probe
    for item in mcp_probe.MANIFEST:
        if item.name == "ida-pro-mcp":
            return item.register
    return ("claude mcp add --transport http ida-pro-mcp "
            "<ida-mcp-url>")


def supply_choice() -> decision_pending.PendingDecision:
    """The unsatisfied-family CHOICE: the operator picks a supply path or
    accepts static-only — never a silent degrade, never a silent default
    (a default IS the bug class: nobody was asked)."""
    ghidra_cmd = _ghidra_platform_install_command()
    mcp_cmd = _ida_mcp_register_command()
    return decision_pending.PendingDecision(
        decision_id=_DECOMPILER_CHOICE_ID,
        question=(
            "No decompiler supply found (local Ghidra, local IDA, and a "
            "registered ida-pro-mcp MCP are all absent) — the decompiler "
            "family is an XOR: exactly one supply satisfies it. Choose: "
            f"install-ghidra (agent-do: {ghidra_cmd}, then set GHIDRA_HOME), "
            f"register-ida-pro-mcp ({mcp_cmd}), provide-ida-path (set "
            "IDA_HOME=<ida root> in the workspace .env, or give an explicit "
            "idat64 path), or static-only (accept the T3-restricted "
            "decompiler lane)."),
        kind=decision_pending.KIND_CHOICE,
        options=_DECOMPILER_CHOICE_OPTIONS,
        default=None,  # must-ask: never a silent default
        context={"install_ghidra_command": ghidra_cmd,
                 "mcp_register_command": mcp_cmd},
    )


def family_unsatisfied(ws: Path, ptype: str | None,
                       ghidra_headless: Path | None,
                       ida_home: str | None = None) -> bool:
    """True iff the XOR family has NO supply on a workspace whose row arms
    it: desktop types require it outright (legacy semantics); the
    android-shaped branch (android or untyped — the same branch shape as
    env_check.check_ghidra_typed) requires it only for a native-.so sample;
    web never (no row — decompiler trials are meaningless there)."""
    if ptype == "web":
        return False
    if decompiler_supplies(ws, ghidra_headless, ida_home):
        return False
    if ptype in ("windows", "linux", "macos"):
        return True
    import toolchain  # lazy: the native-.so sample probe is toolchain's
    return bool(toolchain._probe_native_so(ws))


def pending_doc(ws: Path, ptype: str | None, ghidra_headless: Path | None,
                ida_home: str | None = None) -> dict | None:
    """The Phase-0 decompiler CHOICE document when the family is
    unsatisfied, else None (decision_pending machinery — the ONE pending
    protocol). Non-blocking by design: the choice rides the same FAIL row
    that already reports T3-restricted."""
    if not family_unsatisfied(ws, ptype, ghidra_headless, ida_home):
        return None
    return decision_pending.build_pending_doc(
        flow="env_check",
        workspace=str(ws),
        guidance=ENV_SUPPLY_GUIDANCE,
        decisions=[supply_choice()],
    )


def print_pending(pending: dict | None) -> None:
    """Emit the parseable stdout line when the choice is armed — one
    prefix + compact JSON, one line; the snapshot carries the same
    document under `pending_decisions`."""
    if pending is not None:
        print("PENDING_DECISIONS: " + json.dumps(pending, ensure_ascii=False))
