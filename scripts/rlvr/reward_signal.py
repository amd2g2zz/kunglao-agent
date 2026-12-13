# -*- coding: utf-8 -*-
"""rlvr/reward_signal.py — the A1 learning signal (issue 824, P1).

AXIOM A1 (#806 axis, owner-approved): the learning signal is

    R = W_COMPLETION * task_completion
      + W_MILESTONE * milestone_progress
      - cost_term

Per-fact credit RETIRES from the learning signal — it survives only as
the audit face (the existing step-credit / scalar-settlement faces,
called read-only; `audit_fact_mass` reports an episode's fact-side mass
labeled `audit_only`). The structural wall is the signature itself:
`compute_reward` takes completion / milestones / cost — no fact-credit
parameter exists, and the PE pathology (many verified facts, zero task
completion) scores zero (pinned by tests/test_model_contract_824.py).

Milestones are the task decomposition's VERIFIED sub-goals: a
milestone counts toward progress only when its own evidence reference
resolves to a PASSED record through the unmodified trust spine
(`verifier_integrity.resolve_verification`) — the trust spine gates
milestone verification exactly as it gates completion (A4: trust =
the reward channel).

THE SETTLEMENT HOOK — `on_settlement(ws, claim)`: reads the claim's
settled receipt through the EXISTING consolidated settlement read face
(`consolidated_ledger.read`, the settlement-wire rows — settlement
semantics are only ever CALLED, never modified), computes the episode
reward, stamps it into the pool episode, and runs the pool's UPDATE
policy over the retrieval window (self-citation: the settled episode
gains its own citation mass).

Zero telemetry points (Standard 11): refusals raise to the caller.
All coefficients are documented policy constants (the state.py
precedent); nothing is fitted.
"""
from __future__ import annotations

from pathlib import Path

from kunglao_log import warn

from rlvr import episode_pool as pool
from rlvr import episode_schema as es
from rlvr import rubric as _rubric

#: policy constants (documented, not fitted)
W_COMPLETION = 1.0
W_MILESTONE = 1.0
COST_TOKENS_NORM = 10_000.0   # the settlement cost_t convention (tokens/1e4)
COST_SECONDS_NORM = 3_600.0   # ... and seconds/3600
PATHOLOGY_EPSILON = 1e-9


class SettlementMissing(Exception):
    """`on_settlement` ran with no settled receipt for the claim — the
    hook fires on settlement, never on hope."""


def cost_term(tokens: float, seconds: float) -> float:
    """The normalized cost in [0, 1]: the settlement bookkeeping's own
    ratios (tokens/COST_TOKENS_NORM + seconds/COST_SECONDS_NORM),
    saturated at 1.0 so cost can never outweigh a full completion."""
    return _cost_term_norm(tokens, seconds, COST_TOKENS_NORM,
                           COST_SECONDS_NORM)


def _cost_term_norm(tokens: float, seconds: float, tokens_norm: float,
                    seconds_norm: float) -> float:
    t = max(0.0, float(tokens)) / float(tokens_norm)
    s = max(0.0, float(seconds)) / float(seconds_norm)
    return min(1.0, t + s)


def compute_reward(completion: float, milestone_progress: float,
                   cost_tokens: float, cost_seconds: float, *,
                   rubric: dict | None = None) -> float:
    """THE learning signal (A1). Completion and milestone progress are
    trust-derived (see task_completion / milestone_progress); cost is
    the normalized episode cost. NO fact-credit parameter exists —
    per-fact credit is structurally out of the learning signal.

    ``rubric`` (the versioned reward rubric) overrides the documented
    weights and cost norms; absent keeps the base constants."""
    rub = rubric if isinstance(rubric, dict) else {}
    w_completion = float(rub.get("w_completion", W_COMPLETION))
    w_milestone = float(rub.get("w_milestone", W_MILESTONE))
    tokens_norm = float(rub.get("cost_tokens_norm", COST_TOKENS_NORM))
    seconds_norm = float(rub.get("cost_seconds_norm", COST_SECONDS_NORM))
    return (w_completion * float(completion)
            + w_milestone * float(milestone_progress)
            - _cost_term_norm(cost_tokens, cost_seconds,
                              tokens_norm, seconds_norm))


