#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/step_credit.py — step-level ladder credit (#712): dense reward
at step boundaries (TIPS 2603.22293 / TRACE 2607.13988 turn-level credit).

The measured defect: ladder credit (scalar.round_credit) settles only at
claim-terminal, so a 10-step rollout produced ONE learning signal, the
step-level Φ increment was degenerate (S9: 83/85 = 0), and during a
multi-hour claim neither the Beta nor the sampling distribution moved.

This module owns the step-boundary score — ``step_credit =
f(evidence_quality, verification_status)`` — evaluated over the evidence
the step itself touched (the fact files whose mtime falls inside the
step window):

  cross-validated  terminal claim strength (PROVEN / VERIFIED /
                   NEGATIVE) with a green verifier gate
                   (``verify_status: passes``)              -> 1.0
  unverified       everything else — OPEN / INFERRED /
                   DEFERRED, pending / partial / stale /
                   absent gate; and a window with NO evidence
                   (provisional: the step happened, nothing is
                   verified yet)                            -> 0.3
  refuted          ``status: REFUTED``, or a red gate
                   (``verify_status: fails``)               -> 0.0

Cross-validation here is the two-channel agreement available AT STEP
TIME — worker claim strength × verifier gate — never the #651
certification (register-backing), which by construction only exists at
claim-terminal. The claim-terminal calibration (scalar
``_bank_q_cell_credit``) is the reconciliation for anything the
step-time view over- or under-prices.

``evidence_quality`` is source_reliability: when a fact's provenance
carries an ICD-203 Admiralty credibility letter (A completely reliable
-> F unreliable) the anchor is multiplied by its declared weight — the
WORST letter governs (a claim resting on one weak source is weak);
no provenance letter -> weight 1.0 ("weighted ... if available").

The LEARNED source-reliability discount (``rlvr.source_reliability``)
rides ON TOP: when an evidence item carries source labels (``source`` +
``reference_class``) its credit is multiplied by a Thompson draw from
the Beta folded over invalidation events — evidence REFUTED by later
evidence lowers its source class's reliability, CONFIRMED raises it,
and no event about a source means the uniform prior (the absence of a
rule; the learned face reads neither the Admiralty table nor any other
rule table). Unlabeled evidence rides weight 1.0 — "weighted ... if
available" — so an unlabeled window scores byte-identical to the
pre-discount value. ``weighted_step_credit`` is the composition face;
``step_credit`` routes through it.

Window rule: the step's evidence is ``facts/F*.md`` with mtime in
``(since_ts, until]`` AND a claim channel naming THIS claim
(claim_id / claim_ids / claims / creator). Facts outside the window or
belonging to another claim never enter — otherwise every step would
re-score the claim's cumulative evidence and bank the same credit again.
Re-touching a fact inside a later window rescores it (verification IS
step work); the cumulative sum it produces is exactly what the
claim-terminal residual claws back or tops up, so farming nets zero by
construction.

