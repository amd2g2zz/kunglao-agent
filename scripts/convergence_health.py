#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""convergence_health.py - is the loop actually converging, or just spinning? (v1.9.2)

Reads the ledger that convergence_check.py appends each turn and asks the
question convergence_check CANNOT ask: "are the dispatches actually moving
us toward done, or are we churning?"

convergence_check answers  → "should I dispatch right now?" (instantaneous)
convergence_health answers → "is the sequence of dispatches converging?" (trajectory)

Three verdicts:
  HEALTHY  → open_count trending down, or too few rounds to judge
  STALLED  → open_count flat for 5+ rounds, OR a DISPATCHED claim stuck 3+
             rounds (#2: a never-dispatched claim is frontier queue, not
             stuck — stamping it stuck deadlocked the dispatch gate)
  SPINNING → open_count flat for 8+ rounds over open work. Fact growth
             while open_count holds is reported under `churn` as
             information only: discovery adds facts before claims close.

Recovery protocol is printed alongside the verdict — this is NOT a "flag and
walk away" tool. STALLED/SPINNING come with a concrete next action, and the
action is INVOKABLE — the verdict JSON carries a `remedy` reference (the
target-ladder decomposition operator + the remedy-declared dispatch marker
the gate exemption admits), so the prescribed remedy is never prose-only.

