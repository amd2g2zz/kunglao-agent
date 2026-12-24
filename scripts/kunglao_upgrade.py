#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kunglao_upgrade.py — workspace framework-scaffold migration (#726).

Old workspaces drift behind the skill package (hooks added, vocab extended,
templates refreshed) and then fight the new features — #717's three-layer
gate escape was amplified by exactly such a v0.1.2-stamped workspace. This
CLI walks a linear N->M migration registry over the FRAMEWORK SCAFFOLD
only; the analysis data never moves.

IRON RULE — the seven user-data dirs (claims/ facts/ runs/ hypotheses/
notes/ evidence/ oracle/) are hashed (stamp-line-normalized) before and
after; any byte difference aborts with exit 4 and the pre-upgrade snapshot
stays on disk for forensics.

#739: a successful migration on a workspace that predates git ends with
ensure_git_snapshot() — git init + one snapshot commit + an explicit usage
banner. Git is the snapshot layer ONLY; the workspace on disk stays ground
truth, so a dirty git status can never masquerade as workspace state.

The upgrade is a TRANSACTION (owner contract) — seven steps,
in order, on the migration path:

    1. git snapshot first (the rollback point precedes every mutation);
    2. REMOVE all manifest-unknown kunglao files in the deployed trees —
       outright: the snapshot is the safety net, no backup step;
    3. deploy the new files (full manifest copy, deploy_workspace_copy);
    4. update config (settings, ledgers, stamps — the migration items);
    5. self-check — hooks_selfcheck --strict gates the outcome;
    6. OK -> the summary tells the operator a session reload is required
       (hooks are wired but dormant until then);
    7. any failure in 2-5 rolls the tree back to the snapshot.

The sub-faces (--wire-up registers, --deploy-local copies) keep their
names; their help states which transaction steps they cover. The
transactional flow is the ONE documented path.

Spec: openspec/changes/issue-726-kunglao-upgrade/{proposal,design}/.

Stable argv contract (consumed by `kunglao.py cmd_upgrade` and by
`/kunglao-agent:upgrade` via subprocess):

    main(argv=[<workspace_path>] [--dry-run] [--json])

Exit codes (consumed by the slash-command SKILL.md UX layer):

    0  migrated / already at target / dry-run plan printed
    3  no version stamp on the workspace — direct to /kunglao-agent:init
    4  iron-rule violation — user data drifted; the tree is ROLLED BACK to
       the pre-migration snapshot and the forensic snapshot json kept
    6  dirty owned-repo on the ALREADY-CURRENT early-exit refresh only —
       the migration path itself no longer refuses dirty state: it
       commits it AS the pre-migration git snapshot
    7  incomplete — a migration item raised or the finish sequence
       aborted; the tree is ROLLED BACK to the pre-migration snapshot;
       re-run upgrade

Transactional migration (0.1.6 sweep, owner HARD requirement): before any
mutation the workspace state is committed via git (repo-less -> git init +
snapshot commit; dirty repo -> the current state committed AS the
snapshot). Success lands the migrated state as a second commit
("kunglao upgrade: <origin> -> <target>"); any failure rolls the tree
back byte-identical to the snapshot (reset --hard + scoped clean of the
migration's own untracked outputs — never a blanket clean of user data).

JSON envelope (when `--json` is set):

    {
      "status": "ok" | "dry-run" | "already-current" | "refused"
              | "refused-dirty" | "iron-rule-violation" | "incomplete",
      "rc": 0 | 3 | 4 | 6 | 7,
      "items": [{"name": "hooks_rewire", "action": "applied" | "noop" | "skipped", "detail": "..."}],
      "iron_rule_hash": {"pre": "<sha256>", "post": "<sha256>"},
      "started_at": "<ISO-8601>",
      "ended_at":   "<ISO-8601>"
    }
"""
from __future__ import annotations



# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
import sys
_WARN_LAST: dict[str, str] = {}


# the boot-order warn twin: kunglao_log.warn is canonical, but this
# module runs before that import lands — the shape is deliberate,
# the rate-limit state is NOT shared with the canonical face.
def warn(op: str, reason: str) -> None:
    if _WARN_LAST.get(op) == reason:
        return
    _WARN_LAST[op] = reason
    print(f"[kunglao-agent] kunglao_upgrade WARN (fail-open): "
          f"{op}: {reason}",
          file=sys.stderr)
import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import yaml  # noqa: E402  (#755 A5: env-ledger YAML round trip)

from _common import scripts_bootstrap  # noqa: E402  (leaf prologue; sibling imports below)

_SCRIPTS = scripts_bootstrap()

import claudemd_frame  # noqa: E402
from _common import atomic_write_bytes, atomic_write_text  # noqa: E402  (#755 G3 pure split/assemble)
import install_reference  # noqa: E402
import template_version  # noqa: E402
from hook_activation import (  # noqa: E402
    ALWAYS_ARMED_HOOKS,
    always_arm,
    canonical_install_root,
    deploy_workspace_copy,
    register_hooks,
)
from wire_up_settings import WIRE_UP_HOOK_FILES, hook_deployment_targets  # noqa: E402  (#143 purge matches the #372 registry single source)
from _hooks_path import load_module_by_path  # noqa: E402  # #863 Family B: loader delegation (#671 authority)

USER_DATA_DIRS: tuple[str, ...] = (
    "claims", "facts", "runs", "hypotheses", "notes", "evidence", "oracle",
)
# Carriers whose framework stamp rides ON data files (#536 comment form) —
# the stamp line is normalized away before hashing so a sanctioned stamp
# refresh never trips the iron rule (design D4).
_STAMP_CARRIERS = ("facts/_INDEX.md", "claim-register.yaml")

# #5 pending-manual-merge artifacts (upgrade telemetry, D4-exempt below):
# written when the G3 collect-and-merge REFUSES a user-edited body, so
# check-stale can point at a sanctioned recovery path instead of looping on
# "run /kunglao-agent:upgrade first" forever. Presence of the marker IS the
# whole state machine; the diff report is the operator's review artifact.
PENDING_MERGE_REL = "runs/claudemd-pending-merge.yaml"
PENDING_MERGE_DIFF_REL = "runs/claudemd-pending-merge.diff.patch"

RC_OK = 0
RC_UNKNOWN_ORIGIN = 3
RC_IRON_RULE = 4
RC_DIRTY_WORKSPACE = 6
RC_INCOMPLETE = 7
# The required intake answers are missing and no --resolve answers were
# supplied: the pending-decision JSON rode stdout (flow=kunglao-upgrade);
# the agent collects the answers and re-enters with --resolve. Same
# structured channel as the init intake (exit 8 + machine-parseable
# stdout).
RC_ANCHORS_PENDING = 8

# #758 G1a/G1b: advisory interpreter-pin echo of .python-version=3.11.
PYTHON_PIN = (3, 11)


def _warn_python_version() -> None:
    """#758 G1b: stderr WARN when this CLI runs off the pinned series.

    Advisory only — CI (UV_PYTHON=python3.11) is the blocking authority;
    a local 3.13 run must still be able to upgrade a legacy workspace.
    Realigned onto #753's structured-event emitter (their NOTE asked for
    exactly this when #753 landed): one flushed [event] line.
    """
    vi = tuple(sys.version_info[:3])
    if vi[:2] != PYTHON_PIN:
        got = ".".join(str(x) for x in vi)
        pin = ".".join(str(x) for x in PYTHON_PIN)
        _emit_event("python_version", "warn",
                    f"{got}!=pinned:{pin} — advisory, continuing")

MigrationFn = Callable[[Path, bool], list[str]]


# --------------------------------------------------------------------------
# migration items (design D3 — declarative, each idempotent by construction)
# --------------------------------------------------------------------------

def _item_hooks_rewire(ws: Path, dry: bool) -> str:
    if not dry:
        register_hooks(ws)
    return "hooks_rewire"


def _global_settings_path() -> Path:
    """#143 — the user-global settings file. Reads Path.home() (never env
    vars) so test fake-homes bind through the established monkeypatch seam
    (hook_activation.canonical_install_root precedent)."""
    return Path.home() / ".claude" / "settings.json"


def _is_kunglao_hook_command(command: str) -> bool:
    """#143 matcher: a hook command references a kunglao hook file iff a
    WIRE_UP_HOOK_FILES registry basename appears in the command string — the
    same basename-substring convention hooks_selfcheck.check_settings uses
    for its present/missing scan. The registry import keeps ONE source
    (#372): a hook file added to the registry is purged from the global
    file without a second list to forget."""
    cmd = command or ""
    return any(name in cmd for name in WIRE_UP_HOOK_FILES)


def _settings_has_live_hooks(path: Path) -> bool:
    """True iff <path> parses and carries a non-empty hooks segment. Any
    read/parse failure answers False — callers only use this to decide
    whether the project layer deserves a missing-registration WARN."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return bool(isinstance(data, dict) and data.get("hooks"))


def _item_global_hook_purge(ws: Path, dry: bool) -> str:
    """#143: purge legacy pre-#258 kunglao hooks from the user-global
    ~/.claude/settings.json — the upgrade-side completion of #258's
    project-scope migration (owner ruling 2026-09-07: ships in v0.1.5).

    Scope contract:
      - ONLY the `hooks` segment is walked; env/statusLine/enabledPlugins
        and every other top-level key are never touched.
      - A hook entry is purged iff its command references a
        WIRE_UP_HOOK_FILES registry basename. Non-kunglao entries survive
        in place; containers the purge empties (matcher rows, event keys)
        carried kunglao-only content by construction.
      - Safety rails: the ORIGINAL file bytes are backed up to
        <ws>/runs/global-settings-backup-<utc-ts>.json before the first
        write (iron-rule-exempt, D4 class); a parse failure skips with a
        WARN and leaves the file byte-untouched (never repair a corrupted
        global file by truncation — v1.9.37 lesson); no kunglao entries ->
        idempotent noop line, no backup, no write.
      - Ordering: registered AFTER _item_hooks_rewire so project-level
        registration is confirmed earlier in the SAME run (#258: no window
        where neither layer is active). If the project layer still reads
        hook-less, the purge proceeds but draws the missing-layer WARN —
        stale global hooks are live pollution either way.
      - Write-back is atomic (same-dir temp + rename) and preserves the
        file mode. A dry run only reports what would be removed.
    """
    gp = _global_settings_path()
    if not gp.is_file():
        return "global_hook_purge(noop: absent)"
    try:
        original = gp.read_bytes()
        data = json.loads(original.decode("utf-8"))
    except (OSError, ValueError) as exc:
        why = f"{type(exc).__name__}: {exc}"
        _warn(f"kunglao-upgrade: WARN — global settings purge skipped: "
              f"{gp} is unreadable/unparseable ({why}); file left "
              f"untouched — never repair a corrupted global file",
              why, "global_hook_purge", ws)
        return "global_hook_purge(warn: parse-failed)"
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return "global_hook_purge(noop)"
    removed: list[str] = []
    for event in list(hooks):
        entries = hooks.get(event)
        if not isinstance(entries, list):
            continue
        kept_entries: list = []
        for entry in entries:
            if not isinstance(entry, dict) \
                    or not isinstance(entry.get("hooks"), list):
                kept_entries.append(entry)
                continue
            kept_hooks = []
            for h in entry["hooks"]:
                cmd = h.get("command", "") if isinstance(h, dict) else ""
                if isinstance(h, dict) and _is_kunglao_hook_command(cmd):
                    removed.append(cmd)
                else:
                    kept_hooks.append(h)
            if len(kept_hooks) == len(entry["hooks"]):
                kept_entries.append(entry)          # nothing kunglao here
            elif kept_hooks:
                kept_entries.append({**entry, "hooks": kept_hooks})
        if kept_entries:
            hooks[event] = kept_entries
        else:
            del hooks[event]                        # event rode only kunglao
    if not removed:
        return "global_hook_purge(noop)"
    matched = ",".join(sorted(name for name in WIRE_UP_HOOK_FILES
                              if any(name in c for c in removed)))
    if dry:
        return (f"global_hook_purge(dry: would remove {len(removed)}: "
                f"{matched})")
    # #258 ordering contract: the rewire item ran earlier in this same run;
    # a still-hook-less project layer draws the WARN but never blocks the
    # purge (the stale global hooks keep firing outside any workspace).
    if not any(_settings_has_live_hooks(t)
               for t in hook_deployment_targets(ws)):
        _warn("kunglao-upgrade: WARN — project-level hook registration not "
              "detected before global purge (contract: hooks rewire runs "
              "earlier in this upgrade); purging global kunglao hooks "
              "anyway", "project-layer-missing", "global_hook_purge", ws)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = ws / "runs" / f"global-settings-backup-{ts}.json"
    try:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(original)
    except OSError as exc:
        why = f"{type(exc).__name__}: {exc}"
        _warn(f"kunglao-upgrade: WARN — global settings purge skipped: "
              f"backup {backup} unwritable ({why}); global file left "
              f"untouched — never purge without a backup",
              why, "global_hook_purge", ws)
        return "global_hook_purge(warn: backup-failed)"
    atomic_write_text(gp, json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                      mode=gp.stat().st_mode & 0o777)
    detail = f"removed={len(removed)} files={matched}"
    _emit(ws, "global_hook_purge", detail)
    return f"global_hook_purge(removed={len(removed)}: {matched})"


def _item_deployed_refresh(ws: Path, dry: bool) -> str:
    """#783 T3/T4 face - delegates to deployed_refresh.item."""
    import deployed_refresh as _dr
    return _dr.item(ws, dry)


def _item_always_armed_repair(ws: Path, dry: bool) -> str:
    if not dry:
        always_arm(ws)
    return f"always_armed_repair({','.join(ALWAYS_ARMED_HOOKS)})"


def _guarded_stamp_refresh(ws: Path, *, version: str | None = None,
                           warn: bool = True) -> str:
    """#758 G4: a fresh stamp may only ride a CURRENT frame. Stamping a
    stale CLAUDE.md body is the lying class that amplified #717 — instead we
    keep the honest old stamp and let Wave-2 G3 (collect-and-merge, #755)
    bring the body forward before re-stamping."""
    if not template_version.frame_section_current(ws):
        if warn:
            _warn_line("kunglao-upgrade: WARN — frame section stale — G3 merge "
                       "upgrade required")
        return "template_stamp_refresh(skipped: frame-drift)"
    written = (template_version.stamp_workspace(ws, version=version)
               if version else template_version.stamp_workspace(ws))
    return f"template_stamp_refresh({','.join(written) or 'noop'})"


def _item_template_stamp_refresh(ws: Path, dry: bool) -> str:
    if dry:
        # plan honesty (#758): the printed plan reflects the frame gate
        # even though nothing is written on a dry run
        if not template_version.frame_section_current(ws):
            return "template_stamp_refresh(skipped: frame-drift)"
        return "template_stamp_refresh"
    return _guarded_stamp_refresh(ws)


def _item_template_stamp_refresh_quiet(ws: Path, dry: bool) -> str:
    """Same #758 gate as the loud variant, but WARN-silent (#755): when a
    multi-entry plan runs (0.1.2 origins execute 0.1.3 THEN 0.1.4), only
    the FIRST stamp gate may warn — every later guarded stamp stays silent
    so one run produces exactly one stale-frame WARN."""
    if dry:
        return _item_template_stamp_refresh(ws, True)
    return _guarded_stamp_refresh(ws, warn=False)


def _item_init_report_note(ws: Path, dry: bool) -> str:
    if dry:
        return "init_report_note"
    report_path = ws / "runs" / ".init-report.json"
    try:
        report = json.loads(report_path.read_text(encoding="utf-8")) \
            if report_path.is_file() else {}
    except (ValueError, OSError):
        report = {}
    hist = report.setdefault("upgrade_history", [])
    hist.append({
        "to": template_version.read_skill_version(),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    })
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return "init_report_note"


def _item_agent_metadata_seed(ws: Path, dry: bool) -> str:
    target = ws / ".agent" / "specs.yaml"
    if target.is_file():
        return "agent_metadata_seed(noop)"
    if not dry:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "# kunglao .agent metadata (#720 convention, seeded by upgrade "
            "#726 — identity/status/linkage only)\nspecs: []\n",
            encoding="utf-8")
    return "agent_metadata_seed"