Posture: fail-open — a malformed fact, an unreadable window, or an
unknown claim is skipped or scores the provisional floor; no face here
may raise into the SubagentStop path (rlvr.step_settle owns the cage).
"""
from __future__ import annotations

import math
import random
import yaml
from datetime import datetime, timezone
from pathlib import Path

from kunglao_log import warn  # canonical warn: ONE implementation

from rlvr import source_reliability as _sr  # the learned weight

#: the three verification classes the step score prices (#712 A)
CROSS_VALIDATED = "cross_validated"
UNVERIFIED = "unverified"
REFUTED = "refuted"

#: the anchor credit per verification class (#712 A's declared scale)
CREDIT_BY_CLASS = {
    CROSS_VALIDATED: 1.0,
    UNVERIFIED: 0.3,
    REFUTED: 0.0,
}

#: terminal claim strengths whose green gate cross-validates the item.
#: NEGATIVE is a reproduced proven-negative finding (terminal strength:
#: high confidence + mechanical sources per the fact schema) — a rule-out
#: step is real verified work; the claim ladder prices claim-contribution
#: separately and the claim-terminal residual reconciles the difference.
CROSS_VALIDATED_STATUSES = frozenset({"PROVEN", "VERIFIED", "NEGATIVE"})

#: a refuted proposition — even a green reproduce gate then only means
#: the refutation itself reproduced; the issue prices it 0.0
REFUTED_STATUSES = frozenset({"REFUTED"})

#: the red verifier gate — the evidence did not reproduce
RED_GATE = "fails"
GREEN_GATE = "passes"

#: ICD-203 Admiralty source-reliability letter -> credit weight.
#: Declared policy (A = completely reliable ... F = unreliable), a
#: multiplicative modulation in [0.5, 1.0] — reliability refines the
#: status anchor, it never invents one. Letter absent/unknown -> 1.0.
RELIABILITY_WEIGHT = {
    "A": 1.0,
    "B": 0.9,
    "C": 0.8,
    "D": 0.7,
    "E": 0.6,
    "F": 0.5,
}

#: the launch/step ledger timestamp shape (second precision, UTC Z)
_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"

#: the fact-file glob the window scans (the F<NNN> naming convention,
#: same glob scalar.fact_artifacts reads)
_FACT_GLOB = "F*.md"

#: the frontmatter claim-ref channels (the lint_facts CLAIM_REF_FIELDS
#: face + the #379 creator provenance channel)
_CLAIM_REF_FIELDS = ("claim_id", "claim_ids", "claims")


def classify_verification(status, verify_status) -> str:
    """One evidence item's verification class: a red gate or a refuted
    status refutes FIRST (a green gate on a REFUTED fact only means the
    refutation reproduced), then a green gate over terminal claim
    strength cross-validates, else the item stays unverified."""
    st = str(status or "").strip().upper()
    vs = str(verify_status or "").strip().lower()
    if vs == RED_GATE or st in REFUTED_STATUSES:
        return REFUTED
    if vs == GREEN_GATE and st in CROSS_VALIDATED_STATUSES:
        return CROSS_VALIDATED
    return UNVERIFIED


def reliability_weight(credibility) -> float:
    """One Admiralty credibility code (``A1`` .. ``F6``) -> its declared
    weight; absent/unknown -> 1.0 (reliability weights "if available")."""
    letter = str(credibility or "").strip()[:1].upper()
    return RELIABILITY_WEIGHT.get(letter, 1.0)


def _provenance_weight(meta: dict) -> float:
    """The item's source_reliability: the WORST (max letter) credibility
    among its provenance entries' KNOWN letters (an unknown code never
    masks a known-weak source — C4 review finding); no known letters ->
    1.0."""
    prov = meta.get("provenance")
    if not isinstance(prov, list):
        return 1.0
    letters = [str(e.get("credibility") or "").strip()[:1].upper()
               for e in prov
               if isinstance(e, dict) and str(e.get("credibility") or "")]
    known = [letter for letter in letters if letter in RELIABILITY_WEIGHT]
    if not known:
        return 1.0
    return RELIABILITY_WEIGHT[max(known)]


def item_credit(meta: dict) -> float:
    """One evidence item's credit: status anchor × source reliability."""
    meta = meta or {}
    anchor = CREDIT_BY_CLASS[classify_verification(
        meta.get("status"), meta.get("verify_status"))]
    return round(anchor * _provenance_weight(meta), 6)


def step_credit(items, *, ws=None,
                rng: random.Random | None = None) -> float:
    """The step-boundary score: the mean credit of the evidence items
    the step touched, each discounted by its item's LEARNED source
    reliability (``weighted_step_credit`` — unlabeled items ride the
    neutral weight, so the pre-discount score is preserved). Empty
    window -> the unverified provisional floor (the step happened;
    claim-terminal calibration corrects it — a step with no evidence is
    never banked as 0, which would keep the signal degenerate). ``ws``
    scopes the reliability store read (workspace-local); ``rng`` pins
    the reliability draw (absent + workspace -> the continuous stream)."""
    return weighted_step_credit(items, ws=ws, rng=rng)


