# -*- coding: utf-8 -*-
"""claims_store — the ONE semantic owner of claim-state transitions (#800).

The defect this module closes: claim state was mutated as a side-effect
of gate passage by whoever was passing, with compensation instead of
ownership. `status_defs.py` owns the vocabulary; THIS module owns the
transitions. The dispatch approval+flip+step-open sequence — formerly a
hand-rolled saga across two hook processes compensated by a fail-open
triple undo (undo_dispatch_anchor -> reopen_claim_no_worker ->
cancel_step_open, #623/#624/#690) — is a journalled transaction here.

Ownership contract
------------------
- The declared ``LEGAL_TRANSITIONS`` matrix (status x event -> status)
  is DEFAULT-DENY: every undeclared (from_status, event) pair is
  refused at the store and recorded. Terminal statuses
  (status_defs.TERMINAL) carry no outgoing edges, so PROVEN ->
  IN_PROGRESS cannot happen by construction.
- Every transition — applied, refused, aborted, recovered — lands ONE
  provenance row (``runs/claims-provenance.jsonl``, schema
  ``claims-provenance/1``).
- ``ws_yaml`` stays the serializer (tool-face); this module is the
  semantic mutator. Per-file atomicity is tmp+rename.

The dispatch transaction (chosen mechanism: intent journal + verify)
--------------------------------------------------------------------
``begin_dispatch`` writes the intent journal
(``runs/.claims-intent.json``, schema ``claims-intent/1``) BEFORE the
first write. ``commit_dispatch`` applies the steps — anchor append,
launch stash, ONE atomic register rewrite carrying the status flip +
``evidence_tier_attempted`` + ``dispatch_count`` — marking each step in
the journal as it lands. ``abort_dispatch`` (the reject face) inverts
exactly the applied steps from the journal. ``recover`` (run on store
entry) rolls a journal back when its owner pid is dead or its ts
exceeds the window — a SIGKILL between mutator steps leaves no partial
state after recovery.

Faces
-----
- ``apply(ws, claim, event, actor, ...)``  — the single semantic mutator
- ``begin_dispatch`` / ``commit_dispatch`` / ``confirm_dispatch`` /
  ``abort_dispatch`` / ``recover`` — the dispatch transaction
"""
from __future__ import annotations

import json
import os
import re
import subprocess  # noqa: F401 — (pid liveness uses os.kill; kept for typing parity)
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation

#: the provenance log (append-only JSONL, one row per transition face)
PROVENANCE_REL = Path("runs") / "claims-provenance.jsonl"
PROVENANCE_SCHEMA = "claims-provenance/1"

#: the intent journal (ONE active dispatch intent per workspace — the
#: PreToolUse gate chain is serial for a given dispatch)
JOURNAL_REL = Path("runs") / ".claims-intent.json"
JOURNAL_SCHEMA = "claims-intent/1"

#: the durable dispatch ledger (#800 R2): every dispatch id is minted
#: at the approval point and lands here FIRST — settlement rows,
#: q-cell banks and attribution all foreign-key dispatch_id (stores are
#: projections of ONE keyed ledger; production logs 2026-10-21/22
#: showed the key NULL on 100% of rows, claim-alias everywhere).
DISPATCH_LEDGER_REL = Path("runs") / "dispatch-ledger.jsonl"
DISPATCH_LEDGER_SCHEMA = "dispatch-ledger/1"

#: dispatch transaction roles: a verifier-role dispatch (red-team /
#: settler / verdict-scorer) records ledger liveness only — it never runs
#: the producer OPEN->IN_PROGRESS register step, never writes the producer
#: launch stash, and never counts as a producer committed dispatch.
ROLE_PRODUCER = "producer"
ROLE_VERIFIER = "verifier"
DISPATCH_ROLES = (ROLE_PRODUCER, ROLE_VERIFIER)
#: the dispatch-ledger state a committed verifier-role dispatch lands
VERIFIER_LEDGER_STATE = "verifier"

#: Standard 11 (bounded repetition + ownership transfer): a
#: missing-rollout gap emits at most MISSING_ROLLOUT_REPEAT_LIMIT
#: events — the occurrence AT the limit escalates (ownership
#: transfer); beyond it the emit degrades to silence while the audit
#: keeps reporting every pass. Repetition is not escalation (the
#: production 392-warn lesson).
MISSING_ROLLOUT_REPEAT_LIMIT = 3
MISSING_ROLLOUT_AUDIT_REL = Path("runs") / ".missing-rollout-audit.json"

_Q_CELL_STAMP = "q-cell-obs"

#: the trace kinds ``dispatch_attempts`` reports, in report order
DISPATCH_TRACE_KINDS = ("ledger", "register", "experience", "provenance")

#: the shape of a claim id a trace row may name. Same family as
#: launch_stash._STASH_TOKEN_RE. A value outside this shape is a
#: dirty row, not a claim id.
_CLAIM_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _claim_token(value) -> str | None:
    """Return the claim id a trace row names, or None when the row carries
    no usable id. Only a ``str`` scalar whose stripped text matches
    ``_CLAIM_TOKEN_RE`` qualifies; every other shape (None, list, dict,
    bool, int, a non-conforming string) is dropped rather than
    stringified — a dirty row is skipped, never turned into a phantom
    claim id."""
    if not isinstance(value, str):
        return None
    token = value.strip()
    return token if _CLAIM_TOKEN_RE.match(token) else None

#: a journal older than this (or with a dead owner pid) is recovered
RECOVERY_WINDOW_S = 120.0

#: fallback anchor-log cap (the worker_budget_gates constant when the
#: hooks package is importable)
_ANCHOR_LOG_MAX_ROWS = 32


def _utc_now_z() -> str:
    try:
        from harness_common import utc_now_z
        return utc_now_z()
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # clock-source outage: strftime face
        warn("claims_store.utc_now_z", f"{type(exc).__name__}: {exc}")
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------- the matrix

