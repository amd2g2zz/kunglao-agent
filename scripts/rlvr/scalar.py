# -*- coding: utf-8 -*-
"""rlvr/scalar.py — two-level settlement + 3-tuple extraction (issue 379).

Issue #420 Phase 2: the implementation body moved here from
scripts/scalar_settlement.py (which stays a thin re-export adapter).

Level 1 — EPISODE settlement (reward-rules.yaml v2 ``tier_table``): the
fine-grained tiered scalar (GOLD 1.0 / SILVER 0.7 / BRONZE 0.4 /
NEUTRAL 0 / RED 0) entered by pure if-then conditions over MECHANICAL
dimensions (oracle verdict + probe sub-scores, evidence class,
cost-vs-class-reference, difficulty). Tier evaluation is FIRST-MATCH in
severity order with RED override. The tier scalar refines WITHIN the v1
polarity bands — it never raises a SETTLED_RED row and never lowers a
SETTLED_GREEN row's ledger reward (task/oracle-green is never_demoted).

Level 2 — ROUND credit settlement: per-dispatch rows
``r_i = full-credit artifacts created in dispatch i + one trace total per
demotion class present - attributed waste``, provenance-exact via the fact
frontmatter ``creator`` field (the dispatch trace id the worker echo'd at
creation). NO positional weighting — the time-preference ruling removed
the per-step weighting symbol from this design twice: the round index
orders rows, it never weights them; ``untraced`` artifacts are listed and
counted toward no dispatch. Issue 433 (value alignment, anti
fact-farming): credit is a VALUE LADDER, not a verified-count —
``verified`` is the admission ticket, ``cited / used-toward-stage`` is
the value condition; uncited verified artifacts settle one trace total
per dispatch row (the exploration option, worthless until cited), and a
late citation back-promotes through the amendment path. Issue 438
closes the ACTIVE vector: the citation surfaces are worker-writable
(one question-bearing claim stamp on N facts), so at most
CITED_CAP_DEFAULT cited artifacts per dispatch row settle FULL —
deterministic id-sort selection, no preference channel; the excess
joins the class demotion face as ``cited_over_cap``, and a capped
artifact that lands within a later settlement's cap amends up through
the same late-cite path. See the ladder block at ROUND_CREDIT_FULL.

Settlement output — the experience 3-tuple ``(s, a, r)`` is extracted AT
settlement as a first-class settlement-document field
(``experience_tuple``): the tuple's birth certificate. The tuple store is
the RL experience base; the contextual Q table (M1) is its soft-Q view.

Prior wiring: ``scalar_observations`` feeds compute_priors as a NEW
additive source (continuous scalars -> Normal-Gamma, an exponential-family
conjugate update — NOT Beta-Bernoulli; exponential-family Thompson
sampling regret is grounded in Russo & Van Roy 2014 "Learning to Optimize
via Posterior Sampling" + the information-ratio bound, which is why the
scalar posterior stays in the exponential family the TS literature
covers).

The import surface is allowlisted and pinned by test: pure if-then over
machine signals — no model-call path, no judgment slots (U3 extended).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np  # issue 420: ordered-float reductions only (see _seq_sum)
import yaml

from rlvr import ledger as rl  # the package face (issue 420 Phase 2)
from rlvr import learning_seal as _seal  # the row seal (additive at write)

# the round-credit rollout kind — the ledger's OPEN ENUM registration API
# (a new kind is one register_kind entry, never an ad-hoc string).
# the PROVENANCE reward rail — this kind's settled value is a
# sum in credit units, never a [0,1] reward; see ledger.REWARD_RAIL_*.
rl.register_kind("round_credit", "per-dispatch round credit row (issue 379)",
                 rail=rl.REWARD_RAIL_PROVENANCE)

KIND_ROUND_CREDIT = "round_credit"
BAND_ROUND_CREDIT = "ROUND_CREDIT"
RULE_ROUND_CREDIT = "round/provenance-credit"
RULE_NEUTRAL = "tier/neutral"
RULE_RED = "tier/red"

# --- round-credit VALUE LADDER (issue 433: anti fact-farming) --------------
#
# Declared in reward-rules.yaml round_credit.value_ladder; FIRST-MATCH:
#   cited / used-toward-stage verified artifact -> FULL 1.0
#   refuted-with-replay-evidence -> TRACE (information option)
#   verified but never cited -> TRACE (exploration option, worthless
#     until cited; demotion reason uncited_verified)
#   action success / tool ran -> 0
# No stage-milestone arm is declared: a milestone artifact (layer
# falls, key recovered) is stage use by construction, so it enters
# through the cited / used-toward-stage arm and keeps full credit
# there (plus the existing V-jump attribution face); an unlinked
# milestone settles the exploration-option trace — the disclosed
# under-credit-only assumption (issue 438 minor tail removed the
# declaration-only leg).
# ``verified`` is the ADMISSION TICKET, ``cited`` the value condition —
# the issue-433 inversion. The uncited demotion is a CLASS demotion: one
# trace total per dispatch row per demotion class, never a per-unit
# price — N farmed facts earn the same single exploration-option value
# as one, so the farming gradient dies at any N; back-promotion is
# per-fact via late citation (the amendment path).
#
# Issue 438 (the ACTIVE farming vector): the citation surfaces are
# worker-writable (fact frontmatter ``claim_id``; lint registers
# EXISTENCE only), so ONE question-bearing claim stamp on N verified
# facts would settle N x full. The per-dispatch cited cap closes it: at
# most CITED_CAP_DEFAULT cited artifacts per dispatch row earn FULL; the
# excess settles at the TRACE CLASS level (one trace total for the
# capped class, mirroring the uncited demotion's class semantics) under
# the named reason ``cited_over_cap`` — auditable, the worker sees WHY.
# Selection is DETERMINISTIC — the row's cited artifacts sort by
# artifact id, the first K stay full (no preference channel). Genuine
# deep citations still reward: a capped artifact that lands within a
# LATER settlement's cap amends up through the existing late-cite path
# (no extra code).
#
# Owner ruling 2026-09-28: within-cell homogeneity is a STATE-SIGNATURE
# property, not a reward property — NO reward-side normalization here;
# the cell structure already conditions the comparison (the full ruling
# wording lives in reward-rules.yaml round_credit.value_ladder.note).
ROUND_CREDIT_FULL = 1.0
DEMOTION_UNCITED_VERIFIED = "uncited_verified"
DEMOTION_REFUTED_INFORMATION = "refuted_with_replay_evidence"
# issue 438 per-dispatch cited cap: at most this many cited artifacts
# per dispatch row settle FULL; the excess demotes to the TRACE class
# (reason below). A named module constant ON PURPOSE (minimum diff) —
# the reward-rules.yaml promotion is a declared follow-up, not this
# change.
CITED_CAP_DEFAULT = 2

# --- the deliverable-citation producer (issue 678, T2) ---------------------
#
# ``cited_ids`` had NO production caller: ``cited_by_deliverable`` was
# permanently False and the deliverable half of the issue-433 citation
# relation was dead (only the claim-provenance leg ever fired). The
# producer scans the deliverable-facing document trees (notes/ results
# layer, analyses/ long-form, runs/deliverables/) for ``F<NNN>`` fact-id
# mentions. Content reads only, tolerant: an unreadable file contributes
# no citations and never raises (the question_claims precedent).
CITED_DELIVERABLE_RELS = ("notes", "analyses", "runs/deliverables")
CITED_DELIVERABLE_SUFFIXES = frozenset({".md", ".txt", ".yaml", ".yml"})
FACT_ID_CITE_RE = re.compile(r"\bF\d{3}\b")
DEMOTION_CITED_OVER_CAP = "cited_over_cap"

# --- settlement fairness: the sorted observation face -----------------------
#
# The banked ladder receipt stays the ladder value; cost enters ONLY the
# r_sorted companion (r_sorted = r_ladder - LAMBDA * cost), an
# ordering/observation field for downstream consumers. The offline spike
# measured the cost term as tie-breaking power alone (Spearman 0.929
# against the ladder ordering) — so it prices the receipt never: same
# output at higher cost ranks lower on r_sorted, settles identically on
# reward. LAMBDA is a documented policy constant, not a fitted parameter
# (the state.py precedent). Cost is the caller's normalized units —
# token/hour scale constants live with the transition ledger
# (the retired transition face's COST_TOKENS_DIV / COST_SECONDS_DIV).
SORT_COST_LAMBDA = 1.0

# The branch_budget hard constraint's settlement face: overrun is waste
# in the SAME unit as the ladder (1.0 = one full-credit artifact). Wall
# overrun normalizes at the transition ledger's hour scale (one wasted
# wall-hour = one waste unit); each retry over the declared budget books
# one waste unit. Both dimensions are measured facts — a budget without
# a usage (or the reverse) cannot overrun and books nothing.
BUDGET_RETRY_WASTE_UNIT = 1.0
# cross-linked by comment, not import (the dead_letter.DLQ_ATTEMPTS
# precedent): the retired transition face's COST_SECONDS_DIV was the same
# hour scale — one value per repo, restated here only because the
# scalar engine's import allowlist stays intra-package-rlvr minimal.
BUDGET_WALL_DIV = 3_600.0

# outcome_class vocabulary — the act-outcome taxonomy the strategy
# learning faces book against. BLOCKED is the environment refusing the
# act (the measured noise source: infra outcomes dominating clean
# strategy failures); TIMEOUT is right-censored (the end was never
# observed); everything else is the strategy's own outcome. Conservative
# membership: only BLOCKED classifies infra — a crashed or failed act
# still carries strategy signal, a refused act carries none.
OUTCOME_STRATEGY = "strategy"
OUTCOME_INFRA = "infra"
OUTCOME_CENSORED = "censored"
INFRA_OUTCOMES = frozenset({"BLOCKED"})
CENSORED_OUTCOMES = frozenset({"TIMEOUT"})

# --- settlement censoring: the outcome classes the close path books ------
#
# A claim whose outcome is parked/expired/killed or an infrastructure
# failure carries NO strategy signal: censoring removes information, it
# never adds wrong signal. The route below keeps those outcomes out of
# every Beta/mass face and records them as censored on the settlement
# receipt. Decisive-success outcomes never censor (their settlement is
# the ladder's own signal); the rule-out outcomes get their own sign.
CENSORED_CLAIM_STATUSES = frozenset({"DEFERRED", "STALE", "SUPERSEDED",
                                     "DEAD"})
SUCCESS_CLAIM_STATUSES = frozenset({"PROVEN", "VERIFIED"})
RULE_OUT_CLAIM_STATUSES = frozenset({"NEGATIVE", "REFUTED"})

#: the rule-out FINDING class: a NEGATIVE fact is a proven-negative
#: rule-out (the hypothesis arm died on evidence — real verified work).
#: A REFUTED fact is a REFUTED PROPOSITION (the finding itself failed —
#: the strategy's own outcome, priced by the ladder as failure).
RULE_OUT_FACT_STATUSES = frozenset({"NEGATIVE"})

#: the settlement's censoring route kinds -> the receipt marker key
ROUTE_CENSORED = "censored"
ROUTE_PENDING = "pending_no_mass"

#: infrastructure failure reason markers (normalized: lowercase, the
#: ``_``/space run collapsed to ``-``): a dispatch that died on the
#: model-API quota or the API itself is an environment outcome, never a
#: strategy outcome.
_INFRA_REASON_MARKERS = ("quota", "rate-limit", "api-error", "api-quota")
#: the right-censoring reason markers (the end was never observed)
_CENSORED_REASON_MARKERS = ("timeout", "timed-out")


def _normalize_word(word: str) -> str:
    return re.sub(r"[\s_]+", "-", str(word or "").strip().lower())


def outcome_censor_class(word: str) -> str | None:
    """The censoring class (OUTCOME_CENSORED / OUTCOME_INFRA) of one
    settlement outcome word: the act-outcome classes first (classify_
    outcome — TIMEOUT censored, BLOCKED infra), then the infrastructure
    failure reasons (timeout family censored; the commit-transaction's
    ``step-<name>-failed`` family and the quota / API failures infra).
    None = a strategy outcome (settles on the ladder). Pure; never
    guesses an unknown word into a class."""
    s = str(word or "").strip()
    if not s:
        return None
    cls = classify_outcome(s)
    if cls in (OUTCOME_CENSORED, OUTCOME_INFRA):
        return cls
    low = _normalize_word(s)
    if any(marker in low for marker in _CENSORED_REASON_MARKERS):
        return OUTCOME_CENSORED
    if low.startswith("step-") and low.endswith("-failed"):
        return OUTCOME_INFRA
    if any(marker in low for marker in _INFRA_REASON_MARKERS):
        return OUTCOME_INFRA
    return None

TIER_GOLD = "GOLD"
TIER_SILVER = "SILVER"
TIER_BRONZE = "BRONZE"
TIER_TRACE = "TRACE"    # v3 validator output-scale name (issue 390/396)
TIER_NEUTRAL = "NEUTRAL"
TIER_RED = "RED"
MEASURED_TIERS = frozenset({TIER_GOLD, TIER_SILVER, TIER_BRONZE, TIER_RED})

# Normal-Gamma prior constants — documented policy constants (the lambda
# precedent: values carry a one-line rationale, they are not fitted).
NG_MU0 = 0.5     # scalar support midpoint (tiers live in [0, 1])
NG_KAPPA0 = 1.0  # one pseudo-observation of prior strength (weak)
NG_A0 = 1.0
NG_B0 = 1.0
from kunglao_log import warn  # canonical warn: one impl, dedupe + ledger face


def _now() -> str:
    from harness_common import utc_now_z
    return utc_now_z()


def _last(signals: list[dict], type_: str):
    """Last machine signal value of a type (fold order = append order)."""
    val = None
    for s in signals:
        if str(s.get("type") or "") == type_:
            val = s.get("value")
    return val


# --- dimension extraction (pure, mechanical) -------------------------------

def _probe_progress(signals: list[dict]) -> tuple[float, int, int] | None:
    """Aggregate probe sub-scores (checker static X/Y + replay N/M + chain
    dense layers): (done, total, faces) -> progress p. None when no probe
    face is present."""
    done = total = 0
    for type_ in ("static_probes", "replay_probes", "dense_layers"):
        v = _last(signals, type_)
        if not isinstance(v, dict):
            continue
        d = v.get("passed", v.get("completed", 0))
        t = v.get("total", 0)
        if not isinstance(d, (int, float)) or not isinstance(t, (int, float)):
            continue
        done += max(float(d), 0.0)
        total += max(float(t), 0.0)
    if total <= 0:
        return None
    return done, total, 1


def outcome_dim(signals: list[dict]) -> dict | None:
    """D1 outcome: PASS / partial(p) / FAIL from the oracle verdict plus
    the mechanical probe sub-scores. None when no verdict exists (the
    outcome axis is missing — nothing settles through this leg)."""
    verdict = _last(signals, "oracle_verdict")
    if verdict is None:
        return None
    verdict = str(verdict).strip().lower()
    progress = _probe_progress(signals)
    if verdict == "pass":
        return {"outcome": "pass", "p": 1.0}
    if progress is not None and progress[0] > 0:
        done, total, _ = progress
        return {"outcome": "partial", "p": done / total}
    return {"outcome": "fail", "p": 0.0}


def difficulty_dim(signals: list[dict]) -> str | None:
    """D2 difficulty: the unit manifest's resistance marker."""
    v = _last(signals, "unit_difficulty")
    v = str(v or "").strip().lower()
    return v if v in ("hard", "standard") else None


