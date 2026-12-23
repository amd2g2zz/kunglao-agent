#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kunglao_record — M4 RECORD implementation module (phase 5, E5.1).

Standalone CLI entry: scripts/kunglao-record.py (thin wrapper; this module holds all the logic).

- record_event: idempotent ledger.jsonl write (event_id = sha256(event_type + payload))
- read_events:  read back by event_type
- claim_migrator: claim state-transition legality check (maker-checker:
  a non-orchestrator writing a terminal status → reject)

Output contract: schemas/event.json (M0.3 Event schema, module-design §M0.3 L53-72).
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn
import argparse
import os
import hashlib
import json
import sys
import threading
from pathlib import Path

LEDGER_NAME = "ledger.jsonl"
EVENT_TYPES = ("fact_written", "fact_verified", "claim_promoted", "claim_refuted",
               "failure_recorded", "intent_opened", "intent_closed")
# #34: unified 6-value TERMINAL from status_defs (was 5-value local copy
# annotated "same set as worker_budget"; STALE now terminal — a stale claim needs
# no further work, so claim_promoted on STALE is a real promotion)
from status_defs import TERMINAL as TERMINAL_STATUSES
from kunglao_log import iter_jsonl  # noqa: E402  (#863 Family K single source)
# Same exemption set as hooks/worker_budget.py check_claim_status_change (L289)
ORCHESTRATOR_ACTORS = ("orchestrator", "main", "kunglao-orch")

# #78: gates REQUIRED for terminal promotion (PROVEN). When a required gate is
# unavailable (missing module / ImportError), raises (checker exception), or
# receives a corrupt required artifact, promotion FAILS CLOSED: original claim
# state preserved + explicit non-success (BLOCKED) with an audit receipt —
# a terminal state without the gates' verdicts is unverifiable. The hook-side
# backstop (hooks/worker_budget.py compare_register_change_proven_gate)
# imports this same policy so no alternate promotion route stays fail-open.
REQUIRED_FOR_TERMINAL_STATE = (
    "blind_gate",
    "fact_contradiction_gate",
    "blind_gate:check_inference_blind_scope",
    "blind_gate:check_verifier_dispatch_evidence",
    # #16: difficulty-gated depth — hard/max tiers need
    # required_independent_verifications DISTINCT verifier records
    # (difficulty_thresholds.THRESHOLDS); missing feed fails closed to hard.
    "blind_gate:check_verifier_depth_evidence",
)


def _required_gate_receipt(gate: str, exc: BaseException, claim_id: str) -> str:
    """Audit receipt for a required gate that could not run (D3, #78).

    Embeds checker identity, error class, and reason in the frozen
    tuple[bool, str] return contract (specs/phase-5/contract.md L79).
    """
    return (f"BLOCKED: promotion of {claim_id} requires required gate {gate}; "
            f"checker unavailable ({type(exc).__name__}): {exc} — "
            f"register not modified (fail closed)")


from harness_common import utc_now_z as utc_now  # #863 Family F: single source (was a local def)


def _canonical(payload: dict) -> str:
    """Deterministic payload serialization (sorted keys, compact) — the byte basis for idempotency keys and checksums."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_id_of(event_type: str, payload: dict) -> str:
    """event_id = sha256(event_type + canonical(payload)) — the M0.3 L67/M4.2 L325 idempotency key."""
    return hashlib.sha256((event_type + _canonical(payload)).encode("utf-8")).hexdigest()


def ledger_path(ws: Path) -> Path:
    """Ledger path: <ws>/ledger.jsonl (M4.1 L315 "idempotent ledger.jsonl write")."""
    return ws / LEDGER_NAME


def read_events(ws: Path, event_type: str | None = None) -> list[dict]:
    """Read back ledger events (M0.2 L49); event_type=None → all. Bad lines skipped (no crash, M0.4 L76)."""
    p = ledger_path(ws)
    if not p.exists():
        return []
    out: list[dict] = []
    for ev in iter_jsonl(
            p.read_text(encoding="utf-8", errors="replace").splitlines()):
        if event_type is None or ev.get("event_type") == event_type:
            out.append(ev)
    return out


def _record_checksum(rec: dict) -> str:
    """checksum = sha256 of the canonical JSON of the whole record minus the checksum field."""
    core = {k: v for k, v in rec.items() if k != "checksum"}
    return hashlib.sha256(_canonical(core).encode("utf-8")).hexdigest()


def _atomic_write(path: Path, text: str) -> None:
    """Write temp → rename (crash-safe); one retry on failure (M0.4 L78/L355 state-consistency first)."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