#: status x event -> status. DEFAULT-DENY: an undeclared pair is
#: refused. Status sets come from status_defs (the vocabulary owner);
#: TERMINAL statuses have NO outgoing edges by construction — this map
#: simply never lists them as a ``from``.
LEGAL_TRANSITIONS: dict[str, dict[str, str]] = {
    # the dispatch approval flip (the transaction's register step uses
    # the same edge; apply() exposes it to non-transaction faces)
    "dispatch": {"OPEN": "IN_PROGRESS"},
    # the reject/recovery face: an unconfirmed dispatch intent unwinds
    "abort_dispatch": {"IN_PROGRESS": "OPEN"},
    # mission_stall suspension — a PARK MUST carry a wake_condition
    # (status_defs carrier-consistency rule (f)); enforced in apply()
    "park": {"OPEN": "PARK", "IN_PROGRESS": "PARK"},
    # mission_stall.revive
    "revive": {"PARK": "OPEN"},
    # #955 censored-env escrow park (rlvr/parking.py) — the protocol
    # writer goes through the ws_yaml single-writer seam; this edge
    # declares the vocabulary for store-level callers. Same wake-
    # condition rule (f), enforced in apply() alongside park.
    "park_censored": {"OPEN": "PARKED", "IN_PROGRESS": "PARKED"},
    # #955 env-repair resume: PARKED's outgoing edge (the unpark face).
    # Restore-to-OPEN is the canonical edge; a claim parked from
    # IN_PROGRESS restores its prior_status through rlvr.parking (the
    # seam carries the exact value), never through this matrix.
    "unpark": {"PARKED": "OPEN"},
    # claim_expiry / stale-blocker faces
    "stale": {"OPEN": "STALE", "IN_PROGRESS": "STALE",
              "PARTIALLY-VERIFIED": "STALE", "PARTIAL": "STALE",
              "PARTIALLY_VERIFIED": "STALE"},
    # superseded_by closure (#59)
    "supersede": {"OPEN": "SUPERSEDED", "IN_PROGRESS": "SUPERSEDED",
                  "PARK": "SUPERSEDED", "PARTIALLY-VERIFIED": "SUPERSEDED",
                  "PARTIAL": "SUPERSEDED", "PARTIALLY_VERIFIED": "SUPERSEDED"},
    # DLQ promotion exhaustion (#36)
    "dead": {"OPEN": "DEAD", "IN_PROGRESS": "DEAD",
             "PARTIALLY-VERIFIED": "DEAD", "PARTIAL": "DEAD",
             "PARTIALLY_VERIFIED": "DEAD"},
    # settlement faces (the decisive register statuses)
    "settle_proven": {"IN_PROGRESS": "PROVEN",
                      "PARTIALLY-VERIFIED": "PROVEN",
                      "PARTIAL": "PROVEN", "PARTIALLY_VERIFIED": "PROVEN"},
    "settle_verified": {"IN_PROGRESS": "VERIFIED",
                        "PARTIALLY-VERIFIED": "VERIFIED",
                        "PARTIAL": "VERIFIED", "PARTIALLY_VERIFIED": "VERIFIED"},
    "settle_negative": {"IN_PROGRESS": "NEGATIVE",
                        "PARTIALLY-VERIFIED": "NEGATIVE",
                        "PARTIAL": "NEGATIVE", "PARTIALLY_VERIFIED": "NEGATIVE"},
    "settle_refuted": {"IN_PROGRESS": "REFUTED",
                       "PARTIALLY-VERIFIED": "REFUTED",
                       "PARTIAL": "REFUTED", "PARTIALLY_VERIFIED": "REFUTED"},
    "settle_deferred": {"OPEN": "DEFERRED", "IN_PROGRESS": "DEFERRED",
                        "PARTIALLY-VERIFIED": "DEFERRED",
                        "PARTIAL": "DEFERRED", "PARTIALLY_VERIFIED": "DEFERRED"},
    # verification-debt face
    "verify_partial": {"IN_PROGRESS": "PARTIALLY-VERIFIED"},
}

TRANSITION_EVENTS = frozenset(LEGAL_TRANSITIONS)


def _resolve_dispatch_role(agent: str, role: str | None, prompt: str = "") -> str:
    """Resolve the transaction role: explicit role wins; otherwise the
    single-source verifier-role agent matcher decides (red-team / settler /
    verdict-scorer agent names never ride the producer transaction)."""
    if role:
        val = str(role).strip().lower()
        if val not in DISPATCH_ROLES:
            raise ValueError(f"unknown dispatch role {val!r} "
                             f"(allowed: {', '.join(DISPATCH_ROLES)})")
        return val
    if str(agent or "").strip() or str(prompt or "").strip():
        try:
            from _hooks_path import load_hooks_lib  # noqa: PLC0415
            lib = load_hooks_lib()
            if lib.is_verifier_role_dispatch({"tool_input": {"name": agent}}, prompt):
                return ROLE_VERIFIER
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # absent hooks: producer posture
            print(f"[kunglao-agent] claims_store WARN (fail-open): "
                  f"_resolve_dispatch_role: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
    return ROLE_PRODUCER


@dataclass(frozen=True)
class TransitionResult:
    """One transition face's outcome (never raises into the caller)."""
    ok: bool
    claim: str
    event: str
    from_status: str | None
    to_status: str | None
    reason: str = ""
    journal_id: str | None = None


def _load_register_doc(ws) -> dict:
    import ws_yaml
    p = Path(ws) / "claim-register.yaml"
    if not p.is_file():
        return {}
    return ws_yaml.yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _save_register_doc(ws, doc: dict) -> None:
    """Atomic register rewrite: tmp + rename (the store's write face)."""
    import ws_yaml
    p = Path(ws) / "claim-register.yaml"
    tmp = p.with_suffix(".yaml.tmp")
    tmp.write_text(ws_yaml.canonical_dump(doc), encoding="utf-8")
    tmp.replace(p)


def _append_provenance(ws, row: dict) -> None:
    p = Path(ws) / PROVENANCE_REL
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        base = {"schema": PROVENANCE_SCHEMA, "ts": _utc_now_z()}
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({**base, **row}, ensure_ascii=False) + "\n")
    except OSError as exc:
        # provenance never blocks the transition face — but never silently
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"provenance append failed ({type(exc).__name__}: {exc})",
              file=sys.stderr)