def evidence_dim(signals: list[dict]) -> str | None:
    """D4 evidence class: rerun-reproducible vs asserted-only."""
    v = _last(signals, "evidence_class")
    v = str(v or "").strip().lower()
    return v if v in ("reproducible", "asserted") else None


def cost_dim(signals: list[dict], cost_reference: dict) -> dict | None:
    """D3 cost: session spend vs the unit-class reference (class median +
    k from the measured exp1-7 distribution). None when no cost signal or
    an unknown class (no reference -> no cost judgment)."""
    cost = _last(signals, "session_cost")
    unit_class = _last(signals, "unit_class")
    if not isinstance(cost, (int, float)):
        return None
    medians = (cost_reference or {}).get("unit_class_median_usd") or {}
    median = medians.get(str(unit_class or ""))
    if not isinstance(median, (int, float)) or median <= 0:
        return None
    k = float((cost_reference or {}).get("k") or 0) or None
    ratio = float(cost) / float(median)
    return {"cost": float(cost), "median": float(median), "ratio": ratio,
            "within_median": ratio <= 1.0,
            "expensive": bool(k is not None and ratio > k)}


def extract_dimensions(signals: list[dict],
                       cost_reference: dict) -> dict:
    """All mechanical dimensions from one machine signal set (each cites
    its measurement source in reward-rules.yaml v2)."""
    return {
        "outcome": outcome_dim(signals),
        "difficulty": difficulty_dim(signals),
        "evidence": evidence_dim(signals),
        "cost": cost_dim(signals, cost_reference),
        "probes": _probe_progress(signals),
    }


# --- the tier engine (pure if-then, first-match by severity) ---------------

def classify_tier(signals: list[dict], tier_table: dict,
                  cost_reference: dict) -> dict:
    """Deterministic tier classification over mechanical dimensions.

    First-match in severity_order (RED override first), anti-pollution
    gate: fewer than min_machine_signals machine signals or zero
    corroborating dimensions land NEUTRAL. Returns {tier, tier_reward,
    tier_rule_id, dimensions, evidence_refs, inefficient?}."""
    machine = [s for s in (signals or []) if not s.get("advisory")]
    scalars = tier_table.get("scalars") or {}
    min_signals = int(tier_table.get("min_machine_signals") or 1)
    dims = extract_dimensions(machine, cost_reference)
    refs = [f"{s.get('type')}:{s.get('source')}="
            f"{json.dumps(s.get('value'), ensure_ascii=False, sort_keys=True)}"
            for s in machine]

    def _out(tier: str, rule_id: str, **extra) -> dict:
        doc = {"tier": tier, "tier_reward": float(scalars.get(tier, 0.0)),
               "tier_rule_id": rule_id, "dimensions": dims,
               "evidence_refs": refs}
        doc.update(extra)
        return doc

    outcome = dims["outcome"]
    corroborators = sum(1 for key in ("difficulty", "evidence", "cost",
                                      "probes") if dims[key] is not None)
    if outcome is None or corroborators == 0 or len(machine) < min_signals:
        return _out(TIER_NEUTRAL, RULE_NEUTRAL)
    if outcome["outcome"] == "fail":
        return _out(TIER_RED, RULE_RED)  # RED overrides everything
    if outcome["outcome"] == "partial":
        rule = str(tier_table.get("partial_rule") or "tier/partial-dense")
        return _out(TIER_BRONZE, rule, partial=outcome["p"])
    if dims["cost"] is not None and dims["cost"]["expensive"]:
        rule = str(tier_table.get("expensive_rule")
                   or "tier/bronze-expensive")
        return _out(TIER_BRONZE, rule, inefficient=True)
    within = dims["cost"] is None or dims["cost"]["within_median"]
    hard = dims["difficulty"] == "hard"
    reproducible = dims["evidence"] == "reproducible"
    if hard and reproducible and within:
        return _out(TIER_GOLD, "tier/gold")
    if (reproducible or hard) and within:
        return _out(TIER_SILVER, "tier/silver")
    return _out(TIER_BRONZE, "tier/bronze")


# --- the experience 3-tuple (settlement output) ----------------------------

def extract_tuple(signals: list[dict], tier_doc: dict) -> dict:
    """(s, a, r) at settlement — s from the unit manifest signals
    (family x tier x difficulty-marker), a from the strategy arm + key
    method choices, r from the tier scalar. Absent dims are explicit
    nulls (honest absence, not missing keys)."""
    dims = tier_doc.get("dimensions") or {}
    choices = _last(signals, "method_choices")
    return {
        "s": {"family": _last(signals, "unit_family"),
              "tier": _last(signals, "unit_tier"),
              "difficulty": dims.get("difficulty")},
        "a": {"arm": _last(signals, "strategy_arm"),
              "choices": list(choices) if isinstance(choices, list) else []},
        "r": float(tier_doc.get("tier_reward", 0.0)),
    }


# --- episode scalar settlement (the amendment face) ------------------------

def settle_workspace_scalars(ws, rules_path: Path | str | None = None,
                             now=None) -> dict:
    """Append the tier-scalar amendment for every settled task rollout
    whose settlement does not carry one yet. Idempotent; the v1 band,
    reward and rule_id are preserved verbatim (the scalar refines within
    the polarity currency); a v1 RED/ADVERSE band forces tier RED, a v1
    NEUTRAL stays tier NEUTRAL (pending is pending). Returns
    {"seen", "settled", "by_tier"}."""
    ws = Path(ws)
    from rlvr import reward as rs  # the package face (issue 420 Phase 2)
    doc = rs.load_rules(rules_path)
    tier_table = doc.get("tier_table") or {}
    cost_reference = doc.get("cost_reference") or {}
    by_tier: dict[str, int] = {}
    settled_n = seen = 0
    for row in rl.settled(ws, kind="task"):
        st = row.get("settlement") or {}
        if "tier" in st:
            continue
        seen += 1
        tier_doc = classify_tier(row.get("signals") or [], tier_table,
                                 cost_reference)
        band = str(st.get("band") or "")
        if band in ("SETTLED_RED", "ADVERSE"):
            tier_doc = dict(tier_doc, tier=TIER_RED,
                            tier_reward=float(
                                tier_table.get("scalars", {}).get(
                                    TIER_RED, 0.0)),
                            tier_rule_id=RULE_RED)
        elif band == "NEUTRAL" or not band:
            tier_doc = dict(tier_doc, tier=TIER_NEUTRAL,
                            tier_reward=float(
                                tier_table.get("scalars", {}).get(
                                    TIER_NEUTRAL, 0.0)),
                            tier_rule_id=RULE_NEUTRAL)
        amended = dict(st)
        amended["tier"] = tier_doc["tier"]
        amended["tier_reward"] = tier_doc["tier_reward"]
        amended["tier_rule_id"] = tier_doc["tier_rule_id"]
        amended["tier_dimensions"] = tier_doc["dimensions"]
        amended["tier_evidence_refs"] = tier_doc["evidence_refs"]
        if "partial" in tier_doc:
            amended["tier_partial"] = tier_doc["partial"]
        if "inefficient" in tier_doc:
            amended["tier_inefficient"] = tier_doc["inefficient"]
        amended["experience_tuple"] = extract_tuple(
            row.get("signals") or [], tier_doc)
        amended["tier_settled_ts"] = now or _now()
        res = rl.settle(ws, str(row.get("rollout_id")), amended,
                        sign=_seal.sign_row)  # seal before the ledger write
        if res.get("appended"):
            settled_n += 1
            by_tier[tier_doc["tier"]] = \
                by_tier.get(tier_doc["tier"], 0) + 1
        else:
            warn("settle_workspace_scalars",
                 f"{row.get('rollout_id')}: {res.get('reason')}")
    return {"seen": seen, "settled": settled_n, "by_tier": by_tier,
            "rules_version": doc.get("version")}


def tuples(ws, kind: str = "task") -> list[dict]:
    """Read face over the extracted 3-tuples (the tuple store view of the
    settlement birth certificates; consumers = the contextual Q table)."""
    out: list[dict] = []
    for row in rl.settled(ws, kind=kind):
        st = row.get("settlement") or {}
        tup = st.get("experience_tuple")
        if not tup:
            continue
        out.append(dict(tup, rollout_id=str(row.get("rollout_id")),
                        tier=st.get("tier"),
                        settled_ts=st.get("tier_settled_ts")))
    return out