def weighted_step_credit(items, *, context_class=None,
                         rng: random.Random | None = None,
                         source_view=None, ws=None) -> float:
    """The step score with the LEARNED source-reliability discount: the
    mean over items of ``item_credit(meta) × theta``, where theta is a
    Thompson draw from the learned source-reliability Beta
    (``rlvr.source_reliability``) for the item's source class. The
    discount is learned from invalidation events — never a
    source-to-trust table. An item carrying no source labels rides
    theta = 1.0 ("weighted ... if available"), so an unlabeled window
    scores byte-identical to the pre-discount value. ``source_view``
    lets a caller reuse one fold across items; the store is read only
    when a labeled item is present (no I/O for unlabeled windows).
    ``rng=None`` with a workspace mints one continuous decision-stream
    draw on the first labeled item (a real Thompson draw, never a
    replayed fixed-seed value); an explicit ``rng`` pins the draw."""
    rows = [i for i in (items or []) if isinstance(i, dict)]
    if not rows:
        return CREDIT_BY_CLASS[UNVERIFIED]
    view = source_view
    total = 0.0
    for meta in rows:
        weight = 1.0
        if _sr.has_source_labels(meta):
            if rng is None and ws is not None:
                from rlvr import dts_stream  # noqa: PLC0415 — lazy leaf
                rng = dts_stream.decision_draw(ws).rng
            if view is None:
                view = _sr.fold(ws=ws)
            weight = _sr.reliability_weight(meta,
                                            context_class=context_class,
                                            rng=rng, view=view, ws=ws)
        total += item_credit(meta) * weight
    return round(total / len(rows), 6)


# ---------------------------------------------- the signed micro credit
# THE micro feed: the step score is a SIGNED sigmoid in (-1, 1)
# (evidence quality x verification gate x reproduction - the cost term),
# so positive and negative evidence price the arm posterior separately
# (the q_cells fold banks the signed step outcome under the one rule).

#: the tanh's evidence steepness (documented policy constant)
SIGNED_GAIN = 2.0
#: the normalized cost's weight inside the signed raw score
SIGNED_COST_WEIGHT = 1.0
#: a refuted item's signed item value: a reproduced refutation is real
#: negative evidence about the approach
REFUTED_ITEM_VALUE = -1.0
#: terminal claim statuses that close the micro reward envelope
ENVELOPE_FAIL_STATUSES = frozenset({"NEGATIVE", "REFUTED"})


def _signed_item(meta: dict) -> float:
    """One evidence item's signed value: the status-anchored, reliability-
    weighted credit for cross-validated/unverified items; a REFUTED item
    is negative evidence (-1.0), never zero (zero would mean "no
    information", which a reproducible refutation is not)."""
    cls = classify_verification(meta.get("status"),
                               meta.get("verify_status"))
    if cls == REFUTED:
        return REFUTED_ITEM_VALUE
    return item_credit(meta)


def _reproduces(meta: dict) -> bool:
    """Whether the item carries the reproduction leg: an explicit
    ``reproduce`` command or a green verifier gate."""
    if str(meta.get("reproduce") or "").strip():
        return True
    return str(meta.get("verify_status") or "").strip().lower() == GREEN_GATE


def signed_step_credit(items, *, outcome: str = "completed",
                       cost_t: float = 0.0) -> float:
    """THE signed step score: ``tanh(GAIN * quality * gate * reproduced
    - COST_WEIGHT * cost_t)`` in (-1, 1). ``quality`` is the mean signed
    item value over the step's evidence window (no evidence -> 0.0: an
    empty step banks nothing); ``gate`` is the act outcome (completed =
    1, anything else = 0); ``reproduced`` requires at least one item
    with a reproduction face. An empty / unreproduced / non-completed
    step scores exactly 0.0 — no evidence product, no cost bill (the
    verification gate zeroes the step). The cost term is the settlement's
    own normalized ``cost_t``. Deterministic; inputs never mutated."""
    rows = [i for i in (items or []) if isinstance(i, dict)]
    quality = (sum(_signed_item(m) for m in rows) / len(rows)
               if rows else 0.0)
    gate = 1.0 if str(outcome or "") == "completed" else 0.0
    reproduced = 1.0 if any(_reproduces(m) for m in rows) else 0.0
    edge = quality * gate * reproduced
    if edge == 0.0:
        return 0.0
    cost = max(0.0, float(cost_t)) if isinstance(
        cost_t, (int, float)) and not isinstance(cost_t, bool) else 0.0
    raw = SIGNED_GAIN * edge - SIGNED_COST_WEIGHT * cost
    return round(math.tanh(raw), 6)