def _resolves(ws: Path, claim: str, ref: str) -> bool:
    """The trust spine, CALLED not modified. Fail-closed."""
    try:
        from verifier_integrity import resolve_verification  # noqa: PLC0415
        passed, _w, _d = resolve_verification(Path(ws), claim, ref or "")
        return passed
    except Exception:  # noqa: BLE001 — resolver fault = not verified
        return False


def task_completion(ws, claim: str, outcome: dict) -> float:
    """1.0 iff the episode outcome is a completed task whose evidence
    resolves to a PASSED record; 0.0 otherwise (fail-closed)."""
    if outcome.get("status") != "completed":
        return 0.0
    return 1.0 if _resolves(ws, claim,
                            outcome.get("evidence_ref") or "") else 0.0


def milestone_progress(ws, claim: str, milestones: list) -> float:
    """Verified sub-goal fraction: every milestone claiming `verified`
    must resolve its own evidence reference through the trust spine —
    an unverified milestone contributes nothing."""
    if not milestones:
        return 0.0
    done = 0
    for m in milestones:
        if not m.get("verified"):
            continue
        if _resolves(ws, claim, m.get("evidence_ref") or ""):
            done += 1
    return done / len(milestones)


def episode_reward(ws, doc: dict, *, rubric: dict | None = None) -> dict:
    """The stamped reward block for one episode document (completion and
    milestones trust-derived; cost from the episode's own cost block;
    the versioned rubric's constants when supplied)."""
    claim = str(doc.get("claim"))
    completion = task_completion(ws, claim, doc.get("outcome") or {})
    progress = milestone_progress(ws, claim, doc.get("milestones") or [])
    cost = doc.get("cost") or {}
    tokens = cost.get("tokens") or 0.0
    seconds = cost.get("seconds") or 0.0
    term = cost_term(tokens, seconds)
    r = compute_reward(completion, progress, tokens, seconds,
                       rubric=rubric)
    return {"completion": completion, "milestone_progress": progress,
            "cost_term": term, "r": r}


# --- THE Φ STEP reward face (the P2 settlement card) ------------------------

#: Φ contraction weights — the kill outweighs the confirm (the repo's
#: refutation doctrine: a mismatch narrows the search more than a
#: survival). Calibrated on the distribution fixture
#: (the retired mission-settlement tests, the Φ-gain distribution pin): with
#: kill=1.0 / confirm=0.5 a symmetric pair scores refutation exactly 2x
#: confirmation, and the sanity gate holds — active contraction > 0,
#: no-contraction == 0, refutation >= confirmation over ~10 synthetic
#: step pairs.
PHI_KILL_WEIGHT = 1.0
PHI_CONFIRM_WEIGHT = 0.5


def phi_contraction_gain(prev_hypotheses, conclusion) -> float:
    """Information gain of the conclusion over the prev hypothesis set,
    as the covering space's contraction: each hypothesis is one
    independently-decidable cell (the covering matrix's t=1 face over
    {h_i: alive, dead} — 2^n assignments), so the gain is the DECIDED
    mass share — a killed hypothesis at PHI_KILL_WEIGHT, an explicitly
    confirmed one at PHI_CONFIRM_WEIGHT (refutation narrows more).
    The decision scan is step_record's own clause-scoped contraction
    matrix, CALLED single-source (kill face) + mirrored (confirm face)
    so the verdict vocabulary never drifts. Deciding NOTHING gains
    exactly 0 — activity theater dies. Pure; inputs never mutated."""
    from rlvr import step_record  # noqa: PLC0415 — lazy (late facade line)
    hyps = [h for h in (prev_hypotheses or []) if isinstance(h, dict)]
    text = str(conclusion or "").strip()
    if not hyps or not text:
        return 0.0
    killed = set(step_record._killed_identities({"conclusion": text}, hyps))
    confirmed = _confirmed_identities(step_record, text, hyps) - killed
    total = len(hyps)
    gain = (PHI_KILL_WEIGHT * len(killed)
            + PHI_CONFIRM_WEIGHT * len(confirmed)) / total
    return max(0.0, min(1.0, gain))