# --- round credit settlement -------------------------------------------------

_CREDIT_TERMINALS = frozenset({"PROVEN", "VERIFIED"})
_REFUTATION_STATUSES = frozenset({"NEGATIVE", "REFUTED"})


def _artifact_cited(artifact: dict) -> bool:
    """The citation relation — the issue-433 single chokepoint.

    An artifact is credited iff independently checked downstream use is
    recorded (``verified_deliverable_use``) OR it is linked
    via claim provenance to a question-bearing claim
    (``answers_question`` — the fact frontmatter claim_id resolving in
    claim-register.yaml to a claim with a non-null answers_question; the
    same surface the verdict scorer walks pq -> claim -> linked fact).
    Pure: same artifact face -> same verdict; the workspace-side
    determination of both legs lives in fact_artifacts."""
    return bool(artifact.get("verified_deliverable_use")
                or artifact.get("answers_question"))


def _artifact_credit(artifact: dict) -> tuple[float, str | None]:
    """One artifact's round-credit value under the issue-433 ladder:
    ``(value, demotion reason or None)``. FIRST-MATCH:
      verified rule-out (independent sign-off)  -> (FULL, None)
      terminal-verified + cited             -> (FULL, None)
      terminal-verified, never cited        -> (TRACE, uncited_verified)
      oracle-backed refutation w/ replay    -> (TRACE,
                                                refuted_with_replay_evidence)
      anything else (action/tool success)   -> (0.0, None)
    A VERIFIED rule-out is real work — a verified negative eliminates a
    hypothesis and banks SUCCESS; the independent sign-off is the
    verification currency (the maker cannot self-certify). An unverified
    artifact earns nothing even when cited — verified is the admission
    ticket, not an alternative value path."""
    if artifact.get("verified_rule_out"):
        return ROUND_CREDIT_FULL, None
    status = str(artifact.get("status") or "").strip().upper()
    if status in _CREDIT_TERMINALS:
        if _artifact_cited(artifact):
            return ROUND_CREDIT_FULL, None
        return TRACE_CANONICAL, DEMOTION_UNCITED_VERIFIED
    if (status in _REFUTATION_STATUSES
            and artifact.get("oracle_backed_refutation")
            and str(artifact.get("verify_status") or "").lower()
            == "passes"):
        return TRACE_CANONICAL, DEMOTION_REFUTED_INFORMATION
    return 0.0, None


def classify_outcome(o_status: str) -> str:
    """The outcome_class of one act outcome: censored (TIMEOUT — the end
    was never observed), infra (BLOCKED — the environment refused the
    act; no strategy signal), strategy (everything else). Pure; the
    strategy-learning faces book against this, never raw status words."""
    s = str(o_status or "").strip().upper()
    if s in CENSORED_OUTCOMES:
        return OUTCOME_CENSORED
    if s in INFRA_OUTCOMES:
        return OUTCOME_INFRA
    return OUTCOME_STRATEGY


def rule_out_pending(claim_artifacts: list[dict]) -> tuple[str, dict] | None:
    """The unverified rule-out's PENDING route: the claim's rule-out
    finding (the NEGATIVE fact) exists but carries no independent
    verification and no replay-backed refutation — the outcome is not
    evidence, so no mass moves either way. A verified rule-out settles
    SUCCESS on its producer; replay-backed refutations keep the
    information option; any credited artifact means real work settles on
    the ladder. None = the ladder settles the claim."""
    rule_outs = [a for a in (claim_artifacts or [])
                 if str(a.get("status") or "").strip().upper()
                 in RULE_OUT_FACT_STATUSES]
    if not rule_outs:
        return None
    if any(a.get("verified_rule_out") for a in rule_outs):
        return None
    if any(_artifact_credit(a)[0] >= ROUND_CREDIT_FULL
           for a in (claim_artifacts or [])):
        return None
    unverified = [str(a.get("id") or "") for a in rule_outs
                  if not (a.get("oracle_backed_refutation")
                          and str(a.get("verify_status") or "")
                          .strip().lower() == "passes")]
    if not unverified:
        return None
    return (ROUTE_PENDING,
            {"reason": "unverified-rule-out",
             "facts": [fid for fid in unverified if fid]})


def settlement_route(status, outcome,
                     claim_artifacts: list[dict]) -> tuple[str, dict] | None:
    """One claim's settlement route — the censoring/pending face the
    close path books BEFORE the ladder: ``(marker key, marker block)``
    when the outcome carries no Beta/mass signal, None = the ladder
    settles it. Decisive-success outcomes never route; a censored
    claim-status outcome routes on the status word; a rule-out outcome
    first consults the recorded infrastructure failure (the outcome
    word), then the unverified-rule-out pending face. Pure."""
    st = str(status or "").strip().upper()
    if st in SUCCESS_CLAIM_STATUSES:
        return None
    if st in CENSORED_CLAIM_STATUSES:
        return (ROUTE_CENSORED,
                {"class": OUTCOME_CENSORED, "reason": st})
    word = str(outcome or "").strip()
    cls = outcome_censor_class(word) if word else None
    if cls is not None:
        return (ROUTE_CENSORED, {"class": cls, "reason": word})
    if st in RULE_OUT_CLAIM_STATUSES:
        return rule_out_pending(claim_artifacts)
    return None


def budget_overrun(branch_budget, usage) -> float:
    """The branch_budget hard constraint's settlement face: attributed
    waste from exceeding a declared budget. Wall overrun normalizes at
    the transition ledger's hour scale (one wasted wall-hour = one waste
    unit, same unit as the ladder); each retry over the declared budget
    books one waste unit. Both dimensions must be measured — a budget
    without a usage (or the reverse) books nothing (the honest gap).
    Non-mapping inputs book nothing. Never raises."""
    if not isinstance(branch_budget, dict) or not isinstance(usage, dict):
        return 0.0
    waste = 0.0
    cap = branch_budget.get("wall_s")
    used = usage.get("wall_s")
    if isinstance(cap, (int, float)) and not isinstance(cap, bool) \
            and isinstance(used, (int, float)) and not isinstance(used, bool):
        if used > cap:
            waste += (float(used) - float(cap)) / BUDGET_WALL_DIV
    retries_cap = branch_budget.get("retries")
    retries_used = usage.get("retries")
    if isinstance(retries_cap, (int, float)) \
            and not isinstance(retries_cap, bool) \
            and isinstance(retries_used, (int, float)) \
            and not isinstance(retries_used, bool):
        if retries_used > retries_cap:
            waste += (float(retries_used) - float(retries_cap)) \
                * BUDGET_RETRY_WASTE_UNIT
    return waste


def _credit_row(d: dict, credited_by: dict, demoted_by: dict,
                waste_by: dict, overrun_by: dict) -> dict | None:
    """One dispatch's round-credit row: the cited cap (deterministic
    id-sort selection — the first CITED_CAP_DEFAULT cited artifacts
    keep FULL, the excess joins the demotion face under the named
    reason), ONE trace total per demotion CLASS present, waste
    subtracted, and the additive-when-present fairness seams
    (r_sorted from a carried cost; budget_overrun when the dispatch
    overran its branch_budget). None when the dispatch id is empty."""
    did = str(d.get("dispatch_id") or "")
    if not did:
        return None
    full_sorted = sorted(credited_by[did])
    credited = full_sorted[:CITED_CAP_DEFAULT]
    over_cap = full_sorted[CITED_CAP_DEFAULT:]
    demoted = demoted_by[did] + [
        {"id": aid, "reason": DEMOTION_CITED_OVER_CAP}
        for aid in over_cap]
    trace_total = TRACE_CANONICAL * len({e["reason"] for e in demoted})
    r = float(len(credited)) + trace_total - waste_by[did]
    row = {"dispatch_id": did,
           "round": d.get("round"),  # ordering info ONLY
           "credited": credited,
           "demoted": demoted,
           "waste": waste_by[did],
           "r": r}
    cost = d.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        row["r_sorted"] = round(r - SORT_COST_LAMBDA * float(cost), 6)
    if did in overrun_by:
        row["budget_overrun"] = round(overrun_by[did], 6)
    return row


def round_credit(dispatches: list[dict], artifacts: list[dict],
                 waste: list[dict] | None = None) -> dict:
    """Pure round-credit core: per-dispatch
    ``r_i = full-credit artifacts created in i + one trace total per
    demotion class present - attributed_waste(i)`` under the issue-433
    value ladder with the issue-438 per-dispatch cited cap (see the
    ladder block at ROUND_CREDIT_FULL).

    Provenance-exact attribution on the artifact ``creator`` field (the
    dispatch id); the round index carries ordering information only and
    never weights the sum. Artifacts with no creator (or a creator
    outside the dispatch set) are ``untraced``: listed, counted toward
    no dispatch. Demoted artifacts are listed per artifact with their
    reason (``demoted``) so the gradient is auditable — the worker sees
    WHY the credit is low. The cap (issue 438) bounds the cited FULL
    face per row at CITED_CAP_DEFAULT (deterministic id-sort selection);
    the excess demotes under ``cited_over_cap`` and stays rescue-eligible
    through the late-cite amendment path.

    Settlement-fairness seams (additive-when-present, byte-identical
    when absent): a dispatch dict may carry ``cost`` (caller-normalized
    units) — the row then gains ``r_sorted = r - SORT_COST_LAMBDA *
    cost``, the ordering/observation face (the banked ``r`` never
    moves); a dispatch dict may carry ``branch_budget`` + ``usage`` —
    an overrun books attributed waste (``budget_overrun`` on the row,
    folded into ``waste`` and subtracted from ``r``)."""
    dispatch_ids = [str(d.get("dispatch_id") or "")
                    for d in (dispatches or []) if d.get("dispatch_id")]
    known = set(dispatch_ids)
    credited_by: dict[str, list[str]] = {d: [] for d in dispatch_ids}
    demoted_by: dict[str, list[dict]] = {d: [] for d in dispatch_ids}
    untraced: list[str] = []
    for a in (artifacts or []):
        aid = str(a.get("id") or "")
        creator = a.get("creator")
        creator = str(creator).strip() if creator else ""
        if not creator or creator not in known:
            if aid:
                untraced.append(aid)
            continue
        value, reason = _artifact_credit(a)
        if value >= ROUND_CREDIT_FULL:
            credited_by[creator].append(aid)
        elif reason:
            demoted_by[creator].append({"id": aid, "reason": reason})
    waste_by: dict[str, float] = {d: 0.0 for d in dispatch_ids}
    unattributed_waste = 0.0
    for w in (waste or []):
        wid = str(w.get("dispatch_id") or "")
        if wid in waste_by:
            waste_by[wid] += 1.0
        else:
            unattributed_waste += 1.0
    # the branch_budget hard constraint: an overrun is ATTRIBUTED waste
    # (the dispatch id is known by construction) — new dict, credited/
    # demoted_by stay untouched (the immutability posture).
    overrun_by: dict[str, float] = {}
    for d in (dispatches or []):
        did = str(d.get("dispatch_id") or "")
        if not did or did not in waste_by:
            continue
        over = budget_overrun(d.get("branch_budget"), d.get("usage"))
        if over > 0:
            waste_by[did] += over
            overrun_by[did] = over
    rows = [row for d in (dispatches or [])
            if (row := _credit_row(d, credited_by, demoted_by,
                                   waste_by, overrun_by)) is not None]
    return {"rows": rows, "untraced": untraced,
            "unattributed_waste": unattributed_waste}