Exit codes (machine-readable for hooks):
  0 = HEALTHY   (keep dispatching)
  1 = STALLED   (diagnose before dispatching — the prescribed remedy
      dispatch is EXEMPT at the gate's rc=1 face)
  2 = SPINNING  (diagnose before dispatching — the prescribed remedy
      dispatch is EXEMPT at the gate's rc=2 face, as at rc=1)
  3 = NO_DATA   (no ledger yet — run convergence_check.py per turn)
  4 = CRASHED   (#3: unexpected error — the check itself is broken; hooks
      must FAIL OPEN on 4, a crashed gate must never masquerade as STALLED)

Why this exists: v1.9.0-1 made convergence-driven dispatch the default, but
a busy loop can fake convergence (DISPATCH every turn, open_count never drops).
Without a trajectory metric + detector, idle-waiting (the "just wait"
pattern) merely changes shape: busy spin instead of idle wait. The user
asked (verbatim, in Chinese): "怎么保证 kunglao-agent 是在收敛而不是再空转呢?"
("how do you guarantee kunglao-agent is converging rather than spinning?")
— honest answer: you can't guarantee it, but you CAN detect it
and force intervention. This script is the detector.

Usage:
  python scripts/convergence_health.py [workspace]          # human-readable
  python scripts/convergence_health.py [workspace] --json   # machine-readable
Workspace defaults to $PWD/malware-analysis-workspace if it has the ledger, else $PWD.
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

# #863 Family C: workspace resolution is single-sourced in ws_layout; this
# consumer keeps its own sentinel (the convergence ledger, not the claim
# register) via the sentinel parameter.
from ws_layout import resolve_quiet
from kunglao_log import iter_jsonl  # noqa: E402  (#863 Family K single source)

LEDGER_NAME = ".convergence_ledger.jsonl"

# Thresholds (conservative — hard claims legitimately take time)
STALLED_FLATLINE = 5      # consecutive unchanged open_count snapshots
STALLED_STUCK_CLAIM = 3   # a claim open this many consecutive snapshots
SPINNING_FLATLINE = 8     # longer flatline = spinning, not just hard
SPINNING_CHURN_FACTS = 5  # facts grew this many while open_count held
SAME_TURN_WINDOW_SEC = 30   # snapshots within this gap = same orchestrator turn
# Pressure valve: never collapse more than this many consecutive same-state
# entries, even if they're all within the time window. Without this, an
# orchestrator calling convergence_check every ~20s for 5+ minutes would
# have every entry dedup'd to 1, hiding a real flatline.
MAX_DEDUP_COLLAPSE = 2

EXIT_HEALTHY = 0
EXIT_STALLED = 1
EXIT_SPINNING = 2
EXIT_NO_DATA = 3
EXIT_CRASHED = 4  # #3: unexpected error in the check itself — hooks fail open

# The STALLED/SPINNING remedy reference — the invokable decomposition
# operator (the target-ladder fan-out) plus the remedy-declared dispatch
# marker the gate's remedy exemption admits. The MARKER literal is enforced
# by hooks/lib_kunglao.STALLED_REMEDY_MARKER (the single source the
# exemption face consumes); this copy exists because scripts/ must not
# import the hooks twin — the cross-face sync is pinned by
# tests/test_stalled_remedy_249.py.
STALLED_REMEDY_MARKER = "remedy: decompose"
STALLED_REMEDY_MINT_CMD = ("python scripts/target_ladder.py <workspace> "
                           "--mint <stuck-claim>")
# Verdicts whose JSON carries the remedy block and whose state the gate's
# exemption face reads.
REMEDY_VERDICTS = ("STALLED", "SPINNING")
# The statement printed in place of the remedy sentence when the remedy
# block names no claim: there is no remedy target to admit.
NO_STUCK_REMEDY_NOTE = ("No claim is stuck, so no remedy dispatch is "
                        "admitted at the gate until a dispatched claim "
                        "stays open.")

# #341: the value-divergence input. rotation_induction appends one
# operator_action row (action=runtime_value_rotation) per fired join; the
# verdict face renders it (never a threshold input — no detector rewrite).
# Local literal, import-light face (the STALLED_REMEDY_MARKER pattern);
# drift against scripts/rotation_induction.py is pinned by twin test.
ROTATION_ACTION = "runtime_value_rotation"


def _rotation_events(ledger: list) -> list:
    """The runtime_value_rotation operator_action rows in the ledger (raw
    list — event rows are excluded from the snapshot trajectory by the
    `type` filter, so they never perturb flatline/churn)."""
    return [e for e in ledger
            if isinstance(e, dict)
            and e.get("type") == "operator_action"
            and e.get("action") == ROTATION_ACTION]


def _rotation_note(rot: list) -> str:
    """The action-text sentence for rotation-flagged claims. Empty string
    when none — prior action texts stay byte-identical."""
    if not rot:
        return ""
    claims = sorted({str(e.get("claim_id") or "").strip() for e in rot}
                    - {""})
    if not claims:
        return ""
    return (" Value-rotation flagged: " + ", ".join(claims)
            + " — a re-hook-only dispatch is REJECTED; carry "
            "`rotation-experiment: rotation-characterization` "
            "(references/re-library/dynamic/rotation-characterization.md).")


def _resolve_ws(arg):
    """#863 Family C: delegate to the ws_layout single source; this
    consumer's sentinel is the convergence ledger (LEDGER_NAME), not the
    claim register."""
    return resolve_quiet(arg, sentinel=LEDGER_NAME)


def _read_ledger(workspace: Path):
    p = workspace / LEDGER_NAME
    if not p.exists():
        return []
    return list(iter_jsonl(
        p.read_text(encoding="utf-8", errors="replace").splitlines()))


def _parse_ts(s):
    """Parse an ISO-8601 timestamp; return None if unparseable/missing."""
    if not s:
        return None
    try:
        # handle both "...Z" and "+00:00" suffixes, with or without microseconds
        t = s.replace("Z", "+00:00")
        return datetime.fromisoformat(t)
    except (ValueError, TypeError):
        return None


def _dedup_consecutive(ledger: list) -> list:
    """Collapse snapshots taken within the SAME orchestrator turn.

    A turn = close in time (< SAME_TURN_WINDOW_SEC) AND same open_count + open_ids.
    The agent often calls convergence_check 2-3x per turn while thinking; those
    should count as ONE observation, not three.

    CRITICAL: snapshots minutes apart with identical state are NOT collapsed —
    that is the stalled-loop signal we exist to detect. Without the time gate,
    a flatline at open_count=3 across 10 turns would dedup to 1 entry and hide
    the stall entirely.

    M2 fix (pressure valve): even when entries ARE within the time window,
    never collapse more than MAX_DEDUP_COLLAPSE consecutive same-state entries.
    This prevents the edge case where an orchestrator calling convergence_check
    every ~20s for several minutes has ALL entries collapsed, hiding a real
    flatline that should trigger SPINNING detection.
    """
    if not ledger:
        return []
    out = [ledger[0]]
    out_ts = _parse_ts(ledger[0].get("ts"))
    collapse_run = 0  # consecutive collapses for the current out entry
    for e in ledger[1:]:
        same_state = (
            e.get("open_count") == out[-1].get("open_count")
            and e.get("open_ids") == out[-1].get("open_ids")
        )
        e_ts = _parse_ts(e.get("ts"))
        close_in_time = False
        if out_ts and e_ts:
            close_in_time = abs((e_ts - out_ts).total_seconds()) < SAME_TURN_WINDOW_SEC
        # collapse only if ALL THREE conditions hold:
        #   1. same state
        #   2. close in time (< SAME_TURN_WINDOW_SEC)
        #   3. haven't already collapsed MAX_DEDUP_COLLAPSE for this out entry
        # Missing ts → keep (conservative); pressure valve → keep (preserve flatline)
        if same_state and close_in_time and collapse_run < MAX_DEDUP_COLLAPSE:
            collapse_run += 1
            continue
        out.append(e)
        out_ts = e_ts
        collapse_run = 0
    return out


def _flatline_run(ledger: list) -> int:
    """Consecutive trailing snapshots with unchanged open_count."""
    if len(ledger) < 2:
        return 0
    last = ledger[-1]["open_count"]
    run = 0
    for e in reversed(ledger):
        if e["open_count"] == last:
            run += 1
        else:
            break
    return run


def _stuck_claims(ledger: list) -> list:
    """Claims present in open_ids for >= STALLED_STUCK_CLAIM consecutive trailing snapshots.

    #2: presence alone is not stuck. open_ids is the dispatchable frontier —
    a never-dispatched claim sits there forever, and stamping it stuck
    deadlocks the loop (the STALLED gate blocks the dispatch that is the
    only escape). When the trailing snapshot carries dispatched_ids (new-format
    row), stuck requires dispatch evidence; old-format rows without the field
    keep the pre-#2 behavior — conservative, never "everything is stuck".
    """
    if len(ledger) < STALLED_STUCK_CLAIM:
        return []
    tail = ledger[-STALLED_STUCK_CLAIM:]
    sets = [set(e.get("open_ids") or []) for e in tail]
    if not all(sets):
        return []
    stuck = set.intersection(*sets)
    evidence = ledger[-1].get("dispatched_ids")
    if evidence is not None:
        stuck &= set(evidence)
    result = []
    for cid in sorted(stuck):
        run = 0
        for e in reversed(ledger):
            if cid in (e.get("open_ids") or []):
                run += 1
            else:
                break
        result.append({"claim": cid, "open_for_rounds": run})
    return result


def _churn(ledger: list) -> dict:
    """Did facts grow while open_count held? Returns delta over the flatline window."""
    if len(ledger) < 2:
        return {"facts_delta": 0, "open_delta": 0, "is_churning": False}
    first, last = ledger[0], ledger[-1]
    facts_delta = last.get("facts_total", 0) - first.get("facts_total", 0)
    open_delta = last.get("open_count", 0) - first.get("open_count", 0)
    is_churning = facts_delta >= SPINNING_CHURN_FACTS and open_delta >= 0
    return {"facts_delta": facts_delta, "open_delta": open_delta, "is_churning": is_churning}


def _queued_count(ledger: list) -> int | None:
    """#2: frontier claims with no dispatch evidence on the trailing snapshot.

    None when the ledger is empty or the trailing row is old-format (no
    dispatched_ids) — absence keeps the prior output shape, never a count."""
    if not ledger:
        return None
    tail_dispatched = ledger[-1].get("dispatched_ids")
    if tail_dispatched is None:
        return None
    return len(set(ledger[-1].get("open_ids") or []) - set(tail_dispatched))


def _remedy_clause(stuck_ids: list) -> str:
    """The invokable-remedy sentence shared by the STALLED and SPINNING
    action text: the dispatch marker the gate admits and the mint command
    that registers the split's sub-claims. With no stuck claim there is no
    remedy target, and the sentence says so."""
    if not stuck_ids:
        return NO_STUCK_REMEDY_NOTE
    return (f"Invokable remedy: a dispatch carrying "
            f"`{STALLED_REMEDY_MARKER}` for a stuck claim is admitted at the gate; "
            f"{STALLED_REMEDY_MINT_CMD} registers the split's sub-claims — "
            f"minting breaks the flatline mechanically.")


def _spinning_targets(stuck_ids: list, snapshot: dict) -> str:
    """The claim phrase the SPINNING prose opens its intervention list
    with: the stuck set, or — when no dispatched claim is stuck — the
    leading open claims. Display only: the remedy block names the stuck
    set alone."""
    if stuck_ids:
        return f"For each stuck claim ({', '.join(stuck_ids)})"
    head = ", ".join((snapshot.get("open_ids") or [])[:3]) or "none named"
    return f"No claim is stuck; for each open claim ({head})"


def _rotation_face(rot: list) -> dict:
    """The additive rotation_events result face: {} when none — prior
    output shapes untouched (the queued_claims absence pattern)."""
    if not rot:
        return {}
    return {"rotation_events": {
        "count": len(rot),
        "claims": sorted(
            {str(e.get("claim_id") or "").strip() for e in rot} - {""}),
    }}


def assess(ledger: list, ws=None) -> dict:
    # #1: rollup/operator-action rows share the ledger but are events, not
    # snapshots — no open_count, so they must not enter the trajectory.
    snaps = [e for e in ledger if "type" not in e and "open_count" in e]
    non_snapshot_rows = len(ledger) - len(snaps)
    # #341: the value-divergence face — read from the RAW rows (before the
    # snapshot filter); rendered additively, never a threshold input.
    rot_events = _rotation_events(ledger)

    ledger = _dedup_consecutive(snaps)
    # #2: queued (never dispatched) count; None on old-format rows, which
    # keeps their exact prior output shape
    queued = _queued_count(ledger)
    if not ledger:
        r = {"verdict": "NO_DATA", "exit_code": EXIT_NO_DATA,
             "action": "No ledger yet. Run convergence_check.py at least once per turn to build history."}
    elif len(ledger) < 3:
        r = {"verdict": "HEALTHY", "exit_code": EXIT_HEALTHY,
             "action": f"Warming up ({len(ledger)} snapshots). Need 3+ to judge a trend.",
             "rounds": len(ledger)}
    else:
        flatline = _flatline_run(ledger)
        stuck = _stuck_claims(ledger)
        churn = _churn(ledger)
        first_open = ledger[0]["open_count"]
        last_open = ledger[-1]["open_count"]
        open_delta = last_open - first_open
        rounds = len(ledger)

        # v1.9.29: a converged loop is NOT spinning. SPINNING/STALLED mean open
        # work is flat — the loop finished (open_count=0) and then sat idle across
        # sessions is a completed state, not a stuck one. Without this guard, a
        # finished loop's trailing CONVERGED snapshots trigger flatline >= 8 and
        # block ALL dispatches (including unrelated research agents).
        if last_open == 0:
            verdict, exit_code = "HEALTHY", EXIT_HEALTHY
        elif flatline >= SPINNING_FLATLINE:
            verdict, exit_code = "SPINNING", EXIT_SPINNING
        elif flatline >= STALLED_FLATLINE or stuck:
            verdict, exit_code = "STALLED", EXIT_STALLED
        else:
            verdict, exit_code = "HEALTHY", EXIT_HEALTHY

        stuck_ids = [s["claim"] for s in stuck]
        if verdict == "SPINNING":
            flat_desc = f"{last_open}→{first_open}" if first_open == last_open else f"{first_open}→{last_open}"
            action = (
                f"The loop has flatlined {flatline} rounds with "
                f"{churn['facts_delta']} new facts but open_count {flat_desc}. "
                f"{_spinning_targets(stuck_ids, ledger[-1])}, pick ONE: "
                f"escalate tier (T1→T2→T3) / reformulate the claim / decompose into smaller / "
                f"DEFER with rationale / escalate to user with a specific question. "
                f"Re-dispatching the same claim >3x without a status change is FORBIDDEN. "
                f"{_remedy_clause(stuck_ids)}"
                + _rotation_note(rot_events))
        elif verdict == "STALLED":
            queued_note = ""
            if queued:
                queued_note = (f" Queued claims (never dispatched): {queued} — "
                               "dispatch is the sanctioned next step.")
            action = (
                f"Diagnose before dispatching again. Flat {flatline} rounds; "
                f"stuck claims (dispatched but flat): {stuck_ids or 'none named'}."
                f"{queued_note} Re-read each stuck claim's definition + "
                f"gathered facts, then ask: 'what evidence would actually close this?' "
                f"If the tier is exhausted, reformulate or decompose. Do NOT re-dispatch unchanged. "
                f"{_remedy_clause(stuck_ids)}"
                + _rotation_note(rot_events))
        else:
            action = (
                f"Converging: open_count {first_open}→{last_open} over {rounds} rounds "
                f"(D{open_delta:+d}). Keep dispatching via convergence_check.py."
            )

        r = {
            "verdict": verdict,
            "exit_code": exit_code,
            "action": action,
            "rounds": rounds,
            "first_open_count": first_open,
            "last_open_count": last_open,
            "open_delta": open_delta,
            "flatline_run": flatline,
            "stuck_claims": stuck,
            "churn": churn,
            "last_snapshot": ledger[-1],
        }

        # The verdict JSON carries the invokable remedy reference on both
        # remedy verdicts: the recovery protocol is never prose-only.
        # HEALTHY/NO_DATA shapes are untouched.
        if verdict in REMEDY_VERDICTS:
            r = {**r, "remedy": {
                "operator": "decompose",
                "claims": stuck_ids,
                "dispatch_marker": STALLED_REMEDY_MARKER,
                "mint_cmd": STALLED_REMEDY_MINT_CMD,
            }}

    # #2: surface the never-dispatched count whenever the trailing snapshot
    # carries dispatch evidence; absent on old-format rows (prior shape kept)
    if queued is not None:
        r = {**r, "queued_claims": queued}
    # #341: the value-divergence face — {} when none, so pure-snapshot
    # ledgers keep their exact prior output shape (the queued_claims pattern)
    r = {**r, **_rotation_face(rot_events)}
    # #127 detector liveness telemetry (helper owns the ws=None / fail-open
    # branches — assess stays under the complexity budget)
    _emit_liveness_telemetry(ws, r)
    # surface excluded event rows — observability over silence; absent when 0
    # so pure-snapshot ledgers keep their exact prior output shape (#1)
    if non_snapshot_rows:
        return {**r, "non_snapshot_rows": non_snapshot_rows}
    return r


def family_vocabulary(workspace: Path) -> dict:
    """The method-family vocabulary's VISIBLE surface at the on-demand
    health face: the registry's family health (never-fills /
    dominates-all / other-share) plus the quarantine triage's promotion
    candidates.

    The arm space itself is still a closed registry (the learned-arm
    card is a later slice); this face makes "what should the registry
    mint next" answerable from the loop's own data instead of a hunch.
    Pure read — the registry is never modified here (promotion stays a
    reviewed diff). Computed HERE, not in ``assess``: the per-tick path
    must not pay the usage scan. An unreadable registry degrades to an
    explicit ``unavailable`` marker, never a silent empty block."""
    # two arms: the except tuple names mf.RegistryError, which only exists
    # once the import has bound mf — so the import degrades on its own.
    try:
        import method_families as mf  # noqa: PLC0415 — leaf, import-light
    except ImportError as exc:
        why = f"{type(exc).__name__}: {exc}"
        warn("convergence_health.family_vocabulary", why)
        return {"method_family_health": {"unavailable": why},
                "method_family_triage": {"unavailable": why}}
    try:
        return {"method_family_health": mf.family_health(workspace),
                "method_family_triage": mf.triage(workspace)}
    except (mf.RegistryError, ImportError, RuntimeError, OSError, ValueError,
            KeyError, TypeError, AttributeError) as exc:
        why = f"{type(exc).__name__}: {exc}"
        warn("convergence_health.family_vocabulary", why)
        return {"method_family_health": {"unavailable": why},
                "method_family_triage": {"unavailable": why}}


REMEDY_ADMIT_ACTION = "stalled_remedy_admitted"
REMEDY_MAX_DEPTH = 2


def _remedy_depth(ledger: list, stuck_ids: list) -> int:
    """Issue-249 round 2: consecutive admitted remedy cycles per stuck
    claim, counted from the rc=1 face's admit telemetry rows
    (type=operator_action, action=stalled_remedy_admitted) that fall
    INSIDE the claim's current stuck episode — the episode starts at the
    last snapshot where the claim was NOT in open_ids. Returns the max
    over the stuck set (a fresh snapshot with different open_ids resets
    the window; a mint-reset cannot hide prior cycles on the same claim).
    """
    stuck = set(stuck_ids or [])
    if not stuck:
        return 0
    depths = []
    for cid in sorted(stuck):
        n = 0
        for e in reversed(ledger):
            if "type" in e:  # event row: count this claim's remedy admits
                if (e.get("action") == REMEDY_ADMIT_ACTION
                        and str(e.get("claim_id") or "") == cid):
                    n += 1
                continue
            if cid in (e.get("open_ids") or []):
                continue  # still inside the stuck episode
            break  # episode start: claim was not open here
        depths.append(n)
    return max(depths) if depths else 0


def stalled_state(workspace):
    """The machine-readable remedy state the gate's exemption faces
    (hooks/worker_budget_core.check_convergence_health, rc=1 STALLED and
    rc=2 SPINNING) consume.

    Same detector, same ledger, same thresholds — the exemption face must
    never re-implement the verdict, so this is the single state source it
    delegates to. Pure read: no telemetry (ws deliberately NOT passed to
    assess), no writes. `verdict` names which remedy verdict holds and
    `stuck_ids` is the detector's stuck set — the dispatched claims open
    for STALLED_STUCK_CLAIM consecutive snapshots, empty when none. None
    when the ledger is absent or the verdict is neither STALLED nor
    SPINNING — the caller treats None as fail-closed (no exemption).
    """
    ledger = _read_ledger(Path(workspace))
    if not ledger:
        return None
    r = assess(ledger)
    if r.get("verdict") not in REMEDY_VERDICTS:
        return None
    stuck_ids = [s["claim"] for s in (r.get("stuck_claims") or [])]
    return {
        "verdict": r["verdict"],
        "stuck_ids": stuck_ids,
        "flatlined_open_ids": list(
            (r.get("last_snapshot") or {}).get("open_ids") or []),
        "remedy": r["remedy"],
        # round-2 escalation: >= REMEDY_MAX_DEPTH closes the follow-through
        # channel at the gate face (repeated cycles -> the human face)
        "remedy_depth": _remedy_depth(ledger, stuck_ids),
        "remedy_max_depth": REMEDY_MAX_DEPTH,
    }


def _emit_liveness_telemetry(ws, r: dict) -> None:
    """#127: dispatch convergence_health's liveness telemetry. ws is
    OPTIONAL so the pure function stays pure (callers without a workspace
    — existing tests — stay silent and uncounted); the CLI face and both
    module consumers pass theirs. Fail-open: telemetry never breaks the
    verdict."""
    if ws is None:
        return
    try:
        emit_detector_telemetry(Path(ws), r)
    except (ImportError, RuntimeError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        warn("_emit_liveness_telemetry", f"{type(exc).__name__}: {exc}")


def emit_detector_telemetry(ws: Path, r: dict) -> None:
    """#127: convergence_health's detector_eval / detector_fired rows (the
    liveness read face is detector_liveness.liveness_report)."""
    import kunglao_log
    verdict = r.get("verdict")
    kunglao_log.emit(ws, "convergence_health", "detector_eval",
                     detail=json.dumps(
                         {"detector": "convergence_health",
                          "verdict": verdict,
                          "rounds": r.get("rounds")}, ensure_ascii=False))
    if r.get("exit_code") in (EXIT_STALLED, EXIT_SPINNING):
        kunglao_log.emit(ws, "convergence_health", "detector_fired",
                         detail=json.dumps(
                             {"detector": "convergence_health",
                              "verdict": verdict,
                              "flatline_run": r.get("flatline_run"),
                              "churn": bool((r.get("churn") or {})
                                            .get("is_churning"))},
                             ensure_ascii=False))


def _human(r: dict) -> str:
    if r["verdict"] == "NO_DATA":
        return f"=== CONVERGENCE HEALTH: NO_DATA ===\n{r['action']}\n"

    lines = [
        f"=== CONVERGENCE HEALTH: {r['verdict']} ===",
        f"rounds tracked: {r.get('rounds', '?')}",
        f"open_count:    {r.get('first_open_count', '?')} -> {r.get('last_open_count', '?')} (D{r.get('open_delta', 0):+d})",
        f"flatline:      {r.get('flatline_run', 0)} consecutive unchanged",
    ]
    if r.get("stuck_claims"):
        lines.append("stuck claims:")
        for s in r["stuck_claims"]:
            lines.append(f"  {s['claim']:>8}  open {s['open_for_rounds']} rounds")
    if r.get("queued_claims") is not None:
        lines.append(f"queued (never dispatched): {r['queued_claims']}")
    if r.get("remedy") and not r["remedy"]["claims"]:
        lines.append(f"remedy: {r['remedy']['operator']} — "
                     f"{NO_STUCK_REMEDY_NOTE}")
    elif r.get("remedy"):
        lines.append(f"remedy: {r['remedy']['operator']} — mint via "
                     f"{r['remedy']['mint_cmd']}; a dispatch carrying "
                     f"`{r['remedy']['dispatch_marker']}` for a stuck claim "
                     f"is gate-admitted")
    rot = r.get("rotation_events")
    if rot:
        lines.append(f"rotation flags: {rot['count']} value-rotation "
                     f"event(s) — claims: {', '.join(rot['claims'])} "
                     "(re-hook-only dispatch REJECTED; carry "
                     "`rotation-experiment: rotation-characterization`)")
    fam = r.get("method_family_health") or {}
    tri = r.get("method_family_triage") or {}
    if fam.get("unavailable"):
        lines.append(f"family vocabulary: unavailable ({fam['unavailable']})")
    elif fam:
        dom = (fam.get("dominates_all") or {}).get("family") or "none"
        lines.append(
            f"family vocabulary: {fam.get('attributed_rows', 0)} attributed "
            f"row(s); never-fills {len(fam.get('never_fills') or [])}; "
            f"domination {dom}")
    cands = tri.get("promotion_candidates") or []
    if cands:
        top = cands[0]
        lines.append(
            f"family promotion candidate(s): {len(cands)} — top "
            f"other({top.get('detail')}) x{top.get('count')}")
    ch = r.get("churn") or {}
    if ch.get("facts_delta"):
        lines.append(f"facts grown:   +{ch['facts_delta']} (open D{ch.get('open_delta', 0):+d})")
    lines.append("")
    lines.append(f"action: {r['action']}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="kunglao-agent convergence health — is it actually converging?")
    parser.add_argument("workspace", nargs="?", default=None, help="workspace root")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--families", action="store_true",
        help="include the method-family vocabulary block (health signals + "
             "quarantine promotion candidates); opt-in so the per-dispatch "
             "subprocess caller pays no usage scan")
    args = parser.parse_args()

    workspace = _resolve_ws(args.workspace)
    ledger = _read_ledger(workspace)
    if not ledger:
        print(f"FAIL: no {LEDGER_NAME} under {workspace} (run convergence_check.py first)", file=sys.stderr)
        return EXIT_NO_DATA

    # #3: a crashed check must not exit 1 — the dispatch gate reads rc=1 as
    # STALLED and blocks dispatch, so an unexpected exception (corrupt ledger
    # row past what iter_jsonl skips, bad JSON shape, ...) would masquerade
    # as a stalled mission. Exit 4 (distinct from the 0/1/2/3 protocol);
    # consumer fails open on it. argparse + the no-ledger path stay outside.
    try:
        r = assess(ledger, ws=workspace)
        if args.families:
            r.update(family_vocabulary(workspace))
        if args.json:
            print(json.dumps(r, indent=2, ensure_ascii=False))
        else:
            print(_human(r))
    except Exception as exc:  # noqa: BLE001 — the crash IS the signal (exit 4)
        print(f"convergence_health crashed: {exc!r}", file=sys.stderr, flush=True)
        return EXIT_CRASHED
    return r["exit_code"]


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
