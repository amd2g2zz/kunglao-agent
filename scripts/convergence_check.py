# -*- coding: utf-8 -*-
"""convergence_check.py — THE read-only convergence predicate (re #1304).

The decide() dispatch state machine is retired: the outer loop is the
four-step policy loop (scripts/event_loop.py chain_cycle) and its
environment terminal judgment consumes ``converged(workspace)``. This
module is a pure read face:

  converged(workspace) -> bool
      THE convergence predicate: the DRAIN stage is clean — schema valid,
      no open claim and no partial fact, and none of the completeness /
      hypothesis / contradiction / anomaly / oracle / worker gates fire.
      Never dispatches, never writes; a read fault fails closed.

  decision_face(workspace) -> dict
      the read-only decision face the monitor/eval faces parse:
      ``decision`` is CONVERGED (the predicate holds) or DISPATCH (work
      remains) plus the work counters the pulse displays.

The module also keeps the read-only helpers other faces import
(_parse_primary_questions, partial_fact_ages, _active_blockers,
_open_claims, _append_ledger, record_operator_action, constitution).

CLI:
  python scripts/convergence_check.py <workspace>          # human-readable
  python scripts/convergence_check.py <workspace> --json   # machine-readable

Exit codes: 0 = CONVERGED, 1 = DISPATCH, 64 = missing workspace,
65 = crashed on the decision face, 66 = empty workspace, 67 = version
mismatch. (scripts/contracts.py owns the byte values.)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
# #342: the VERIFY_STALE threshold (single source, liveness_policy #597),
# wall-clock minutes — the retired tick unit re-expressed (rc7 s0c).
from liveness_policy import (  # noqa: F401 — re-exported for the #342 face
    VERIFY_STALE_MINUTES as _VERIFY_STALE_MINUTES_DEFAULT)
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
from contracts import (EXIT_CONVERGED, EXIT_CRASHED,  # noqa: E402
                       EXIT_DISPATCH, EXIT_EMPTY_WORKSPACE,
                       EXIT_MISSING_WORKSPACE, EXIT_VERSION_MISMATCH)


from harness_common import utc_now  # #863 Family F: single source (was a local def)
import oracle_anchors  # noqa: E402  # #306: the intake stamp vocabulary (task_spec anchors)
from kunglao_log import warn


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


def _verify_stale_minutes() -> float:
    """#342 threshold: the declared switch, default from liveness_policy."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    return runtime_switches.get_float("KUNGLAO_VERIFY_STALE_MINUTES")


def _effective_stale_minutes(workspace: Path) -> float:
    """The policy stale threshold. The refutation-fold cadence
    multiplier retired with the frozen transition ledger; the
    policy threshold stands undivided."""
    # the refutation fold retired with the frozen transition ledger
    # the cadence multiplier is gone, the policy threshold
    # stands undivided
    return _verify_stale_minutes()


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
                      threshold_min: float | None = None,
                      now: datetime | None = None) -> list[dict]:
    """#342: age (in wall-clock minutes) of every PARTIAL fact.

    THE single age reader for both #342 consumers — the VERIFY_STALE event
    (this module) and the verify_backlog face
    (scripts/verify_backlog_face.py) — so the threshold cannot drift.

    Age field choice (the issue's "frontmatter created, or last verify
    attempt — pick the field that exists"): the anchor is
    max(frontmatter `created`, frontmatter `verified`). `created` is one of
    the 12 MANDATORY schema fields (guaranteed present); `verified` is the
    kunglao extension "date of last L1 pass" (`pending` when none) — it
    resets the staleness clock so a recently L1-verified partial is not
    re-forced through the verifier.

    Fail-open: a missing/unreadable/unparseable fact yields age_minutes=None
    and stale=False (a fact whose age cannot be read never forces
    verification); a future-dated frontmatter clamps to age 0 (clock-skew
    tolerant). `threshold_min` defaults to liveness_policy.VERIFY_STALE_
    MINUTES with the KUNGLAO_VERIFY_STALE_MINUTES env override; `exceeds N`
    is strict.
    """
    if partials is None:
        partials = _partial_facts(workspace)
    # the threshold read point: an explicit threshold_min argument bypasses
    # the fold entirely (the determinism wall for existing pins and callers
    # that own their threshold); the default path reads the effective
    # (multiplied) threshold so every consumer shares one density.
    threshold = threshold_min if threshold_min is not None \
        else _effective_stale_minutes(workspace)
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is not None:
        now = now.astimezone(timezone.utc).replace(tzinfo=None)
    rows: list[dict] = []
    for entry in partials:
        row = {"fact": entry["fact"], "status": entry["status"],
               "age_minutes": None, "stale": False}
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
                row["age_minutes"] = round(age_seconds / 60.0, 1)
                row["stale"] = row["age_minutes"] > threshold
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