def append_provenance(ws, row: dict) -> None:
    """Public provenance writer for transition faces outside the store
    (claim_migrator): the same claims-provenance/1 row shape as apply()."""
    _append_provenance(ws, row)


# ------------------------------------------------------------- the mutator

def _emit_terminal_settlement_event(ws, doc, claim: str, event: str,
                                    from_status, edge) -> None:
    """Trigger-bus fix (the terminal-trigger slice): the transition layer
    emits the settlement EVENT itself on every TERMINAL edge.
    register_proven_gate.emit_settlements only ran on the write_guard
    Edit/Write ALLOW path — a terminal transition minted here (the blind
    settler's settle_proven/settle_refuted, any future store caller)
    never woke the settlement bus, and claims born terminal or settled
    out-of-band starved it (80 terminal claims, 1 workspace ever
    emitted a task row). The store's own side effects stay the
    provenance row in apply(); this face is the EVENT (plus
    emit_settlements' fail-open companions, the same suite the
    write_guard path fires for the same state). Fail-open:
    observability never moves the applied transition (the store's
    contract above). Own function so apply() stays under the
    complexity budget — the cage is called after the applied
    transition, never around it."""
    try:
        from status_defs import TERMINAL as _TERMINAL
        if edge in _TERMINAL:
            import copy as _copy
            import ws_yaml as _wsy
            from register_proven_gate import emit_settlements
            old_doc = _copy.deepcopy(doc)
            for c in (old_doc.get("claims") or []):
                if str(c.get("id") or "") == str(claim):
                    c["status"] = from_status
                    break
            emit_settlements(ws, _wsy.canonical_dump(doc),
                             _wsy.canonical_dump(old_doc),
                             actor=f"claims_store:{event}")
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # the event never moves the
        # transition; the face is observability, never state
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"settlement event emit failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def apply(ws, claim: str, event: str, actor: str, *, evidence: str = "",
          wake_condition: str | None = None,
          verification: str = "",
          verification_ts: str | None = None) -> TransitionResult:
    """The single semantic mutator. Looks up (status, event) in the
    matrix; an undeclared pair is refused and recorded. PARK demands a
    wake_condition. The register rewrite is tmp+rename atomic."""
    doc = _load_register_doc(ws)
    target = None
    for c in (doc.get("claims") or []):
        if str(c.get("id") or "") == str(claim):
            target = c
            break
    from_status = str(target.get("status") or "") if target else None
    if target is None:
        res = TransitionResult(False, claim, event, from_status, None,
                               reason="unknown-claim")
        _append_provenance(ws, {"claim": claim, "event": event,
                                "from": from_status, "to": None,
                                "actor": actor, "evidence": evidence,
                                "outcome": "refused", "reason": "unknown-claim"})
        return res
    edge = LEGAL_TRANSITIONS.get(event, {}).get(from_status)
    if edge is None:
        reason = (f"illegal-transition: {from_status or '<none>'} x "
                  f"{event} is not declared in LEGAL_TRANSITIONS")
        res = TransitionResult(False, claim, event, from_status or None,
                               None, reason=reason)
        _append_provenance(ws, {"claim": claim, "event": event,
                                "from": from_status, "to": None,
                                "actor": actor, "evidence": evidence,
                                "outcome": "refused", "reason": reason})
        return res
    if event in ("park", "park_censored") \
            and not (wake_condition or "").strip():
        reason = "wake-condition-required: a PARK must carry a wake_condition"
        _append_provenance(ws, {"claim": claim, "event": event,
                                "from": from_status, "to": edge,
                                "actor": actor, "evidence": evidence,
                                "outcome": "refused", "reason": reason})
        return TransitionResult(False, claim, event, from_status, None,
                                reason=reason)
    if event in ("settle_proven", "settle_verified"):
        # #800 R2 amendment 2 (production 2026-10-21: a PROVEN
        # settlement minted 03:41:02 while the L1 verifier REJECTed 9/9
        # through 03:41:52): a decisive success mint MUST reference its
        # verification record, and the record must not postdate the
        # mint — settlement never precedes or mints around verification.
        if not str(verification or "").strip():
            reason = ("settlement-without-verification: a decisive "
                      "success settlement must reference its "
                      "verification record")
            _append_provenance(ws, {"claim": claim, "event": event,
                                    "from": from_status, "to": None,
                                    "actor": actor, "evidence": evidence,
                                    "outcome": "refused",
                                    "reason": reason})
            return TransitionResult(False, claim, event, from_status,
                                    None, reason=reason)
        if verification_ts and str(verification_ts) > _utc_now_z():
            reason = ("settlement-precedes-verification: verification "
                      f"record {verification_ts} postdates the mint")
            _append_provenance(ws, {"claim": claim, "event": event,
                                    "from": from_status, "to": None,
                                    "actor": actor, "evidence": evidence,
                                    "outcome": "refused",
                                    "reason": reason})
            return TransitionResult(False, claim, event, from_status,
                                    None, reason=reason)
        # verifier integrity: the reference must RESOLVE to
        # a PASSED independent-verification record — "referenced
        # something" is not trust, the record's own verdict face is.
        # Fail-closed: a resolver fault refuses the mint.
        try:
            import verifier_integrity as _vi
            v_ok, _word, v_detail = _vi.resolve_verification(
                ws, claim, verification)
        except Exception as exc:  # noqa: BLE001 — fail-closed by design
            v_ok, v_detail = False, (f"resolver-fault "
                                     f"{type(exc).__name__}: {exc}")
        if not v_ok:
            reason = f"verification-not-passed: {v_detail}"
            _append_provenance(ws, {"claim": claim, "event": event,
                                    "from": from_status, "to": None,
                                    "actor": actor, "evidence": evidence,
                                    "outcome": "refused",
                                    "reason": reason})
            return TransitionResult(False, claim, event, from_status,
                                    None, reason=reason)
    target["status"] = edge
    if event == "park":
        target["wake_condition"] = wake_condition
    _save_register_doc(ws, doc)
    _append_provenance(ws, {"claim": claim, "event": event,
                            "from": from_status, "to": edge,
                            "actor": actor, "evidence": evidence,
                            "outcome": "applied", "reason": ""})
    # Trigger-bus fix: the settlement EVENT rides the transition layer
    # (see _emit_terminal_settlement_event — the face, its companions
    # and its fail-open cage live there, called after the applied
    # transition, never around it)
    _emit_terminal_settlement_event(ws, doc, claim, event, from_status,
                                    edge)
    # Negative-knowledge emit: a decisive failure settlement feeds the
    # class-level dead-end pools (see _record_negative_knowledge — the
    # same cage discipline, called after the applied transition; the
    # event filter lives inside the cage)
    _record_negative_knowledge(ws, claim, event, edge)
    return TransitionResult(True, claim, event, from_status, edge)