def _settlement_routes(dispatches: list[dict],
                       artifacts: list[dict]) -> dict[str, tuple[str, dict]]:
    """dispatch id -> the censoring/pending route (the claim-status +
    outcome face), keyed off the dispatch words and the claim's own
    artifacts. Bare dispatch dicts (no status word) route nothing."""
    arts_by_claim: dict[str, list[dict]] = {}
    for a in artifacts:
        cid = str(a.get("claim_id") or "")
        if cid:
            arts_by_claim.setdefault(cid, []).append(a)
    routes: dict[str, tuple[str, dict]] = {}
    for d in (dispatches or []):
        did = str(d.get("dispatch_id") or "")
        route = settlement_route(d.get("status"), d.get("outcome"),
                                 arts_by_claim.get(did, []))
        if route is not None:
            routes[did] = route
    return routes


def _add_deliverable_audit(settlement, artifacts, dispatch_id):
    # Textual references are audit-only; they do not establish use.
    refs = sorted((str(a["id"]),
                   "verified" if a.get("verified_deliverable_use") else "unknown",
                   a.get("deliverable_reference_evidence") or [])
                  for a in artifacts
                  if str(a.get("creator") or "").strip() == str(dispatch_id)
                  and a.get("id") and a.get("cited_by_deliverable"))
    if refs:
        settlement["deliverable_references"] = [
            {"id": aid, "use": use, **({"sources": sources} if sources else {})}
            for aid, use, sources in refs]
    used = [{"id": str(a["id"]), **a["deliverable_use_evidence"]}
            for a in artifacts if a.get("deliverable_use_evidence")
            and str(a.get("creator") or "").strip() == str(dispatch_id)]
    if used:
        settlement["deliverable_use_evidence"] = sorted(used, key=lambda x: x["id"])


def settle_round_credit(ws, dispatches: list[dict], artifacts: list[dict],
                        waste: list[dict] | None = None,
                        now=None) -> dict:
    """Emit one round_credit ledger row per dispatch (record + settle).
    Idempotent at any wall-clock distance: a re-run reuses the existing
    row's identity ts for its signal, so the signal set is byte-identical
    and record/settle dedupe (no ledger churn). ROUND_CREDIT is
    polarity-none: it feeds no Beta prior and the scalar feed reads
    episode scalars only. Every emitted settlement carries
    ``reward_rail: provenance`` and ``credit_units`` (the settled sum) so
    a [0,1]-only consumer can exclude it by declaration instead of
    mistaking 2.01 for a reward. Returns {"settled", "untraced",
    "unattributed_waste", "banked", "amended"} — ``banked`` lists the
    dispatch ids whose FIRST settlement rode this pass (the learning
    clock's tick); replays and the late-cite amendment path report
    none. ``amended`` lists the dispatch ids whose bank was
    corrected to a moved ledger value or whose missed first bank was
    repaired — the learning signal tracking the ledger."""
    ws = Path(ws)
    # issue-678 T3: the creator backfill rides the SAME pass — a
    # creator-less artifact whose claim_id names a dispatch in THIS
    # settlement attributes to that claim (new dicts; the pure core
    # below sees the backfilled rows, never the originals)
    dispatch_ids = [str(d.get("dispatch_id") or "")
                    for d in (dispatches or [])]
    artifacts = backfill_artifact_creators(artifacts, dispatch_ids)
    # the creating dispatch per fact — the harness stamp, authoritative
    # at the bank seam; a fact without it keeps the legacy claim-latest
    # fallback and names the degradation on its credit row
    producer_of = _producer_map(artifacts)
    # the censoring/pending routes (the claim-status + outcome face):
    # routed rows settle a marked receipt and never touch a Beta/mass
    # face. Bare dispatch dicts (no status word) route nothing.
    routes = _settlement_routes(dispatches, artifacts)
    doc = round_credit(dispatches, artifacts, waste)
    settled_n = 0
    banked: list[str] = []
    amended: list[str] = []
    ts = now or _now()
    from rlvr import rubric as _rubric  # noqa: PLC0415 — the version rail
    rubric_version = _rubric.current_version(ws)
    for row in doc["rows"]:
        rid = f"{KIND_ROUND_CREDIT}/{row['dispatch_id']}"
        route = routes.get(str(row["dispatch_id"]))
        existing = rl.fold(ws, rid)
        if existing is not None:
            # re-run: freeze the signal ts at the row's identity ts so the
            # signal set (and its digest) never churns — dedupe holds at
            # any wall-clock distance
            ts_row = str(existing.get("ts") or ts)
        else:
            ts_row = ts
        signals = [{"type": "round_credit_signal",
                    "source": "scalar_settlement",
                    "value": {"credited": len(row["credited"]),
                              "demoted": len(row["demoted"]),
                              "waste": row["waste"]},
                    "ts": ts_row}]
        # the credit-key factory join: the dispatch row's arm_key rides
        # the LEDGER row (an arm_key + method_choices signal, plus the
        # explicit witness pair in the settlement doc) — the triples
        # extractor's action columns read this face, and the lint
        # refuses a settlement that silently dropped a key its dispatch
        # carried. A missed join is the explicit none-witness (the
        # honest gap, never a fabricated key); legacy rows (no witness)
        # stay byte-identical.
        from rlvr import credit_keys as _ck  # noqa: PLC0415 — lazy sibling
        row_key = _ck.dispatch_row_key(ws, str(row["dispatch_id"]))
        signals.extend(_ck.key_signals(row_key, ts_row))
        rec = rl.record(ws, kind=KIND_ROUND_CREDIT,
                        anchor=str(row["dispatch_id"]), signals=signals,
                        ts=ts_row,  # identity ts == signal ts on first write
                        sign=_seal.sign_row)  # seal before the ledger write
        if not rec.get("appended") and rec.get("reason") not in (
                "duplicate: unchanged",):
            warn("settle_round_credit", f"{rid}: {rec.get('reason')}")
        # issue 433 late-cite provenance: the ids THIS settlement raises
        # out of a prior trace demotion into full credit (a late citation
        # is foresight rewarded through the amendment path, never
        # punished; a first settlement has no prior demotions)
        prior_st = (existing.get("settlement") or {}) if existing else {}
        prior_demoted = {str(e.get("id"))
                         for e in (prior_st.get("demoted") or [])
                         if isinstance(e, dict)}
        settlement = {"reward": row["r"], "band": BAND_ROUND_CREDIT,
                      "rule_id": RULE_ROUND_CREDIT,
                      # the reward-regime version in force at settlement
                      "rubric_version": rubric_version,
                      # the unit marker — this value is a
                      # provenance sum (credit units), NOT a [0,1]
                      # reward; a bounded-rail consumer filters on the
                      # kind's rail and reports the exclusion.
                      "reward_rail": rl.REWARD_RAIL_PROVENANCE,
                      "credit_units": row["r"],
                      **_ck.settlement_witness(row_key),
                      "evidence_refs": [
                          f"creator:{row['dispatch_id']}"] + [
                          f"credited:{aid}" for aid in row["credited"]] + [
                          f"demoted:{e['id']}:{e['reason']}"
                          for e in row["demoted"]],
                      "credited": row["credited"],
                      "demoted": row["demoted"],
                      "waste": row["waste"],
                      "round": row["round"],
                      "untraced": doc["untraced"],
                      "settled_ts": ts}
        _add_deliverable_audit(settlement, artifacts, row["dispatch_id"])
        # additive-when-present fairness seams: the sorted observation
        # face (never the banked reward) and the budget-overrun audit
        # trail ride the settlement only when the dispatch carried the
        # inputs — legacy rows stay byte-identical.
        _settlement_seams(settlement, row, producer_of)
        if route is not None:
            settlement[route[0]] = route[1]
        prior_late = [str(x) for x in (prior_st.get("late_cited") or [])]
        late_cited = prior_late + [
            aid for aid in row["credited"]
            if aid in prior_demoted and aid not in prior_late]
        if late_cited:
            settlement["late_cited"] = late_cited
        res = rl.settle(ws, rid, settlement, sign=_seal.sign_row)
        if res.get("appended"):
            settled_n += 1
            # issue 462 W5 — the settlement feed: the FIRST SUCCESSFUL
            # settlement of a dispatch banks its ladder value into the
            # matching Q cell (the eager learning clock). The guard tests
            # settlement PRESENCE in the fold, not mere row existence: a
            # first run that recorded the identity row but failed/died
            # before settling must bank on the retry, while replays and
            # the late-cite amendment path (both carrying a settlement in
            # the fold) refine the LEDGER only — the append-only
            # observation log has no retraction face, so re-banking would
            # double-count the round. A censored/pending route banks
            # NOTHING — the marker is the record.
            if route is None and not (
                    existing and existing.get("settlement") is not None):
                bank = _bank_q_cell_credit(ws, row, producer_of, artifacts)
                # the companion legs follow the bank: a dispatch whose
                # bank was skipped (a foreign face owns the mass) keeps
                # its rollout-return leg with the face that banked it
                if bank is not None:
                    _bank_l1_rollout_return(ws, row, bank)
                banked.append(str(row["dispatch_id"]))
        elif res.get("reason") not in ("duplicate: already settled",):
            warn("settle_round_credit", f"{rid}: {res.get('reason')}")
        # the bank tracks the LEDGER, not the first write.
        # Every already-settled dispatch reconciles (replays included,
        # so a bank that failed on pass 1 is repaired whatever the
        # ledger says); the repair/amendment NEVER reports into
        # `banked` — the case-posterior leg keys on that set.
        if route is None and existing \
                and existing.get("settlement") is not None:
            if _reconcile_q_cell_bank(ws, row, producer_of):
                amended.append(str(row["dispatch_id"]))
    return {"settled": settled_n, "untraced": doc["untraced"],
            "unattributed_waste": doc["unattributed_waste"],
            # the dispatches whose FIRST settlement rode this pass (the
            # learning clock's tick) — the case-posterior observation
            # leg keys on exactly this set, so a replay or late-cite
            # amendment additively reports none
            "banked": banked,
            # the dispatches whose bank was corrected or repaired
            # on this pass (the learning signal tracking the ledger)
            "amended": amended,
            # the routed rows: censored outcomes and pending rule-outs
            # settled without moving any Beta/mass
            "censored": [d for d, (k, _) in routes.items()
                         if k == ROUTE_CENSORED],
            "pending_no_mass": [d for d, (k, _) in routes.items()
                                if k == ROUTE_PENDING]}


def _calibration_delta(ladder_credit, step_sum: float, step_n: int,
                       *, band_ceil: float) -> tuple[float, float]:
    """#712 the claim-terminal residual — the pure
    ``calibration = ladder_credit − Σ(step_credit)`` of issue #712 A,
    extended to BOTH Beta dimensions: ``(Δsuccess, Δfailure)`` landing
    the cumulative mass on the step-less endpoint the legacy fold would
    have banked for this ladder value.

    Success target = clamp01(r) — the legacy rail clamp — band-aware
    (D-678.4a: a TRACE-band ladder settled MASSLESS before, so the
    target is (0, 0) and the step rows wash out completely);
    failure target = 1 − L (the same legacy endpoint's failure mass).
    Over-credit (Σstep > L) yields a negative Δsuccess — the clawback;
    under-credit a positive top-up. ``step_sum``/``step_n`` arrive as
    the fold's MASS view (q_cells.step_credit_totals excludes
    band-valued information-option rows, which banked no mass — the
    operand can never claw back mass that was never banked). Pure:
    same inputs, same deltas."""
    settled = clamp_credit(ladder_credit)      # the legacy [0,1] rail
    if 0.0 < settled <= band_ceil:             # the information option
        target_s, target_f = 0.0, 0.0
    else:
        target_s, target_f = settled, 1.0 - settled
    return (round(target_s - float(step_sum), 6),
            round(target_f - (int(step_n) - float(step_sum)), 6))