def _confirmed_identities(step_record, conclusion: str,
                          hypotheses: list) -> set:
    """The confirm-side mirror of step_record's clause-scoped kill scan:
    same clause split, the confirm-marker vocabulary, the same reference
    test (id or salient claim terms). Passed the module explicitly so
    the single-source dependency stays visible at the call site."""
    confirmed: set = set()
    for clause in step_record._CLAUSE_SPLIT_RE.split(conclusion):
        if not step_record._CONFIRM_RE.search(clause):
            continue
        cterms = step_record._salient_terms(clause)
        for hyp in hypotheses:
            if not isinstance(hyp, dict):
                continue
            ident = step_record._hyp_identity(hyp)
            if not ident or ident in confirmed:
                continue
            if step_record._id_in_text(ident, clause) or \
                    step_record._salient_terms(
                        step_record._hyp_claim(hyp)) & cterms:
                confirmed.add(ident)
    return confirmed


def step_reward(prev_hypotheses, conclusion, evidence_valid,
                checkpoint_closed, cost_tokens, cost_seconds) -> float:
    """THE step reward (the P2 settlement card), the step/1 reward
    block's value:

        r = phi_contraction_gain(prev_hypotheses, conclusion)
            x evidence_valid x checkpoint_closed - cost_term(tokens, s)

    The zero gate: a step that decides no hypothesis (gain 0), rides no
    valid evidence, or closes no checkpoint scores EXACTLY 0.0 —
    activity theater dies (no gain, no cost bill: there is nothing to
    bill a gain against). Only a deciding step pays its cost, so a
    costly lesson can ride negative (honest accounting)."""
    gain = phi_contraction_gain(prev_hypotheses, conclusion)
    gate = (1.0 if evidence_valid else 0.0) \
        * (1.0 if checkpoint_closed else 0.0)
    gain *= gate
    if gain <= 0.0:
        return 0.0
    return gain - cost_term(cost_tokens, cost_seconds)


def settled_receipt(ws, claim: str) -> dict | None:
    """The claim's settled receipt through the EXISTING consolidated
    settlement read face (settlement-wire rows, `settled: true`). None
    when the claim has none — the hook reads, it never mints."""
    for row in cl_read(ws):
        if str(row.get("claim") or "") != str(claim):
            continue
        if row.get("schema") != "settlement-wire/1":
            continue
        if row.get("settled"):
            return row
    return None


def cl_read(ws) -> list[dict]:
    """The settlement family read, through the unmodified consolidated
    ledger (lazy: keeps this module import-light)."""
    from rlvr import consolidated_ledger  # noqa: PLC0415
    return consolidated_ledger.read(ws, "settlement")


def on_settlement(ws, claim: str) -> dict:
    """THE settlement hook: the reward switch fires the update policy.
    Refuses without a settled receipt (SettlementMissing). Stamps the
    episode's reward and settles its retrieval window (self-citation:
    the settled episode gains its own citation mass)."""
    ws = Path(ws)
    receipt = settled_receipt(ws, claim)
    if receipt is None:
        raise SettlementMissing(
            f"{claim}: no settled settlement-wire receipt — the hook "
            "fires on settlement only")
    path = pool.episode_path(ws, claim)
    if not path.is_file():
        raise SettlementMissing(
            f"{claim}: no pool episode at {pool.EPISODES_REL} — nothing "
            "to stamp")
    doc, body = es.read_episode_file(path)
    reward = episode_reward(ws, doc)
    doc["reward"] = reward
    es.write_episode_file(path, doc, body=body)
    cited = (str(claim),)
    stats = pool.update_on_settlement(ws, str(claim), cited=cited)
    return {"claim": str(claim), "reward": reward, "updated": stats}


# --- THE production settlement reward leg ----------------------------------

#: the production settlement reward leg


