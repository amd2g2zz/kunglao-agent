#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""write_guard.py — PreToolUse Edit/Write gate on the four contract carriers (#532).

WHY: every write-side checker already existed on dev and none of them had a
mechanical caller. lint_facts' only production caller was migrate_facts.py;
write_gate R1/R2 had zero hook callers; compare_register_change_proven_gate
had zero callers. All 8 registered hooks sat on Agent/Bash/Stop matchers, so
an agent editing facts/F001.md directly hit ZERO gates. The 2026-08-20
external workspace audit reproduced 3 imitation facts, a ghost claim cite
(`q1`), and a self-stamped verdict through exactly this hole.

Scope — the FOUR contract carriers, and nothing else:
    facts/**.md            schema + claim existence (L-1) + R1/R2/W-2 stamps
    notes/**.md            R1 maker-checker stamp re-verification + L-6 mix
    claim-register.yaml    status-change legality (lint-side ghost/claim refs)
    facts/_INDEX.md        row-shape validation (L-2/W-4 format drift)

Method — POST-IMAGE ADJUDICATION: the hook reconstructs what the file WOULD
contain after the tool call (Write -> tool_input.content; Edit -> current text
with old_string->new_string applied), materializes it into a throwaway shadow
workspace under tempfile, and runs the UNMODIFIED existing checkers against
that shadow. No checker learns a new "pending write" API and no real file is
touched before the verdict.

Posture — FAIL CLOSED, and NOT activation-gated. Unlike the Agent-matcher
hooks (which sleep outside a 30-min activation TTL), the write face is armed
whenever the target is a carrier: the failure mode this hook exists to stop is
precisely "nobody dispatched, so nothing was armed" (#533 F-H2). An
unadjudicable carrier write (no resolvable workspace, checker import failure,
checker raise) BLOCKS.

Exit contract (Claude Code PreToolUse):
    0  allow  — non-carrier target, or every checker clean
    2  block  — stderr carries the reason, which Claude Code feeds back to
                the model; every block also lands in kunglao_log (#532 item 5)

Wiring (register_hooks / hook_activation --wire-up, PreToolUse):
    matcher "Edit|Write|MultiEdit" -> this file (uv run --project <skill_root>).
"""
from __future__ import annotations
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
except ImportError:  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import json
import locale
import re
import shutil
import sys
import tempfile
import time

import gate_policy  # #801 Face 2: the gate-layering authority (hooks/)
from pathlib import Path

from _path_hygiene import ensure_on_path, ensure_scripts_path, load_hooks_lib  # noqa: E402  # #671 authority

SKILL_DIR = Path(__file__).resolve().parent.parent
# #671: module-level membership via the hygiene authority. Order-faithful to
# the two bare inserts this replaces: hooks/ ends up AHEAD of scripts/ (the
# lib_kunglao ambiguity — #568 lesson), so scripts/ is ensured first
# (position-stable) and hooks/ move-to-front LAST lands it in front.
ensure_scripts_path()
# #770: position-stable membership (front=True reordered shared-name twins);
ensure_on_path(SKILL_DIR / "hooks")

try:
    import runtime_switches as _runtime_switches
except ImportError:  # partial-deploy lifeline, never block
    _runtime_switches = None

RC_ALLOW = 0
RC_BLOCK = 2

# ---------- #57 gate 4: status-first (worker's first worker-surface write) ----------
# kunglao-worker.md §1c write order: the worker-status file is the FIRST
# thing a worker writes (rule #4 / W-15). Enforcement point: this hook sees
# every Write/Edit target, so the first WORKER-SURFACE write of a session is
# adjudicated here — if it is not the status sync, the write is BLOCKed with
# the concrete repair path (the worker writes the status line, then retries:
# the session self-heals in one step). Posture:
#   - FAIL_OPEN without a payload session_id (no session identity = no
#     firsts to judge) and when no dispatched worker is live (scan_active_
#     workers = the #37 canonical liveness source — zero live workers means
#     this face is not a worker session's);
#   - orchestrator carriers (register / state / spec / ledger) are exempt —
#     they have their own proven-gate legs;
#   - writes outside the worker surfaces (facts/notes/evidence/runs) are not
#     "first action" evidence and are not tracked;
#   - only the FIRST worker-surface write per session is judged; state lives
#     in runs/.status-first.json (session_id -> first target, TTL-pruned,
#     capped, fail-open IO — bookkeeping must never break the gate).
STATUS_FIRST_STATE = "runs/.status-first.json"
STATUS_FIRST_TTL_SECONDS = 48 * 3600
STATUS_FIRST_MAX_ENTRIES = 400
STATUS_FIRST_SURFACES = frozenset({"facts", "notes", "evidence", "runs"})
_ORCHESTRATOR_CARRIERS = frozenset({
    "claim-register.yaml", "analysis_state.txt", "task_spec.yaml",
    "task-oracle.yaml", "ledger.jsonl",
})
_WORKER_STATUS_PREFIX = "worker-status-"


def _is_worker_status_target(rel: Path) -> bool:
    """runs/worker-status-*.md — the status-sync write itself."""
    return (len(rel.parts) == 2 and rel.parts[0] == "runs"
            and rel.name.startswith(_WORKER_STATUS_PREFIX)
            and rel.suffix == ".md")


def _ws_has_live_workers(ws: Path) -> bool:
    """The #37 canonical worker-liveness source.

    FAIL_CLOSED (owner ruling 2026-09-28): a liveness-scan ERROR treats
    the workspace as ARMED (was: not armed) — a guard that cannot see
    must not wave writes through; the status-first checks then run on
    their own merits. The accepted tradeoff: a lib outage blocks the
    affected writes until the wiring is fixed."""
    try:
        n, _stuck = load_hooks_lib().scan_active_workers(ws)
        return bool(n)
    except Exception as exc:  # noqa: BLE001 — FAIL_CLOSED (owner ruling 2026-09-28)
        warn("gate_error:worker_liveness_scan",
             f"{type(exc).__name__}: {exc}")
        return True


def _load_status_first_state(ws: Path) -> dict:
    path = ws / STATUS_FIRST_STATE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}                       # no state yet: the honest empty
    except (OSError, ValueError) as exc:
        warn("write_guard_status_first_read",
             f"{type(exc).__name__}: {exc} — state reads as empty")
        return {}
    if not isinstance(data, dict):
        return {}
    now = time.time()
    return {sid: rec for sid, rec in data.items()
            if isinstance(rec, dict)
            and now - float(rec.get("ts") or 0) <= STATUS_FIRST_TTL_SECONDS}


def _record_status_first(ws: Path, sid: str, target_posix: str) -> None:
    state = _load_status_first_state(ws)
    state[sid] = {"target": target_posix, "ts": time.time()}
    if len(state) > STATUS_FIRST_MAX_ENTRIES:
        keep = sorted(state.items(), key=lambda kv: float(
            kv[1].get("ts") or 0))[-STATUS_FIRST_MAX_ENTRIES:]
        state = dict(keep)
    path = ws / STATUS_FIRST_STATE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        warn("_record_status_first", f"{type(exc).__name__}: {exc}")


def status_first_block(ws: Path, payload: dict, rel: Path) -> str | None:
    """#57 gate 4 judgment for one Write/Edit target. None = allow; str = the
    block reason carrying the repair path. See the block comment above."""
    sid = str(payload.get("session_id") or "").strip()
    if not sid:
        return None  # no session identity — cannot judge firsts (FAIL_OPEN)
    if not _ws_has_live_workers(ws):
        return None  # no dispatched worker live — not the worker face
    rel_posix = rel.as_posix()
    if rel_posix in _ORCHESTRATOR_CARRIERS:
        return None  # orchestrator carriers have their own gate legs
    if not rel.parts or rel.parts[0] not in STATUS_FIRST_SURFACES:
        return None  # outside the worker write surface — not tracked
    if _is_worker_status_target(rel):
        _record_status_first(ws, sid, rel_posix)
        return None  # compliant: the status sync IS the first write
    if sid in _load_status_first_state(ws):
        return None  # not this session's first worker-surface write
    _record_status_first(ws, sid, rel_posix)
    return (
        "the worker's first worker-surface write must be the status sync "
        "(#57 gate 4, kunglao-worker.md §1c write order). Fix: write your "
        "worker-status FIRST — create runs/worker-status-<your-id>.md with "
        "the first line `[HH:MM] step: started <task> | status: in-progress` "
        "(append one line per step; the final `status: done` line declares "
        "`artifacts:`), then retry this write.")

# #686: opt-in decision-flow trace. stderr is already the block channel, so
# debug lines are additive and only appear when the env var is set — zero
# effect on the exit contract otherwise. Exists because the #686 failure
# (silent allow on must-block writes) was misattributed to the rule layer
# for days with no in-tree way to see where the decision died.
_DEBUG = (_runtime_switches.get_bool("KUNGLAO_WG_DEBUG")
          if _runtime_switches is not None else False)


def _dbg(msg: str) -> None:
    if _DEBUG:
        print(f"wg-debug: {msg}", file=sys.stderr)

# The four contract carriers. Resolved by carrier_of(); the INDEX constant
# exists because facts/_INDEX.md must beat the generic facts/** rule.
CARRIER_FACT = "fact"
CARRIER_NOTE = "note"
CARRIER_REGISTER = "register"
CARRIER_INDEX = "index"
CARRIER_BLOCKER = "blocker"  # #340 scope A: blockers/*.md — the premise carrier

# What the shadow workspace must carry for the checkers to reach their
# evidence. Keep this list minimal and explicit: a shadow that copies runs/
# wholesale would make every hook fire O(workspace size).
_SHADOW_TREES = ("facts", "notes", "blockers", "references")
_SHADOW_FILES = ("claim-register.yaml", "analysis_state.txt")
_SHADOW_RUNS_GLOBS = ("*-verify-*.md", "verify-*.json")


def _parse_payload_text(text: str) -> dict:
    """JSON-parse the decoded stdin text; non-dict JSON degrades to {}.

    #686: a list/scalar payload used to reach main() and crash on
    payload.get() with an AttributeError traceback (rc=1 class); treat it
    like every other unparseable payload — "not a file-writing tool call"."""
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _read_payload() -> dict:
    """Claude Code hands the hook one JSON object on stdin.

    #686: stdin is read as BYTES and decoded through an explicit charset
    chain — utf-8 (the Claude Code wire format), then the host locale (the
    shape every locale-defaulting caller emits, e.g. a cp936/GBK Windows
    host), then utf-8 with replacement so the JSON structure survives when
    neither fits. Reading through the text layer used to raise
    UnicodeDecodeError on the locale step (any non-ASCII byte, e.g. the
    em-dash in fact bodies, GBK-encoded by the parent), which the bare
    except swallowed into {} — main() then returned RC_ALLOW before the
    target was ever known: every must-block carrier write sailed through
    with rc=0 and empty stderr on cp936 hosts (Linux is utf-8 end-to-end,
    so CI never saw it). Bytes + chain cannot raise on content."""
    try:
        buf = getattr(sys.stdin, "buffer", None)
        raw = buf.read() if buf is not None else sys.stdin.read()
    except (OSError, ValueError) as exc:  # unreadable stdin is unadjudicable
        warn("write_guard_stdin", f"{type(exc).__name__}: {exc}")
        return {}
    if not raw.strip():
        return {}
    if isinstance(raw, str):  # detached/replaced stdin with no buffer
        return _parse_payload_text(raw)
    text = None
    for enc in ("utf-8", locale.getpreferredencoding(False)):
        try:
            text = raw.decode(enc)
            _dbg(f"payload decoded as {enc} ({len(raw)} bytes)")
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
        _dbg(f"payload decoded via utf-8 replacement ({len(raw)} bytes) — "
             f"charset mismatch, structure may degrade")
    return _parse_payload_text(text)


def resolve_workspace(payload: dict) -> Path | None:
    """cwd (or the target's ancestor) that carries kunglao workspace markers."""
    try:
        from _path_hygiene import load_hooks_lib  # #770 canonical twin bind
        _rw = load_hooks_lib().resolve_workspace
    except (ImportError, AttributeError) as exc:  # degrade to the local walk below
        warn("write_guard_resolver_bind", f"{type(exc).__name__}: {exc}")
        _rw = None
    if _rw is not None:
        try:
            ws = _rw(payload)
        # never trust an imported resolver blindly
        except (OSError, ValueError, AttributeError) as exc:
            warn("write_guard_resolver", f"{type(exc).__name__}: {exc}")
            ws = None
        if ws is not None:
            return Path(ws)
    target = (payload.get("tool_input") or {}).get("file_path")
    start = Path(target).resolve().parent if target else Path(
        payload.get("cwd") or ".").resolve()
    try:
        for cand in (start, *start.parents):
            if (cand / "claim-register.yaml").exists() and (cand / "facts").is_dir():
                return cand
    except OSError:
        return None
    return None


def carrier_of(ws: Path, target: Path) -> str | None:
    """Which contract carrier does `target` belong to? None = out of scope."""
    try:
        rel = Path(target).resolve().relative_to(Path(ws).resolve())
    except (ValueError, OSError):
        return None
    parts = rel.parts
    if rel.as_posix() == "facts/_INDEX.md":
        return CARRIER_INDEX
    if rel.as_posix() == "claim-register.yaml":
        return CARRIER_REGISTER
    if parts and parts[0] == "facts" and rel.suffix == ".md":
        return CARRIER_FACT
    if parts and parts[0] == "notes" and rel.suffix == ".md":
        return CARRIER_NOTE
    if parts and parts[0] == "blockers" and rel.suffix == ".md":
        # #340 scope A: the premise carrier — schema v2 + probe-evidence
        # gate (README.md included; the blocker lint skips the #538 stub).
        return CARRIER_BLOCKER
    return None


def looks_like_carrier(target: Path) -> bool:
    """Path-SHAPE heuristic used when no workspace resolves: block only when
    the path claims to be a contract carrier (otherwise this hook would block
    every edit in every non-kunglao repo the user happens to open)."""
    parts = Path(target).parts
    name = Path(target).name
    return ("facts" in parts or "notes" in parts or "blockers" in parts
            or name == "claim-register.yaml")


#: the harness-stamped creating-dispatch field in a fact's frontmatter
CREATED_BY_FIELD = "created_by_dispatch"


def _fm_block(text: str) -> tuple[int, int] | None:
    """(start, end) offsets of the YAML frontmatter body of a fact text —
    the lines between the opening ``---`` and the closing ``---``. None
    when the text carries no closed frontmatter block."""
    if not text.startswith("---\n"):
        return None
    close = text.find("\n---", 4)
    if close == -1:
        return None
    return 4, close


def _fm_claim_id(text: str) -> str:
    """The fact's ``claim_id`` from its frontmatter (empty when absent).
    A YAML fault degrades to empty — the stamper then falls back to the
    claim-less resolution, never guesses."""
    span = _fm_block(text)
    if span is None:
        return ""
    try:
        import yaml as _y
    except ImportError:
        return ""
    try:
        doc = _y.safe_load(text[span[0]:span[1]]) or {}
    except _y.YAMLError as exc:  # malformed frontmatter is unstamped
        warn("write_guard_fm_claim_id", f"{type(exc).__name__}: {exc}")
        return ""
    if not isinstance(doc, dict):
        return ""
    return str(doc.get("claim_id") or "").strip()


#: the creating-dispatch id shape (the dispatch ledger's mint)
_DISPATCH_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def _fm_field(text: str, field: str) -> str | None:
    """The frontmatter's raw value for one key (None when the key is
    absent). A YAML fault degrades to None — never a guess."""
    span = _fm_block(text)
    if span is None:
        return None
    for line in text[span[0]:span[1]].splitlines():
        if re.match(rf"^{re.escape(field)}\s*:", line):
            return line.split(":", 1)[1].strip() or None
    return None


def _set_fm_field(text: str, field: str, value: str) -> str:
    """Set/replace one frontmatter entry — or REMOVE every entry when
    ``value`` is empty (the fact_status_sync rewrite discipline: only
    this field moves; every other byte of the fact is preserved)."""
    span = _fm_block(text)
    if span is None:
        return text
    start, end = span
    out: list[str] = []
    done = False
    for line in text[start:end].splitlines():
        if re.match(rf"^{re.escape(field)}\s*:", line):
            if not done and value:
                out.append(f"{field}: {value}")
                done = True
            continue
        out.append(line)
    if not done and value:
        out.insert(0, f"{field}: {value}")
    return text[:start] + "\n".join(out) + text[end:]


def stamp_created_by_dispatch(text: str, creating: str | None,
                              existing: str | None = None) -> str:
    """The sanctioned stamper for the creating-dispatch field.

    WRITE-ONCE: ``existing`` — the value the fact already carries from
    creation — always wins, so a later edit can never re-stamp the
    producer to the editing dispatch. Otherwise ``creating`` (the
    harness-resolved dispatch) is written; an empty or unverifiable
    resolution leaves the field ABSENT (the named creator-stamp-missing
    degradation at settle). A caller-supplied value inside ``text`` is
    never carried through — the field is always replaced with the
    harness's own resolution. An id that fails the dispatch-id shape is
    never written: an inconsistent stamp is dropped, never guessed."""
    keep = str(existing or "").strip()
    value = keep if _DISPATCH_ID_RE.match(keep) else ""
    if not value:
        cand = str(creating or "").strip()
        value = cand if _DISPATCH_ID_RE.match(cand) else ""
    return _set_fm_field(text, CREATED_BY_FIELD, value)


def resolve_creator_dispatch(ws: Path, text: str) -> str | None:
    """The dispatch that created the fact — resolved at fact-write time
    from the dispatch-launch stash (``runs/dispatch-launch-<claim>.json``,
    whose ``dispatch_id`` is seal-verified before it is trusted). No
    fallback guess: a claim whose current dispatch cannot be resolved
    with certainty stays unstamped, and settle names the degradation
    (never a silent claim-latest guess)."""
    claim = _fm_claim_id(text)
    if not claim:
        return None
    try:
        from _path_hygiene import ensure_scripts_path
        ensure_scripts_path()
        from rlvr import launch_stash as _ir
        return _ir.current_dispatch_id(ws, claim)
    except (ImportError, OSError, ValueError, KeyError) as exc:
        # fail-open: an unstamped fact is a named degradation at settle,
        # never a crash at write
        warn("write_guard_creator_dispatch", f"{type(exc).__name__}: {exc}")
        return None


def _updated_input(payload: dict, target: Path, current: str | None,
                   stamped: str) -> dict:
    """The tool input whose write lands the STAMPED post-image — the
    write itself is the sanctioned writer path (the hook never touches
    the file behind the tool's back). Write keeps its content shape;
    Edit/MultiEdit express the stamped post-image as one whole-file
    replacement against the current text."""
    tool = str(payload.get("tool_name") or "")
    ti = payload.get("tool_input") or {}
    base = {"file_path": ti.get("file_path") or str(target)}
    if tool == "Write":
        return {**base, "content": stamped}
    if tool == "Edit":
        return {**base, "old_string": current or "", "new_string": stamped,
                "replace_all": False}
    return {**base, "edits": [{"old_string": current or "",
                               "new_string": stamped}]}


def post_image(payload: dict, target: Path) -> tuple[str | None, str]:
    """The text the file WOULD hold after this tool call.

    Returns (text, reason). text=None means the post-image is not
    reconstructible -> the caller must fail closed with `reason`."""
    ti = payload.get("tool_input") or {}
    tool = str(payload.get("tool_name") or "")
    if tool == "Write":
        content = ti.get("content")
        if not isinstance(content, str):
            return None, "Write payload carries no string `content`"
        return content, ""
    if tool in ("Edit", "MultiEdit"):
        try:
            current = target.read_text(encoding="utf-8")
        except OSError as exc:
            return None, f"cannot read current text of {target.name}: {exc}"
        edits = ti.get("edits")
        if not isinstance(edits, list):
            edits = [{"old_string": ti.get("old_string"),
                      "new_string": ti.get("new_string"),
                      "replace_all": bool(ti.get("replace_all"))}]
        text = current
        for e in edits:
            old, new = e.get("old_string"), e.get("new_string")
            if not isinstance(old, str) or not isinstance(new, str):
                return None, "Edit payload carries a non-string old/new_string"
            if old not in text:
                return None, f"old_string not present in {target.name}"
            text = text.replace(old, new) if e.get("replace_all") else \
                text.replace(old, new, 1)
        return text, ""
    return None, f"unsupported tool_name {tool!r} on a contract carrier"


def build_shadow(ws: Path, target: Path, text: str, root: Path) -> Path:
    """Materialize <ws> into <root>/shadow with `target` replaced by `text`."""
    shadow = root / "shadow"
    shadow.mkdir(parents=True, exist_ok=True)
    for tree in _SHADOW_TREES:
        src = ws / tree
        if src.is_dir():
            shutil.copytree(src, shadow / tree, dirs_exist_ok=True)
    for name in _SHADOW_FILES:
        src = ws / name
        if src.is_file():
            shutil.copy2(src, shadow / name)
    runs_src, runs_dst = ws / "runs", shadow / "runs"
    if runs_src.is_dir():
        runs_dst.mkdir(parents=True, exist_ok=True)
        seen: set[Path] = set()
        for pattern in _SHADOW_RUNS_GLOBS:
            for p in runs_src.glob(pattern):
                if p.is_file() and p not in seen:
                    seen.add(p)
                    shutil.copy2(p, runs_dst / p.name)
    rel = Path(target).resolve().relative_to(Path(ws).resolve())
    dst = shadow / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text, encoding="utf-8")
    return shadow


def adjudicate(ws: Path, shadow: Path, carrier: str, rel: Path) -> list[str]:
    """Run every wired checker against the shadow. [] = allow.

    Leg 1 (lint_facts): schema + claim existence (L-1) + _INDEX rows (L-2).
    Leg 2 (write_gate R1/R2): stamp re-verification — scoped to THE FILE
    BEING WRITTEN, so one dirty legacy fact cannot deadlock every future
    write (the whole-workspace audit stays on the write_gate.py CLI face).
    Leg 3 (notes_writer #528): supersedes-chain adjudication of the note
    post-image — a correction without `supersedes:`, a pointer at a
    nonexistent note, or an inherited verify_status stamp is blocked.
    Leg 4 (scope A): blocker schema v2 on the premise carrier — an
    environment-capability attribution without non-empty probe_evidence
    is rejected at write time (error text alone is never evidence), and
    blockers outside schema v2 are rejected at write time.
    """
    violations: list[str] = []
    from lint_facts import lint_index, lint_workspace
    if carrier == CARRIER_INDEX:
        leg = [f"lint[{code}] {msg}"
               for sev, code, msg in lint_index(shadow / "facts" / "_INDEX.md")
               if sev == "error"]
        _dbg(f"adjudicate[{carrier}] lint_index leg: {len(leg)} violation(s)")
        return leg
    if carrier in (CARRIER_FACT, CARRIER_NOTE, CARRIER_REGISTER):
        errors, _warnings = lint_workspace(shadow)
        if carrier == CARRIER_REGISTER:
            # #820: register writes are adjudicated by the proven-gate leg
            # and the transition checks themselves. Workspace-wide fact lint
            # is the audit face — it never blocks a register write again
            # (豆包: F001/F002 连坐 F007/F010 的病理面)。
            added = []
        else:
            # #820: lint violations attribute to their own file (lint_facts
            # messages start with "<file>: "); only the target's own
            # violations block this write. One dirty legacy fact can no
            # longer deadlock every future write.
            target_name = rel.name
            added = [f"lint[{code}] {msg}" for _sev, code, msg in errors
                     if msg.split(":", 1)[0] == target_name]
        violations += added
        _dbg(f"adjudicate[{carrier}] lint_workspace leg: {len(added)} "
             f"violation(s) attributed to target")
    if carrier in (CARRIER_FACT, CARRIER_NOTE):
        from write_gate import audit_workspace
        target_rel = rel.as_posix()
        target_name = Path(target_rel).name
        n_gate = 0
        for v in audit_workspace(shadow):
            # Only violations attributable to THE FILE BEING WRITTEN block
            # this call — pre-existing violations elsewhere in the workspace
            # are the auditor's job, not this write's.
            if Path(str(v.get("file", ""))).name == target_name:
                n_gate += 1
                violations.append(
                    f"write_gate[{v.get('rule')}] {v.get('detail')}")
        _dbg(f"adjudicate[{carrier}] write_gate leg: {n_gate} violation(s) "
             f"attributable to {target_name}")
    if carrier == CARRIER_NOTE:
        try:
            from notes_writer import check_write
            pending_text = (shadow / rel).read_text(
                encoding="utf-8", errors="replace")
            msgs = list(check_write(shadow / "notes", pending_text, rel.name))
            violations += [f"supersedes[{i}] {msg}" for i, msg in enumerate(
                msgs, start=1)]
            _dbg(f"adjudicate[{carrier}] supersedes leg: {len(msgs)} "
                 f"violation(s)")
        except (ImportError, OSError, ValueError, KeyError) as exc:  # checker crash = fail closed
            violations.append(
                f"supersedes[?] adjudication crashed "
                f"({type(exc).__name__}: {exc}) [self-health: demoted, #801]")
    if carrier == CARRIER_BLOCKER:
        # #340 scope A: blocker v2 schema + env-attribution evidence gate.
        # The #538 README stub is not a blocker record (the same explicit
        # skip convergence_check._active_blockers applies). Fail-closed on
        # a crashed checker, mirroring the supersedes leg.
        if rel.name == "README.md":
            _dbg("adjudicate[blocker] README.md stub — skipped")
        else:
            try:
                from blocker_lint import lint_blocker_text
                pending_text = (shadow / rel).read_text(
                    encoding="utf-8", errors="replace")
                msgs = list(lint_blocker_text(pending_text))
                violations += [f"blocker[{i}] {msg}" for i, msg in
                               enumerate(msgs, start=1)]
                _dbg(f"adjudicate[{carrier}] blocker leg: {len(msgs)} "
                     f"violation(s)")
            except (ImportError, OSError, ValueError, KeyError) as exc:  # crash = fail closed
                violations.append(
                    f"blocker[?] adjudication crashed "
                    f"({type(exc).__name__}: {exc}) [self-health: demoted, #801]")
    if carrier == CARRIER_REGISTER:
        # #516: single-writer enforcement — the register post-image must be
        # a canonical safe_dump round-trip (ws_yaml.py's own rendering,
        # single-sourced). Hand-typed YAML — valid or not — is refused on
        # the tool face; the sanctioned mutator is ws_yaml.py alone.
        try:
            import yaml as _y516
            from ws_yaml import canonical_dump
            pending_text = (shadow / rel).read_text(
                encoding="utf-8", errors="replace")
            try:
                doc516 = _y516.safe_load(pending_text)
            except _y516.YAMLError:
                doc516 = None
            if not isinstance(doc516, dict) or \
                    pending_text.rstrip("\n") != \
                    canonical_dump(doc516).rstrip("\n"):
                violations.append(
                    "register-writer: post-image is not a canonical "
                    "safe_dump round-trip (single-writer #516). Mutate "
                    "claim-register.yaml ONLY via scripts/ws_yaml.py "
                    "(set/del/get dotted paths); hand-typed YAML — valid "
                    "or not — is refused on the tool face.")
                _dbg("adjudicate[register] register-writer leg: "
                     "non-canonical post-image")
        except (ImportError, OSError, ValueError, KeyError) as exc:  # checker crash = fail closed
            violations.append(
                f"register-writer: adjudication crashed "
                f"({type(exc).__name__}: {exc}) [self-health: demoted, #801]")
    if carrier == CARRIER_REGISTER:
        # #819: evidence-gated ->PROVEN. Evidence lives in runs/*.md of the
        # REAL workspace (not the shadow — this tool call does not write
        # evidence). Fail-closed: a crashed gate blocks the write.
        try:
            from register_proven_gate import check_register_transitions
            try:
                old_text = (ws / "claim-register.yaml").read_text(
                    encoding="utf-8")
            except OSError:
                old_text = None
            new_text = (shadow / "claim-register.yaml").read_text(
                encoding="utf-8")
            res = check_register_transitions(ws, new_text, old_text)
            violations += [f"proven-gate: {v}" for v in res["violations"]]
            for wv in res["waivers"]:
                # waiver usage is observable (#532 item 5): one ledger row per
                # exemption consumed, with the stated justify
                try:
                    import kunglao_log
                    kunglao_log.emit(ws, actor="hook",
                                     action="proven_waiver_used",
                                     claim=str(wv.get("claim_id", "")),
                                     detail=str(wv.get("justify", ""))[:2000])
                except (ImportError, OSError) as exc:  # logging must not break the gate
                    warn("adjudicate", f"{type(exc).__name__}: {exc}")
            _dbg(f"adjudicate[{carrier}] proven-gate leg: "
                 f"{len(res['violations'])} violation(s), "
                 f"{len(res['waivers'])} waiver(s)")
        except (ImportError, OSError, ValueError, KeyError) as exc:  # gate crash = fail closed
            violations.append(
                f"proven-gate: adjudication crashed "
                f"({type(exc).__name__}: {exc}) [self-health: demoted, #801]")
    # #341: runtime-state fact gate — a dynamic-source fact about a volatile
    # subject (key/token/session/nonce/cookie) must carry the four runtime
    # fields (temporal_scope/subject_slot/value_fingerprint/captured_at).
    # Appended AFTER the pre-existing legs (never reorders them); the leg is
    # stamp-class: lint[] waivers never cover it, a volatile-subject runtime
    # fact missing a field is REJECTED outright.
    if carrier == CARRIER_FACT:
        try:
            from runtime_facts import check_fact_postimage
            pending_text = (shadow / rel).read_text(
                encoding="utf-8", errors="replace")
            msgs = check_fact_postimage(pending_text)
            violations += [f"runtime-fact[{i}] {msg}"
                           for i, msg in enumerate(msgs, start=1)]
            _dbg(f"adjudicate[{carrier}] runtime-fact leg: {len(msgs)} "
                 f"violation(s)")
        except (ImportError, OSError, ValueError, KeyError) as exc:  # checker crash = fail closed
            violations.append(
                f"runtime-fact[?] adjudication crashed "
                f"({type(exc).__name__}: {exc}) [self-health: demoted, #801]")
    # #820: an active per-file waiver (runs/write-guard-waivers.yaml, written
    # by scripts/write_guard_unlock.py unlock) exempts the TARGET's own lint
    # violations for migration-mode rewrites. Only lint-leg violations are
    # waived; R1/R2 stamps, supersedes, and the proven gate are never waived.
    # Every consumption is observable (ledger row), mirroring proven_waiver_used.
    if carrier in (CARRIER_FACT, CARRIER_NOTE) and violations:
        try:
            import yaml as _yaml
            _wp = ws / "runs" / "write-guard-waivers.yaml"
            _wdata = {}
            if _wp.is_file():
                try:
                    _wdata = _yaml.safe_load(
                        _wp.read_text(encoding="utf-8")) or {}
                except _yaml.YAMLError as exc:
                    # waiver store unreadable → no waiver
                    warn("write_guard_waiver_read",
                         f"{type(exc).__name__}: {exc}")
                    _wdata = None
            waiver = _wdata.get(rel.name) if isinstance(_wdata, dict) \
                else None
        except (ImportError, OSError) as exc:  # waiver store unreadable → no waiver
            warn("write_guard_waiver_read", f"{type(exc).__name__}: {exc}")
            waiver = None
        if waiver:
            kept = [v for v in violations if not v.startswith("lint[")]
            used = len(violations) - len(kept)
            if used:
                violations = kept
                try:
                    import kunglao_log
                    kunglao_log.emit(ws, actor="hook",
                                     action="write_guard_waiver_used",
                                     artifact=rel.name,
                                     detail=(f"{used} lint violation(s) "
                                             f"waived: "
                                             f"{str(waiver.get('reason', ''))[:300]}"))
                except (ImportError, OSError) as exc:  # logging never breaks gate
                    warn("adjudicate_2", f"{type(exc).__name__}: {exc}")
    _dbg(f"adjudicate[{carrier}] total: {len(violations)} violation(s)")
    return violations


#: the harness-written learning surfaces (the anti-forgery face): a
#: worker writing these directly would either forge settlement inputs
#: or clobber a sealed harness doc, so on an ARMED learning channel the
#: write is refused — the sanctioned writers are the runner/writer CLIs
#: named in the block reason. Unarmed (no provisioning key) the face is
#: byte-identical to the legacy allow.
_SEALED_SURFACE_BLOCK = (
    "runs/oracle-status.json",
)
_SEALED_SURFACE_RE = re.compile(
    r"^runs/settlement-verdict-[A-Za-z0-9._-]+\.json$")


def sealed_surface_block(ws: Path, rel: Path) -> str | None:
    """The anti-forgery judgment for one Write/Edit target: None = allow
    (or not this face), str = the block reason naming the sanctioned
    writer. Only an ARMED learning channel refuses — the unarmed face
    must stay byte-identical (CI posture). The seal module being
    unimportable degrades to ALLOW with a loud sidecar warn (the
    self-health posture: a crashed gate must not stop the mission; the
    read-face seal still refuses the forged bytes downstream)."""
    rel_posix = rel.as_posix()
    if rel_posix not in _SEALED_SURFACE_BLOCK \
            and not _SEALED_SURFACE_RE.match(rel_posix):
        return None
    try:
        from rlvr.learning_seal import armed as _armed
    except (ImportError, OSError) as exc:  # self-health: demote loudly
        gate_policy.warn_sidecar(
            ws, "write_guard", "self_health",
            f"sealed-surface gate unimportable ({type(exc).__name__}: "
            f"{exc}) — write faces on {rel_posix} are not adjudicated",
            exit_code=0)
        return None
    if not _armed():
        return None
    return (
        f"{rel_posix} is a harness-written learning surface (anti-"
        "forgery): direct worker writes are refused on an armed "
        "channel. The sanctioned writers are the harness CLIs — "
        "settlement verdicts land via `python3 <skill_root>/scripts/"
        "kunglao.py seal verdict-write <workspace> <claim> < doc.json`, "
        "oracle status via the oracle runner face; anything else lands "
        "unsealed and is refused at the settlement read face.")


def _emit_block(ws: Path | None, payload: dict, artifact: str, detail: str) -> None:
    """Every enforcement action is observable (#532 item 5 / E-1/E-2).

    Never raises: kunglao_log.emit already degrades to a stderr warning, and
    an unavailable logger must not turn a legitimate BLOCK into a crash."""
    if ws is None:
        return
    try:
        import kunglao_log
        kunglao_log.emit(ws, actor="hook", action="write_blocked",
                         tool=str(payload.get("tool_name") or ""),
                         artifact=artifact, exit=RC_BLOCK, detail=detail[:2000])
    except (ImportError, OSError) as exc:  # logging must never break the gate
        warn("event_emit", f"cannot emit event: {exc}")


# ---------- #516: the Bash register face ----------
# The Edit|Write|MultiEdit matcher never saw cat-heredoc / python
# open(...,'w') / sed -i writes — combat wt1 landed the fourth register
# corruption with ZERO write_blocked events while the same guard was
# actively blocking facts writes in the same acts. Each pattern below is
# one observed worker freehand channel; read-only shapes (grep/cat/ls,
# python reads, ws_yaml get) match none of them and stay allowed.
_BASH_REGISTER_TOKEN = "claim-register.yaml"
_BASH_SANCTIONED = re.compile(r"\bpython3?\s+\S*ws_yaml\.py\b")
_BASH_REDIRECT = re.compile(r">{1,2}\s*\S*claim-register\.yaml")
_BASH_INPLACE = re.compile(r"\b(?:sed|perl|awk)\b[^|;&]*\s-i\b")
_BASH_TEE = re.compile(r"\btee\b[^|;&]*\s\S*claim-register\.yaml")
_BASH_COPY_DEST = re.compile(
    r"\b(?:cp|mv|install|rsync)\b[^|;&]*\s\S*claim-register\.yaml\s*$")
_BASH_DESTRUCTIVE = re.compile(r"\brm\b[^|;&]*\s\S*claim-register\.yaml")
_BASH_TRUNCATE = re.compile(r"\btruncate\b")
_BASH_PYTHON = re.compile(r"\bpython3?\b")
_BASH_PY_WRITE = re.compile(
    r"open\([^)]*['\"][wa+]|write_text\(|safe_dump\(|\.write\(")


def bash_register_block(payload: dict, ws: Path | None) -> str | None:
    """#516 judgment for one Bash tool call. None = allow; str = the block
    reason. The fast path (command never mentions the register) exits
    before workspace resolution — this hook rides EVERY Bash call."""
    cmd = (payload.get("tool_input") or {}).get("command")
    if not isinstance(cmd, str) or _BASH_REGISTER_TOKEN not in cmd:
        return None
    if _BASH_SANCTIONED.search(cmd):
        return None  # the sanctioned mutator itself
    write_intent = bool(
        _BASH_REDIRECT.search(cmd)
        or _BASH_INPLACE.search(cmd)
        or _BASH_TEE.search(cmd)
        or _BASH_COPY_DEST.search(cmd)
        or _BASH_DESTRUCTIVE.search(cmd)
        or _BASH_TRUNCATE.search(cmd)
        or (_BASH_PYTHON.search(cmd) and _BASH_PY_WRITE.search(cmd)))
    if not write_intent:
        return None
    if ws is None:
        # fail-closed: a register-shaped write we cannot place in a
        # workspace is not adjudicable — same posture as the unresolvable
        # carrier write on the file face.
        return ("claim-register write in an unresolvable workspace "
                "(no claim-register.yaml + facts/ ancestor)")
    return (
        "claim-register.yaml is single-writer (#516): direct Bash writes "
        "are refused. Mutate it via `python3 scripts/ws_yaml.py "
        "set|del <ws>/claim-register.yaml <dotted.path> <value>` "
        "(canonical safe_dump); reads (grep/cat/ws_yaml get) stay "
        "allowed. If this was a read-only python one-liner, use "
        "ws_yaml get instead.")


def main() -> int:
    payload = _read_payload()
    if str(payload.get("tool_name") or "") == "Bash":
        # #516: write_guard's second PreToolUse row — the Bash face.
        ws_bash = resolve_workspace(payload)
        reason = bash_register_block(payload, ws_bash)
        if reason:
            detail = f"write_guard: BLOCK — {reason}"
            print(detail, file=sys.stderr)
            _emit_block(ws_bash, payload,
                        "claim-register.yaml (Bash face)", detail)
            _dbg("exit BLOCK rc=2 — bash register face (#516)")
            return RC_BLOCK
        _dbg("exit ALLOW rc=0 — bash face, no register write intent")
        return RC_ALLOW
    ti = payload.get("tool_input") or {}
    raw_target = ti.get("file_path")
    if not raw_target:
        _dbg("exit ALLOW rc=0 — no tool_input.file_path "
             "(not a file-writing tool call, or unparseable payload)")
        return RC_ALLOW  # not a file-writing tool call
    target = Path(raw_target)
    _dbg(f"payload tool={payload.get('tool_name')!r} target={target.as_posix()}")
    ws = resolve_workspace(payload)
    _dbg(f"resolve_workspace -> {ws}")
    if ws is None:
        # Unresolvable workspace: only fail closed when the path SHAPE says
        # contract carrier (looks_like_carrier) — otherwise this hook would
        # block every edit in every non-kunglao repo the user opens.
        llc = looks_like_carrier(target)
        _dbg(f"looks_like_carrier -> {llc}")
        if llc:
            reason = ("write_guard: BLOCK — contract-carrier write in an "
                      "unresolvable workspace (no claim-register.yaml + facts/ "
                      "ancestor). #532 posture is fail-closed: a write we cannot "
                      "adjudicate is a write we do not allow.")
            print(reason, file=sys.stderr)
            _emit_block(None, payload, target.as_posix(), reason)
            _dbg("exit BLOCK rc=2 — unresolvable workspace, carrier shape")
            return RC_BLOCK
        return RC_ALLOW
    carrier = carrier_of(ws, target)
    _dbg(f"carrier_of -> {carrier}")
    # #57 gate 4: status-first — the worker's first worker-surface write must
    # be the status sync. Runs BEFORE the carrier early-return: the status
    # write itself is not a carrier, and the gate must see it (and any
    # facts/notes write that tries to precede it).
    try:
        rel_sf = Path(target).resolve().relative_to(Path(ws).resolve())
    except (ValueError, OSError):
        rel_sf = None
    if rel_sf is not None:
        sf_block = status_first_block(ws, payload, rel_sf)
        if sf_block:
            detail = f"write_guard: BLOCK — status-first gate: {sf_block}"
            print(detail, file=sys.stderr)
            _emit_block(ws, payload, rel_sf.as_posix(), detail)
            _dbg("exit BLOCK rc=2 — status-first gate (#57 gate 4)")
            return RC_BLOCK
        seal_block = sealed_surface_block(ws, rel_sf)
        if seal_block:
            detail = f"write_guard: BLOCK — anti-forgery gate: {seal_block}"
            print(detail, file=sys.stderr)
            _emit_block(ws, payload, rel_sf.as_posix(), detail)
            _dbg("exit BLOCK rc=2 — sealed learning surface "
                 "(anti-forgery face)")
            return RC_BLOCK
    if carrier is None:
        _dbg("exit ALLOW rc=0 — target is not one of the four carriers")
        return RC_ALLOW
    text, reason = post_image(payload, target)
    _img = "unadjudicable" if text is None else f"{len(text)} chars"
    _dbg(f"post_image -> {_img}" + (f" ({reason})" if text is None else ""))
    if text is None:
        detail = (f"write_guard: BLOCK — cannot reconstruct the post-image "
                  f"({reason}); fail-closed on the {carrier} carrier.")
        print(detail, file=sys.stderr)
        _emit_block(ws, payload, target.as_posix(), detail)
        _dbg("exit BLOCK rc=2 — post-image unadjudicable")
        return RC_BLOCK
    rel = Path(target).resolve().relative_to(Path(ws).resolve())
    with tempfile.TemporaryDirectory(prefix="kunglao-writeguard-") as tmp:
        try:
            shadow = build_shadow(ws, target, text, Path(tmp))
            violations = adjudicate(ws, shadow, carrier, rel)
        except Exception as exc:  # noqa: BLE001 — #801: self-health demotes
            # THE 51job FATAL shape, pinned dead: the harness's own gate
            # crashing (ModuleNotFoundError family) used to BLOCK the write
            # — self-health stopping the mission. Demoted: WARN + telemetry
            # sidecar (self_health class) + the write proceeds.
            detail = (f"write_guard: WARN — adjudication crashed "
                      f"({type(exc).__name__}: {exc}) [self-health: "
                      f"demoted, #801 — proceeding WITHOUT the verdict]")
            print(detail, file=sys.stderr)
            gate_policy.warn_sidecar(ws, "write_guard", "self_health",
                                     detail, exit_code=0)
            _dbg(f"exit ALLOW rc=0 — adjudication crashed (demoted): "
                 f"({type(exc).__name__}: {exc})")
            return RC_ALLOW
    # #801 Face 2 layering: crash-arm entries ("adjudication crashed",
    # self-health class) demote to WARN + sidecar and never block; only
    # real content/format violations (corruption class) keep their teeth.
    _health = [v for v in violations if "adjudication crashed" in v]
    _hard = [v for v in violations if "adjudication crashed" not in v]
    if _health and not _hard:
        detail = ("write_guard: WARN — self-health leg(s) crashed, "
                  "demoted (no block, #801):\n  - " + "\n  - ".join(_health))
        print(detail, file=sys.stderr)
        gate_policy.warn_sidecar(ws, "write_guard", "self_health",
                                 detail, exit_code=0)
        _dbg("exit ALLOW rc=0 — self-health legs only (demoted)")
        return RC_ALLOW
    violations = _hard
    if violations:
        # #820: surface the repair surface — this write is blocked only by
        # its own violations; other files' violations are audit info (the
        # repair/unlock targets), never blockers here.
        try:
            from collections import Counter
            from lint_facts import lint_workspace as _lw
            real_errors, _w2 = _lw(ws)
            cnt = Counter(m.split(":", 1)[0] for _s, _c, m in real_errors
                          if ":" in m)
            other = [f"{k}x{n}" for k, n in sorted(cnt.items()) if k != rel.name]
        except (ImportError, OSError, ValueError) as exc:  # audit info must never crash the gate
            warn("write_guard_audit_surface", f"{type(exc).__name__}: {exc}")
            other = []
        audit = ("workspace audit (#820): blocked only by own violations; "
                 "other-file violations do not block unrelated writes"
                 + (" - repair surface: " + ", ".join(other) if other else ""))
        joined = "\n  - ".join(violations)
        detail = (f"write_guard: BLOCK — {len(violations)} write-side violation(s) "
                  f"on {rel.as_posix()}:\n  - {joined}\n{audit}")
        print(detail, file=sys.stderr)
        _emit_block(ws, payload, rel.as_posix(), detail)
        _dbg(f"workspace audit: {other}")
        _dbg(f"exit BLOCK rc=2 — {len(violations)} violation(s)")
        return RC_BLOCK
    if carrier == CARRIER_FACT:
        # The harness stamps the creating dispatch id at fact-write time
        # (never worker-typed). WRITE-ONCE: the value already on the fact
        # wins, so a later edit can never re-stamp the producer; a
        # caller-supplied value in the write is dropped, and an
        # unresolvable dispatch leaves the field absent (the named
        # creator-stamp-missing degradation at settle).
        try:
            current_text = (target.read_text(encoding="utf-8")
                            if target.is_file() else None)
            existing = _fm_field(current_text or "", CREATED_BY_FIELD)
            creating = resolve_creator_dispatch(ws, text)
            stamped = stamp_created_by_dispatch(text, creating, existing)
            if stamped != text:
                print(json.dumps({"hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "updatedInput": _updated_input(
                        payload, target, current_text, stamped)}},
                    ensure_ascii=False))
                _dbg("created_by_dispatch stamp emitted")
        except (OSError, ValueError) as exc:  # stamping never blocks
            warn("write_guard.stamp",
                 f"{type(exc).__name__}: {exc} — fact stays unstamped")
    if carrier == CARRIER_REGISTER:
        # #880: the write passed every gate and WILL land — claim transitions
        # in the post-image settle here (claim_settled rows + negative-sample
        # lesson burns). Fail-open: observability never moves the ALLOW.
        try:
            from register_proven_gate import emit_settlements
            try:
                old_text = (ws / "claim-register.yaml").read_text(
                    encoding="utf-8")
            except OSError:
                old_text = None
            n = emit_settlements(ws, text, old_text)
            if n:
                _dbg(f"settlement leg: {n} claim_settled row(s)")
        except (ImportError, OSError, ValueError, KeyError) as exc:  # never moves the ALLOW
            warn("write_guard_settlements", f"{type(exc).__name__}: {exc}")
            _dbg(f"settlement leg crashed (fail-open): {type(exc).__name__}")
        # the per-tick audit join: every claims-register write that WILL
        # land leaves ONE register_mutated row (the summary row references
        # register writes without re-reading the carrier). Fail-open like
        # the settlement leg above: observability never moves the ALLOW.
        try:
            import kunglao_log
            kunglao_log.emit(ws, "hook:write_guard",
                             action="register_mutated",
                             artifact="claim-register.yaml")
        except (ImportError, OSError) as exc:  # never moves the ALLOW
            warn("register_mutated", f"{type(exc).__name__}: {exc}")
    _dbg("exit ALLOW rc=0 — adjudication clean")
    return RC_ALLOW


if __name__ == "__main__":
    sys.exit(main())
