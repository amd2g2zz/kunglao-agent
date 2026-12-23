#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""convergence_check.py - the "should I dispatch right now?" decision (v1.9).

Companion to priority_ratio.py:
  priority_ratio.py  → "given I'm dispatching, WHICH claim is highest-value?"
  convergence_check  → "SHOULD I be dispatching at all, or am I converged / saturated / blocked?"

This exists because the #1 failure mode across 8 sessions / 6 workspaces was
notification-driven idling: the agent finished processing a worker result and
went idle with open claims + free slots, waiting to be poked. SKILL.md v1.9
makes convergence-driven dispatch the core behavior; this script is the
executable form of that check, so the agent has a concrete tool rather than
aspirational prose.

Decision matrix:
  open_claims>0 AND free_slots>0           → DISPATCH       (run priority_ratio.py, dispatch top)
  partial_facts>0 AND free_slots>0         → DISPATCH_VERIFIER
  open_claims>0 AND free_slots==0          → SATURATED      (poll workers, don't idle)
  open_claims==0 AND partial_facts==0      → CONVERGED      (loop done, write report)
  open_claims>0 AND all open are blocked   → BLOCKED        (escalate with specifics)
  non-empty malformed primary_questions    → INVALID        (escalate, target undefined)

Exit codes (machine-readable for hooks — consumer contract, see the
registry constant block for #99):
  0 = CONVERGED (nothing to do)
  1 = DISPATCH (open work + free slots)
  2 = DISPATCH_VERIFIER (partial facts need checking)
  3 = SATURATED (busy, poll)
  4 = BLOCKED (open work but all blocked — escalate); INVALID (bad task_spec) reuses this
     so hooks that accept returncodes 0–4 keep parsing the JSON decision.
  5 = PARK (#634: suspended on external gates — legal idle with wake_condition)
  64 = MISSING_WORKSPACE (#240: the resolved directory is NOT a kunglao
     workspace — missing claim-register.yaml and/or task_spec.yaml; the
     caller passed a wrong path or ran from a non-workspace cwd)
  65 = CRASHED (#99: the check itself crashed — stdout {"decision": "CRASHED"},
     traceback on stderr; never a decided state)
  66 = EMPTY_WORKSPACE (#306: emptiness-grade identity — both markers EXIST
     but carry an empty payload: task_spec with no live primary_questions
     and no oracle-anchor stamp + a claim register with zero claims. Init's
     anchor intake runs before every scaffold write, so a healthy workspace
     can never look like this; hard error, never a verdict)
  67 = VERSION_MISMATCH (0.1.6 sweep: the workspace format stamp is
     absent or != the executing skill version — older AND newer refuse;
     the transactional kunglao_upgrade is the only path forward)

Usage:
  python scripts/convergence_check.py <workspace>          # human-readable
  python scripts/convergence_check.py <workspace> --json   # machine-readable
#240: resolution is fail-closed — explicit arg wins, else the manifest
workspace_dir sibling, else cwd; the resolved directory must contain
claim-register.yaml AND task_spec.yaml, else the check hard-errors
("not a kunglao workspace", exit 64) instead of ever emitting a verdict.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

import yaml

from status_defs import TERMINAL, IN_PROGRESS_STATUSES, PARTIAL_STATUSES, SUSPENDED, LEDGER_FORMAT
from _hooks_path import load_hooks_lib  # #863 Family B: loader delegation (#671 authority)
# RETRACTED lives in retract_claim.py (retraction domain owner, #331):
# status_defs.TERMINAL is frozen for this change. TERMINAL_WITH_RETRACTED is
# the dispatch-facing terminal set; RETRACTED is a withdrawn verdict, NOT an
# open claim and NOT an orphan (a retracted claim answers no question by design).
from retract_claim import RETRACTED, TERMINAL_WITH_RETRACTED
# #11: worker-death records + artifact snapshot — the resume signal for
# workers that are GONE (silent > DEAD_WORKER_MINUTES, liveness_policy).
# Consumed inside _act_stuck_workers so the dead band rides the existing
# STUCK_WORKERS_PRESENT path (no parallel detector, no second scan pass).
import worker_death as _worker_death
from liveness_policy import DEAD_WORKER_MINUTES as _DEAD_WORKER_MINUTES
# #342: the VERIFY_STALE threshold (single source, liveness_policy #597) +
# the tick interval that converts wall-clock age into the tick unit.
from liveness_policy import (  # noqa: F401 — re-exported for the #342 face
    TICK_INTERVAL_DEFAULT_MIN as _TICK_INTERVAL_MIN,
    VERIFY_STALE_TICKS as _VERIFY_STALE_TICKS_DEFAULT)
# #147: the Phase-0 goal operationalization validator (#128). Its declared
# `generalization` bit is the coverage contract the DRAIN oracle face
# enforces — convergence requires DECLARED oracle coverage.
import goal_operationalization as _goal_op
# The controlled-variable I/O equivalence oracle. Its declared faces
# (`reproduction: true` on a primary question, `replay_evidence:` on a
# claim) arm the verdict face — a reproduction question is not answerable
# by PROVEN status alone, only by matched controlled-comparison pairs.
import replay_equivalence as _replay_eq
# #863 Family C: workspace resolution is single-sourced in ws_layout (this
# module used to be the ONLY manifest-aware copy — now every consumer is).
from ws_layout import resolve_quiet as _resolve_ws

WORKER_CAP = 3

# #240: workspace identity markers. A resolved directory is a kunglao
# workspace only when BOTH exist — the register alone let a stray empty
# register (skill dir, stale sibling) resolve via the else-$PWD fallback
# and degenerate into a WRONG CONVERGED (missing task_spec face -> zero
# primary_questions -> every DRAIN gate silent). task_spec.yaml is init's
# first artifact (needs-first intake), so its absence means the directory
# was never a workspace.
WORKSPACE_MARKERS = ("claim-register.yaml", "task_spec.yaml")

# Exit codes — CONSUMER CONTRACT (#99). The registry itself moved to
# scripts/contracts.py (#102: producers and consumers kept re-stating the
# same bytes in separate comments — the root cause of the #102 drift
# family). This module imports its face; the names below ARE the registry
# values (single definition in contracts.py; the human-facing copy stays
# skills/kunglao-agent/SKILL.md's decision table). The #99 rationale for
# EXIT_CRASHED=65 (64 taken by MISSING_WORKSPACE; a crash must never share
# EXIT_DISPATCH's byte — stdout {"decision": "CRASHED"}, stderr traceback)
# lives with the definition.
from contracts import (EXIT_BLOCKED, EXIT_CONVERGED, EXIT_CRASHED,  # noqa: E402
                       EXIT_DISPATCH, EXIT_EMPTY_WORKSPACE,
                       EXIT_MISSING_WORKSPACE, EXIT_PARK,
                       EXIT_SATURATED, EXIT_VERIFY,
                       EXIT_VERSION_MISMATCH)


from harness_common import utc_now  # #863 Family F: single source (was a local def)
import oracle_anchors  # noqa: E402  # #306: the intake stamp vocabulary (task_spec anchors)
from kunglao_log import warn
from ws_yaml import canonical_dump as _canonical_dump  # #524 AD2  # canonical warn: ONE implementation (process-wide dedupe + ledger face)


# #103 exception tiering: the exception family a JUDGMENT-INPUT reader
# (gate / discriminator / settlement input) may degrade on — IO, parse,
# and data-shape errors from operator-editable files. Anything outside
# this tuple is a programming error and must SURFACE (upstream it becomes
# a conservative BLOCKED with an `error` field), not be eaten by a blanket
# `except Exception` that silently turns a broken input into a pass.
_GATE_INPUT_EXC = (AttributeError, ImportError, KeyError, OSError,
                   TypeError, ValueError, yaml.YAMLError)


def _load_yaml(p: Path):
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def _load_worker_lib():
    """hooks/lib_kunglao.py — THE worker-liveness protocol owner (#444).

    Parsing of runs/worker-status-*.md (last ``status:`` token wins), the
    .wt-* worktree scan targets, and the W-15 done-artifact check live only
    there; this module is a consumer. By-path under the unique name
    ``lib_kunglao_hooks`` (the external_kicker.should_kick /
    state_anchor._load_drift_lib precedent): bare ``import lib_kunglao`` is
    ambiguous under pytest (pythonpath = . hooks scripts — hooks first)
    because the drift lib (hooks/lib_kunglao.py) shares the name. All
    scripts-side consumers use the SAME name, so one process shares one
    module instance.

    Load failure raises instead of falling back to a local copy — a silent
    fallback would resurrect the exact double-representation this change
    removes (#444 AC-1). hooks/ and scripts/ ship together in one skill
    install; a missing file means a broken install, not a degraded mode.

    #863 Family B: the by-path prologue collapsed into the canonical loader
    (hooks/_path_hygiene.load_hooks_lib, via scripts/_hooks_path) — the
    loud-missing guard stays HERE (its message is part of the contract).
    """
    path = Path(__file__).resolve().parent.parent / "hooks" / "lib_kunglao.py"
    if not path.exists():
        raise RuntimeError(
            f"worker-liveness protocol missing: {path} — hooks/ and scripts/ "
            "ship together; reinstall the kunglao-agent skill")
    return load_hooks_lib()


def _scan_workers(workspace: Path):
    """(active, stuck, done_artifact_violations) via the canonical protocol.

    One iter_worker_states pass feeds both aggregates (single read per status
    file). Semantics unchanged from the pre-#444 inline scan: active = last
    status token is in-progress; stuck = active + older than
    lib.STUCK_MINUTES; v1.9.13 worktree isolation (.wt-*/ with
    .kunglao-worktree marker) included. NEW: W-15 done-artifact violations
    (design #444 D3 — diagnostic only, never a decision branch).
    """
    lib = _load_worker_lib()
    states = lib.iter_worker_states(workspace)
    active, stuck = lib.scan_active_workers(workspace, states)
    return active, stuck, lib.scan_done_artifact_violations(workspace, states)


def _open_claims(reg: dict):
    """Return claims that are non-terminal (need work).

    RETRACTED is terminal (#331): a withdrawn claim needs no work and must
    never be re-dispatched."""
    out = []
    for c in (reg.get("claims") or []):
        status = (c.get("status") or "UNKNOWN").upper()
        if status in SUSPENDED:
            continue  # #634: PARK = suspended on external gate, not frontier work
        if status not in TERMINAL_WITH_RETRACTED and status not in IN_PROGRESS_STATUSES:
            out.append({"id": c.get("id"), "status": status, "blocked": bool(c.get("blocked"))})
    return out


def _fact_verification_owed(workspace: Path, fact_id: str) -> bool:
    """#500: read the fact file's own verification state (schema layer).

    True when verification is owed; False only on an explicit NOT-owed
    value: `passes`, or a date-shaped value (the migrated/verified-at
    form). Everything else — pending/partial, `fails`/`stale` (note-layer
    vocabulary workers demonstrably cross-copy), typos, a missing
    `verified:` field, or an unreadable/missing file — is owed: an
    unknown verification state never silently vanishes from the partial
    count (fail-closed). The search is bounded to the frontmatter block
    (the module's own discipline: never parse stray body text).
    """
    path = workspace / "facts" / f"{fact_id}.md"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    head = text.split("---", 2)[1] if text.startswith("---") else text[:2000]
    m = _FACT_FM_VERIFIED_RE.search(head)
    if m is None:
        return True
    value = str(m.group(1)).strip().lower()
    if value in ("", "pending", "partial", "fails", "stale"):
        return True
    return not (value == "passes" or _DATE_VALUE_RE.match(value) is not None)


# #505: digit-anchored form of index_schema.FACT_ID_RE (the schema
# grammar ^F[0-9A-Za-z-]+$ is too loose for content-based recovery —
# it also matches prose like "Facts"; the digit anchor keeps
# F001 / F001-alpha / F002(...) findable without false positives)
_FACT_ID_RE_505 = re.compile(r"^(F\d{3}[0-9A-Za-z-]*)(\s*\(.*\))?$")

#: the closed status vocabulary both layers write into the column —
#: the #500 bridge set plus the remaining schema statuses, so a row's
#: status token is findable under either layer's vocabulary.
_ALL_ROW_STATUSES = frozenset(PARTIAL_STATUSES) | {
    "INFERRED", "OPEN", "PROVEN", "NEGATIVE", "REFUTED", "DEFERRED",
    "VERIFIED", "STAMP",
}


def _row_fact_and_status(parts: list[str]) -> tuple[str | None, str | None]:
    """#505: recover (fact_id, status) from an index row by CONTENT.

    Workers hand-write rows in at least three shapes (canonical 4-col,
    leading-pipe 5-col markdown, ids with parenthetical suffixes) — a
    position-based read (parts[1]) mistook the fact-id column for the
    status under the leading-pipe shape (round-8B field evidence). The
    id token matches F<NNN> with an optional (...) suffix; the status
    token is the first non-id token containing a known status word
    (exact match preferred; a substring match covers annotated PARTIAL-
    family cells — the downstream INFERRED comparison stays exact, so
    an annotated INFERRED cell parses but does not enter the INFERRED
    branch; the sanctioned single writer emits bare statuses).
    """
    fid = None
    status = None
    for tok in parts:
        m = _FACT_ID_RE_505.match(tok)
        if fid is None and m:
            fid = m.group(1)
            continue
        if tok.upper() in _ALL_ROW_STATUSES:
            status = tok
            break
    if status is None:
        for tok in parts:
            if _FACT_ID_RE_505.match(tok):
                continue
            up = tok.upper()
            if any(s in up for s in _ALL_ROW_STATUSES):
                status = tok
                break
    return fid, status


#: #510: claim-terminal statuses — a fact of a terminal claim owes no
#: independent verification (the register is authoritative, state-mapping
#: §1; the claim-level gate already demanded note + red-team).
_TERMINAL_CLAIM_STATUSES = frozenset({"PROVEN", "REFUTED", "NEGATIVE"})


def _terminal_claims(workspace: Path) -> set:
    """#510: ids of claims whose register status is terminal. Fail-open:
    an unreadable register yields the empty set (the fact-level
## partial signal stands unchanged)."""
    try:
        import yaml as _yaml
        reg = workspace / "claim-register.yaml"
        doc = _yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    except (ImportError, OSError, ValueError, yaml.YAMLError) as exc:  # fail-open at the seam
        warn("terminal_claims", f"{type(exc).__name__}: {exc}")
        return set()
    out = set()
    for c in doc.get("claims") or []:
        if str(c.get("status", "")).upper() in _TERMINAL_CLAIM_STATUSES:
            cid = str(c.get("id") or "").strip()
            if cid:
                out.add(cid)
    return out


def _partial_facts(workspace: Path):
    """Count facts needing verification from facts/_INDEX.md.

    #500 vocabulary bridge: the index status column is workflow-layer by
    contract (state-mapping.md §2 — PARTIALLY-VERIFIED etc.), but workers
    have been observed copying the schema-layer status (INFERRED) into it
    (round-8A field evidence). Both shapes count: a row is partial when its
    workflow status matches PARTIAL_STATUSES, OR when the row says INFERRED
    and the fact file still owes verification. Verified facts (passes)
    never count, under either vocabulary.

    #505 row-shape bridge: the row is parsed by CONTENT (the id token and
    the status token are found, not assumed by position), so the observed
    leading-pipe/extra-column/parenthetical-id shapes read identically to
    the canonical `F<id> | <status> | <claim> | <conclusion>` row.
    """
    idx = workspace / "facts" / "_INDEX.md"
    if not idx.exists():
        return []
    # #510: the register is authoritative — facts of terminal claims
    # (PROVEN/REFUTED/NEGATIVE) owe no independent verification
    terminal = _terminal_claims(workspace)
    partial = []
    for line in idx.read_text(encoding="utf-8", errors="replace").splitlines():
        # Format per SKILL.md: F<id> | <status> | <claim_id> | <conclusion>
        if "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            continue
        fid, status_tok = _row_fact_and_status(parts)
        if fid is None or status_tok is None:
            continue
        claim = next((q for q in parts
                      if re.fullmatch(r"C-\d{1,4}[a-z]?", q)), None)
        if claim is not None and claim in terminal:
            continue
        status = status_tok.upper()
        if any(s in status for s in PARTIAL_STATUSES):
            partial.append({"fact": fid, "status": status_tok})
        elif status == "INFERRED" and _fact_verification_owed(
                workspace, fid):
            partial.append({"fact": fid, "status": status_tok})
    return partial


# ---- #342: partial-fact age (the VERIFY_STALE + verify_backlog source) ----

_FACT_FM_CREATED_RE = re.compile(r"^created:\s*([^\n]+)", re.M)
_FACT_FM_VERIFIED_RE = re.compile(r"^verified:\s*([^\n]+)", re.M)
# a verified-at date value (migrated/verified-at form): not owed
_DATE_VALUE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _verify_stale_ticks() -> float:
    """#342 threshold: the declared switch, default from liveness_policy."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    return runtime_switches.get_float("KUNGLAO_VERIFY_STALE_TICKS")


def _effective_stale_ticks(workspace: Path) -> float:
    """The policy threshold under the refutation fold's cadence
    multiplier: the leaf's rate-derived multiplier (bounded [1, MULT_MAX]
    by construction) DIVIDES the threshold, so a refutation-heavy
    signature goes stale sooner — data-driven density, never a new gate
    and never a clamp. A read outside the multiplier's producible domain
    (or any leaf failure) fails open to the exact policy threshold."""
    base = _verify_stale_ticks()
    try:
        from rlvr import refutation_fold
        mult = float(refutation_fold.cadence_multiplier(workspace))
    except _GATE_INPUT_EXC:
        return base
    if mult < 1.0 or mult > refutation_fold.MULT_MAX \
            or mult != mult or mult == float("inf"):
        return base  # not a producible multiplier: refuse, don't clamp
    return base / mult


def _parse_fact_anchor(raw: str) -> datetime | None:
    """Parse one frontmatter date into a naive-UTC datetime (None if not).

    The template contract is an ISO DATE (`created: 2026-08-13`, field 5 of
    the 12 mandatory fields); a full ISO datetime is accepted too. Naive
    values are read as UTC (the template carries no zone); a trailing Z is
    normalized for the 3.10 floor. Date granularity reads CONSERVATIVELY
    stale (a fact is at most ~one day older than its written date says)."""
    text = raw.strip().strip("'\"")
    if not text or text.lower() == "pending":
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _fact_file_for(workspace: Path, fact_id: str) -> Path | None:
    """Locate the fact file behind an _INDEX row id. Rows carry either the
    bare `F<NNN>` or the full `<FNNN>-<slug>` id; exact path first, then the
    prefix glob (bounded: one directory, ids are unique per the schema)."""
    fdir = workspace / "facts"
    direct = fdir / f"{fact_id}.md"
    if direct.is_file():
        return direct
    for p in sorted(fdir.glob(f"{fact_id}*.md")):
        return p
    return None


def partial_fact_ages(workspace: Path, partials: list | None = None,
                      ticks: float | None = None,
                      now: datetime | None = None) -> list[dict]:
    """#342: age (in heartbeat ticks) of every PARTIAL fact.

    THE single age reader for both #342 consumers — the VERIFY_STALE event
    (this module) and the verify_backlog tick face
    (scripts/verify_backlog_face.py) — so the cadence cannot drift.

    Age field choice (the issue's "frontmatter created, or last verify
    attempt — pick the field that exists"): the anchor is
    max(frontmatter `created`, frontmatter `verified`). `created` is one of
    the 12 MANDATORY schema fields (guaranteed present); `verified` is the
    kunglao extension "date of last L1 pass" (`pending` when none) — it
    resets the staleness clock so a recently L1-verified partial is not
    re-forced through the verifier.

    Fail-open: a missing/unreadable/unparseable fact yields age_ticks=None
    and stale=False (a fact whose age cannot be read never forces
    verification); a future-dated frontmatter clamps to age 0 (clock-skew
    tolerant). `ticks` defaults to liveness_policy.VERIFY_STALE_TICKS with
    the KUNGLAO_VERIFY_STALE_TICKS env override; `exceeds N` is strict.
    """
    if partials is None:
        partials = _partial_facts(workspace)
    # the cadence read point: an explicit ticks argument bypasses the
    # fold entirely (the determinism wall for existing pins and callers
    # that own their threshold); the default path reads the effective
    # (multiplied) threshold so every consumer shares one density.
    threshold = ticks if ticks is not None \
        else _effective_stale_ticks(workspace)
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    tick_seconds = _TICK_INTERVAL_MIN * 60
    rows: list[dict] = []
    for entry in partials:
        row = {"fact": entry["fact"], "status": entry["status"],
               "age_ticks": None, "stale": False}
        path = _fact_file_for(workspace, str(entry["fact"]))
        head = ""
        if path is not None:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:  # narrowed, #103 posture
                text = ""
            # frontmatter only: a file without the --- block has no readable
            # dates and stays fail-open (never parses stray body text)
            if text.startswith("---") and text.count("---") >= 2:
                head = text.split("---", 2)[1]
            anchors = [d for d in (
                _parse_fact_anchor(m.group(1))
                for m in (_FACT_FM_CREATED_RE.search(head),
                          _FACT_FM_VERIFIED_RE.search(head))
                if m is not None) if d is not None]
            if anchors:
                age_seconds = max(0.0, (now - max(anchors)).total_seconds())
                row["age_ticks"] = round(age_seconds / tick_seconds, 1)
                row["stale"] = row["age_ticks"] > threshold
        rows.append(row)
    return rows


def _active_blockers(workspace: Path):
    """Return active blocker ids from blockers/*.md (excluding INVALIDATED).

    README.md is the #538 carrier stub, never a blocker record — skip it
    explicitly (the old code only skipped it by accident: the stub text
    happens to contain the word "INVALIDATED")."""
    bdir = workspace / "blockers"
    if not bdir.exists():
        return []
    out = []
    for p in bdir.glob("*.md"):
        if p.name == "README.md":
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if "INVALIDATED" in text.upper():
            continue
        out.append(p.stem)
    return out


def _count_facts(workspace: Path) -> int:
    """Total facts on disk (the churn input — facts growing while open claims
    hold; convergence_health reports it as information, never as a verdict).

    Real workspaces name facts `F001-<slug>.md` (NO hyphen after F — e.g.
    F001-chemistry-as-mapassign-literal.md) while test workspaces use
    `F-001-*.md`; both conventions are counted."""
    fdir = workspace / "facts"
    if not fdir.exists():
        return 0
    return sum(1 for p in fdir.glob("F*.md")
               if p.is_file() and p.name.upper().startswith("F"))


LEDGER_NAME = ".convergence_ledger.jsonl"

# STAMP = claimed-but-unverified (from blind_gate.py M1). These are NOT PROVEN.
NON_PROVEN_ANSWER = {"STAMP", "UNVERIFIED"}


def _orphan_terminal_claims(reg: dict, primary_question_ids: set | None = None) -> list:
    """Find terminal claims that have no answers_question linking to a primary_question.

    An orphan = a claim in TERMINAL status with no `answers_question` field.
    Only checked when primary_questions exist (if the workspace doesn't use
    the primary_questions feature, all claims are inherently question-less
    and that's fine).

    Returns list of {"id": ..., "status": ...} dicts for orphan terminal claims.

    RETRACTED claims are excluded: a withdrawn claim answers no question by
    design (#331) — flagging it as an orphan would BLOCK convergence on
    claims the orchestrator already removed from the delivered set.
    """
    if primary_question_ids is not None and not primary_question_ids:
        # Workspace has primary_questions: [] (feature not used) — skip orphan check
        return []
    out = []
    for c in (reg.get("claims") or []):
        status = (c.get("status") or "UNKNOWN").upper()
        if status not in TERMINAL or status == RETRACTED:
            continue
        # scaffold seeds (init's lane/type/material decisions) are
        # question-less BY DESIGN — closed PROVEN at birth, before the
        # operator's questions exist. matrix4b: they must not hold
        # CONVERGED hostage on finished work.
        if str(c.get("claim_class") or "").lower() == "scaffold":
            continue
        aq = c.get("answers_question")
        if not aq:
            out.append({"id": c.get("id"), "status": status})
    return out


def _reproduction_face(workspace: Path | None, claims: list,
                       qid: str, repro_qids: set[str]) -> tuple[bool, str]:
    """Can a declared-reproduction question be answered? One PROVEN
    answering claim must carry a valid controlled-comparison artifact
    (evidence/replay-*.json) with >=1 matched pair.

    Fail-closed: no workspace to read evidence from -> (False, named
    reason); face-checker degradation (unreadable task_spec, corrupt
    artifact) -> (False, the cause)."""
    if workspace is None:
        return False, (
            f"{_replay_eq.NO_RUN_NOT_EVIDENCE}; the artifact face could "
            f"not be checked (no workspace available) — fail closed")
    reasons: list[str] = []
    for c in claims:
        if c.get("answers_question") != qid:
            continue
        if str(c.get("status") or "").upper() != "PROVEN":
            continue
        try:
            ok, reason = _replay_eq.equivalence_verdict(
                workspace, c, repro_qids=repro_qids)
        except _GATE_INPUT_EXC as exc:
            reasons.append(f"face check unavailable ({exc})")
            continue
        if ok:
            return True, ""
        reasons.append(reason)
    return False, (reasons[0] if reasons else
                   f"{_replay_eq.NO_RUN_NOT_EVIDENCE}")


def _unverified_primary_questions(reg: dict, task_spec: dict,
                                  workspace: Path | None = None) -> list:
    """Find primary_questions that have NO answering claim.

    A primary_question is "verified" when a claim with
    answers_question == q.id has a terminal status appropriate to the
    question's need:
      - model_selection / protocol_description: status == PROVEN
        (BLIND-verified per M1).
      - yes_no_with_evidence: any terminal status answering the
        yes/no question (PROVEN / VERIFIED / NEGATIVE / REFUTED).
    STAMP, UNVERIFIED, PARTIAL etc. do NOT satisfy.

    Verdict face: a question that DECLARES the reproduction
    predicate (`reproduction: true`) is additionally NOT satisfiable by
    status alone — a PROVEN answering claim must carry a valid controlled-
    comparison artifact with matched pairs, or the question is unverified
    with the refusal reason NAMED ("ran without error" is not evidence of
    equivalence). Questions without the declared bit are untouched.

    Returns list of {"question": q_id, "answering_claims": [...],
    "reason": str (reproduction face only)} dicts.
    """
    pqs, _ = _parse_primary_questions(task_spec)
    if not pqs:
        return []

    # Map question id -> need (single canonical parse, issue #77)
    question_need = dict(pqs)
    repro_qids = _replay_eq.declared_reproduction_qids(task_spec)

    claims = reg.get("claims") or []
    unverified = []
    for qid, need in question_need.items():
        answering = [
            {"id": c.get("id"), "status": (c.get("status") or "UNKNOWN").upper()}
            for c in claims
            if c.get("answers_question") == qid
        ]
        if need == "yes_no_with_evidence":
            terminal_ok = {"PROVEN", "VERIFIED", "NEGATIVE", "REFUTED"}
            satisfied = any(a["status"] in terminal_ok for a in answering)
        else:
            satisfied = any(a["status"] == "PROVEN" for a in answering)
        if satisfied and qid in repro_qids:
            face_ok, reason = _reproduction_face(workspace, claims, qid,
                                                 repro_qids)
            if not face_ok:
                unverified.append({"question": qid,
                                   "answering_claims": answering,
                                   "reason": reason})
                continue
        if not satisfied:
            unverified.append({"question": qid, "answering_claims": answering})
    return unverified


def _note_layer_gaps(workspace: Path, pq_ids: set, reg: dict) -> list:
    """DESIGN §8 C0 note-layer gate: every primary_question needs a note with
    verify_status=passes whose claim_id answers that question.

    Link chain: note.claim_id -> claim.answers_question -> q_id
    (notes carry no direct answers_question field; the link is via the claim).

    Returns pq_ids lacking such a note. Skip (return []) when notes/ is absent
    or no primary_questions are defined (feature unused -> no regression)."""
    if not pq_ids or not (workspace / "notes").exists():
        return []
    import re as _re
    claim_answers = {}
    for c in (reg.get("claims") or []):
        cid = c.get("id")
        aq = c.get("answers_question")
        # #331: a RETRACTED claim no longer answers its question — a
        # passes-note on it must not satisfy the note-layer gate.
        if cid and aq and (c.get("status") or "").upper() != RETRACTED:
            claim_answers[str(cid).strip()] = str(aq).strip()
    answered = set()
    for p in (workspace / "notes").glob("*.md"):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not text.lstrip().startswith("---"):
            continue
        parts = text.split("---", 2)
        if len(parts) < 3:
            continue
        fm = parts[1]
        vs = _re.search(r"^verify_status:\s*(\S+)", fm, _re.M)
        cid_m = _re.search(r"^claim_id:\s*([^\n]+)", fm, _re.M)
        if not (vs and cid_m):
            continue
        if vs.group(1).strip().lower() != "passes":
            continue
        cid = cid_m.group(1).strip().strip("[]").split(",")[0].strip()
        qid = claim_answers.get(cid)
        if qid:
            answered.add(qid)
    return [q for q in pq_ids if q not in answered]


def _load_task_spec(workspace: Path) -> dict:
    """Load task_spec.yaml for primary_questions. Returns {} if missing."""
    return _load_yaml(workspace / "task_spec.yaml")


# #108: the oracle acceptance face. The runner's red/green verdict is the
# system's only reward signal (posteriors.py); before this file the oracle
# appeared ZERO times in the judgment chain — the loop could mark every
# claim PROVEN while the runner was all red.
ORACLE_STATUS_REL = ("runs", "oracle-status.json")
# where the runner reads its case files (oracle_runner.CASES_REL)
ORACLE_CASES_REL = ("oracle", "cases")


def _load_oracle_status(workspace: Path) -> dict:
    """Read the oracle runner's verdict file (#108 synthetic convention).

    Returns {"cases": [...], "low_discriminativity": [...], "error": None}
    where each case record is {id, status: pass|fail|pending,
    pending_entries, instrumented}.

    Fail-open/closed split:
      - file ABSENT -> empty face + no error: the oracle face is optional,
        legacy workspaces (no runner yet) converge untouched;
      - file PRESENT but unreadable/malformed -> error set: the caller
        BLOCKS with the cause (fail-closed, the contradiction-gate
        precedent — a corrupt verdict file cannot silently re-enable
        CONVERGED). Unknown status values normalize to "pending" (the
        conservative member of the triad).

    #147 revocation: the absent-file fail-open above is REVOKED at the
    gate for workspaces under the coverage contract — a declared
    required/unknown generalization turns the absent/armed-empty face into
    a BLOCK (see _load_goal_op + _DecideInputs.coverage_blocks). The
    untouched behavior now applies ONLY to true-legacy workspaces (no
    goal-operationalization.yaml AND no task-oracle.yaml).
    """
    path = workspace.joinpath(*ORACLE_STATUS_REL)
    if not path.exists():
        return {"cases": [], "low_discriminativity": [], "error": None}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        cases_raw = doc.get("cases")
        if not isinstance(cases_raw, dict):
            raise ValueError("top-level `cases` is not a mapping")
        cases = []
        for cid, raw in cases_raw.items():
            if not isinstance(raw, dict):
                raise ValueError(f"case {cid!r}: payload is not a mapping")
            status = str(raw.get("status") or "pending").lower()
            if status not in ("pass", "fail", "pending"):
                status = "pending"
            cases.append({
                "id": str(cid),
                "status": status,
                "pending_entries": int(raw.get("pending_entries") or 0),
                "instrumented": bool(raw.get("instrumented")),
            })
        low = doc.get("low_discriminativity")
        low = [str(x) for x in low] if isinstance(low, list) else []
    except (OSError, TypeError, ValueError) as exc:
        return {"cases": [], "low_discriminativity": [],
                "error": f"{type(exc).__name__}: {exc}"}
    return {"cases": cases, "low_discriminativity": low, "error": None}


# #147 declared oracle coverage: the Phase-0 declaration files. The
# goal-operationalization.yaml `generalization` bit (#128) is the coverage
# contract; task-oracle.yaml (#473, the verbatim task the gate marks
# registered) is the marker that a workspace OWES that contract — a
# workspace carrying neither predates it entirely (true legacy) and keeps
# the pre-#147 untouched behavior.
GOAL_OP_NAME = "goal-operationalization.yaml"
TASK_ORACLE_NAME = "task-oracle.yaml"

# The two named block reasons (issue text, quoted verbatim in the action).
COVERAGE_UNDECLARED = (
    "verification requirements undeclared — complete the Phase-0 "
    "operationalization")
COVERAGE_MISSING = (
    "verification declared required but no oracle coverage delivered")


def _load_goal_op(workspace: Path) -> dict:
    """Classify the workspace's declared-coverage contract (#147).

    Returns {"present", "valid", "legacy", "generalization", "declared_ts",
    "post_dispatch", "errors", "error"}:
      - legacy=True: neither contract file exists (pre-#473 workspace) —
        the coverage gate stays silent, #108 behavior untouched;
      - present=False (and task-oracle.yaml registered): the workspace owes
        the Phase-0 operationalization and does not have it — undeclared;
      - present + load/validate failure (unreadable, schema mismatch,
        undeclared bit — GoalOpError walls) or validator errors (incl. the
        R4 unstamped face): invalid — fail-closed with the cause;
      - valid: carries the declared bit + the R4 timestamp.

    Loud-rejection domain (#103 tiering): GoalOpError is a ValueError, so
    the _GATE_INPUT_EXC net below catches IO/parse/shape degradation; the
    classification treats every degradation as INVALID (fail-closed), the
    same posture as the contradiction scan.
    """
    op_path = workspace / GOAL_OP_NAME
    legacy = not op_path.exists() and not (workspace / TASK_ORACLE_NAME).exists()
    if legacy:
        return {"present": False, "valid": True, "legacy": True,
                "generalization": None, "declared_ts": "",
                "post_dispatch": False, "errors": [], "error": None}
    if not op_path.exists():
        return {"present": False, "valid": False, "legacy": False,
                "generalization": None, "declared_ts": "",
                "post_dispatch": False, "errors": [], "error": None}
    try:
        doc = _goal_op.load(op_path)
        report = _goal_op.validate(doc)
    except _goal_op.GoalOpError as exc:
        return {"present": True, "valid": False, "legacy": False,
                "generalization": None, "declared_ts": "",
                "post_dispatch": False, "errors": [],
                "error": f"{type(exc).__name__}: {exc}"}
    except _GATE_INPUT_EXC as exc:  # defensive net — load/validate raise GoalOpError
        return {"present": True, "valid": False, "legacy": False,
                "generalization": None, "declared_ts": "",
                "post_dispatch": False, "errors": [],
                "error": f"{type(exc).__name__}: {exc}"}
    errors = [str(e) for e in report["errors"]]
    return {"present": True, "valid": not errors, "legacy": False,
            "generalization": report["generalization"],
            "declared_ts": str(doc.get("declared_ts") or ""),
            "post_dispatch": bool(report["post_dispatch"]),
            "errors": errors, "error": None}


def _parse_pq_item(q: dict) -> tuple[str | None, str | None, str | None]:
    """Parse ONE primary_questions list item (canonical or legacy form).

    Returns (qid, need, error) — a parse error leaves qid/need as None.
      - canonical (template) form: dict with a non-empty string `id` key;
        extra keys (`q`, `need`, `candidates`, ...) are allowed.
      - legacy one-key mapping: dict WITHOUT `id` and with exactly one
        string key — the key is the question id and the value is a free-text
        description (need=None), NOT a `need` enum.
    """
    if "id" in q:
        qid = q["id"]
        if not isinstance(qid, str) or not qid:
            return None, None, f"'id' must be a non-empty string, got {qid!r}"
        need = q.get("need")
        if need is not None and not isinstance(need, str):
            return None, None, f"'need' must be a string, got {need!r}"
        return qid, need, None
    if len(q) == 0:
        return None, None, "empty mapping (expected 'id' or one-key legacy form)"
    if len(q) > 1:
        return None, None, \
            f"mapping without 'id' has {len(q)} keys {list(q)!r}; " \
            f"use {{id: ..., need: ...}} or the one-key legacy form"
    k = next(iter(q))
    if not isinstance(k, str):
        return None, None, f"mapping key {k!r} is not a string"
    v = q[k]
    if v is not None and not isinstance(v, str):
        return None, None, f"mapping value {v!r} is not a string or null"
    return k, None, None


def _parse_primary_questions(task_spec: dict) -> tuple[list, str | None]:
    """Canonical parse of task_spec.primary_questions (issue #77 follow-up).

    ONE schema at the load boundary: every consumer — _pq_ids(),
    _unverified_primary_questions(), the orphan check and the note-layer
    check — derives from the SAME parsed list, so a mapping-shaped
    `primary_questions` can never silently degrade to an empty question set
    (the pre-fix bug: c3be3c6 made extraction `q.get("id")`-only, which
    skipped the legacy one-key mapping and disabled the M2 gates).

    Accepted shapes (deterministic):
      - key absent / `[]` / `{}`      → feature unused: ([], None)
      - list items: plain string, canonical dict with `id`, legacy one-key
        mapping (see _parse_pq_item)
      - top-level non-empty mapping   → one (qid, None) per string key
        (pre-regression behavior: keys were iterated as ids)

    Returns (questions, error): questions is a list of (qid, need) tuples
    (need None when unspecified), [] on error; error is None on success else
    a human-readable reason naming the offending item/field. A NON-EMPTY
    malformed / mixed-with-malformed / unrecognized input NEVER yields an
    empty set without an error — decide() escalates INVALID.
    """
    raw = task_spec.get("primary_questions")
    if raw is None:
        return [], None
    if raw == [] or raw == {}:
        return [], None

    if isinstance(raw, dict):
        # top-level mapping: keys are question ids (pre-regression behavior)
        norm = []
        for k, v in raw.items():
            if not isinstance(k, str):
                return [], f"top-level mapping key {k!r} is not a string"
            if v is not None and not isinstance(v, str):
                return [], f"top-level mapping key {k!r} has non-string value {v!r}"
            norm.append({k: v})
        raw = norm

    if not isinstance(raw, list):
        return [], f"expected a list or mapping of questions, got {type(raw).__name__} ({raw!r})"

    questions: list = []
    seen: set = set()
    for i, q in enumerate(raw):
        if isinstance(q, str):
            if not q:
                return [], f"item {i} is an empty string"
            qid, need = q, None
        elif isinstance(q, dict):
            qid, need, err = _parse_pq_item(q)
            if err:
                return [], f"item {i}: {err}"
        else:
            return [], f"item {i} is {type(q).__name__} ({q!r}); expected a string or mapping"
        if qid in seen:
            return [], f"duplicate question id {qid!r} (item {i})"
        seen.add(qid)
        questions.append((qid, need))
    return questions, None


def _pq_ids(task_spec: dict) -> set:
    """Extract the set of primary_question IDs from task_spec.

    Thin wrapper over the single canonical parse (issue #77). On a malformed
    NON-EMPTY schema the set is empty ONLY because decide() escalates
    INVALID before any gate consults it — the parse error is never silently
    swallowed there (the bug this follow-up fixes).
    """
    return {qid for qid, _ in _parse_primary_questions(task_spec)[0]}


def _dispatched_ids(workspace: Path) -> list:
    """Live claims with dispatch evidence (#2 stuck-vs-queued disambiguation).

    Dispatched = in flight (status in IN_PROGRESS_STATUSES) or with a
    recorded worker attempt (promotion_attempts >= 1). Terminal/PARK claims
    are never live frontier work. Consumer: convergence_health._stuck_claims
    — a claim sitting in open_ids is only "stuck" if it was ever dispatched;
    open_ids minus this set is the never-dispatched queue.

    #103 per-claim tolerance: a dirty promotion_attempts on ONE claim must
    not wipe the dispatch evidence of ALL claims — the pre-#103 blanket
    except turned one bad row into [] for the whole register, killing stuck
    detection downstream. Rows now degrade individually; only a whole-file
    read/parse failure returns [] (absence of data, not silence about it).
    """
    try:
        reg = _load_yaml(workspace / "claim-register.yaml")
    except (AttributeError, OSError, TypeError, ValueError, yaml.YAMLError):
        # whole-register unread: settlement input keeps its absence shape,
        # narrowed to the realistic IO/parse family (#103 tiering)
        return []
    out = []
    for c in (reg.get("claims") or []):
        try:
            if not c.get("id"):
                continue
            status = (c.get("status") or "").upper()
            if status in TERMINAL_WITH_RETRACTED or status in SUSPENDED:
                continue
            if status in IN_PROGRESS_STATUSES or int(c.get("promotion_attempts") or 0) >= 1:
                out.append(c["id"])
        except (AttributeError, TypeError, ValueError):
            # dirty row (#103): skip it, keep the rest of the collection
            continue
    return out


def _append_ledger(workspace: Path, d: dict) -> None:
    """Append one state snapshot per call. convergence_health.py reads the trajectory.

    Silent side-effect by design: the ledger builds itself from the every-turn
    convergence_check call, without depending on orchestrator discipline. One
    JSON line per call; hidden file so it doesn't clutter the workspace.
    """
    try:
        entry = {
            "ts": utc_now().isoformat(timespec="seconds"),
            "decision": d["decision"],
            "open_count": d["open_count"],
            "open_ids": [c["id"] for c in d["open_claims"]],
            "partial_count": d["partial_count"],
            "active_workers": d["active_workers"],
            "blockers": d["active_blockers"],
            "facts_total": _count_facts(workspace),
            # #2: dispatch evidence per snapshot — lets convergence_health
            # tell "dispatched but flat" (stuck) from "never dispatched"
            # (frontier queue). Old-format readers ignore the extra field.
            "dispatched_ids": _dispatched_ids(workspace),
            # issue 137: self-describing format stamp on NEW writes so
            # historical-format readers (#294 replay) read by field, not
            # by inference. Legacy rows (no `schema`) stay readable —
            # absence = legacy; historical files are never rewritten.
            "schema": LEDGER_FORMAT,
        }
        with open(workspace / LEDGER_NAME, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as exc:
        # ledger is a side channel — never block the decision on it
        warn("ledger_append", f"{type(exc).__name__}: {exc}")


def record_operator_action(workspace, action: str, actor: str = "orchestrator",
                           claim_id: str = "", reason: str = "",
                           before: str = "", after: str = "") -> None:
    """Append an OPERATOR_ACTION row to the convergence ledger (#142).

    Records who changed what and why: defer/override_proven/weight_change/claim_edit.
    Writes directly to the ledger (not via _append_ledger which expects snapshot fields).
    """
    from status_defs import LedgerLineType, LEDGER_FORMAT
    entry = {
        "type": LedgerLineType.OPERATOR_ACTION,
        "action": action,
        "actor": actor,
        "claim_id": claim_id,
        "reason": reason,
        "before": before,
        "after": after,
        "ts": utc_now().isoformat(timespec="seconds"),
        # issue 137: same self-describing stamp the snapshot writer carries
        # (new writes only; legacy rows stay readable — absence = legacy).
        "schema": LEDGER_FORMAT,
    }
    try:
        newline_char = chr(10)
        with open(workspace / LEDGER_NAME, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + newline_char)
    except OSError as exc:
        warn("operator_action", f"{type(exc).__name__}: {exc}")


def _failure_blocked(workspace: Path) -> list:
    """Claims with a failed attempt but no current failure_analysis.
    These cannot be re-dispatched or marked NEGATIVE until reasoned about.
    Imports failure_analysis_gate (sibling script); returns [] if unavailable."""
    try:
        import failure_analysis_gate as fag  # sibling in scripts/
    except ImportError:
        return []
    try:
        return [b["claim_id"] for b in fag.scan_workspace(workspace) if b.get("state") == "BLOCKED"]
    except _GATE_INPUT_EXC:
        # #103 tiering: judgment input (failure-analysis gate) — IO/parse/
        # shape errors degrade, programming errors surface, never blanket.
        return []


# ===================== #443: decide() explicit state machine =====================
# The pre-#443 decide() was a 13-branch elif pile: order was the semantics,
# comments were the spec, and every incident's cheapest fix was "insert one
# more elif" (D1 mechanism proliferation, issue #443 evidence 1/2). The
# decision is now an explicit (State, Event) machine:
#   - priority / mutual exclusion live in STAGE_PROBES (ordered event lists)
#   - outcomes live in TRANSITIONS ((State, Event) -> (State, action builder))
#   - a new gate is a table row, never a new elif rung
# Gate SEMANTICS and every action string are byte-identical to the
# pre-refactor chain — proven per-case by tests/test_decide_regression_anchor.py
# (frozen snapshot channel; the live-baseline channel retired 2026-09-05,
# see the re-pin header there).


class State(str, Enum):
    """Machine states: 3 evaluation stages + 6 terminal verdicts.

    SCHEMA  — task_spec schema check (fail-closed first: a malformed
              primary_questions means the convergence target is undefined)
    DRAIN   — opens==0 and partials==0: is the loop REALLY done?
              (#17/M2 completeness + #147 completion transaction)
    SCHEDULE — open/partial work exists: can we dispatch right now?
    Terminal states carry the verdict via VERDICTS."""

    SCHEMA = "SCHEMA"
    DRAIN = "DRAIN"
    SCHEDULE = "SCHEDULE"
    INVALID = "INVALID"
    CONVERGED = "CONVERGED"
    DISPATCH = "DISPATCH"
    DISPATCH_VERIFIER = "DISPATCH_VERIFIER"
    SATURATED = "SATURATED"
    BLOCKED = "BLOCKED"
    PARK = "PARK"  # #634: suspended on external gates — legal idle, wake_condition mandatory


class Event(str, Enum):
    """Gate events, named with LANDED vocabulary only (#446 F-lesson: no
    second taxonomy). Sources: #77 schema, #17/M2 completeness, DESIGN S8
    C0 note layer, #147 discovery/contradiction, #495 failure three-artifact
    protocol, #497 ladder flavors."""

    # SCHEMA stage
    SCHEMA_INVALID = "SCHEMA_INVALID"            # #77 malformed primary_questions
    WORK_PENDING = "WORK_PENDING"                # opens or partials non-empty
    DRAINED = "DRAINED"                          # complementary to WORK_PENDING
    # DRAIN stage (probe order = the historical incident order)
    ORPHAN_TERMINAL_CLAIM = "ORPHAN_TERMINAL_CLAIM"    # M2 completeness gate
    PRIMARY_Q_UNVERIFIED = "PRIMARY_Q_UNVERIFIED"      # M2: BLIND-verified PROVEN, not STAMP
    NOTE_LAYER_GAP = "NOTE_LAYER_GAP"                  # DESIGN §8 C0
    OPEN_HYPOTHESIS_AT_CLOSE = "OPEN_HYPOTHESIS_AT_CLOSE"  # #662 unadjudicated hypothesis gate
    DISCOVERY_UNCONSUMED = "DISCOVERY_UNCONSUMED"     # #147 discovery consumption
    GLOBAL_CONTRADICTION = "GLOBAL_CONTRADICTION"     # #147 completion transaction
    ANOMALY_DETECTED = "ANOMALY_DETECTED"           # #663 anomaly observation gate
    # #98: DRAIN worker gates. The DRAIN probe table had ZERO worker
    # predicates — worker data was collected into the snapshot but never
    # consulted — so an all-IN_PROGRESS claim surface (excluded from opens
    # by _open_claims, by design) drained straight to CONVERGED over live
    # work. STUCK is shared with SCHEDULE (one #595 semantics, two stages);
    # ACTIVE is DRAIN-only (SCHEDULE already routes work by claim face).
    STUCK_WORKERS_PRESENT = "STUCK_WORKERS_PRESENT"   # #595 SCHEDULE / #98 DRAIN: stuck workers gate both stages
    ACTIVE_WORKERS_PRESENT = "ACTIVE_WORKERS_PRESENT"  # #98 DRAIN: live worker on a drained claim surface
    ORACLE_CASE_RED = "ORACLE_CASE_RED"               # #108 DRAIN: runner verdict joins the completion transaction; #147: the declared-coverage gate composes into the same acceptance face
    DRAIN_CLEAN = "DRAIN_CLEAN"                        # DRAIN catch-all
    # SCHEDULE stage
    WORK_AND_FREE_SLOT = "WORK_AND_FREE_SLOT"
    PARTIALS_AND_FREE_SLOT = "PARTIALS_AND_FREE_SLOT"
    WORK_NO_FREE_SLOT = "WORK_NO_FREE_SLOT"
    FAILURE_ARTIFACTS_DUE = "FAILURE_ARTIFACTS_DUE"    # #495: analysis lacks
    #      validated_capability / identified_obstacle (or is absent/stale)
    LADDER_REQUIRED_BLOCKER = "LADDER_REQUIRED_BLOCKER"    # #497 climb flavor
    LADDER_EXHAUSTED_BLOCKER = "LADDER_EXHAUSTED_BLOCKER"  # #497 exhaustion marker
    UNEXPECTED_STATE = "UNEXPECTED_STATE"                  # SCHEDULE catch-all
    # #342: SCHEDULE, evaluated FIRST — a PARTIAL fact older than N ticks
    # (liveness_policy.VERIFY_STALE_TICKS, default 12 ~ 1h) forces the
    # verifier dispatch before any claim dispatch, so a healthy claim
    # frontier can no longer starve the verify chain. The #595 shape (an
    # event inserted before the saturation tail so one state can never be
    # masked by dispatchable work), applied to verification timeliness.
    # Fresh partials keep current priority: without a stale fact the probe
    # list reads exactly as before (#342 restraint: verification cadence
    # only — no distillation/note/recall trigger here or anywhere).
    VERIFY_STALE = "VERIFY_STALE"
    # Verification-debt gate: D above the policy threshold with
    # verifiable debt on the books forces the verifier dispatch ahead of
    # every scheduling flavor below — including the blocked tail, so a
    # loop can never read BLOCKED while unverified work that others
    # depend on waits (the debt exists, so verification IS the
    # highest-priority action).
    DEBT_GATE = "DEBT_GATE"
    # #670 intake-level (NOT in DRAIN) - the REFUSE verdict aborts intake
    # BEFORE convergence_check starts; the name exists for observability.
    JADX_INFEASIBLE = "JADX_INFEASIBLE"
    # issue-1005 S8 dispatch-reject feedback: the gate's rc=2 tail writes
    # a dispatch-reject row (rlvr.dispatch_reject) and the machine reads
    # it back — a verdict whose dispatch the gate keeps refusing must
    # never repeat forever. Two gradations of one condition (the
    # ladder-flavor precedent: probe-ordered events, static targets):
    #   REJECT_SEEN     — a live claim is 1..MAX-1 same-reason
    #                           rejects deep: PARK backoff (the loop has
    #                           no actionable move; the wake condition is
    #                           the gate's fix path / re-anchor)
    #   REJECT_RETRY_EXHAUSTED — a live claim hit REJECT_RETRY_MAX (same
    #                           claim, same reason): terminal BLOCKED
    #                           whose action carries the disposition
    #                           algebra's route-ledger word (consumed,
    #                           never a new vocabulary entry)
    REJECT_SEEN = "REJECT_SEEN"
    REJECT_RETRY_EXHAUSTED = "REJECT_RETRY_EXHAUSTED"


# Terminal state -> (decision, exit_code). Single binding point: a new
# verdict can no longer drift from its exit code.
VERDICTS = {
    State.INVALID: ("INVALID", EXIT_BLOCKED),
    State.CONVERGED: ("CONVERGED", EXIT_CONVERGED),
    State.DISPATCH: ("DISPATCH", EXIT_DISPATCH),
    State.DISPATCH_VERIFIER: ("DISPATCH_VERIFIER", EXIT_VERIFY),
    State.SATURATED: ("SATURATED", EXIT_SATURATED),
    State.BLOCKED: ("BLOCKED", EXIT_BLOCKED),
    State.PARK: ("PARK", EXIT_PARK),
}


@dataclass
class _DecideInputs:
    """Explicit state object for one decide() call (#443 design §4).

    Everything the old chain kept in scattered locals; the machine's
    predicates and action builders read only this. Lazy scans
    (discovery/contradiction/ladder marker) keep the old cost profile:
    computed only when the machine actually reaches the stage that asks.
    """
    workspace: Path
    opens: list
    partials: list
    active: int
    stuck: list
    done_violations: list
    free_slots: int
    blockers: list
    failure_blocked_ids: list
    orphans: list
    unverified_pqs: list
    pq_note_gaps: list
    pq_error: str | None
    blocked_claims: list
    unblocked_open: list
    failure_blocked_open: list
    _discovery_reason: str | None = field(default=None, repr=False)
    _contradiction_reason: str | None = field(default=None, repr=False)
    _ladder_ids: list | None = field(default=None, repr=False)
    _stale_partials: list | None = field(default=None, repr=False)
    _anomalies: list | None = field(default=None, repr=False)
    _open_hyps: list | None = field(default=None, repr=False)
    _oracle: dict | None = field(default=None, repr=False)
    _goal_op: dict | None = field(default=None, repr=False)
    _debt_face: dict | None = field(default=None, repr=False)
    _debt_module: object | None = field(default=None, repr=False)
    _reject_face: dict | None = field(default=None, repr=False)
    _reject_module: object | None = field(default=None, repr=False)

    def open_hypotheses(self) -> list:
        """#662 unadjudicated-hypothesis gate input (lazy + cached).

        Reads hypothesis_store.HypothesisStore.list_open(). Fail-open on
        LAYER ERRORS ONLY (unreadable dir / parse explosion -> [] -> gate
        silent); genuinely-open hypotheses BLOCK at DRAIN — that is the
        feature (design D5/D7), not a failure mode.
        """
        if self._open_hyps is None:
            hyps: list = []
            try:
                from hypothesis_store import HypothesisStore
                hyps = HypothesisStore(self.workspace / "hypotheses").list_open()
            except _GATE_INPUT_EXC:
                hyps = []  # layer error — fail-open per design D7 (#103: narrowed to IO/parse/shape)
            self._open_hyps = hyps
        return self._open_hyps

    def anomaly_reason(self) -> list:
        """#663 anomaly observation gate (fail-open per design.md D5).

        Lazy + cached. Returns the anomaly list from scripts/anomaly_detector.
        Fail-open: any import / scan error returns [] (the anomaly detector
        is an informational observation, not a correctness gate — a broken
        anomaly detector MUST NOT block convergence, only the contradiction
        gate may block).
        """
        if self._anomalies is None:
            anomalies: list = []
            try:
                import anomaly_detector as ad  # local import; never block
                anomalies = ad.scan_anomalies(
                    self.workspace / "facts" / "_INDEX.md",
                    self.workspace / "facts",
                )
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # fail-open: telemetry side channel (informational observation, D5)
                warn("anomaly_reason", f"{type(exc).__name__}: {exc}")
                anomalies = []  # fail-open per design.md D5
            self._anomalies = anomalies
        return self._anomalies

    def oracle_status(self) -> dict:
        """#108 oracle acceptance face (lazy + cached).

        Reads the oracle runner's verdict file — see _load_oracle_status for
        the absent/unreadable contract. This is the data the DRAIN probe
        table used to ignore entirely: the runner's red/green verdict now
        joins the completion transaction."""
        if self._oracle is None:
            self._oracle = _load_oracle_status(self.workspace)
        return self._oracle

    def oracle_blocks(self) -> list[str]:
        """#108 blocking reasons, one per offending case (the action names
        them). A case blocks when RED, or PENDING on live instrumentation —
        "unknown" is not "pass", a pending case is not satisfiable. A
        pending case whose instrumentation never ran (scaffold / the runner
        ran with no client) does NOT block; an unreadable verdict file
        blocks as a whole (fail-closed)."""
        st = self.oracle_status()
        if st["error"]:
            return [f"oracle status unreadable — the acceptance face "
                    f"cannot be verified ({st['error']})"]
        blocks: list[str] = []
        for c in st["cases"]:
            if c["status"] == "fail":
                blocks.append(f"oracle case {c['id']} RED")
            elif c["status"] == "pending" and c["instrumented"]:
                blocks.append(f"oracle case {c['id']} pending "
                              f"({c['pending_entries']} observation(s) owed "
                              f"on live instrumentation)")
        return blocks

    def oracle_face(self) -> dict:
        """The decide-output face (#108): per-case red/green/pending counts —
        the honest progress signal, ALWAYS present (the issue's primary
        progress face). Without a verdict file the face is all-zero + an
        explicit ``absent`` marker (legacy workspaces report an absent
        oracle face, never fake counts); a corrupt file reports zeros with
        the cause named in the BLOCKED action."""
        st = self.oracle_status()
        counts = {"red": 0, "green": 0, "pending": 0}
        for c in st["cases"]:
            counts[{"fail": "red", "pass": "green",
                    "pending": "pending"}[c["status"]]] += 1
        face = {**counts,
                "low_discriminativity": list(st["low_discriminativity"]),
                "blocked": [c["id"] for c in st["cases"]
                            if c["status"] == "fail"
                            or (c["status"] == "pending"
                                and c["instrumented"])]}
        if st["error"] is None and not st["cases"]:
            face["absent"] = True
        return face

    def goal_op(self) -> dict:
        """#147 declared-coverage classification (lazy + cached).

        See _load_goal_op for the classification contract. Pure reads —
        the resume path (emit_snapshot=False) stays side-effect free."""
        if self._goal_op is None:
            self._goal_op = _load_goal_op(self.workspace)
        return self._goal_op

    def armed_cases(self) -> list:
        """#147: ARMED oracle cases — cases with live instrumentation (the
        #108 `instrumented` flag). A scaffold case (never instrumented) is
        not coverage: the runner never ran it against a live client, so it
        cannot witness the deliverable."""
        return [c for c in self.oracle_status()["cases"]
                if c["instrumented"]]

    def coverage_blocks(self) -> list[str]:
        """#147: the DECLARED oracle-coverage gate — zero or one reason.

        The final semantics (issue body + owner amendments):
          - true legacy (no contract files) -> silent, #108 untouched;
          - contract owed but the operationalization missing / invalid /
            unstamped -> COVERAGE_UNDECLARED (fail-closed on the
            undeclared, named reason + cause);
          - generalization required|unknown AND zero armed cases ->
            COVERAGE_MISSING (an absent verdict file is this block, never
            untouched — the documented _load_oracle_status fail-open is
            revoked at this gate for contracted workspaces);
          - required|unknown + armed cases -> silent here (per-case
            red/pending stays oracle_blocks()'s call);
          - not-applicable -> silent (the DECLARED fast path — the
            timestamped declaration is the audit record; a red verdict on
            an existing case still blocks via oracle_blocks(): a
            declaration covers absence of coverage, not failed cases)."""
        op = self.goal_op()
        if op["legacy"]:
            return []
        if not op["present"] or not op["valid"]:
            cause = op["error"] or "; ".join(op["errors"]) or "undeclared"
            return [f"{COVERAGE_UNDECLARED} ({GOAL_OP_NAME}: {cause})"]
        if op["generalization"] in ("required", "unknown"):
            if not self.armed_cases():
                return [COVERAGE_MISSING]
        return []

    def discovery_reason(self) -> str:
        """#147 discovery scan, cached. Computed only when DRAIN asks for it."""
        if self._discovery_reason is None:
            # replay #1: fact body said 'discovered shellcode, downstream
            # payload not analyzed' and the run converged without the
            # obligation — disclosed payloads must be obligations before
            # CONVERGED is possible.
            reason = ""
            try:
                import obligation_discovery as od
                discoveries = od.scan_discoveries(self.workspace / "facts",
                                                  self.workspace / "claim-register.yaml")
                if discoveries:
                    names = ", ".join(d["trigger"] for d in discoveries)
                    reason = (
                        f"{len(discoveries)} unconsumed discovery(s) in {names} "
                        f"-> create child obligations or record materiality rejection")
            except _GATE_INPUT_EXC as exc:
                # #103 tiering: obligation-gate input; degradation stays
                # VISIBLE via the explicit "scan unavailable" reason.
                reason = f"discovery scan unavailable ({type(exc).__name__})"
            self._discovery_reason = reason
        return self._discovery_reason

    def contradiction_reason(self) -> str:
        """#147 completion transaction, cached: CONVERGED is not trusted on
        the register's word — recompute global contradictions from facts/.
        A workspace without a facts index has zero facts and cannot hold a
        contradiction."""
        if self._contradiction_reason is None:
            reason = ""
            if (self.workspace / "facts" / "_INDEX.md").exists():
                try:
                    import fact_contradiction_gate as fcg
                    conflicts = fcg.scan_conflicts(self.workspace / "facts" / "_INDEX.md",
                                                   self.workspace / "facts")
                    if conflicts:
                        pairs = "; ".join(
                            f"{c['fact_a']} <-> {c['fact_b']}" for c in conflicts)
                        reason = f"GLOBAL CONTRADICTION: {pairs}"
                except Exception as exc:  # fail-closed: cannot verify → cannot converge
                    # #103 classification: judgment input handled as an
                    # explicit surfaced reason (any exception BLOCKS with
                    # the cause) — intentional blanket, keep.
                    reason = f"contradiction scan unavailable ({type(exc).__name__})"
            self._contradiction_reason = reason
        return self._contradiction_reason

    def stale_partials(self) -> list:
        """#342 VERIFY_STALE gate input (lazy + cached, the ladder-scan
        cost profile): per-PARTIAL age rows from partial_fact_ages — the
        ONE age reader shared with the verify_backlog tick face.

        Fail-open on layer errors only (unreadable facts face -> [] -> the
        event never fires); per-fact unreadable dates already degrade to
        stale=False inside the reader."""
        if self._stale_partials is None:
            try:
                self._stale_partials = partial_fact_ages(
                    self.workspace, self.partials)
            except _GATE_INPUT_EXC:
                self._stale_partials = []
        return self._stale_partials

    def debt_face(self) -> dict:
        """Verification-debt face (lazy + cached): D over the unverified-
        but-depended-on claims, read by the rlvr leaf module. Fail-open
        to the ZERO face (D=0, the pre-feature behavior) on any IO/
        parse/shape degradation — a broken registry must never
        manufacture debt, and the reader degrades loudly (warn) inside
        the leaf. The module handle rides along so the gate threshold
        stays single-sourced with the leaf's policy constant."""
        if self._debt_face is None:
            face = {"D": 0.0, "per_claim": {}, "slope": None, "top": None,
                    "verifiable_open": []}
            try:
                from rlvr import verification_debt as _vd
                face = _vd.debt(self.workspace)
                self._debt_module = _vd
            except _GATE_INPUT_EXC as exc:
                warn("debt_face",
                     f"{type(exc).__name__}: {exc} (reading zero debt)")
            self._debt_face = face
        return self._debt_face

    def reject_face(self) -> dict:
        """issue-1005 S8 dispatch-reject feedback face (lazy + cached).

        Pure read over the experience family's dispatch-reject rows via
        the rlvr leaf (``rlvr.dispatch_reject.feedback_face``) — the
        machine reads rows, never hooks. Fail-open to the EMPTY face on
        any layer error: a broken ledger must never manufacture feedback
        or sink decide(); the leaf degrades loudly (one warn) inside
        itself. The module handle rides along so the terminal action's
        disposition word stays single-sourced with the leaf's derivation
        (the algebra's route-ledger gate word)."""
        if self._reject_face is None:
            face = {"rows": 0, "by_claim": {}, "active": [], "exhausted": [],
                    "retry_max": None}
            try:
                from rlvr import dispatch_reject as _dr
                face = _dr.feedback_face(self.workspace)
                self._reject_module = _dr
            except _GATE_INPUT_EXC as exc:
                warn("reject_face",
                     f"{type(exc).__name__}: {exc} (reading the empty "
                     f"reject face)")
            self._reject_face = face
        return self._reject_face

    def ladder_exhausted_ids(self) -> list:
        """#497 ladder-exhaustion marker (ask_for_direction_gate.
        find_ladder_exhaustion): promotion_attempts >= 3 with an empty
        method-ladder candidates list — the only blocker flavor that stays
        must-ask. Consumed ONLY to flavor the all-open-blocked event: both
        ladder flavors share one verdict+action today (decide() does not own
        the must-ask/climb split, #497's ask gate does), so an import
        failure degrades the event label, never the decision (fail-open)."""
        if self._ladder_ids is None:
            try:
                import ask_for_direction_gate as afdg
                ids = list(afdg.find_ladder_exhaustion(self.workspace))
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # fail-open: telemetry side channel (event-label flavor only)
                warn("ladder_exhausted_ids", f"{type(exc).__name__}: {exc}")
                ids = []
            open_ids = {c["id"] for c in self.opens}
            self._ladder_ids = [i for i in ids if i in open_ids]
        return self._ladder_ids


def _decide_inputs(workspace: Path) -> _DecideInputs:
    """Snapshot one workspace into the explicit state object (#443 design §4).

    Pure reads, same computation order as the pre-refactor decide() prelude;
    no gate logic lives here."""
    reg = _load_yaml(workspace / "claim-register.yaml")
    task_spec = _load_task_spec(workspace)
    pq_questions, pq_error = _parse_primary_questions(task_spec)
    pq_ids = {qid for qid, _ in pq_questions}

    opens = _open_claims(reg)
    partials = _partial_facts(workspace)
    active, stuck, done_violations = _scan_workers(workspace)
    free_slots = max(0, WORKER_CAP - active)
    blockers = _active_blockers(workspace)
    failure_blocked_ids = _failure_blocked(workspace)

    # M2 completeness gates + note layer (diagnostics regardless of verdict)
    orphans = _orphan_terminal_claims(reg, pq_ids)
    unverified_pqs = _unverified_primary_questions(reg, task_spec,
                                                   workspace=workspace)
    pq_note_gaps = _note_layer_gaps(workspace, pq_ids, reg)

    blocked_claims = [c for c in opens if c["blocked"]]
    # unblocked_open = open, not infra-blocked, AND not failure-analysis-blocked
    unblocked_open = [c for c in opens if not c["blocked"] and c["id"] not in failure_blocked_ids]
    failure_blocked_open = [c for c in opens if c["id"] in failure_blocked_ids]

    return _DecideInputs(
        workspace=workspace, opens=opens, partials=partials, active=active,
        stuck=stuck, done_violations=done_violations, free_slots=free_slots,
        blockers=blockers, failure_blocked_ids=failure_blocked_ids,
        orphans=orphans, unverified_pqs=unverified_pqs, pq_note_gaps=pq_note_gaps,
        pq_error=pq_error, blocked_claims=blocked_claims,
        unblocked_open=unblocked_open, failure_blocked_open=failure_blocked_open)


# ---- event predicates (each is ONE gate; composition lives in data) ----

def _pq_schema_invalid(s: _DecideInputs) -> bool:
    # #77: a non-empty malformed primary_questions means the run's
    # convergence target is undefined — escalate, never dispatch against it.
    return bool(s.pq_error)


def _work_pending(s: _DecideInputs) -> bool:
    return bool(s.opens or s.partials)


def _drained(s: _DecideInputs) -> bool:
    return not _work_pending(s)


def _orphan_terminal(s: _DecideInputs) -> bool:
    # M2 completeness gate: CONVERGED requires zero orphan terminal claims.
    return bool(s.orphans)


def _pq_unverified(s: _DecideInputs) -> bool:
    # M2: every primary_question needs a BLIND-verified PROVEN answering claim.
    return bool(s.unverified_pqs)


def _note_layer_gap(s: _DecideInputs) -> bool:
    # DESIGN §8 C0: every pq needs a verify_status=passes note.
    return bool(s.pq_note_gaps)


def _open_hypothesis_at_close(s: _DecideInputs) -> bool:
    # #662: unadjudicated competing explanations at delivery — the exact
    # "contradictory self-report" defect class. Layer errors fail-open
    # (empty list); genuinely-open hypotheses fire (design D5).
    return bool(s.open_hypotheses())


def _discovery_unconsumed(s: _DecideInputs) -> bool:
    # #147: disclosed payloads must be obligations before CONVERGED.
    return bool(s.discovery_reason())


def _global_contradiction(s: _DecideInputs) -> bool:
    # #147: any global contradiction downgrades the completion.
    return bool(s.contradiction_reason())


def _anomaly_detected(s: _DecideInputs) -> bool:
    # #663: anomaly facts observed — informational observation that blocks
    # convergence pending analyst review (co-resident note + verify/refute).
    # Per design.md D5 the gate fires only when anomalies exist; empty
    # baseline (cold-start) returns [] and never blocks.
    return bool(s.anomaly_reason())


def _drain_clean(s: _DecideInputs) -> bool:
    return True  # DRAIN catch-all (tail invariant, see tests)


def _work_and_free_slot(s: _DecideInputs) -> bool:
    return bool(s.unblocked_open) and s.free_slots > 0


def _partials_and_free_slot(s: _DecideInputs) -> bool:
    return bool(s.partials) and s.free_slots > 0


def _verify_stale(s: _DecideInputs) -> bool:
    # #342: verification-slot forcing — ANY partial fact older than
    # VERIFY_STALE_TICKS takes the free slot BEFORE claim dispatch, so a
    # healthy claim frontier can never starve the verify chain (the
    # #595 insert-before-saturation shape). Free-slot condition mirrors
    # the sibling slot events: without a slot the machine reads SATURATED
    # (poll) — never DISPATCH_VERIFIER it cannot act on.
    return any(r.get("stale") for r in s.stale_partials()) \
        and s.free_slots > 0


def _debt_gate(s: _DecideInputs) -> bool:
    # Verification debt above the policy threshold with verifiable
    # claims on the books: verify is the highest-priority action. Unlike
    # the fact-age gate this one carries no free-slot condition by
    # design — the debt gate must stay able to preempt the BLOCKED tail
    # (all-open-blocked with verifiable debt is the diagnosed failure
    # shape), and a verifier dispatch queued over a busy cap still beats
    # a blocked verdict that pays nothing down. D == gate does not fire
    # (strict >).
    face = s.debt_face()
    if not face["verifiable_open"]:
        return False
    gate = getattr(s._debt_module, "DEBT_GATE", None)
    if gate is None:
        return False  # module absent: the zero face already said no
    return float(face["D"]) > float(gate)


def _stuck_workers_present(s: _DecideInputs) -> bool:
    # #595: silent-detect — collected stuck_workers were never consumed by the
    # machine. Firing here escalates to BLOCKED so orchestrator intervention
    # can resolve instead of looping against a frozen worker.
    # #98: now probed in DRAIN too — the drained claim face must not read
    # CONVERGED while a worker has gone silent.
    return bool(s.stuck)


def _active_workers_present(s: _DecideInputs) -> bool:
    # #98 DRAIN leg: work is in flight even when the claim face looks empty
    # (IN_PROGRESS is excluded from opens by design). A drained claim face
    # with a live worker means the loop is busy, not done — poll, never
    # deliver.
    return s.active > 0


def _oracle_case_red(s: _DecideInputs) -> bool:
    # #108: the oracle runner's verdict joins the completion transaction —
    # the acceptance face can no longer be red while the judgment face reads
    # CONVERGED. Blocks on a RED case, on a PENDING case with live
    # instrumentation ("unknown" is not "pass"), and on an unreadable
    # verdict file (fail-closed); a missing file is legal (legacy
    # workspaces, no runner yet) — see oracle_blocks().
    # #147: the declared-coverage gate composes into the same acceptance
    # event — an undeclared operationalization, or a declared
    # required/unknown with zero armed cases, blocks exactly here (no
    # second probe row; the issue scopes the gate INTO the oracle face).
    return bool(s.oracle_blocks() or s.coverage_blocks())


def _work_no_free_slot(s: _DecideInputs) -> bool:
    return bool(s.unblocked_open) and s.free_slots == 0


def _failure_artifacts_due(s: _DecideInputs) -> bool:
    # #495: claims with a failed attempt whose analysis is absent/stale or
    # lacks validated_capability / identified_obstacle cannot be re-dispatched
    # or marked NEGATIVE until reasoned about.
    return bool(s.failure_blocked_open)


def _all_open_blocked(s: _DecideInputs) -> bool:
    return bool(s.opens) and not s.unblocked_open


def _ladder_exhausted_blocker(s: _DecideInputs) -> bool:
    # #497 marker flavor: blocked-open work where the ladder was climbed.
    return _all_open_blocked(s) and bool(s.ladder_exhausted_ids())


def _ladder_required_blocker(s: _DecideInputs) -> bool:
    # #497 climb flavor: blocked-open work, ladder not (yet) exhausted.
    return _all_open_blocked(s) and not s.ladder_exhausted_ids()


def _reject_other_moves(s: _DecideInputs, bounced: set) -> list:
    # issue-1005 S8, the no-other-move guard: the BOUNCED claims are
    # subtracted from the dispatchable set before "another move exists"
    # is decided — a rejected dispatch's journal undo rolls its claim
    # back to OPEN, so the bounced claim itself sits in unblocked_open
    # and would mask the stuck face forever (one reject row per tick,
    # nothing terminates) for the first-dispatch bounce class.
    return [c for c in s.unblocked_open
            if str(c.get("id")) not in bounced]


def _reject_retry_exhausted(s: _DecideInputs) -> bool:
    # issue-1005 S8, the terminal flavor: a live claim whose dispatch
    # the gate rejected REJECT_RETRY_MAX times for the same reason, and
    # the loop has no OTHER actionable move (nothing dispatchable once
    # the bounced claims are subtracted, nothing in flight). The face
    # is INDEPENDENT of the partial surface — an at-max OPEN claim with
    # zero partial facts is just as unable to act as the audited
    # partial-only shape; requiring partials here would strand the
    # at-max claim on the pre-reject verdicts (or the unexpected tail).
    face = s.reject_face()
    if s.active != 0 or not face["exhausted"]:
        return False
    return not _reject_other_moves(
        s, set(face["exhausted"]) | set(face["active"]))


def _dispatch_rejected(s: _DecideInputs) -> bool:
    # issue-1005 S8, the backoff flavor: a live claim is 1..MAX-1
    # same-reason rejects deep AND the loop has no other move (nothing
    # dispatchable once the bounced claims are subtracted, nothing in
    # flight) — park with the fix path instead of re-emitting the
    # verdict whose dispatch just bounced. A busy or otherwise-
    # dispatchable loop is not stuck: the feedback stays silent there
    # and the pre-reject verdicts stand.
    face = s.reject_face()
    if s.active != 0 or not face["active"]:
        return False
    return not _reject_other_moves(
        s, set(face["active"]) | set(face["exhausted"]))


def _unexpected_state(s: _DecideInputs) -> bool:
    return True  # SCHEDULE catch-all (tail invariant, see tests)


_EVENT_PREDICATES = {
    Event.SCHEMA_INVALID: _pq_schema_invalid,
    Event.WORK_PENDING: _work_pending,
    Event.DRAINED: _drained,
    Event.ORPHAN_TERMINAL_CLAIM: _orphan_terminal,
    Event.PRIMARY_Q_UNVERIFIED: _pq_unverified,
    Event.NOTE_LAYER_GAP: _note_layer_gap,
    Event.OPEN_HYPOTHESIS_AT_CLOSE: _open_hypothesis_at_close,
    Event.DISCOVERY_UNCONSUMED: _discovery_unconsumed,
    Event.GLOBAL_CONTRADICTION: _global_contradiction,
    Event.ANOMALY_DETECTED: _anomaly_detected,
    Event.DRAIN_CLEAN: _drain_clean,
    Event.WORK_AND_FREE_SLOT: _work_and_free_slot,
    Event.PARTIALS_AND_FREE_SLOT: _partials_and_free_slot,
    Event.VERIFY_STALE: _verify_stale,
    Event.DEBT_GATE: _debt_gate,
    Event.STUCK_WORKERS_PRESENT: _stuck_workers_present,
    Event.ACTIVE_WORKERS_PRESENT: _active_workers_present,
    Event.ORACLE_CASE_RED: _oracle_case_red,
    Event.WORK_NO_FREE_SLOT: _work_no_free_slot,
    Event.FAILURE_ARTIFACTS_DUE: _failure_artifacts_due,
    Event.LADDER_REQUIRED_BLOCKER: _ladder_required_blocker,
    Event.LADDER_EXHAUSTED_BLOCKER: _ladder_exhausted_blocker,
    Event.REJECT_SEEN: _dispatch_rejected,
    Event.REJECT_RETRY_EXHAUSTED: _reject_retry_exhausted,
    Event.UNEXPECTED_STATE: _unexpected_state,
}


# ---- action builders (strings byte-identical to the pre-#443 chain) ----

def _act_invalid(s: _DecideInputs) -> str:
    return f"INVALID task_spec primary_questions: {s.pq_error}"


def _act_orphans(s: _DecideInputs) -> str:
    orphan_ids = [o["id"] for o in s.orphans]
    return (f"Cannot CONVERGE: {len(s.orphans)} orphan terminal claim(s) {orphan_ids} "
            f"have no answers_question -> link them to a primary_question or reopen.")


def _act_pq_unverified(s: _DecideInputs) -> str:
    uv_ids = [u["question"] for u in s.unverified_pqs]
    return (f"Cannot CONVERGE: primary_questions {uv_ids} lack PROVEN answering claims "
            f"(need BLIND-verified PROVEN, not STAMP/unverified). "
            f"Dispatch verifier or rework answering claims.")


def _act_note_gap(s: _DecideInputs) -> str:
    return (f"Note-layer (DESIGN S8 C0) not satisfied: primary_questions {s.pq_note_gaps} "
            f"lack a note with verify_status=passes (link: note.claim_id -> claim.answers_question). "
            f"Run verify-note.py before delivery.")


def _scan_proven_facts(workspace: Path) -> dict[str, str]:
    """Lightweight _INDEX scan for PROVEN fact id->conclusion map (fail-open).

    Same pattern as _partial_facts (line 164). No schema validation, no YAML
    parsing, no exceptions on malformed rows."""
    idx = workspace / "facts" / "_INDEX.md"
    if not idx.exists():
        return {}
    proven: dict[str, str] = {}
    try:
        text = idx.read_text(encoding="utf-8", errors="replace")
    except OSError:  # #103: only a read can fail here — narrowed, no blanket
        return {}
    for line in text.splitlines():
        if "|" not in line:
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 4:
            continue
        # #507: content-based (fact_id, status) via the #505 row parser —
        # the positional parts[1] read skipped PROVEN rows in the
        # leading-pipe 5-column shape workers actually hand-write, so the
        # contradiction heuristic ran on a silently-shrunk PROVEN set.
        fid, status = _row_fact_and_status(parts)
        if fid is not None and status == "PROVEN":
            tail = [p for p in parts if p and p != fid]
            proven[fid] = tail[-1] if tail else ""
    return proven


# Negation keywords for Path B (candidate heuristic). Lowercase; matched
# after lowercasing the conclusion text.
_NEGATION_KEYWORDS = ("not ", "never ", "rather than ", "instead of ", "is not ", "are not ")


def _detect_contradiction(hyp_body: str, candidates: list[str],
                          proven: dict[str, str]) -> str | None:
    """Return an annotation snippet if hyp_body / candidates are contradicted
    by a PROVEN fact, else None.

    Path A — explicit PROVEN fact reference in hypothesis body:
      scans hyp_body for F<digits> patterns, verifies each is in `proven`.
    Path B — candidate negation heuristic:
      for each PROVEN fact conclusion containing a negation keyword,
      checks whether a candidate appears after the negation keyword.
    Both paths are fail-open: any exception produces None."""
    try:
        # Path A: explicit fact ID in body
        for m in re.finditer(r"F[-\s]?(\d+)", hyp_body):
            fid = f"F{m.group(1)}"
            if fid in proven:
                snippet = proven[fid][:80]
                return f"Contradicted: {fid} (conclusion: {snippet})"
        # Path B: candidate negation
        for fid, conclusion in proven.items():
            lc = conclusion.lower()
            for kw in _NEGATION_KEYWORDS:
                idx2 = lc.find(kw)
                if idx2 >= 0:
                    after = lc[idx2 + len(kw):].rstrip(".,;")
                    for cand in candidates:
                        if cand.lower() == after:
                            snippet = conclusion[:80]
                            return f"Contradicted: {fid} ({kw.rstrip()} {cand}, conclusion: {snippet})"
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # fail-open: telemetry side channel (annotation flavor on an already-blocking verdict)
        warn("contradiction_scan", f"{type(exc).__name__}: {exc}")
    return None


def _act_open_hypothesis(s: _DecideInputs) -> str:
    hyps = s.open_hypotheses()
    ids = ", ".join(h.id for h in hyps)
    base = (f"Cannot CONVERGE: {len(hyps)} open hypothesis(ies) {ids} — "
            f"adjudicate before delivery (refute via refuting_fact_id / "
            f"supersede via superseded_by, per #528 state machine). Scaffold "
            f"candidates=[] must be filled or refuted.")
    # Scan PROVEN facts for contradiction annotations
    try:
        proven = _scan_proven_facts(s.workspace)
    except OSError:  # #103: annotation input, read-only failure mode — narrowed
        proven = {}
    annotations: list[str] = []
    for h in hyps:
        ann = _detect_contradiction(h.body, h.candidates, proven)
        if ann:
            annotations.append(f"  {h.id}: {ann}")
    if annotations:
        return base + "\n" + "\n".join(annotations)
    return base


def _act_discovery(s: _DecideInputs) -> str:
    return f"Cannot CONVERGE: {s.discovery_reason()}"


def _act_contradiction(s: _DecideInputs) -> str:
    return (f"Cannot CONVERGE: {s.contradiction_reason()} -> resolve via "
            f"fact_contradiction_gate or supersedes links.")


def _act_anomaly(s: _DecideInputs) -> str:
    anomalies = s.anomaly_reason()
    items = "; ".join(
        f"{a['fact_id']} score={a['score']:.3f} ({a['top_dimension']})"
        for a in anomalies
    )
    return (f"Cannot CONVERGE: {len(anomalies)} anomaly fact(s) above threshold "
            f"(review or refute; co-resident notes in notes/<fact_id>.md): {items}")


def _act_converged(s: _DecideInputs) -> str:
    return ("Claim loop done - all open claims closed, partials verified, primary_questions PROVEN "
            "with verify_status=passes notes, completion transaction clean (zero global "
            "contradictions, zero unconsumed discoveries, PROVEN provenance). STOP dispatch; deliver")


def _act_dispatch_top(s: _DecideInputs) -> str:
    return (f"Run priority_ratio.py and dispatch the top claim. "
            f"{len(s.unblocked_open)} unblocked open claim(s), {s.free_slots} free slot(s).")


def _act_verify_partials(s: _DecideInputs) -> str:
    return (f"Dispatch a verifier for {len(s.partials)} partial fact(s). "
            f"Do NOT declare PROVEN without sign-off.")


def _act_verify_stale(s: _DecideInputs) -> str:
    # #342: the action NAMES the stalest partial — the orchestrator must
    # know exactly what to verify without re-deriving the age scan.
    stale = [r for r in s.stale_partials() if r.get("stale")]
    if not stale:  # unreachable via the machine; keep the verdict decided
        return _act_verify_partials(s)
    worst = max(stale, key=lambda r: r.get("age_ticks") or 0.0)
    age = worst.get("age_ticks")
    age_text = f"{age:g}" if isinstance(age, (int, float)) else "unknown"
    return (f"Verification backlog: partial fact {worst['fact']} unverified "
            f"for {age_text} ticks (> {_effective_stale_ticks(s.workspace):g}"
            f"). Dispatch a verifier for the stalest partial - do NOT "
            f"declare PROVEN without sign-off.")


def _act_debt(s: _DecideInputs) -> str:
    # Names the highest-debt claim so the orchestrator can verify
    # without re-deriving the scan; the threshold rides the leaf's
    # policy constant (single source).
    face = s.debt_face()
    top = face.get("top")
    gate = getattr(s._debt_module, "DEBT_GATE", 0.0)
    n = len(face.get("verifiable_open") or [])
    return (f"Verification debt D={face.get('D')} above gate {gate}: "
            f"{n} unverified-but-depended-on claim(s). Dispatch a verifier "
            f"for {top} first - do NOT dispatch new analysis onto "
            f"unverified debt.")


def _act_saturated_queue(s: _DecideInputs) -> str:
    return (f"All {WORKER_CAP} slots busy with {len(s.unblocked_open)} open claim(s) queued. "
            f"Poll workers - do not wait idly.")


def _act_active_workers(s: _DecideInputs) -> str:
    # #98 DRAIN leg: healthy in-flight work on a drained claim face. SATURATED
    # (busy: poll) rather than BLOCKED (escalate) — nothing is wrong, the loop
    # is simply not done. Delivery over live work is forbidden either way.
    return (f"{s.active} worker(s) still in flight on an otherwise-drained "
            f"claim surface ({s.free_slots} free slot(s) under cap {WORKER_CAP}). "
            f"Poll workers - do not deliver; re-check convergence after they report.")


def _act_oracle_red(s: _DecideInputs) -> str:
    # #108: name the offending cases — the orchestrator fixes the
    # implementation (or the case) and re-runs oracle_runner.py.
    # #147: the declared-coverage reasons ride the same face. A pure
    # coverage block (no case verdict exists to name) gets the coverage
    # directive verbatim, plus the v0.1.5 SKELETON marker (explicitly
    # interim): the segment boundary is a POLICY point over the designed
    # action space and currently routes through failure-analysis routing;
    # the policy-driven action space is the #12/#13/#59 v0.2 design
    # landing — no operators/rollouts are implemented here.
    cov = s.coverage_blocks()
    case_blocks = s.oracle_blocks()
    marker = (" [interim #147] the segment boundary routes through "
              "failure-analysis routing; the policy-driven action space "
              "is the #12/#13/#59 v0.2 design landing.")
    if cov and not case_blocks:
        return (f"Cannot CONVERGE: {cov[0]} -> deliver the declared "
                f"verification: arm and pass oracle cases via "
                f"oracle_runner.py (required/unknown generalization), or "
                f"complete goal-operationalization.yaml first."
                f"{marker}")
    blocks = "; ".join(case_blocks + cov)
    return (f"Cannot CONVERGE: oracle runner verdict is not clean ({blocks}) "
            f"-> fix the implementation or strengthen the case, re-run "
            f"oracle_runner.py. A red or pending-instrumented case is not "
            f"satisfiable: 'unknown' is not 'pass' (#108)."
            f"{marker if cov else ''}")


def _act_stuck_workers(s: _DecideInputs) -> str:
    """#595: a worker older than STUCK_MINUTES is the loud signal we were
    silently collecting. Escalate to BLOCKED + drop a per-workspace
    ``runs/.stuck-report.md`` so the orchestrator can see WHICH worker is
    stuck and for HOW LONG. Report write is non-fatal (try/except) — the
    state machine must still return a verdict even on a read-only filesystem
    or a permission error. Order probe (SCHEDULE index 2) gates this: it
    fires BEFORE WORK_NO_FREE_SLOT/FAILURE/LADDER/UNEXPECTED, so a stuck
    worker always wins over those flavors.

    #11 composition: stuck entries flagged ``dead`` (silent >
    DEAD_WORKER_MINUTES — the worker is GONE, backtrack_gate territory ends)
    additionally get a death record with the artifact snapshot
    (runs/.worker-death-<stem>.json) BEFORE the reopen, so the report, the
    summary, and the reopened claim's history line all reference it: the
    resume contract is continue-from-the-snapshot, not redo-from-zero."""
    stems = ", ".join(f"{w['worker']} ({w['age_min']}m)" for w in s.stuck)
    summary = (f"Stuck worker(s) detected: {stems}. "
               f"Older than {_load_worker_lib().STUCK_MINUTES}m with status "
               f"in-progress. Orchestrator intervention required before any "
               f"further dispatch.")
    dead = [w for w in s.stuck if w.get("dead")]
    death_paths: list = []
    if dead:
        try:
            death_paths = _worker_death.write_death_records(s.workspace, dead)
        except OSError:
            death_paths = []
    try:
        report = s.workspace / "runs" / ".stuck-report.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"# Stuck Workers Report (#595)", ""]
        lines.append(f"Workspace: {s.workspace}")
        lines.append(f"Detected: {len(s.stuck)} worker(s) older than "
                     f"{_load_worker_lib().STUCK_MINUTES}m still in-progress.")
        lines.append("")
        lines.append("## Workers")
        for w in s.stuck:
            suffix = ""
            if w.get("dead"):
                suffix = (f" — **DEAD** (silent > {_DEAD_WORKER_MINUTES}m, "
                          f"death record: runs/"
                          f"{_worker_death.RECORD_NAME.format(stem=w['worker'])})")
            lines.append(f"- **{w['worker']}** — age {w['age_min']} min{suffix}")
        lines.append("")
        if dead:
            lines.append("## Dead workers (#11)")
            for w in dead:
                rec = _worker_death.record_path(s.workspace, w["worker"])
                lines.append(f"- **{w['worker']}** — gone (no writes > "
                             f"{_DEAD_WORKER_MINUTES}m). Death record: "
                             f"{rec.name} carries the artifact snapshot "
                             f"(已完成产物清单).")
            lines.append("")
        lines.append("## Action")
        lines.append("Investigate each worker above. Either: (a) restart the "
                     "worker if it is genuinely hung, or (b) close the worker "
                     "if the claim should be re-dispatched. Do NOT dispatch "
                     "more work while stuck workers remain.")
        if dead:
            lines.append("")
            lines.append("### Death-resume contract (#11)")
            lines.append("For each DEAD worker above: its claim was flipped "
                         "back to OPEN with the death record referenced. "
                         "Dispatch a RESUME claim that reads the death "
                         "record's artifacts list first — verify and absorb "
                         "the existing products, continue from where the "
                         "worker died. Do NOT redo from zero.")
        report.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        # Non-fatal: the verdict and summary still surface to the caller.
        warn("stuck_report_write", f"{type(exc).__name__}: {exc}")
    if dead:
        # #11: the guidance line matters as much as the mechanism — name the
        # records and the continue-from contract right in the decide summary.
        rec_names = ", ".join(
            f"runs/{_worker_death.RECORD_NAME.format(stem=w['worker'])}"
            for w in dead)
        summary += (f" Dead worker(s) (no writes > {_DEAD_WORKER_MINUTES}m): "
                    f"{len(dead)}. Death record(s) with artifact snapshot: "
                    f"{rec_names}. Resume contract: dispatch a RESUME claim "
                    f"referencing the artifacts list — continue from where "
                    f"the worker died, do not redo from zero.")
        if death_paths:
            summary += f" ({len(death_paths)} record(s) written this scan.)"
    # #607 闭环: a stuck worker must FREE its claim — claim_expiry covers
    # IN_PROGRESS but has zero mechanical callers, so the loop had NO machine
    # path out of IN_PROGRESS. Reopen stuck workers' IN_PROGRESS claims →
    # OPEN with an audit comment. Fail-open: register IO must not block the
    # verdict. Never touches PROVEN/terminal claims.
    try:
        reopened = _reopen_stuck_claims(s)
        if reopened:
            summary += (f" Reopened {len(reopened)} stuck IN_PROGRESS claim(s) "
                        f"→ OPEN for re-dispatch: {', '.join(reopened)}.")
    except OSError as exc:
        # fail-open: register IO must not block the verdict.
        warn("stuck_reopen", f"{type(exc).__name__}: {exc}")
    return summary


def _reopen_stuck_claims(s: _DecideInputs) -> list[str]:
    """#607: map stuck worker stems → claim ids → flip IN_PROGRESS → OPEN.

    Worker stem convention is ``worker-status-<claim-ish>-<suffix>``; match by
    prefix (``worker-status-C-400*`` → claim ``C-400``). Returns the reopened
    claim ids; OSError family propagates to the caller's fail-open.
    #11: claims reopened from DEAD workers get a death-record-referencing
    history line — that reference IS the resume signal."""
    import yaml as _yaml
    reg = s.workspace / "claim-register.yaml"
    if not reg.exists():
        return []
    data = _yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
    claims = data.get("claims") or []
    prefixes = []
    dead_prefixes: dict[str, str] = {}
    for w in s.stuck:
        stem = w["worker"].removeprefix("worker-status-")
        # strip ONE trailing retry/version token (C-400v2 → C-400, C400v2 →
        # C400) but never the id's own digits (C-400 stays C-400: only a
        # trailing [vV]<digits> suffix or a separate hyphenated numeric tail
        # is removed).
        m = re.search(r"^(.*?)[vV]\d+$", stem) or re.search(r"^(.*)-\d+$", stem)
        pfx = m.group(1) if m and m.group(1) else stem
        prefixes.append(pfx)
        if w.get("dead"):
            dead_prefixes[_worker_death.norm_key(pfx)] = w["worker"]
    reopened: list[str] = []
    now = utc_now()
    norm = lambda x: x.replace("-", "").replace("_", "").lower()
    for c in claims:
        cid = c.get("id")
        if not cid or c.get("status") != "IN_PROGRESS":
            continue
        # shape-insensitive compare: C400 ≡ C-400 (worker stems drop the id's hyphen)
        matched_dead = next((stem for pfx_key, stem in dead_prefixes.items()
                             if norm(cid) == pfx_key
                             or norm(cid).startswith(pfx_key)
                             or pfx_key.startswith(norm(cid))), None)
        if any(norm(cid) == norm(p) or norm(cid).startswith(norm(p))
               or norm(p).startswith(norm(cid)) for pfx in prefixes for p in [pfx]):
            c["status"] = "OPEN"
            hist = c.setdefault("history", [])
            if matched_dead:
                hist.append(
                    f"#11 death-resume reopened from IN_PROGRESS (worker dead; "
                    f"record: runs/"
                    f"{_worker_death.RECORD_NAME.format(stem=matched_dead)}) "
                    f"{now}")
            else:
                hist.append(f"#607 reopened from IN_PROGRESS (worker stuck) {now}")
            reopened.append(cid)
    if reopened:
        data["_audit"] = (data.get("_audit") or []) + [
            f"#607 stuck-worker reopen: {', '.join(reopened)} @ {now}"]
        reg.write_text(_canonical_dump(data), encoding="utf-8")
    return reopened


def _act_failure_analysis(s: _DecideInputs) -> str:
    return (f"{len(s.failure_blocked_open)} claim(s) have a failed attempt with no "
            f"failure_analysis: {s.failure_blocked_ids}. "
            f"Run failure_analysis_gate.py <ws> to reason about WHY the method failed before "
            f"re-dispatch or NEGATIVE.")


def _act_all_blocked(s: _DecideInputs) -> str:
    # Shared by both #497 ladder flavors (same verdict today; the flavor
    # split point for a future must-ask/climb fork is one table row).
    return (f"All {len(s.opens)} open claim(s) are blocked. "
            f"Resolve blockers: {s.blockers or 'none on disk'}.")


def _act_reject_backoff(s: _DecideInputs) -> str:
    # issue-1005 S8 backoff flavor: PARK's wake condition IS the gate's
    # fix path — name the claim, the reason face, and the count so the
    # orchestrator re-anchors instead of re-emitting the bounced verdict.
    face = s.reject_face()
    parts = []
    for claim in face["active"]:
        slot = face["by_claim"].get(claim, {})
        parts.append(f"{claim} x{slot.get('count')} "
                     f"({slot.get('reason')})")
    return ("Dispatch reject backoff: the gate rejected the dispatch "
            f"for {', '.join(parts)}. PARK the loop here — fix the gate "
            f"reason (or re-anchor the dispatch) and re-decide; the loop "
            f"wakes on the next allowed dispatch or a changed claim face. "
            f"Do NOT repeat the same dispatch.")


def _act_reject_exhausted(s: _DecideInputs) -> str:
    # issue-1005 S8 terminal flavor: the disposition word is the leaf's
    # derivation (the algebra's route-ledger gate word, single-sourced;
    # the module handle is always set when this event fires — the face
    # produced it). The stuck-guard facts ride so the terminal decision
    # is auditable in one read.
    face = s.reject_face()
    word = getattr(s._reject_module, "EXHAUSTED_DISPOSITION",
                   "ATTEMPTED_EXHAUSTED")
    parts = []
    for claim in face["exhausted"]:
        slot = face["by_claim"].get(claim, {})
        parts.append(f"{claim} x{slot.get('count')} "
                     f"({slot.get('reason')})")
    return (f"DISPOSITION {word}: the gate rejected the dispatch for "
            f"{', '.join(parts)} — REJECT_RETRY_MAX "
            f"(={face['retry_max']}) same-claim same-reason rejects with "
            f"partial_count={len(s.partials)}, open_count={len(s.opens)}, "
            f"active_workers={s.active}. The loop cannot act on this "
            f"claim: settle it through the disposition producer "
            f"(rlvr.disposition, route-ledger gate) or intervene on the "
            f"gate reason. Do NOT re-dispatch until the reason changes.")


def _act_unexpected(s: _DecideInputs) -> str:
    return "Unexpected state - investigate manually."


# ---- the declared composition: probe order + transitions (all data) ----

STAGE_PROBES = {
    # SCHEMA: fail-closed schema check FIRST (a malformed convergence target
    # must never reach dispatch), then the work/drain fork.
    State.SCHEMA: [Event.SCHEMA_INVALID, Event.WORK_PENDING, Event.DRAINED],
    # DRAIN: the pre-#443 completion-transaction order, frozen by the
    # regression anchor (orphan > unverified > note-gap > discovery >
    # contradiction > clean). #98: worker gates sit AFTER that frozen order
    # (every completeness gate keeps its verdict priority) but BEFORE the
    # DRAIN_CLEAN catch-all — a drained claim face with live/stuck workers
    # is busy (SATURATED: poll) or escalated (BLOCKED: #595 action, which
    # also frees the stuck claims per #607), never CONVERGED. STUCK precedes
    # ACTIVE: a stuck worker is also counted active, and its escalation must
    # win. #108: the oracle verdict joins right after the frozen
    # completeness order and before the worker liveness gates — a red case
    # is an acceptance-face fact about the analysis itself (escalate), a
    # different class from worker bookkeeping (poll).
    State.DRAIN: [Event.ORPHAN_TERMINAL_CLAIM, Event.PRIMARY_Q_UNVERIFIED,
                  Event.NOTE_LAYER_GAP, Event.OPEN_HYPOTHESIS_AT_CLOSE,
                  Event.DISCOVERY_UNCONSUMED,
                  Event.GLOBAL_CONTRADICTION, Event.ANOMALY_DETECTED,
                  Event.ORACLE_CASE_RED,
                  Event.STUCK_WORKERS_PRESENT, Event.ACTIVE_WORKERS_PRESENT,
                  Event.DRAIN_CLEAN],
    # SCHEDULE: dispatchable work first, then saturation, then WHY nothing
    # is dispatchable (#495 failure artifacts, #497 ladder flavors), then
    # the catch-all (reachable: opens==0 + partials>0 + slots==0).
    # #595: STUCK_WORKERS_PRESENT at index 2 — silent-detect fires BEFORE
    # the saturation/failure/ladder tail so a stuck worker can never be
    # masked by an unblocked-open claim whose dispatch would collide.
    # #342: VERIFY_STALE at index 0 — a PARTIAL fact older than
    # VERIFY_STALE first (the verifier can never be starved), then
    # PARTIALS_AND_FREE_SLOT BEFORE claim dispatch (#484 completion:
    # maker-checker interleave — verify what exists before making more;
    # the seven-round starved-verifier failure mode is this slot's old
    # order). WORK_AND_FREE_SLOT follows; verification landing consumes
    # the partials so the next tick returns to DISPATCH.
    # issue-1005 S8: the dispatch-reject feedback pair now sits at the
    # FRONT (pushing the indexes above down — the prepend precedent, the
    # insert-before-saturation shape): the verdict whose dispatch
    # the gate keeps refusing must never mask the feedback, so
    # escalation (REJECT_RETRY_EXHAUSTED, terminal BLOCKED) precedes the
    # backoff (REJECT_SEEN, PARK) and both precede the
    # verify-forcing flavors. When the feedback is silent the probe list
    # reads exactly as before.
    State.SCHEDULE: [Event.REJECT_RETRY_EXHAUSTED, Event.REJECT_SEEN,
                     Event.VERIFY_STALE, Event.DEBT_GATE,
                     Event.PARTIALS_AND_FREE_SLOT, Event.WORK_AND_FREE_SLOT,
                     Event.STUCK_WORKERS_PRESENT, Event.WORK_NO_FREE_SLOT,
                     Event.FAILURE_ARTIFACTS_DUE,
                     Event.LADDER_EXHAUSTED_BLOCKER, Event.LADDER_REQUIRED_BLOCKER,
                     Event.UNEXPECTED_STATE],
}

TRANSITIONS = {
    (State.SCHEMA, Event.SCHEMA_INVALID): (State.INVALID, _act_invalid),
    (State.SCHEMA, Event.WORK_PENDING): (State.SCHEDULE, None),
    (State.SCHEMA, Event.DRAINED): (State.DRAIN, None),
    (State.DRAIN, Event.ORPHAN_TERMINAL_CLAIM): (State.BLOCKED, _act_orphans),
    (State.DRAIN, Event.PRIMARY_Q_UNVERIFIED): (State.SATURATED, _act_pq_unverified),
    (State.DRAIN, Event.NOTE_LAYER_GAP): (State.DISPATCH_VERIFIER, _act_note_gap),
    (State.DRAIN, Event.OPEN_HYPOTHESIS_AT_CLOSE): (State.BLOCKED, _act_open_hypothesis),
    (State.DRAIN, Event.DISCOVERY_UNCONSUMED): (State.DISPATCH, _act_discovery),
    (State.DRAIN, Event.GLOBAL_CONTRADICTION): (State.BLOCKED, _act_contradiction),
    (State.DRAIN, Event.ANOMALY_DETECTED): (State.BLOCKED, _act_anomaly),
    # #98: worker predicates on the drained claim face — one #595 stuck
    # semantics shared with SCHEDULE (same builder: stuck report + #607
    # reopen), plus the DRAIN-only busy-poll face for live workers.
    (State.DRAIN, Event.STUCK_WORKERS_PRESENT): (State.BLOCKED, _act_stuck_workers),
    (State.DRAIN, Event.ACTIVE_WORKERS_PRESENT): (State.SATURATED, _act_active_workers),
    # #108: the acceptance face escalates — a red/pending-instrumented case
    # means the analysis is wrong or unfinished, BLOCKED (fix + re-run the
    # runner), never a poll verdict.
    (State.DRAIN, Event.ORACLE_CASE_RED): (State.BLOCKED, _act_oracle_red),
    (State.DRAIN, Event.DRAIN_CLEAN): (State.CONVERGED, _act_converged),
    (State.SCHEDULE, Event.VERIFY_STALE): (State.DISPATCH_VERIFIER, _act_verify_stale),
    (State.SCHEDULE, Event.DEBT_GATE): (State.DISPATCH_VERIFIER, _act_debt),
    (State.SCHEDULE, Event.WORK_AND_FREE_SLOT): (State.DISPATCH, _act_dispatch_top),
    (State.SCHEDULE, Event.PARTIALS_AND_FREE_SLOT): (State.DISPATCH_VERIFIER, _act_verify_partials),
    (State.SCHEDULE, Event.STUCK_WORKERS_PRESENT): (State.BLOCKED, _act_stuck_workers),
    (State.SCHEDULE, Event.WORK_NO_FREE_SLOT): (State.SATURATED, _act_saturated_queue),
    (State.SCHEDULE, Event.FAILURE_ARTIFACTS_DUE): (State.BLOCKED, _act_failure_analysis),
    (State.SCHEDULE, Event.LADDER_REQUIRED_BLOCKER): (State.BLOCKED, _act_all_blocked),
    (State.SCHEDULE, Event.LADDER_EXHAUSTED_BLOCKER): (State.BLOCKED, _act_all_blocked),
    (State.SCHEDULE, Event.UNEXPECTED_STATE): (State.SATURATED, _act_unexpected),
    # issue-1005 S8: the dispatch-reject feedback pair — the backoff
    # PARKs (the legal-idle verdict face; the wake condition rides the
    # action), the exhaustion goes terminal BLOCKED whose action names
    # the disposition word (the algebra's route-ledger gate word; no new
    # vocabulary entry). Rows, not branches — the STATE_TABLE pattern.
    (State.SCHEDULE, Event.REJECT_RETRY_EXHAUSTED): (State.BLOCKED, _act_reject_exhausted),
    (State.SCHEDULE, Event.REJECT_SEEN): (State.PARK, _act_reject_backoff),
}

# SCHEMA -> one stage -> verdict; the bound is a cycle guard, not a semantic.
_MACHINE_MAX_STEPS = 4


def _run_machine(snap: _DecideInputs):
    """Drive the declared machine over one snapshot: probe the stage's
    events in STAGE_PROBES order, take the first fire, follow TRANSITIONS,
    stop at a verdict state. Fail-closed on table gaps → the pre-#443
    'Unexpected state' fallback (never silently report progress)."""
    state = State.SCHEMA
    for _ in range(_MACHINE_MAX_STEPS):
        event = None
        for candidate in STAGE_PROBES[state]:
            if _EVENT_PREDICATES[candidate](snap):
                event = candidate
                break
        transition = TRANSITIONS.get((state, event)) if event is not None else None
        if transition is None:
            break  # undeclared (state, event): conservative fallback below
        state, build_action = transition
        if state in VERDICTS:
            return state, build_action(snap)
    return State.SATURATED, _act_unexpected(snap)


def _degenerate_reason(workspace: Path) -> str | None:
    """#306 emptiness-grade identity: the payload face of the #240 markers.

    #240 made identity fail-closed on marker ABSENCE; an existing-but-empty
    (or key-less) task_spec.yaml + an empty claim-register.yaml still
    drained to a WRONG CONVERGED — key-absent/[] parses to "feature
    unused", zero primary_questions leaves every DRAIN gate silent.

    The intake stamp IS the discriminator (what init writes): kunglao-init's
    oracle-anchor intake runs BEFORE every scaffold write (blank anchors
    refuse the scaffold, RC_PENDING_DECISIONS), and claim-register.yaml is
    born with the [initialized] header + structural seed claims. So a
    healthy workspace always carries EITHER live primary questions OR the
    three non-blank anchors in task_spec.yaml OR claims in the register;
    only the BOTH-EMPTY payload pair means intake never really happened or
    the contract files rotted — refused as a hard error (EXIT_EMPTY_
    WORKSPACE), never a verdict. A pre-intake template scaffold stays
    verdictable: the template ships a live placeholder primary question.

    Fail-open to the existing byte space: unreadable bytes (yaml errors,
    OSError) return None — the #99 CRASHED face owns corruption; this
    probe only refuses DEMONSTRABLY empty payloads. (#275 split: silence
    about data is #99's face; absence of data is ours.)

    Lives inside decide() (not only _require_workspace) because kunglao.py
    cmd_decide, kunglao-decide and kunglao_resume call cc.decide()
    directly — the router face must never read a CONVERGED off a rotted
    workspace either.
    """
    try:
        reg = _load_yaml(workspace / "claim-register.yaml")
        if isinstance(reg, dict) and reg.get("claims"):
            return None  # live register — verdictable, whichever spec shape
        spec = _load_task_spec(workspace)
    except (yaml.YAMLError, OSError):
        return None  # corruption is #99's face (CRASHED), not emptiness
    questions, err = _parse_primary_questions(spec)
    if err or questions:
        return None  # parse error -> INVALID face; live questions -> verdictable
    if len(oracle_anchors.missing(spec)) < len(oracle_anchors.FIELDS):
        return None  # intake stamp present — the contract was answered
    return ("task_spec.yaml carries no live primary_questions and no "
            "oracle-anchor stamp (goal_verbatim / success_criterion / "
            "verification_method) AND claim-register.yaml holds zero "
            "claims — intake never really happened or the contract files "
            "rotted after intake")


def decide(workspace: Path, *, emit_snapshot: bool = True, stop_token: str = "") -> dict:
    reason = _degenerate_reason(workspace)  # #306 emptiness-grade identity
    if reason is not None:
        print(f"ERROR: degenerate kunglao workspace: {workspace} ({reason})", file=sys.stderr)
        raise SystemExit(EXIT_EMPTY_WORKSPACE)
    snap = _decide_inputs(workspace)
    state, action = _run_machine(snap)
    decision, exit_code = VERDICTS[state]
    decision = {
        "decision": decision,
        "exit_code": exit_code,
        "action": action,
        "open_claims": snap.opens,
        "open_count": len(snap.opens),
        "unblocked_open_count": len(snap.unblocked_open),
        "blocked_open_count": len(snap.blocked_claims),
        "failure_blocked": snap.failure_blocked_ids,
        "partial_facts": snap.partials,
        "partial_count": len(snap.partials),
        "anomalies": snap.anomaly_reason(),
        "anomaly_count": len(snap.anomaly_reason()),
        "open_hypotheses": [{"id": h.id, "claim_id": h.claim_id,
                             "competitor_group": h.competitor_group}
                            for h in snap.open_hypotheses()],
        "open_hypothesis_count": len(snap.open_hypotheses()),
        "active_workers": snap.active,
        "free_slots": snap.free_slots,
        "worker_cap": WORKER_CAP,
        "stuck_workers": snap.stuck,
        # W-15 (#444): workers reporting done whose declared artifacts: files
        # are missing / explicitly none. Diagnostic field — decision branches
        # untouched. schema-safe:
        # schemas/convergence-check-output.json additionalProperties: true.
        "done_artifact_violations": snap.done_violations,
        "active_blockers": snap.blockers,
        # M2 completeness diagnostics
        "orphan_claims": snap.orphans,
        "unverified_primary_qs": snap.unverified_pqs,
        "note_layer_gaps": snap.pq_note_gaps,
        "pq_parse_error": snap.pq_error,
    }
    # #108: the honest progress face — per-case red/green/pending counts,
    # ALWAYS present (the issue's primary progress signal, the replacement
    # for open_count in heartbeat reports). Without a verdict file the face
    # carries all-zero counts + an explicit absent marker.
    decision["oracle"] = snap.oracle_face()
    # issue-1005 S8: the reject feedback face, attached ONLY when reject
    # rows exist (the conditional-key precedent — the frozen anchor
    # matrix has no reject-bearing case and stays byte-valid unchanged).
    # The face rides every decision so consumers see the
    # counts, the reason, and the exhausted set in one read.
    _rej = snap.reject_face()
    if _rej["by_claim"]:
        decision["dispatch_rejects"] = {
            "by_claim": _rej["by_claim"],
            "active": _rej["active"],
            "exhausted": _rej["exhausted"],
            "retry_max": _rej["retry_max"],
        }
    # #147: the declared-coverage face — the #128 generalization declaration
    # exactly as the gate read it. Attached ONLY when the workspace carries
    # a coverage contract (goal-operationalization.yaml or task-oracle.yaml);
    # a true-legacy workspace predates the contract and keeps its
    # byte-frozen decide() shape (the #829 conditional-key precedent — the
    # frozen anchor matrix has no contract-bearing case and stays valid
    # without a re-pin).
    op = snap.goal_op()
    if not op["legacy"]:
        cov = snap.coverage_blocks()
        decision["declared_coverage"] = {
            "declared": bool(op["present"] and op["valid"]),
            "generalization": op["generalization"],
            "declared_ts": op["declared_ts"],
            "stamped": bool(op["declared_ts"]),
            "post_dispatch": op["post_dispatch"],
            "armed_cases": len(snap.armed_cases()),
            "status": ("declared" if op["present"] and op["valid"]
                       else "invalid" if op["present"] else "undeclared"),
            "blocks": cov,
        }
    # Verification-debt face, attached only when debt is on the books
    # (conditional-key: zero-debt decisions stay byte-identical to the
    # frozen anchor corpus). Names the highest-debt claim beside the
    # measured total + slope.
    if snap.debt_face()["D"] > 0:
        face = snap.debt_face()
        decision["verification_debt"] = {
            "D": face["D"], "slope": face["slope"], "top": face["top"],
        }
    # #634 Part A: PARK — every open claim waits on an EXTERNAL gate
    # (blocker external:true), no active workers, no partials pending.
    # That is legal idle, not a coerced BLOCKED/DISPATCH that burns ticks
    # on dispatch_gate rejections. Emits reason + wake_condition drawn
    # from the external blockers (revive via mission_stall.revive).
    if decision["decision"] in ("BLOCKED", "DISPATCH"):
        try:
            reg_p = _load_yaml(Path(workspace) / "claim-register.yaml")
            opens_p = [c for c in (reg_p.get("claims") or [])
                       if str(c.get("status") or "").upper() == "OPEN"]
            ext = [c for c in opens_p
                   if c.get("blocked") and c.get("external")]
            if (opens_p and len(ext) == len(opens_p)
                    and not snap.partials and snap.active == 0):
                wake = "; ".join(
                    f"{c.get('id')}: {c.get('blocker')}" for c in ext)
                decision["decision"] = "PARK"
                decision["exit_code"] = EXIT_PARK
                decision["reason"] = ("all open claims gated on external "
                                      "blockers; no active workers; no "
                                      "pending partials")
                decision["wake_condition"] = wake
        except (OSError, ValueError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:  # fail-open: advisory PARK downgrade; failure keeps the machine verdict
            warn("park_downgrade", f"{type(exc).__name__}: {exc}")
    # #634: mission-level stall fingerprint — ΔV_m flat K checkpoints while
    # open work remains. Proposal semantics: annotate + emit, never mutate
    # the verdict (P3's Q-table consumes it for ordering). Key attached ONLY
    # when stalled (byte-frozen anchors stay identical otherwise — #829
    # conditional-key precedent).
    try:
        from mission_stall import stall_mission
        ms = stall_mission(workspace, emit=emit_snapshot)
        if ms.get("stalled"):
            decision["mission_stall"] = ms
            # #823-P3: stall response face — THINK bet guidance (always-on
            # since #51). Conditional-key (anchored snapshots stay identical
            # when no stall is present).
            try:
                from think_seat import bets_owed as _bets_owed
                decision["stall_response"] = {
                    "bets_owed": _bets_owed(Path(workspace)),
                    "guidance": ("stall confirmed - file a falsifiable "
                                 "bet via think_seat.file_bet "
                                 "(predicted_observation required); the "
                                 "bet leads the next dispatch"),
                }
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # fail-open: advisory face only
                warn("stall_response", f"{type(exc).__name__}: {exc}")
            if emit_snapshot:
                from kunglao_log import emit as _emit_stall
                _emit_stall(workspace, actor="convergence_check",
                            action="mission_stall",
                            detail=json.dumps(ms, ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # fail-open: fingerprint unavailable → no annotation
        warn("mission_stall_face", f"{type(exc).__name__}: {exc}")
    # #823 A2: N-arm first-order value signals — shadow posture (always-on
    # since #51: the dict gains the `value_signals` key and one shadow emit).
    import rho_checkpoint
    # #829: cross-carrier consistency — CONVERGED may not stand on drifting
    # carriers. Checker exception counts as drift (fail-closed for the
    # CONVERGED verdict only; other decisions unaffected, no deadlock).
    if decision["decision"] == "CONVERGED":
        try:
            from carrier_consistency import check as _carrier_check
            cv = _carrier_check(workspace)
        except Exception as exc:  # noqa: BLE001 — fail-closed via explicit violation: drift includes checker error (#103: intentional blanket, keep)
            cv = {"ok": False,
                  "violations": ["(x) carrier checker error: " + str(exc)]}
        if not cv.get("ok", True):
            if emit_snapshot:
                from kunglao_log import emit as _emit_drift
                _emit_drift(workspace, actor="convergence_check",
                            action="carrier_drift",
                            detail=json.dumps(
                                {"violations": cv["violations"]},
                                ensure_ascii=False))
            decision["decision"] = "DISPATCH"
            decision["exit_code"] = 1
            decision["carrier_drift"] = cv["violations"]
    # issue-136 terminal credit assignment: a CONFIRMED master-green closure
    # writes the task-terminal settlement row — the arc-close credit ledger
    # (enabling chain + premise_corrections, the issue-130 graph read
    # closure-side) into the EXISTING kunglao_log ledger (no new organ).
    # Runs AFTER the carrier-drift gate so a drifted carrier never credits a
    # closure. Fail-open (observability never gates the verdict);
    # emit_snapshot=False (resume read-only contract) never writes; the
    # decide() dict is untouched (byte-frozen anchors — the ledger row IS
    # the artifact). Arc-deduped inside (repeated CONVERGED ticks = one
    # row; settlements after the last row = new arc, fresh row).
    if decision["decision"] == "CONVERGED" and emit_snapshot:
        try:
            from terminal_settlement import write_terminal_settlement
            write_terminal_settlement(workspace)
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # fail-open per issue-275 WARN policy
            warn("terminal_settlement", f"{type(exc).__name__}: {exc}")
        # 1-F1: the end-of-run launch-stash orphan sweep — any
        # runs/dispatch-launch-*.json whose (claim, action_type) never
        # produced a transitions row leaves ONE warn trace at the
        # closure (the settle-side silent-None is the read-face twin).
        # Fail-open; the decide() dict stays untouched (byte-frozen
        # anchors — the trace IS the artifact).
        try:
            from rlvr import launch_stash as _ir_sweep
            _ir_orphans = _ir_sweep.sweep_orphan_launches(workspace)
            # issue-1005 S7: the sweep's return value is finally
            # consumed — every orphan leaves ONE resolution row
            # (settled or refused with a reason) and, unless refused,
            # a quarantine move; fail-open, and the decide() dict
            # stays untouched (byte-frozen anchors)
            from rlvr import orphan_resolver as _orphan_resolver
            _orphan_resolver.resolve(workspace, _ir_orphans)
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # fail-open per issue-275 WARN policy
            warn("orphan_launch_sweep", f"{type(exc).__name__}: {exc}")
    # the settler dispatch face: parked blind-settlement inputs the
    # settler has NOT ruled on yet. Conditional key (byte-frozen anchors
    # stay identical when nothing is parked — the conditional-key
    # precedent above): the orchestrator drains these BEFORE the next
    # worker dispatch, otherwise the loop runs but never settles (the live
    # audit: zero settle events, dispatched_ids empty on every verifier
    # decision).
    try:
        from rlvr import settlement_wire as _wire
        _pending = _wire.pending_settlements(workspace)
        if _pending:
            decision["pending_settlements"] = _pending
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # advisory read face, never the verdict
        warn("pending_settlements", f"{type(exc).__name__}: {exc}")
    # per-file oracle case problems. Conditional key (byte-frozen anchors
    # stay identical when every case loads or no case directory exists):
    # visibility only — a refused case never stops dispatching and is no
    # blocker file, so the verdict machine is untouched. The reporter is a
    # pure read; a failure inside it leaves one rate-limited warning.
    try:
        _case_errors = _oracle_case_errors(workspace)
        if _case_errors:
            decision["oracle_case_errors"] = _case_errors
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # advisory read face, never the verdict
        warn("oracle_case_errors", f"{type(exc).__name__}: {exc}")
    # the growth trigger surface (conditional key — the byte-frozen
    # anchors rule): a BLOCKED decision with un-minted situational
    # unknowns carries the mint-claim trigger rows; any other decision
    # (or a clean pending set) leaves the key ABSENT. Visibility only —
    # the mint action is the orchestrator's authored choice, the
    # machine never mints on its own. A pure read; a failure inside it
    # leaves one rate-limited warning.
    try:
        _mint_rows = mint_pending_surface(workspace)
        if _mint_rows and decision["decision"] == "BLOCKED":
            decision["mint_pending"] = _mint_rows
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # advisory read face, never the verdict
        warn("mint_pending", f"{type(exc).__name__}: {exc}")
    # emit_snapshot=False (resume's #466 read-only contract) must quiesce
    # the #51 always-on recording too: signals are computed and attached
    # identically, but the value/rho persistence stays off (#51 regression:
    # resume appended rho rows + wrote runs/infeasible-state.json).
    result = rho_checkpoint.attach_signals(workspace, decision, emit=emit_snapshot)
    if emit_snapshot:
        if stop_token:
            result["stop_token"] = str(stop_token)
        _emit_decision_snapshot(workspace, result)
        _emit_oracle_case_error_events(workspace,
                                       result.get("oracle_case_errors"))
        # the per-tick audit join row (host=decide): the verdict face the
        # loop just computed, joined with the round's durable rows. The
        # read-only resume contract (emit_snapshot=False) suppresses the
        # whole block, this row included. Fail-open: the row never gates
        # the verdict.
        try:
            from tick_summary import emit_tick_summary
            emit_tick_summary(
                workspace, host="decide",
                decision=str(result.get("decision") or "") or None,
                targets=[str(c.get("id") or "") for c in
                         (result.get("open_claims") or [])
                         if isinstance(c, dict)])
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # observability never gates
            warn("tick_summary", f"{type(exc).__name__}: {exc}")
    return result


def mint_pending_surface(workspace: Path) -> list[dict]:
    """The growth-loop trigger surface: the workspace's un-minted
    situational unknowns (plan_epistemics.pending_mint — derived
    MUST-MASTER unknowns no claim's answers_question covers). [] is the
    clean no-growth verdict. A pure read; faults degrade to [] (the
    surface never blocks the decision)."""
    try:
        import plan_epistemics
        return plan_epistemics.pending_mint(Path(workspace))
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # advisory read face
        warn("mint_pending_surface", f"{type(exc).__name__}: {exc}")
        return []


def _oracle_case_errors(workspace: Path) -> list[dict]:
    """The oracle runner's per-file case problems for this workspace; []
    when it carries no case directory, or one holding only link stubs
    (id + target_pq documents nothing attempts to run). A pure read."""
    cases_dir = Path(workspace).joinpath(*ORACLE_CASES_REL)
    if not cases_dir.is_dir():
        return []
    import oracle_runner
    if not oracle_runner.holds_runner_cases(cases_dir):
        return []
    return oracle_runner.case_errors(cases_dir)


def _emit_oracle_case_error_events(ws, errors) -> None:
    """One ``oracle_case_error`` event per distinct error fingerprint, ever
    (kunglao_log.emit_once keeps the emitted keys, so repeated decisions
    stay quiet). Fail-open: logging must never block the decision."""
    try:
        from kunglao_log import emit_once
        for err in errors or ():
            fingerprint = hashlib.sha256(json.dumps(
                [err["file"], err["case"], err["field"], err["error"]],
                ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
            emit_once(ws, "orchestrator", "oracle_case_error", fingerprint,
                      artifact=f"oracle/cases/{err['file']}",
                      detail=json.dumps({**err, "fingerprint": fingerprint},
                                        ensure_ascii=False, sort_keys=True))
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # fail-open: event emission, never the verdict
        warn("oracle_case_error_emit", f"{type(exc).__name__}: {exc}")


def _emit_decision_snapshot(ws, d: dict) -> None:
    """#818 batch-1: ONE decision_snapshot event per verdict (actor=
    convergence_check): claims status counts + top-5 priority (id, score).
    Fail-open — logging must never block the decision (issue-287 contract)."""
    try:
        reg = _load_yaml(Path(ws) / "claim-register.yaml")
        claims = reg.get("claims") or []
        counts: dict = {}
        for c in claims:
            st = (c.get("status") or "UNKNOWN").upper()
            counts[st] = counts.get(st, 0) + 1
        top: list = []
        try:
            import priority_ratio as pr
            rows = pr.priority_ratio(claims, {}, pr.EvidenceView())
            top = [{"id": r.claim_id, "score": round(float(r.score), 4)}
                   for r in rows[:5]]
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # fail-open: telemetry side channel (top-5 preview inside the snapshot)
            warn("decision_snapshot_top", f"{type(exc).__name__}: {exc}")
            top = []
        from kunglao_log import emit
        snap = {"decision": d.get("decision"), "status_counts": counts,
                "top_priorities": top}
        snap.update({k: d[k] for k in ("pending_settlements", "stop_token")
                     if d.get(k)})
        emit(ws, actor="convergence_check", action="decision_snapshot",
             detail=json.dumps(snap, ensure_ascii=False))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, yaml.YAMLError) as exc:  # fail-open: snapshot emit, issue-287 contract
        warn("decision_snapshot", f"{type(exc).__name__}: {exc}")


def _human(d: dict) -> str:
    lines = []
    lines.append(f"=== CONVERGENCE CHECK: {d['decision']} ===")
    lines.append(f"action: {d['action']}")
    lines.append("")
    lines.append(f"open claims:    {d['open_count']} ({d['unblocked_open_count']} unblocked, {d['blocked_open_count']} blocked)")
    lines.append(f"partial facts:  {d['partial_count']}")
    lines.append(f"workers:        {d['active_workers']}/{d['worker_cap']} active -> {d['free_slots']} free slot(s)")
    if d["stuck_workers"]:
        lines.append(f"stuck (> {_load_worker_lib().STUCK_MINUTES}m): {d['stuck_workers']}")
    if d.get("done_artifact_violations"):
        w15 = [f"{v['worker']} ({v['kind']}: {', '.join(v['missing']) or 'no files'})"
               for v in d["done_artifact_violations"]]
        lines.append(f"w15 (done without files): {'; '.join(w15)}")
    pend = d.get("pending_settlements") or []
    if pend:
        first = pend[0]
        lines.append(f"settler pending: {len(pend)} — dispatch kunglao-settler "
                     f"for {first['claim']} ({first['path']})")
    if d["active_blockers"]:
        lines.append(f"blockers:       {d['active_blockers']}")
    case_errors = d.get("oracle_case_errors") or []
    if case_errors:
        first = case_errors[0]
        lines.append(f"oracle case errors: {len(case_errors)} — "
                     f"{first['file']} (field {first['field'] or 'n/a'}): "
                     f"{first['fix']}")
    o = d.get("oracle")  # #108: the honest progress face (always present)
    if o is not None:
        if o.get("absent"):
            lines.append("oracle cases:   no runner status (absent)")
        else:
            line = (f"oracle cases:   {o['green']} green / {o['red']} red / "
                    f"{o['pending']} pending")
            if o.get("low_discriminativity"):
                line += (f" (low-discriminativity: {o['low_discriminativity']}"
                         f" — strengthen those cases)")
            lines.append(line)
    dc = d.get("declared_coverage")  # #147: the declared-coverage face
    if dc is not None:
        lines.append(f"declared coverage: {dc['status']} "
                     f"(generalization: {dc['generalization']}, "
                     f"armed cases: {dc['armed_cases']})")
    if d.get("failure_blocked"):
        lines.append(f"failure-blocked: {d['failure_blocked']} (run failure_analysis_gate.py <ws> before re-dispatch or NEGATIVE)")
    if d["open_claims"] and d["open_count"] <= 12:
        lines.append("")
        lines.append("open claims:")
        for c in d["open_claims"]:
            flags = []
            if c["blocked"]:
                flags.append("blocked")
            if c["id"] in d.get("failure_blocked", []):
                flags.append("failure-blocked")
            flag = f" [{','.join(flags)}]" if flags else ""
            lines.append(f"  {c['id']:>8}  {c['status']}{flag}")
    return "\n".join(lines)


def _require_workspace(raw: str | None) -> Path:
    """#240 fail-closed workspace resolution: resolve, then require identity.

    A resolved directory without claim-register.yaml AND task_spec.yaml is
    NOT a kunglao workspace — hard error (stderr + exit 64), never a
    verdict. This kills the else-$PWD fallback's silent mis-resolution:
    the empty register it used to accept drained to a WRONG CONVERGED from
    any non-workspace cwd."""
    workspace = _resolve_ws(raw).resolve()
    missing = [name for name in WORKSPACE_MARKERS
               if not (workspace / name).exists()]
    if missing:
        print(f"ERROR: not a kunglao workspace: {workspace} "
              f"(missing: {', '.join(missing)})", file=sys.stderr)
        raise SystemExit(EXIT_MISSING_WORKSPACE)
    # 0.1.6 version-consistency gate (owner HARD requirement): the CLI
    # analysis face refuses any workspace whose format stamp != the
    # executing skill version — older AND newer — and any marked workspace
    # with no stamp at all. Severity ladder: EMPTINESS-grade workspaces
    # keep the 66 face (their remedy is re-init, not upgrade). Direct
    # decide() callers are NOT gated here (the machine-level API stays
    # verdict-shaped); their entry surfaces are gated upstream
    # (cmd_resume runs the exact-match stale gate first).
    import template_version as _tv
    mismatch = _tv.version_mismatch(workspace)
    if mismatch is not None and _degenerate_reason(workspace) is None:
        print(f"ERROR: {mismatch}. Run: python scripts/kunglao_upgrade.py "
              f"{workspace} — the transactional upgrade is the only path "
              f"to a mismatched-workspace analysis entry.",
              file=sys.stderr)
        raise SystemExit(EXIT_VERSION_MISMATCH)
    return workspace


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="kunglao-agent convergence check - should I dispatch?")
    parser.add_argument("workspace", nargs="?", default=None, help="workspace root")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    workspace = _require_workspace(args.workspace)

    # #99: decide() is untrusted input territory (claim-register.yaml is
    # hand- and hook-edited YAML). An unguarded crash exits rc=1 — the SAME
    # byte as EXIT_DISPATCH — so rc-based consumers read the crash as
    # "dispatch now". Contain it: distinct EXIT_CRASHED byte, machine-
    # readable stdout, traceback preserved on stderr.
    try:
        d = decide(workspace)
    except Exception:  # noqa: BLE001 — #99: any crash must leave the decided-state byte space
        import traceback
        traceback.print_exc()
        print(json.dumps({"decision": "CRASHED"}, ensure_ascii=False))
        return EXIT_CRASHED
    _append_ledger(workspace, d)  # silent side channel for convergence_health.py
    # issue-282: refresh the rendered progress.txt timeline at the checkpoint —
    # the snapshot append above is the tick-axis writer, so this is the one
    # place the render is guaranteed to be in lockstep with the axis.
    # Fail-open: a render failure never blocks the decision (issue-287 contract
    # shape: observability side channel).
    try:
        from progress_timeline import render_and_repair
        render_and_repair(workspace)
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:  # fail-open, never silent: the
        # render face skips leave their own stderr trace inside; this arm
        # covers a render-face CRASH, observed per the issue-275 WARN policy.
        print(f'[kunglao-agent] progress timeline render skipped: {exc!r}',
              file=sys.stderr)
    # #287 observability: mirror the convergence decision to the structured
    # event log. #459: detail now carries the decision plus the counts a
    # `kunglao_log --tail` diagnosis needs (no second read of the register).
    # Guarded — logging must never block the decision.
    try:
        from kunglao_log import emit
        emit(workspace, actor="orchestrator", action="converge",
             detail=(f"{d['decision']} open={d['open_count']} "
                     f"partial={d['partial_count']} slots={d['free_slots']} "
                     f"workers={d['active_workers']}"),
             exit=d["exit_code"])
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:  # fail-open: event-log mirror, #287
        warn("converge_mirror", f"{type(exc).__name__}: {exc}")
    if args.json:
        print(json.dumps(d, indent=2, ensure_ascii=False))
    else:
        print(_human(d))
    return d["exit_code"]




# ------------------------------------------------------- session constitution
# The once-per-session CONSTITUTION (static decision semantics) moved here
# from the retired /loop prompt face: convergence_check owns the decision
# semantics, so the human-language rendering rides it. The SessionStart
# hook injects it; deterministic for a given workspace.

def _difficulty_guidance(ws: str) -> str:
    """the difficulty-aware red-team rigor line ("" below hard).

    Guidance-only surface: the difficulty_thresholds policy decides whether
    the tier carries associated_task_consistency; a below-hard tier (and any
    resolution failure) keeps the prompt unchanged — guidance must never
    complexify simple samples."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from difficulty_thresholds import guidance_line
        line = guidance_line(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:  # guidance must never break the prompt build
        warn("difficulty_guidance", f"{type(exc).__name__}: {exc}")
        return ""
    return f"\n   → {line}" if line else ""


def constitution(ws: str) -> str:
    """(a) The once-per-session CONSTITUTION — the static decision
    semantics carried out of the cron body. Injected by the SessionStart
    hook; deterministic for a given workspace so sessions are comparable.
    """
    skill_dir = Path(__file__).resolve().parent.parent  # kunglao-agent/
    cc = str(skill_dir / "scripts" / "convergence_check.py")
    go = str(skill_dir / "scripts" / "goal_operationalization.py")
    orr = str(skill_dir / "scripts" / "oracle_runner.py")
    diff_line = _difficulty_guidance(ws)
    return f"""[kunglao-agent CONSTITUTION — injected once per session; the cron heartbeat no longer repeats it]
Decision semantics (run `python {cc} {ws} --json`, read `decision`, then act — every decision MUST produce a convergence-advancing action; no action = idle fault):
   DISPATCH   -> dispatch priority_ratio.py top action, no idling
   DISPATCH_VERIFIER -> dispatch the verifier the decision names
   BLOCKED    -> self-recover (resolve / stale_blocker_prune) or reactivate the failed claim
                 worker death: any runs/.worker-death-*.json surfaced by the decision/stuck report ->
                 dispatch a RESUME claim per record: read its artifacts list FIRST, verify + absorb
                 the existing products, continue from where the worker died — do NOT redo from zero
                 growth: a decision carrying mint_pending names the un-minted situational unknowns —
                 propose each as pq_id + question + candidates (2+ real competitors) + promotion_gate
                 and mint through plan_epistemics --mint-file (the machine validates and books entropy;
                 a judgeable sub-goal with no instrument takes orchestration.mint_oracle: AUTHOR the
                 case YAML yourself, mint_oracle_case.py --case-file validates and arms it)
                 verification-undeclared BLOCKED (zero open claims, action names empty
                 goal-operationalization.yaml fields) -> complete the PRE-DISPATCH CONTRACT; there
                 is no claim to self-recover while the delivery contract is unaudited
   DEFERRED   -> check whether reactivation is possible (e.g. VM reachable again -> restore the claim)
   PARK       -> legal idle on external gates: record the wake_condition, then stop the heartbeat
                 (revive via mission_stall.py when the wake condition is met); a tick rc=2 with
                 idle_circuit_breaker is a MANDATORY stop — do not re-tick through it
   SATURATED  -> poll all active workers (no idle waiting)
   CONVERGED  -> run the closing checklist (blind_gate sign-off spot-check + kunglao-verify.py L1
                 re-run) + handoff-check PASS first, then stop the heartbeat (no cleanup before
                 convergence — deletion breaks dispatch)
PRE-DISPATCH CONTRACT (do once, before the first dispatch — while it is unaudited EVERY decide is
BLOCKED and CONVERGED is unreachable, no matter how good the deliverable is):
   1. goal-operationalization.yaml passes `python {go} <ws>/goal-operationalization.yaml`
      (draft: true = unaudited: fill deliverables/acceptance/not_done/diff_vs_verbatim/
      probe_cases/constraint_witness (every not_done row needs a check: probe or a
      none: reason), validate, then --stamp-dispatch — it is append-only after the
      stamp).
   2. The declared probe cases are ARMED (oracle/ case files + oracle/client.py) and green:
      `python {orr} <ws> --json` — with generalization required|unknown, zero armed cases
      keeps CONVERGED closed even after the operationalization passes.
WRITE CONTRACTS (the guards refuse and the FIRST refusal burns wall — know them up front):
   facts/F<NNN>.md MUST carry frontmatter id: F<NNN> + type: fact + title + status;
   claim-register.yaml ONLY via scripts/ws_yaml.py set|del — direct Bash/Edits are refused (#516).
Per-turn output contract: every loop turn lands ONE structured ledger action row
(kunglao_log actor=event_loop action=policy_action) naming what the turn advanced
(dispatched/probed/reanchored/waited); a turn with none = idle fault.
Worker pings use SendMessage "[ping HH:MM] step? stuck? eta?" and append replies to
runs/.ping-log.jsonl (isolation boundary: no agent teams; the orchestrator->worker ping is the
sanctioned channel).{diff_line}"""


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