def _real_did(ws, did: str) -> str:
    """#800 R2: resolve the REAL dispatch id from the dispatch ledger.
    The settlement rows are claim-grained (the #433 ladder's artifact
    attribution joins the facts' creator=C-NN); the q-cell bank is
    rollout-grained (the ONE keyed ledger's identity). Soft face: no
    ledger row keeps the row's own id — the claim-grained run() pass
    already excludes off-ledger claims, and non-claim
    settlement kinds keep their identity untouched."""
    try:
        import claims_store as _cstore  # noqa: PLC0415 — lazy sibling
        led = _cstore.latest_committed_dispatch(ws, did)
        if led:
            return str(led.get("dispatch_id") or did)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # fail-open, never the bank
        warn("q_cell_bank", f"dispatch-ledger resolve failed: {exc}")
    return did


def _settlement_seams(settlement: dict, row: dict,
                      producer_of: dict | None) -> None:
    """The settlement's additive-when-present seams: the sorted
    observation face, the budget-overrun audit trail, and the named
    producer-attribution degradation (a credited fact without the
    creating-dispatch stamp keeps the row's own identity — named, never a
    silent guess). Rows without the stamp keep their identity untouched."""
    if "r_sorted" in row:
        settlement["r_sorted"] = row["r_sorted"]
    if "budget_overrun" in row:
        settlement["budget_overrun"] = row["budget_overrun"]
    note = _attribution_note(row, producer_of)
    if note:
        settlement["producer_attribution"] = note


#: the creating-dispatch id shape (the dispatch ledger's mint) — a stamp
#: that fails it is never trusted as a producer (unstamped, named below)
_DISPATCH_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def _producer_map(artifacts: list[dict]) -> dict[str, str]:
    """fact id -> the harness-stamped creating dispatch id (present only
    on facts carrying a stamp that passes the dispatch-id shape; an
    absent or inconsistent stamp keeps the named fallback — a forged or
    malformed value is never trusted as a producer)."""
    out: dict[str, str] = {}
    for a in (artifacts or []):
        did = str(a.get("created_by_dispatch") or "").strip()
        if did and _DISPATCH_ID_RE.match(did):
            out[str(a.get("id") or "")] = did
    return out


def _attribution_note(row: dict,
                      producer_of: dict | None) -> dict | None:
    """The named degradation block for a credit row whose credited facts
    predate the creating-dispatch stamp: the fallback is named, never a
    silent guess. None when every credited fact carries the stamp."""
    unstamped = [aid for aid in (row.get("credited") or [])
                 if not (producer_of or {}).get(str(aid))]
    if not unstamped:
        return None
    return {"fallback": "creator-stamp-missing", "facts": unstamped}


def _producer_groups(row: dict,
                     producer_of: dict | None) -> dict[str, dict]:
    """The row's facts grouped by their creating dispatch id (the harness
    stamp): ``{dispatch_id: {"credited": [...], "n": int}}`` where ``n``
    counts credited + demoted facts (the residue carriers). An unstamped
    fact groups under "" — the legacy claim-latest fallback, named on the
    credit row at settle."""
    groups: dict[str, dict] = {}
    for fid in (row.get("credited") or []):
        did = str((producer_of or {}).get(str(fid)) or "").strip()
        g = groups.setdefault(did, {"credited": [], "n": 0})
        g["credited"].append(str(fid))
        g["n"] += 1
    for e in (row.get("demoted") or []):
        if not isinstance(e, dict):
            continue
        fid = str(e.get("id") or "")
        did = str((producer_of or {}).get(fid) or "").strip()
        g = groups.setdefault(did, {"credited": [], "n": 0})
        g["n"] += 1
    return groups or {"": {"credited": [], "n": 0}}


#: the bank rows' ownership marker — THIS face's banks carry it so the
#: reconcile can tell its own drift from a mass banked by another
#: settlement face (the blind verdict banks at its own stop)
BANK_OWNER_ROUND_CREDIT = "round-credit"


def _round_credit_banked(ws, did: str) -> bool:
    """True when this face's own bank (the ``round-credit``-marked
    settlement rows) exists for the identity — the reconcile's ownership
    gate: a mass banked by another settlement face is not this ledger's
    drift, and the correction must never claw it. Fail-open: an
    unreadable log reads as unowned (the reconcile then skips)."""
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415
        for row in _seal.trusted_rows(_qc.JSONLQStore(ws).observations(),
                                      op="scalar.round_credit_banked"):
            if not isinstance(row, dict) \
                    or str(row.get("reason") or "") != BANK_OWNER_ROUND_CREDIT:
                continue
            if did and (str(row.get("claim") or "") == did
                        or str(row.get("dispatch_id") or "") == did):
                return True
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never the settle
        warn("q_cell_reconcile",
             f"ownership read failed: {type(exc).__name__}: {exc}")
    return False


def _reconcile_q_cell_bank(ws, row: dict,
                           producer_of: dict | None = None) -> bool:
    """The bank tracks the LEDGER, not the first write. Two faces
    behind one guard: a bank that never landed (no settlement-source
    rows) gets the full first bank via the q-cell faces DIRECTLY —
    never ``_bank_q_cell_credit``, whose strategy-store and L1 legs
    must not double-write; a banked dispatch whose ledger value moved
    gets ONE signed ``credit_amendment`` row. Fail-open telemetry: a
    reconcile failure is one rate-limited WARN, never a settlement
    break."""
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415
        fallback_did = _real_did(ws, str(row["dispatch_id"]))
        groups = _producer_groups(row, producer_of)
        total = sum(g["n"] for g in groups.values())
        residue = float(row["r"]) - float(len(row.get("credited") or []))
        ok = False
        for did, g in groups.items():
            target = did or fallback_did
            share = (g["n"] / total) if total else 1.0
            value = float(len(g["credited"])) + residue * share
            mass = _qc.banked_mass(ws, target)
            if mass is None:
                # an unreadable log is not an empty one — amending against a
                # fabricated (0, 0) read would fire a full-target overshoot
                warn("q_cell_reconcile", f"{target}: log unreadable — skipped")
                continue
            _s, _f, n_rows = mass
            if n_rows == 0:
                step_sum, step_n = _qc.step_credit_totals(ws, target)
                if step_n == 0:
                    bank = _qc.observe_settlement(
                        ws, target, value, reward=float(row["r"]),
                        confidence_band=BAND_ROUND_CREDIT,
                        reason=BANK_OWNER_ROUND_CREDIT)
                else:
                    d_s, d_f = _calibration_delta(
                        value, step_sum, step_n,
                        band_ceil=_qc.OBSERVATION_BAND_CEIL)
                    bank = _qc.observe_step_calibration(
                        ws, target, d_s, failure_delta=d_f,
                        reason=BANK_OWNER_ROUND_CREDIT)
                ok = ok or bool((bank or {}).get("appended"))
                continue
            if not _round_credit_banked(ws, target):
                # a foreign settlement face owns the mass — not this
                # ledger's drift; the correction must never claw it
                continue
            bank = _qc.amend_settlement(ws, target, value,
                                        reason="ledger-amendment")
            ok = ok or bool(bank.get("appended"))
        return ok
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never settlement
        warn("q_cell_reconcile", f"{type(exc).__name__}: {exc}")
        return False


def bank_micro_calibration(ws, identity, claim, *,
                           endpoint=None) -> dict | None:
    """The claim-terminal MICRO calibration (the signed residual): the
    cumulative signed step mass must land on the claim's terminal signed
    evidence endpoint — over-credit is clawed back, under-credit topped
    up. ``identity`` addresses the pending dispatch row the residual
    banks on; ``claim`` is the id the signed step rows are keyed by (the
    two identities differ across the settle legs — the step rows always
    carry the claim). ``endpoint`` lets the blind settle leg pass the
    settlement's OWN blinded signed credit (never a producer fact read);
    absent, the endpoint is the claim's verification-derived evidence
    score (``step_credit.settled_evidence`` — canonical verification
    records through the trust spine, never worker-writable fact
    frontmatter). No signed step row -> the ladder-only shape (nothing
    to correct). Fail-open telemetry: this is the ONE calibration face
    both settle legs call."""
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415
        from rlvr import step_credit as _sc  # noqa: PLC0415
        claim = str(claim or identity or "")
        mass = _qc.signed_step_mass(ws, claim)
        if mass is None or mass[2] == 0:
            return None
        s_eff, f_eff, _n = mass
        if endpoint is None:
            endpoint = _sc.signed_claim_credit(
                ws, claim, _sc.settled_evidence(ws, claim))
        endpoint = float(endpoint)
        d_s = round(max(endpoint, 0.0) - s_eff, 6)
        d_f = round(max(-endpoint, 0.0) - f_eff, 6)
        if d_s == 0.0 and d_f == 0.0:
            return None
        return _qc.observe_micro_calibration(
            ws, str(identity or claim), d_s, failure_delta=d_f,
            reason="micro-calibration")
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never settlement
        warn("q_cell_micro_calibration", f"{type(exc).__name__}: {exc}")
        return None


def _bank_q_cell_credit(ws, row: dict,
                        producer_of: dict | None = None,
                        artifacts=None) -> dict | None:
    """Bank one settled round credit into the matching Q cell
    (rlvr.q_cells.observe_settlement — the match-and-bank face).
    Production credit keys on the dispatch that CREATED the credited
    facts (the harness stamp); a fact without the stamp keeps the legacy
    claim-latest fallback and names the degradation on the credit row.
    The bank result carries the matched row's ``arm_key``/``fingerprint``
    so the SAME settled credit keys the cross-task posterior store row
    (rlvr.strategy_store.append_store_row) without a second scan — the
    store's write face exists for exactly this call and had no live
    caller. Telemetry posture: fail-open, a banked-credit failure is one
    rate-limited WARN and never breaks settlement (the determinism wall
    covers the ledger receipt; the Q bank is the learning feed). Returns
    the first bank dict (None on failure) so the caller can thread the
    matched dispatch signature into the L1 rollout-return bank without a
    second match scan.

    When step credit already banked for a producing dispatch
    (``step_credit_totals`` — n > 0) that producer's terminal bank is
    the RESIDUAL, not the raw share — one signed
    ``observe_step_calibration`` row so cumulative success lands on the
    ladder value (over-credit clawed back, under-credit topped up) and
    cumulative failure on 1 − L. n == 0 is the NORMAL claim-shape under
    the real-id key: a producer with no banked step credit settles whole
    through ``observe_settlement`` — the ladder value IS the terminal
    mass, there is nothing to residualize."""
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415
        fallback_did = _real_did(ws, str(row["dispatch_id"]))
        groups = _producer_groups(row, producer_of)
        total = sum(g["n"] for g in groups.values())
        # the row's trace/waste residue rides the producers' fact shares;
        # a row with no fact carriers rides its full residue on the
        # fallback group
        residue = float(row["r"]) - float(len(row.get("credited") or []))
        bank = None
        for did, g in groups.items():
            target = did or fallback_did
            mass = _qc.banked_mass(ws, target)
            if mass is None or (mass[0] + mass[1]) > 0:
                # one bank per dispatch: mass already carried by the
                # identity is owned by another settlement face (the
                # blind verdict banks at its own stop) — banking here
                # would double-count it. A MASSLESS row (the
                # information option) owns no mass and never pre-empts:
                # the honest terminal outcome still banks through here.
                continue
            share = (g["n"] / total) if total else 1.0
            value = float(len(g["credited"])) + residue * share
            step_sum, step_n = _qc.step_credit_totals(ws, target)
            if step_n == 0:
                one = _qc.observe_settlement(
                    ws, target, value, reward=float(row["r"]),
                    confidence_band=BAND_ROUND_CREDIT,
                    reason=BANK_OWNER_ROUND_CREDIT)
            else:
                delta_success, delta_failure = _calibration_delta(
                    value, step_sum, step_n,
                    band_ceil=_qc.OBSERVATION_BAND_CEIL)
                one = _qc.observe_step_calibration(
                    ws, target, delta_success, failure_delta=delta_failure,
                    reason=BANK_OWNER_ROUND_CREDIT)
            if bank is None:
                bank = one
            # the micro calibration rides the same first bank
            bank_micro_calibration(ws, target,
                                   str(row.get("dispatch_id") or ""))
            # the store row carries the SAME real dispatch id the Q
            # bank matched (the rollout key) and ONLY its own share —
            # a multi-producer round never double-counts the claim's
            # value across the cross-task store
            _bank_strategy_store_row(
                ws, {**row, "dispatch_id": target, "r": value,
                     "credited": list(g["credited"])}, one)
        return bank
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never settlement
        warn("q_cell_bank", f"{type(exc).__name__}: {exc}")
        return None


