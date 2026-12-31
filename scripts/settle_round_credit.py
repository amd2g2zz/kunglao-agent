#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""settle_round_credit.py - #634: the LIVE round-credit settlement feed.

The dispatch observations (worker_budget_sinks -> q_cells) accumulate as
pending mass; ``rlvr.scalar.settle_round_credit`` - the ONE face that
grades the issue-433 ladder credit and banks it into the matching Q cell
(#462 W5) - had NO live caller (only compat re-exports and the eval
harness). This CLI is that caller, wired as the registry mechanism
``credit_settle`` (channel: tick): per pass it assembles one round per
TERMINAL claim (``dispatch_id`` = the claim id - the dispatch ALLOW
tail's echo / ``observe_settlement``'s match key) plus the fact-artifact
rows (``rlvr.scalar.fact_artifacts``) and runs the settlement.

Idempotent at any wall-clock distance: the identity-ts freeze plus the
settlement-presence guard inside settle_round_credit dedupe record and
settle (re-runs are byte-identical no-ops). No terminal claim -> no work.

Eager-banking note (#462 W5, by design): the FIRST successful settlement
of a dispatch banks its then-current ladder value into the Q cell; the
late-cite amendment path refines the LEDGER only (the observation log is
append-only, so re-banking would double-count). The ladder grades what
EXISTS - verified-but-uncited facts read as trace, and a missing pending
dispatch row is the honest gap (a rate-limited warn, never a fabricated
bucket).

Two further legs ride the SAME pass (the live-seam wiring): the bank's
matched arm_key/fingerprint key a cross-task posterior-store row (the
posterior bank append face), the settled claim's decisive status records one
Bernoulli observation per linked oracle case in the posterior ledger the
ranker prices claims from, and the episode-tier amendment
(rlvr.scalar.settle_workspace_scalars) revives the experience-tuple /
scalar-prior feed. Every leg shares this pass's posture: idempotent at
any wall-clock distance (the first-settlement guard is the clock) and
fail-open (a broken leg is a counted error field or a rate-limited warn,
never a crash and never a fabricated row).

The case-observation leg runs TWICE per pass, on one invariant: every
(armed case, decisive-terminal claim linked to its target_pq) pair is
observed EXACTLY ONCE, whatever the arming order. The fresh leg
(``record_case_settlements``) covers claims settling now; the late-arm
amendment (``amend_case_settlements``) sweeps claims that settled BEFORE
their case was armed — the live ordering, in which the fresh leg alone
leaves ``runs/posteriors.yaml`` uncreated forever. Each observation is
an auditable ``case-observation/1`` row in the consolidated experience
ledger, and those rows ARE the amendment's dedup record (no separate
bookkeeping to drift).

Usage:
  python settle_round_credit.py <workspace> [--json]
Exit codes: 0 ok (including nothing-to-do) / 2 usage / 3 not a workspace.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from kunglao_log import warn  # canonical warn: ONE implementation


def _register_claims(ws: Path) -> list[dict]:
    """The claim-register rows (id-bearing mappings). Tolerant read:
    unreadable/invalid register -> [] (nothing to settle is never an
    error for this telemetry face)."""
    import yaml

    try:
        doc = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    if not isinstance(doc, dict):
        return []
    return [c for c in doc.get("claims") or []
            if isinstance(c, dict) and c.get("id")]


def terminal_claims(ws: Path) -> list[str]:
    """Claim ids whose register status is terminal (the settlement set)."""
    from status_defs import TERMINAL

    return [str(c["id"]) for c in _register_claims(ws)
            if str(c.get("status") or "").upper() in TERMINAL]


def _terminal_claim_rows(ws: Path) -> list[dict]:
    """The terminal claim register rows (the settlement set, rows)."""
    from status_defs import TERMINAL

    return [c for c in _register_claims(ws)
            if str(c.get("status") or "").upper() in TERMINAL]


def _settle_routes(ws: Path, claims: list[dict],
                   outcomes: dict[str, str]) -> dict[str, tuple]:
    """cid -> the settlement route (the censoring/pending face) for every
    terminal claim: the register status, the recorded outcome word and
    the claim's rule-out evidence, classified by the one pure face
    (rlvr.scalar.settlement_route). Routed claims settle without moving
    any Beta/mass; the case-posterior legs skip them (a censored or
    pending outcome is never an observation)."""
    from rlvr import scalar as _sc

    arts_by_claim: dict[str, list[dict]] = {}
    for a in _sc.fact_artifacts(ws):
        cid = str(a.get("claim_id") or "")
        if cid:
            arts_by_claim.setdefault(cid, []).append(a)
    out: dict[str, tuple] = {}
    for c in claims:
        cid = str(c.get("id") or "")
        route = _sc.settlement_route(
            str(c.get("status") or ""), outcomes.get(cid, ""),
            arts_by_claim.get(cid, []))
        if route is not None:
            out[cid] = route
    return out


# the credit ladder's own decisive vocabulary: a claim settling under
# either set is a pass / fail observation on every oracle case linked to
# the claim's answers_question; every other terminal status reflects
# nothing about the case (pending is never an observation).
CASE_PASS_STATUSES = frozenset({"PROVEN", "VERIFIED"})
CASE_FAIL_STATUSES = frozenset({"NEGATIVE", "REFUTED"})


# the oracle-arm arming fields: a case doc carrying ALL five (non-empty)
# is ARMED — a complete, deliberate question-linkage. `expected` reads
# the runner's ONE shape law (expected_shape_error), so arming implies
# shape-level parity with the runner; full loadability additionally
# resolves the evidence refs against the workspace. A thinner
# doc is readable but not armed. The armed count is what makes the live
# silent gap LOUD: without oracle/cases/ no case posterior ever moved —
# invisibly.
CASE_ARMING_FIELDS = ("channel", "hypothesis_ref", "update_map",
                      "expected", "mutations")


def _arming_field_present(doc: dict, field: str) -> bool:
    """One arming field non-empty: ``expected`` must carry the runner's
    canonical entry list (ONE shape law — the executor owns it, see
    ``oracle_runner.expected_shape_error``); mappings/lists must be
    non-empty; scalars must be non-blank strings."""
    value = doc.get(field)
    if field == "expected":
        from oracle_runner import expected_shape_error  # the one law

        return expected_shape_error(value) is None
    if isinstance(value, (dict, list)):
        return bool(value)
    return bool(str(value or "").strip())