def _record_negative_knowledge(ws, claim: str, event: str, edge) -> None:
    """The negative-knowledge emit (the growth loop's T4): a claim
    settling NEGATIVE/REFUTED records ONE class-level dead end attributed
    to the claim, into the pools the method-family sampler reads
    (rlvr.crystallize.crystallize_claim_terminal — resolve_method +
    the replay dedupe are the leaf's own). The store is the same
    substrate the step-level dead ends land in, so a later round of the
    same structural shape inherits the dead end. Fail-open: the dead end
    is derived knowledge, never part of the applied transition."""
    if event not in ("settle_negative", "settle_refuted"):
        return
    try:
        from rlvr.crystallize import crystallize_claim_terminal
        crystallize_claim_terminal(ws, str(claim), str(edge))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # the emit never moves the
        # transition; the face is derived knowledge
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"negative-knowledge emit failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


# ------------------------------------------------- the dispatch transaction

def _journal_path(ws) -> Path:
    return Path(ws) / JOURNAL_REL


def _journal_load(ws) -> dict | None:
    p = _journal_path(ws)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8")) or None
    except (OSError, ValueError):
        return None


def _journal_save(ws, journal: dict | None) -> None:
    """Atomic journal write; ``None`` clears it."""
    p = _journal_path(ws)
    if journal is None:
        try:
            p.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[kunglao-agent] claims_store WARN (fail-open): "
                  f"journal clear failed ({type(exc).__name__}: {exc})",
                  file=sys.stderr)
        return
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(journal, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, ValueError, TypeError):
        return False
    except PermissionError:
        return True


# ----------------------------------------------- the dispatch ledger (#800)

def mint_dispatch_id() -> str:
    """The ONE per-dispatch identity (#800 R2): minted at the approval
    point, journaled, ledgered, foreign-keyed onto every downstream
    row (q-cell pending row, settlement bank, attribution). Same shape
    as the pre-R2 journal id."""
    return uuid.uuid4().hex[:12]


def _ledger_append(ws, dispatch_id: str, claim: str, state: str,
                   *, actor: str = "", reason: str = "") -> None:
    """Append one dispatch-ledger row (append-only, the identity's
    durable home). Fail-open telemetry with a stderr WARN — never
    raises into the gate/tick caller."""
    p = Path(ws) / DISPATCH_LEDGER_REL
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        row = {"schema": DISPATCH_LEDGER_SCHEMA, "ts": _utc_now_z(),
               "dispatch_id": str(dispatch_id or ""),
               "claim": str(claim), "state": str(state),
               "actor": str(actor or "")}
        if str(reason or ""):
            row["reason"] = str(reason)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"dispatch-ledger append failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def _iter_ledger_rows(ws) -> list:
    """Every parseable ledger row (unreadable/blank/dirty lines skip —
    the ledger is append-only and must never break a reader)."""
    p = Path(ws) / DISPATCH_LEDGER_REL
    if not p.is_file():
        return []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"dispatch-ledger read failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return []
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            row = json.loads(ln)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _audit_state_load(ws) -> dict:
    """The per-dispatch occurrence ledger (Standard 11's counter
    face). Fail-open: an unreadable state counts from zero — the
    bounded face degrades to a fresh count, never a crash."""
    p = Path(ws) / MISSING_ROLLOUT_AUDIT_REL
    if not p.is_file():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _audit_state_save(ws, state: dict) -> None:
    """Fail-open: the repetition ledger never breaks the audit tick."""
    p = Path(ws) / MISSING_ROLLOUT_AUDIT_REL
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(p)
    except OSError as exc:
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"missing-rollout audit-state save failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)


def _committed_rows(ws, claim: str) -> list[dict]:
    """Read committed dispatches in order, excluding rolled-back attempts."""
    rows = [row for row in _iter_ledger_rows(ws)
            if str(row.get("claim") or "") == str(claim)]
    aborted = {row.get("dispatch_id") for row in rows
               if row.get("state") == "aborted"
               and isinstance(row.get("dispatch_id"), str)}
    return [row for row in rows if row.get("state") == "committed"
            and str(row.get("dispatch_id") or "") not in aborted]


def latest_committed_dispatch(ws, claim: str) -> dict | None:
    """Resolve the latest committed, non-aborted dispatch for settlement."""
    rows = _committed_rows(ws, claim)
    return rows[-1] if rows else None


def committed_dispatch_ids(ws, claim: str) -> list[str]:
    """Resolve every committed, non-aborted dispatch ID in ledger order."""
    return [str(row["dispatch_id"]) for row in _committed_rows(ws, claim)
            if row.get("dispatch_id")]


def _jsonl_dicts(path: Path) -> list:
    """Every parseable object row of one JSONL file. An absent file reads
    as empty; an unreadable one warns on stderr and reads as empty — a
    trace reader never raises."""
    if not path.is_file():
        return []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"{path.name} read failed ({type(exc).__name__}: {exc})",
              file=sys.stderr)
        return []
    from kunglao_log import iter_jsonl
    return [row for row in iter_jsonl(text.splitlines())
            if isinstance(row, dict)]


def _positive_count(value) -> bool:
    try:
        return int(value or 0) > 0
    except (TypeError, ValueError):
        return False