def _resolved_refs(ws, claim: str) -> list[str]:
    """The claim's settlement-evidence refs that RESOLVE through the
    trust spine (the canonical record surfaces, fail-closed)."""
    try:
        from verifier_integrity import (canonical_records,
                                        resolve_verification)
    except Exception:  # noqa: BLE001 — resolver unavailable: no refs
        return []
    out: list[str] = []
    for rel in canonical_records(claim):
        if not (Path(ws) / rel).is_file():
            continue
        _passed, word, _detail = resolve_verification(Path(ws), claim, rel)
        if word:
            out.append(rel)
    return out


def _redteam_ref(ws, claim: str) -> str | None:
    rel = f"runs/verify-redteam-{claim}.md"
    return rel if (Path(ws) / rel).is_file() else None


def _latest_reward_row(ws, claim: str) -> dict | None:
    from rlvr import q_cells  # noqa: PLC0415 — the learning store
    latest = None
    for row in q_cells.JSONLQStore(Path(ws)).observations():
        if isinstance(row, dict) \
                and str(row.get("source") or "") == q_cells.A1_SOURCE \
                and str(row.get("claim") or "") == claim \
                and row.get("credit") is not None:
            latest = row
    return latest


def _measured_cost(ws, identity: str) -> float | None:
    try:
        from rlvr import q_cells, settlement_feed  # noqa: PLC0415
        match = q_cells.pending_dispatch(ws, identity)
        if match is None:
            return None
        cost, _source = settlement_feed.settle_cost(ws, match)
        return cost
    except Exception:  # noqa: BLE001 — cost absence stays visible
        return None


def _settle_block(ws, claim: str, status: str, cost_t, version: int,
                  rubric: dict, settlement_kind: str) -> dict:
    """The A1 block for one settled claim: trust-gated completion and
    milestones (from the pool episode when one exists, else the settled
    claim status), the normalized measured cost, and the calibration
    trigger evidence. Returns the block (``r``, decomposition, rubric
    version, settlement kind, triggers/fact mass/goal digest)."""
    episode_doc = None
    body = ""
    path = pool.episode_path(ws, claim)
    if path.is_file():
        episode_doc, body = es.read_episode_file(path)
    if episode_doc is not None:
        outcome_doc = dict(episode_doc.get("outcome") or {})
        milestones = list(episode_doc.get("milestones") or [])
    else:
        completed = str(status or "").upper() in ("PROVEN", "VERIFIED")
        outcome_doc = {"status": "completed" if completed else "failed",
                       "evidence_ref": ""}
        milestones = []
    completion = task_completion(ws, claim, outcome_doc)
    progress = milestone_progress(ws, claim, milestones)
    cost = (float(cost_t) if isinstance(cost_t, (int, float))
            and not isinstance(cost_t, bool) else 0.0)
    cost = max(0.0, cost)
    term = min(1.0, cost)
    r = compute_reward(completion, progress, cost * COST_TOKENS_NORM,
                       0.0, rubric=rubric)
    block = {"completion": completion, "milestone_progress": progress,
             "cost_term": term, "r": r, "rubric_version": version,
             "settlement_kind": str(settlement_kind or "settled")}
    prev = _latest_reward_row(ws, claim)
    prev_block = (prev.get("reward_block")
                  if isinstance(prev, dict) else None)
    trig = _rubric.detect_triggers(ws, claim, r=r, cost_term=term,
                                   milestones=milestones,
                                   prev_block=prev_block)
    block.update(trig)
    return {"block": block, "episode_doc": episode_doc, "body": body,
            "path": path, "prev": prev}