def _bank_l1_rollout_return(ws, row: dict, bank: dict | None) -> None:
    """#718: at the claim-terminal first settlement, compute and store
    the rollout return (the retired L1 recording face — the discounted SUM of the
    claim's transition rewards plus the terminal ladder credit, #716
    semantics). The dispatch-time state signature rides the L2 bank
    result (the matched dispatch row's recorded state — the state the
    action was chosen in); no signature is the honest gap (no row, ONE
    warn inside the callee). Fail-open: the L1 leg is telemetry — a
    broken value store never breaks settlement, and the row's ladder
    credit is unchanged by anything this face does.

    CUT (#1105, owner ruling 2026-11-28): the rollout-return recording
    is part of the trajectory-credit layer and is FROZEN — the
    the retired rollout-return recording call is removed (no rollout
    return is banked from settlement ever again). The face stays a
    no-op so the first-settlement tick shape (and the repair
    no-refire pin, tests/test_credit_amendment_731) is unchanged."""
    return


def _bank_strategy_store_row(ws, row: dict, bank: dict) -> None:
    """Append the settled dispatch's cross-task store row, keyed by the
    dispatch's own arm key/fingerprint the Q bank returned. The honest
    gap (unmatched dispatch, no banked credit) writes nothing — the same
    no-row-never-a-fabricated-bucket posture as the Q bank. The credit
    is the settled ladder value; ``facts_citing`` is the settlement's
    own full-credit fact count; the status names the settlement band the
    row describes. Fail-open telemetry: a store failure is one
    rate-limited WARN, never a settlement break."""
    try:
        if not (bank.get("matched") and bank.get("appended")):
            return
        from rlvr import strategy_store as _store  # noqa: PLC0415
        _store.append_store_row(
            ws,
            method_family=str(bank.get("method_family") or ""),
            status=BAND_ROUND_CREDIT,
            credit=row["r"],
            dispatch_id=str(row["dispatch_id"]),
            arm_key=bank.get("arm_key"),
            fingerprint=bank.get("fingerprint"),
            facts_citing=len(row.get("credited") or []))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RecursionError,
            yaml.YAMLError) as exc:  # telemetry, never settlement
        warn("q_cell_bank.store", f"{type(exc).__name__}: {exc}")


# --- scalar prior feed (exponential family, consumed by compute_priors) --

def scalar_observations(ws, kind: str = "task",
                        window: tuple | None = None) -> list[float]:
    """Settled episode tier scalars via THE one ledger interface. A
    measured scalar is any GOLD/SILVER/BRONZE/RED tier reward; NEUTRAL is
    UNMEASURED (pending) and is not an observation. Direct sums only —
    the per-round weighting symbol is ruled out here too."""
    out: list[float] = []
    for row in rl.settled(ws, kind=kind, window=window):
        st = row.get("settlement") or {}
        if st.get("tier") in MEASURED_TIERS:
            out.append(float(st.get("tier_reward", 0.0)))
    return out


from _common import seq_sum as _seq_sum  # noqa: E402 — the canonical leaf (the per-module redeclaration is retired)


def _ng_from_stats(n: int, xbar: float, m2: float,
                   mu0: float, kappa0: float, a0: float, b0: float) -> dict:
    """Normal-Gamma conjugate update from sufficient statistics
    (n, mean, sum of squared deviations around the mean). Exact and
    deterministic; the one place the update math lives."""
    if n == 0:
        return {"n": 0, "mu": float(mu0), "kappa": float(kappa0),
                "alpha": float(a0), "beta": float(b0), "var": 0.0}
    kappa = float(kappa0) + n
    mu = (float(kappa0) * float(mu0) + n * xbar) / kappa
    alpha = float(a0) + n / 2.0
    beta = (float(b0) + 0.5 * m2
            + (float(kappa0) * n * (xbar - float(mu0)) ** 2)
            / (2.0 * (float(kappa0) + n)))
    return {"n": n, "mu": mu, "kappa": kappa, "alpha": alpha,
            "beta": beta, "var": m2 / n}


def normal_gamma_update(observations: list[float],
                        mu0: float = NG_MU0, kappa0: float = NG_KAPPA0,
                        a0: float = NG_A0, b0: float = NG_B0) -> dict:
    """Normal-Gamma conjugate update over scalar observations (the
    exponential-family posterior for a continuous reward; NOT
    Beta-Bernoulli — that family counts binary outcomes). Documented weak
    prior (mu=0.5, one pseudo-observation). Pure and deterministic.

    numpy adoption (issue 420, the pattern-setter): the mean and the
    sum of squared deviations run through ``_seq_sum`` — input-order,
    bit-identical to the former hand-rolled loop, pinned by
    tests/test_rlvr_bitexact.py. The per-element ``** 2`` stays Python
    float pow on purpose: the pins ride on libm pow rounding, and
    np.square / x*x is an IEEE multiply that differs from pow by 1 ulp
    on some inputs (no behavior change is the adoption contract)."""
    n = len(observations)
    if n == 0:
        return _ng_from_stats(0, 0.0, 0.0, mu0, kappa0, a0, b0)
    arr = np.asarray(observations, dtype=np.float64)
    xbar = _seq_sum(arr) / n
    m2 = _seq_sum([d ** 2 for d in (arr - xbar).tolist()])
    return _ng_from_stats(n, xbar, m2, mu0, kappa0, a0, b0)


def merge_normal_gamma_posts(posts: list[dict],
                             mu0: float = NG_MU0,
                             kappa0: float = NG_KAPPA0,
                             a0: float = NG_A0,
                             b0: float = NG_B0) -> dict:
    """Pool per-workspace Normal-Gamma posteriors into ONE exact posterior
    over all their observations — the weak prior (kappa0, mu0) enters
    exactly ONCE, not once per workspace. Recovers each workspace's
    sufficient statistics from the doc this module emits (n, mu, kappa,
    var) — the exact inverse of _ng_from_stats:
    n*xbar = kappa*mu - kappa0*mu0; m2 = var*n — shifts them to the
    pooled mean, and runs one sufficient-stats update. Pure."""
    stats: list[tuple[int, float, float]] = []
    for p in (posts or []):
        n_i = int(p.get("n") or 0)
        if n_i <= 0:
            continue
        xbar_i = (float(p.get("kappa") or 0.0)
                  * float(p.get("mu") or 0.0)
                  - float(kappa0) * float(mu0)) / n_i
        m2_i = float(p.get("var") or 0.0) * n_i
        stats.append((n_i, xbar_i, m2_i))
    if not stats:
        return _ng_from_stats(0, 0.0, 0.0, mu0, kappa0, a0, b0)
    # numpy adoption (issue 420): the pooled float reductions run through
    # _seq_sum (input order, bit-identical to the former builtin sum);
    # n_all stays an exact integer count; the pooled terms keep scalar
    # `** 2` (libm pow) semantics per the pin wall.
    n_all = int(sum(n for n, _, _ in stats))
    xbar_all = _seq_sum([n * x for n, x, _ in stats]) / n_all
    m2_all = _seq_sum([m2 + n * (x - xbar_all) ** 2
                       for n, x, m2 in stats])
    return _ng_from_stats(n_all, xbar_all, m2_all, mu0, kappa0, a0, b0)


# --- fact provenance read face (the creator field) --------------------------

def question_claims(ws) -> set[str]:
    """<ws>/claim-register.yaml -> ids of the question-bearing claims
    (answers_question non-null) — the claim-provenance half of the
    issue-433 citation relation (the same surface the verdict scorer
    walks: pq -> claim -> linked fact; a fact on such a claim is used
    toward the deliverable/stage). Tolerant: a missing, unparseable, or
    undecodable (invalid UTF-8) register degrades to an empty set — a
    decode error is a data problem, never a face-killer; no claim face
    means no claim-provenance citations; the deliverable face is
    unaffected."""
    import yaml
    try:
        data = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(
                encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return set()
    out: set[str] = set()
    if isinstance(data, dict):
        for c in data.get("claims") or []:
            if isinstance(c, dict) and c.get("id") \
                    and c.get("answers_question"):
                out.add(str(c["id"]))
    return out


def cited_ids_from_deliverables(ws) -> set[str]:
    """<ws> deliverable trees -> every ``F<NNN>`` fact id named by a
    deliverable document — THE producer the issue-433 deliverable
    citation face never had (issue 678 T2: no production caller ever
    passed ``cited_ids``, so ``cited_by_deliverable`` was permanently
    False). Scans notes/, analyses/, runs/deliverables/ recursively for
    text/yaml files. Tolerant: an unreadable file contributes no
    citations and never raises; an absent tree is an empty set (the
    honest absence, same posture as question_claims)."""
    ws = Path(ws)
    out: set[str] = set()
    for rel in CITED_DELIVERABLE_RELS:
        root = ws / rel
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() \
                    or path.suffix.lower() not in CITED_DELIVERABLE_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            out |= set(FACT_ID_CITE_RE.findall(text))
    return out


def backfill_artifact_creators(artifacts: list[dict],
                               dispatch_ids) -> list[dict]:
    """Issue-678 T3 — the creator backfill (settlement path only).

    A creator-less artifact whose ``claim_id`` names a dispatch in THIS
    settlement attributes to that claim (the claim id IS the dispatch
    identity the settlement face keys on — the CLI assembles dispatch
    rows from terminal claims, so the two ids coincide by construction).
    Launch stashes were considered as the attribution source and
    REJECTED: ``append_transition`` consumes the stash on settle, so the
    namespace is empty exactly when the old (pre-#648) facts need
    backfilling; the claim id is the same identity, durable in the
    register. A creator-less artifact with no path stays untraced and is
    explicitly marked ``creditable: false`` — the named non-creditable
    face the issue asks for, auditable instead of silent. New dicts
    throughout (immutability): rows WITH a creator pass through
    unchanged."""
    known = {str(d).strip() for d in (dispatch_ids or [])}
    out: list[dict] = []
    for a in (artifacts or []):
        creator = str(a.get("creator") or "").strip()
        if creator:
            out.append(a)
            continue
        claim_id = str(a.get("claim_id") or "").strip()
        if claim_id and claim_id in known:
            out.append({**a, "creator": claim_id, "creditable": True})
        else:
            out.append({**a, "creditable": False})
    return out


def _deliverable_cited(fid: str, cited: set[str]) -> bool:
    """The deliverable citation match: exact id membership first (the
    explicit ``cited_ids`` face — a caller may pass slugged ids), then
    the BARE-token leg the producer needs: fact ids carry slugs
    (``F008-decrypt-key`` — the ``<FNNN>-<slug>`` grammar) while a
    deliverable document names the bare token ``F008`` (the ``\\b``
    boundary treats the hyphen separator as non-word, so the scan
    extracts exactly the bare id). Match on the artifact id's own
    ``F<NNN>`` token — a bare id (legacy grammar) matches itself."""
    if not fid or not cited:
        return False
    if fid in cited:
        return True
    token = FACT_ID_CITE_RE.search(fid)
    return bool(token) and token.group(0) in cited


#: the independent sign-off shape rule — mirrors blind_gate's required
#: fields, kept import-free by the scalar engine's U3 import wall
#: (pinned equal to its source by test)
SIGN_OFF_REQUIRED = ("verifier_id", "refute_attempt", "sign_off_at",
                     "verdict")
#: verdict words that count as a PASSED independent check — mirrors
#: verifier_integrity.PASS_VERDICTS (pinned equal to its source by test)
SIGN_OFF_PASS_VERDICTS = frozenset(
    {"verified", "confirmed", "pass", "passed", "passes"})


def _claim_workers(ws) -> dict[str, str]:
    """claim id -> the claim's assigned worker identity (the register's
    ``worker_id`` / ``last_dispatched_worker`` — the maker-checker's
    key). Tolerant read: a missing or malformed register maps nothing."""
    import yaml
    try:
        doc = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return {}
    out: dict[str, str] = {}
    for c in (doc or {}).get("claims") or []:
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or "").strip()
        for key in ("worker_id", "last_dispatched_worker"):
            val = str(c.get(key) or "").strip()
            if cid and val and val.lower() not in ("null", "none", "~"):
                out[cid] = val
                break
    return out