def _scan_ledger_tail(p: Path, n: int = 100) -> tuple[int, list[str]]:
    """Single-pass ledger scan: returns (line_count, last_n_non_empty_lines).

    Reads the file once to avoid TOCTOU race between idempotency check and
    seq counting.
    """
    if not p.exists():
        return 0, []
    raw = p.read_text(encoding="utf-8", errors="replace").splitlines()
    non_empty = [l.strip() for l in raw if l.strip()]
    return len(non_empty), non_empty[-n:] if n else []


def _event_id_in_lines(eid: str, lines: list[str]) -> tuple[bool, int | None]:
    """Check if event_id exists in parsed lines. Returns (found, seq_if_found)."""
    for rec in iter_jsonl(lines):
        try:
            if rec.get("event_id") == eid:
                return True, int(rec["seq"])
        except (KeyError, ValueError):
            continue
    return False, None


def _append_single_line(p: Path, text: str) -> None:
    """Append a single line to a ledger file using os.open(O_APPEND).

    O_APPEND makes the kernel seek to EOF and write atomically for sizes
    <= PIPE_BUF (4KB+ on Windows), avoiding the temp-file rename race that
    _atomic_write causes under concurrency.
    """
    data = text.encode("utf-8")
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def _ledger_lock_for(p: Path) -> threading.Lock:
    """Return a per-path threading.Lock for serializing record_event within a process.

    Uses a module-level dict keyed by resolved path. Locks are never removed
    (the set of ledger paths in a process is small and bounded).
    """
    resolved = p.resolve()
    if resolved not in _ledger_locks:
        _ledger_locks[resolved] = threading.Lock()
    return _ledger_locks[resolved]


_ledger_locks: dict[Path, threading.Lock] = {}


def record_event(ws: Path, event: dict) -> int:
    """Idempotent write (M4.2 L325): a duplicate event_id → return the existing seq; otherwise append and return the new seq.

    Fix #96 (F8): uses os.open(O_APPEND) instead of full read-modify-write
    with _atomic_write, eliminating the concurrency race where two writers
    overwrite each other's events. Idempotency is checked by scanning only the
    last 100 ledger lines in a single file read, and seq is derived from the
    same read -- no TOCTOU gap between idempotency check and seq counting.

    A per-path threading.Lock serializes the read-check-append sequence within
    a single process (the primary concurrency scenario for same-process workers).
    Cross-process safety is provided by O_APPEND atomicity for small writes.
    """
    et = event.get("event_type", "")
    if et not in EVENT_TYPES:
        raise ValueError(f"unknown event_type {et!r} (allowed: {', '.join(EVENT_TYPES)})")
    payload = event.get("payload") or {}
    eid = event_id_of(et, payload)

    p = ledger_path(ws)
    # Per-path lock: serialize read-check-append within same process
    lock = _ledger_lock_for(p)
    with lock:
        # Single-pass: read file once for both idempotency check and seq
        line_count, tail = _scan_ledger_tail(p, n=100)
        found, existing_seq = _event_id_in_lines(eid, tail)
        if found and existing_seq is not None:
            return existing_seq

        seq = line_count + 1
        rec = {
            "seq": seq,
            "event_id": eid,
            "source_module": event.get("source_module", "unknown"),
            "event_type": et,
            "payload": payload,
            "ts": utc_now(),
        }
        rec["checksum"] = _record_checksum(rec)

        # Atomic append via O_APPEND (no temp file, no read-modify-write)
        _append_single_line(p, json.dumps(rec, ensure_ascii=False) + "\n")
        # Signal stream: the delivery path lands a structured row
        # (runs/signals.jsonl) instead of only text annotations — the
        # Δ-estimator's input face. record_event is idempotent (duplicates
        # returned above), so the signal row is idempotent too. Fail-open:
        # telemetry never breaks the RECORD write (issue 275 class).
        _signal_kind = {"fact_written": "deliver",
                        "fact_verified": "verify"}.get(et)
        if _signal_kind:
            try:
                import signals_stream
                signals_stream.append(
                    ws, _signal_kind,
                    claim=str(payload.get("claim_id")
                              or payload.get("claim") or "") or None,
                    fact_id=str(payload.get("fact_id") or "") or None,
                    event_id=eid)
            except (ImportError, OSError, TypeError, ValueError) as exc:  # signal never breaks RECORD
                warn("signal_stream_append", f"{type(exc).__name__}: {exc}")
        return seq