def _register_dispatch_claims(ws) -> list:
    """Ids of the claims whose register row carries ``dispatch_count`` > 0.
    A failed register read warns on stderr and yields none — the other
    traces still stand."""
    try:
        doc = _load_register_doc(ws)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # trace reader, never the caller
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"register read failed for the dispatch-count trace "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
        return []
    claims = doc.get("claims") if isinstance(doc, dict) else None
    return [c.get("id") for c in claims or []
            if isinstance(c, dict) and _positive_count(c.get("dispatch_count"))]


def _attempt_traces(ws):
    """Yield ``(kind, claim)`` for every persisted trace of a dispatch
    attempt, one pair per trace row."""
    from rlvr import consolidated_ledger
    for row in _iter_ledger_rows(ws):
        yield "ledger", row.get("claim")
    for claim in _register_dispatch_claims(ws):
        yield "register", claim
    for row in consolidated_ledger.read(ws, "experience",
                                        schema_prefix=_Q_CELL_STAMP):
        if row.get("source") == "dispatch":
            yield "experience", row.get("claim")
    for row in _jsonl_dicts(Path(ws) / PROVENANCE_REL):
        if row.get("event") in ("dispatch", "abort_dispatch"):
            yield "provenance", row.get("claim")


def dispatch_attempts(ws) -> dict:
    """Claim id -> the trace kinds showing a dispatch of the claim was
    attempted, for every claim with at least one. The union of four
    persisted traces, because no single one survives every workspace
    generation:

      ledger      runs/dispatch-ledger.jsonl, a row of ANY state
      register    claim-register.yaml ``dispatch_count`` > 0
      experience  runs/experience.jsonl q-cell rows with source=dispatch
      provenance  runs/claims-provenance.jsonl, event dispatch/abort_dispatch

    A committed dispatch is itself an attempt (ledger kind); a caller
    that needs the attempted-but-uncommitted set excludes the claims
    ``latest_committed_dispatch`` resolves. Kinds come back in
    ``DISPATCH_TRACE_KINDS`` order. Tolerant: absent files read as empty,
    a row whose claim is not a usable id (wrong shape or out-of-token
    text) is skipped — never stringified into a phantom key — and a
    failed register read leaves the other three traces standing."""
    found: dict = {}
    for kind, claim in _attempt_traces(ws):
        cid = _claim_token(claim)
        if cid:
            found.setdefault(cid, set()).add(kind)
    return {cid: [k for k in DISPATCH_TRACE_KINDS if k in kinds]
            for cid, kinds in found.items()}


def dispatch_failure_reason(ws, claim: str) -> str:
    """The claim's recorded dispatch outcome word: the ``reason`` of its
    latest dispatch-failure record — a failed commit lands on the dispatch
    ledger (``step-<name>-failed``) and an abort/legacy failure on the
    provenance log (an abort records its reason) — the infrastructure-
    outcome carrier the settlement's censoring classifier reads. "" when
    the latest row is not a failure (a claim that recovered and settled
    keeps its terminal outcome) or no failure exists."""
    token = _claim_token(claim)
    latest = None
    for row in _jsonl_dicts(Path(ws) / PROVENANCE_REL):
        if _claim_token(row.get("claim")) == token:
            latest = row
    candidates: list[tuple[str, int, str]] = []
    prov_is_failure = latest is not None and str(latest.get("event")) in (
        "dispatch", "abort_dispatch") and str(latest.get("outcome")) \
        in ("failed", "aborted")
    if prov_is_failure:
        candidates.append((str(latest.get("ts") or ""), 0,
                           str(latest.get("reason") or "")))
    prov_latest_ts = None if (latest is None or prov_is_failure) \
        else str(latest.get("ts") or "")
    led_latest = None
    for row in _iter_ledger_rows(ws):
        if _claim_token(row.get("claim")) == token:
            led_latest = row
    if led_latest is not None and str(led_latest.get("state")) in (
            "failed", "aborted") and str(led_latest.get("reason") or ""):
        led_ts = str(led_latest.get("ts") or "")
        if prov_latest_ts is None or led_ts > prov_latest_ts:
            candidates.append((led_ts, 1, str(led_latest.get("reason") or "")))
    if not candidates:
        return ""
    # latest ts wins; the ledger is the failure channel on a second tie
    return max(candidates, key=lambda c: (c[0], c[1]))[2]


def _marked_settlement(ws, claim: str) -> bool:
    """True when the claim's round-credit settlement carries a
    censored/pending marker — a close that recorded its no-mass route is
    a settlement, never the silent gap the audit hunts. Fail-open: an
    unreadable ledger reads as unmarked (the gap stands, loud)."""
    try:
        from rlvr import ledger as _rl  # noqa: PLC0415 — lazy sibling
        st = (_rl.fold(ws, f"round_credit/{claim}") or {}).get("settlement")
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # fail-open telemetry
        warn("claims_store.marked_settlement", f"{type(exc).__name__}: {exc}")
        return False
    if not isinstance(st, dict):
        return False
    return bool(st.get("censored") or st.get("pending_no_mass"))


def _settled_quietly(ws, did: str, claim: str) -> bool:
    """The missing-rollout audit's quiet predicate: the dispatch bank
    already carries rows, or the claim's settlement carries a
    censored/pending marker (a close that recorded its no-mass route is
    a settlement). An UNREADABLE bank log reads quiet (fail-open skip,
    never a false alarm)."""
    if did:
        try:
            from rlvr import q_cells  # noqa: PLC0415 — lazy sibling
            bm = q_cells.banked_mass(ws, did)
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # fail-open
            warn("claims_store.settled_quietly", f"{type(exc).__name__}: {exc}")
            bm = None
        if bm is None or bm[2] > 0:
            return True
    return _marked_settlement(ws, claim)