def _dispatch_agents(ws) -> dict[str, set[str]]:
    """dispatch id -> the recorded worker identities (the dispatch row's
    ``agent``) — the maker behind a creating-dispatch stamp. Tolerant
    read; a read failure is one warn (the claim-worker and fact-echo
    comparisons still run)."""
    out: dict[str, set[str]] = {}
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415 — intra-package
        for row in _seal.trusted_rows(_qc.JSONLQStore(ws).observations(),
                                      op="scalar.dispatch_agents"):
            if not isinstance(row, dict) or str(
                    row.get("source") or "") != "dispatch":
                continue
            did = str(row.get("dispatch_id") or "").strip()
            agent = str(row.get("agent") or "").strip()
            if did and agent:
                out.setdefault(did, set()).add(agent)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # telemetry, never the settle
        warn("scalar.dispatch_agents", f"{type(exc).__name__}: {exc}")
    return out


def _maker_ids(meta: dict, claim_worker: str | None,
               dispatch_agents: dict[str, set[str]]) -> set[str]:
    """The fact's maker identities (maker-checker: the maker cannot
    self-certify): the fact's own identity echoes (creator / trace_id /
    the creating-dispatch stamp), the claim's assigned worker identity,
    and the worker behind the creating dispatch."""
    out = {str(meta.get(k) or "").strip()
           for k in ("creator", "trace_id", "created_by_dispatch")}
    if claim_worker:
        out.add(str(claim_worker).strip())
    did = str(meta.get("created_by_dispatch") or "").strip()
    out |= set(dispatch_agents.get(did, ()))
    return {m.casefold() for m in out if m}


def _independent_rule_out(meta: dict, claim_worker: str | None = None,
                          dispatch_agents: dict[str, set[str]] | None = None
                          ) -> bool:
    """True when the fact is a rule-out finding (the NEGATIVE
    proven-negative class) carrying INDEPENDENT verification evidence: a
    ``verifier_sign_off`` block with every required field non-empty, a
    PASSED independent verdict, and a ``verifier_id`` that is NOT the
    maker (maker-checker: a self-stamped sign-off is not verification).
    The producer's own reproduce gate is never independent either."""
    if str(meta.get("status") or "").strip().upper() \
            not in RULE_OUT_FACT_STATUSES:
        return False
    sign_off = meta.get("verifier_sign_off")
    if not isinstance(sign_off, dict):
        return False
    if not all(str(sign_off.get(f) or "").strip()
               for f in SIGN_OFF_REQUIRED):
        return False
    verdict = str(sign_off.get("verdict") or "").strip().casefold()
    if verdict not in SIGN_OFF_PASS_VERDICTS:
        return False
    vid = str(sign_off.get("verifier_id") or "").strip().casefold()
    return bool(vid) and vid not in _maker_ids(
        meta, claim_worker, dispatch_agents or {})


def _deliverable_reference_sources(ws):
    """Audit reference paths and byte digests; never infer contribution."""
    root = Path(ws).resolve()
    found = {}
    for rel in CITED_DELIVERABLE_RELS:
        base = root / rel
        try:
            if not base.is_dir() or not base.resolve().is_relative_to(root):
                continue
            for path in sorted(base.rglob("*")):
                if (path.is_symlink() or not path.is_file()
                        or path.suffix.lower() not in CITED_DELIVERABLE_SUFFIXES
                        or not path.resolve().is_relative_to(root)):
                    continue
                try:
                    data = path.read_bytes()
                    ids = set(FACT_ID_CITE_RE.findall(data.decode("utf-8", errors="replace")))
                    ref = {"path": path.relative_to(root).as_posix(),
                           "sha256": hashlib.sha256(data).hexdigest()}
                    for fid in ids:
                        found.setdefault(fid, []).append(ref)
                except OSError:
                    continue
        except (OSError, RuntimeError):
            continue
    return found


def _verified_deliverable_use(ws, fact_bytes, fid, meta, claim_worker, agents):
    """Validate a checker's explicit, byte-bound finding of downstream use.

    Armed settlement requires a host-issued checker receipt.
    """
    root = Path(ws).resolve()
    makers = _maker_ids(meta, claim_worker, agents)
    if not makers:
        return False
    try:
        fact_body = fact_bytes.decode("utf-8").split("---", 2)[2]
    except (OSError, UnicodeError, IndexError):
        return False
    records = root / "runs" / "deliverable-use"
    try:
        if not records.resolve().is_relative_to(root):
            return False
        paths = sorted(records.glob("*.json"))
    except (OSError, RuntimeError):
        return None
    for path in paths:
        try:
            matched = _check_deliverable_use_record(path, records, root, fact_bytes,
                                                    fact_body, fid, makers)
            if matched:
                return matched
        except (OSError, ValueError, UnicodeError, TypeError, RuntimeError):
            continue
    return None


def _check_deliverable_use_record(path, records, root, fact_bytes, fact_body, fid, makers):
    if not path.resolve().is_relative_to(records.resolve()):
        return None
    record_bytes = path.read_bytes()
    record = json.loads(record_bytes)
    if not isinstance(record, dict) or record.get("schema") != "deliverable-use/1":
        return None
    if _seal.armed():
        from rlvr.deliverable_checker import is_host_bound

        if not is_host_bound(root, record):
            return None
    if record.get("fact_id") != fid or record.get("verdict") != "used":
        return None
    verifier, reason = record.get("verifier_id"), record.get("reason")
    excerpt, rel = record.get("excerpt"), record.get("deliverable")
    if not all(isinstance(x, str) and x.strip()
               for x in (verifier, reason, excerpt, rel)):
        return None
    if verifier.strip().casefold() in makers or len(excerpt.strip()) < 32:
        return None
    target = (root / rel).resolve()
    if not target.is_relative_to(root) or not any(
            target.is_relative_to((root / base).resolve())
            for base in CITED_DELIVERABLE_RELS):
        return None
    data = target.read_bytes()
    if (hashlib.sha256(fact_bytes).hexdigest() != record.get("fact_sha256")
            or hashlib.sha256(data).hexdigest() != record.get("deliverable_sha256")):
        return None
    if excerpt in fact_body and excerpt in data.decode("utf-8"):
        return {"record": path.relative_to(root).as_posix(),
                "record_sha256": hashlib.sha256(record_bytes).hexdigest(),
                "deliverable": target.relative_to(root).as_posix(),
                "deliverable_sha256": record["deliverable_sha256"],
                "fact_sha256": record["fact_sha256"],
                "verifier_id": verifier}

    return None


def fact_artifacts(ws, cited_ids: set | list | None = None) -> list[dict]:
    """Read <ws>/facts/*.md frontmatter into round-credit artifact rows.

    Provenance channel: the fact frontmatter ``creator`` field (the
    dispatch id the worker echo'd at creation; falls back to the issue-879
    trace_id when creator itself is absent — both are worker echo
    channels, trace_id is mission-stable so it attributes to the mission,
    not the dispatch). Status/verify_status are the oracle faces;
    ``cited_by_deliverable`` comes from the deliverable citation face
    (cited_ids — the ids the deliverable document names; issue 678 T2:
    ``cited_ids=None`` — the default every production caller uses — now
    INVOKES the producer ``cited_ids_from_deliverables`` instead of
    meaning "no citations"; an explicit set keeps its exact meaning) and
    ``answers_question`` from the claim-provenance face (claim_id
    resolving to a question-bearing claim — the used-toward-stage leg of
    the issue-433 citation relation; see question_claims). Tolerant read:
    unparseable or extension-layer-incomplete files are skipped (they are
    not credit artifacts; lint_facts owns their loudness)."""
    import yaml
    if cited_ids is None:
        cited = cited_ids_from_deliverables(ws)
    else:
        cited = {str(c) for c in cited_ids}
    reference_sources = _deliverable_reference_sources(ws)
    question_bearing = question_claims(ws)
    # the maker-checker's identity sources (once per read)
    workers = _claim_workers(ws)
    agents = _dispatch_agents(ws)
    out: list[dict] = []
    facts_dir = Path(ws) / "facts"
    if not facts_dir.is_dir():
        return out
    for path in sorted(facts_dir.glob("F*.md")):
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(Path(ws).resolve()):
                continue
            fact_bytes = path.read_bytes()
            parts = fact_bytes.decode("utf-8", errors="replace").split("---", 2)
            meta = yaml.safe_load(parts[1]) if len(parts) >= 3 else None
        except (OSError, RuntimeError):
            continue
        except yaml.YAMLError:
            continue
        if not isinstance(meta, dict):
            continue
        fid = str(meta.get("id") or path.stem)
        creator = str(meta.get("creator") or meta.get("trace_id") or "")
        claim_id = str(meta.get("claim_id") or "").strip()
        stamped = str(meta.get("created_by_dispatch") or "").strip()
        use_evidence = _verified_deliverable_use(
            ws, fact_bytes, fid, meta, workers.get(claim_id or None), agents)
        out.append({"id": fid,
                    "creator": creator or None,
                    **({"created_by_dispatch": stamped} if stamped else {}),
                    **({"verified_rule_out": True}
                       if _independent_rule_out(
                           meta, workers.get(claim_id or None), agents)
                       else {}),
                    "status": str(meta.get("status") or ""),
                    "verify_status": str(meta.get("verify_status") or ""),
                    "claim_id": claim_id or None,
                    "answers_question": bool(claim_id)
                    and claim_id in question_bearing,
                    "cited_by_deliverable": _deliverable_cited(fid,
                                                               cited),
                    **({"deliverable_reference_evidence": reference_sources.get(
                        (FACT_ID_CITE_RE.search(fid).group(0)), [])}
                       if FACT_ID_CITE_RE.search(fid) and reference_sources.get(
                           FACT_ID_CITE_RE.search(fid).group(0)) else {}),
                    "verified_deliverable_use": bool(use_evidence),
                    **({"deliverable_use_evidence": use_evidence}
                       if use_evidence else {}),
                    "oracle_backed_refutation": str(
                        meta.get("status") or "").strip().upper()
                        in _REFUTATION_STATUSES})
    return out


# --- deterministic validator (settlement v3 face, issues 390 + 396) -------
#
# issue 396 (owner redesign 2026-09-26) demotes the issue-390 owner-ruled
# to the VERIFIER'S OUTPUT SCALE and resitles judgment in the verifier
# subagent (a separate face). THIS layer stays purely mechanical — three
# passes over a parsed verifier verdict doc (the XML->dict adapter lives
# with the verifier face):
#   1. citation resolution — every evidence citation must resolve to a
#      real ledger rollout id / fact id; ONE unresolvable citation
#      rejects the WHOLE verdict doc (fail-closed hallucination wall);
#   2. rail clamping — verifier-emitted credit scalars clamp into the
#      declared rails below;
#   3. oracle non-overridability — pass locks reward at 1.0 (the checker
#      verdict is the hard currency); a fail caps at the TRACE rail top.
# Plus the anti-surrender floor (rubric line, enforced mechanically):
# refuted-with-replay-evidence = low positive (TRACE canonical); surrender
# with no replay evidence settles 0.0. The rails live HERE (validator's
# own config, per the issue-396 rescope) — the rules yaml is not rewritten.