def armed_case_ids(ws: Path) -> set[str]:
    """Case ids whose oracle/cases/*.yaml doc is ARMED (every field in
    CASE_ARMING_FIELDS present and non-empty). Deterministic file order;
    a broken or non-mapping case doc is skipped (an unreadable case is
    never armed). Fail-open: never raises into the tick."""
    import yaml

    cdir = Path(ws) / "oracle" / "cases"
    if not cdir.is_dir():
        return set()
    out: set[str] = set()
    for path in sorted(cdir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(
                path.read_text(encoding="utf-8", errors="replace")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(doc, dict):
            continue
        if not all(_arming_field_present(doc, f)
                   for f in CASE_ARMING_FIELDS):
            continue
        cid = str(doc.get("id") or path.stem).strip()
        if cid:
            out.add(cid)
    return out


CASE_OBS_SCHEMA = "case-observation/1"
CASE_AMEND_SCHEMA = "case-amendment/1"


def _empty_obs() -> dict:
    return {"case_observations": 0, "cases_passed": 0, "cases_failed": 0}


def _cases_by_pq(ws: Path, *, armed_only: bool) -> dict[str, list[str]]:
    """Case ids grouped by ``target_pq`` — ONE scan per observation leg,
    the answers_question <-> target_pq link index.

    ``armed_only`` is the one axis the two legs differ on, and the
    difference is deliberate:

    - the AMENDMENT back-fills claims that settled before their case
      existed, so it must only write cases that are complete, deliberate
      question-linkages. ``armed_only`` requires every field of
      CASE_ARMING_FIELDS (the same five the acceptance net arms on): a
      stub doc with a bare ``target_pq`` is not a hypothesis anybody
      committed to, and observing against it would move a posterior on
      the strength of a placeholder.
    - the FRESH leg keeps the link it has always had (``target_pq``
      alone). Tightening it is a behaviour change with its own blast
      radius and is NOT part of this change.

    Retired cases are skipped by BOTH legs, mirroring the runner's
    loader: a case retired out of the acceptance net must not keep
    collecting observations.

    NOTE — the arming gate and the loader share ONE `expected` shape
    law (oracle_runner.expected_shape_error), so arming implies
    shape-level parity with the runner. Full loadability additionally
    resolves the evidence refs against the workspace — that half
    remains the loader's alone.

    Deterministic file order; duplicate case ids collapse (the pair is
    the unit, so a second doc claiming the same id is the same case); a
    broken or non-mapping doc is skipped."""
    import yaml

    cdir = Path(ws) / "oracle" / "cases"
    out: dict[str, list[str]] = {}
    if not cdir.is_dir():
        return out
    for path in sorted(cdir.glob("*.yaml")):
        try:
            doc = yaml.safe_load(
                path.read_text(encoding="utf-8", errors="replace")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(doc, dict):
            continue
        if str(doc.get("status") or "").strip().lower() == "retired":
            continue
        if armed_only and not all(_arming_field_present(doc, f)
                                  for f in CASE_ARMING_FIELDS):
            continue
        pq = str(doc.get("target_pq") or "").strip()
        cid = str(doc.get("id") or path.stem).strip()
        if pq and cid and cid not in out.setdefault(pq, []):
            out[pq].append(cid)
    return out


def _observed_pairs(ws: Path) -> set[tuple[str, str]]:
    """The (case_id, claim_id) pairs already observed — read back from
    the consolidated experience ledger, whose ``case-observation/1`` rows
    ARE the dedup record. Making the record explicit is what lets an
    observation depend on the PAIR rather than on which pass happened to
    be running when the case was armed."""
    from rlvr import consolidated_ledger as cl

    out: set[tuple[str, str]] = set()
    for row in cl.read(ws, "experience",
                       schema_prefix=CASE_OBS_SCHEMA.split("/")[0]):
        cid = str(row.get("case_id") or "").strip()
        claim = str(row.get("claim_id") or "").strip()
        if cid and claim:
            out.add((cid, claim))
    return out


def _effective_pair_outcomes(
        ws: Path) -> dict[tuple[str, str], tuple[bool, bool | None]]:
    """Per-pair ``(original_passed, effective_passed)`` folded from the
    experience ledger — BOTH stamps in one scan (the ``case-`` prefix
    reads case-observation and case-amendment rows together). The last
    amendment wins: every amendment row brings its pair to its
    ``to_passed``, so the fold is the pair's truth. A pair with no
    amendment reads its original observation."""
    from rlvr import consolidated_ledger as cl

    eff: dict[tuple[str, str], tuple[bool, bool | None]] = {}
    for row in cl.read(ws, "experience", schema_prefix="case-"):
        cid = str(row.get("case_id") or "").strip()
        claim = str(row.get("claim_id") or "").strip()
        if not cid or not claim:
            continue
        key = (cid, claim)
        schema = str(row.get("schema") or "")
        if schema == CASE_OBS_SCHEMA:
            eff[key] = (bool(row.get("passed")), None)
        elif schema == CASE_AMEND_SCHEMA:
            orig, _cur = eff.get(key, (False, None))
            eff[key] = (orig, bool(row.get("to_passed")))
    return eff


def _revoke_derived_rows(ws: Path, claim: str, revoked: list[str]) -> None:
    """The flipped claim's derived discriminants die with the settlement
    they were derived from; the next real settlement re-derives from the
    corrected truth. Fail-open: a store failure never undoes the flip
    (and never raises into it) — the retry channel is the discovery
    sweep below, which re-attempts while the stale rows still match."""
    try:
        from rlvr import crystallize as _cz  # noqa: PLC0415 — lazy
        removed = _cz.revoke_claim(ws, claim)
        if (removed.get("negatives_removed")
                or removed.get("broadcasts_removed")):
            revoked.append(claim)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as exc:
        warn("case_amendment_revoke",
             f"{claim}: {type(exc).__name__}: {exc}")


def _pending_revoke_claims(ws: Path, claims: list[str]) -> tuple[list[str], list[str]]:
    """Find owned and ambiguous matches in the same sources used by revoke."""
    from rlvr import consolidated_ledger as cl, crystallize

    want = set(claims)
    mine = cl.workspace_id_of(ws)
    owned, ambiguous = set(), set()
    if not want:
        return [], []
    for path in crystallize.knowledge_paths(ws):
        for row in cl.iter_jsonl(crystallize.knowledge_lines(path)):
            if not isinstance(row, dict):
                continue
            claim = crystallize.derived_claim(row)
            if claim not in want:
                continue
            identity = row.get("workspace_id")
            if identity == mine:
                owned.add(claim)
            elif (identity == ws.name or not isinstance(identity, str)
                  or not re.fullmatch(r"[0-9a-f]{12}", identity)):
                # Legacy basename identities can collide across workspaces.
                ambiguous.add(claim)
    return sorted(owned), sorted(ambiguous)


def _decisive_status_map(claims: list[dict],
                         skip: set[str] | None) -> dict[str, bool]:
    """cid -> the claim's decisive outcome (pass/fail), the censored and
    pending claims excluded (never an observation)."""
    out: dict[str, bool] = {}
    for claim in claims:
        cid = str(claim.get("id") or "").strip()
        if cid in (skip or set()):
            continue
        status = str(claim.get("status") or "").upper()
        if status in CASE_PASS_STATUSES:
            out[cid] = True
        elif status in CASE_FAIL_STATUSES:
            out[cid] = False
    return out


def _amend_pair_entries(ws: Path, entries: list[tuple[str, str, bool, bool]],
                        revoked: list[str]) -> tuple[int, int, list[str]]:
    """One transaction per entry: append the ``case-amendment/1`` row
    FIRST, apply the floored ±1 flip to the in-memory posterior only
    after ``ok``, and save the ledger once when something landed (a
    failed save raises — loud, never swallowed). A refused row mutates
    nothing and persists nothing. Returns ``(landed, refused,
    landed_claims)``."""
    import posteriors_case as po
    from rlvr import consolidated_ledger as cl
    from harness_common import utc_now_z

    with po.PosteriorLedger.for_update(ws) as led:
        current = _effective_pair_outcomes(ws)
        ts = utc_now_z()
        landed = 0
        refused = 0
        landed_claims: list[str] = []
        for cid, claim, eff_outcome, target in entries:
            original, amended = current[(cid, claim)]
            if (original if amended is None else amended) != eff_outcome:
                continue
            cp = led.cases.get(cid) or po.CasePosterior(cid)
            d_a = 1 if target else -1
            d_b = -1 if target else 1
            new_a = max(po._ALPHA0, cp.alpha + d_a)
            new_b = max(po._BETA0, cp.beta + d_b)
            applied_a, applied_b = new_a - cp.alpha, new_b - cp.beta
            ok = cl.append(ws, "experience", {
                "schema": CASE_AMEND_SCHEMA, "ts": ts, "case_id": cid,
                "claim_id": claim, "from_passed": bool(eff_outcome),
                "to_passed": bool(target), "d_alpha": applied_a,
                "d_beta": applied_b, "source": "reconcile"})
            if not ok:
                refused += 1
                continue  # commit-first: no mutation, no save
            if applied_a != d_a or applied_b != d_b:
                warn("case_amendment_floor",
                     f"{cid}: posterior desync — floored at the "
                     f"Beta(1,1) support")
            cp.alpha, cp.beta = new_a, new_b
            led.cases[cid] = cp
            landed += 1
            landed_claims.append(str(claim))
            _revoke_derived_rows(ws, str(claim), revoked)
        if landed:
            led.save(ws)
        return landed, refused, landed_claims


def _emit_verdict_delivered(ws: Path, entries, landed_claims) -> None:
    """The loop's ``verdict.delivered`` event per LANDED amendment
    (entries still in flight but refused write nothing and emit
    nothing). Telemetry only, fail-open loud: an emit failure never
    touches the settlement result."""
    try:
        from event_loop import VERDICT_DELIVERED_KIND, _emit_quiet
    except ImportError as exc:
        warn("settlement.verdict_emit", f"{type(exc).__name__}: {exc}")
        return
    landed = set(landed_claims or ())
    for _cid, claim, _effective, target in entries:
        if claim not in landed:
            continue
        _emit_quiet(ws, VERDICT_DELIVERED_KIND,
                    {"claim": claim,
                     "verdict": "VERIFIED" if target else "NEGATIVE"},
                    log_actor="settle_round_credit",
                    log_action="verdict_delivered")


def _environment_update_admits(ws: Path, claim: str, target) -> bool:
    """The looper's environment-update gate (the gatekeeper duty): a
    settlement flip only enters the transaction when the evidence-DAG
    gate ADMITS the increment. The gate is fail-open-loud itself; this
    seam only guards against the import/attribute edge and treats a
    crash as a REFUSAL so a broken gate never silently flips belief."""
    try:
        from event_loop import environment_update_gate
        verdict = "VERIFIED" if target else "NEGATIVE"
        ruling = environment_update_gate(ws, claim, verdict)
        if not ruling.get("admit"):
            # never silent: a refused/unbacked gate leaves an audit trail
            # so a broken gate that blocks every flip is diagnosable
            warn("settlement.env_update_refused",
                 f"{claim}: {ruling.get('reason') or 'refused'}")
        return bool(ruling.get("admit"))
    except (ImportError, OSError, ValueError, TypeError, KeyError,
            AttributeError) as exc:
        warn("settlement.env_update_gate", f"{type(exc).__name__}: {exc}")
        return False


def _pair_entries(ws: Path, eff, status_map, known_cases) -> list:
    """The admitted amendment entries: pairs whose decisive target differs
    from the fold's effective outcome, a known case, and the looper's
    environment-update gate admits."""
    entries = []
    for (cid, claim), (orig, amended) in eff.items():
        effective = orig if amended is None else amended
        target = status_map.get(claim)
        if target is None or target == effective or cid not in known_cases:
            continue
        entry = _admitted_pair_entry(ws, cid, claim, effective, target)
        if entry is not None:
            entries.append(entry)
    return entries


def _admitted_pair_entry(ws: Path, cid: str, claim: str,
                         effective, target):
    """The pair entry, or None when the looper's environment-update gate
    refuses the increment (no flip this pass)."""
    if not _environment_update_admits(ws, claim, target):
        return None
    return (cid, claim, effective, target)


def reconcile_case_settlements(ws: Path,
                               skip: set[str] | None = None) -> dict:
    """The pair-amendment face: when a claim's CURRENT decisive register
    status disagrees with the outcome already observed for its
    (case, claim) pair, append ONE ``case-amendment/1`` audit row FIRST
    and only after the append returns ``ok`` apply the ±1 flip to the
    case posterior (floored at the Beta(1,1) support — a desynced ledger
    can never push the posterior outside it) and save. The amendment is
    one transaction: a refused row mutates NOTHING and persists NOTHING
    (the old belief-first order could flip the belief while the fold —
    which reads the rows — never saw one, so every following pass
    flipped AGAIN); a landed row followed by a failed save raises into
    the telemetry error field, loud and unswallowed. Idempotence lives
    in the fold: once the row lands the effective outcome equals the
    target and every re-run is a read-scan no-op — a retried correction
    can never apply twice. Honest gaps write nothing: a non-decisive
    terminal, a removed claim, a retired case, an unobserved pair, and
    the ``skip`` set (censored/pending outcomes — never an observation).
    The pass also carries the revoke-retry sweep: claims whose
    amendments have ALREADY landed re-attempt revocation while derived
    rows still match them in the knowledge family (see
    ``_pending_revoke_claims``); a failure surfaces on the sibling
    ``case_revocations_error`` field. A derived row that matches the
    amended claim but carries no confirmed workspace binding is kept,
    never retried, and its claim is listed under
    ``case_revocations_unavailable``. Telemetry never raises into the
    pass."""
    out: dict = {"case_amendments": 0, "case_amendments_error": None}
    try:
        status_map = _decisive_status_map(_register_claims(ws), skip)
        known_cases = {c for ids in
                       _cases_by_pq(ws, armed_only=False).values()
                       for c in ids}
        eff = _effective_pair_outcomes(ws)
        entries = _pair_entries(ws, eff, status_map, known_cases)
        # every claim whose amendment has landed — the revoke-retry
        # population, independent of this pass's entries (a converged
        # fold must still sweep, or a failed revoke never retries).
        # The pass's OWN landed amendments ride the sweep too: their
        # in-loop revoke may already have failed, and that failure must
        # be loud in the SAME pass, not one pass later.
        amended_claims = sorted(
            {claim for (_cid, claim), (_orig, amended) in eff.items()
             if amended is not None})
        if not entries and not amended_claims:
            return out
        revoked_claims: list[str] = []
        freshly_landed: list[str] = []
        if entries:
            landed, refused, freshly_landed = _amend_pair_entries(
                ws, entries, revoked_claims)
            out["case_amendments"] = landed
            if refused:
                out["case_amendments_error"] = (
                    f"{refused} amendment row(s) refused — the belief is "
                    f"untouched, the flip re-fires next pass")
            # delivered event per LANDED amendment (no-op entries emit
            # nothing — the fold's own convergence is the dedupe)
            _emit_verdict_delivered(ws, entries, freshly_landed)
        # the revoke-retry sweep: re-attempt while derived rows still
        # match, then re-discover — whatever still matches is what the
        # telemetry sees (the accurate failure test, rewrite included)
        try:
            retry, ambiguous = _pending_revoke_claims(
                ws, sorted(set(amended_claims) | set(freshly_landed)))
            if retry:
                for claim in retry:
                    _revoke_derived_rows(ws, claim, revoked_claims)
                still, _ = _pending_revoke_claims(ws, retry)
                if still:
                    out["case_revocations_error"] = (
                        f"{len(still)} amended claim(s) still carry derived "
                        f"knowledge rows after a revoke re-attempt: "
                        f"{', '.join(still)}")
            if ambiguous:
                out["case_revocations_unavailable"] = ambiguous
        except OSError as exc:
            out["case_revocations_error"] = f"knowledge revocation unavailable: {exc}"
        out["revoked_claims"] = revoked_claims
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        out["case_amendments_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _observation_entries(claims: list[dict], index: dict[str, list[str]],
                         seen: set[tuple[str, str]]
                         ) -> list[tuple[str, str, bool]]:
    """Decisive claims -> (case, claim, passed) entries, skipping every
    pair already in ``seen`` — which this EXTENDS as it builds, so a
    duplicate case id, a duplicate claim, or a second leg arriving at the
    same pair all collapse. The pair is the unit of observation; nothing
    downstream re-checks it."""
    entries: list[tuple[str, str, bool]] = []
    for claim in claims:
        status = str(claim.get("status") or "").upper()
        if status in CASE_PASS_STATUSES:
            passed = True
        elif status in CASE_FAIL_STATUSES:
            passed = False
        else:
            continue
        pq = str(claim.get("answers_question") or "").strip()
        claim_id = str(claim.get("id") or "").strip()
        if not pq or not claim_id:
            continue
        for cid in index.get(pq, ()):
            key = (cid, claim_id)
            if key in seen:
                continue
            seen.add(key)
            entries.append((cid, claim_id, passed))
    return entries


def _apply_case_observations(ws: Path, entries: list[tuple[str, str, bool]],
                             source: str) -> dict:
    """The one observation face: the closed-form posterior update for
    every entry, then one auditable ``case-observation/1`` row per entry.

    The BELIEF is written first, deliberately — the two failure windows
    are not equally bad. Rows-without-the-posterior would leave the pair
    reading as observed forever while the belief never moved: a
    permanent, SILENT gap. Belief-first fails the other way: if the rows
    never land the pair is never marked seen, so every following pass
    re-observes it and the posterior keeps moving.

    That second failure is NOT self-healing even when the write does
    recover: the retried row lands and marks the pair seen, but the
    belief update from the failed pass is already banked — one Bernoulli
    event moves the posterior twice. And for as long as the rows stay
    refused, EVERY following pass re-observes, so the posterior keeps
    moving while ``case_observations`` (which counts rows that actually
    landed) reads lower than the posterior's mass. The error field is
    what makes that divergence loud, and on a shortfall it is set on
    EVERY pass rather than once. ``cases_passed``/``cases_failed`` count
    the entries the pass attempted, not the rows that landed.

    Both failures are counted; neither raises."""
    out = _empty_obs()
    try:
        if not entries:
            return out
        import posteriors_case as po  # the posterior-ledger leaf
        from rlvr import consolidated_ledger as cl
        from harness_common import utc_now_z  # the one timestamp source

        with po.PosteriorLedger.for_update(ws) as led:
            observed = _observed_pairs(ws)
            entries = [e for e in entries if (e[0], e[1]) not in observed]
            if not entries:
                return out
            for cid, _claim, passed in entries:
                cp = led.cases.get(cid) or po.CasePosterior(cid)
                cp.update(passed)
                led.cases[cid] = cp
            led.save(ws)
            ts = utc_now_z()
            landed = sum(
                1 for cid, claim, passed in entries
                if cl.append(ws, "experience", {
                    "schema": CASE_OBS_SCHEMA, "ts": ts, "case_id": cid,
                    "claim_id": claim, "passed": bool(passed),
                    "source": source}))
        passed_n = sum(1 for _, _, ok in entries if ok)
        out["case_observations"] = landed
        out["cases_passed"] = passed_n
        out["cases_failed"] = len(entries) - passed_n
        if landed != len(entries):
            out["case_observations_error"] = (
                f"{len(entries) - landed} observation row(s) refused")
        return out
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        warn("case_settlements", f"{type(exc).__name__}: {exc}")
        out["case_observations_error"] = f"{type(exc).__name__}: {exc}"
        return out


def record_case_settlements(ws: Path, banked: list[str]) -> dict:
    """The ranker's live posterior-update leg: for every dispatch this
    pass newly banked, record ONE Bernoulli observation per linked oracle
    case in the posterior ledger (``runs/posteriors.yaml``) the ranker
    prices every dispatchable claim from.

    The ledger had no live writer: the ranking sampled the wide Beta(1,1)
    prior forever and no settled claim ever moved a case posterior. A
    claim settling PROVEN/VERIFIED (the credit ladder's admission
    vocabulary) passes; NEGATIVE/REFUTED fails; every other terminal
    status records nothing, the same posture the runner's recorder holds.
    A claim without answers_question, or a question no case doc targets,
    writes nothing — the honest cold start, never a fabricated bucket.
    This leg links on ``target_pq`` alone and does NOT filter on arming;
    only the amendment does (see below).

    ``banked`` is the FIRST-settlement set (the settle path's clock), so
    in production each claim reaches this leg at most once. The pair-level
    dedup still applies: a retry pass banking a claim an earlier amendment
    already observed must NOT observe it again. Fail-open: the breakage is
    a counted error field, never a pass break.

    The ARMING-ORDER gap this leg cannot reach (a case armed after its
    claims settled is unreachable from here) is
    ``amend_case_settlements``'s job."""
    try:
        by_id = {str(c.get("id")): c for c in _register_claims(ws)}
        claim_set = [by_id[str(d)] for d in banked if str(d) in by_id]
        entries = _observation_entries(
            claim_set, _cases_by_pq(ws, armed_only=False),
            _observed_pairs(ws))
        return _apply_case_observations(ws, entries, source="fresh")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        warn("case_settlements", f"{type(exc).__name__}: {exc}")
        out = _empty_obs()
        out["case_observations_error"] = f"{type(exc).__name__}: {exc}"
        return out


def amend_case_settlements(ws: Path,
                           skip: set[str] | None = None) -> dict:
    """The late-arm amendment: sweep EVERY decisive-terminal claim against
    the ARMED cases and observe each un-observed pair. ``skip`` (the
    censored/pending claims) never observes: such an outcome is not an
    observation.

    ``record_case_settlements`` keys on ``banked`` — the dispatches whose
    first settlement rode the current pass. That guard bought idempotency
    at the cost of ARMING ORDER: a case armed after its claims settled can
    never observe them (their ids never re-enter ``banked``), so
    ``runs/posteriors.yaml`` is never created in the live ordering and the
    ranker prices every claim from the wide Beta(1,1) prior forever. The
    late-arm ordering is the COMMON one — you learn what to ask after the
    first claims land.

    Idempotent at any wall-clock distance: the dedup set is read from the
    ledger's own ``case-observation/1`` rows, so a re-run is a no-op and
    the belief stays reconcilable with the evidence that produced it.
    Fail-open: a counted error field, never a pass break."""
    try:
        index = _cases_by_pq(ws, armed_only=True)
        if not index:
            return _empty_obs()
        claims = [c for c in _register_claims(ws)
                  if str(c.get("id") or "") not in (skip or set())]
        entries = _observation_entries(
            claims, index, _observed_pairs(ws))
        return _apply_case_observations(ws, entries, source="late-arm")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        warn("case_settlements", f"{type(exc).__name__}: {exc}")
        out = _empty_obs()
        out["case_observations_error"] = f"{type(exc).__name__}: {exc}"
        return out


def _bridge_pool_admission(ws: Path, banked: list[str]) -> dict:
    """The credit-into-pool bridge (the learning→decision bridge's
    settle-side credit face). For every
    FIRST-settlement claim whose strategy pool starved — NO step records
    (``step_credit_totals`` count 0) AND no banked terminal mass
    (``banked_mass`` row count 0; a matched terminal bank already fed
    the pool and a second admission would double-count ONE observation)
    — resolve the dispatch's declared family from the method-family
    usage log keyed by cid and admit a claim-level
    ``observe_step_credit`` observation with credit = the claim's
    terminal credit (the settled ladder value read back off the
    settlement ledger). Every processed claim appends one
    ``posterior-store/1`` credit row to the knowledge family file
    (issue-1004 R2c; the series' only face since the issue-1004 R3
    schema cutover) via
    The posterior bank's ``append_workspace_credit_row``: the degeneracy
    breaker's series (rlvr.signal_guard.recent_credits) and the
    rl-posterior-moved fingerprint count exactly these rows. Counts and
    credits are never normalized away (the signal contract's
    per-observation clause) — the row carries the settled value
    verbatim. The bridge shares the pass's posture: keyed on the
    first-settlement set (a replay admits nothing) and fail-open (a
    broken leg is a counted error field, never a pass break)."""
    out: dict = {"pool_bridged": 0, "pool_bridge_error": None}
    try:
        from rlvr import ledger as rl  # noqa: PLC0415 — lazy
        from rlvr import q_cells as _qc  # noqa: PLC0415
        from rlvr import posterior_bank as _pb  # noqa: PLC0415
        from rlvr.scalar import BAND_ROUND_CREDIT  # noqa: PLC0415

        fam_by_claim = _qc.usage_family_map(ws)
        for cid in banked:
            cid = str(cid)
            _s, step_n = _qc.step_credit_totals(ws, cid)
            if step_n:
                continue          # step-grade stays when records exist
            mass = _qc.banked_mass(ws, cid)
            if mass is None or mass[2] > 0:
                continue          # banked (or unreadable) — never stacked
            settled = rl.fold(ws, f"round_credit/{cid}")
            reward = (settled.get("settlement") or {}).get("reward") \
                if settled else None
            if not isinstance(reward, (int, float)) \
                    or isinstance(reward, bool):
                continue          # honest gap: no settled value to admit
            credit = float(reward)
            fam = fam_by_claim.get(cid, "")
            res = _qc.observe_step_credit(ws, cid, credit,
                                          method_family=fam or None)
            row = _pb.PosteriorBank(ws).append_workspace_credit_row(
                method_family=fam, status=BAND_ROUND_CREDIT,
                credit=credit, claim=cid, dispatch_id=cid,
                credit_kind="step")
            if res.get("appended") and row.get("appended"):
                out["pool_bridged"] += 1
            elif not row.get("appended"):
                warn("settle_round_credit.pool_bridge",
                     f"{cid}: posterior-store credit row refused "
                     f"({row.get('reason')})")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        warn("settle_round_credit.pool_bridge",
             f"{type(exc).__name__}: {exc}")
        out["pool_bridge_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _a1_reward_leg(ws: Path, dispatches: list[dict],
                   banked: list[str]) -> dict:
    """The MACRO reward leg: for every FIRST-settlement claim, compute
    the A1 episode reward (completion + verified milestones - cost) and
    bank it as the ``a1`` selection-feed row. The claim's settled status
    and the measured spend are the production inputs; a pool episode,
    when one exists, supplies the milestone list (the episode schema is
    the one doc source — nothing is invented). Fail-open: a leg failure
    is a counted error field, never a pass break."""
    out: dict = {"a1_rewards": 0, "a1_reward_error": None}
    if not banked:
        return out
    try:
        from rlvr import reward_signal as _rs  # noqa: PLC0415
        by_id = {str(d.get("dispatch_id") or ""): d
                 for d in (dispatches or [])}
        for cid in banked:
            row = by_id.get(str(cid)) or {}
            receipt = _rs.settle_claim_reward(
                ws, str(cid), dispatch_id=str(cid),
                status=str(row.get("status") or ""))
            bank = receipt.get("bank") or {}
            if receipt.get("duplicate") or bank.get("appended"):
                out["a1_rewards"] += 1
            elif bank.get("matched") is False:
                warn("settle_round_credit.a1_reward",
                     f"{cid}: A1 reward not banked "
                     f"({bank.get('reason')})")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        warn("settle_round_credit.a1_reward",
             f"{type(exc).__name__}: {exc}")
        out["a1_reward_error"] = f"{type(exc).__name__}: {exc}"
    return out


def _round_credit_pass(ws: Path, dispatches: list[dict], *,
                       dry_run: bool) -> dict:
    """The round-credit leg: grade (dry run) or settle + bank one round
    per dispatch. Telemetry posture: any failure inside degrades to an
    error field, never a crash (the tick must not die)."""
    try:
        from rlvr.scalar import backfill_artifact_creators, fact_artifacts
        artifacts = fact_artifacts(ws)
        if dry_run:
            from rlvr.scalar import round_credit
            # the SAME backfill the settle path applies, so the dry-run
            # grade matches what a real pass would settle (issue-678 T3)
            dispatch_ids = [str(d.get("dispatch_id") or "")
                            for d in dispatches]
            graded = backfill_artifact_creators(artifacts, dispatch_ids)
            doc = round_credit(dispatches, graded, [])
            return {"settled": 0, "rounds": len(dispatches),
                    "artifacts": len(artifacts), "dry_run": True,
                    "would_settle": len(doc.get("rows") or []),
                    "untraced": len(doc.get("untraced") or []),
                    "rewards": [r.get("r") for r in doc.get("rows") or []]}
        from rlvr.scalar import settle_round_credit
        res = settle_round_credit(ws, dispatches, artifacts, [])
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        return {"settled": 0, "rounds": len(dispatches),
                "error": f"{type(exc).__name__}: {exc}"}
    # the MACRO reward leg rides the same first-settlement set: the A1
    # episode reward becomes the claim-cell selection feed.
    a1 = _a1_reward_leg(ws, dispatches,
                        [str(d) for d in (res.get("banked") or [])])
    out = {"settled": int(res.get("settled") or 0),
           "rounds": len(dispatches), "artifacts": len(artifacts),
           "untraced": len(res.get("untraced") or []),
           "unattributed_waste": res.get("unattributed_waste", 0),
           # the first-settled dispatch ids (the case-posterior leg's
           # key set; run() consumes it and reports the count)
           "banked": [str(d) for d in (res.get("banked") or [])],
           # the corrected/repaired dispatch ids (run() consumes
           # it and reports the count)
           "amended": [str(d) for d in (res.get("amended") or [])],
           "a1_rewards": a1["a1_rewards"]}
    if a1.get("a1_reward_error"):
        out["a1_reward_error"] = a1["a1_reward_error"]
    return out


def _pending_tier_rows(ws: Path) -> int:
    """Settled task rollouts whose settlement carries no tier scalar yet
    — the read-only dry-run face of the episode-tier leg."""
    from rlvr import ledger as rl

    return sum(1 for row in rl.settled(ws, kind="task")
               if "tier" not in (row.get("settlement") or {}))


def _settle_episode_tiers(ws: Path) -> dict:
    """The episode-tier leg: amend every settled task rollout whose
    settlement has no tier scalar yet (rlvr.scalar.settle_workspace_scalars
    — the episode settlement face that writes the experience-tuple birth
    certificate and feeds the continuous scalar prior).

    The amendment face had no live caller: episode tiers stayed unset,
    the tuple extraction view carried no episode rows, and the scalar
    observation feed stayed empty. Same idempotent + fail-open posture as
    the round-credit leg — a re-run amends nothing, and a failure
    degrades to an error field, never a crash (the tick must not die)."""
    try:
        from rlvr.scalar import settle_workspace_scalars
        res = settle_workspace_scalars(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:
        return {"tiers_error": f"{type(exc).__name__}: {exc}"}
    return {"tiers_seen": int(res.get("seen") or 0),
            "tiers_settled": int(res.get("settled") or 0),
            "tiers_by_tier": res.get("by_tier") or {}}


def _settle_case_legs(ws: Path, banked: list[str],
                      amended: list[str],
                      skip: set[str] | None = None) -> dict:
    """The posterior-moving legs of one settlement pass: the Gate C
    degeneracy breaker first (a dead signal freezes everything), then
    fresh -> late-amend -> pair-reconcile, the credit-into-pool bridge
    (frozen signals bridge nothing) and the missing-rollout audit.
    ``skip`` is the censored/pending claim set — an outcome that moves no
    mass is never a case observation either. Fail-open throughout: a
    guard failure never blocks settlement bookkeeping; the
    signal_degenerate stderr line is the loud face. Returns the out-dict
    fields to merge."""
    out: dict = {}
    _frozen = False
    try:
        from rlvr.signal_guard import (freeze_if_degenerate,
                                       recent_credits)
        _frozen = freeze_if_degenerate(
            ws, recent_credits(ws, 5))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError) as _sg_exc:
        warn("settle_round_credit.signal_guard",
             f"{type(_sg_exc).__name__}: {_sg_exc}")
    if _frozen:
        out["signal_frozen"] = True
        out["case_observations"] = 0
        out["cases_passed"] = 0
        out["cases_failed"] = 0
        out["case_amendments"] = 0
        out["pool_bridged"] = 0
        print("settle_round_credit: SIGNAL DEGENERATE — posterior "
              "updates frozen (5 identical credits); diagnose "
              "before re-arming.", file=sys.stderr, flush=True)
    else:
        fresh = record_case_settlements(ws, banked)
        late = amend_case_settlements(ws, skip)
        # the pair-amendment leg rides LAST: it reconciles pairs
        # against the register's current truth, after both
        # observation legs had their byte-identical say
        amended = reconcile_case_settlements(ws, skip)
        # the credit-into-pool bridge rides the SAME non-frozen
        # branch (a frozen signal bridges nothing — the
        # degeneracy breaker's freeze covers this leg too)
        bridge = _bridge_pool_admission(ws, banked)
        out["pool_bridged"] = bridge["pool_bridged"]
        if bridge.get("pool_bridge_error"):
            out["pool_bridge_error"] = bridge["pool_bridge_error"]
        # #800 R2 amendment 4: the missing-rollout audit — a
        # committed dispatch whose claim went terminal without
        # banking a settlement is LOUD (the production C-005
        # silent lie). Fail-open: never blocks the tick.
        try:
            import claims_store as _cstore8
            out["missing_rollouts"] = len(
                _cstore8.audit_missing_rollouts(ws))
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError, RecursionError,
                yaml.YAMLError) as _mr_exc:
            warn("settle_round_credit.missing_rollout_audit",
                 f"{type(_mr_exc).__name__}: {_mr_exc}")
        out["case_observations"] = (
            fresh["case_observations"] + late["case_observations"])
        out["cases_passed"] = (
            fresh["cases_passed"] + late["cases_passed"])
        out["cases_failed"] = (
            fresh["cases_failed"] + late["cases_failed"])
        out["case_observations_late_arm"] = late["case_observations"]
        out["case_amendments"] = amended.get("case_amendments") or 0
        errs = [leg["case_observations_error"]
                for leg in (fresh, late)
                if leg.get("case_observations_error")]
        if amended.get("case_amendments_error"):
            errs.insert(0, amended["case_amendments_error"])
        if amended.get("case_revocations_unavailable"):
            out["case_revocations_unavailable"] = amended["case_revocations_unavailable"]
        if amended.get("case_revocations_error"):
            errs.append(amended["case_revocations_error"])
        if errs:
            out["case_observations_error"] = " | ".join(errs)
    return out


#: why an uncredited claim cannot be credited: a dispatch was attempted
#: (persisted traces exist) and none ever committed, so no ledger row can
#: key the credit to a dispatch
UNATTRIBUTABLE_REASON = "dispatch-never-committed"


def _record_unattributable(ws: Path, uncredited: dict[str, list[str]]) -> None:
    """One durable ``credit_unattributable`` event per (claim, reason), however
    many settlement passes see the condition: ``kunglao_log.emit_once`` keeps
    the emitted keys in a workspace state file, which — unlike a scan of the
    day logs — survives log retention and costs no log read per pass."""
    from kunglao_log import emit_once

    for cid, sources in uncredited.items():
        emit_once(ws, "orchestrator", "credit_unattributable",
                  f"{cid}|{UNATTRIBUTABLE_REASON}", claim=cid,
                  detail=json.dumps(
                      {"claim": cid, "reason": UNATTRIBUTABLE_REASON,
                       "sources": sources}, sort_keys=True))


def _classify_terminal_claims(
        ws: Path, claims: list[dict], outcomes: dict[str, str],
) -> tuple[list[dict], list[str], dict[str, list[str]]]:
    """Split the terminal claims into ``(dispatches, not_dispatched,
    uncredited)``.

    The credit pass stays CLAIM-grained (the ladder's artifact attribution
    joins the facts' creator=C-NN field; the bridge's family map is
    claim-keyed). A terminal claim joins it only through a committed
    dispatch-ledger row; the REAL dispatch id enters at the q-cell bank
    seam (scalar._bank_q_cell_credit resolves it from the ledger). A claim
    without one is classified from the persisted traces
    (claims_store.dispatch_attempts), never guessed: no attempt ever
    touched it -> ``not_dispatched``; an attempt without a commit ->
    ``uncredited``, mapped to the trace kinds that show the attempt. A
    claim whose ledger read failed is left out of all three (one warn) and
    retried by the next pass. Each dispatch row carries the claim's
    ``status`` and recorded outcome word (the settlement's censoring
    classifier keys on them at the bank seam)."""
    dispatches: list[dict] = []
    not_dispatched: list[str] = []
    uncredited: dict[str, list[str]] = {}
    attempts = None
    for claim in claims:
        cid = str(claim.get("id") or "")
        try:
            import claims_store as _cstore8
            _led = _cstore8.latest_committed_dispatch(ws, cid)
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RuntimeError) as _did_exc:
            warn("settle_round_credit.dispatch_id",
                 f"ledger read failed for {cid} "
                 f"({type(_did_exc).__name__}: {_did_exc})")
            continue
        if _led is not None:
            dispatches.append({"dispatch_id": cid,
                               "round": len(dispatches) + 1,
                               "status": str(claim.get("status") or ""),
                               "outcome": outcomes.get(cid, "")})
            continue
        if attempts is None:
            attempts = _cstore8.dispatch_attempts(ws)
        if cid in attempts:
            uncredited[cid] = attempts[cid]
        else:
            not_dispatched.append(cid)
    return dispatches, not_dispatched, uncredited


def run(ws: Path, *, dry_run: bool = False) -> dict:
    """Assemble + settle one pass. Telemetry posture: any failure inside
    degrades to an error field, never a crash (the tick must not die).
    dry_run assembles and grades only — no ledger rows, no Q-cell bank,
    no events.

    Both legs ride the pass: the round-credit settlement (+ its Q-cell
    bank and case-posterior observations) for the terminal-claim set, and
    the episode-tier amendment. The tier leg keys on settled task
    rollouts, not on the round-credit set, so it runs even when no
    terminal claim is currently dispatchable-visible.

    A terminal claim without a committed dispatch is reported, never
    silently skipped: ``not_dispatched`` lists the claims no dispatch
    attempt ever touched (nothing is owed); ``uncredited`` lists those
    with an attempt but no commit, whose credit can never be banked (one
    ``credit_unattributable`` event each, once). A claim whose amended
    knowledge could not be attributed to this workspace is listed under
    ``case_revocations_unavailable``: those rows stay."""
    import claims_store as _cstore8

    claims = _terminal_claim_rows(ws)
    outcomes = {str(c.get("id") or ""): _cstore8.dispatch_failure_reason(
        ws, str(c.get("id") or "")) for c in claims}
    routes = _settle_routes(ws, claims, outcomes)
    dispatches, not_dispatched, uncredited = _classify_terminal_claims(
        ws, claims, outcomes)
    if uncredited and not dry_run:
        _record_unattributable(ws, uncredited)
    # issue-678 T5: the armed-case count rides EVERY pass (dry included)
    # — zero armed cases is the silent gap that kept
    # runs/posteriors.yaml from ever existing, now loud
    armed = armed_case_ids(ws)
    if not armed:
        warn("settle_round_credit.run",
             "no armed oracle cases (oracle/cases/*.yaml missing or "
             "lacking the arming fields channel/hypothesis_ref/"
             "update_map/expected.evidence_refs/mutations) — case "
             "posteriors never move (issue-678 T5)")
    if dispatches:
        out = _round_credit_pass(ws, dispatches, dry_run=dry_run)
        banked = [str(d) for d in (out.pop("banked", None) or [])]
        amended = [str(d) for d in (out.pop("amended", None) or [])]
        if not dry_run:
            out["banked"] = len(banked)
            out["amended"] = len(amended)
            # Fresh leg first: it reports what THIS pass banked; the
            # amendment back-fills and both dedup against the ledger, so
            # the reverse order stays double-count safe. The degeneracy
            # breaker freezes the posterior-moving legs on a dead signal
            # (rl-signal-contract/1 §3), fail-open: a guard failure never
            # blocks settlement bookkeeping — the blocker is the loud face.
            out.update(_settle_case_legs(ws, banked, amended,
                                         skip=set(routes)))
    else:
        out = {"settled": 0, "rounds": 0,
               "reason": ("no terminal claim has a committed dispatch - "
                          "nothing to settle"
                          if not_dispatched or uncredited else
                          "no terminal claims - nothing to settle")}
    # the rollout-chain terminal back-fill rides the SAME settle pass
    # (fail-open inside rollout_chain.close_face; a pending rule-out
    # route leaves the chains open). dry_run writes nothing.
    if not dry_run:
        from rlvr import rollout_chain as _rc_chain
        from rlvr import rollout_relay as _rc_relay
        from rlvr import skill_store as _skill_store
        for d in dispatches:
            cid = str(d.get("dispatch_id") or "")
            route_kind = (routes.get(cid) or (None,))[0]
            _rc_chain.close_face(ws, cid, str(d.get("status") or ""),
                                 route_kind)
            # chain-decision-execution-binding 7.4: settlement marks
            # the relay settled AFTER the
            # close face (the claim's terminal chains; an open chain's
            # relay stays live). Fail-open inside: a persistence failure
            # is ONE canonical warn — never silent, never a blocked
            # settle pass.
            _rc_relay.mark_settled_for_claim(ws, cid)
            # K21: attribute pending skill uses from the settled outcome,
            # then the failed-use retirement sweep (fail-open inside)
            _skill_store.settle_claim_skills(
                ws, cid, str(d.get("status") or ""))
        # promotion executor: evidence-gated, after the demotions
        out["skill_promotions"] = _skill_store.promote_staged(ws)
    from rlvr import scalar as _sc
    out["censored"] = sorted(cid for cid, route in routes.items()
                             if route[0] == _sc.ROUTE_CENSORED)
    out["pending_no_mass"] = sorted(cid for cid, route in routes.items()
                                    if route[0] == _sc.ROUTE_PENDING)
    out["cases_armed"] = len(armed)
    if not_dispatched:
        out["not_dispatched"] = not_dispatched
    if uncredited:
        out["uncredited"] = list(uncredited)
    if dry_run:
        out["would_amend_tiers"] = _pending_tier_rows(ws)
    else:
        out.update(_settle_episode_tiers(ws))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="#634 live round-credit settlement feed")
    ap.add_argument("workspace")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="assemble + grade only; no ledger rows, no bank")
    args = ap.parse_args(argv)
    ws = Path(args.workspace)
    if not (ws / "claim-register.yaml").is_file():
        print(f"settle_round_credit: not a kunglao workspace: {ws}",
              file=sys.stderr)
        return 3
    out = run(ws, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(out, ensure_ascii=False))
    else:
        print("settle_round_credit: " + ", ".join(
            f"{k}={v}" for k, v in out.items()))
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)

    force_utf8()
    sys.exit(main())