# ===================== the read-only convergence predicate =====================
# The decide() dispatch state machine is retired (#1304): the outer loop is
# the four-step policy loop and its environment terminal judgment consumes
# ``converged(workspace)`` below. This face is PURE READS — it computes the
# DRAIN-stage judgment (no open claim, no partial fact, and none of the
# completeness / hypothesis / contradiction / anomaly / oracle / worker
# gates fire) plus the read-only work summary the monitor faces display.
# Never dispatches, never writes.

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
    _anomalies: list | None = field(default=None, repr=False)
    _open_hyps: list | None = field(default=None, repr=False)
    _oracle: dict | None = field(default=None, repr=False)
    _goal_op: dict | None = field(default=None, repr=False)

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


# ---- gate predicates (each is ONE read-only gate) ----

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


def _carrier_drift(s: _DecideInputs) -> bool:
    """#829: a carrier-drift workspace (facts / index / claims disagree)
    is never CONVERGED — the read-only carrier-consistency check."""
    try:
        import carrier_consistency as _ccar
        return not _ccar.check(s.workspace)["ok"]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("convergence_check.carrier_drift", f"{type(exc).__name__}: {exc}")
        return False


#: the DRAIN-stage gates: any firing gate means NOT converged
_DRAIN_GATES = (
    _orphan_terminal, _pq_unverified, _note_layer_gap,
    _open_hypothesis_at_close, _discovery_unconsumed,
    _global_contradiction, _anomaly_detected, _oracle_case_red,
    _stuck_workers_present, _active_workers_present, _carrier_drift,
)


def _workspace_markers_present(ws: Path) -> bool:
    """The identity floor of a verdictable workspace: at least one
    workspace marker exists (claim register, task spec, or facts index)."""
    return ((ws / "claim-register.yaml").exists()
            or (ws / "task_spec.yaml").exists()
            or (ws / "facts" / "_INDEX.md").exists())


def converged(workspace) -> bool:
    """THE read-only convergence predicate: a workspace is CONVERGED when
    the DRAIN stage is clean — the schema is valid, no open claim or
    partial fact remains, and none of the completeness / hypothesis /
    contradiction / anomaly / oracle / worker gates fire. Pure reads;
    never dispatches, never writes; a read fault or a non-workspace
    directory fails closed (not converged) with one canonical warn."""
    ws = Path(workspace)
    if not _workspace_markers_present(ws):
        return False
    if _degenerate_reason(ws) is not None:
        return False
    try:
        snap = _decide_inputs(ws)
        if _pq_schema_invalid(snap) or _work_pending(snap) or not _drained(snap):
            return False
        return not any(gate(snap) for gate in _DRAIN_GATES)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("convergence_check.converged", f"{type(exc).__name__}: {exc}")
        return False