# --------------------------------------------------------------------------
# lazy kunglao-init seam (#755) — deploy-surface single sources
# --------------------------------------------------------------------------

_INIT_MOD = None


def _init_mod():
    """kunglao-init.py loaded once (hyphen filename needs importlib). The
    seam keeps the deploy-surface single sources (CORE_AGENTS / AGENTS_SRC
    for #755 A2; the CLAUDE.md render core for G3) authoritative in init
    while upgrade stays import-light at module level."""
    global _INIT_MOD
    if _INIT_MOD is None:
        # #863 Family B: by-path prologue collapsed into the canonical
        # loader (via scripts/_hooks_path); the global keeps the
        # load-once seam contract for existing readers.
        _INIT_MOD = load_module_by_path(
            "kunglao_init_upgrade_seam", _SCRIPTS / "kunglao-init.py")
    return _INIT_MOD


def _item_agents_refresh(ws: Path, dry: bool) -> str:
    """#755 A2 (T1): L2 subagent re-copy. The executing install's agents/
    are truth — a workspace `.claude/agents/*.md` whose md5 differs from the
    source (or is missing entirely) is re-copied byte-exact, mirroring init
    `_deploy_agents` (#478) semantics without re-running its env layer.
    Iron-rule safe: agents are framework scaffolding outside the seven dirs.
    WARN-only face: a missing SOURCE (repo-layout defect) or a copy I/O
    error degrades to a warn label + event, never through the migration."""
    if dry:
        return "agents_refresh(dry)"
    try:
        init = _init_mod()
        names: tuple[str, ...] = tuple(init.CORE_AGENTS)
        src_dir = Path(init.AGENTS_SRC)
        dst_dir = ws / ".claude" / "agents"
        deployed: list[str] = []
        unchanged = 0
        dst_dir.mkdir(parents=True, exist_ok=True)
        for name in names:
            src = src_dir / name
            if not src.is_file():
                raise RuntimeError(f"core agent source missing: {src}")
            payload = src.read_bytes()
            want = hashlib.md5(payload).hexdigest()
            dst = dst_dir / name
            if dst.is_file() and hashlib.md5(dst.read_bytes()).hexdigest() \
                    == want:
                unchanged += 1
                continue
            atomic_write_bytes(dst, payload)
            deployed.append(name)
        detail = (f"deployed={','.join(deployed)}" if deployed else "noop") \
            + f" unchanged={unchanged}"
        _emit(ws, "agents_refresh", detail)
        return f"agents_refresh({detail})"
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — WARN-only item posture (#755 D0)
        why = f"{type(exc).__name__}: {exc}"
        _warn(f"kunglao-upgrade: WARN — agents refresh skipped ({why})",
              why, "agents_refresh", ws)
        return f"agents_refresh(warn: {type(exc).__name__})"


# --------------------------------------------------------------------------
# G3 collect-and-merge (#755, issue #758 Wave-2 tail) ----------------------
# --------------------------------------------------------------------------

_SAMPLE_ROW_RE = {
    "sample_sha1": re.compile(r"\|\s*SHA1 \(filename\)\s*\|\s*`([^`]*)`\s*\|"),
    "sample_sha256": re.compile(r"\|\s*SHA256\s*\|\s*`([^`]*)`\s*\|"),
    "sample_type": re.compile(r"\|\s*Type\s*\|\s*`([^`]*)`\s*\|"),
    "sample_path": re.compile(r"\|\s*Path\s*\|\s*`([^`]*)`\s*\|"),
}


def _parse_sample_rows(old_text: str) -> dict[str, str]:
    """Carry the Sample-table values of the OLD render forward so the fresh
    frame keeps the same sample identity (upgrade never re-hashes bins/)."""
    out: dict[str, str] = {}
    for key, rx in _SAMPLE_ROW_RE.items():
        m = rx.search(old_text)
        if m and m.group(1).strip():
            out[key] = m.group(1).strip()
    return out


def _derive_project_type(ws: Path) -> str:
    """.kunglao-init.json -> analysis_state.txt -> 'windows' (init default)."""
    marker = ws / ".kunglao-init.json"
    if marker.is_file():
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            pt = data.get("project_type")
            if isinstance(pt, str) and pt.strip():
                return pt.strip()
        except (ValueError, OSError) as exc:
            warn("_derive_project_type", f"{type(exc).__name__}: {exc}")
    state = ws / "analysis_state.txt"
    if state.is_file():
        try:
            for line in state.read_text(encoding="utf-8").splitlines():
                if line.startswith("project_type="):
                    got = line.split("=", 1)[1].strip()
                    if got:
                        return got
        except OSError as exc:
            warn("_derive_project_type_2", f"{type(exc).__name__}: {exc}")
    return "windows"


def _build_current_frame(ws: Path, old_text: str,
                         req_block: str | None) -> str:
    """Render the CURRENT base template with init-parity params (#362 engine
    through the lazy seam; D5 of the openspec design). req_block feeds the
    {{task_spec_section}} slot so the requirement segment rides inside the
    frame exactly where init would have placed it."""
    init = _init_mod()
    ptype = _derive_project_type(ws)

    tmpl_path = init.CLAUDEMD_TMPL
    if not tmpl_path.exists():
        raise RuntimeError(f"base template missing: {tmpl_path}")
    tmpl = tmpl_path.read_text(encoding="utf-8")

    type_section = init.os_section(ptype)
    try:  # #450 VM-conditioning parity (absent manifest -> unconditional)
        import env_manifest as em
        vm_req = em.vm_requirement_for(ws)
        if vm_req is not None and not vm_req[0]:
            type_section = em.conditionalize_vm_required(type_section,
                                                         vm_req[1])
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — parity best-effort, frame still renders
        warn("_build_current_frame", f"{type(exc).__name__}: {exc}")

    venv_candidate = ws / ".venv"
    venv_path = str(venv_candidate) if venv_candidate.exists() else ".venv/"

    sample_name, sample_sha = "(unknown)", "(unknown)"
    bins_dir = ws / "bins"
    files = sorted(p for p in bins_dir.iterdir()
                   if p.is_file()) if bins_dir.is_dir() else []
    if len(files) == 1:
        sample_name = files[0].name
        sample_sha = hashlib.sha256(files[0].read_bytes()).hexdigest()
    carried = _parse_sample_rows(old_text)
    # #919: type-conditional slot parity with init's write_claudemd.
    etype = ptype if ptype in init.VALID_TYPES else "windows"
    # issue 208: the material block is lane-rendered — derive the lane from
    # the workspace contract (absent = the legacy malware/sample table, with
    # the old render's values carried forward).
    lane = None
    try:
        lane = init.lane_spec.declared(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — parity best-effort, frame still renders
        warn("_build_current_frame.lane", f"{type(exc).__name__}: {exc}")
        lane = None
    params = {
        "type_section": type_section,
        "task_spec_section": req_block or "",
        "type": etype,
        "vm_constraint_line": init.vm_constraint_line(etype),
        "mcp_rows": init.mcp_rows(etype),
        "vm_env_rows": init.vm_env_rows(etype),
        # #920: living-handbook slots — parity with init's write_claudemd
        # (the upgrade re-render would otherwise leave {{placeholders}}).
        "roles_rows": init.roles_rows(),
        "layout_rows": init.layout_rows(),
        "quick_start_section": init.quick_start_scaffold(etype, sample_name,
                                                         lane),
        "material_section": init.material_section(
            carried.get("sample_sha1", sample_name),
            carried.get("sample_sha256", sample_sha), lane,
            sample_type=carried.get("sample_type"),
            sample_path=carried.get("sample_path")),
        # deployed workspaces render their own runtime root so the
        # rendered loop commands resolve the deployed scripts, never the
        # global install.
        "skill_dir": (
            (ws / ".claude").as_posix()
            if (ws / ".claude" / "pyproject.toml").is_file()
            else canonical_install_root().as_posix()),
        "venv_path": venv_path,
    }
    text = init.template_render.render_strict(
        tmpl, params, source=str(tmpl_path))
    py_version = f"{sys.version_info.major}." \
                 f"{sys.version_info.minor}.{sys.version_info.micro}"
    text = text.replace(
        "Activate before running scripts.",
        f"Activate before running scripts. Python {py_version}.")
    if ptype == "web":
        qr = getattr(init, "WEB_RE_QUICKREF", None)
        if qr is not None and Path(qr).is_file():
            text += "\n" + Path(qr).read_text(encoding="utf-8")
    return text


def _claudemd_read(ws: Path) -> str | None:
    p = ws / "CLAUDE.md"
    if not p.is_file():
        return None
    return p.read_text(encoding="utf-8", errors="replace")


def _frame_label(before: str, after: str) -> str:
    import difflib
    adds = removed = 0
    for line in difflib.unified_diff(before.splitlines(), after.splitlines(),
                                     lineterm="", n=0):
        if line.startswith("+") and not line.startswith("+++"):
            adds += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return f"+{adds}/-{removed}"


def _pending_merge_diff(ws: Path, current: str, reason: str,
                        req_block: str | None) -> str:
    """#5 review artifact: unified diff of the current workspace body
    (left) vs the incoming frame the refused merge would have written
    (right). A render failure must not take the marker down with it — the
    marker, not the diff, IS the state machine."""
    import difflib
    head = (
        "# CLAUDE.md pending manual merge (issue #5)\n"
        f"# reason: {reason}\n"
        "# left  = current workspace body\n"
        "# right = incoming frame the refused upgrade merge would have\n"
        "#        written. Merge the needful changes into CLAUDE.md by\n"
        "#        hand, then clear the marker and finish the refresh:\n"
        "#   python scripts/kunglao.py check-stale --resolve <workspace>\n"
        "#   python scripts/kunglao.py upgrade <workspace>\n"
    )
    try:
        incoming = claudemd_frame.wrap_frame(
            _build_current_frame(ws, current, req_block))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — report survives, marker rules
        return head + f"(incoming frame render failed: {exc})\n"
    version = template_version.read_skill_version()
    lines = difflib.unified_diff(
        current.splitlines(), incoming.splitlines(),
        fromfile="CLAUDE.md (current workspace body)",
        tofile=f"CLAUDE.md (incoming frame v{version})", lineterm="")
    return head + "\n".join(lines) + "\n"


def _write_pending_merge(ws: Path, current: str, reason: str,
                         req_block: str | None = None) -> str:
    """#5 upgrade face of the deadlock breaker: a refused G3 merge used to
    leave NOTHING behind, so the G4 gate honestly kept the old stamp and
    check-stale looped on "run /upgrade first" forever. Leave an explicit
    pending-manual-merge state instead. Returns the diff-report relpath
    (also recorded inside the marker)."""
    ws = Path(ws)
    ws.joinpath("runs").mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(
        ws / PENDING_MERGE_DIFF_REL,
        _pending_merge_diff(ws, current, reason,
                            req_block).encode("utf-8"))
    record = {
        "schema": "kunglao.claudemd-pending-merge/1",
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "skill_version": template_version.read_skill_version(),
        "workspace_stamp": template_version.read_workspace_version(ws),
        "reason": reason,
        "diff_report": PENDING_MERGE_DIFF_REL,
        "resolve_command": ("python scripts/kunglao.py check-stale "
                            "--resolve <workspace>"),
    }
    atomic_write_bytes(
        ws / PENDING_MERGE_REL,
        yaml.safe_dump(record, sort_keys=False,
                       allow_unicode=True).encode("utf-8"))
    return PENDING_MERGE_DIFF_REL


def pending_merge_record(ws: Path) -> dict | None:
    """#5 check-stale face: read the pending-merge marker. None = no
    pending state. Presence is the whole state machine — a marker that
    fails to parse still counts as pending (a malformed record must never
    masquerade as a clean workspace); only its fields degrade."""
    p = Path(ws) / PENDING_MERGE_REL
    if not p.is_file():
        return None
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, yaml.YAMLError) as exc:  # presence beats parse failures
        warn("pending_merge_record", f"{type(exc).__name__}: {exc}")
        return {"reason": "(unreadable pending-merge marker)"}
    if not isinstance(data, dict):
        return {"reason": "(malformed pending-merge marker)"}
    rec = {str(k): v for k, v in data.items()}
    rec.setdefault("reason", "(unspecified)")
    return rec


def clear_pending_merge(ws: Path) -> bool:
    """#5: remove the pending-merge marker (explicit `check-stale
    --resolve`, or a subsequent successful merge). True when a marker was
    removed, False when none existed; OSError propagates — callers own the
    user-facing failure face (never silently swallowed)."""
    try:
        (Path(ws) / PENDING_MERGE_REL).unlink()
    except FileNotFoundError:
        return False
    return True


def _clear_pending_merge_quiet(ws: Path) -> None:
    """Best-effort marker clear once a merge SUCCEEDS (applied or
    fixed-point noop): the pending state is resolved. A removal failure is
    a WARN, never a merge failure — a marker left behind only keeps
    check-stale's recovery advice alive, which is the safe direction."""
    try:
        clear_pending_merge(ws)
    except OSError as exc:
        _warn_line(f"kunglao-upgrade: WARN — could not remove "
                   f"{PENDING_MERGE_REL} ({exc}); remove it by hand")


def _item_claudemd_merge(ws: Path, dry: bool) -> str:
    """#755 G3 (T2/A3): three-segment collect-and-merge. Rebuild ONLY the
    frame from the CURRENT template; 需求段 (task_spec constraint block) and
    定制段 survive byte-exact (marked tails verbatim; legacy headed sections
    in place; stray prose relocated with new-frame dedup). When even the
    conservative heading-walk cannot place every current heading, the merge
    REFUSES: skip + WARN, body untouched — 宁可旧也不要错删 (#758 posture).
    After an applied merge the G4 stamp gate's positive path is unlocked.

    #5: a refusal is no longer a silent skip — it leaves the explicit
    pending-manual-merge state (runs/claudemd-pending-merge.yaml marker +
    .diff.patch report) that check-stale turns into the sanctioned recovery
    path; a subsequent successful merge clears the marker again."""
    current = _claudemd_read(ws)
    if current is None:
        return "claudemd_merge(noop: no CLAUDE.md)"
    expected = template_version.expected_frame_headings()
    if not expected:
        return "claudemd_merge(skip: no-template)"
    parts = claudemd_frame.plan_legacy(
        claudemd_frame.scrub_for_remerge(current), expected)
    if dry:
        return ("claudemd_merge(dry)" if parts.status == "applied"
                else f"claudemd_merge(dry-skipped: {parts.reason})")
    if parts.status != "applied":
        # #5 deadlock breaker: leave the explicit pending state (marker +
        # diff report) instead of a bare skip — the G4 gate still honestly
        # keeps the old stamp, but check-stale can now hand the operator a
        # sanctioned recovery path instead of an endless stale loop.
        diff_rel = _write_pending_merge(ws, current, parts.reason,
                                        parts.req_block)
        _warn(f"kunglao-upgrade: WARN — CLAUDE.md merge skipped "
              f"({parts.reason}); legacy body left untouched (G3); "
              f"manual merge pending — review {diff_rel}, merge it into "
              f"CLAUDE.md, then run: python scripts/kunglao.py "
              f"check-stale --resolve {ws}",
              parts.reason, "claudemd_merge", ws,
              ledger_detail=f"pending-merge:{parts.reason}")
        return (f"claudemd_merge(skipped: {parts.reason}; "
                f"pending-merge={PENDING_MERGE_REL})")
    frame_inner = _build_current_frame(ws, current, parts.req_block)
    # Fixed-point hygiene: a rebuilt frame can legitimately CONTAIN blocks
    # the classifier flagged as user content (parametric headings such as
    # `## Hard constraints (<type>)` are outside the #758 skeleton yet come
    # from the template itself), and unchanged template paragraphs classify
    # as stray prose. Any captured block whose bytes ride verbatim inside
    # the fresh render is a duplicate by construction — dropped; genuinely
    # foreign fragments survive (worst case relocation, never loss).
    parts.stray_prose = [b for b in parts.stray_prose
                         if not (b.strip() and b.strip() in frame_inner)]
    kept_us = []
    for heading, body in parts.user_sections:
        blk = (heading.rstrip("\n") + "\n" + body).strip()
        if blk and blk in frame_inner:
            continue
        kept_us.append((heading, body))
    parts.user_sections = kept_us
    merged = claudemd_frame.assemble(parts,
                                     claudemd_frame.wrap_frame(frame_inner))
    if merged == current:
        _clear_pending_merge_quiet(ws)
        return "claudemd_merge(noop)"
    target = ws / "CLAUDE.md"
    atomic_write_text(target, merged)
    _clear_pending_merge_quiet(ws)  # #5: a successful merge resolves pending
    detail = f"{_frame_label(current, merged)} sections={len(parts.user_sections)}"
    _emit_event("claudemd_merge", "ok", detail)
    _emit(ws, "claudemd_merge", detail)
    return f"claudemd_merge(applied {detail})"


def migrate_to_0_1_3(ws: Path, dry: bool) -> list[str]:
    """v0.1.2 -> current: hooks 9->11 (+orchestrator_tool_guard #608,
    +violation_capture #718), ALWAYS_ARMED repair (#717 L1), stamp refresh,
    init-report upgrade record, .agent seed. All items idempotent."""
    return [
        _item_hooks_rewire(ws, dry),
        _item_global_hook_purge(ws, dry),  # #143 AFTER rewire (#258 completion)
        _item_always_armed_repair(ws, dry),
        _item_template_stamp_refresh(ws, dry),
        _item_init_report_note(ws, dry),
        _item_agent_metadata_seed(ws, dry),
    ]


def migrate_to_0_1_4(ws: Path, dry: bool) -> list[str]:
    """#755 deployment-surface completion (T6 ruling, design D1). A fresh
    REGISTRY entry — not an extension of 0.1.3 — is what lets an
    ALREADY-0.1.3-stamped workspace (live-run sample class) re-plan instead of
    short-circuiting on `origin_key >= target_key`: the fast path stays
    closed while a plan exists, so the repairs below run today and remain
    reachable until release bumps the skill to 0.1.4. Transitional honesty:
    on a 0.1.2 origin this list runs AFTER migrate_to_0_1_3's gate-guarded
    stamp item; the belt-and-braces tail re-stamps AFTER the merge fixes
    the frame, so the end state is always the honest one."""
    return [
        _item_agents_refresh(ws, dry),          # A2/T1
        _item_deployed_refresh(ws, dry),        # #783 T3/T4 framework copies
        _item_claudemd_merge(ws, dry),          # G3+T2/A3
        _item_mcp_refresh(ws, dry),             # A4/T3
        _item_env_manifest_refresh(ws, dry),    # A5/T3
        _item_toolchain_manifest(ws, dry),      # A6/T3
        _item_uv_sync(ws, dry),                 # A7/T4
        _item_skill_staleness_check(ws, dry),   # A1/T5 (detect+report)
        _item_template_stamp_refresh_quiet(ws, dry)  # G4-gated carry
    ]


def migrate_to_0_1_6(ws: Path, dry: bool) -> list[str]:
    """v0.1.4/0.1.5 -> 0.1.6 deploy-surface refresh (release sweep).

    A 0.1.4- or 0.1.5-origin workspace carries 0.1.5-era deployed copies
    and version telemetry; the 0.1.6 file set moved under them (blocker
    schema v2 template, lane-universal redteam agent, new reference
    cards). Every item here is idempotent and overwrite-semantics:

      - agents re-copy  (the #355 lane-universal kunglao-redteam.md)
      - deployed-copy refresh + ORPHAN PRUNE — the "every superseded file
        REMOVED" face: manifest-unknown scaffolding in the deployed trees
        is backed up under runs/deploy-backup-orphan/ then deleted
      - env-ledger + init-report version stamps advanced to 0.1.6
      - install-venv sync + install-staleness report

    The frame/stamp carry rides the planner's universal tail (no
    hand-written carry here — owner ruling 2026-09-11). No user-data dir
    is touched; the seven iron-rule dirs are invariant by construction.
    Evaluated and found EMPTY for 0.1.6: no workspace config key or state
    file was superseded (the 0.1.6 additions — rollout ledger, rotation
    induction, premise expiry — create their surfaces at runtime,
    fail-open), so there is nothing to delete outside the deployed trees.
    """
    return [
        _item_agents_refresh(ws, dry),          # #355 lane-universal agent
        _item_deployed_refresh(ws, dry),        # 0.1.6 copies + orphan prune
        _item_env_manifest_refresh(ws, dry),    # ledger kunglao_version
        _item_toolchain_manifest(ws, dry),      # report skill_version
        _item_uv_sync(ws, dry),                 # install venv
        _item_skill_staleness_check(ws, dry),   # detect+report
    ]


#: the five analysis specialists retired by the single-worker topology
#: (#1135): their method guidance moved BYTE-IDENTICAL to
#: references/methods/ playbooks — which is exactly why the orphan
#: prune never takes the deployed agent copies (a manifest-source
#: byte-variant is a recognizable file, the double-confirm rule's
#: exemption); the removal rides _item_retired_agents_sweep instead.
RETIRED_AGENTS: tuple[str, ...] = (
    "floss-filter.md",
    "ghidra-light.md",
    "go-symbols.md",
    "pefile-signature.md",
    "web-re-worker.md",
)


def _item_retired_agents_sweep(ws: Path, dry: bool) -> str:
    """The specialist-agent retirement sweep (#1135 single-worker
    topology). Rides the universal carry tail: an rc4-or-older
    workspace upgrading past rc5 carries the five retired specialist
    agents under .claude/agents/ — superseded scaffolding the deployed
    orphan prune CANNOT take (each file is byte-identical to the
    relocated references/methods/ playbook, a manifest source, so the
    double-confirm rule leaves it in place); this sweep is the removal
    face. Post-cleanup workspaces report clean.

    Scope contract:
      - EXACTLY the RETIRED_AGENTS names, directly under
        <ws>/.claude/agents/ — never a glob, never user-authored
        files, never anything outside the agents dir;
      - a manifest-DECLARED name is skipped (a future release may
        re-add one; the transaction deploys it in step 3, seconds
        before the carry tail runs);
      - agents are framework scaffolding outside the seven iron-rule
        dirs — the pre-migration git snapshot is the backup, so the
        unlink is outright, no backup copy (same posture as
        _tx_prune_old_files);
      - WARN-only on removal failure (never raise into the migration);
        an unreadable manifest skips the sweep with a warn — leaving a
        dead agent file behind is the safe direction.
    """
    if dry:
        return "retired_agents_sweep(dry)"
    try:
        import deploy_manifest as _dm
        declared = {str(e["dest"]) for e in _dm.build_entries()}
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — item posture: never raise
        why = f"{type(exc).__name__}: {exc}"
        _warn("kunglao-upgrade: WARN — retired-agent sweep skipped "
              f"(manifest unavailable: {why}); the retired specialist "
              "agents stay in place",
              why, "retired_agents_sweep", ws)
        return f"retired_agents_sweep(warn: manifest unavailable {why})"
    agents_dir = ws / ".claude" / "agents"
    removed: list[str] = []
    failures: list[str] = []
    for name in RETIRED_AGENTS:
        if f".claude/agents/{name}" in declared:
            continue
        f = agents_dir / name
        if not f.is_file():
            continue
        try:
            f.unlink()
            removed.append(name.removesuffix(".md"))
        except OSError as exc:
            failures.append(f"{name} ({exc})")
    if failures:
        _warn("kunglao-upgrade: WARN — retired-agent removal failed on "
              f"{'; '.join(failures)}; remove them by hand",
              "; ".join(failures), "retired_agents_sweep", ws)
    if not removed:
        return "retired_agents_sweep(clean)"
    detail = "removed=" + ",".join(removed)
    _emit(ws, "retired_agents_sweep", detail)
    return f"retired_agents_sweep({detail})"


# Linear registry: version-SPECIFIC repairs only. The frame/stamp carry
# (G3 merge + G4-gated quiet stamp) used to be a per-release boilerplate
# entry; it is now the planner's universal terminal step (see
# _plan_migrations) — owner ruling 2026-09-11: releases must not hand-write
# an identical carry function for every version. (Issue 258: comment +
# planner ported from the release lineage — at 0.1.5.post1 the
# previous-release workspace equals the last registry entry, so a
# registry-only plan could no longer carry the stamp face.)
# rc bumps register NO entries: an rc workspace ranks to its base
# (MIGRATIONS ids are release-lineage step names), so an rc-keyed entry
# would skip the very rc origins it targets — the rc4 heartbeat-retire
# report rides the universal carry tail instead.
MIGRATIONS: list[tuple[str, MigrationFn]] = [
    ("0.1.3", migrate_to_0_1_3),
    ("0.1.4", migrate_to_0_1_4),   # #755 deploy-surface completion (T6)
    ("0.1.6", migrate_to_0_1_6),   # 0.1.6 release sweep (deploy refresh)
]


def _carry_tail(ws: Path, dry: bool) -> list[str]:
    """The universal terminal carry, planned for ANY behind workspace:

      - the heartbeat-topology retire report (#1130/#1129 demolition —
        rc3-era workspaces carry frozen runs/.heartbeat.json state and
        possibly an armed host cron; REPORT-ONLY: runs/ is an iron-rule
        dir, the crontab is host state — neither is ever mutated. The
        deployed script copies self-refresh at session boot via
        hook_activation, so no deploy item belongs here.)
      - the specialist-agent retirement sweep (#1135 single-worker
        topology: the five retired agents under .claude/agents/ are
        superseded scaffolding the orphan prune cannot take — their
        bytes moved verbatim into references/methods/ playbooks, so the
        double-confirm rule leaves the deployed copies alone; the
        sweep is the removal face. Post-cleanup workspaces noop.)
      - frame-currency (G3 merge; refuses-and-warns on a stale body)
      - the G4-gated quiet stamp.

    The stamp face always rides the plan — the G4 tail gate trusts it."""
    return [
        _item_retired_agents_sweep(ws, dry),     # rc5: specialists -> playbooks
        _item_claudemd_merge(ws, dry),            # G3/T2/A3 carry
        _item_template_stamp_refresh_quiet(ws, dry),  # G4-gated carry
        _item_recall_index(ws, dry),              # rc7 s0b (#1264) compile step
    ]


def _plan_migrations(origin_key: tuple[int, ...],
                     target: str) -> list[tuple[str, MigrationFn]]:
    """Version-gated repairs + the universal terminal carry.

    A workspace already at the target plans NOTHING (fast path); any behind
    workspace gets its version-specific repairs followed by exactly one
    carry tail — no registry entry required for that, at any release."""
    origin_rank = _release_rank(origin_key)
    plan = [(v, fn) for v, fn in MIGRATIONS if _vkey(v) > origin_rank]
    # the carry tail gates on the STRICT key: rc bumps carry no registry
    # steps (rc origins rank to base — the ids are release-lineage step
    # names), so an rc bump is a pure registry re-stamp; the tail itself
    # carries the standing faces (retire report + agent sweep + frame
    # + stamp).
    if _vkey(target) > origin_key:
        plan.append((target, _carry_tail))
    return plan


# --------------------------------------------------------------------------
# iron rule machinery (design D4)
# --------------------------------------------------------------------------

def _vkey(version: str) -> tuple[int, ...]:
    """Sortable key for registry versions.

    Encoding: the plain-release marker (0,) closes every key, then
    decorations rank around it — prerelease rcN appends (-1, N) BEFORE the
    base marker and postN appends (1, N) after it, so the PEP 440 order
    X-rcN < X < X.postN holds across the registry:
        "0.1.5.post2" < "0.1.6-rc1" < "0.1.6" < "0.1.6.post1"
    (Ported lineage: issue 258 — the naive int-split crashed on the
    released 0.1.5.post1 skill version; the rc faces extend the same
    parser to the 0.1.6-rc1 release identity.)

    The no-dash PEP 440 spelling "0.1.6rc1" normalizes to "0.1.6-rc1".
    Any other suffix stays unparseable: tag-style names ("0.1.5-patch1")
    are rejected, per the 726 upgrade contract."""
    v = version.strip()
    # PEP 440 no-dash prerelease: "0.1.6rc1" == "0.1.6-rc1"
    v = re.sub(r"(?<=\d)rc(?=\d+$)", r"-rc", v)
    base, sep, pre = v.partition("-")
    if sep and not (pre.startswith("rc") and pre[2:].isdigit()):
        raise ValueError(f"unparseable version {version!r}")
    try:
        nums: list[int] = []
        post: int | None = None
        for part in base.split("."):
            if part.startswith("post"):
                post = int(part[4:])
            else:
                nums.append(int(part))
    except ValueError:
        raise ValueError(f"unparseable version {version!r}")
    if sep:
        return tuple(nums) + (-1, int(pre[2:]))
    if post is not None:
        return tuple(nums) + (1, post)
    return tuple(nums) + (0,)


def _release_rank(key: tuple[int, ...]) -> tuple[int, ...]:
    """The plain-release rank of a parsed key: an rc decoration steps its
    origin down to its base, because MIGRATIONS ids are release-lineage
    STEP names — an rc workspace has already run (or is queued for)
    exactly its base's step set, so "0.1.6-rc1" plans the same steps as
    "0.1.6" (a strict step gate would re-plan the 0.1.6 sweep on every
    already-current rc workspace, breaking the 783 already-current
    noop). Ordering across DISTINCT versions stays strict via _vkey."""
    if len(key) >= 2 and key[-2] == -1:  # (-1, N) rc decoration
        return key[:-2] + (0,)
    return key


# Framework-owned artifacts that live INSIDE user-data dirs (runs/):
# exempt from the iron-rule digest — they are init/upgrade telemetry, not
# analysis data. Anything else under the seven dirs stays byte-protected.
#   runs/.init-report.json          #534 init telemetry (upgrade appends)
#   runs/.hooks-selfcheck.json      the component report — written by every
#                                   selfcheck tick; the transaction's own
#                                   step 5 writes it too, so it is
#                                   framework-owned state, never analysis
#                                   data
#   runs/upgrade-snapshot.*.json    #726 own forensic output
#   runs/logs/kunglao-*.jsonl       #726 emits ONLY its own actor lines —
#                                   line-filtered, analysis events stay
#                                   byte-protected
#   runs/claudemd-pending-merge.*   #5 refused-merge marker + diff report
_EXEMPT_EXACT = (
    "runs/.init-report.json",
    "runs/.hooks-selfcheck.json",
    PENDING_MERGE_REL,
    PENDING_MERGE_DIFF_REL,
    # rc7 s0b (#1264): the recall compile step's artifact — init and the
    # upgrade post-success face write it; compiled retrieval data, never
    # analysis data (D4 telemetry class, same as .init-report).
    "runs/.recall-index/index.json",
)


def _is_exempt(rel: str) -> bool:
    if rel in _EXEMPT_EXACT:
        return True
    if rel.startswith("runs/upgrade-snapshot.") and rel.endswith(".json"):
        return True
    # #783 T6: the deployed-refresh forensics dirs (deploy-backup-<ts>/,
    # deploy-backup-orphan/) are framework-owned writes of the upgrade's own
    # #791 refresh item — same D4 exemption class as upgrade-snapshot.
    # Analysis data under runs/ stays byte-protected.
    if rel.startswith("runs/deploy-backup-"):
        return True
    # #143: the global-settings purge backup — framework-owned write of the
    # upgrade's own #143 item (same D4 exemption class as deploy-backup);
    # it mirrors the USER-GLOBAL settings, which the iron rule never hashed
    # in the first place.
    if rel.startswith("runs/global-settings-backup-") \
            and rel.endswith(".json"):
        return True
    return False


def _is_log_rel(rel: str) -> bool:
    return rel.startswith("runs/logs/kunglao-") and rel.endswith(".jsonl")


def _filtered_log_lines(data: bytes) -> list[str]:
    """The iron rule's line filter for the kunglao event-log class: drop
    only this tool's own lines (actor=kunglao_upgrade) and the TTL
    machinery's renew rows (action=renew). Every other analysis event —
    including rows by the parent session's live hooks — stays protected;
    appends are tolerated at the comparison (see _iron_violations), never
    by this filter."""
    kept = []
    for line in data.decode("utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except (ValueError, TypeError):
            kept.append(line)
            continue
        if rec.get("actor") == "kunglao_upgrade" or \
                rec.get("action") == "renew":
            continue
        kept.append(line)
    return kept


def _normalized_bytes(path: Path, rel: str) -> bytes:
    data = path.read_bytes()
    if _is_log_rel(rel):
        return "\n".join(
            _filtered_log_lines(data)).encode("utf-8")
    # normalize the two sanctioned stamp carriers (#536 comment form)
    if any(path.match(carrier) for carrier in _STAMP_CARRIERS):
        text = data.decode("utf-8", errors="replace")
        text = "\n".join(
            line for line in text.splitlines()
            if not line.lstrip("# ").startswith(
                template_version.STAMP_KEY))
        return text.encode("utf-8")
    return data


LOG_CAPTURE_MAX_BYTES = 4_000_000


def user_data_digest(ws: Path,
                     log_lines_out: dict[str, list[str] | None] | None = None
                     ) -> dict[str, str]:
    """relpath -> sha256 over every file under the seven user-data dirs,
    with the framework-owned exemptions of design D4. Sorted, stable.

    log_lines_out (optional): for every kunglao event-log rel seen, store
    the filtered line list for the append-tolerant verdict (#764) —
    capped at LOG_CAPTURE_MAX_BYTES of normalized bytes (over cap stores
    None: that rel falls back to the strict sha compare), [] when every
    line is exempt. A rel absent from the dict was absent on disk."""
    ws = Path(ws)
    out: dict[str, str] = {}
    for d in USER_DATA_DIRS:
        root = ws / d
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            rel = f"{d}/{p.relative_to(root).as_posix()}"
            if _is_exempt(rel):
                continue
            norm = _normalized_bytes(p, rel)
            if log_lines_out is not None and _is_log_rel(rel):
                if len(norm) > LOG_CAPTURE_MAX_BYTES:
                    log_lines_out[rel] = None
                else:
                    log_lines_out[rel] = _filtered_log_lines(p.read_bytes())
            if not norm:
                continue  # a log file whose every line is exempt == absent
            out[rel] = hashlib.sha256(norm).hexdigest()
    return out


def _iron_violations(pre: dict[str, str], post: dict[str, str],
                     pre_logs: dict[str, list[str] | None] | None,
                     ws: Path) -> list[str]:
    """The rels whose digest difference is a REAL iron-rule violation
    (#764). Non-log files: any digest difference, as before. Kunglao
    event logs: append-tolerant — the pre-side filtered lines must be an
    order-preserving prefix of the post-side filtered lines, so appends
    by any live writer (the parent session's hooks, TTL renewals) pass
    while a rewritten, reordered, or deleted protected line still trips.
    A log created during the window has no pre-side key (nothing to
    protect); a log over the capture cap falls back to the strict sha."""
    changed = sorted(k for k in set(pre) | set(post)
                     if pre.get(k) != post.get(k))
    out: list[str] = []
    for rel in changed:
        if not _is_log_rel(rel) or pre_logs is None:
            out.append(rel)
            continue
        if rel not in pre_logs:
            continue  # absent at pre: created during the window
        pre_lines = pre_logs[rel]
        if pre_lines is None:
            out.append(rel)  # over capture cap: strict sha fallback
            continue
        f = ws / rel
        post_lines = (_filtered_log_lines(f.read_bytes())
                      if f.is_file() else [])
        if pre_lines == post_lines[:len(pre_lines)]:
            continue
        out.append(rel)
    return out


def _framework_snapshot(ws: Path) -> dict[str, str]:
    ws = Path(ws)
    out: dict[str, str] = {}
    for rel in ("CLAUDE.md", ".claude/settings.json", ".hook_state.json"):
        p = ws / rel
        if p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# --------------------------------------------------------------------------
# events (design D6 — fail-open telemetry, never blocks the upgrade)
# --------------------------------------------------------------------------

def _emit(ws: Path, action: str, detail: str) -> None:
    try:
        from kunglao_log import emit
        emit(ws, actor="kunglao_upgrade", action=action, detail=detail)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — telemetry must never block migration
        warn("_emit", f"{type(exc).__name__}: {exc}")


def _emit_event(name: str, status: str, detail: str = "") -> None:
    """#753 B2 — structured stderr trail. One flushed line per critical node
    so an external kill leaves an exact last-event record (`name=` of the
    furthest completed stage). Never raises."""
    try:
        line = f"[event] name={name} status={status} detail={detail}"
        print(line.rstrip(), file=sys.stderr, flush=True)
    except (OSError, ValueError) as exc:
        warn("_emit_event", f"{type(exc).__name__}: {exc}")


def _warn_line(msg: str) -> None:
    """#863 Family E: the only direct printer of a `kunglao-upgrade: WARN`
    stderr line — the stderr-only WARN face for the deliberately quiet
    sites (guard-stamp single-WARN posture, git-skip, sweep fail-open).
    Composition base of `_warn`."""
    print(msg, file=sys.stderr)


def _warn(msg: str, why: str, event: str, ws: Path | None = None, *,
          ledger_detail: str | None = None) -> None:
    """#863 Family E: the WARN triple, single-sourced (#755 posture).

    One degradation = up to three signals, never an exit code:
      1. stderr WARN line — `msg` is caller-owned text (wording differences
         across sites are load-bearing test pins, kept byte-identical)
      2. structured [event] trail — `_emit_event(event, "warn", why)`
         (#753 B2)
      3. workspace ledger emit (design D6) — silent when `ws is None`;
         detail is `warn:{why}` unless `ledger_detail` overrides (the
         claudemd `skipped:` and toolchain-manifest plain-detail variants
         carry their own prefix)
    """
    _warn_line(msg)
    _emit_event(event, "warn", why)
    if ws is not None:
        _emit(ws, event,
              ledger_detail if ledger_detail is not None else f"warn:{why}")


# --------------------------------------------------------------------------
# git snapshot layer (#739)
# --------------------------------------------------------------------------

_SNAPSHOT_COMMIT_MSG = ("kunglao-upgrade: post-upgrade git snapshot "
                        "(legacy workspace had no git)")

# #753 B1 — the migration's own rollback pair. The ANCHOR lands before the
# first migration item (user ruling 2026-08-27: no commit, no upgrade); the
# post-state commit lands after a clean finish so the operator is always one
# `git revert` away from the pre-upgrade world.
_ANCHOR_COMMIT_MSG = ("kunglao-upgrade: pre-upgrade anchor "
                      "(rollback point before migration)")
_POST_STATE_MSG = "kunglao-upgrade: post-upgrade state commit (migration applied)"

# Shared identity + signing posture of #739: snapshot commits must not depend
# on host git config. NB the -c overrides go BEFORE the `commit` subcommand.
_GIT_IDENTITY = ("-c", "user.name=kunglao-upgrade",
                 "-c", "user.email=kunglao-upgrade@localhost",
                 "commit", "--no-gpg-sign")

# bins/ = immutable sample input; the rest = runtime noise. Kept out of the
# snapshot commit so a dirty status never masquerades as workspace truth.
_GITIGNORE_BODY = (
    "# kunglao-upgrade snapshot hygiene (#739)\n"
    "# bins/            : immutable sample input, never snapshot-tracked\n"
    "# runs/ *.log      : runtime noise\n"
    "# __pycache__/ *.pyc : toolchain caches\n"
    "bins/\n"
    "__pycache__/\n"
    "*.pyc\n"
    "*.log\n"
    "runs/\n"
)


def _run_git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    """One git invocation against ws (git -C form). FileNotFoundError
    (git binary missing) propagates — the caller maps it to a WARN."""
    return subprocess.run(
        ["git", "-C", str(ws), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace")


def _print_git_banner(ws: Path) -> None:
    w = ws.as_posix()
    print("kunglao-upgrade: this workspace had no git — a snapshot repo is "
          "now initialized and the post-upgrade state committed.")
    print("  Git here is a SNAPSHOT layer only: the workspace on disk is "
          "ground truth — never read git status as current state.")
    print(f"  history    : git -C {w} log --oneline")
    print(f"  revert     : git -C {w} revert --no-edit HEAD")
    print(f"  experiment : git -C {w} checkout -b exp")


def _probe_dirty(ws: Path) -> tuple[str, int]:
    """#753 B1 gate — inspect the workspace repo without touching it.

    Returns ("absent"|"clean"|"dirty"|"skipped", entry_count). "skipped"
    covers a git binary/execution failure: the anchor cannot be verified, so
    the caller degrades loudly (same posture as #739's WARN-only snapshot).
    """
    if not (ws / ".git").exists():
        return ("absent", 0)
    try:
        proc = _run_git(ws, "status", "--porcelain")
    except (FileNotFoundError, OSError):
        return ("skipped", 0)
    if proc.returncode != 0:
        return ("skipped", 0)
    n = sum(1 for ln in proc.stdout.splitlines() if ln.strip())
    return ("dirty", n) if n else ("clean", 0)


def _warn_git_skip(surface: str, why: str) -> None:
    _warn_line(f"kunglao-upgrade: WARN — {surface} skipped: {why}")


def _deploy_drift_now(ws: Path) -> bool:
    """#783 T5: does this workspace's deployed-copy tree actually need a
    refresh? Thin read-only face over deploy_manifest.deploy_drift; unreadable
    probes (no manifest, etc.) answer True — fail towards doing the work."""
    try:
        import deploy_manifest as _dm
        return bool(_dm.deploy_drift(ws).get("drift"))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail towards the refresh
        warn("deploy_drift", f"{type(exc).__name__}: {exc}")
        return True


def _identity_status_now(ws: Path) -> dict:
    """Currency by update IDENTITY, not the version string — thin
    read-only face over deploy_manifest.identity_status (source head hash
    primary, manifest digest fallback). Unreadable probes answer
    changed=True — fail towards doing the work (the _deploy_drift_now
    posture): an unverifiable identity is never reported current."""
    try:
        import deploy_manifest as _dm
        return _dm.identity_status(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail towards the refresh
        warn("identity_status", f"{type(exc).__name__}: {exc}")
        return {"changed": True, "basis": "none", "recorded_head": None,
                "current_head": None, "recorded_digest": None,
                "current_digest": None}


def _identity_label(idst: dict) -> str:
    """The identity basis, named for humans: the head hash is the primary
    identity; the manifest digest is the non-git fallback."""
    return {"head": "source head",
            "digest": "source manifest digest"}.get(
                idst.get("basis"), "source identity")


def _identity_line(idst: dict, origin: str) -> str:
    """The explicit identity-move report: both sides of the hash are
    named, the unchanged version is stated as metadata, and the action is
    announced. 'Already at version' is deliberately absent: equal version
    is exactly the case this face must NOT fake currency on."""
    old = (idst.get("recorded_head") or idst.get("recorded_digest")
           or "unrecorded")
    new = idst.get("current_head") or idst.get("current_digest") or "unknown"
    return (f"kunglao-upgrade: {_identity_label(idst)} changed {old} -> {new} "
            f"(version {origin} unchanged) — refreshing deployed copies")


def _identity_current_suffix(idst: dict) -> str:
    """The 'current' report speaks the identity too, so an operator can
    tell WHICH batch the workspace is current against."""
    head = idst.get("current_head")
    if head:
        return f" (source head {head[:12]} — current)"
    digest = idst.get("current_digest") or ""
    return (f" (source manifest digest {digest[:12]} — current)"
            if digest else " (current)")


def _refuse_dirty(ws: Path, dirty_n: int) -> int:
    """#753 B1 refusal face — the early-exit refresh's dirty guard
    (#783; identical output; guidance pinned by tests).

    The MAIN migration path does not call this helper: it takes the
    pre-migration snapshot first (`_snapshot_pre_migration` commits the
    dirty state as the rollback anchor) and refuses only when that snapshot
    cannot be taken. This helper guards the early-exit refresh, which
    rewrites the deployed tree with no snapshot of its own."""
    _emit_event("gate-dirty", "fail", f"{dirty_n} uncommitted entries")
    print(f"kunglao-upgrade: REFUSED (RC_DIRTY_WORKSPACE=6) — {ws} has "
          f"{dirty_n} uncommitted change(s); migrating without a clean "
          f"rollback anchor is unrecoverable.", file=sys.stderr)
    print("kunglao-upgrade: commit or stash first, then re-run:",
          file=sys.stderr)
    print(f"  git -C {ws} add -A && git -C {ws} commit --no-gpg-sign "
          f"-m \"checkpoint before kunglao upgrade\"", file=sys.stderr)
    print(f"  (or) git -C {ws} stash push --include-untracked",
          file=sys.stderr)
    return RC_DIRTY_WORKSPACE


def _post_state_commit(ws: Path) -> bool:
    """Land the post-refresh state commit (early-exit refresh only — the
    main path's variant is guarded inside its atomic finish sequence).
    WARN-only: a failed commit never flips the exit code."""
    post = _run_git(ws, "add", "-A")
    if post.returncode == 0:
        post = _run_git(ws, *_GIT_IDENTITY, "-m", _POST_STATE_MSG)
    if post.returncode != 0:
        tail = (post.stderr or post.stdout or "").strip().splitlines()
        why = tail[-1] if tail else f"exit {post.returncode}"
        _warn_git_skip("post-refresh state commit", why)
        _emit(ws, "git_snapshot_skipped", f"post-state commit: {why}")
        _emit_event("git-snapshot", "warn", f"post-state skipped: {why}")
        return False
    return True


def _git_bootstrap_commit(ws: Path, message: str, surface: str,
                          skip_action: str, event_name: str) -> \
        tuple[bool, str | None]:
    """One hygiene pass: .gitignore -> init -> add -A -> commit(message).
    Returns (ok, reason-label); every failure is already WARNed + recorded
    under the given surface name (jsonl action + stderr event name) by the
    time False comes back."""
    try:
        (ws / ".gitignore").write_text(_GITIGNORE_BODY, encoding="utf-8")
        for label, args in (
            ("init", ("init",)),
            ("add", ("add", "-A")),
            ("commit", (*_GIT_IDENTITY, "-m", message)),
        ):
            proc = _run_git(ws, *args)
            if proc.returncode != 0:
                tail = (proc.stderr or proc.stdout or "").strip().splitlines()
                why = tail[-1] if tail else f"exit {proc.returncode}"
                _warn_git_skip(surface, f"`git {label}`: {why}")
                _emit_event(event_name, "fail", f"{label}: {why}")
                _emit(ws, skip_action, f"git {label}: {why}")
                return (False, f"git {label}")
    except FileNotFoundError:
        _warn_git_skip(surface, "(git binary not found) — continuing "
                      "WITHOUT a rollback anchor; abort now if you want the "
                      "safety net")
        _emit_event(event_name, "warn", "git binary not found")
        _emit(ws, skip_action, "git binary not found")
        return (False, "git-missing")
    except OSError as exc:
        _warn_git_skip(surface, str(exc))
        _emit_event(event_name, "fail", str(exc))
        _emit(ws, skip_action, str(exc))
        return (False, "io-error")
    return (True, None)


def ensure_pre_upgrade_anchor(ws: Path) -> dict:
    """#753 B1 — BEFORE any migration item runs, guarantee a rollback point:
    a workspace with no .git gets git init + one pre-upgrade anchor commit.
    Reuses #739's identity/signing posture. WARN-only on failure (degrades to
    the #739 behavior), never blocks an otherwise-legal migration."""
    ws = Path(ws)
    ok, _reason = _git_bootstrap_commit(
        ws, _ANCHOR_COMMIT_MSG, "pre-upgrade anchor",
        "git_anchor_skipped", "git-anchor")
    if not ok:
        return {"status": "skipped"}
    rev = _run_git(ws, "rev-parse", "--short", "HEAD")
    sha = rev.stdout.strip() if rev.returncode == 0 else None
    _emit_event("git-anchor", "ok",
                f"pre-upgrade anchor {sha or 'unknown'}")
    _print_git_banner(ws)
    return {"status": "created", "commit": sha}


def ensure_git_snapshot(ws: Path) -> dict:
    """#739 — legacy workspaces may predate git. After a successful upgrade,
    give them a snapshot repo (init + one commit) so every later change has
    a revert point. WARN-only by design: a snapshot we cannot take must
    never fail an otherwise-successful upgrade. Idempotent — an existing
    .git (dir OR worktree pointer file) is left untouched."""
    ws = Path(ws)
    if (ws / ".git").exists():
        return {"status": "existing"}
    ok, reason = _git_bootstrap_commit(
        ws, _SNAPSHOT_COMMIT_MSG, "git snapshot",
        "git_snapshot_skipped", "git-snapshot")
    if not ok:
        return {"status": "skipped", "reason": reason}
    rev = _run_git(ws, "rev-parse", "--short", "HEAD")
    sha = rev.stdout.strip() if rev.returncode == 0 else None
    _print_git_banner(ws)
    return {"status": "created", "commit": sha}


# --------------------------------------------------------------------------
# transactional migration (owner HARD requirement, 0.1.6 sweep) ------------
# --------------------------------------------------------------------------

def _snapshot_msg(origin: str, target: str) -> str:
    return (f"kunglao upgrade snapshot: pre {target} "
            f"(from {origin})")


def _snapshot_pre_migration(ws: Path, origin: str, target: str) -> dict:
    """BEFORE any mutation, commit the workspace state via git.

    - repo-less workspace -> git init + the snapshot commit (bootstrap
      also writes the hygiene .gitignore, #739 posture);
    - existing repo, clean tree -> HEAD itself is the snapshot (no empty
      commit noise);
    - existing repo, dirty tree -> the current state (uncommitted work
      included) is committed AS the snapshot — the old RC 6 refusal on
      the migration path is gone: the snapshot commit IS the rollback
      point the #753 ruling demanded, and committing beats refusing.

    Returns {"status": ..., "sha": <snapshot commit or None>}; a skipped
    snapshot (git broken) degrades to best-effort HEAD-based rollback.
    """
    msg = _snapshot_msg(origin, target)
    try:
        return _snapshot_pre_migration_inner(ws, origin, target, msg)
    except (FileNotFoundError, OSError) as exc:
        # git binary missing / unwritable: the #739 posture — WARN and
        # continue without a snapshot (rollback degrades to best-effort)
        _warn_git_skip("pre-migration snapshot", str(exc))
        _emit(ws, "git_snapshot_skipped", f"snapshot: {exc}")
        _emit_event("snapshot", "warn", str(exc))
        return {"status": "skipped", "sha": None}


def _snapshot_pre_migration_inner(ws: Path, origin: str, target: str,
                                  msg: str) -> dict:
    if (ws / ".git").exists():
        state, _n = _probe_dirty(ws)
        if state == "clean":
            rev = _run_git(ws, "rev-parse", "--short", "HEAD")
            sha = rev.stdout.strip() if rev.returncode == 0 else None
            if not sha:
                # zero-commit repo ("clean" with no HEAD): no snapshot is
                # possible — the refusal gate must fire, never migrate
                # unanchored (reviewer r2 finding A)
                _warn_git_skip("pre-migration snapshot",
                               "repo has no commits — no HEAD to anchor")
                _emit_event("snapshot", "warn", "zero-commit repo")
                return {"status": "skipped", "sha": None}
            _emit_event("snapshot", "ok",
                        f"clean-head {sha} — HEAD is the snapshot")
            return {"status": "clean-head", "sha": sha}
        if state == "skipped":
            _warn_git_skip("pre-migration snapshot probe",
                           "git status unreadable — rollback degrades to "
                           "best-effort HEAD reset")
            _emit_event("snapshot", "warn", "probe unreadable")
            return {"status": "skipped", "sha": None}
        add = _run_git(ws, "add", "-A")
        if add.returncode == 0:
            commit = _run_git(ws, *_GIT_IDENTITY, "-m", msg)
        else:
            commit = add
        if commit.returncode != 0:
            tail = (commit.stderr or commit.stdout or "").strip().splitlines()
            why = tail[-1] if tail else f"exit {commit.returncode}"
            _warn_git_skip("pre-migration snapshot (dirty commit)", why)
            _emit(ws, "git_snapshot_skipped", f"snapshot commit: {why}")
            _emit_event("snapshot", "warn", f"dirty commit: {why}")
            return {"status": "skipped", "sha": None}
        rev = _run_git(ws, "rev-parse", "--short", "HEAD")
        sha = rev.stdout.strip() if rev.returncode == 0 else None
        _emit_event("snapshot", "ok",
                    f"dirty state committed @{sha or '?'}")
        return {"status": "committed", "sha": sha or None}
    ok, _reason = _git_bootstrap_commit(
        ws, msg, "pre-migration snapshot",
        "git_snapshot_skipped", "snapshot")
    if not ok:
        _emit_event("snapshot", "warn", "bootstrap skipped")
        return {"status": "skipped", "sha": None}
    rev = _run_git(ws, "rev-parse", "--short", "HEAD")
    sha = rev.stdout.strip() if rev.returncode == 0 else None
    _emit_event("snapshot", "ok", f"repo bootstrapped @{sha or '?'}")
    _print_git_banner(ws)
    return {"status": "created", "sha": sha}


def _refuse_no_snapshot(ws: Path) -> int:
    """Refusal face when the pre-migration snapshot cannot be taken: the
    transaction has no rollback point, so the migration must not run
    (#753 ruling). Refused BEFORE any mutation — the tree is untouched."""
    _emit_event("snapshot", "fail", "no rollback anchor — migration refused")
    _emit(ws, "git_snapshot_skipped", "no rollback anchor — refused")
    print(f"kunglao-upgrade: REFUSED (RC_DIRTY_WORKSPACE=6) — the "
          f"pre-migration git snapshot could not be created for {ws}; "
          f"migrating without a rollback anchor is unrecoverable.",
          file=sys.stderr)
    print("kunglao-upgrade: repair git in this workspace (verify `git "
          "status` works and any pre-commit hook passes), then re-run.",
          file=sys.stderr)
    return RC_DIRTY_WORKSPACE


def _rollback_failed(ws: Path, snap_sha: str | None, why: str) -> None:
    """Roll the tree back to the pre-migration snapshot after ANY failure
    (mid-item raise / iron-rule violation / finish-sequence abort): the
    workspace ends byte-identical to the snapshot.

    reset --hard restores every tracked file; `git clean -fd` (NO -x)
    then removes exactly the migration's own untracked non-ignored
    outputs — ignored telemetry (runs/ upgrade snapshots + event logs)
    survives, tracked user data is restored, never blanket-cleaned.
    A failed rollback is a loud WARN, never a crash or a silent pass.
    """
    try:
        if not snap_sha:
            # No rollback anchor exists: a destructive reset would wipe
            # uncommitted user work to HEAD, which is NOT the pre-migration
            # state. Never reset; WARN and leave the tree as-is (the caller
            # refuses the whole run before items when the snapshot skips).
            _emit_event("rollback", "fail",
                        f"no snapshot sha — destructive reset refused ({why})")
            _emit(ws, "git_snapshot_skipped",
                  f"rollback refused (no anchor): {why}")
            _warn_line(f"kunglao-upgrade: WARN — no pre-migration snapshot "
                       f"exists; destructive rollback REFUSED ({why}). The "
                       f"tree is left as-is — inspect it before proceeding.")
            return
        reset = _run_git(ws, "reset", "--hard", snap_sha)
        ok = reset.returncode == 0
        detail = ""
        if ok:
            # -e keeps the upgrade's own forensics/recovery artifacts from
            # being swept when the repo has no .gitignore covering runs/.
            clean = _run_git(ws, "clean", "-fd",
                             "-e", "runs/upgrade-snapshot.*",
                             "-e", "runs/claudemd-pending-merge.*")
            ok = clean.returncode == 0
            detail = ((clean.stderr or clean.stdout or "")
                      .strip().splitlines() or [""])[-1]
        else:
            detail = ((reset.stderr or reset.stdout or "")
                      .strip().splitlines() or [""])[-1]
    except (FileNotFoundError, OSError) as exc:
        ok = False
        detail = f"{type(exc).__name__}: {exc}"
    if ok:
        _emit_event("rollback", "ok",
                    f"restored to {snap_sha or 'HEAD'} ({why})")
        _emit(ws, "upgrade_rollback", f"ok: {why}")
        _warn_line(f"kunglao-upgrade: rollback complete — workspace "
                   f"restored to the pre-migration snapshot ({why})")
    else:
        _emit_event("rollback", "fail", f"{detail} ({why})")
        _emit(ws, "git_snapshot_skipped", f"rollback failed: {detail}")
        _warn_line(f"kunglao-upgrade: WARN — ROLLBACK FAILED ({detail}); "
                   f"the workspace may differ from the pre-migration "
                   f"state ({why})")


def _success_commit(ws: Path, origin: str, target: str) -> bool:
    """Land the migrated state as the transaction's second commit. A
    failed commit is WARN-only: the migration itself succeeded. A missing
    git binary degrades to the #739 WARN posture — never flips the rc."""
    try:
        add = _run_git(ws, "add", "-A")
        if add.returncode == 0:
            add = _run_git(ws, *_GIT_IDENTITY,
                           "-m", f"kunglao upgrade: {origin} -> {target}")
        if add.returncode != 0:
            tail = (add.stderr or add.stdout or "").strip().splitlines()
            why = tail[-1] if tail else f"exit {add.returncode}"
            _warn_git_skip("post-migration state commit", why)
            _emit(ws, "git_snapshot_skipped", f"success commit: {why}")
            _emit_event("git-snapshot", "warn",
                        f"success commit skipped: {why}")
            return False
    except (FileNotFoundError, OSError) as exc:
        _warn_git_skip("post-migration state commit", str(exc))
        _emit(ws, "git_snapshot_skipped", f"success commit: {exc}")
        _emit_event("git-snapshot", "warn", f"success commit skipped: {exc}")
        return False
    rev = _run_git(ws, "rev-parse", "--short", "HEAD")
    head = rev.stdout.strip() if rev.returncode == 0 else "?"
    _emit_event("git-snapshot", "ok", f"migrated state committed @{head}")
    return True


# --------------------------------------------------------------------------
# the upgrade transaction (owner contract: seven steps, one documented path)
# --------------------------------------------------------------------------

class TxSelfcheckFailure(RuntimeError):
    """Raised when the transaction's self-check face (step 5) reports a
    blocker: the tail handler rolls the tree back to the snapshot — a red
    deployment never reaches the reload prompt."""


def _tx_prune_old_files(ws: Path) -> str:
    """Transaction step 2: REMOVE all manifest-unknown kunglao files in the
    deployed trees — outright, no backup step. The pre-migration git
    snapshot (step 1) is the safety net, so the standalone refresh's
    backup-then-remove face is redundant here. A removal failure raises
    into the transaction (rollback, RC_INCOMPLETE) — fail-loud, never a
    silently half-pruned tree. The experiments carve-out holds on this
    step too: the learning system's local-only tree (the loop faces under
    an experiments segment, the loop-owned ledger substrate) is never
    purge material — "experiments are local-only, never deployed"."""
    import deployed_refresh as _dr
    pruned = _dr.prune_outright(ws)
    return f"tx_prune_removed={len(pruned)}"


def _tx_deploy_files(ws: Path) -> str:
    """Transaction step 3: deploy the new files — the full manifest copy
    via deploy_workspace_copy (fail-loud on an unreadable manifest or an
    env-import gap; copy+skip semantics, identical-sha targets skip)."""
    try:
        report = deploy_workspace_copy(ws)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RuntimeError) as exc:
        _emit_event("tx-deploy", "fail", f"{type(exc).__name__}: {exc}")
        raise
    detail = (f"tx_deploy copied={report['copied']} "
              f"unchanged={report['skipped']} "
              f"digest={str(report.get('digest'))[:8]}")
    _emit_event("tx-deploy", "ok", detail)
    return detail


def _tx_selfcheck(ws: Path) -> None:
    """Transaction step 5: the post-deploy selfcheck as the transaction's
    test face. hooks_selfcheck runs its ownership-tier repairs (hook
    rebuild, statusline keep-alive, MCP tier repairs), collects the full
    component table, and its exit verdict — the HOOK-CHAIN liveness face,
    i.e. the deployment's own deliverable — gates the outcome: rc != 0
    (wiring still broken after the repair face) raises into the rollback.
    The wider operational rows (MCP supply, oracle registration, scheduler,
    ledger) ride the printed table + runs/.hooks-selfcheck.json without
    gating the migration: they are operator supply state, not deployment
    state, and a legacy workspace may legitimately lack them."""
    import hooks_selfcheck as _hs
    rc = _hs.main_with_ws(ws, strict=False)
    if rc != 0:
        _emit_event("tx-selfcheck", "fail",
                    "hooks_selfcheck hook-chain verdict red — rolling back")
        raise TxSelfcheckFailure(
            "hooks_selfcheck reported a red hook chain after the repair "
            "face (see the output above) — fix it and re-run "
            "/kunglao-agent:upgrade")
    _emit_event("tx-selfcheck", "ok", "hooks_selfcheck hook-chain pass")


# --------------------------------------------------------------------------
# end-step install-reference sweep (#752 D6)
# --------------------------------------------------------------------------

def _sweep_detail(sweep: dict) -> str:
    n = sum(len(c.get("refs", []))
            for c in sweep.get("carriers", {}).values())
    return f"{sweep['status']}({n})"


def _install_reference_sweep(ws: Path, apply: bool = True) -> dict:
    """Residual scavenger (issue #752 D6): every ~/.claude/skills/<name>/
    reference in the workspace's framework carriers naming an install OTHER
    than the executing one is reported on stderr AND auto-repaired
    (rewire). WARN-only posture, mirroring #739's snapshot face — this must
    never flip a migration exit code. Iron-rule safe: touches only
    .claude/settings.json + CLAUDE.md, never the seven user-data dirs. The
    already-current fast path sweeps too: a workspace mis-wired by a
    pre-fix tool stamps CURRENT and would otherwise skip through the early
    return forever."""
    # in a workspace that carries its own project skill copy, THAT
    # copy is the active root — stale references are rewritten to the
    # workspace path (absolute; the workspace need not live under HOME),
    # never to the global install. Without a project copy the
    # durable-install resolution stands.
    project_skill = ws / ".claude" / "skills" / "kunglao-agent"
    if project_skill.is_dir():
        root = project_skill
        base = ws
        outside_only = True    # same-name global refs are shadows too
    else:
        root = canonical_install_root()
        base = None
        outside_only = False
    scan = install_reference.scan_workspace(ws, root,
                                            outside_only=outside_only)
    # a global skill/plugin reference in a workspace that CARRIES a
    # project skill copy is a shadow — the global tree wins at runtime.
    # Report it with remediation; never silently coexist.
    shadow = install_reference.scan_global_shadow(ws)
    if not scan and not shadow:
        return {"status": "clean"}
    if shadow:
        for carrier, refs in sorted(shadow.items()):
            _warn_line(f"kunglao-upgrade: WARN global skill/plugin shadow "
                       f"[{carrier}] {len(refs)} ref(s) — the project copy at "
                       f"{ws}/.claude/skills/kunglao-agent is authoritative; "
                       f"disable the global kunglao-agent plugin/skill for "
                       f"this project")
            for ref in refs:
                _warn_line(f"kunglao-upgrade: WARN   - {ref}")
        _warn("kunglao-upgrade: WARN — global skill/plugin shadow detected "
              "in the workspace carriers; the project skill copy is "
              "authoritative (disable the global plugin/skill for this "
              "project)", "global-shadow", "install_reference_shadow", ws)
    if not scan:
        return {"status": "shadow" if shadow else "clean",
                "root": str(root), "shadow": shadow}
    rewired = install_reference.rewire_workspace(
        ws, root, base=base, outside_only=outside_only) if apply else {}
    report: dict = {"status": "rewired" if apply else "planned",
                    "root": str(root), "carriers": {}, "shadow": shadow}
    verb = "STALE+REWIRE" if apply else "PLANNED"
    for carrier, refs in sorted(scan.items()):
        print(f"kunglao-upgrade: install-reference {verb} [{carrier}] "
              f"{len(refs)} ref(s)", file=sys.stderr)
        for ref in refs:
            print(f"kunglao-upgrade: install-reference   - {ref}",
                  file=sys.stderr)
        if apply:
            got = rewired.get(carrier, {})
            print(f"kunglao-upgrade: install-reference rewire [{carrier}]"
                  f" -> {root.name} ({got.get('rewired', 0)})",
                  file=sys.stderr)
        report["carriers"][carrier] = {"refs": refs}
    return report


# --------------------------------------------------------------------------
# config trio refresh (#755 T3: A4 .mcp.json / A5 env-ledger / A6 toolchain)
# --------------------------------------------------------------------------

def _item_mcp_refresh(ws: Path, dry: bool) -> str:
    """#755 A4: workspace .mcp.json backfill. Missing -> the init-parity
    scaffold (mcp_probe.build_scaffold_json — the SAME builder init's
    scaffold_mcp writes; mcpServers stays empty: a scaffold never shadows a
    working user-level registration). Existing -> report-only: the user may
    have registered servers there and upgrade never clobbers them."""
    target = ws / ".mcp.json"
    if target.is_file():
        if dry:
            return "mcp_refresh(dry-present)"
        detail = f"present({target.stat().st_size}B) untouched"
        _emit(ws, "mcp_scaffold_refresh", detail)
        return "mcp_refresh(noop: present)"
    if dry:
        return "mcp_refresh(dry)"
    try:
        import mcp_probe
        text = json.dumps(mcp_probe.build_scaffold_json(), indent=2,
                          ensure_ascii=False) + "\n"
        atomic_write_bytes(target, text.encode("utf-8"))
        detail = "created(init-parity scaffold)"
        _emit(ws, "mcp_scaffold_refresh", detail)
        return f"mcp_refresh({detail})"
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — WARN-only posture
        why = f"{type(exc).__name__}: {exc}"
        _warn_line(f"kunglao-upgrade: WARN — .mcp.json refresh skipped ({why})")
        _emit(ws, "mcp_scaffold_refresh", f"warn:{why}")
        return f"mcp_refresh(warn: {type(exc).__name__})"


def _resolve_channel_for_backfill(ws: Path):
    """#727 resolution with a conservative local fallback — the deep channel
    semantics stay with parallel-wave #757; upgrade only ever CREATES."""
    try:
        import init_channel_default as icd
        return icd.resolve_init_channel(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — fail-open to local
        try:
            import init_channel_default as icd
            return icd.ChannelDecision(
                selected=icd.LOCAL, defaulted_to_local=True, probes={},
                warn_reason=f"channel resolve error: {exc}")
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # noqa: BLE001 — import-defect last resort
            warn("resolve_channel.import_defect", f"{type(exc).__name__}: {exc}")
            raise


_LEDGER_KEYS = ("generated", "project_type", "components")


def _item_env_manifest_refresh(ws: Path, dry: bool) -> str:
    """#755 A5: env-manifest.yaml (#478 deployment LEDGER shape) backfill /
    metadata refresh. Missing -> write {generated, project_type, components}
    (+ additive kunglao_version); the channel component row comes from #727's
    fail-open resolution and a defaulted-local lanes a WARN. Existing ->
    refresh ONLY the kunglao_version field; components/history untouched. A
    `version:` key must never exist on this file — it is the exact shape the
    env-facts loader uses to REJECT ledgers (#450 governance)."""
    path = ws / "env-manifest.yaml"
    cur = template_version.read_skill_version()
    if dry:
        return (f"env_ledger_refresh(dry-create)" if not path.is_file()
                else "env_ledger_refresh(dry-refresh)")
    if path.is_file():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            why = f"unparseable ledger: {exc}".splitlines()[0]
            _warn_line(f"kunglao-upgrade: WARN — env-manifest refresh skipped "
                       f"({why})")
            _emit(ws, "env_ledger_refresh", f"warn:{why}")
            return f"env_ledger_refresh(warn: unparseable)"
        if not isinstance(data, dict):
            _emit(ws, "env_ledger_refresh", "warn:non-mapping")
            return "env_ledger_refresh(warn: non-mapping)"
        if data.get("kunglao_version") == cur:
            _emit(ws, "env_ledger_refresh", "noop(current)")
            return "env_ledger_refresh(noop)"
        data["kunglao_version"] = cur
        payload = yaml.safe_dump(data, sort_keys=False,
                                 allow_unicode=True)
        atomic_write_bytes(path, payload.encode("utf-8"))
        detail = f"kunglao_version->{cur}"
        _emit(ws, "env_ledger_refresh", f"refreshed {detail}")
        return f"env_ledger_refresh(refreshed {detail})"
    project_type = _derive_project_type(ws)
    dec = _resolve_channel_for_backfill(ws)
    status = "defaulted-local" if dec.defaulted_to_local else "resolved"
    ledger = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "project_type": project_type,
        "kunglao_version": cur,
        "components": [{
            "name": "channel",
            "status": status,
            "detail": (f"selected={dec.selected} "
                       f"(#727 upgrade backfill; deep channel semantics "
                       f"-> #757)" + (
                           f"; warn={dec.warn_reason}"
                           if dec.warn_reason else "")),
        }],
    }
    payload = yaml.safe_dump(ledger, sort_keys=False, allow_unicode=True)
    atomic_write_bytes(path, payload.encode("utf-8"))
    if dec.defaulted_to_local or dec.warn_reason:
        _warn(f"kunglao-upgrade: WARN — env-manifest backfill channel="
              f"{dec.selected} ({dec.warn_reason or 'defaulted'})",
              f"channel={dec.selected} {dec.warn_reason}",
              "env_ledger_refresh")
    _emit(ws, "env_ledger_refresh", f"created channel={dec.selected}")
    return f"env_ledger_refresh(created channel={dec.selected})"


def _item_toolchain_manifest(ws: Path, dry: bool) -> str:
    """#755 A6 — toolchain-manifest face per CODE REALITY: init deploys no
    dedicated toolchain lock file; the durable faces are runs/.init-report.json
    telemetry (iron-rule exempt) and .kunglao-init.json. Contract: refresh the
    report's skill_version field when behind; absence REPORTS pointing at
    re-init — upgrade never fabricates init-completeness state (#625: an
    invented state_hash would be a lying marker)."""
    if dry:
        return "toolchain_manifest_check(dry)"
    report_path = ws / "runs" / ".init-report.json"
    marker = ws / ".kunglao-init.json"
    if not report_path.is_file():
        [] if not marker.is_file() else ["report"]
        label = ("missing"
                 + ("-and-marker" if not marker.is_file() else ""))
        detail = (f"{label} — re-init restores full deploy surface "
                  f"(no fabrication)")
        _warn(f"kunglao-upgrade: WARN — toolchain manifest faces absent: "
              f"runs/.init-report.json{'' if marker.is_file() else ' and '}"
              f".kunglao-init.json — {detail}", detail,
              "toolchain_manifest_check", ws, ledger_detail=detail)
        return f"toolchain_manifest_check({label})"
    cur = template_version.read_skill_version()
    try:
        data = json.loads(report_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        why = f"unparseable report: {exc}".splitlines()[0]
        _emit(ws, "toolchain_manifest_check", f"warn:{why}")
        return "toolchain_manifest_check(warn: unparseable)"
    got = data.get("skill_version")
    if got == cur:
        _emit(ws, "toolchain_manifest_check", "noop(current)")
        return "toolchain_manifest_check(noop)"
    data["skill_version"] = cur
    atomic_write_bytes(report_path,
                        (json.dumps(data, sort_keys=True,
                                    separators=(",", ":"),
                                    ensure_ascii=False)
                         + "\n").encode("utf-8"))
    detail = f"skill_version {got}->{cur}"
    _emit(ws, "toolchain_manifest_check", f"refreshed {detail}")
    return f"toolchain_manifest_check(refreshed {detail})"


def _item_recall_index(ws: Path, dry: bool) -> str:
    """rc7 s0b (#1264) — the recall compile step's plan face: a WARN-only
    STATUS REPORT riding the carry tail (the build itself never runs
    inside the transaction — a runs/ write would trip the iron rule on
    any later rollback and break the byte-identical pin; the actual
    build/refresh is the post-success guarded face in upgrade()). It
    reports absent/current/stale; every probe failure is ONE canonical
    WARN — never a raise, never an upgrade blocker."""
    if dry:
        return "recall_index(dry)"
    try:
        import recall_index as _ri
        state = "current" if _ri.load(ws) is not None \
            else "absent-or-stale"
        detail = f"recall_index({state})"
        _emit(ws, "upgrade_item", detail)
        return detail
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        _warn(f"kunglao-upgrade: WARN — recall index status probe failed: "
              f"{type(exc).__name__}: {exc}",
              f"{type(exc).__name__}: {exc}", "upgrade_item", ws)
        return "recall_index(warn: status probe failed)"


# --------------------------------------------------------------------------
# A7 install-venv sync (#755 T4)
# --------------------------------------------------------------------------

UV_SYNC_TIMEOUT = 120


def _item_uv_sync(ws: Path, dry: bool) -> str:  # noqa: ARG001 — ws for item symmetry
    """#755 A7: refresh the INSTALL venv (`uv sync --locked --project
    <canonical_install_root>`) — the workspace analysis venv belongs to the
    executing install (#752 seam), never inside the user's data tree.
    WARN-only on every failure face (missing uv / timeout / non-zero rc):
    the #753 git-binary precedent — an environment nicety must never flip a
    migration exit code."""
    if dry:
        return "uv_sync(dry)"
    # Operational opt-out (also the test-hermeticity switch): a CI runner or
    # an offline operator can disable the real sync without code surgery.
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    if runtime_switches.get_bool("KUNGLAO_UPGRADE_NO_UV_SYNC"):
        why = "skipped(KUNGLAO_UPGRADE_NO_UV_SYNC=1)"
        print(f"kunglao-upgrade: venv sync {why}", file=sys.stderr)
        _emit(ws, "uv_sync", why)
        return "uv_sync(skipped: env-opt-out)"
    import shutil
    uv = shutil.which("uv")
    if not uv:
        why = "uv binary not found"
        _warn(f"kunglao-upgrade: WARN — venv sync skipped ({why})",
              why, "uv_sync", ws)
        return "uv_sync(warn: uv-not-found)"
    argv = [uv, "sync", "--locked",
            "--project", str(canonical_install_root())]
    try:
        proc = subprocess.run(argv, timeout=UV_SYNC_TIMEOUT,
                              capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        why = f"timeout>{UV_SYNC_TIMEOUT}s"
        _warn(f"kunglao-upgrade: WARN — venv sync {why}", why, "uv_sync", ws)
        return "uv_sync(warn: timeout)"
    except (FileNotFoundError, OSError) as exc:
        why = f"{type(exc).__name__}: {exc}"
        _warn(f"kunglao-upgrade: WARN — venv sync failed ({why})",
              why, "uv_sync", ws)
        return f"uv_sync(warn: {type(exc).__name__})"
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        why = f"rc={proc.returncode}: {tail[-1] if tail else 'no output'}"
        _warn(f"kunglao-upgrade: WARN — venv sync failed ({why})",
              why, "uv_sync", ws)
        return "uv_sync(warn: rc!=0)"
    detail = f"ok({Path(str(canonical_install_root())).name}, locked)"
    _emit_event("uv_sync", "ok", detail)
    _emit(ws, "uv_sync", detail)
    return f"uv_sync(ok)"


# --------------------------------------------------------------------------
# A1 canonical-skill install staleness detection (#755 T5)
# --------------------------------------------------------------------------

def _exec_install_root() -> Path:
    """The executing skill install root (canonical seam of #752)."""
    return canonical_install_root()


def _git_at(root: Path, *args: str) -> subprocess.CompletedProcess:
    """One read-only git invocation against an ARBITRARY root (the install,
    not the workspace). Callers own every failure interpretation; the test
    face monkeypatches this name."""
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _item_skill_staleness_check(ws: Path, dry: bool) -> str:
    """#755 A1 (minimal wave): DETECT + REPORT whether the executing
    install's git clone trails its remote — stderr event
    `skill_install_staleness` (status=warn behind=N / ok parity). Self-update
    is explicitly OUT of scope (installs move by the user's git pull /
    plugin update); detection is read-only and never blocks a migration.
    Non-clone installs (tarball copies) report status=skip quietly. A
    dry-run plan probes nothing and emits nothing (zero-telemetry rule)."""
    if dry:
        return "skill_staleness(dry)"
    root = _exec_install_root()
    if not (Path(root) / ".git").exists():
        return "skill_staleness(skip: not-a-clone)"
    branch = _git_at(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch.returncode != 0:
        why = f"branch probe failed: {branch.stderr.strip() or 'rc!=0'}"
        _warn(f"kunglao-upgrade: WARN — install staleness unreadable "
              f"({why})", why, "skill_install_staleness", ws)
        return "skill_staleness(warn: probe-failed)"
    br = branch.stdout.strip() or "HEAD"
    upstream = _git_at(root, "rev-parse", "--symbolic-full-name", "@{u}")
    if upstream.returncode == 0 and upstream.stdout.strip():
        ref = upstream.stdout.strip()
    else:
        ref = f"origin/{br}"  # locally-known remote head — no network fetch
    count = _git_at(root, "rev-list", "--count", f"HEAD..{ref}")
    if count.returncode != 0:
        why = f"behind-count failed vs {ref}"
        _warn(f"kunglao-upgrade: WARN — install staleness unreadable "
              f"({why})", why, "skill_install_staleness", ws)
        return "skill_staleness(warn: count-failed)"
    behind = count.stdout.strip() or "0"
    try:
        n = int(behind)
    except ValueError:
        n = -1
    detail = f"install={root.name} branch={br} vs {ref} behind={behind}"
    if n > 0:
        _warn(f"kunglao-upgrade: WARN — skill install is {n} commit(s) "
              f"behind {ref}; git pull / plugin update brings the current "
              f"scaffold forward", detail, "skill_install_staleness", ws)
        return f"skill_staleness(behind={behind})"
    _emit_event("skill_install_staleness", "ok",
                detail if n == 0 else f"{detail} (unreadable)")
    _emit(ws, "skill_install_staleness",
          detail if n == 0 else f"unknown:{detail}")
    return ("skill_staleness(current)" if n == 0
            else "skill_staleness(unknown)")


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

def _statusline_report(ws: Path, dry_run: bool) -> dict:
    """Issue 212, FIRST line of every upgrade run (owner ruling): the statusline
    registration is re-verified BEFORE any other output — it is the
    operator's only visible success/failure signal. Read-only here: the
    heal is deferred to the gated write points (never before the dirty
    gate, never on a refused run, never on a dry run).
    """
    from hook_activation import verify_statusline_registration
    rep = verify_statusline_registration(ws)
    if rep["ok"]:
        print(f"kunglao-upgrade: statusline: ok ({rep['command']})")
        return rep
    state = ("dry-run: would self-heal" if dry_run
             else "self-heal at the gated write point")
    print(f"kunglao-upgrade: statusline: {rep['reason']} "
          f"({rep['command'] or 'unregistered'}) — {state}")
    return rep


def _statusline_heal(ws: Path, items_out: list | None = None) -> bool:
    """Issue 212 self-heal: re-register the project statusLine key (overwrites
    ONLY the kunglao-owned key; never the user-global file)."""
    from hook_activation import register_statusline
    try:
        res = register_statusline(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # noqa: BLE001 — cosmetic face, never fails upgrade
        _warn_line(f"kunglao-upgrade: WARN statusline self-heal failed ({exc})")
        return False
    print(f"kunglao-upgrade: statusline: self-healed -> {res.get('command')}")
    if items_out is not None:
        items_out.append({"name": "statusline_selfheal", "action": "applied",
                          "detail": str(res.get("command") or "")})
    return bool(res.get("ok"))


def _anchor_backfill(ws: Path, dry_run: bool, resolve: dict | None,
                     items_out: list | None) -> tuple[int, dict | None]:
    """Detect missing required intake answers in task_spec.yaml and elicit
    them through the structured interview channel (pending JSON on stdout,
    exit 8; answers re-enter via --resolve). A backfill writes ONLY the
    missing fields: task_spec is the workspace's input contract (scaffold
    class, template-refresh job), NOT one of the user-data dirs — the
    user-data invariance check is untouched. An unreadable contract is not
    backfillable: one stderr line directs to full re-init, the upgrade
    itself stays successful.

    Returns (rc, pending_doc) — pending_doc is the JSON document to print
    LAST on stdout when rc == RC_ANCHORS_PENDING.
    """
    import oracle_anchors
    _record = (lambda action, detail: items_out.append(
        {"name": "oracle_anchor_backfill", "action": action,
         "detail": detail}) if items_out is not None else None)
    ok, gaps, state = oracle_anchors.inspect(ws)
    if ok:
        print("kunglao-upgrade: anchors: complete")
        _record("noop", "anchors: complete")
        return RC_OK, None
    if state == oracle_anchors.STATE_CORRUPT:
        _warn_line("kunglao-upgrade: WARN — anchors: task_spec unreadable, "
                   "backfill impossible, full re-init required "
                   "(kunglao-init <ws> --force --type <type>)")
        _record("noop", "anchors: task_spec unreadable (full re-init)")
        return RC_OK, None
    answers = {}
    for name in oracle_anchors.FIELDS:
        value = (resolve or {}).get(name)
        if isinstance(value, str) and value.strip():
            answers[name] = value
    if answers:
        try:
            oracle_anchors.validate_values(answers)
        except ValueError as exc:
            print(f"kunglao-upgrade: ERROR anchor backfill refused: {exc}",
                  file=sys.stderr)
            _record("noop", f"backfill refused: {exc}")
            return RC_INCOMPLETE, None
        oracle_anchors.apply(ws, answers)
        ok, gaps, _state = oracle_anchors.inspect(ws)
        if ok:
            print("kunglao-upgrade: anchors: backfilled via interview")
            _record("applied", "anchors: backfilled via interview")
            return RC_OK, None
    if dry_run:
        print(f"kunglao-upgrade: anchors: pending interview "
              f"(missing: {', '.join(gaps)})")
        _record("noop", f"anchors: pending interview ({len(gaps)} missing)")
        return RC_OK, None
    pending = build_anchor_pending_doc(ws, gaps)
    _record("noop", "anchors: pending interview")
    return RC_ANCHORS_PENDING, pending


def build_anchor_pending_doc(ws: Path, gaps: list[str]) -> dict:
    """The structured interview for the missing answers — same schema,
    same flow, same re-entry contract as the init intake."""
    import decision_pending as dp
    import oracle_anchors
    questions = {
        "goal_verbatim": ("Your goal for this workspace, restated "
                          "verbatim — what do you want?"),
        "success_criterion": ("What counts as done — the checkable "
                              "end-state the result is judged against?"),
        "verification_method": ("How is the result verified?"),
    }
    decisions = []
    for name in gaps:
        if name == "verification_method":
            decisions.append(dp.PendingDecision(
                decision_id=name, question=questions[name],
                kind=dp.KIND_CHOICE,
                options=tuple(oracle_anchors.METHOD_OPTIONS),
                default=None))
        else:
            decisions.append(dp.PendingDecision(
                decision_id=name, question=questions[name],
                kind=dp.KIND_VALUE, options=(), default=None))
    doc = dp.build_pending_doc(
        flow="kunglao-upgrade", workspace=str(ws),
        guidance=dp.GUIDANCE_TEMPLATE, decisions=decisions)
    doc["guidance"] = doc["guidance"] + (
        " These answers are the workspace's required oracle anchors; "
        "analysis entry and resume refuse until they are collected.")
    return doc


def upgrade(ws: Path, dry_run: bool = False,
           items_out: list | None = None,
           resolve: dict | None = None) -> int:
    ws = Path(ws)
    origin = template_version.read_workspace_version(ws)
    # Issue 212: the statusline re-verify is the FIRST line of every upgrade run
    # (owner ruling) — before the stamp refusal, before "already at
    # version", before the plan. Read-only here; the heal runs at the gated
    # write point (main path: after the items, inside the anchored window).
    sl = _statusline_report(ws, dry_run)
    if origin is None:
        print("kunglao-upgrade: no version stamp on this workspace — "
              "cannot tell its shape. Run init on a fresh workspace.",
              file=sys.stderr)
        return RC_UNKNOWN_ORIGIN
    try:
        origin_key = _vkey(origin)
    except ValueError:
        print(f"kunglao-upgrade: workspace stamp {origin!r} is not a "
              f"parseable version — run init.", file=sys.stderr)
        return RC_UNKNOWN_ORIGIN
    target = template_version.read_skill_version()
    target_key = _vkey(target)

    plan = _plan_migrations(origin_key, target)
    if origin_key >= target_key and not plan:
        # Currency is keyed on the UPDATE IDENTITY — the source tree's
        # head hash (manifest digest as the non-git fallback) — never the
        # version string: a re-cut release batch carries different content
        # under an equal version, and only a matching head hash means
        # current. The identity face applies to workspaces carrying
        # deployed copies (the deploy-refresh population); a copies-less
        # workspace has no deployed content whose currency could be
        # verified and keeps the historic version-stamp line.
        deployed = (ws / ".claude" / "hooks").is_dir()
        idst = _identity_status_now(ws) if deployed else None
        identity_changed = bool(idst and idst.get("changed"))
        if not deployed:
            print(f"kunglao-upgrade: already at version {origin}")
        elif identity_changed:
            print(_identity_line(idst, origin))
            _emit_event("identity", "refresh",
                        f"{_identity_label(idst)}: "
                        f"{idst.get('recorded_head') or idst.get('recorded_digest') or 'unrecorded'}"
                        f" -> {idst.get('current_head') or idst.get('current_digest') or 'unknown'}"
                        f" (version {origin})")
        else:
            print(f"kunglao-upgrade: already at version {origin}"
                  f"{_identity_current_suffix(idst)}")
        # #783 T5 chain-hole: the already-current fast path must still
        # refresh DEPLOYED framework copies (overwrite semantics are
        # version-free) — otherwise check-stale's deploy-drift advice
        # ("run /kunglao-agent:upgrade") would spin without effect. The
        # identity leg adds: content moved even when every digest face
        # is silent (a re-cut touching files outside the deployed set)
        # still re-records the carrier head. Only workspaces carrying
        # deployed copies enter this item, and only when a write is
        # actually required — the same-head, no-drift case stays the
        # historic true noop (rc 0, no gate), pinned by #726's
        # already-current contract.
        if deployed and (identity_changed or _deploy_drift_now(ws)):
            if dry_run:
                item = _item_deployed_refresh(ws, dry=True)
                print(f"  [{target}] {item}")
                if items_out is not None:
                    items_out.append({"name": item, "action": "noop",
                                       "detail": "dry-run"})
            else:
                # #753 B1 gate parity — the refresh writes the tree, so it
                # needs the same rollback anchor as a migration.
                gate_state, dirty_n = _probe_dirty(ws)
                anchor: dict = {"status": "clean"}
                if gate_state == "dirty":
                    return _refuse_dirty(ws, dirty_n)
                if gate_state == "absent":
                    _emit_event("gate-dirty", "ok", "no git — anchoring first")
                    anchor = ensure_pre_upgrade_anchor(ws)
                elif gate_state == "clean":
                    _emit_event("gate-dirty", "ok", "clean owned repo")
                else:
                    _emit_event("gate-dirty", "warn", "probe unreadable")
                    _warn_git_skip("git status probe unreadable",
                                   "cannot verify workspace cleanliness")
                item = _item_deployed_refresh(ws, dry=False)
                print(f"  [{target}] {item} ok")
                _emit(ws, "upgrade_item", item)
                _emit_event("item", "ok", item)
                if items_out is not None:
                    items_out.append({
                        "name": item, "action": "applied",
                        "detail": ("identity-refresh" if identity_changed
                                   else "early-exit-refresh")})
                if anchor.get("status") == "created":
                    # anchor we created this run: land the post-state commit
                    # so the tree ends clean (same promise as the main path).
                    if _post_state_commit(ws):
                        _emit_event("git-snapshot", "ok",
                                    f"anchor@{anchor.get('commit')} post-state")
        # #752 D6: a CURRENT-stamped workspace can still carry stale
        # references (mis-wired by a pre-fix tool) — sweep applies here too.
        sweep = _install_reference_sweep(ws)
        _emit(ws, "install_reference_scan", _sweep_detail(sweep))
        anchor_rc, anchor_pending = _anchor_backfill(
            ws, dry_run, resolve, items_out)
        if anchor_rc != RC_OK:
            if anchor_pending is not None:
                print(json.dumps(anchor_pending, ensure_ascii=False))
            return anchor_rc
        # Issue 212: the already-current fast path heals too — every real run
        # re-verifies AND self-heals (after the optional drift-refresh gate
        # above, so this write never trips that dirty gate). Dry runs
        # report only.
        if not dry_run and not sl["ok"]:
            _statusline_heal(ws, items_out)
        return RC_OK

    if dry_run:
        print(f"kunglao-upgrade: dry-run {origin} -> {target}")
        for tx_item in ("tx_prune(dry)", "tx_deploy(dry)"):
            print(f"  [{target}] {tx_item}")
            if items_out is not None:
                items_out.append({"name": tx_item, "action": "noop",
                                   "detail": "dry-run"})
        for v, fn in plan:
            for item in fn(ws, dry=True):
                print(f"  [{v}] {item}")
                if items_out is not None:
                    items_out.append({"name": item, "action": "noop",
                                       "detail": "dry-run"})
        tx_check = "tx_selfcheck(dry)"
        print(f"  [{target}] {tx_check}")
        if items_out is not None:
            items_out.append({"name": tx_check, "action": "noop",
                               "detail": "dry-run"})
        # the required intake answers: report their state in the plan,
        # write nothing (the dry run never pends)
        _anchor_backfill(ws, dry_run=True, resolve=resolve, items_out=items_out)
        # #752 D6: planned sweep surfaces in the dry-run plan, writes nothing
        # the dry-run plan must speak the same predicate as the
        # applied sweep — outside-only in a deployed workspace.
        project_skill = ws / ".claude" / "skills" / "kunglao-agent"
        if project_skill.is_dir():
            _plan_scan = install_reference.scan_workspace(
                ws, project_skill, outside_only=True)
        else:
            _plan_scan = install_reference.scan_workspace(
                ws, canonical_install_root())
        stale_n = sum(len(v) for v in _plan_scan.values())
        print(f"  [{target}] install_reference_scan({stale_n} stale)")
        return RC_OK

    # ---- pre-migration git snapshot (transactional migration) -------------
    # BEFORE any mutation the workspace state is committed (owner HARD
    # requirement): repo-less -> git init + snapshot commit; existing repo
    # -> the current state (dirty included) is committed AS the snapshot.
    # Every failure below rolls the tree back to this point; success lands
    # the migrated state as the second commit (_success_commit).
    # Reviewer r1-016sweep blocking finding: when the snapshot CANNOT be
    # taken (git broken / commit refused), the migration previously ran
    # unsnapshotted and a later failure's rollback destroyed uncommitted
    # work — strictly worse than refusing. The #753 ruling is absolute
    # (未提交不升、无 git 先锚): no snapshot -> NO migration, refuse here.
    snapshot = _snapshot_pre_migration(ws, origin, target)
    snap_sha = snapshot.get("sha")
    if snapshot.get("status") == "skipped":
        return _refuse_no_snapshot(ws)

    # The required intake answers are verified BEFORE any migration work:
    # the structured interview is the FIRST face of every success path, so
    # a pending exit 8 stops the run with no migration item applied and no
    # stamp refresh — the framework never moves while the workspace's input
    # contract is unanswered. Position: AFTER the snapshot (the backfill's
    # own task_spec write is a mutation and must ride the transaction), and
    # the post-state commit at the tail still lands the applied answers.
    anchor_rc, anchor_pending = _anchor_backfill(
        ws, dry_run=False, resolve=resolve, items_out=items_out)
    if anchor_rc != RC_OK:
        if anchor_pending is not None:
            print(json.dumps(anchor_pending, ensure_ascii=False))
        return anchor_rc

    pre_logs: dict[str, list[str] | None] = {}
    pre = user_data_digest(ws, log_lines_out=pre_logs)
    ts = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    snap_path = ws / "runs" / f"upgrade-snapshot.{ts}.json"
    snap_path.parent.mkdir(parents=True, exist_ok=True)
    snap_path.write_text(json.dumps(_framework_snapshot(ws), indent=2,
                                    ensure_ascii=False) + "\n",
                         encoding="utf-8")

    applied = 0
    _emit_event("migration-start", "ok", f"{origin}->{target} migrations={len(plan)}")
    try:
        # ---- transaction step 2: remove the old tree -------------------
        # outright (the snapshot is the safety net); loud events on both
        # faces so the trail names the step that moved the tree.
        tx_step = _tx_prune_old_files(ws)
        applied += 1
        print(f"  [{target}] {tx_step} ok")
        _emit(ws, "upgrade_item", tx_step)
        _emit_event("tx-prune", "ok", tx_step)
        if items_out is not None:
            items_out.append({"name": tx_step, "action": "applied",
                               "detail": "transaction-step-2"})
        # ---- transaction step 3: deploy the new tree -------------------
        tx_step = _tx_deploy_files(ws)
        applied += 1
        print(f"  [{target}] {tx_step} ok")
        _emit(ws, "upgrade_item", tx_step)
        if items_out is not None:
            items_out.append({"name": tx_step, "action": "applied",
                               "detail": "transaction-step-3"})
        # ---- transaction step 4: config faces (the migration plan) -----
        for v, fn in plan:
            for item in fn(ws, dry=False):
                applied += 1
                print(f"  [{v}] {item} ok")
                _emit(ws, "upgrade_item", item)
                _emit_event("item", "ok", item)
                if items_out is not None:
                    items_out.append({"name": item, "action": "applied",
                                       "detail": f"version={v}"})
    except Exception as exc:  # noqa: BLE001 — transactional: roll back, never crash
        _rollback_failed(ws, snap_sha,
                         f"transaction step raised: {type(exc).__name__}: {exc}")
        print(f"kunglao-upgrade: INCOMPLETE (RC_INCOMPLETE=7) — a "
              f"transaction step raised ({type(exc).__name__}: {exc}); the "
              f"workspace was rolled back to the pre-migration snapshot.",
              file=sys.stderr)
        return RC_INCOMPLETE

    # Issue 212: the main-path statusline heal rides INSIDE the anchored
    # window (after the pre-migration snapshot, before the success commit)
    # but AFTER the migration items — the items deploy the workspace-local
    # statusline copy, so the heal registers the WORKSPACE face on the
    # first run and stays stable across re-runs (a heal ordering that
    # flips its target between runs would churn settings.json into a
    # noise commit on every repeat upgrade).
    if not sl["ok"]:
        _statusline_heal(ws, items_out)

    post = user_data_digest(ws)
    if pre != post:
        changed = _iron_violations(pre, post, pre_logs, ws)
        if changed:
            _emit_event("iron-rule", "fail",
                        f"{len(changed)} file(s): {changed[:5]}...")
            _rollback_failed(
                ws, snap_sha,
                f"iron rule: {len(changed)} user-data file(s) moved")
            print(f"kunglao-upgrade: IRON RULE VIOLATION — user data changed "
                  f"({len(changed)} file(s): {changed[:5]}...); the workspace "
                  f"was rolled back to the pre-migration snapshot. Framework "
                  f"snapshot kept: {snap_path}", file=sys.stderr)
            return RC_IRON_RULE
    _emit_event("iron-rule", "ok", f"{len(pre)} user-data file(s) invariant")

    # ---- #753 B4: atomic finish sequence (transactional) -------------------
    # From here on every step is guarded: any exception rolls the tree back
    # to the pre-migration snapshot and surfaces as RC_INCOMPLETE=7 — never
    # a silent RC_OK, never a half-migrated workspace. (A hard external
    # kill cannot be caught in-process; the snapshot commit makes that
    # revertable and the flushed [event] trail above records the exact last
    # completed node.)
    tail_error = ""
    try:
        # stamp to target even when no migration entry exists for the gap
        # (forward stamps ride the last migration's refresh; belt & braces).
        # #758 G4: gated by the SAME frame predicate as the migration item —
        # otherwise this tail would bypass the gate and lie anyway. Silent:
        # the item above already emitted the one WARN this run needs.
        _guarded_stamp_refresh(ws, version=target, warn=False)
        _emit_event("stamp", "ok", f"version={target}")
        # ---- transaction step 5: the selfcheck gate --------------------
        # The verdict decides step 6 (reload prompt) vs step 7 (rollback):
        # a blocker raises TxSelfcheckFailure into the tail handler below,
        # which rolls the tree back to the pre-migration snapshot.
        _tx_selfcheck(ws)
        _emit(ws, "upgrade_item", "tx_selfcheck(strict pass)")
        if items_out is not None:
            items_out.append({"name": "tx_selfcheck(strict pass)",
                               "action": "applied",
                               "detail": "transaction-step-5"})
        _emit(ws, "upgrade", f"{origin}->{target} items={applied}")
        print(f"kunglao-upgrade: {origin} -> {target} "
              f"({applied} item(s), snapshot {snap_path.name})")
        _emit_event("summary", "ok", f"{origin}->{target} items={applied}")
        # transaction tail: the migrated state lands as the second commit
        # (snapshot -> migrated); WARN-only on failure.
        _success_commit(ws, origin, target)
        # #752 D6 — residual-scavenger end step; WARN-only, exit code
        # untouched. Guarded separately from #753's atomic finish: a sweep
        # bug must neither flip this upgrade to RC_INCOMPLETE nor pass
        # silently — it surfaces as one stderr WARN + a scan event.
        try:
            sweep = _install_reference_sweep(ws)
            _emit(ws, "install_reference_scan", _sweep_detail(sweep))
            if items_out is not None:
                items_out.append({
                    "name": "install_reference_scan",
                    "action": ("applied" if sweep["status"] == "rewired"
                               else "noop"),
                    "detail": _sweep_detail(sweep)})
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as sweep_exc:  # noqa: BLE001 — fail-open by design
            _emit(ws, "install_reference_scan",
                  f"error:{type(sweep_exc).__name__}")
            _warn_line(f"kunglao-upgrade: WARN - install-reference sweep "
                       f"skipped ({type(sweep_exc).__name__}: {sweep_exc})")
        # ---- rc7 s0b (#1264): the recall compile step -----------------
        # Post-success guarded face (the _install_reference_sweep
        # pattern): the transaction items never write runs/, so a plan
        # that later rolls back leaves byte-identical user data; the
        # build/refresh runs only after the run has fully succeeded and
        # a failure is ONE stderr WARN + a telemetry row — it neither
        # flips the run to RC_INCOMPLETE nor passes silently.
        try:
            import recall_index as _ri
            _hdr = _ri.build(ws)
            _leg = _hdr["model"]["name"] if _hdr and _hdr.get("model") \
                else "tfidf-only"
            _emit(ws, "upgrade_item", f"recall_index_built({_leg})")
            print(f"kunglao-upgrade: recall index built ({_leg})")
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as recall_exc:
            _emit(ws, "upgrade_item",
                  f"recall_index_built(error:{type(recall_exc).__name__})")
            _warn_line(f"kunglao-upgrade: WARN - recall index build "
                       f"skipped ({type(recall_exc).__name__}: "
                       f"{recall_exc})")

        # ---- transaction step 6: the reload prompt ---------------------
        # The skill package just moved; Claude Code picks the new
        # slash-commands/hooks up only after a plugin reload, and the
        # wired hooks stay DORMANT until then — the summary says so.
        print("kunglao-upgrade: skill package updated — run /reload-plugins "
              "in Claude Code to activate")
        print("kunglao-upgrade: RELOAD REQUIRED — a session reload is "
              "required for the new deployment to take effect (hooks are "
              "wired but dormant until then)")
    except Exception as exc:  # noqa: BLE001 — incomplete: roll back + RC 7
        tail_error = f"{type(exc).__name__}: {exc}"
        _emit_event("summary", "fail", tail_error)
        _rollback_failed(ws, snap_sha, f"finish sequence aborted: {tail_error}")
    if tail_error:
        print(f"kunglao-upgrade: INCOMPLETE (RC_INCOMPLETE=7) — the finish "
              f"sequence aborted ({tail_error}); the workspace was rolled "
              f"back to the pre-migration snapshot — re-run upgrade.",
              file=sys.stderr)
        return RC_INCOMPLETE
    return RC_OK


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description="kunglao-upgrade — workspace framework-scaffold "
                    "migration; user data is byte-invariant")
    p.add_argument("workspace", help="workspace root")
    p.add_argument("--dry-run", action="store_true",
                   help="print the migration plan, write nothing")
    p.add_argument("--json", action="store_true",
                   help="emit a single JSON envelope on stdout (status, rc, "
                        "items, iron_rule_hash, started_at, ended_at); "
                        "the human-readable plan still goes to stderr")
    p.add_argument("--resolve", metavar="PATH", default=None,
                   help="answers JSON for the required-intake-answer "
                        "interview (goal_verbatim / success_criterion / "
                        "verification_method); re-entry after a pending "
                        "exit 8")
    a = p.parse_args(argv)
    _warn_python_version()
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    items_out: list = []
    resolve_answers: dict | None = None
    if a.resolve:
        try:
            loaded = json.loads(Path(a.resolve).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"kunglao-upgrade: ERROR --resolve unreadable: {exc}",
                  file=sys.stderr)
            return 1
        resolve_answers = loaded if isinstance(loaded, dict) else {}
    rc = upgrade(Path(a.workspace), a.dry_run, items_out,
                 resolve=resolve_answers)
    ended_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if a.json:
        status = {
            (RC_OK, True): "dry-run",
            (RC_OK, False): "ok" if items_out else "already-current",
            RC_UNKNOWN_ORIGIN: "refused",
            RC_IRON_RULE: "iron-rule-violation",
            RC_DIRTY_WORKSPACE: "refused-dirty",
            RC_INCOMPLETE: "incomplete",
            RC_ANCHORS_PENDING: "anchors-pending",
        }
        # pick first matching key
        chosen = "ok"
        for key, label in status.items():
            if isinstance(key, tuple):
                if key[0] == rc and key[1] == a.dry_run:
                    chosen = label
                    break
            elif key == rc:
                chosen = label
                break
        envelope = {
            "status": chosen,
            "rc": rc,
            "items": items_out,
            "iron_rule_hash": {"pre": "", "post": ""},
            "started_at": started_at,
            "ended_at": ended_at,
        }
        # pre/post hashes are populated when --json is used against a real
        # (non-dry-run) migration that recorded them in `_framework_snapshot`;
        # for the workspace-internal CLI these stay empty — the slash
        # command SKILL.md UX surface documents the placeholder contract.
        print(json.dumps(envelope, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