def audit_missing_rollouts(ws) -> list:
    """#800 R2 amendment 4 — the missing-rollout audit. Production
    C-005 (2026-10-21 android run): a dispatched claim went PROVEN
    with NO settlement row and NO warn — the silent lie. Rule: every
    COMMITTED dispatch whose claim is now TERMINAL must have a banked
    settlement row matched by the REAL dispatch id (the ledger id is the
    one key; a claim-id alias is not consulted); a gap
    emits ONE ``missing_rollout`` event (loud).
    Fail-open telemetry: never raises into the settle tick."""
    gaps: list = []
    try:
        from status_defs import TERMINAL
        doc = _load_register_doc(ws)
        statuses = {str(c.get("id") or ""):
                    str(c.get("status") or "").upper()
                    for c in (doc.get("claims") or [])}
        committed: dict = {}
        for row in _iter_ledger_rows(ws):
            if row.get("state") == "committed":
                committed[str(row.get("claim") or "")] = row
        state = _audit_state_load(ws)
        for claim, row in committed.items():
            if statuses.get(claim) not in TERMINAL:
                continue  # in-flight: owes no settlement yet
            did = str(row.get("dispatch_id") or "")
            # quiet = banked rows exist, or the close recorded a
            # censored/pending marker (see _settled_quietly). A claim-id
            # alias is NOT consulted: the ledger id is the one key.
            if _settled_quietly(ws, did, claim):
                continue
            # Standard 11: count per dispatch, escalate once, degrade
            key = did or f"claim:{claim}"
            occurrence = int(state.get(key, 0)) + 1
            state[key] = occurrence
            gaps.append({"claim": claim, "dispatch_id": did,
                         "reason": "committed-dispatch-never-banked",
                         "occurrence": occurrence})
            if occurrence > MISSING_ROLLOUT_REPEAT_LIMIT:
                continue  # degraded: bounded silence post-escalation
            try:
                (Path(ws) / "runs" / "logs").mkdir(parents=True,
                                                   exist_ok=True)
                from kunglao_log import emit
                emit(Path(ws), "orchestrator", "missing_rollout",
                     claim=claim,
                     detail=json.dumps(
                         {"dispatch_id": did,
                          "reason": "committed-dispatch-never-banked",
                          "occurrence": occurrence,
                          "escalated": occurrence ==
                          MISSING_ROLLOUT_REPEAT_LIMIT,
                          "evidence": "production C-005 shape "
                                      "(2026-10-21 android run): "
                                      "dispatched + PROVEN, no "
                                      "settlement, no warn"},
                         ensure_ascii=False))
            except (ImportError, OSError, ValueError, KeyError,
                    TypeError, AttributeError, RuntimeError) as exc:  # loud face
                print(f"[kunglao-agent] claims_store WARN "
                      f"(fail-open): missing_rollout emit failed "
                      f"({type(exc).__name__}: {exc})",
                      file=sys.stderr)
        _audit_state_save(ws, state)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:  # telemetry, never the tick
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"missing-rollout audit failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    return gaps


def begin_dispatch(ws, claim: str, actor: str, *, tier: int = 0,
                   prompt: str = "", agent: str = "", role: str | None = None,
                   method_family: str | None = None,
                   branch_budget: dict | None = None,
                   dispatch_id: str | None = None) -> TransitionResult:
    """Open the dispatch intent: journal BEFORE the first write. The
    journal carries the register's byte-exact before-image so the abort
    and recovery faces restore it verbatim. Run-start face: the oracle
    registration assertion fires here (before the first dispatch intent
    of a run) — loud, bounded, fail-open telemetry; an unregistered
    oracle client never blocks a dispatch, but it can never again
    survive a whole run silently."""
    try:
        import oracle_cadence as _oc
        _oc.assert_run_start(ws, claim=claim)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry, never the dispatch
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"run-start oracle assertion failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    stale = _journal_load(ws)
    if stale is not None:
        if stale.get("claim") == str(claim) and _pid_alive(stale.get("pid", 0)):
            return TransitionResult(False, claim, "dispatch", None, None,
                                    reason="intent-in-flight",
                                    journal_id=stale.get("id"))
        recover(ws)  # a dead/foreign journal is rolled back first
    reg_path = Path(ws) / "claim-register.yaml"
    before = reg_path.read_text(encoding="utf-8") if reg_path.is_file() else None
    journal = {
        "schema": JOURNAL_SCHEMA,
        "id": str(dispatch_id or "").strip() or uuid.uuid4().hex[:12],
        "kind": "dispatch", "role": _resolve_dispatch_role(agent, role, prompt),
        "claim": str(claim),
        "actor": actor,
        "pid": os.getpid(),
        "ts": _utc_now_z(),
        "state": "pending",
        "tier": int(tier or 0),
        "prompt": prompt or "",
        "agent": agent or "",
        "method_family": method_family or "",
        "branch_budget": dict(branch_budget or {}),
        "register_before": before,
        "stash_path": str(Path("runs") / f"dispatch-launch-{claim}.json"),
        "stash_existed": (Path(ws) / "runs" / f"dispatch-launch-{claim}.json").is_file(),
        "anchor_row": None,
        "applied": [],
    }
    _journal_save(ws, journal)
    _ledger_append(ws, journal["id"], claim, "dispatched", actor=actor)
    return TransitionResult(True, claim, "dispatch", None, None,
                            reason="intent-open", journal_id=journal["id"])


def _txn_step_anchor(ws, journal: dict) -> bool:
    """Step 1 — the per-dispatch nonce append. Row shape and cap match
    worker_budget_gates.record_dispatch_anchor; the appended row is
    captured in the journal for exact-tail rollback."""
    claim = journal["claim"]
    row = {"ts": _utc_now_z(), "claim": claim, "agent": journal.get("agent", "")}
    log = (Path(ws) / "runs"
           / f".dispatch-anchor-{str(claim).replace('-', '')}.jsonl")
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        if log.is_file():
            rows = [ln for ln in log.read_text(encoding="utf-8").splitlines()
                    if ln.strip()]
        rows = rows[-(_ANCHOR_LOG_MAX_ROWS - 1):]
        rows.append(json.dumps(row, ensure_ascii=False))
        tmp = log.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(rows) + "\n", encoding="utf-8")
        tmp.replace(log)
        journal["anchor_row"] = row
        return True
    except OSError:
        return False