def _set_claim_status(reg_path: Path, claim_id: str, new_status: str) -> bool:
    """Line-based rewrite of the status: field in the target claim block of claim-register.yaml."""
    lines = reg_path.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_block = False
    replaced = False
    for line in lines:
        s = line.strip()
        if s.startswith("- id:"):
            in_block = s.split(":", 1)[1].strip() == claim_id
            out.append(line)
            continue
        if in_block and s.startswith("status:"):
            out.append(f"  status: {new_status}")
            replaced = True
            in_block = False
            continue
        out.append(line)
    if not replaced:
        return False
    _atomic_write(reg_path, "\n".join(out) + "\n")
    return True


def _extract_worker_id(register_text: str, claim_id: str) -> str | None:
    """Extract worker_id or last_dispatched_worker for a claim from register text."""
    import re
    # Match the claim block starting with "- id: <claim_id>" up to the next "- id:" or EOF
    m = re.search(
        rf"- id:\s*{re.escape(claim_id)}\b(.*?)(?=\n-\s*id:|\Z)",
        register_text, re.DOTALL)
    if not m:
        return None
    block = m.group(1)
    for key in ("worker_id", "last_dispatched_worker"):
        wm = re.search(rf"\b{key}:\s*(\S+)", block)
        if wm:
            val = wm.group(1).strip().strip("'\"")
            if val and val.lower() not in ("null", "none", "~", ""):
                return val
    return None


def _register_claim_status(register_text: str, claim_id: str) -> str | None:
    """The claim's status value from the raw claim-register.yaml text."""
    import re
    m = re.search(
        rf"- id:\s*{re.escape(claim_id)}\b(.*?)(?=\n-\s*id:|\Z)",
        register_text, re.DOTALL)
    if not m:
        return None
    sm = re.search(r"^\s*status:\s*(\S+)", m.group(1), re.MULTILINE)
    return sm.group(1).strip().strip("'\"") if sm else None


# claims_store transition event names for the canonical provenance row
_PROVENANCE_EVENTS = {
    "PROVEN": "settle_proven",
    "VERIFIED": "settle_verified",
    "NEGATIVE": "settle_negative",
    "REFUTED": "settle_refuted",
    "DEFERRED": "settle_deferred",
    "PARTIALLY-VERIFIED": "verify_partial",
}


def _migration_provenance_event(status: str) -> str:
    s = str(status or "").upper()
    return _PROVENANCE_EVENTS.get(s, f"migrate_{s.lower().replace('-', '_')}")


def _commit_claim_status(ws: Path, reg_path: Path, claim_id: str,
                         register: str, effective_status: str,
                         actor: str) -> bool:
    """Rewrite the claim status and append the applied transition's
    canonical claims-provenance/1 row (the same shape claims_store.apply
    writes)."""
    old_status = _register_claim_status(register, claim_id)
    if not _set_claim_status(reg_path, claim_id, effective_status):
        return False
    try:
        import claims_store as _cstore
        _cstore.append_provenance(ws, {
            "claim": claim_id,
            "event": _migration_provenance_event(effective_status),
            "from": old_status, "to": effective_status,
            "actor": actor, "evidence": "", "outcome": "applied",
            "reason": ""})
    except (ImportError, OSError, ValueError) as exc:  # provenance never unwrites
        warn("claim_migrator_provenance", f"{type(exc).__name__}: {exc}")
    return True