def _firing_gates(s: _DecideInputs) -> list[dict]:
    """The firing DRAIN gates in gate order, each {gate, reason}: the
    read-only reasons a workspace is not CONVERGED. Pure reads."""
    out: list[dict] = []
    if _pq_schema_invalid(s):
        out.append({"gate": "PQ_SCHEMA_INVALID",
                    "reason": f"INVALID task_spec primary_questions: {s.pq_error}"})
    if _orphan_terminal(s):
        ids = [o["id"] for o in s.orphans]
        out.append({"gate": "ORPHAN_TERMINAL",
                    "reason": (f"{len(s.orphans)} orphan terminal claim(s) "
                               f"{ids} have no answers_question")})
    if _pq_unverified(s):
        uv = [u["question"] for u in s.unverified_pqs]
        out.append({"gate": "PQ_UNVERIFIED",
                    "reason": (f"primary_questions {uv} lack PROVEN "
                               f"answering claims")})
    if _note_layer_gap(s):
        out.append({"gate": "NOTE_LAYER_GAP",
                    "reason": (f"primary_questions {s.pq_note_gaps} lack a "
                               f"note with verify_status=passes")})
    if _open_hypothesis_at_close(s):
        hyps = s.open_hypotheses()
        ids = ", ".join(h.id for h in hyps)
        out.append({"gate": "OPEN_HYPOTHESIS_AT_CLOSE",
                    "reason": (f"{len(hyps)} open hypothesis(ies) {ids} — "
                               f"adjudicate before delivery")})
    if _discovery_unconsumed(s):
        out.append({"gate": "DISCOVERY_UNCONSUMED",
                    "reason": s.discovery_reason()})
    if _global_contradiction(s):
        out.append({"gate": "GLOBAL_CONTRADICTION",
                    "reason": s.contradiction_reason()})
    if _anomaly_detected(s):
        out.append({"gate": "ANOMALY_DETECTED",
                    "reason": (f"{len(s.anomaly_reason())} anomaly fact(s) "
                               f"above threshold")})
    if _oracle_case_red(s):
        blocks = list(s.oracle_blocks()) + list(s.coverage_blocks())
        out.append({"gate": "ORACLE_CASE_RED",
                    "reason": "; ".join(b for b in blocks if b)})
    if _stuck_workers_present(s):
        stems = ", ".join(f"{w['worker']} ({w['age_min']}m)"
                          for w in s.stuck)
        out.append({"gate": "STUCK_WORKERS_PRESENT",
                    "reason": f"Stuck worker(s) detected: {stems}"})
    if _active_workers_present(s):
        out.append({"gate": "ACTIVE_WORKERS_PRESENT",
                    "reason": f"{s.active} worker(s) still in flight"})
    if _carrier_drift(s):
        out.append({"gate": "CARRIER_DRIFT",
                    "reason": "carrier drift: facts/index/claims disagree"})
    return out


def decision_face(workspace) -> dict:
    """The read-only decision face the monitor/eval faces parse:
    ``decision`` is CONVERGED (the predicate holds) or DISPATCH (work
    remains); the doc carries the work counters and diagnostics the pulse
    displays, with the firing-gate reasons under ``reasons``/``gates``.
    A degenerate workspace raises SystemExit(EXIT_EMPTY_WORKSPACE) (#306);
    unreadable bytes propagate to the caller's crash face (#99)."""
    ws = Path(workspace)
    if not _workspace_markers_present(ws):
        return {"decision": "DISPATCH", "exit_code": EXIT_DISPATCH,
                "converged": False,
                "action": "not a kunglao workspace — claim-register.yaml "
                          "and task_spec.yaml must exist",
                "gates": [], "reasons": [],
                "open_count": 0, "open_claims": [], "partial_count": 0,
                "free_slots": 0, "active_workers": 0, "stuck_workers": [],
                "failure_blocked": [], "active_blockers": [],
                "done_artifact_violations": []}
    reason = _degenerate_reason(ws)  # #306 emptiness-grade identity
    if reason is not None:
        print(f"ERROR: degenerate kunglao workspace: {ws} ({reason})",
              file=sys.stderr)
        raise SystemExit(EXIT_EMPTY_WORKSPACE)
    snap = _decide_inputs(ws)
    schema_bad = _pq_schema_invalid(snap)
    pending = _work_pending(snap)
    drained = not schema_bad and not pending and _drained(snap)
    if schema_bad:
        gates = [{"gate": "PQ_SCHEMA_INVALID",
                  "reason": f"INVALID task_spec primary_questions: {snap.pq_error}"}]
    elif drained:
        gates = _firing_gates(snap)
    else:
        gates = []
    is_conv = drained and not gates
    if is_conv:
        action = "write the report; the analysis converged"
    elif gates:
        action = ("Cannot CONVERGE: "
                  + "; ".join(g["reason"] for g in gates))
    else:
        action = (f"run the four-step loop: event_loop.py <ws> listen "
                  f"({len(snap.opens)} open claim(s), "
                  f"{len(snap.partials)} partial fact(s))")
    decision = {
        "decision": "CONVERGED" if is_conv else "DISPATCH",
        "exit_code": EXIT_CONVERGED if is_conv else EXIT_DISPATCH,
        "converged": is_conv,
        "action": action,
        "gates": [g["gate"] for g in gates],
        "reasons": gates,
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
        "done_artifact_violations": snap.done_violations,
        "active_blockers": snap.blockers,
        "orphan_claims": snap.orphans,
        "unverified_primary_qs": snap.unverified_pqs,
        "note_layer_gaps": snap.pq_note_gaps,
        "pq_parse_error": snap.pq_error,
        "oracle": snap.oracle_face(),
    }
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
    return decision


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

    Read by decision_face() (raises EXIT_EMPTY_WORKSPACE) and converged()
    (returns False) — no consumer may read a CONVERGED off a rotted
    workspace.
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