def _claim_status(ws, claim: str) -> str:
    """The claim's CURRENT register status ("" when absent) — the shared
    settlement-outcome kind both settle legs read."""
    import yaml  # noqa: PLC0415 — the register's parser
    try:
        doc = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(
                encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return ""
    for row in (doc.get("claims") or []):
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return str(row.get("status") or "").strip().upper()
    return ""


def _settled_kind(ws, claim: str, status: str) -> str:
    """The settlement-outcome kind the A1 dedupe keys on: the register
    status when readable, else the caller's status word. Both settle
    legs derive it from the same register row, so the two legs of one
    stop carry the SAME kind — independent of their dispatch-id
    spellings."""
    value = _claim_status(ws, claim) or str(status or "").strip().upper()
    return value or "settled"


def _is_replay(prev, claim: str, settlement_kind: str,
               version: int) -> bool:
    """The same claim-level settlement event re-observed: the A1 row is
    ONE per (claim, settlement outcome kind, rubric regime) — the two
    production settle legs of one stop cannot double-bank it, and a
    replay of the same settlement appends nothing."""
    return (prev is not None
            and str(prev.get("claim") or "") == claim
            and str((prev.get("reward_block") or {}).get(
                "settlement_kind") or "") == settlement_kind
            and int(prev.get("rubric_version") or 0) == version)


def _stamp_episode(ws, claim: str, built: dict, block: dict) -> None:
    """Stamp the pool episode's reward and settle its retrieval window
    (self-citation: the settled episode gains its own citation mass).
    Fail-open: the A1 row already landed."""
    if built["episode_doc"] is None:
        return
    try:
        built["episode_doc"]["reward"] = block
        es.write_episode_file(built["path"], built["episode_doc"],
                              body=built["body"])
        pool.update_on_settlement(ws, claim, cited=(claim,))
    except Exception as exc:  # noqa: BLE001 — the row already landed
        warn("rlvr.reward_signal.episode",
             f"{claim}: {type(exc).__name__}: {exc}")


def settle_claim_reward(ws, claim, *, dispatch_id=None, status="",
                        cost_t=None, rubric_version=None) -> dict:
    """THE production A1 settlement leg: compute one settled claim's
    episode reward from the production sources — the pool episode's
    trust-gated outcome/milestones when the episode exists, else the
    settled claim status (completed only for PROVEN/VERIFIED, resolved
    through the unchanged trust spine) — and bank it as the ``a1``
    reward row through ``q_cells.observe_reward``.

    The cost term is the settlement's own normalized ``cost_t``
    (tokens/1e4 + seconds/3600, the settlement_feed convention), read
    from the producing dispatch row when the caller does not pass it.
    The row carries the rubric version in force plus the calibration
    trigger evidence (fact mass / goal digest). The dedupe is
    claim-level: the row is ONE per (claim, settlement outcome kind,
    rubric regime), so the blind-settle and round-credit legs of one
    stop cannot bank the same episode twice even though they spell the
    producing dispatch identity differently. Pool-episode stamping
    rides the same call, fail-open."""
    ws = Path(ws)
    claim = str(claim or "").strip()
    if not claim:
        raise ValueError("settle_claim_reward: claim required")
    from rlvr import q_cells as _qc  # noqa: PLC0415 — the learning store
    version = (int(rubric_version) if rubric_version is not None
               else _rubric.current_version(ws))
    did = str(dispatch_id or claim)
    kind = _settled_kind(ws, claim, status)
    if cost_t is None:
        cost_t = _measured_cost(ws, did)
    built = _settle_block(ws, claim, status, cost_t, version,
                          _rubric.current(ws), kind)
    block = built["block"]
    prev = built["prev"]
    if _is_replay(prev, claim, kind, version):
        return {"claim": claim, "duplicate": True, "reward": block,
                "row": prev, "rubric_version": version}
    refs = _resolved_refs(ws, claim)
    out = _qc.observe_reward(
        ws, did, block, rubric_version=version, claim=claim,
        rubric_triggers=block.get("triggers"), evidence_refs=refs,
        redteam_ref=_redteam_ref(ws, claim), reason="settle-claim")
    _stamp_episode(ws, claim, built, block)
    return {"claim": claim, "duplicate": False, "reward": block,
            "row": out.get("row"), "bank": out, "rubric_version": version}


def audit_fact_mass(doc: dict) -> dict:
    """The AUDIT face of the retired per-fact credit: reports an
    episode's fact-side mass (the verified-fact fragments and
    milestones the old signal would have paid) labeled audit_only —
    this mass can influence nothing (compute_reward has no fact
    parameter; the deep per-fact ledger faces stay in their own
    modules)."""
    return {
        "audit_only": True,
        "fragment_count": len(doc.get("reusable_fragments") or []),
        "milestone_count": len(doc.get("milestones") or []),
        "note": "per-fact credit retired from the learning signal "
                "(A1); reported here for audit only",
    }