OUTPUT_RAILS: dict[str, dict] = {
    # Declared reference bands, NOT tuned weights — zero free parameters;
    # the placement fraction is measured, not learned (issue-390 ruling kept
    # as the scale definition). Anti-farming stays structural: TRACE
    # 0.01 vs pass 1.0 keeps a 100x differential (85x vs the 0.85 pass
    # floor) — no farming incentive.
    "GOLD": {"range": [0.85, 1.0]},
    "SILVER": {"range": [0.55, 0.85]},
    "BRONZE": {"range": [0.15, 0.55]},
    "TRACE": {"range": [0.0, 0.05], "canonical": 0.01},
    "NEUTRAL": {"range": [0.0, 0.0]},
    "RED": {"range": [0.0, 0.0]},
}
TRACE_CANONICAL = float(OUTPUT_RAILS["TRACE"]["canonical"])
FAIL_CREDIT_CAP = float(OUTPUT_RAILS["TRACE"]["range"][1])  # 0.05
ORACLE_PASS_LOCK = 1.0   # task/oracle-green never_demoted carries over
RULE_TRAJECTORY_CREDIT = "trajectory/verifier-credit"


def clamp_credit(scalar) -> float:
    """Clamp a verifier-emitted credit scalar into [0, 1] (the union of
    the declared rails). Deterministic; no judgment; tolerant of None or
    non-numeric input (settles 0.0 — never raises on verifier noise)."""
    try:
        s = float(scalar)
    except (TypeError, ValueError):
        return 0.0
    return min(max(s, 0.0), 1.0)


def rail_of(scalar: float, oracle_verdict=None) -> str:
    """Name the declared rail a settled scalar lands in (audit face).
    0.0 names RED on an oracle-fail trajectory, NEUTRAL otherwise."""
    s = clamp_credit(scalar)
    if s <= 0.0:
        return (TIER_RED if str(oracle_verdict or "").strip().lower()
                == "fail" else TIER_NEUTRAL)
    for tier in (TIER_GOLD, TIER_SILVER, TIER_BRONZE, TIER_TRACE):
        lo, hi = OUTPUT_RAILS[tier]["range"]
        if lo <= s <= hi:
            return tier
    return TIER_NEUTRAL  # unreachable after clamping


def resolve_citations(actions: list[dict], resolvable_ids) -> dict:
    """Hallucination wall: every evidence citation on every credited
    action must resolve to a REAL id (ledger rollout ids, fact ids from
    facts/*.md provenance, round-credit artifact ids). ONE unresolvable
    citation rejects the WHOLE verdict document — fail-closed.
    Returns {"ok", "unresolved": {action_id: [ids...]}}."""
    resolvable = {str(i) for i in (resolvable_ids or set())}
    unresolved: dict[str, list[str]] = {}
    for action in (actions or []):
        if not isinstance(action, dict):
            continue
        aid = str(action.get("action_id") or "")
        missing = sorted({str(c) for c in (action.get("evidence") or [])
                          if str(c) not in resolvable})
        if missing:
            unresolved[aid] = missing
    return {"ok": not unresolved, "unresolved": unresolved}


def oracle_lock(oracle_verdict, scalar,
                has_reproducible_evidence: bool) -> dict:
    """Oracle non-overridability + the anti-surrender floor.
    - pass: reward locks at 1.0 (verifier credit cannot lower it);
    - fail: reward caps at the TRACE rail top (verifier credit cannot
      raise a fail into pass territory) AND floors at the TRACE
      canonical 0.01 when the trajectory carries rerun-reproducible
      evidence (refuted-with-replay-evidence = low positive; surrender
      with no evidence settles 0.0);
    - no verdict: clamped scalar passes through (no lock, no cap).
    Deterministic enforcement of a rubric line — no judgment here."""
    s = clamp_credit(scalar)
    v = str(oracle_verdict or "").strip().lower()
    if v == "pass":
        return {"reward": ORACLE_PASS_LOCK, "locked": True,
                "floor_applied": False, "capped": False}
    if v == "fail":
        floor = TRACE_CANONICAL if has_reproducible_evidence else 0.0
        reward = min(max(s, floor), FAIL_CREDIT_CAP)
        return {"reward": reward, "locked": False,
                "floor_applied": bool(s < floor),
                "capped": bool(s > FAIL_CREDIT_CAP)}
    return {"reward": s, "locked": False, "floor_applied": False,
            "capped": False}


def _valid_group(group, members, artifacts):
    """A group ruling cites assigned raw bytes and allocates no individual reward."""
    if not isinstance(group, dict) or group.get("scope") != "group":
        return False
    evidence = group.get("evidence")
    return (isinstance(members, (list, tuple))
            and all(isinstance(member, str) and member for member in members)
            and len(members) >= 2 and len(set(members)) == len(members)
            and group.get("dispatch_ids") == list(members)
            and isinstance(artifacts, dict) and isinstance(evidence, list) and bool(evidence)
            and all(isinstance(path, str) and path in artifacts for path in evidence))


def validate_verdict_doc(doc, resolvable_ids, oracle_verdict,
                         has_reproducible_evidence: bool, *, assigned_dispatch_ids=(),
                         assigned_artifacts=()) -> dict:
    """The deterministic validator over a parsed verifier verdict doc.
    Three mechanical passes (citation resolution -> rail clamping ->
    oracle non-overridability + anti-surrender floor). ok=False means
    nothing settles: the caller MUST NOT write a settlement. Pure —
    same inputs, same output, no sampling slot (the determinism posture:
    verifier judgment is sampled; the validator never is)."""
    errors: list[str] = []
    if not isinstance(doc, dict) or not isinstance(doc.get("actions"),
                                                   list):
        return {"ok": False, "errors": ["verdict doc: missing actions[]"],
                "actions": [], "reward": 0.0, "tier": None,
                "locked": False, "floor_applied": False, "capped": False}
    cites = resolve_citations(doc["actions"], resolvable_ids)
    if not cites["ok"]:
        for aid, ids in cites["unresolved"].items():
            errors.append(f"unresolved citations on {aid}: {ids}")
    actions_out = []
    for action in doc["actions"]:
        if not isinstance(action, dict):
            errors.append(f"verdict doc: non-mapping action {action!r}")
            continue
        credit = clamp_credit(action.get("credit"))
        actions_out.append({"action_id": str(action.get("action_id") or ""),
                            "credit": credit, "rail": rail_of(credit)})
    if "attribution" in doc:
        group = doc["attribution"]
        if not _valid_group(group, assigned_dispatch_ids, assigned_artifacts) or doc["actions"]:
            errors.append("verdict doc: invalid group assignment, evidence or member credits")
    elif not actions_out:
        errors.append("verdict doc: zero credited actions")
    lock = oracle_lock(oracle_verdict, doc.get("trajectory_credit"),
                       has_reproducible_evidence)
    ok = not errors
    return {"ok": ok, "errors": errors, "actions": actions_out,
            "reward": lock["reward"] if ok else 0.0,
            "tier": (rail_of(lock["reward"], oracle_verdict) if ok
                     else None),
            "locked": lock["locked"], "floor_applied": lock["floor_applied"],
            "capped": lock["capped"]}


def resolvable_registry(ws) -> set:
    """Every id a verdict citation may legitimately reference: ledger
    rollout ids + fact ids (facts/*.md frontmatter provenance)."""
    ws = Path(ws)
    ids = {str(r.get("rollout_id")) for r in rl.read(ws)}
    ids |= {str(a["id"]) for a in fact_artifacts(ws)}
    return ids


def _rubric_stamp(ws) -> int | None:
    """The rubric version in force (the settlement-regime stamp); a
    version-read fault degrades to None, never a raise into the settle."""
    try:
        from rlvr import rubric as _rubric  # noqa: PLC0415 — lazy
        return _rubric.current_version(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the row still lands
        warn("scalar.rubric_stamp", f"{type(exc).__name__}: {exc}")
        return None


def apply_trajectory_settlement(ws, rollout_id, verdict_doc, *,
                                oracle_verdict,
                                has_reproducible_evidence: bool,
                                extra_resolvable=(), assigned_dispatch_ids=(),
                                now=None) -> dict:
    """Validate + settle a trajectory segment (settlement v3). Fail-closed:
    an invalid verdict doc writes NOTHING. Re-application with changed
    inputs (late evidence joining the signal set) appends an AMENDMENT
    row through the SAME rl.settle path — the ledger stays append-only
    and the audit chain ('where did this score come from') stays
    answerable. Prior settlement lineage (v1 band/reward/rule_id) is
    carried forward so hard-currency provenance survives; ``reward`` and
    ``tier`` carry the v3 authoritative scalar. ``extra_resolvable`` is
    an additive id set the CALLER already vouched for (the blind
    settler's input-doc artifact paths ride here so a verdict citing
    what it actually saw resolves); default empty keeps the citation
    registry exactly the workspace-derived set."""
    ws = Path(ws)
    if isinstance(extra_resolvable, str):
        extra_resolvable = (extra_resolvable,)  # never iterate a bare str
    validation = validate_verdict_doc(
        verdict_doc,
        resolvable_registry(ws)
        | {str(i) for i in (extra_resolvable or ())},
        oracle_verdict,
        has_reproducible_evidence, assigned_dispatch_ids=assigned_dispatch_ids,
        assigned_artifacts=extra_resolvable)
    if not validation["ok"]:
        return {"settled": False, "reason": "validation failed",
                "validation": validation}
    existing = rl.fold(ws, str(rollout_id)) or {}
    base_st = existing.get("settlement") or {}
    ts = now or _now()
    # order-preserving merge: identical re-application must produce a
    # byte-identical settlement or the ledger dedupe would churn
    refs = list(base_st.get("evidence_refs") or [])
    for ref in (f"action:{a['action_id']}={a['credit']}"
                for a in validation["actions"]):
        if ref not in refs:
            refs.append(ref)
    amended = dict(base_st)
    amended.update({
        "reward": validation["reward"],
        "band": str(base_st.get("band") or "TRAJECTORY"),
        "rule_id": str(base_st.get("rule_id") or RULE_TRAJECTORY_CREDIT),
        "trajectory_rule_id": RULE_TRAJECTORY_CREDIT,
        "tier": validation["tier"],
        "tier_reward": validation["reward"],
        "verifier_credit": clamp_credit(
            verdict_doc.get("trajectory_credit")),
        "oracle_locked": validation["locked"],
        "anti_surrender_floor": validation["floor_applied"],
        "trajectory_actions": validation["actions"],
        "evidence_refs": refs, "settled_ts": ts,
        "rubric_version": base_st.get("rubric_version") or _rubric_stamp(ws),
    })
    if verdict_doc.get("review_id"):
        amended["review_id"] = verdict_doc["review_id"]
    if "attribution" in verdict_doc:
        amended["attribution"] = verdict_doc["attribution"]
        amended["group_evidence_hashes"] = {
            path: extra_resolvable[path] for path in verdict_doc["attribution"]["evidence"]
        }
    else:
        amended.pop("attribution", None)
        amended.pop("group_evidence_hashes", None)
    res = rl.settle(ws, str(rollout_id), amended,
                    sign=_seal.sign_row)  # seal before the ledger write
    if res.get("appended"):
        return {"settled": True, "validation": validation,
                "settlement": amended}
    if res.get("duplicate"):
        return {"settled": False, "duplicate": True,
                "reason": res.get("reason"), "validation": validation}
    warn("apply_trajectory_settlement", f"{rollout_id}: {res.get('reason')}")
    return {"settled": False, "reason": res.get("reason"), "validation": validation}


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