def reward_envelope_open(ws, claim) -> tuple[bool, str]:
    """The chain's reward envelope: positive micro credit is issued only
    inside a chain whose macro direction is progressing or at least not
    failed. Closed when the claim's register status is a failed terminal
    or the claim's latest A1 reward is negative; an unreadable register
    falls back to the A1 face alone (fail-open toward the macro truth).
    Negative micro credit is always admitted — it is the correct lesson."""
    claim = str(claim or "")
    try:
        doc = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(
                encoding="utf-8")) or {}
        for row in (doc.get("claims") or []):
            if isinstance(row, dict) and str(row.get("id") or "") == claim:
                status = str(row.get("status") or "").strip().upper()
                if status in ENVELOPE_FAIL_STATUSES:
                    return False, f"claim terminal {status}"
                break
    except (yaml.YAMLError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError) as exc:
        # the A1 face still decides
        warn("rlvr.step_credit.envelope", f"{type(exc).__name__}: {exc}")
    try:
        from rlvr import rubric  # noqa: PLC0415 — the A1 read face
        latest = None
        for row in rubric.a1_rows(ws):
            if str(row.get("claim") or "") == claim:
                latest = row
        if latest is not None:
            r = latest.get("credit")
            if isinstance(r, (int, float)) and not isinstance(r, bool) \
                    and float(r) < 0.0:
                return False, f"macro reward r={float(r):.6g} is negative"
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # a read face, never a raise
        warn("rlvr.step_credit.envelope", f"{type(exc).__name__}: {exc}")
    return True, ""


def gated_signed_credit(ws, claim, credit: float) -> tuple[float, str]:
    """The micro envelope gate: a POSITIVE signed credit outside an open
    reward envelope is zeroed (no cheap-step farming inside a failed
    chain); a zero/negative credit passes unchanged. Returns
    ``(credit, reason)``."""
    value = max(-1.0, min(1.0, float(credit)))
    if value <= 0.0:
        return value, ""
    opened, why = reward_envelope_open(ws, claim)
    if opened:
        return value, ""
    return 0.0, f"reward envelope closed: {why}"


def signed_claim_credit(ws, claim, artifacts) -> float:
    """The claim-terminal micro endpoint: the signed credit of the
    claim's OWN evidence (facts whose claim refs name the claim), used
    by the in-chain calibration to claw back over-credit. The SAME
    chain reward envelope that gates the step credit gates this
    endpoint: a positive endpoint in a closed envelope (a failed
    terminal claim, or a negative macro reward) is zeroed — a failed
    chain never tops up. Negative endpoints always stand. No evidence
    -> 0.0 (nothing to correct toward)."""
    claim = str(claim or "")
    eligible = []
    for item in (artifacts or ()):
        if not isinstance(item, dict):
            continue
        if claim in _claim_refs(item):
            eligible.append(item)
    value = signed_step_credit(eligible, outcome="completed", cost_t=0.0)
    if value > 0.0:
        opened, _why = reward_envelope_open(ws, claim)
        if not opened:
            return 0.0
    return value


#: verdict words that classify a verification record as FAILED evidence
_FAIL_WORDS = frozenset({"refuted", "rejected", "reject", "fail",
                         "failed", "falsified"})