def _txn_step_stash(ws, journal: dict) -> bool:
    """Step 2 — the launch stash (the settle face's claim mapping +
    phi_before + branch_budget). Delegates to
    rlvr.launch_stash.record_launch (the stash shape's owner);
    create-only semantics are what the sync barrier guarantees."""
    try:
        from rlvr import launch_stash as ir
        doc = ir.record_launch(ws, journal["claim"],
                               journal.get("method_family") or "dispatch",
                               branch_budget=journal.get("branch_budget")
                               or None,
                               dispatch_id=journal.get("id"))
        return doc is not None
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry face, never the verdict
        warn("claims_store.txn_stash", f"{type(exc).__name__}: {exc}")
        return False


def _txn_step_register(ws, journal: dict) -> bool:
    """Step 3 — ONE atomic register rewrite: the OPEN -> IN_PROGRESS
    flip + the eta raise (max, monotonic) + the dispatch_count accrual.
    Formerly three separate rewrites across two modules (#624/#680/
    #690)."""
    doc = _load_register_doc(ws)
    for c in (doc.get("claims") or []):
        if str(c.get("id") or "") != str(journal["claim"]):
            continue
        if str(c.get("status") or "").upper() != "OPEN":
            return False  # #624: in-flight claims are not dispatchable
        c["status"] = "IN_PROGRESS"
        try:
            eta = int(c.get("evidence_tier_attempted", 0))
        except (TypeError, ValueError):
            eta = 0
        tier = int(journal.get("tier") or 0)
        if tier in (1, 2, 3) and tier > eta:
            c["evidence_tier_attempted"] = tier
        try:
            c["dispatch_count"] = int(c.get("dispatch_count") or 0) + 1
        except (TypeError, ValueError):
            c["dispatch_count"] = 1
        _save_register_doc(ws, doc)
        return True
    return False


def _txn_run_step(ws, journal: dict, name: str, step) -> bool:
    """Apply ONE transaction step and mark it in the journal BEFORE the
    next step starts — the mark is what makes a mid-crash invertible."""
    ok = step(ws, journal)
    if name not in journal["applied"]:
        journal["applied"].append(name)
        _journal_save(ws, journal)
    return ok


_TXN_STEPS = (("anchor", _txn_step_anchor), ("stash", _txn_step_stash),
              ("register", _txn_step_register))


def commit_dispatch(ws, claim: str) -> TransitionResult:
    """Apply the journalled steps with per-step journal marks. A crash
    between steps leaves a journal naming exactly what landed — which is
    what recover() inverts. A step that FAILS in-process inverts its
    applied prefix immediately and clears the intent: the orphan launch
    stash would otherwise block the step-settled barrier, and a journal
    owned by this live pid would answer ``intent-in-flight`` forever. The
    failure is recorded on the dispatch ledger + provenance."""
    journal = _journal_load(ws)
    if journal is None or journal.get("claim") != str(claim):
        return TransitionResult(False, claim, "dispatch", None, None,
                                reason="no-intent")
    if str(journal.get("role") or ROLE_PRODUCER) == ROLE_VERIFIER:
        # verifier-role dispatch: ledger liveness only — no producer
        # register flip, no launch stash, no producer committed count
        journal["state"] = "committed"
        _journal_save(ws, journal)
        _ledger_append(ws, str(journal.get("id") or ""), claim,
                       VERIFIER_LEDGER_STATE,
                       actor=journal.get("actor", ""))
        return TransitionResult(True, claim, "dispatch", None, None,
                                reason="verifier",
                                journal_id=journal["id"])
    for name, step in _TXN_STEPS:
        ok = _txn_run_step(ws, journal, name, step)
        if not ok:
            _txn_rollback(ws, journal)
            _journal_save(ws, None)
            _ledger_append(ws, str(journal.get("id") or ""), claim, "failed",
                           actor=journal.get("actor", ""),
                           reason=f"step-{name}-failed")
            return TransitionResult(False, claim, "dispatch", "OPEN", None,
                                    reason=f"step-{name}-failed",
                                    journal_id=journal["id"])
    journal["state"] = "committed"
    _journal_save(ws, journal)
    _ledger_append(ws, journal["id"], claim, "committed",
                   actor=journal.get("actor", ""))
    _append_provenance(ws, {"claim": claim, "event": "dispatch",
                            "from": "OPEN", "to": "IN_PROGRESS",
                            "actor": journal.get("actor", ""),
                            "outcome": "applied", "reason": "",
                            "journal": journal["id"]})
    _arm_rollout_timer(ws, claim, journal)
    return TransitionResult(True, claim, "dispatch", "OPEN", "IN_PROGRESS",
                            reason="committed", journal_id=journal["id"])


def _arm_rollout_timer(ws, claim: str, journal: dict) -> None:
    """Arm the dispatch's one-shot deadline timer (the rollout-timer
    host face; rollout_id = the dispatch ledger id). Fail-open
    telemetry: a timer trouble is ONE stderr WARN and never disturbs an
    already-committed dispatch."""
    try:
        from rlvr.rollout_timer_host import arm_for_dispatch
        arm_for_dispatch(ws, claim, str(journal.get("id") or ""),
                         method_family=journal.get("method_family") or None)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, RuntimeError) as exc:  # telemetry, never the dispatch
        print(f"[kunglao-agent] claims_store WARN (fail-open): "
              f"rollout timer arm failed ({type(exc).__name__}: {exc})",
              file=sys.stderr)


def _txn_restore_anchor(ws, journal: dict) -> None:
    """Invert the anchor append: pop the row this commit appended, and
    remove the FILE when nothing else remains (a 0-byte anchor reads as
    an empty dispatch log downstream — and downstream gates parse its
    last line)."""
    row = journal.get("anchor_row")
    if row is None:
        return
    log = (Path(ws) / "runs" / f".dispatch-anchor-"
           f"{str(journal['claim']).replace('-', '')}.jsonl")
    if not log.is_file():
        return
    try:
        rows = [ln for ln in log.read_text(encoding="utf-8").splitlines()
                if ln.strip()]
        if rows and json.loads(rows[-1]) == row:
            rows = rows[:-1]
        if not rows:
            log.unlink(missing_ok=True)
            return
        tmp = log.with_suffix(".jsonl.tmp")
        tmp.write_text("\n".join(rows) + "\n", encoding="utf-8")
        tmp.replace(log)
    except (OSError, ValueError):
        return