def claim_migrator(ws: Path, claim_id: str, new_status: str, actor: str) -> tuple[bool, str]:
    """Claim state transition (legality check + persist, M4.2 L331).

    maker-checker (same criteria as worker_budget L282-319): a
    non-orchestrator writing a terminal status → (False, reason), nothing
    persisted. Orchestrator writing terminal → update the register + log a
    ledger event (claim_promoted / claim_refuted). DEFERRED has no dedicated
    event_type → register update only (contract-gap decision). Non-terminal
    transitions → register update.

    BLIND gate (issue #15 / PRD M1): orchestrator promoting to PROVEN must
    have a valid verifier_sign_off block in the claim's fact file. Without
    it (or on BLIND REFUTE / self-stamp), the effective status is STAMP
    (claimed-but-unverified), not PROVEN. STAMP is non-terminal.

    #78 fail-closed: the PROVEN gates (BLIND / contradiction / inference) are
    REQUIRED_FOR_TERMINAL_STATE — when a gate cannot run (ImportError,
    checker exception, corrupt artifact) the migration is refused with
    (False, BLOCKED receipt) and the register keeps its original status.
    """
    reg_path = ws / "claim-register.yaml"
    import yaml  # noqa: PLC0415 — lazy (a hard repo dep)
    if not reg_path.exists():
        return (False, f"no claim-register.yaml under {ws}")
    register = reg_path.read_text(encoding="utf-8", errors="replace")
    if f"id: {claim_id}" not in register:
        return (False, f"claim {claim_id} not in claim-register.yaml")
    if new_status in TERMINAL_STATUSES and actor not in ORCHESTRATOR_ACTORS:
        return (False, (
            f"WORKER SELF-PROMOTION BLOCKED (maker-checker): actor={actor!r} tried "
            f"to write terminal status {new_status!r} for {claim_id}. Only the "
            f"orchestrator promotes after kunglao-redteam passes."))

    # ---- #236 R3 (write-side gate): before writing DEFERRED, verify the
    # decision-rights row cited by defer_reason actually exists — citing a
    # nonexistent row = fake-blocker vector (the 2026-08-12 incident).
    # Reference violation → refuse the write, register stays as-is.
    # Workspace without references/governance/decision-rights.md (no governance layer)
    # → skip the check, original behavior unchanged.
    if new_status == "DEFERRED":
        try:
            from write_gate import (defer_reason_violations,
                                    extract_claim_defer_reason,
                                    parse_decision_rights)
        except ImportError as exc:
            return (False, f"BLOCKED: {claim_id} DEFERRED write requires "
                           f"write-side gate R3; checker unavailable "
                           f"({type(exc).__name__}): {exc} — register not "
                           f"modified (fail closed)")
        dr_path = ws / "references" / "governance" / "decision-rights.md"
        if dr_path.exists():
            rows = parse_decision_rights(dr_path)
            reason = extract_claim_defer_reason(register, claim_id)
            if reason:
                bad = defer_reason_violations(claim_id, reason, rows)
                if bad:
                    cited = ", ".join(str(b["row"]) for b in bad)
                    rows_fmt = ", ".join(str(n) for n in sorted(rows))
                    return (False, (f"DEFER REASON REJECTED (write-side gate "
                                    f"R3): {claim_id} defer_reason cites "
                                    f"nonexistent decision-rights row(s): "
                                    f"{cited} (references/governance/decision-rights.md "
                                    f"has rows {rows_fmt or '(none)'})"))

    # ---- target-obstacle ladder gate (write-side, the decision-rights R3
    # shape): an obstacle claim (origin: failure-obstacle) cannot settle
    # CONFIRMED (PROVEN = "really can't") without its target/attack-surface
    # ladder walked-valid + a non-empty exhaustion inventory + each
    # inventory entry's strategy sibling minted (the fan-out). Fail-closed:
    # a named TARGET LADDER GATE reason, register unmodified. ImportError =
    # BLOCKED receipt (REQUIRED_FOR_TERMINAL_STATE posture). REFUTED is
    # deliberately ungated — the path-scoped closure standard requires
    # refuting obstacles to stay possible.
    if new_status == "PROVEN":
        try:
            from target_ladder import settlement_blocker as _obstacle_gate
        except ImportError as exc:  # gate module broken
            return (False, f"BLOCKED: {claim_id} PROVEN write requires the "
                           f"target-obstacle ladder gate; checker "
                           f"unavailable ({type(exc).__name__}): {exc} — "
                           f"register not modified (fail closed)")
        try:
            blocker = _obstacle_gate(ws, claim_id, register_text=register)
        except (AttributeError, KeyError, OSError, TypeError, ValueError,
                yaml.YAMLError) as exc:  # runtime checker error
            return (False, f"BLOCKED: {claim_id} target-obstacle ladder "
                           f"gate raised ({type(exc).__name__}: {exc}) — "
                           f"register not modified (fail closed)")
        if blocker:
            return (False, blocker)

    # ---- required gates (#78, fail closed): PROVEN requires the BLIND /
    # contradiction / inference verdicts.
    # #98 (D6/F15): two-tier exception classification:
    #   ImportError (gate module broken/code incomplete) -> FAIL_CLOSED, BLOCKED
    #   non-ImportError (verifier runtime error/timeout) -> degrade to STAMP
    effective_status = new_status
    gate_msg = ""
    if new_status == "PROVEN":
        # ---- BLIND gate ----
        try:
            from blind_gate import check_proven_gate, STAMP
        except ImportError as exc:
            # Infrastructure failure: code incomplete -> FAIL_CLOSED
            return (False, _required_gate_receipt("blind_gate", exc, claim_id))
        try:
            worker_id = _extract_worker_id(register, claim_id)
            allowed, effective_status, gate_reason = check_proven_gate(
                claim_id, ws / "facts", worker_id=worker_id)
            if not allowed:
                gate_msg = f" [BLIND GATE: {gate_reason}]"
        except Exception as exc:
            # Runtime verifier failure -> degrade to STAMP (guardrails SS1b)
            effective_status = STAMP
            gate_msg += (f" [BLIND GATE: verifier runtime error "
                         f"({type(exc).__name__}: {exc}); degraded to STAMP "
                         f"(guardrails SS1b self_caveat allowed)]")
        # ---- contradiction gate (#47) ----
        try:
            from fact_contradiction_gate import check_proven_contradiction, STAMP
        except ImportError as exc:
            return (False, _required_gate_receipt(
                "fact_contradiction_gate", exc, claim_id))
        try:
            c_ok, c_reason = check_proven_contradiction(claim_id, ws / "facts")
            if not c_ok:
                effective_status = STAMP
                gate_msg += f" [CONFLICT GATE: {c_reason}]"
        except Exception as exc:
            effective_status = STAMP
            gate_msg += (f" [CONFLICT GATE: verifier runtime error "
                         f"({type(exc).__name__}: {exc}); degraded to STAMP "
                         f"(guardrails SS1b self_caveat allowed)]")
        # ---- inference-scope gate (#48) ----
        try:
            from blind_gate import check_inference_blind_scope, STAMP
        except ImportError as exc:
            return (False, _required_gate_receipt(
                "blind_gate:check_inference_blind_scope", exc, claim_id))
        try:
            worker_id = _extract_worker_id(register, claim_id)
            i_ok, _, i_reason = check_inference_blind_scope(
                claim_id, ws / "facts", register, worker_id=worker_id)
            if not i_ok:
                effective_status = STAMP
                gate_msg += f" [INFERENCE GATE: {i_reason}]"
        except Exception as exc:
            effective_status = STAMP
            gate_msg += (f" [INFERENCE GATE: verifier runtime error "
                         f"({type(exc).__name__}: {exc}); degraded to STAMP "
                         f"(guardrails SS1b self_caveat allowed)]")
        # ---- provenance gate (#147 wiring) ----
        # The research replay showed check_provenance_gate exists but was NOT
        # on the PROVEN path — summary-only facts were promoted. Every PROVEN
        # promotion must carry raw provenance that resolves to evidence-index
        # entries with matching hashes. Import failure = FAIL_CLOSED (same
        # policy as the other REQUIRED_FOR_TERMINAL_STATE gates, #78).
        # Gate scope: only when the workspace HAS an evidence index — a bare
        # workspace without evidence machinery keeps its legacy promotion
        # path (regression contract, test_fix_98_deadlock S9).
        try:
            from provenance_gate import check_provenance_gate
        except ImportError as exc:
            return (False, _required_gate_receipt("provenance_gate", exc, claim_id))
        try:
            from blind_gate import find_fact_file
            fact_file = find_fact_file(ws / "facts", claim_id)
            if fact_file is None:
                effective_status = STAMP
                gate_msg += f" [PROVENANCE GATE: no fact file for {claim_id}]"
            elif (ws / "evidence" / "_index.json").exists():
                p_ok, p_reason = check_provenance_gate(fact_file, ws)
                if not p_ok:
                    # Evidence-integrity violation (bad ref / hash drift):
                    # refuse the promotion — do NOT record a fake STAMP for a
                    # workspace whose evidence machinery is present but says
                    # the provenance does not resolve.
                    return (False, f"PROVENANCE GATE: {p_reason} — "
                                   f"refusing {claim_id} promotion")
        except (AttributeError, KeyError, OSError, TypeError, ValueError,
                yaml.YAMLError) as exc:
            effective_status = STAMP
            gate_msg += (f" [PROVENANCE GATE: verifier runtime error "
                         f"({type(exc).__name__}: {exc}); degraded to STAMP "
                         f"(guardrails SS1b self_caveat allowed)]")
        # ---- verifier-dispatch gate (#57 gate 5) ----
        # LAST PROVEN gate: only claims that would LAND PROVEN need it (the
        # STAMP downgrades from the gates above skip this — #98 degrade
        # posture unchanged). A promotion without a dispatched verifier is a
        # protocol failure, not a verdict-quality issue: hard-refuse with the
        # dispatch repair path (fail closed — register not modified).
        if effective_status == "PROVEN":
            # ---- I/O equivalence admission gate ----
            # A claim whose DECLARED predicate asserts reproduction/offline-
            # equivalence (the question's declared `reproduction: true` bit,
            # or the claim's own `replay_evidence:` field) must CARRY a
            # structured controlled-comparison artifact (evidence/
            # replay-*.json: same captured input -> byte-identical output),
            # or the promotion is REJECTED. A determined refusal (missing /
            # unresolving / schema-invalid / zero-matched artifact)
            # hard-rejects; a checker FAILURE (crash, corrupt task_spec)
            # degrades to STAMP.
            try:
                from replay_equivalence import check_claim_admission
            except ImportError as exc:
                return (False, _required_gate_receipt(
                    "replay_equivalence:check_claim_admission", exc,
                    claim_id))
            try:
                r_ok, r_reason = check_claim_admission(ws, register, claim_id)
            except (AttributeError, KeyError, OSError, TypeError, ValueError,
                    yaml.YAMLError) as exc:
                effective_status = STAMP
                gate_msg += (f" [REPLAY EQUIVALENCE GATE: checker error "
                             f"({type(exc).__name__}: {exc}); degraded to "
                             f"STAMP (guardrails SS1b self_caveat allowed)]")
            else:
                if not r_ok:
                    return (False, f"REPLAY EQUIVALENCE GATE (admission "
                                   f"REJECT): {r_reason} — register not "
                                   f"modified (fail closed)")
            try:
                from blind_gate import check_verifier_dispatch_evidence
            except ImportError as exc:
                return (False, _required_gate_receipt(
                    "blind_gate:check_verifier_dispatch_evidence", exc,
                    claim_id))
            v_ok, v_reason = check_verifier_dispatch_evidence(ws, claim_id)
            if not v_ok:
                return (False, f"VERIFIER DISPATCH GATE: {v_reason} — "
                               f"register not modified (fail closed)")
            # ---- difficulty depth gate (#16) ----
            # The sample's tier (#15 feed via difficulty_thresholds) raises
            # the PROVEN bar: hard/max need
            # required_independent_verifications DISTINCT verifier records.
            # easy/medium keep the legacy single-verification flow exactly
            # (no complexification). A missing or unknown tier fails CLOSED
            # to hard — never silently down-grades to easy. Same
            # REQUIRED/fail-closed policy as the gates above (#78).
            try:
                from difficulty_thresholds import thresholds_for_workspace
                thresholds = thresholds_for_workspace(ws)
            except ImportError as exc:
                return (False, _required_gate_receipt(
                    "difficulty_thresholds:thresholds_for_workspace", exc,
                    claim_id))
            required = int(thresholds.get(
                "required_independent_verifications") or 1)
            if required > 1:
                try:
                    from blind_gate import check_verifier_depth_evidence
                except ImportError as exc:
                    return (False, _required_gate_receipt(
                        "blind_gate:check_verifier_depth_evidence", exc,
                        claim_id))
                d_ok, d_reason = check_verifier_depth_evidence(
                    ws, claim_id, required)
                if not d_ok:
                    return (False, f"VERIFIER DEPTH GATE "
                                   f"[{thresholds.get('tier')}]: {d_reason} — "
                                   f"register not modified (fail closed)")

    if not _commit_claim_status(ws, reg_path, claim_id, register, effective_status, actor):
        return (False, f"could not rewrite status for {claim_id} in claim-register.yaml")
    event_type = None
    if effective_status in ("PROVEN", "VERIFIED"):
        event_type = "claim_promoted"
    elif effective_status in ("NEGATIVE", "REFUTED"):
        event_type = "claim_refuted"
    if event_type:
        record_event(ws, {"source_module": "claim_migrator", "event_type": event_type,
                          "payload": {"claim_id": claim_id, "status": effective_status}})
    # #287 observability: mirror the register write to the structured event
    # log. Guarded — logging must never break the migration.
    try:
        from kunglao_log import emit
        emit(ws, actor=actor, action="claim_migrate", claim=claim_id,
             artifact="claim-register.yaml", detail=effective_status)
    except (ImportError, OSError, ValueError) as exc:
        warn("claim_migrator", f"{type(exc).__name__}: {exc}")
    # ---- issue 252: the family ledger syncs FROM this settlement ----
    # The register write above is the authority; the family ledger is
    # derived state. Fail-open but NOT fail-silent (the issue 275 class): a
    # sync failure emits family_sync_failed + a stderr WARN, and the
    # bridge lint's E3 divergence face makes a persistent failure
    # detectable at the next lint/cold-start face.
    try:
        from hypothesis_bridge import sync_family_ledger
        sync_family_ledger(ws)
    except Exception as exc:  # noqa: BLE001 — derived-state sync is best-effort
        try:
            from kunglao_log import emit
            emit(ws, actor=actor, action="family_sync_failed",
                 claim=claim_id, artifact="claim-register.yaml",
                 detail=f"{type(exc).__name__}: {exc}")
        except (ImportError, OSError, ValueError) as emit_exc:  # observability never raises
            print(f"kunglao-record: family_sync_failed emit also unavailable "
                  f"({type(emit_exc).__name__}: {emit_exc})",
                  file=sys.stderr, flush=True)
        warn("family_ledger_sync",
             f"family-ledger sync failed after "
             f"{claim_id} -> {effective_status} "
             f"({type(exc).__name__}: {exc}); the ledger may be stale — "
             f"run `python scripts/hypothesis_bridge.py {ws} --sync`")
    return (True, f"claim {claim_id} → {effective_status} by {actor} (register updated"
                  + (f"; ledger {event_type}" if event_type else "")
                  + gate_msg)