def settled_evidence(ws, claim) -> list[dict]:
    """The claim's settlement-derived evidence: its canonical verification
    records resolved through the trust spine (``verifier_integrity``) —
    never worker-writable fact frontmatter. A passing record becomes a
    cross-validated item; an explicit failing record becomes a refuted
    item; absent/unresolvable records contribute nothing (no evidence ->
    endpoint 0.0). Fail-open read: a resolver fault skips the record."""
    claim = str(claim or "").strip()
    if not claim:
        return []
    try:
        from verifier_integrity import (canonical_records,
                                        resolve_verification)
    except ImportError as exc:  # read face, never a raise
        warn("rlvr.step_credit.settled_evidence",
             f"{type(exc).__name__}: {exc}")
        return []
    out: list[dict] = []
    for rel in canonical_records(claim):
        try:
            if not (Path(ws) / rel).is_file():
                continue
            passed, word, _detail = resolve_verification(
                Path(ws), claim, rel)
        except (OSError, ValueError, KeyError, TypeError,
                AttributeError) as exc:  # skip the record
            warn("rlvr.step_credit.settled_evidence",
                 f"{rel}: {type(exc).__name__}: {exc}")
            continue
        if not word:
            continue
        if passed:
            out.append({"id": rel, "claim_id": claim,
                        "status": "VERIFIED", "verify_status": "passes",
                        "reproduce": "verification-record"})
        elif word in _FAIL_WORDS:
            out.append({"id": rel, "claim_id": claim,
                        "status": "REFUTED", "verify_status": "fails",
                        "reproduce": "verification-record"})
    return out


# --------------------------------------------------------- the evidence window

def _epoch(ts) -> float | None:
    """A ledger Z-timestamp -> epoch seconds; unknown shape -> None
    (staleness/window undecidable — never a guess)."""
    try:
        dt = datetime.strptime(str(ts), _TS_FMT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return dt.timestamp()


def _frontmatter(path: Path) -> dict | None:
    """One fact file's frontmatter dict; malformed / non-mapping ->
    None (not evidence — lint_facts owns the loudness)."""
    try:
        parts = path.read_text(
            encoding="utf-8", errors="replace").split("---", 2)
        meta = yaml.safe_load(parts[1]) if len(parts) >= 3 else None
    except OSError:
        return None
    except yaml.YAMLError:
        return None
    return meta if isinstance(meta, dict) else None


def _claim_refs(meta: dict) -> set[str]:
    """The claim channels a fact names (exact ids — never a substring):
    the claim-ref fields plus the creator provenance channel."""
    refs: set[str] = set()
    for key in _CLAIM_REF_FIELDS:
        value = meta.get(key)
        if isinstance(value, str):
            refs.add(value.strip())
        elif isinstance(value, list):
            refs.update(str(v).strip() for v in value)
    creator = str(meta.get("creator") or "").strip()
    if creator:
        refs.add(creator)
    refs.discard("")
    return refs


def evidence_in_window(ws, *, claim: str, since_ts,
                       until: datetime | None) -> list[dict]:
    """The step's own evidence: fact frontmatter for facts touched in
    the half-open window ``(since_ts, until]`` that name THIS claim.

    since_ts unparseable / until not a datetime / claim empty -> [] (the
    window is undecidable; the caller scores the provisional floor —
    fail-open, never a raise into the settle). Read errors skip the file,
    malformed frontmatter skips the file."""
    claim = str(claim or "").strip()
    try:
        if not claim:
            return []
        since = _epoch(since_ts)
        if since is None:
            return []
        if not isinstance(until, datetime):
            return []
        until_epoch = until.timestamp()
        facts_dir = Path(ws) / "facts"
        if not facts_dir.is_dir():
            return []
        out: list[dict] = []
        for path in sorted(facts_dir.glob(_FACT_GLOB)):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if not since < mtime <= until_epoch:
                continue
            meta = _frontmatter(path)
            if meta is None:
                continue
            if claim not in _claim_refs(meta):
                continue
            out.append(dict(meta, id=str(meta.get("id") or path.stem)))
        return out
    except (yaml.YAMLError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError) as exc:  # fail-open telemetry
        warn("rlvr.step_credit.evidence_in_window",
             f"{type(exc).__name__}: {exc}")
        return []
