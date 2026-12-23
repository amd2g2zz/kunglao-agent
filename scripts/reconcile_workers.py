# -*- coding: utf-8 -*-
"""reconcile_workers.py - rebuild [active_workers] from worktree status files
plus the sanctioned worker-settle face.

The rebuild is the ground-truth repair: a worker counts ACTIVE iff its last
status token says "in-progress" AND its status file is not silent beyond
``liveness_policy.DEAD_WORKER_MINUTES`` (the death predicate owned by
``worker_death.is_dead``). Plan-only slots follow the same death line.

The settle face clears an over-envelope / zombie worker row from the SAME
ledger the dispatch admission gates read (``analysis_state.txt
[active_workers]``): it lands (or reuses) the gate's one
``envelope_timeout`` terminal row, runs the timeout triage, rewrites the
segment, and prints what it settled.

CLI:
  python reconcile_workers.py <workspace> [--reconcile]
      rebuild the ledger from ground truth
  python reconcile_workers.py <workspace> --settle <worker_id> [...]
      settle named worker(s) (worker id or claim id)
  python reconcile_workers.py <workspace> --settle-over-envelope
      settle every worker past its recorded tier's wall cap
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
from kunglao_log import warn
import argparse
import json
import re
import sys
import time
import yaml
from datetime import datetime, timezone
from pathlib import Path

from _hooks_path import load_hooks_lib, load_module_by_path  # #863 Family B: loader delegation (#671 authority)
from rlvr import timeout_triage
from worker_death import collect_artifacts, is_dead

SETTLE_SCHEMA = "worker-settle/1"
SETTLE_ACTOR = "worker_settle"
SETTLE_ACTION = "worker_settled"

_HOOKS_DIR = Path(__file__).resolve().parent.parent / "hooks"


def _worker_protocol():
    """hooks/lib_kunglao.py — THE worker-liveness protocol owner (#444).
    seg_re below is the [active_workers] segment WRITE format of
    analysis_state.txt, a different protocol — it stays local.
    #863 Family B: the by-path prologue collapsed into the canonical loader
    (hooks/_path_hygiene.load_hooks_lib, via scripts/_hooks_path) — the
    unique-name + by-path semantics are unchanged."""
    return load_hooks_lib()


def _budget_gates():
    """hooks/worker_budget_gates.py by path — the segment IO, envelope
    table, and the one ``envelope_timeout`` terminal-row writer live
    there; the settle face calls those faces instead of copying them."""
    return load_module_by_path("_reconcile_wb_gates",
                               _HOOKS_DIR / "worker_budget_gates.py")


def _mtime_or_now(path: Path, now: datetime) -> datetime:
    """A candidate's last-write time; an unreadable stat cannot prove
    death, so it reads as "now" (the slot stays visible)."""
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return now


def reconcile_workers(workspace: Path) -> int:
    """Rebuild [active_workers] from the GROUND TRUTH — worker status files
    in every .wt-*/ worktree (and the main workspace runs/).

    A worker is ACTIVE iff its LAST status token says "in-progress"
    (hooks/lib_kunglao.parse_worker_status, #444 — the canonical protocol;
    scan targets here match it: main runs/ + every .wt-*/ worktree runs/)
    AND the file is not silent beyond the death line — a worker that has
    written nothing for DEAD_WORKER_MINUTES is GONE, and keeping its slot
    visible would let a zombie wedge dispatch admission forever. This
    removes zombie [active_workers] entries that appear when the
    PostToolUse remove_worker hook never fires (hooks not wired /
    settings.json rewritten). Returns the active count.
    """
    active_ids = _status_active_ids(workspace, datetime.now(timezone.utc))

    # rewrite the [active_workers] segment of analysis_state.txt
    state_path = workspace / "analysis_state.txt"
    text = state_path.read_text(encoding="utf-8", errors="replace")
    seg_re = re.compile(r"\[active_workers\].*?\[/active_workers\]", re.DOTALL)
    entries = [f"worker_id={wid} | claim_id= | dispatched_at=0 | tier=0 | tools=" for wid in sorted(active_ids)]
    block = "[active_workers]\n" + "\n".join(entries) + ("\n" if entries else "") + "[/active_workers]"
    new_text, n_subs = seg_re.subn(block, text, count=1)
    if n_subs == 0:
        new_text = text.rstrip("\n") + "\n\n" + block + "\n"
    state_path.write_text(new_text, encoding="utf-8")
    return len(active_ids)


def _run_dirs(workspace: Path) -> list[Path]:
    """The canonical status scan targets: main runs/ + every worker
    worktree's runs/ (the same targets hooks/lib_kunglao scans)."""
    dirs = [workspace / "runs"]
    try:
        for marker in sorted(workspace.parent.glob(".wt-*/.kunglao-worktree")):
            runs = marker.parent / "malware-analysis-workspace" / "runs"
            if runs.is_dir():
                dirs.append(runs)
    except OSError as exc:
        warn("reconcile_workers", f"{type(exc).__name__}: {exc}")
    return dirs


def _status_active_ids(workspace: Path, now: datetime) -> set[str]:
    """One runs dir's ACTIVE ids: in-progress status files (death-filtered),
    redteam verifiers whose verify report is missing (death-filtered), and
    plan-only slots when the dir has no status file at all.

    Red-team verifiers write plan-redteam-*.md (start) and
    verify-redteam-*.md (end); ACTIVE iff the plan exists and its verify
    report does not. Worker plans are the FIRST artifact a dispatched
    worker writes — a runs dir with no status file while plan files exist
    means the worker started but never wrote status (crash / the remove
    hook never fired); the slot stays visible unless the plan itself has
    gone silent past the death line. Dirs WITH any status file are
    accounted by the status scan (done files mean the plans are
    completed-work leftovers)."""
    parse_status = _worker_protocol().parse_worker_status
    active_ids: set[str] = set()
    for runs in _run_dirs(workspace):
        if not runs.is_dir():
            continue
        statuses = list(runs.glob("worker-status-*.md"))
        for p in statuses:
            last = parse_status(p.read_text(encoding="utf-8", errors="replace"))
            if last == "in-progress" and not is_dead(_mtime_or_now(p, now),
                                                     now):
                active_ids.add(p.stem)
        for p in runs.glob("plan-redteam-*.md"):
            target = p.stem[len("plan-redteam-"):]
            if (not (runs / f"verify-redteam-{target}.md").exists()
                    and not is_dead(_mtime_or_now(p, now), now)):
                active_ids.add(f"verifier-redteam-{target}")
        if not statuses:
            for p in runs.glob("plan-*.md"):
                if p.stem.startswith("plan-redteam-"):
                    continue  # handled above
                if is_dead(_mtime_or_now(p, now), now):
                    continue
                active_ids.add(f"worker-plan-{p.stem[len('plan-'):]}")
    return active_ids


# ---------------------------------------------------------------- settle face

def _worker_epoch(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _tier_wall(gates, worker: dict, moment: float) -> tuple[int, float, tuple]:
    """(tier, wall_s, overruns) for one worker row. Unknown tier or a
    missing dispatch anchor yields no overruns (the gate's own skip
    posture — the wall cannot be computed)."""
    tier = int(worker.get("tier", 1) or 1)
    if tier not in gates.TIER_ENVELOPES:
        return tier, 0.0, ()
    started = _worker_epoch(worker.get("dispatched_at"))
    if started <= 0:
        return tier, 0.0, ()
    wall_s = max(moment - started, 0.0)
    overruns = gates.envelope_overrun(tier, wall_s=wall_s, calls=0, usd=0.0)
    return tier, wall_s, overruns


def _claim_checkpoints(workspace: Path, claim_id: str | None) -> list:
    """The claim's declared checkpoint chain, when the register carries
    one. Absent/unreadable -> [] (the triage ladder then reads artifacts
    only — no fabricated closed checkpoint)."""
    if not claim_id:
        return []
    reg = workspace / "claim-register.yaml"
    if not reg.is_file():
        return []
    try:
        doc = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, RecursionError) as exc:
        # triage input is best-effort
        warn("settle_checkpoints", f"{type(exc).__name__}: {exc}")
        return []
    for claim in doc.get("claims") or []:
        if str(claim.get("id") or "") == str(claim_id):
            checkpoints = claim.get("checkpoints")
            return checkpoints if isinstance(checkpoints, list) else []
    return []


def _window_artifacts(workspace: Path, worker: dict,
                      moment: float) -> list[dict]:
    """The worker's product files in its dispatch window — the triage's
    artifact count. An anchor-less row uses the settle moment (zero-width
    window, no invented products)."""
    started = _worker_epoch(worker.get("dispatched_at"))
    if started <= 0 or started > moment:
        return []
    return collect_artifacts(
        workspace,
        datetime.fromtimestamp(started, tz=timezone.utc),
        datetime.fromtimestamp(moment, tz=timezone.utc))


def _select_workers(gates, workers: list[dict], worker_ids,
                    over_envelope: bool, moment: float) -> list[dict]:
    if over_envelope:
        return [w for w in workers
                if _tier_wall(gates, w, moment)[2]]
    wanted = {str(w).strip() for w in (worker_ids or []) if str(w).strip()}
    return [w for w in workers
            if str(w.get("worker_id") or "") in wanted
            or str(w.get("claim_id") or "") in wanted]


def _settle_one(gates, ws: Path, worker: dict, moment: float,
                reason: str) -> dict:
    """Settle ONE worker row: the terminal row, the triage, and the
    durable settle row. Returns the receipt (the segment rewrite happens
    once for the whole settlement in the caller)."""
    worker_id = str(worker.get("worker_id") or "")
    claim_id = str(worker.get("claim_id") or "") or None
    tier, wall_s, overruns = _tier_wall(gates, worker, moment)
    terminal_emitted = bool(gates.emit_envelope_timeout(
        ws, worker_id, claim_id, tier, wall_s,
        {"calls": 0, "usd": 0.0}, overruns))
    artifacts = _window_artifacts(ws, worker, moment)
    triage = timeout_triage.classify_timeout(
        _claim_checkpoints(ws, claim_id),
        {"action": gates.ENVELOPE_TIMEOUT_ACTION},
        artifacts)
    detail = {
        "schema": SETTLE_SCHEMA,
        "worker": worker_id,
        "claim": claim_id,
        "tier": tier,
        "wall_s": round(wall_s, 1),
        "over": [dict(o) for o in overruns],
        "artifacts": len(artifacts),
        "terminal_row_emitted": terminal_emitted,
        "triage": triage,
        "reason": reason,
    }
    try:
        import kunglao_log
        kunglao_log.emit(ws, SETTLE_ACTOR, SETTLE_ACTION, claim=claim_id,
                         detail=json.dumps(detail, ensure_ascii=False,
                                           sort_keys=True))
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # settlement never breaks
        warn("settle_emit", f"{type(exc).__name__}: {exc}")
    return {
        "worker": worker_id,
        "claim": claim_id,
        "tier": tier,
        "wall_s": round(wall_s, 1),
        "over": [dict(o) for o in overruns],
        "terminal_row_emitted": terminal_emitted,
        "triage": triage,
    }


def settle_workers(workspace: Path, worker_ids=None, *,
                   over_envelope: bool = False,
                   now: float | None = None,
                   reason: str = "settled") -> list[dict]:
    """Clear over-envelope / zombie worker rows from the admission ledger.

    Per settled worker: land (or reuse) the admission gate's ONE
    ``envelope_timeout`` terminal row, classify the timeout through
    ``rlvr.timeout_triage`` (verdict + its only lawful memory landing),
    emit one ``worker_settled`` row, and remove the ``[active_workers]``
    entry. Returns the receipts; an empty selection is a clean no-op."""
    ws = Path(workspace)
    state_path = ws / "analysis_state.txt"
    gates = _budget_gates()
    workers = gates.read_active_workers(state_path)
    moment = time.time() if now is None else float(now)
    selected = _select_workers(gates, workers, worker_ids, over_envelope,
                               moment)
    if not selected:
        return []
    settled_ids = {str(w.get("worker_id") or "") for w in selected}
    remaining = [w for w in workers
                 if str(w.get("worker_id") or "") not in settled_ids]
    receipts = [_settle_one(gates, ws, worker, moment, reason)
                for worker in selected]
    # the SAME segment writer the admission gates read
    gates.write_active_workers(state_path, remaining)
    return receipts


# ------------------------------------------------------------------------ CLI

def _parse_now(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return _parse_iso_now(value)


def _parse_iso_now(value: str) -> float:
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--now must be an epoch or ISO UTC: {value!r}") from exc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Rebuild the [active_workers] ledger from worktree "
                    "status files, or settle an over-envelope / zombie "
                    "worker through the sanctioned face.")
    ap.add_argument("workspace", help="the analysis workspace root")
    ap.add_argument("--reconcile", action="store_true",
                    help="rebuild [active_workers] from ground truth "
                         "(the default when no settle flag is given)")
    ap.add_argument("--settle", action="append", metavar="WORKER_ID",
                    default=[], help="settle this worker id (or claim id); "
                                     "repeatable")
    ap.add_argument("--settle-over-envelope", action="store_true",
                    help="settle every worker past its tier envelope")
    ap.add_argument("--now", default=None,
                    help="override the clock (epoch or ISO UTC; tests/replay)")
    try:
        args = ap.parse_args(argv)
        moment = _parse_now(args.now)
    except argparse.ArgumentTypeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2

    if args.settle or args.settle_over_envelope:
        receipts = settle_workers(Path(args.workspace), args.settle,
                                  over_envelope=args.settle_over_envelope,
                                  now=moment)
        if not receipts:
            target = ("over-envelope workers" if args.settle_over_envelope
                      else ", ".join(args.settle))
            print(f"OK: nothing to settle ({target})")
            return 0
        print(f"OK: settled {len(receipts)} worker(s):")
        for receipt in receipts:
            over = ", ".join(
                f"{o['dim']} {o['actual']}>{o['cap']}"
                for o in receipt["over"]) or "no dimension exceeded"
            triage = receipt["triage"]
            print(f"  - {receipt['worker']} "
                  f"(claim {receipt['claim'] or '-'}, tier "
                  f"{receipt['tier']}): {over}; triage={triage['verdict']} "
                  f"({triage['memory_landing']}); terminal_row="
                  f"{'emitted' if receipt['terminal_row_emitted'] else 'already present'}")
        return 0

    n = reconcile_workers(Path(args.workspace))
    print(f"OK: active_workers reconciled from worktree status files "
          f"({n} active)")
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