def _txn_rollback(ws, journal: dict) -> None:
    """Invert EXACTLY the applied steps (reverse order, journal-driven —
    no fresh-tail heuristics)."""
    for name in reversed(list(journal.get("applied") or [])):
        if name == "register":
            before = journal.get("register_before")
            reg = Path(ws) / "claim-register.yaml"
            if before is None:
                # the register did not exist at begin time: a faithful
                # inversion REMOVES it — a 0-byte register is a new
                # artifact that every reader parses as an empty claim set
                reg.unlink(missing_ok=True)
                continue
            tmp = reg.with_suffix(".yaml.tmp")
            tmp.write_text(before, encoding="utf-8")
            tmp.replace(reg)
        elif name == "anchor":
            _txn_restore_anchor(ws, journal)
        elif name == "stash":
            if not journal.get("stash_existed"):
                try:
                    (Path(ws) / journal["stash_path"]).unlink(missing_ok=True)
                except OSError as exc:
                    print(f"[kunglao-agent] claims_store WARN (fail-open): "
                          f"stash rollback unlink failed "
                          f"({type(exc).__name__}: {exc})", file=sys.stderr)


def abort_dispatch(ws, claim: str, actor: str = "") -> TransitionResult:
    """The reject face: invert exactly what the commit applied. Idempotent
    — a reject with nothing journalled is a no-op, never a failure."""
    journal = _journal_load(ws)
    if journal is None or journal.get("claim") != str(claim):
        return TransitionResult(True, claim, "abort_dispatch", None, None,
                                reason="no-intent")
    if str(journal.get("role") or ROLE_PRODUCER) == ROLE_VERIFIER:
        _journal_save(ws, None)
        _ledger_append(ws, str(journal.get("id") or ""), claim, "aborted",
                       actor=actor, reason="reject-undo")
        return TransitionResult(True, claim, "abort_dispatch", None, None,
                                reason="aborted", journal_id=journal["id"])
    from_status = "IN_PROGRESS" if "register" in (journal.get("applied") or []) \
        else None
    _txn_rollback(ws, journal)
    _journal_save(ws, None)
    _ledger_append(ws, str(journal.get("id") or ""), claim, "aborted",
                   actor=actor, reason="reject-undo")
    _append_provenance(ws, {"claim": claim, "event": "abort_dispatch",
                            "from": from_status, "to": "OPEN",
                            "actor": actor or journal.get("actor", ""),
                            "outcome": "aborted", "reason": "reject-undo",
                            "journal": journal["id"]})
    return TransitionResult(True, claim, "abort_dispatch", from_status,
                            "OPEN", reason="aborted", journal_id=journal["id"])


def confirm_dispatch(ws, claim: str) -> bool:
    """The rc=0 face: the gate chain approved — the journal's work stands."""
    journal = _journal_load(ws)
    if journal is None or journal.get("claim") != str(claim):
        return False
    _journal_save(ws, None)
    return True


def _recover_verifier_journal(ws, journal: dict) -> list[TransitionResult]:
    """Crash recovery for a verifier-role dispatch journal: no producer
    steps were applied and no claim transition occurred — clear the intent
    and close its ledger liveness row."""
    _txn_rollback(ws, journal)
    _journal_save(ws, None)
    _ledger_append(ws, str(journal.get("id") or ""),
                   journal.get("claim", ""), "aborted",
                   actor=journal.get("actor", ""), reason="journal-pending")
    return [TransitionResult(True, journal.get("claim", ""), "recover",
                             None, None, reason="recovered",
                             journal_id=journal.get("id"))]


def recover(ws) -> list[TransitionResult]:
    """Roll back journals whose owner pid is dead or whose ts exceeds
    the window — the crash-in-the-middle face. Returns one result per
    recovered journal (zero or one: the journal is single-slot)."""
    journal = _journal_load(ws)
    if journal is None:
        return []
    fresh = True
    try:
        ts = datetime.strptime(str(journal.get("ts")), "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc)
        fresh = (datetime.now(timezone.utc) - ts) <= timedelta(
            seconds=RECOVERY_WINDOW_S)
    except (ValueError, TypeError):
        fresh = False
    if fresh and _pid_alive(journal.get("pid", 0)):
        return []  # a live chain owns this intent — hands off
    if str(journal.get("role") or ROLE_PRODUCER) == ROLE_VERIFIER:
        return _recover_verifier_journal(ws, journal)
    applied = list(journal.get("applied") or [])
    _txn_rollback(ws, journal)
    _journal_save(ws, None)
    # a COMMITTED journal's dispatch had armed its one-shot deadline
    # timer (the commit's last face) — the inversion says the dispatch
    # never happened, so the timer must not survive it: cancel-only
    # cleanup, no learn (a rollout that never ran owes no outcome).
    # Fail-open telemetry: the recovery face is never blocked by it.
    if journal.get("state") == "committed":
        try:
            from rlvr.rollout_timer_host import discard_rollout_timer
            discard_rollout_timer(
                ws, str(journal.get("id") or ""),
                reason="dispatch recovered (never confirmed)")
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError, RuntimeError) as exc:  # telemetry face
            print(f"[kunglao-agent] claims_store WARN (fail-open): "
                  f"recovered-dispatch timer cleanup failed "
                  f"({type(exc).__name__}: {exc})", file=sys.stderr)
    from_status = "IN_PROGRESS" if "register" in applied else None
    _append_provenance(ws, {"claim": journal.get("claim", ""),
                            "event": str(journal.get("kind") or "dispatch"),
                            "from": from_status, "to": "OPEN",
                            "actor": "claims_store.recover",
                            "outcome": "recovered",
                            "reason": f"journal-{journal.get('state', 'unknown')}",
                            "journal": journal.get("id")})
    return [TransitionResult(True, journal.get("claim", ""), "recover",
                             from_status, "OPEN", reason="recovered",
                             journal_id=journal.get("id"))]