def _human(d: dict) -> str:
    lines = [f"=== CONVERGENCE CHECK: {d['decision']} ===",
             f"action: {d['action']}", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="kunglao-agent read-only convergence predicate")
    parser.add_argument("workspace", nargs="?", default=None, help="workspace root")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)
    workspace = _require_workspace(args.workspace)
    try:
        d = decision_face(workspace)
    except Exception:  # noqa: BLE001 — a crash must never read as a decision
        import traceback
        traceback.print_exc()
        print(json.dumps({"decision": "CRASHED"}, ensure_ascii=False))
        return EXIT_CRASHED
    if args.json:
        print(json.dumps(d, indent=2, ensure_ascii=False))
    else:
        print(_human(d))
    return d["exit_code"]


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
    """(a) The once-per-session CONSTITUTION — the static operator
    contract of the four-step policy loop. Injected by the SessionStart
    hook; deterministic for a given workspace so sessions are comparable.
    """
    skill_dir = Path(__file__).resolve().parent.parent  # kunglao-agent/
    cc = str(skill_dir / "scripts" / "convergence_check.py")
    loop = str(skill_dir / "scripts" / "event_loop.py")
    go = str(skill_dir / "scripts" / "goal_operationalization.py")
    orr = str(skill_dir / "scripts" / "oracle_runner.py")
    diff_line = _difficulty_guidance(ws)
    return f"""[kunglao-agent CONSTITUTION — injected once per session]
OUTER LOOP (the one loop; four steps, strictly in order):
   state = env.state(); while not env.terminal(state):
       action = policy.sample(state) -> env.run_chain(action, runner)
       -> policy.observe(result.steps) -> env.state()
OPERATOR INTERFACE (never drive per-turn decisions by hand):
   start: `uv run python {loop} <ws> listen --session <id>`
   query: `uv run python {loop} <ws> status` (armed / session state)
   stop:  terminate the resident loop process
   read-only convergence predicate: `python {cc} <ws> --json` -> CONVERGED | DISPATCH
      CONVERGED -> run the closing checklist (blind_gate sign-off spot-check + kunglao-verify.py
                   L1 re-run) + handoff-check PASS first, then stop the loop process (no cleanup
                   before convergence — deletion breaks dispatch)
      DISPATCH  -> work remains: the resident loop samples the next chain and observes its steps
   worker death: any runs/.worker-death-*.json surfaced by the decision/stuck report ->
                 dispatch a RESUME claim per record: read its artifacts list FIRST, verify + absorb
                 the existing products, continue from where the worker died — do NOT redo from zero
PRE-DISPATCH CONTRACT (do once, before the first dispatch — while it is unaudited the convergence
predicate stays DISPATCH, no matter how good the deliverable is):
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
Worker pings use SendMessage "[ping HH:MM] step? stuck? eta?" and append replies to
runs/.ping-log.jsonl (isolation boundary: no agent teams; the orchestrator->worker ping is the
sanctioned channel).{diff_line}"""


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
