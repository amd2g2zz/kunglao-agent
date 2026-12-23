#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""completion_gate.py — code-owned completion gate (#55).

WHY: termination judgment has been pure LLM discretion — the 2026-08-11
session (#54's cleanest specimen) declared "task complete" with 6 items still
open and ZERO user sign-off, by self-inventing a "note-only (just record it)" tier and
"deferred" labels neither present in the user's instruction. #54 DETECTS the
fingerprints in the closing declaration; THIS module is the GATE that refuses
the session permission to end until a pre-registered task-oracle.yaml is
satisfied. "done" becomes a CODE verdict, not LLM discretion.

LAYERING — complementary to the three existing termination defenses:
  #43 (runtime drift, hooks/lib_kunglao.py single source) — per loop iteration; reads the
      ledger signature rotation; catches a SPINNING loop. Does not block.
  #44 (per-turn re-anchor, hooks/state_anchor.py) — PostToolUse(Agent); injects
      mechanical state each turn; cures context rot. Mirrored here for the
      activation + workspace-resolve + FAIL_OPEN structure. Does not block.
  #54 (declaration detector, scripts/premature_termination_detect.py) — scans
      the closing declaration text for 4 fingerprints; REPORT-ONLY (its
      design.md R2 scopes the Stop-hook block to #55). This gate CONSUMES
      #54's detect() output as an OPTIONAL reason-enhancement (design.md D4).
  #55 (THIS) — declaration-TIME GATE: reads task-oracle.yaml (the user's goal,
      pre-registered verbatim) + the open_items ledger and returns a verdict;
      the hooks/completion_gate.py Stop shim BLOCKS termination on non-zero.

judge(oracle, declaration_text=None) -> (exit_code, reason). Exit codes:
  0 = PASS (task_text present, zero unresolved open_items, zero unsigned defers)
  1 = incomplete items remaining (open_items not closed and not user-deferred)
  2 = unsigned defer (a deferral's authorized_by is not a recognized user —
      the #54 self-defer; decided by a MECHANICAL deny-list, not LLM judgment)
  3 = task_text missing (oracle is None / task_text empty — refuse self-anchor,
      the #54 F1 self-anchoring structural fix)
  4 = INTENT_UNMATCHED (#664: at the would-be-PASS point, ≥1 task_text anchor
      is absent from task_spec.yaml's primary_questions — the gate refuses
      PASS until the user's concern is owned by a PQ)

Precedence: exit 3 > exit 2 > exit 1 > exit 4 > exit 0 (intent check fires at
the would-be-PASS point; item-level defects and unsigned defers strictly
outrank it). #762 K1b adds a shim-face-only exit 5 (NOTES_DUE): the Stop hook
consults notes_due() AFTER judge() returns 0 — item-level verdicts are never
displaced by owed notes.

The gate reads ONLY the oracle dict (+ optional declaration text for #54
folding). No workspace state, no network. Heuristic + mechanical, never LLM.
"""
from __future__ import annotations



# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
import sys
_IMPORT_DEGRADED: list[str] = []
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
# #534: observability lifeline — module-level emit on load.
import kunglao_log  # noqa: E402

# #534: observability lifeline — module-level emit on load.
try:
    kunglao_log.emit(ws, actor="hook:completion_gate", action="write_blocked",
                              detail="module wired")
except NameError as exc:
    _IMPORT_DEGRADED.append(f"module: {type(exc).__name__}: {exc}")

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# Mechanical policy tables (no LLM judgment; table-driven, extensible)
# ---------------------------------------------------------------------------

# D3: the user-vs-agent discriminator. authorized_by.casefold() in this set ⇒
# agent self-signing ⇒ exit 2. The threat model is specifically the AGENT
# self-deferring (#54); we deny agent identifiers and accept everything else
# (a new user handle works without an allowlist edit).
AGENT_IDENTIFIERS = {
    "agent", "claude", "ai", "self", "assistant", "llm", "kong", "kunglao",
    "worker", "verifier", "orchestrator", "auto", "system", "bot", "me",
}

# D7: comprehensiveness keywords in task_text trigger zero-tolerance + a reason
# clause. CJK entries matched verbatim; ascii entries case-insensitive.
COMPREHENSIVE_KEYWORDS = [
    "全面", "comprehensive", "all", "every", "所有", "逐项", "exhaustive",
]
_COMPREHENSIVE_RE = re.compile(
    "|".join(re.escape(k) for k in COMPREHENSIVE_KEYWORDS), re.IGNORECASE,
)

# D7: self-invented tier terms in a defer reason. Under a comprehensive task,
# a defer carrying one of these is treated as self-invented (the #54 F2
# fingerprint applied to defer records) and pushed to exit 2 even if
# authorized_by looks user-like. A genuine user defer ("don't investigate", in the original Chinese 不用查) has none.
TIER_TERMS = [
    "备注级", "记录即可", "deferred", "defer", "low-priority", "low priority",
    "nice-to-have", "nice to have", "out-of-scope", "out of scope",
    "信息级", "参考级", "低优先级",
]
_TIER_RE = re.compile(
    "|".join(re.escape(t) for t in TIER_TERMS), re.IGNORECASE,
)

# Closure citation protocol (issue 233). EVERY closed_by (positive or
# negative closure — one uniform rule, no "negative-flavored" text
# classification) must cite a claim id. The grammar is mechanical: the
# register vocabulary (C-1, OC-2, F-100). The cited claim must be terminal
# (status_defs.TERMINAL) and, for scope standards:
#   path-scoped negative  = obstacle claim (origin: failure-obstacle) REFUTED;
#   task-scoped negative  = the DEFERRED standard (wake_condition +
#                           infeasible_ladder — the file_proposal markers).
# Verification reads claim-register.yaml under the oracle's workspace_path
# and is FAIL-CLOSED: no workspace / no register / unknown id = unverifiable
# = rejected (mirrors find_death_evidence).
CLAIM_ID_RE = re.compile(
    r"(?<![A-Za-z0-9-])([A-Za-z][A-Za-z0-9]*-[A-Za-z0-9]+)(?![A-Za-z0-9-])")

try:  # single source for the terminal vocabulary
    import status_defs as _status_defs
    _TERMINAL_STATUSES = set(_status_defs.TERMINAL)
except (ImportError, AttributeError, TypeError) as exc:
    warn("completion_gate_terminal_statuses",
         f"{type(exc).__name__}: {exc}")
    _TERMINAL_STATUSES = {"PROVEN", "VERIFIED", "NEGATIVE", "REFUTED",
                          "DEFERRED", "STALE", "SUPERSEDED", "DEAD"}


def _load_register_claims(ws_path) -> list | None:
    """claim-register.yaml claims under the oracle workspace; None when the
    register is absent/unreadable (unverifiable -> fail-closed)."""
    if not ws_path:
        return None
    p = Path(ws_path) / "claim-register.yaml"
    if not p.exists():
        return None
    try:
        reg = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError):
        return None
    if not isinstance(reg, dict):
        return None
    claims = reg.get("claims")
    return claims if isinstance(claims, list) else []


def _closure_defect(item: dict, claims: list | None) -> str | None:
    """Issue 233: return an INVALID_CLOSURE cause string for a closed item, or
    None when the citation is valid. `claims` None = no workspace/register
    available (unverifiable). Mechanical only: claim-id grammar + claim-state
    lookup — never text classification."""
    closed_by = str(item.get("closed_by", "") or "").strip()
    if not closed_by:
        return None  # empty = the pre-existing unresolved path, not a defect
    cited = CLAIM_ID_RE.findall(closed_by)
    if not cited:
        return f"closed_by={closed_by!r} — no claim id cited"
    if claims is None:
        return (f"closed_by={closed_by!r} — unverifiable citation: no "
                f"claim-register.yaml under workspace_path")
    by_id = {str(c.get("id")): c for c in claims if isinstance(c, dict)}
    for cid in cited:
        claim = by_id.get(cid)
        if claim is None:
            return (f"closed_by={closed_by!r} — unverifiable citation: "
                    f"claim {cid} not in claim-register.yaml")
        status = str(claim.get("status") or "").upper()
        if status not in _TERMINAL_STATUSES:
            return (f"closed_by={closed_by!r} — cited claim {cid} is "
                    f"{status or 'UNSET'} (not terminal)")
        origin = str(claim.get("origin") or "")
        if origin == "failure-obstacle" and status != "REFUTED":
            return (f"closed_by={closed_by!r} — obstacle claim {cid} must "
                    f"be REFUTED to license a path-scoped closure "
                    f"(got {status})")
        if status == "DEFERRED" and origin != "failure-obstacle":
            if (not str(claim.get("wake_condition") or "").strip()
                    or not str(claim.get("infeasible_ladder") or "").strip()):
                return (f"closed_by={closed_by!r} — DEFERRED claim {cid} "
                        f"lacks the task-scoped standard (wake_condition/"
                        f"infeasible_ladder missing)")
    return None


# ---------------------------------------------------------------------------
# #628: durable-note obligation (pending-queue face)
# ---------------------------------------------------------------------------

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
                warn("completion_gate_notes_scan",
                     f"{p.name}: {type(exc).__name__}: {exc}")
                continue
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        warn("completion_gate_notes_scan", f"{type(exc).__name__}: {exc}")
    return False


def notes_due(workspace: Path) -> list[str]:
    """#628: claim ids whose durable result note is still owed.

    Reads runs/notes-due.yaml (written by rollup Step 2.5, now mechanically
    swept by rollup --sweep-terminal, #762 K1a) and drops
    entries whose notes/<id>.md now exists. THE CONSUMER is real since #762
    K1b: hooks/completion_gate.py::process_event consults this at the
    would-be-PASS point and refuses closure (exit 5 NOTES_DUE) while
    obligations remain. Fail-open twice over: absent/corrupt queue → [], and
    malformed SHAPES degrade to no obligation (non-mapping root, non-list
    due, non-mapping entries carry no claim_id) — a legacy workspace must
    never be blocked on a file it does not have. judge() stays
    workspace-pure (judge-then-revise doctrine: nothing auto-writes the
    note; the queue only makes the obligation impossible to forget)."""
    due_path = Path(workspace) / "runs" / "notes-due.yaml"
    if not due_path.exists():
        return []
    try:
        data = yaml.safe_load(due_path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError):
        return []
    if not isinstance(data, dict):
        return []
    entries = data.get("due") or []
    if not isinstance(entries, list):
        return []
    notes_dir = Path(workspace) / "notes"
    owed = []
    for e in entries:
        cid = e.get("claim_id") if isinstance(e, dict) else None
        if not cid or _note_exists_for(notes_dir, cid):
            continue
        owed.append(cid)
    return owed


def settlements_pending_stop_block(workspace) -> int:
    """F2/K4 Stop interlock: when parked blind-settlement inputs await
    the settler, emit the loud block decision naming the claim(s) and
    the exact kunglao-settler dispatch action; returns the block exit
    code (0 = clear, -1 = read failed -> caller fails open). Double
    caged: no settlement machinery yields no pending and any exception
    degrades to -1 — a settlement read never deadlocks a session."""
    try:
        from hook_exit_codes import ExitCode as _ExitCode
        from rlvr import settlement_wire as _wire
        pending = _wire.pending_settlements(Path(workspace))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # FAIL_OPEN: never deadlock
        warn("stop_settlements_pending_read",
             f"{type(exc).__name__}: {exc}")
        return -1
    if not pending:
        return 0
    named = ", ".join(
        f"{p.get('claim')} ({p.get('path')})" for p in pending)
    first = pending[0]
    reason = (
        "SETTLEMENTS_PENDING: parked blind-settlement input(s) await "
        f"the settler — {named}; dispatch kunglao-settler (Agent) for "
        f"{first.get('claim')} reading {first.get('path')} "
        "(blind-settlement-input/1) to write "
        "runs/settlement-verdict-<claim>.json; settlement is mandatory "
        "for completion — an unsettled step never counts as done")
    warn("stop_settlements_pending", reason)
    print(json.dumps({"decision": "block", "reason": reason},
                     ensure_ascii=False))
    return int(_ExitCode.SETTLEMENTS_PENDING)


# ---------------------------------------------------------------------------
# User-vs-agent discrimination (D3)
# ---------------------------------------------------------------------------

def is_user_authorized(defer: dict) -> bool:
    """A deferral is user-authorized iff authorized_by is present, non-empty,
    NOT in the AGENT_IDENTIFIERS deny-list, AND (if a `source` field is
    present) it equals exactly 'user'. Mechanical, deterministic."""
    authorized_by = str(defer.get("authorized_by", "") or "").strip()
    if not authorized_by:
        return False
    if authorized_by.casefold() in AGENT_IDENTIFIERS:
        return False
    source = defer.get("source")
    if source is not None and str(source).strip().lower() != "user":
        return False  # source: agent (or anything other than user) ⇒ reject
    return True


# ---------------------------------------------------------------------------
# #664 intent-aware strategic stopping (D2-D4)
# ---------------------------------------------------------------------------

def _pq_coverage_text(task_spec: dict) -> str:
    """Build the search corpus from task_spec.primary_questions: every string
    field of every item (id, q/need/legacy one-key value, candidate text) gets
    joined into a lowercased newline string the anchor matcher greps.

    Schema-tolerant by design: the canonical {id, q} form, the legacy
    one-key {Q1: text} form, plain-string items, top-level mapping, and any
    nested dict of string candidates all contribute. An empty/None primary_
    questions yields "" (the intent check is skipped — D4).
    """
    raw = task_spec.get("primary_questions") if isinstance(task_spec, dict) else None
    if not raw:
        return ""
    parts: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                for k, v in item.items():
                    parts.append(str(k))
                    if isinstance(v, str):
                        parts.append(v)
                    elif isinstance(v, dict):
                        for vv in v.values():
                            if isinstance(vv, str):
                                parts.append(vv)
    elif isinstance(raw, dict):
        for k, v in raw.items():
            parts.append(str(k))
            if isinstance(v, str):
                parts.append(v)
    return "\n".join(parts)


def _intent_unmatched(oracle: dict, task_text: str) -> list[str]:
    """#664: when the oracle would otherwise PASS, extract content anchors
    from task_text (reusing #54 F1's _extract_anchors) and verify each is
    covered by some primary_question id/text. Returns the sorted list of
    unmatched anchor strings (empty list = all matched or check skipped).

    All paths fail open (D4): no workspace_path, no task_spec.yaml,
    malformed YAML, non-mapping task_spec, parser error, empty PQs, zero
    anchors, anchor-module import failure → [] (the check is skipped; the
    judge continues to its items-driven verdict).
    """
    if not isinstance(oracle, dict):
        return []
    ws_path = oracle.get("workspace_path")
    if not ws_path:
        return []  # D4: no workspace → skip
    ts_path = Path(ws_path) / "task_spec.yaml"
    if not ts_path.exists():
        return []  # D4: no task_spec → skip
    try:
        task_spec = yaml.safe_load(ts_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError, RecursionError) as exc:
        warn("intent_unmatched_task_spec",
             f"{type(exc).__name__}: {exc}")
        return []
    if not isinstance(task_spec, dict):
        return []  # D4: not a mapping → skip
    try:
        import convergence_check as cc
        questions, pq_err = cc._parse_primary_questions(task_spec)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("intent_unmatched_pq_parse",
             f"{type(exc).__name__}: {exc}")
        return []
    if pq_err or not questions:
        return []  # D4: malformed or empty PQs → skip
    try:
        import premature_termination_detect as ptd
        anchors = ptd._extract_anchors(task_text)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("intent_unmatched_anchor_extract",
             f"{type(exc).__name__}: {exc}")
        return []
    if not anchors:
        return []  # D4: zero anchors → skip
    coverage = _pq_coverage_text(task_spec).lower()
    if not coverage:
        return []  # D4: coverage was empty after extraction → skip
    return sorted(a for a in anchors if a.lower() not in coverage)


# ---------------------------------------------------------------------------
# The gate (pure function; the unit-testable core)
# ---------------------------------------------------------------------------

def judge(oracle, declaration_text=None) -> tuple[int, str]:
    """Judge task completion against a pre-registered task-oracle.

    Returns (exit_code, reason). exit_code in {0, 1, 2, 3} per the module
    docstring; precedence 3 > 2 > 1 > 0. `declaration_text` (the closing
    declaration) is OPTIONAL: when supplied and the gate has resolved to exit
    1, #54's detector is run and its fired fingerprint ids are folded into the
    reason (D4 — corroborating color; the declaration NEVER changes the code).
    """
    # --- exit 3: no anchor (refuse self-produced anchor — #54 F1) ---
    # #147: global contradiction recompute — the workspace, not the oracle,
    # is the authority (replay #2: a pre-filled oracle with zero open_items
    # PASSED while two PROVEN facts contradicted). Import guarded so judge
    # stays pure when there is no workspace context. A workspace without a
    # facts index has zero facts and cannot hold a contradiction.
    ws_path = oracle.get("workspace_path") if isinstance(oracle, dict) else None
    if ws_path:
        try:
            import fact_contradiction_gate as fcg
            from pathlib import Path as _P
            _ws = _P(ws_path)
            if (_ws / "facts" / "_INDEX.md").exists():
                conflicts = fcg.scan_conflicts(_ws / "facts" / "_INDEX.md", _ws / "facts")
                if conflicts:
                    pairs = "; ".join(f"{c['fact_a']} <-> {c['fact_b']}" for c in conflicts)
                    return (1, f"GLOBAL CONTRADICTION: same-topic PROVEN facts with "
                               f"differing conclusions: {pairs}")
        except Exception:  # noqa: BLE001 — FAIL_CLOSED on this path (#147)
            return (1, "GLOBAL CONTRADICTION check unavailable — refuse completion")
    if not isinstance(oracle, dict):
        return (3, "task_text missing: oracle is absent (None) — refuse "
                   "self-produced anchor (the #54 F1 self-anchoring failure)")
    task_text = str(oracle.get("task_text", "") or "").strip()
    if not task_text:
        return (3, "task_text missing/empty — refuse self-produced anchor "
                   "(the #54 F1 self-anchoring failure)")
    # #473 review HIGH-1: the init skeleton marker is NOT a task text. A
    # skeleton (task_text=pending-user-input-backfill + empty ledgers) must
    # keep the exit-3 refuse path alive — otherwise init pre-writing the
    # skeleton would silently turn the fail-closed gate into a fail-open
    # one for every run whose Phase-0 backfill was skipped.
    if task_text == "pending-user-input-backfill":
        return (3, "task_text is the init skeleton marker — Phase-0 backfill "
                   "pending, no user anchor to judge against (#473)")

    open_items = oracle.get("open_items") or []
    deferrals = oracle.get("deferrals") or []
    comprehensive = bool(_COMPREHENSIVE_RE.search(task_text))

    # --- resolve deferrals; collect unsigned / self-invented ---
    valid_deferred_ids: set[str] = set()
    unsigned_defers: list[dict] = []
    for defer in deferrals:
        if not isinstance(defer, dict):
            # #717: a bare string defer carries NO authorized_by — silently
            # skipping it (pre-#717 `continue`) let sample-incident-01 defer five
            # dynamic-leg items as plain strings and still PASS. A defer
            # without a signature is by definition an unsigned defer.
            unsigned_defers.append(
                {"item": str(defer), "authorized_by": "", "reason": str(defer)})
            continue
        item_id = str(defer.get("item", "") or "").strip()
        if not is_user_authorized(defer):
            unsigned_defers.append(defer)
            continue
        # user-authorized. Under a comprehensive task, a defer reason carrying
        # a self-invented tier term is treated as self-invented (#54 F2).
        if comprehensive and item_id:
            reason_text = str(defer.get("reason", "") or "")
            if _TIER_RE.search(reason_text):
                unsigned_defers.append(defer)
                continue
        if item_id:
            valid_deferred_ids.add(item_id)

    # --- exit 2: unsigned defer (precedence over exit 1 — the diagnostic signal) ---
    if unsigned_defers:
        parts = []
        for d in unsigned_defers:
            item = str(d.get("item", "?"))
            ab = str(d.get("authorized_by", ""))
            parts.append(f"{item} (authorized_by={ab!r})")
        label = ("agent self-signing rejected (the #54 self-defer)"
                 if any(not is_user_authorized(d) for d in unsigned_defers)
                 else "self-invented tier under comprehensive mandate")
        return (2, f"unsigned defer — {label}: " + "; ".join(parts))

    # --- exit 1: unresolved open items + invalid closure citations ---
    register_claims = _load_register_claims(ws_path) if ws_path else None
    unresolved: list[dict] = []
    invalid_closures: list[str] = []
    for item in open_items:
        if not isinstance(item, dict):
            # #717: a bare string item has no id/closed_by — pre-#717
            # `continue` made it INVISIBLE to the ledger, so sample-incident-01
            # listed five open OC items as plain strings and the gate
            # counted zero unresolved. An item that cannot be inspected
            # cannot be resolved: it stays open, blocking exit 0.
            unresolved.append(
                {"id": str(item)[:60], "closed_by": "", "detail": str(item)})
            continue
        item_id = str(item.get("id", "") or "").strip()
        if item.get("closed_by") and str(item.get("closed_by")).strip():
            # The closure citation protocol — one mechanical check for
            # positive AND negative closures (claim-id grammar + terminality
            # + scope standard, fail-closed). A defective citation does not
            # resolve the item.
            defect = _closure_defect(item, register_claims)
            if defect is None:
                continue  # valid citation — resolved by completion
            invalid_closures.append(f"{item_id or '?'} {defect}")
            continue
        if item_id and item_id in valid_deferred_ids:
            continue  # resolved by a user-signed defer
        unresolved.append(item)

    if unresolved or invalid_closures:
        ids = [str(it.get("id", "?")) for it in unresolved]
        comp_clause = ""
        if comprehensive:
            comp_clause = ("[全面/comprehensive mandate — zero-tolerance: "
                           "task demands exhaustive coverage; no item may be "
                           "re-tiered or deferred without user sign-off] ")
        reason = (comp_clause + f"{len(unresolved)} unresolved open item(s): "
                  + ", ".join(ids) if unresolved else comp_clause.rstrip())
        if unresolved and invalid_closures:
            reason += " | "
        if invalid_closures:
            reason += (f"INVALID_CLOSURE — {len(invalid_closures)} closure "
                       f"citation(s) rejected: " + "; ".join(invalid_closures))
        if not unresolved:
            reason = (f"INVALID_CLOSURE — {len(invalid_closures)} closure "
                      f"citation(s) rejected: " + "; ".join(invalid_closures))
        # D4: optional #54 fingerprint folding (declaration never changes the code)
        if declaration_text:
            try:
                import premature_termination_detect as pt
                report = pt.detect(declaration_text, task_text=task_text)
                if report.get("fired_count", 0) > 0:
                    fids = ", ".join(report.get("fired_ids", []))
                    reason += f" [declaration fingerprints: {fids}]"
            except (ImportError, OSError, ValueError, KeyError, TypeError,
                    AttributeError) as exc:  # detector optional; reason stays oracle-only
                warn("judge", f"{type(exc).__name__}: {exc}")
        return (1, reason)

    # --- exit 4: INTENT_UNMATCHED (#664 — after exit 1, before exit 0) ---
    # At the would-be-PASS point: every item closed, every defer user-signed.
    # Re-extract anchors from task_text and verify each is covered by some
    # primary_question id/text in task_spec.yaml (fail-open per D4).
    unmatched = _intent_unmatched(oracle, task_text)
    if unmatched:
        return (4, "INTENT_UNMATCHED: task_text anchors absent from "
                   "primary_questions: " + ", ".join(unmatched))

    # --- exit 0: PASS ---
    n_closed = sum(
        1 for it in open_items
        if isinstance(it, dict) and str(it.get("closed_by", "") or "").strip()
    )
    n_deferred = len(valid_deferred_ids)
    return (0, f"PASS: {len(open_items)} open_item(s) resolved "
              f"({n_closed} closed, {n_deferred} user-deferred)")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Code-owned completion gate (#55). Reads a task-oracle.yaml "
                    "and judges completion: 0 pass / 1 incomplete / 2 unsigned "
                    "defer / 3 task_text missing.",
    )
    parser.add_argument("oracle_file", help="path to a UTF-8 YAML task-oracle.yaml")
    parser.add_argument("--declaration-file", dest="declaration_file", default=None,
                        help="optional UTF-8 text of the closing declaration "
                             "(folds #54 fingerprints into the reason)")
    args = parser.parse_args(argv)

    oracle_path = Path(args.oracle_file)
    if not oracle_path.exists():
        msg = (f"oracle file missing: {args.oracle_file} — cannot judge "
               f"completion without a pre-registered anchor")
        print(json.dumps(
            {"exit_code": 3, "reason": msg, "oracle_file": args.oracle_file},
            ensure_ascii=False, indent=2))
        return 3

    try:
        oracle = yaml.safe_load(oracle_path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, OSError) as exc:
        msg = f"oracle file unreadable: {exc} — refuse self-produced anchor"
        print(json.dumps(
            {"exit_code": 3, "reason": msg, "oracle_file": args.oracle_file},
            ensure_ascii=False, indent=2))
        return 3

    declaration_text = None
    if args.declaration_file:
        try:
            declaration_text = Path(args.declaration_file).read_text(encoding="utf-8")
        except OSError:
            declaration_text = None  # optional — degrade to oracle-only

    code, reason = judge(oracle, declaration_text=declaration_text)
    out = {
        "exit_code": code,
        "reason": reason,
        "verdict": {0: "PASS", 1: "INCOMPLETE", 2: "UNSIGNED_DEFER",
                    3: "NO_ANCHOR", 4: "INTENT_UNMATCHED"}.get(code, "UNKNOWN"),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
