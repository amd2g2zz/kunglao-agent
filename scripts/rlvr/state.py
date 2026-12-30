# -*- coding: utf-8 -*-
"""rlvr/state.py — canonical workspace state signature + V(s) anchor
(issue 396, v0.1.6 RECORDING face; owner pins 2026-09-27).

Issue #420 Phase 2: the implementation body moved here from
scripts/state_signature.py (which stays a thin re-export adapter).

## State signature (the owner spec, mechanized)

``s_t`` = the pre-dispatch workspace state. The workspace already records
every face the owner lists; the only missing piece was a canonical
DISCRETIZED encoding so states are comparable, bucketable, and
table-addressable (issue 386: Q-table keys on state signatures). This module
derives that encoding from EXISTING files only:

  ================  ===================================================
  face              derivation (existing file, tolerant read)
  ================  ===================================================
  fact count        ``facts/F*.md`` frontmatter count (the
                    scalar_settlement.fact_artifacts read precedent);
                    bucketed FACT_BUCKETS: 0 | 1-4 | 5-9 | 10-19 |
                    20-49 | 50+
  verified facts    frontmatter ``status`` in TERMINAL_FACT_STATUSES
                    (the settlement currency's credit terminals:
                    PROVEN / VERIFIED)
  claim pattern     ``claim-register.yaml`` claims: canonical per-status
                    counts, sorted (``NEGATIVE=1|OPEN=2|PROVEN=1``)
  budget fraction   cost telemetry: tuition_curve.cost_state spent /
                    hard cap, clamped [0,1]; bucketed BUDGET_BUCKETS
  chain progress    k/N, first face that answers wins:
                    1. rollout-ledger probe signals (last non-null
                       dense_layers / static_probes / replay_probes,
                       the scalar_settlement._probe_progress
                       aggregation);
                    2. ``runs/oracle-status.json`` armed cases
                       (pass / total, the harvest _oracle_face shape);
                    3. ``runs/mission_ledger.yaml`` last history vector
                       with checks_impl > 0 (oracle_pass / checks_impl);
                    None when no face exists (honest absence)
  phase             ``<ws>/.hook_state.json`` "phase"
                    (DISPATCH/MONITOR/VERIFY/IDLE — the issue-461/issue-527
                    dispatch-lifecycle vocabulary)
  obstacles         ``runs/obstacles/OBS-*.json`` (rlvr.obstacles, the
                    issue-461 attribution face): {present, count, kinds}
                    digest, kinds = sorted ``kind=count`` pattern — the
                    attributed-dead-end inventory as a discriminable
                    signature dim (without causes in state, all
                    dead-ends look identical). Cumulative by design:
                    every recorded failure advances the signature;
                    consumers joining dispatch-time signatures expect
                    drift as attribution accumulates (the fold joins
                    each row's RECORDED hash). No V term — attribution
                    is evidence, not progress
  probe             the epistemic probe tokens (feature_prior.
                    probe_feature_tokens over the workspace's mined
                    features): the die face's byte/token entropy + packer
                    verdict, the floss survivor set's embedded-constant
                    density. Sorted, comma-joined in the signature (``-``
                    when absent); no V term — probe evidence
                    discriminates the opening cell, it never scores
                    progress. No mtime/ordering input: content reads
                    only, so the same target re-probes to the same
                    signature
  sides             RESERVED: always {} — the side-trajectory tree is
                    v0.2 (owner design pin 2026-09-26); the field exists
                    so signatures never re-key when sides land
  ================  ===================================================

Canonical forms (pure, order-stable):

  signature_str  ``state-sig/2|fc=<bucket>|fv=<verified>|cp=<pattern|->|
                 bg=<bucket>|ch=<k/n|->|ph=<phase|->|ob=<kinds|->|
                 pf=<tokens|->|sd=-``
  signature_hash sha256(signature_str)[:12] — the short table key

state-sig/2's tail inserts BEFORE the reserved sides tail (ob=
attribution, pf= epistemic probes, bf= the declared-unknown
belief dim), so sides never re-keys and future dims need no
further version bump; historical rows keep
their own tag in the append-only streams (a recorded row re-signs to
its recorded string — a legacy state doc without the probe key reads
pf=-).

## V(s) anchor (deterministic, lookup-only)

``V(s) = Σ(w_i · term_i) / Σ w_i`` over PRESENT dims (renormalized;
honest absence drops a dim, it never fabricates a 0):

  chain   (w=0.5)  k/N
  facts   (w=0.3)  verified / max(count, 1)
  budget  (w=0.2)  remaining fraction (1 - spent/cap); present iff the
                   cost face has content (the settlement family file's
                   stamped cost-event rows — the ONE face since the
                   issue-1004 R3 cutover) — a fresh workspace with no
                   cost telemetry has no budget dim
  sides   (w=0.0)  RESERVED v0.2 (side completion rate)

No learning, no critic, no data files — weights are documented policy
constants, not fitted parameters. Cold start (no faces at all) anchors
at 0.0.

**v0.2 seam (documented, not built):** per-signature EMPIRICAL
CORRECTION — banked triples grouped by signature give an empirical
pass-rate that refines the anchor (owner pin 2026-09-27). Nothing here
reads the triple bank; the correction lands as a separate v0.2 face so
this anchor stays a pure function of the workspace.

## Mainline situation snapshot stream

Mainline situation snapshot rows (``situation/1``), append-only JSONL of
{schema, ts, trigger, tick, state, signature, signature_hash}: the
mainline situation snapshot sequence the owner separates from tuple
columns (feeds v0.2 ΔV attribution and stall detection; flat V
trajectory = the rigorous "no progress"). Since issue-1004 R2b the rows
live in the consolidated telemetry family file
``runs/telemetry.jsonl`` — the only face since the issue-1004 R3
schema cutover (the pre-move file retires with the R4 CLI). Written
by the loop runner's worker-return / terminal faces. Fail-open
everywhere: recording never breaks the producer.

ZERO DECISION POSTURE: pure reads + fail-open appends. No dispatch,
gate, or settlement face imports this module (pinned by
test_experience_freeze_396).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

from rlvr import consolidated_ledger as _cl

SCHEMA = "state-sig/2"
SITUATION_SCHEMA = "situation/1"

# the settlement currency's fact credit terminals (scalar_settlement
# _CREDIT_TERMINALS semantics; redeclared to keep this module
# dependency-light and import-direction clean)
TERMINAL_FACT_STATUSES = frozenset({"PROVEN", "VERIFIED"})

# issue-678 D-678.5 — graded fact weights for Φ's fact dimension (the
# non-degeneracy fix): the binary certified-count gave Φ only 0.0 or
# 1.0 in live workspaces (facts are either all-certified or none), so
# the incremental reward never produced an intermediate value and the
# transition ledger recorded no partial progress. Documented policy
# constants (this module's precedent — rationale carried, never fitted):
#   1.0  certified terminal — PROVEN/VERIFIED with register backing
#        (the #651 certification gate);
#   0.5  certified substantive non-terminal — grammar-clean INFERRED /
#        STAMP / NEGATIVE / REFUTED (real partial or refuting work);
#   0.25 certified draft — grammar-clean OPEN / DEFERRED (stage-one
#        statuses: the fact exists, nothing concluded yet);
#   0.0  everything else — junk, malformed, unknown-status, or a
#        premature self-declared terminal that failed the certification
#        gate: the #651 wall holds, a fabricated file NEVER lifts Φ.
# Only GRAMMAR-CLEAN facts (certification_scan) carry graded weight —
# the grammar is the admission ticket for every rung.
GRADED_WEIGHT_CERTIFIED = 1.0
GRADED_WEIGHT_PRESENT = 0.5
GRADED_WEIGHT_DRAFT = 0.25
GRADED_WEIGHT_ABSENT = 0.0
GRADED_PRESENT_STATUSES = frozenset({
    "INFERRED", "STAMP", "NEGATIVE", "REFUTED"})
GRADED_DRAFT_STATUSES = frozenset({"OPEN", "DEFERRED"})

# fact-count buckets (upper-inclusive edges): 0 | 1-4 | 5-9 | 10-19 |
# 20-49 | 50+. Discretization keeps signatures bucketable per the owner
# spec; the raw counts ride the snapshot document beside the bucket.
FACT_BUCKET_EDGES = (0, 4, 9, 19, 49)

# budget-fraction buckets: <0.10 | <0.25 | <0.50 | <0.75 | <1.0 | >=1.0.
# Coarse spend bands — the owner's "budget fraction" as a discretized
# signature dim.
BUDGET_BUCKET_EDGES = (0.10, 0.25, 0.50, 0.75, 1.0)

# V-anchor weights: documented policy constants (the repo's lambda
# precedent — rationale carried, never fitted). Chain progress is the
# dominant real progress measure on verifiable-RE tasks; verified-fact
# share second; budget remaining third (capacity to continue).
W_CHAIN = 0.5
W_FACTS = 0.3
W_BUDGET = 0.2
W_SIDES = 0.0  # RESERVED v0.2: side completion rate (weight 0 = absent)

SETTLEMENT_REL = "runs/settlement.jsonl"  # the consolidated cost face


from _common import seq_sum as _seq_sum  # noqa: E402 — the canonical leaf (the per-module redeclaration is retired)


# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn  # noqa: E402 — post-constants, matches the shim layout


def _now() -> str:
    from harness_common import utc_now_z
    return utc_now_z()


# ---------- face readers (tolerant, existing files only) ----------------

def fact_face(ws) -> dict:
    """{"count", "verified", "weighted_fraction"} over facts/F*.md —
    count is fact-file presence (lint owns loudness); verified counts
    only CERTIFIED terminal facts: the fact grammar clean AND the
    terminal status (PROVEN/VERIFIED) register-backed — every claim the
    fact cites is PROVEN in claim-register.yaml, whose promotion gate is
    the only sanctioned writer of that status (the fact-certification
    gate). A self-declared terminal status without the backing is not
    verification: the premature lift was exactly the farmable shape
    (static inflation cancels inside ΔΦ; the premature kind does not).
    ``weighted_fraction`` (issue-678 D-678.5) is the GRADED presence
    value over the same files (1.0 certified terminal / 0.5 certified
    substantive non-terminal / 0.25 certified draft / 0.0 junk — the
    module constants above; only grammar-clean facts carry graded
    weight, so the #651 farm wall holds): Φ's fact term reads it so
    partially-verified workspaces produce intermediate potentials
    instead of the degenerate {0.0, 1.0} the binary pair gave
    (count/verified themselves stay byte-identical — the signature fv=
    dim and the V anchor are untouched)."""
    ws = Path(ws)
    facts_dir = ws / "facts"
    if not facts_dir.is_dir():
        return {"count": 0, "verified": 0, "weighted_fraction": 0.0}
    try:
        import lint_facts
    except ImportError:  # pragma: no cover — deployed together
        from kunglao_log import warn
        warn("rlvr.state.fact_face",
             "the certification gate is unavailable — terminal fact "
             "statuses go uncertified (fail-closed on reward)")
        return {"count": sum(1 for _ in facts_dir.glob("F*.md")),
                "verified": 0, "weighted_fraction": 0.0}
    scan = lint_facts.certification_scan(ws)
    count = verified = 0
    weighted = 0.0
    for path in sorted(facts_dir.glob("F*.md")):
        count += 1  # the file exists: it counts (lint owns loudness)
        info = scan.get(path.stem)
        status = str((info or {}).get("status") or "").strip().upper()
        if info and info["certified"] \
                and info["status"] in TERMINAL_FACT_STATUSES:
            verified += 1
            weighted += GRADED_WEIGHT_CERTIFIED
        elif info and info["certified"] \
                and status in GRADED_PRESENT_STATUSES:
            weighted += GRADED_WEIGHT_PRESENT
        elif info and info["certified"] \
                and status in GRADED_DRAFT_STATUSES:
            weighted += GRADED_WEIGHT_DRAFT
        else:
            # junk / malformed / unknown status / premature terminal:
            # the #651 wall — a fabricated file never lifts Φ
            weighted += GRADED_WEIGHT_ABSENT
    # issue-678 D-678.5: the graded fraction rides beside the binary
    # pair (count/verified stay byte-identical — the signature's fv=
    # dim and the V anchor are untouched; only Φ's fact term grades)
    return {"count": count, "verified": verified,
            "weighted_fraction": (round(weighted / count, 6)
                                  if count else 0.0)}


def fact_bucket(count: int) -> int:
    """Bucket index for a fact count (FACT_BUCKET_EDGES)."""
    for i, edge in enumerate(FACT_BUCKET_EDGES):
        if count <= edge:
            return i
    return len(FACT_BUCKET_EDGES)


def claim_pattern(ws) -> str:
    """Canonical per-status claim counts, status-sorted
    (``NEGATIVE=1|OPEN=2|PROVEN=1``); "" when no register/claims."""
    ws = Path(ws)
    claims: list = []
    try:
        reg = yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8")) or {}
        claims = reg.get("claims") or []
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rlvr.state.claim_pattern", f"{type(exc).__name__}: {exc}")
        claims = []
    if not isinstance(claims, list):
        return ""
    counts: dict[str, int] = {}
    for c in claims:
        if not isinstance(c, dict):
            continue
        status = str(c.get("status") or "").strip().upper()
        if status:
            counts[status] = counts.get(status, 0) + 1
    return "|".join(f"{k}={counts[k]}" for k in sorted(counts))


def budget_fraction(ws, hard_cap: float | None = None) -> float:
    """Spent / hard cap from the cost telemetry (tuition_curve single
    source), clamped into [0, 1]. No cost face -> 0.0."""
    ws = Path(ws)
    try:
        from tuition_curve import cost_state, HARD_CAP_DEFAULT
        cap = float(hard_cap) if hard_cap else float(HARD_CAP_DEFAULT)
        spent = float(cost_state(ws)["spent"])
        return min(max(spent / cap, 0.0), 1.0)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, ZeroDivisionError) as exc:
        warn("rlvr.state.budget_fraction", f"{type(exc).__name__}: {exc}")
        return 0.0


def budget_bucket(fraction: float) -> int:
    """Bucket index for a budget fraction (BUDGET_BUCKET_EDGES)."""
    for i, edge in enumerate(BUDGET_BUCKET_EDGES):
        if fraction < edge:
            return i
    return len(BUDGET_BUCKET_EDGES)


def _probe_signal_progress(ws) -> tuple[int, int] | None:
    """Rollout-ledger probe signals: last non-null dense_layers /
    static_probes / replay_probes value in append order, aggregated
    done/total (scalar_settlement._probe_progress semantics)."""
    from rlvr import ledger as rl  # the package face (issue 420 Phase 2)
    try:
        rows = rl.read(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.state.probe_signal_progress",
             f"{type(exc).__name__}: {exc}")
        return None
    last: dict[str, dict] = {}
    for row in rows:
        for sig in row.get("signals") or []:
            if not isinstance(sig, dict):
                continue
            type_ = str(sig.get("type") or "")
            if type_ in ("dense_layers", "static_probes", "replay_probes") \
                    and isinstance(sig.get("value"), dict):
                last[type_] = sig["value"]
    done = total = 0.0
    for v in last.values():
        d = v.get("passed", v.get("completed", 0))
        t = v.get("total", 0)
        if not isinstance(d, (int, float)) or not isinstance(
                t, (int, float)):
            continue
        done += max(float(d), 0.0)
        total += max(float(t), 0.0)
    if total <= 0:
        return None
    return int(done), int(total)


#: the canonical case-status vocabulary (oracle_runner.check_case + the
#: counts mapping the writer narrows to) — 4-L7
_ORACLE_CASE_STATUSES = frozenset({"pass", "fail", "pending"})


def _oracle_counts_consistent(counts, passed: int, total: int) -> bool:
    """The canonical writer always stamps {"red", "green", "pending"}; a
    present counts block must be numeric and agree with the cases (a
    status flip that forgot the counts block is the all-pass forgery's
    tell). Absent counts: accepted (schema + typed cases already held)."""
    if counts is None:
        return True
    if not isinstance(counts, dict):
        return False

    def _num(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v >= 0

    for key in ("red", "green", "pending"):
        if key in counts and not _num(counts[key]):
            return False
    if "green" in counts and counts["green"] != passed:
        return False
    if all(k in counts for k in ("red", "green", "pending")):
        if counts["red"] + counts["green"] + counts["pending"] != total:
            return False
    return True


def _oracle_status_progress(ws) -> tuple[int, int] | None:
    """runs/oracle-status.json armed cases: (pass, total) — the harvest
    _oracle_face document shape ({"cases": {id: {"status": ...}}}).

    4-L7: the file lives in the worker-writable runs/ between oracle
    runs, and this pair fed the retired Φ oracle dim (the frozen
    .potential) plus the ch= dim — so only the canonical writer's
    schema-validated shape is banked. A doc missing the
    ``oracle-status/1`` schema tag (the cheap all-pass forgery), with a
    non-mapping ``cases``, a non-string or out-of-vocabulary status
    word, or a ``counts`` block contradicting the cases is honest
    absence (None), never progress. Residual (named): a forger who
    copies the full canonical shape is the same trust class as forged
    liveness (oracle_runner's LIVENESS note) — red-team domain, not this
    reader's."""
    p = Path(ws) / "runs" / "oracle-status.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) \
            or doc.get("schema") != "oracle-status/1":
        return None
    cases = doc.get("cases")
    if not isinstance(cases, dict):
        return None
    total = 0
    passed = 0
    for case in cases.values():
        if not isinstance(case, dict):
            return None
        status = case.get("status")
        if not isinstance(status, str) \
                or status.strip().lower() not in _ORACLE_CASE_STATUSES:
            return None
        total += 1
        if status.strip().lower() == "pass":
            passed += 1
    if total <= 0:
        return None
    if not _oracle_counts_consistent(doc.get("counts"), passed, total):
        return None
    return passed, total


def _mission_ledger_progress(ws) -> tuple[int, int] | None:
    """runs/mission_ledger.yaml: the LAST history vector with
    checks_impl > 0 -> (oracle_pass, checks_impl)."""
    p = Path(ws) / "runs" / "mission_ledger.yaml"
    history: list = []
    try:
        led = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        history = led.get("mission", {}).get("history") or []
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError, yaml.YAMLError) as exc:
        warn("rlvr.state.mission_ledger_progress",
             f"{type(exc).__name__}: {exc}")
        history = []
    for vector in reversed(history):
        if not isinstance(vector, dict):
            continue
        try:
            impl = int(vector.get("checks_impl") or 0)
        except (TypeError, ValueError):
            continue
        if impl > 0:
            try:
                passed = int(vector.get("oracle_pass") or 0)
            except (TypeError, ValueError):
                passed = 0
            return (max(passed, 0), impl)
    return None


def chain_progress(ws) -> tuple[int, int] | None:
    """Chain progress k/N — first face that answers wins:
    probe signals -> oracle-status -> mission-ledger history. None when
    no face exists (honest absence never fabricates progress)."""
    return (_probe_signal_progress(ws)
            or _oracle_status_progress(ws)
            or _mission_ledger_progress(ws))


def phase(ws) -> str | None:
    """The dispatch-lifecycle phase (issue-461/issue-527 vocabulary) from .hook_state.json
    (DISPATCH / MONITOR / VERIFY / IDLE). None when absent/invalid."""
    p = Path(ws) / ".hook_state.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = doc.get("phase") if isinstance(doc, dict) else None
    return str(value) if value else None


def obstacle_face(ws) -> dict:
    """The attribution digest over runs/obstacles/ (rlvr.obstacles.face,
    lazy import — the _probe_signal_progress precedent; this module
    stays dependency-light at import time). Tolerant: a missing or
    corrupt registry is the empty digest, never a raise."""
    try:
        from rlvr import obstacles
        return obstacles.face(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.state.obstacle_face", f"{type(exc).__name__}: {exc}")
        return {"present": False, "count": 0, "kinds": ""}


def probe_face(ws) -> list[str]:
    """The epistemic probe tokens (feature_prior.probe_feature_tokens
    over the live workspace's mined features — the die face's entropy
    + packer verdict, the floss survivor set's embedded-constant
    density). Lazy import, fail-open to empty: a broken or absent probe
    face is honest absence (pf=-), never a raise — the same posture as
    obstacle_face. Content reads only (no mtime/ordering input), so the
    same target re-probes to the same tokens."""
    try:
        from rlvr import feature_prior as _fp
        return sorted(_fp.probe_feature_tokens(
            _fp.features_from_workspace(ws)))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.state.probe_face", f"{type(exc).__name__}: {exc}")
        return []


# ---------- canonical snapshot + signature -------------------------------

def _belief_declared_unknown(ws) -> bool:
    """The belief dim: does any claim's current belief declare
    unknowns? Lazy + fail-open (the belief face's own posture)."""
    try:
        from rlvr import belief as _belief  # noqa: PLC0415 — lazy
        return _belief.declared_unknown_present(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.state.belief_declared_unknown",
             f"{type(exc).__name__}: {exc}")
        return False


def _cost_face_present(ws, frac: float) -> bool:
    """The cost face exists: spend was measured this snapshot (the
    budget dim is never dropped while a fraction is readable — the
    snapshot stays self-consistent), or a cost face is on disk (the
    consolidated settlement family file — the only cost face since the
    issue-1004 R3 schema cutover)."""
    if frac > 0.0:
        return True
    return (Path(ws) / SETTLEMENT_REL).is_file()


def snapshot(ws) -> dict:
    """The canonical state document (discretized; sides reserved empty).
    Pure read — never raises on a bare workspace. The budget doc carries
    ``present`` (the cost face exists — the settlement family file, or
    measured spend): the V anchor counts the budget dim only when spend
    was actually measured — a workspace with no cost telemetry
    contributes no budget term."""
    facts = fact_face(ws)
    frac = budget_fraction(ws)
    chain = chain_progress(ws)
    pattern = claim_pattern(ws)
    return {
        "schema": SCHEMA,
        "facts": {"count": facts["count"], "verified": facts["verified"],
                  "bucket": fact_bucket(facts["count"])},
        "claims": {"pattern": pattern},
        "budget": {"fraction": round(frac, 4),
                   "bucket": budget_bucket(frac),
                   "present": _cost_face_present(ws, frac)},
        "chain": None if chain is None else {"k": chain[0], "n": chain[1]},
        "phase": phase(ws),
        "obstacles": obstacle_face(ws),
        "probe": {"tokens": probe_face(ws)},
        "belief": {"declared_unknown": _belief_declared_unknown(ws)},
        "sides": {},  # RESERVED: v0.2 side-trajectory tree (owner pin)
    }


SCENARIO_SCHEMA = "scenario-sig/1"


def scenario_snapshot(ws) -> dict:
    """The learning-key scenario document: the coarse facets only —
    sorted probe tokens, active obstacle kinds (the closed
    rlvr.obstacles KINDS enum), the fact-count bucket and the
    declared-unknown flag. NO exact counters (fv/cp/ch/bg/ph): the
    learning key must MOVE within a task as the scenario changes, but
    must not re-key on every step's exact counts."""
    kinds = str((obstacle_face(ws) or {}).get("kinds") or "")
    kinds_out = tuple(sorted(part.split("=", 1)[0]
                             for part in kinds.split("|") if part))
    return {
        "schema": SCENARIO_SCHEMA,
        "probe": {"tokens": sorted(probe_face(ws))},
        "obstacles": {"kinds": kinds_out},
        "facts": {"bucket": fact_bucket(fact_face(ws)["count"])},
        "belief": {"declared_unknown": _belief_declared_unknown(ws)},
    }


def scenario_str(snap: dict) -> str:
    """The canonical scenario string (order-stable, '-' absent)."""
    tokens = (snap.get("probe") or {}).get("tokens") or []
    kinds = (snap.get("obstacles") or {}).get("kinds") or ()
    belief = snap.get("belief") or {}
    return (f"{SCENARIO_SCHEMA}"
            f"|pf={','.join(str(t) for t in sorted(tokens)) or '-'}"
            f"|ob={','.join(str(k) for k in sorted(kinds)) or '-'}"
            f"|fc={(snap.get('facts') or {}).get('bucket', 0)}"
            f"|bf={'u' if belief.get('declared_unknown') else '-'}")


def scenario_signature(ws) -> str:
    """THE learning-key scenario signature: sha256[:12] of
    ``scenario_snapshot`` — read and write faces key the posterior at
    this ONE function (the read/write contract: the dispatch write side
    and the learner draw resolve the same key from the same workspace
    state)."""
    return hashlib.sha256(
        scenario_str(scenario_snapshot(ws)).encode("utf-8")).hexdigest()[:12]


def signature_str(snap: dict) -> str:
    """The canonical signature string — the issue-386 Q-table key form.
    Order-stable; '-' marks an absent dim; ob= is the attributed
    dead-end inventory (issue 461); the pf= dim carries the epistemic
    probe tokens (sorted, comma-joined); sides stays '-' until v0.2."""
    pattern = (snap.get("claims") or {}).get("pattern") or "-"
    chain = snap.get("chain")
    chain_part = "-" if not chain else f"{chain['k']}/{chain['n']}"
    phase_part = snap.get("phase") or "-"
    budget = snap.get("budget") or {}
    facts = snap.get("facts") or {}
    kinds = (snap.get("obstacles") or {}).get("kinds") or "-"
    tokens = (snap.get("probe") or {}).get("tokens") or []
    probe_part = ",".join(str(t) for t in sorted(tokens)) or "-"
    belief = snap.get("belief") or {}
    belief_part = "u" if belief.get("declared_unknown") else "-"
    return (f"{SCHEMA}|fc={facts.get('bucket', 0)}"
            f"|fv={facts.get('verified', 0)}"
            f"|cp={pattern}"
            f"|bg={budget.get('bucket', 0)}"
            f"|ch={chain_part}"
            f"|ph={phase_part}"
            f"|ob={kinds}"
            f"|pf={probe_part}"
            f"|bf={belief_part}"
            f"|sd=-")


def signature_hash(snap: dict) -> str:
    """Short table-addressable hash of the canonical signature."""
    return hashlib.sha256(
        signature_str(snap).encode("utf-8")).hexdigest()[:12]


# ---------- V(s) anchor (deterministic, lookup-only) ----------------------

def v_anchor(snap: dict) -> float:
    """The deterministic progress anchor V(s): weighted mean over PRESENT
    dims (absent dims renormalize out; no faces -> 0.0). Pure — no
    learning, no banked data (per-signature empirical correction is the
    documented v0.2 seam). Result in [0, 1]."""
    terms: list[tuple[float, float]] = []
    chain = snap.get("chain")
    if chain:
        n = int(chain.get("n") or 0)
        k = int(chain.get("k") or 0)
        if n > 0:
            terms.append((W_CHAIN, min(max(k / n, 0.0), 1.0)))
    facts = snap.get("facts") or {}
    count = int(facts.get("count") or 0)
    if count > 0:
        verified = int(facts.get("verified") or 0)
        terms.append((W_FACTS, min(max(verified / count, 0.0), 1.0)))
    budget = snap.get("budget") or {}
    if budget.get("present"):
        frac = float(budget.get("fraction") or 0.0)
        terms.append((W_BUDGET, min(max(1.0 - frac, 0.0), 1.0)))
    # W_SIDES stays 0.0 in v0.1.6 — the reserved side-completion seam
    if not terms:
        return 0.0
    # numpy adoption (issue 420 Phase 2, README rule 1): the weighted
    # mean's two float reductions run through _seq_sum — input order over
    # the terms list, bit-identical to the former builtin-sum loops and
    # interpreter-stable (builtin sum() went Neumaier in 3.12).
    total_w = _seq_sum([w for w, _ in terms])
    return _seq_sum([w * t for w, t in terms]) / total_w


# ---------- mainline situation snapshot stream ----------------------------

def v_from_workspace(ws) -> float:
    """V(s) over the workspace as it stands (the situation-stream and
    runner face). Pure; deterministic."""
    return v_anchor(snapshot(ws))


def append_snapshot(ws, trigger: str, tick=None, ts=None) -> dict:
    """Append one mainline situation snapshot row to the consolidated
    telemetry family file (runs/telemetry.jsonl). Fail-open: any failure
    returns {"appended": False, ...} and never raises into the producer
    (recording never breaks the loop). ``tick=None`` inherits the
    convergence-ledger tick (kunglao_log.current_tick)."""
    ws = Path(ws)
    row: dict = {}
    try:
        if tick is None:
            from kunglao_log import current_tick
            tick = current_tick(ws)
        state = snapshot(ws)
        row = {
            "schema": SITUATION_SCHEMA,
            "ts": ts or _now(),
            "trigger": str(trigger),
            "tick": tick,
            "state": state,
            "signature": signature_str(state),
            "signature_hash": signature_hash(state),
        }
        return {"appended": bool(_cl.append(ws, "telemetry", row)),
                "row": row}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, RecursionError,
            yaml.YAMLError) as exc:  # telemetry, never the producer
        warn("append_snapshot", f"{type(exc).__name__}: {exc}")
        return {"appended": False, "row": row}


def read_situations(ws) -> list[dict]:
    """Tolerant read of the snapshot stream (missing -> []): the
    telemetry family file's situation rows (the only face since the
    issue-1004 R3 schema cutover)."""
    return [row for row in
            _cl.read(ws, "telemetry", schema_prefix="situation")
            if isinstance(row, dict)]


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