def main(argv: list[str] | None = None) -> int:
    """Standalone CLI: python kunglao-record.py <ws> --event '<json>'.

    Additional actions: --claim-migrate CLAIM_ID NEW_STATUS ACTOR; --read [EVENT_TYPE].
    """
    ap = argparse.ArgumentParser(description="kunglao-record — M4 RECORD (idempotent ledger writes + claim transitions)")
    ap.add_argument("ws", type=Path, help="workspace root")
    ap.add_argument("--event", help='event JSON: {"source_module":..., "event_type":..., "payload": {...}}')
    ap.add_argument("--claim-migrate", nargs=3, metavar=("CLAIM_ID", "NEW_STATUS", "ACTOR"),
                    help="claim state transition (legality check): claim_id new_status actor")
    ap.add_argument("--read", nargs="?", const="", default=None, metavar="EVENT_TYPE",
                    help="read events back (event_type optional, default all)")
    args = ap.parse_args(argv)
    try:
        if args.claim_migrate:
            cid, st, actor = args.claim_migrate
            ok, msg = claim_migrator(args.ws, cid, st, actor)
            print(msg)
            return 0 if ok else 1
        if args.read is not None:
            for ev in read_events(args.ws, args.read or None):
                print(json.dumps(ev, ensure_ascii=False))
            return 0
        if args.event:
            ev = json.loads(args.event)
            seq = record_event(args.ws, ev)
            print(f"recorded seq={seq} event_id="
                  f"{event_id_of(ev.get('event_type', ''), ev.get('payload') or {})}")
            return 0
        ap.print_help()
        return 2
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
