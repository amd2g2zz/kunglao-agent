# -*- coding: utf-8 -*-
"""rollup.py - terminal-transition write loop (#524).

When a claim moves to a terminal state (PROVEN / VERIFIED / NEGATIVE /
REFUTED / DEFERRED / STALE / SUPERSEDED / DEAD - see status_defs.TERMINAL),
three write-side effects must fire in order so the closed-loop signals
land on durable storage and the workspace git checkpoint catches the transition:

  1. outcome_capture.capture(workspace)
        runs/*.md (verify-note / verify-redteam) -> OUTCOME rows on the
        .convergence_ledger.jsonl (#35). MUST run first so a verify-redteam
        run sitting in the workspace gets captured BEFORE aggregate_lessons
        reads the ledger for the NEGATIVE red-team CONFIRMED gate.
  1.7 _seed_failure_analysis(workspace, claim_id, terminal_status)  (issue 647 item 6)
        analyses/failure-<claim>.yaml machine-known-fields skeleton when
        absent, so aggregate_lessons' /reflect routing has live input;
        the existing authored file is NEVER overwritten. Fail-open.
  2. failure_analysis_gate.aggregate_lessons(workspace, library, queue)
        analyses/failure-*.yaml with a closed-loop outcome -> global lessons
        library; everything else -> /reflect queue (#41).
  3. _checkpoint_commit(workspace, claim_id, terminal_status)
        shared #534 hook for workspace git checkpoint. Imported lazily so
        #524 ships even if #534 isn't merged yet (returns a no-op stub).
  4. mission_ledger.update(workspace)  (#8)
        settlement: the closed ledger's PROVEN claims' answers_question map
        to PQ answered/coverage 1.0. Idempotent; only _TERMINAL_STAMPED
        statuses stamp (non-PROVEN terminals are no-ops). Fail-open: an
        error is recorded as mission_settlement on the result/ledger row,
        it never breaks the terminal transition. Workspaces without
        runs/mission_ledger.yaml skip (pre-#823 installs).

The rollup is IDEMPOTENT on the (claim_id, terminal_status) pair:
  - First call: appends an operator_action row (action=rollup) to the ledger.
  - Subsequent calls with same (cid, status): fired=False, reason=already-rolled-up.

Callers (convergence_check, priority, retraction writers) invoke
run_rollup() right after promoting a claim to a terminal status. This is
the SINGLE write-side trigger so lessons/outcome/checkpoint cannot drift
out of sync with the claim register.

Usage:
  python rollup.py <workspace> <claim-id> --status PROVEN

Exit codes:
  0 = OK (fired or already-rolled-up)
  2 = rejected (not-terminal, unknown claim, missing register)
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
import argparse
import json
import sys
from importlib import import_module
from pathlib import Path

# scripts/ is on sys.path via conftest in pytest runs; for CLI invocations
# we add it explicitly so `python rollup.py <ws> ...` works.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

from status_defs import LedgerLineType, TERMINAL  # noqa: E402
import outcome_capture as _oc  # noqa: E402
import failure_analysis_gate as _fag  # noqa: E402
import kunglao_log  # noqa: E402

LEDGER_NAME = ".convergence_ledger.jsonl"


from harness_common import utc_now_z as utc_now_iso  # #863 Family F: single source (was a local def)


def _load_register(workspace: Path) -> tuple[list, dict, Path]:
    p = workspace / "claim-register.yaml"
    if not p.exists():
        return [], {}, p
    reg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return reg.get("claims") or [], reg, p


def _append_ledger(workspace: Path, entry: dict) -> None:
    """#584: stdlib WatchedFileHandler (rotation-safe reopen — external
    rotation of the ledger no longer kills the writer). Line format is a
    CONTRACT (external_kicker._ledger_last_snapshot reads it): json.dumps
    ensure_ascii=False + newline, byte-identical to the hand-rolled writer."""
    import logging
    from logging.handlers import WatchedFileHandler
    p = workspace / LEDGER_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    handler = WatchedFileHandler(p, mode="a", encoding="utf-8", delay=True)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger = logging.getLogger(f"kunglao.ledger.{workspace.name}")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    try:
        logger.info(json.dumps(entry, ensure_ascii=False))
    finally:
        logger.removeHandler(handler)
        handler.close()


def _rolled_up(workspace: Path, claim_id: str, terminal_status: str) -> bool:
    """Idempotency guard: has this (claim, status) pair already been rolled up?"""
    p = workspace / LEDGER_NAME
    if not p.exists():
        return False
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (row.get("type") == LedgerLineType.OPERATOR_ACTION
                and row.get("action") == "rollup"
                and row.get("claim_id") == claim_id
                and row.get("terminal_status") == terminal_status):
            return True
    return False


NOTES_DUE_FILE = "runs/notes-due.yaml"
def _note_exists_for(notes_dir: "Path", cid: str) -> bool:
    """#622-followup (owner note-norms 2026-10-10): a note's FILE NAME is a
    descriptive phrase; the claim link lives in frontmatter (claim_id).
    Existence = any note whose frontmatter claim_id == cid (the legacy
    <cid>.md name stays accepted)."""
    if (notes_dir / f"{cid}.md").exists():
        return True
    try:
        for p in notes_dir.glob("*.md"):
            if p.name.lower() == "readme.md":
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
                if not txt.startswith("---"):
                    continue
                fm = yaml.safe_load(txt.split("---", 2)[1]) or {}
                if isinstance(fm, dict) and str(fm.get("claim_id") or "").strip() == cid:
                    return True
            except (OSError, ValueError, KeyError, TypeError,
                    AttributeError, RecursionError, yaml.YAMLError) as exc:
                warn("rollup_notes_scan",
                     f"{p.name}: {type(exc).__name__}: {exc}")
                continue
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        warn("rollup_notes_scan", f"{type(exc).__name__}: {exc}")
    return False


def _queue_notes_due(workspace: Path, claim_id: str, terminal_status: str) -> bool:
    """#628: append the durable-note obligation to runs/notes-due.yaml when
    the terminal claim has no notes/<id>.md. Idempotent (no duplicate entry
    per claim). Returns True when queued. The note itself is NEVER written
    here — judge-then-revise first, the queue is only the reminder.

    local-fix (owner ruling 2026-10-10): scaffold seeds are init decisions
    BY DESIGN — the matrix4b family, the same exemption the orphan check
    carries. A note is durable *analysis content* (a valuable conclusion or
    artifact); an init scaffold process is not that, so scaffold claims are
    never queued, and a stale entry an earlier sweep queued for one is
    swept on sight."""
    is_scaffold = False
    try:
        _reg = yaml.safe_load(
            (workspace / "claim-register.yaml").read_text(
                encoding="utf-8")) or {}
        for _c in (_reg.get("claims") or []):
            if _c.get("id") == claim_id and str(
                    _c.get("claim_class") or "").lower() == "scaffold":
                is_scaffold = True
                break
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rollup_notes_due", f"{type(exc).__name__}: {exc}")
        is_scaffold = False
    notes_dir = workspace / "notes"
    due_path = workspace / NOTES_DUE_FILE
    try:
        data = yaml.safe_load(due_path.read_text(encoding="utf-8")) if due_path.exists() else None
        entries = (data or {}).get("due") or []
        if is_scaffold:
            fresh = [e for e in entries
                     if not (isinstance(e, dict)
                             and e.get("claim_id") == claim_id)]
            if len(fresh) != len(entries):
                due_path.write_text(
                    yaml.safe_dump({"due": fresh}, allow_unicode=True),
                    encoding="utf-8")
            return False
        if _note_exists_for(notes_dir, claim_id):
            return False
        if any(e.get("claim_id") == claim_id for e in entries):
            return False
        entries.append({"claim_id": claim_id, "terminal": terminal_status,
                        "queued_ts": utc_now_iso()})
        due_path.parent.mkdir(parents=True, exist_ok=True)
        due_path.write_text(yaml.safe_dump({"due": entries}, allow_unicode=True),
                            encoding="utf-8")
        return True
    except OSError as exc:
        warn("notes_due_queue_write",
             f"{type(exc).__name__}: {exc}")
        return False  # fail-open: the rollup's other steps must not block


def _capture_confirmed_with_diff(workspace: Path, claim_id: str) -> int:
    """Scan runs/verify-redteam-*.md naming the claim for CONFIRMED
    verdicts carrying DIFF items; each verdict lands EXACTLY ONE
    ``confirmed_with_diff`` signal row with the DIFF count — idempotent
    across rollups via append_once's signal_id (the record_event idiom:
    identity = source file + claim + diff count, so a later rollup for
    another claim re-globbing the same file dedupes; an evolving verdict
    with a changed count lands again, outcome_capture's posture).

    The DIFF marker is LINE-ANCHORED (an optional markdown heading/bullet
    prefix, then DIFF at item start — "## DIFF-1", "DIFF: ...", "- DIFF"):
    the red-team contract reports divergences as DIFF items, and prose
    mentions ("no DIFF found") are not divergences. A CONFIRMED verdict
    with zero DIFF items is a clean pass — no row (the kind is
    confirmed_WITH_DIFF). Fail-open: any read/parse failure is zero rows,
    never a broken rollup."""
    try:
        import hashlib
        import re
        import signals_stream
        runs = workspace / "runs"
        if not runs.is_dir():
            return 0
        verdict_re = re.compile(
            r"RED-TEAM VERDICT\s*[:\-]?\s*CONFIRMED", re.IGNORECASE)
        diff_re = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|[-*][ \t]+|\d+[.)][ \t]+)?"
                             r"DIFF\b", re.MULTILINE)
        claim_re = re.compile(r"(?:claim\s*[:=]?\s*|target\s*[:=]?\s*)(C-\d+)",
                              re.IGNORECASE)
        landed = 0
        for p in sorted(runs.glob("verify-redteam-*.md")):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if not verdict_re.search(text):
                continue
            row_claim = claim_id
            m = claim_re.search(text)
            if m:
                row_claim = m.group(1)
            diffs = len(diff_re.findall(text))
            if diffs < 1:
                continue  # CONFIRMED without DIFF items = clean pass
            signal_id = hashlib.sha256("|".join(
                ["confirmed_with_diff", p.name, row_claim,
                 str(diffs)]).encode("utf-8")).hexdigest()
            signals_stream.append_once(workspace, "confirmed_with_diff",
                                       signal_id, claim=row_claim,
                                       diffs=diffs, source=p.name)
            landed += 1
        return landed
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("confirmed_with_diff", f"{type(exc).__name__}: {exc}")
        return 0


def _checkpoint_commit(workspace: Path, claim_id: str, terminal_status: str) -> str:
    """Shared #534 workspace-git checkpoint hook.

    Imported lazily so #524 ships independently of #534. When #534 lands,
    `workspace_git.checkpoint_commit(workspace, event, payload)` is invoked;
    until then we return a no-op stub. Tests patch this attribute directly.
    """
    try:
        mod = import_module("workspace_git")
        return mod.checkpoint_commit(
            workspace, event="claim_terminal",
            payload={"claim_id": claim_id, "status": terminal_status},
        )
    except (ImportError, AttributeError):
        return "no-op"


# ---------------------------------------------------------------------------
# Issue 647 item 6: failure-analysis skeleton producer (claim-terminal host)
#
# The self-distill input face (`failure_analysis_gate.aggregate_lessons`)
# reads analyses/failure-<claim>.yaml — but NOTHING wrote them live, so the
# lessons library stayed at 0 and the self_distill kinds never emitted. This
# producer seeds a MACHINE-KNOWN-ONLY skeleton at claim terminal: claim +
# outcome (the terminal status), what_happened (the claim's OUTCOME ledger
# rows when readable), method_assumption (the claim's declared dispatch
# method_family when readable), and EMPTY trigger_precision / next_method.
# The empty pair is deliberate: the nursery gate (issue 525) routes the entry to
# the /reflect queue under reason=missing-precision — the observable
# activation — where the precision fields are AUTHORED, never invented here.
#
# Idempotent and non-destructive: an existing analyses/failure-<claim>.yaml
# is authored material (the record face, issue 495, owns its content) and is NEVER
# rewritten. Fail-open: any error is one warn, never a broken rollup.
# ---------------------------------------------------------------------------

FAILURE_SKELETON_COMMENT = (
    "# machine-seeded skeleton (#647 item 6) — machine-known fields only.\n"
    "# trigger_precision / next_method are OWED by the /reflect pass (#525);\n"
    "# until authored, aggregate_lessons routes this entry to the reflect\n"
    "# queue (reason=missing-precision) instead of the lessons library.\n")


def _outcome_rows_summary(workspace: Path, claim_id: str) -> str:
    """Compact 'checker: result' summary of the claim's OUTCOME rows.

    The machine-known what_happened face; '' when no row is readable."""
    try:
        rows = [r for r in _oc.read_outcome_rows(workspace)
                if str(r.get("claim_id") or "") == claim_id]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("failure_skeleton_outcomes", f"{type(exc).__name__}: {exc}")
        return ""
    return "; ".join(
        f"{r.get('checker')}: {r.get('result')}"
        for r in rows if r.get("checker") or r.get("result"))


def _q_cell_obs_rows(workspace: Path) -> list[dict]:
    """#721 q-cell observation rows: the consolidated runs/experience.jsonl
    (stamp-filtered) — the ONE home. #804 de-compat + issue-1004 R3: the
    pre-consolidation file is gone from every live face (the R4 CLI
    migrates + deletes it); a missing rlvr core is an ImportError LOUD,
    never a silent stale read."""
    from rlvr import q_cells  # noqa: PLC0415
    return q_cells.JSONLQStore(workspace).observations()


def _dispatch_method_family(workspace: Path, claim_id: str) -> str:
    """The claim's latest declared dispatch method_family.

    Source: the dispatch observation rows (source=dispatch) — q_cells
    writes one per approval ALLOW tail; #721: read through the q-cells
    face (consolidated experience file + legacy archive); '' when none
    is readable. Tolerant read, latest row wins."""
    family = ""
    for row in _q_cell_obs_rows(workspace):
        if not isinstance(row, dict) or row.get("source") != "dispatch":
            continue
        if str(row.get("claim") or "") != claim_id:
            continue
        fam = str(row.get("method_family") or "").strip()
        if fam:
            family = fam
    return family


def _seed_failure_analysis(workspace: Path, claim_id: str,
                           terminal_status: str) -> bool:
    """Seed the skeleton per the block comment above; returns True when it
    landed (caller may report it), False on skip OR any error (fail-open)."""
    try:
        status = (terminal_status or "").upper()
        # Only outcome-bearing statuses seed. The other terminal words
        # (DEFERRED/STALE/SUPERSEDED/DEAD/RETRACTED) are invisible to
        # aggregate_lessons — a file no consumer can classify is noise, and
        # other scanners (plan_drift, ask_for_direction) read this face too.
        if status not in _fag.OUTCOME_VALUES:
            return False
        path = workspace / "analyses" / f"failure-{claim_id}.yaml"
        if path.exists():
            return False  # authored material — NEVER overwritten
        what_happened = _outcome_rows_summary(workspace, claim_id)
        family = _dispatch_method_family(workspace, claim_id)
        entry = {
            "claim": claim_id,
            "outcome": status,
            "what_happened": what_happened,
            "method_assumption": (
                f"dispatched method_family={family} "
                f"(declared at dispatch; assumption not authored)"
                if family else ""),
            "trigger_precision": {},
            "next_method": "",
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            FAILURE_SKELETON_COMMENT
            + yaml.safe_dump(entry, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
        return True
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError, yaml.YAMLError) as exc:
        warn("failure_skeleton_seed", f"{type(exc).__name__}: {exc}")
        return False


def run_rollup(workspace: Path, claim_id: str, terminal_status: str,
               lessons_library: Path | None = None,
               reflect_queue: Path | None = None) -> dict:
    """Fire the terminal-transition write loop.

    Accepted closing statuses: status_defs.TERMINAL plus RETRACTED (#762 K1a
    — a withdrawal is a closure that owes a durable note; the extra value
    comes from the #331 domain owner, never a local copy).

    Returns a per-step status dict:
      - fired=False, reason='not-terminal'    status not in the closing set
      - fired=False, reason='no-register'     register missing
      - fired=False, reason='unknown-claim'   claim id not in register
      - fired=False, reason='already-rolled-up'  idempotent no-op
      - fired=True, with per-phase counters  all phases ran
    """
    status_upper = (terminal_status or "").upper()
    if status_upper not in _terminal_set():
        return {"fired": False, "reason": "not-terminal",
                "terminal_status": status_upper}

    claims, _reg, reg_path = _load_register(workspace)
    if not reg_path.exists():
        return {"fired": False, "reason": "no-register"}
    claim = next((c for c in claims if c.get("id") == claim_id), None)
    if claim is None:
        return {"fired": False, "reason": "unknown-claim",
                "claim_id": claim_id}

    if _rolled_up(workspace, claim_id, status_upper):
        return {"fired": False, "reason": "already-rolled-up",
                "claim_id": claim_id, "terminal_status": status_upper}

    # Step 1: capture any runs/*.md -> OUTCOME rows (MUST run before aggregate
    # so a verify-redteam row gets read by the NEGATIVE red-team-CONFIRMED gate).
    captured = _oc.capture(workspace)

    # Step 1.5: the red-team CONFIRMED-WITH-DIFF face lands as a
    # structured signal row (runs/signals.jsonl) — the C-603 class routed
    # verdict divergences as text annotations only. Each verdict file
    # contributes EXACTLY ONE row across all rollups (signal_id dedup, the
    # record_event idiom); the DIFF count rides the row as the
    # negative-reward penalty input (the v0.2 controller applies the
    # penalty; the DATA lands now). Fail-open.
    _capture_confirmed_with_diff(workspace, claim_id)

    # Step 1.7 (issue 647 item 6): seed the failure-analysis skeleton for absent
    # authored analyses — BEFORE aggregate_lessons so the SAME rollup pass
    # routes it to /reflect (reason=missing-precision). Never overwrites an
    # authored file; fail-open (see _seed_failure_analysis).
    seeded_failure_analysis = _seed_failure_analysis(
        workspace, claim_id, status_upper)

    # unified-reward face: snapshot the lessons library BEFORE
    # aggregation so the self_distill emission adapter can diff-exactly the
    # lesson files this rollup wrote (adapter seam; aggregate_lessons itself
    # is untouched). Fail-open: a snapshot failure disables only the diff
    # face (task rows still emit), never the rollup.
    _u366_lib = lessons_library if lessons_library is not None else None
    try:
        from rlvr import reward as _rs366
        _u366_before = _rs366.snapshot_lessons(_u366_lib, workspace)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("unified_reward_snapshot", f"{type(exc).__name__}: {exc}")
        _u366_before = None

    # Step 2: aggregate analyses -> lessons library / reflect queue.
    agg_res = _fag.aggregate_lessons(
        workspace,
        library=lessons_library,
        reflect_queue=reflect_queue,
    )

    # Step 2.5 (#628): queue the durable-note obligation — terminal claim
    # without a notes/<id>.md entry goes to runs/notes-due.yaml. Nothing
    # auto-WRITES the note (judge-then-revise doctrine, 2026-08-20 ruling):
    # the queue only makes the obligation impossible to forget; the Stop-face
    # completion gate refuses closure while entries remain.
    _queue_notes_due(workspace, claim_id, status_upper)

    # Step 3: workspace git checkpoint commit (shared mount with #534).
    ck = _checkpoint_commit(workspace, claim_id, status_upper)

    # Step 4 (#8): mission-ledger settlement. The design intent already
    # existed in prose (backtrack_loop.fake_success_flags names
    # mission_ledger.update as "the settlement point") but the call was
    # never wired, so V_m/coverage stayed at init state forever. update()
    # is idempotent and only stamps _TERMINAL_STAMPED claims, so firing it
    # for every terminal status is safe. Fail-open: settlement errors are
    # recorded, never propagated — the terminal transition must not break.
    mission_settlement = "skipped:no-ledger"
    if (workspace / "runs" / "mission_ledger.yaml").exists():
        try:
            import mission_ledger as _ml
            _ml.update(workspace)
            mission_settlement = "ok"
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError, RecursionError, yaml.YAMLError) as exc:
            mission_settlement = f"error: {exc!r}"
            warn("mission_settlement", f"{type(exc).__name__}: {exc}")

    # Step 4.5/4.6 (unified reward): emission adapters land unified rows
    # (task + self_distill), then the ONE deterministic settlement engine
    # settles the pending rows. Additive face on the rollup tick — never a
    # replacement for steps 1-4; fully caged (the terminal transition must
    # not break).
    unified_reward: dict = {"settlement": "skipped:no-adapter"}
    try:
        from rlvr import reward as _rs366
        unified_reward = _rs366.rollup_face(
            workspace, claim_id, status_upper,
            lessons_before=_u366_before, library=_u366_lib)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        unified_reward = {"settlement": f"error: {exc!r}"}
        warn("unified_reward", f"{type(exc).__name__}: {exc}")

    # Step 4.7 (issue 391): settlement-event retry gap-notes — advisory
    # reflection for same-unit retries, derived ONLY from the settled
    # ledger rows (FAIL settlements reflect; PASS emits nothing). Caged:
    # reflection never breaks the terminal transition.
    gap_notes_res: dict = {"emitted": 0, "reason": "skipped:not-run"}
    try:
        import gap_notes as _gn391
        gap_notes_res = _gn391.emit_gap_notes(workspace)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError, yaml.YAMLError) as exc:
        gap_notes_res = {"emitted": 0, "reason": f"error: {exc!r}"}
        warn("gap_notes_391", f"{type(exc).__name__}: {exc}")

    _append_ledger(workspace, {
        "type": LedgerLineType.OPERATOR_ACTION,
        "action": "rollup",
        "actor": "orchestrator",
        "claim_id": claim_id,
        "terminal_status": status_upper,
        "captured_outcomes": captured,
        "lessons_written": agg_res.get("lessons_written", 0),
        "lessons_skipped": agg_res.get("lessons_skipped", 0),
        "queue_added": agg_res.get("queue_added", 0),
        "failure_analysis_seeded": seeded_failure_analysis,
        "checkpoint_commit": ck,
        "mission_settlement": mission_settlement,
        "unified_settled": (
            unified_reward.get("settled", 0)
            if isinstance(unified_reward, dict) else 0),
        "gap_notes_emitted": (
            gap_notes_res.get("emitted", 0)
            if isinstance(gap_notes_res, dict) else 0),
        "ts": utc_now_iso(),
    })

    return {
        "fired": True,
        "claim_id": claim_id,
        "terminal_status": status_upper,
        "captured_outcomes": captured,
        "lessons_aggregate": agg_res.get("lessons_written", 0),
        "lessons_skipped": agg_res.get("lessons_skipped", 0),
        "queue_added": agg_res.get("queue_added", 0),
        "failure_analysis_seeded": seeded_failure_analysis,
        "checkpoint_commit_called": True,
        "mission_settlement": mission_settlement,
        "unified_reward": unified_reward,
        "gap_notes": gap_notes_res,
    }


# ---------------------------------------------------------------------------
# #762 K1a: mechanical terminal-claim sweep — the tick's rollup trigger
#
# Until #762 the rollup fired only when prose asked for it (SKILL.md L58
# "claim terminal triggers rollup"); zero call sites enforced it and field
# workspaces accumulated ZERO notes-due entries. The heartbeat tick now runs
# `--sweep-terminal` every pass: reconciliation semantics (stateless scan of
# the register + ledger idempotency) instead of a transition-state file, so
# missed historical closures get repaired on the first post-upgrade tick too.
# ---------------------------------------------------------------------------

def _terminal_set() -> set[str]:
    """TERMINAL ∪ {RETRACTED}: the sweep's closing set.

    status_defs.TERMINAL stays canonical (#34); RETRACTED joins through its
    domain owner (#331 retract_claim) so no local copy can drift."""
    ts = set(TERMINAL)
    try:
        import retract_claim as _rc
        ts.add(_rc.RETRACTED)
    except ImportError as exc:
        warn("_terminal_set", f"{type(exc).__name__}: {exc}")
    return ts


def pending_terminal_claims(workspace: Path) -> list[tuple[str, str]]:
    """Terminal claims that still lack their ledger rollup row.

    Returns [(claim_id, STATUS_UPPER), ...] in register order. Rescan-every-
    tick is cheap (one ledger scan per pending claim) and idempotent by
    construction — run_rollup returns already-rolled-up no-ops for anything
    promoted between scans."""
    claims, _reg, reg_path = _load_register(Path(workspace))
    if not reg_path.exists():
        return []
    term = _terminal_set()
    ws = Path(workspace)
    out: list[tuple[str, str]] = []
    for c in claims:
        cid = str((c or {}).get("id", "") or "").strip()
        status = str((c or {}).get("status", "") or "").strip().upper()
        if not cid or status not in term:
            continue
        if not _rolled_up(ws, cid, status):
            out.append((cid, status))
    return out


def rollup_terminal_claim(workspace: Path, claim_id: str,
                          terminal_status: str) -> dict:
    """Sweep face of run_rollup: fire the write loop AND record a structured
    event (#762 event word `rollup_sweep`). Promotion-path callers keep
    calling run_rollup directly (unchanged behavior) — only this mechanical
    face emits, so existing telemetry keeps its blast radius."""
    ws = Path(workspace)
    res = run_rollup(ws, claim_id, terminal_status)
    if res.get("fired"):
        # #819 item 2: the sweep is ACCOUNTING for an already-terminal claim —
        # it never sets status (that is the register's job, now evidence-gated).
        # Detail says so and carries the evidence refs behind the PROVEN
        # transition (#818 correlation style).
        try:
            from register_proven_gate import evidence_refs
            refs = evidence_refs(ws, claim_id)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RecursionError, yaml.YAMLError) as exc:
            warn("rollup_terminal_claim.refs",
                 f"{type(exc).__name__}: {exc}")
            refs = {}
        detail = (f"rollup of already-terminal claim (accounting only; status "
                  f"set by register): terminal={res['terminal_status']}; "
                  f"verify_note={refs.get('verify_note')}; "
                  f"redteam={refs.get('redteam')}; "
                  f"waiver={bool(refs.get('waiver'))}")
        kunglao_log.emit(ws, actor="rollup", action="rollup_sweep",
                         claim=claim_id, detail=detail)
    return res


def sweep_terminal_claims(workspace: Path) -> dict:
    """Roll up every pending terminal claim, one exception cage each.

    Never raises (fail-open contract; the tick consumes this through a
    subprocess whose rc is advisory-only). Summary shape:
      ok       False iff the register could not be read / any claim crashed
      fired    [claim_id] rolled up in this pass
      skipped  [{claim_id, reason}] non-fired (already-rolled-up etc.)
      errors   [{claim_id, error}] per-claim crashes
    """
    ws = Path(workspace)
    summary: dict = {"ok": True, "fired": [], "skipped": [], "errors": []}
    try:
        pending = pending_terminal_claims(ws)
    except Exception as exc:  # noqa: BLE001 — fail-open: never raise to the tick
        summary["ok"] = False
        summary["errors"].append({"claim_id": "*", "error": repr(exc)})
        return summary
    for cid, status in pending:
        try:
            res = rollup_terminal_claim(ws, cid, status)
        except Exception as exc:  # noqa: BLE001 — one bad claim cannot stop the rest
            summary["errors"].append({"claim_id": cid, "error": repr(exc)})
            continue
        if res.get("fired"):
            summary["fired"].append(cid)
        else:
            summary["skipped"].append({"claim_id": cid,
                                       "reason": str(res.get("reason", "?"))})
    if summary["errors"]:
        summary["ok"] = False
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="rollup.py",
        description="claim terminal transition -> outcome/lessons/checkpoint write loop",
    )
    parser.add_argument("workspace", help="workspace root")
    parser.add_argument("claim_id", nargs="?", default=None,
                        help="claim id (e.g. C-001); omit with --sweep-terminal")
    parser.add_argument("--status", default=None,
                        help="terminal status (PROVEN/VERIFIED/NEGATIVE/REFUTED/...)")
    parser.add_argument("--sweep-terminal", dest="sweep_terminal",
                        action="store_true",
                        help="roll up EVERY pending terminal claim in "
                             "the register (the loop's mechanical trigger)")
    parser.add_argument("--library", default=None,
                        help="global lessons library dir (default: failure_analysis_gate default)")
    parser.add_argument("--reflect-queue", default=None,
                        help="/reflect queue JSON path (default: failure_analysis_gate default)")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would happen without writing")
    args = parser.parse_args(argv)

    ws = Path(args.workspace)
    if args.sweep_terminal:
        if args.claim_id or args.status:
            print("FAIL: --sweep-terminal sweeps the whole register; do not "
                  "mix it with <claim-id> / --status", file=sys.stderr)
            return 2
        if args.dry_run:
            pend = pending_terminal_claims(ws)
            print(f"dry-run: would roll up {len(pend)} pending terminal claim(s): "
                  + ", ".join(f"{c}({s})" for c, s in pend))
            return 0
        res = sweep_terminal_claims(ws)
        print(json.dumps(res, ensure_ascii=False))
        print(f"rollup sweep: fired={len(res['fired'])} "
              f"skipped={len(res['skipped'])} errors={len(res['errors'])}")
        return 0 if res["ok"] else 2

    if not (ws / "claim-register.yaml").exists():
        print(f"FAIL: no claim-register.yaml under {ws}", file=sys.stderr)
        return 2
    if not args.claim_id or not args.status:
        print("FAIL: single-claim mode needs <claim-id> and --status "
              "(or use --sweep-terminal)", file=sys.stderr)
        return 2

    if args.dry_run:
        if (args.status or "").upper() not in TERMINAL:
            print(f"REJECTED: {args.status!r} is not a terminal status", file=sys.stderr)
            return 2
        print(f"dry-run: would rollup {args.claim_id} ({args.status})")
        return 0

    res = run_rollup(ws, args.claim_id, args.status,
                     lessons_library=Path(args.library) if args.library else None,
                     reflect_queue=Path(args.reflect_queue)
                     if args.reflect_queue else None)
    if not res.get("fired"):
        reason = res.get("reason", "unknown")
        if reason == "not-terminal":
            print(f"REJECTED: {args.status!r} is not a terminal status", file=sys.stderr)
            return 2
        if reason == "unknown-claim":
            print(f"REJECTED: claim {args.claim_id} not found", file=sys.stderr)
            return 2
        if reason == "already-rolled-up":
            print(f"rollup {args.claim_id} ({res.get('terminal_status')}): "
                  f"already-rolled-up - idempotent no-op")
            return 0
        print(f"FAIL: {reason}", file=sys.stderr)
        return 2

    print(f"rollup {args.claim_id} ({res['terminal_status']}): "
          f"fired - captured={res['captured_outcomes']} "
          f"lessons={res['lessons_aggregate']} "
          f"checkpoint={res['checkpoint_commit_called']}")
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())