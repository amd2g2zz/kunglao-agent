# -*- coding: utf-8 -*-
"""rlvr/settlement_gate.py — THE settlement write-side gate (issue 1279)
+ the informed park (issue 1281).

All settlement entrances converge here. A verdict books ONLY with a
verified ``settler:<subagent id>`` identity — the id must name a settler
launch the ENVIRONMENT recorded (sealed rows in the telemetry family;
an agent cannot mint the channel seal, so a forged launch record
refuses). The asynchronous sweep is gone: no SubagentStop face settles,
no CLI books credit — ``settle`` is the one door and its only
production caller is the ``ChainEnvironment`` SETTLE phase.

Faces:

  record_settler_launch / verified_settler_identity
      the identity gate's two halves: the environment records the
      launch right after the runner returns the session id; the gate
      verifies ``settler:<token>`` against the recorded launches.
  park_input / pending_rulings / write_sealed_verdict / load_input /
  load_verdict
      the informed park (the doc carries the worker's raw artifacts,
      the redteam verification record, the q-cell history aggregates
      and the rules table — never producer narrative, never arm
      identity), the pending read face, the sanctioned verdict writer
      (harness seal; a worker-forged ruling refuses at load) and the
      load faces.
  settle
      THE entrance: identity gate -> doc gate -> sha recheck -> the
      deterministic validator stack -> the claim mint through
      ``claims_store.apply`` -> the gate row (content-hash dedupe) ->
      the step priced ONCE (``reward_signal.compute_reward``, the
      cost-quadrant rule) through ``q_cells.observe_step_reward``. A
      FAILED verification never banks positive credit (the completion
      floors at zero on a FAIL verdict word). A replay books once (the
      step-id pricing dedupe).

Fail-open on telemetry, fail-closed on trust: a refused settlement
writes nothing and says why; the gate row is the loud receipt either
way. Zero judgment here: no sampling slot, no model call, no narrative
field passes through.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import yaml
from pathlib import Path

from kunglao_log import warn
from rlvr import consolidated_ledger as cl
from rlvr import learning_seal as _seal
from rlvr import settlement_park as park
from rlvr import settlement_scorer as scorer

#: the parked/ruling path helpers (the park module owns the doc faces)
INPUT_REL = park.INPUT_REL
VERDICT_REL = park.VERDICT_REL

#: the parked informed input doc, the ruling doc
INPUT_REL = "runs/settlement-input-{step}.json"
VERDICT_REL = "runs/settlement-verdict-{step}.json"

#: the gate row stamp — the liveness fingerprint's ledger evidence
GATE_ROW_SCHEMA = "settlement-gate/1"

#: the launch row stamp (the telemetry family — decision-side audit)
LAUNCH_SCHEMA = "settler-launch/1"

#: the verdict doc's schema stamp (the writer's landing wall)
VERDICT_SCHEMA = scorer.VERDICT_SCHEMA

#: the identity grammar: ``settler:<non-empty token>``
IDENTITY_PREFIX = "settler:"

_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"

#: the final register statuses the settle mint targets
_MINT_EVENTS = {"pass": "settle_proven", "fail": "settle_refuted"}


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now_z() -> str:
    return _now_dt().strftime(_TS_FMT)


def _safe_step(step) -> str:
    return park._safe_step(step)


def input_rel(step) -> str:
    return park.input_rel(step)


def verdict_rel(step) -> str:
    return park.verdict_rel(step)


def default_rules_path() -> str | None:
    return park.default_rules_path()


#: the informed-park faces (the park module owns the doc's birth; these
#: aliases keep the gate the ONE import surface for the settle caller)
def park_input(ws, claim, step_id, artifact_paths, *, verification=None,
               question=None, rules_path=None) -> dict:
    return park.park_input(ws, claim, step_id, artifact_paths,
                           verification=verification, question=question,
                           rules_path=rules_path)


def step_window_artifacts(ws, since_ts: str,
                          until=None) -> list[str]:
    return park.step_window_artifacts(ws, since_ts, until)


def claim_question(ws, claim) -> str:
    return park.claim_question(ws, claim)


#: the register/task-spec read helpers (the park module owns them)
def _yaml_doc(path):
    return park._yaml_doc(path)


REGISTER_REL = park.REGISTER_REL


# ------------------------------------------------- the identity gate

def record_settler_launch(ws, claim, identity, *,
                          step_id="", agent="kunglao-settler") -> dict:
    """THE ENVIRONMENT's launch record: one sealed ``settler-launch/1``
    row in the telemetry family right after the runner returned the
    settler session id. Fail-open telemetry: a ledger fault is ONE
    warn — the settle below still refuses an unrecorded identity, so a
    lost record can only tighten the gate, never loosen it."""
    ident = str(identity or "").strip()
    row: dict = {"schema": LAUNCH_SCHEMA, "ts": _now_z(),
                 "claim": str(claim or ""), "identity": ident,
                 "agent": str(agent or "")}
    if str(step_id or "").strip():
        row["step_id"] = str(step_id).strip()
    try:
        appended = cl.append(ws, "telemetry", _seal.sign_row(row))
        if not appended:
            warn("rlvr.settlement_gate.launch",
                 f"{claim}: launch row not appended (loud)")
        return {"appended": appended, "row": row}
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.launch",
             f"{claim}: {type(exc).__name__}: {exc}")
        return {"appended": False, "row": row}


def recorded_settler_identities(ws, claim: str) -> set[str]:
    """The settler identities the environment launched for one claim
    (armed: only seal-valid rows count — a forged record refuses)."""
    try:
        rows = _seal.trusted_rows(
            cl.read(ws, "telemetry", schema_prefix="settler-launch"),
            op="rlvr.settlement_gate.launches")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.launches",
             f"{claim}: {type(exc).__name__}: {exc}")
        return set()
    out: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("claim") or "") != str(claim or ""):
            continue
        ident = str(row.get("identity") or "").strip()
        if ident:
            out.add(ident)
    return out


def verified_settler_identity(ws, claim, identity) -> tuple[bool, str]:
    """THE identity gate: ``settler:<token>`` grammar + the token must
    name a launch the environment recorded for this claim. Self-declared
    identities, bare tokens and foreign prefixes refuse."""
    ident = str(identity or "").strip()
    if not ident.startswith(IDENTITY_PREFIX):
        return (False,
                f"identity: {ident!r} is not a {IDENTITY_PREFIX}<id> "
                f"ruling — nothing settles from a foreign prefix")
    token = ident[len(IDENTITY_PREFIX):].strip()
    if not token:
        return (False,
                "identity: an empty settler token verifies nothing — "
                "nothing settles")
    known = recorded_settler_identities(ws, claim)
    if token not in known:
        return (False,
                f"identity: settler token {token!r} names no "
                f"environment-recorded launch for claim "
                f"{str(claim or '')!r} — a self-declared grader never "
                f"verifies")
    return (True, "")


# ------------------------------------------------------------ the reads

def _load_json(p: Path) -> dict | None:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def load_input(ws, step_id) -> dict | None:
    p = Path(ws) / input_rel(step_id)
    return _load_json(p) if p.is_file() else None


def load_verdict(ws, step_id) -> dict | None:
    """The verdict doc's read face. Armed, only a SEAL-VALID doc
    resolves: the sanctioned writer (``write_sealed_verdict``) signs at
    write, so a verdict file that carries no valid seal was written by
    someone else — a worker-forged ruling is refused (None + ONE loud
    warn). Unarmed the doc passes unchanged."""
    p = Path(ws) / verdict_rel(step_id)
    doc = _load_json(p) if p.is_file() else None
    if doc is None:
        return None
    if not _seal.armed():
        return doc
    ok, why = _seal.verify_row(doc)
    if ok:
        return doc
    warn("rlvr.settlement_gate.load_verdict",
         f"{verdict_rel(step_id)} refused: not a harness-written verdict "
         f"({why}) — nothing settles from a worker-writable file; the "
         f"ruling must land through the sanctioned writer")
    return None


def pending_rulings(ws) -> list[dict]:
    """Parked informed inputs the settler has NOT ruled on yet — the
    dispatch read face (the loop dispatches kunglao-settler for these).
    ``{"claim", "step_id", "path"}`` per entry. Per-file cage: ANY
    unreadable doc is ONE warn and is skipped."""
    ws = Path(ws)
    runs = ws / "runs"
    if not runs.is_dir():
        return []
    out: list[dict] = []
    for p in sorted(runs.glob("settlement-input-*.json")):
        step = p.stem.removeprefix("settlement-input-")
        try:
            doc = load_input(ws, step)
            if doc is None:
                warn("rlvr.settlement_gate.pending",
                     f"unparseable parked input {p.name} — skipped")
                continue
            if load_verdict(ws, step) is not None:
                continue
            out.append({"claim": str(doc.get("claim") or ""),
                        "step_id": str(doc.get("step_id") or step),
                        "path": p.relative_to(ws).as_posix()})
        except (OSError, ValueError, KeyError, TypeError,
                AttributeError, RecursionError) as exc:
            warn("rlvr.settlement_gate.pending",
                 f"{p.name}: {type(exc).__name__}: {exc} — skipped")
    return out


# ------------------------------------------------ the sanctioned writer

def write_sealed_verdict(ws, step_id, doc) -> dict:
    """THE SANCTIONED VERDICT WRITER — the face that turns a settler
    ruling into the canonical verdict file (the harness channel; the
    CLI books nothing — only ``settle`` does). The doc rides
    stdin-shaped caller input, so the landing wall is strict: a JSON
    mapping with the ``settlement-verdict/1`` stamp, a claim field, a
    non-empty grader identity, and a step_id field matching the parked
    step. Any caller-supplied ``seal`` block is dropped — the harness
    seal is minted HERE. The IDENTITY SEMANTICS are the gate's, not the
    writer's: a ruling books only when ``settle`` verifies the
    ``settler:<id>`` against the environment's launch records. The write
    is atomic (tmp + replace). Raises ValueError on any wall miss — the
    caller refuses loudly."""
    ws = Path(ws)
    rel = verdict_rel(step_id)  # also the step-safety gate
    step = _safe_step(step_id)
    if not isinstance(doc, dict):
        raise ValueError("verdict doc must be a JSON mapping")
    if str(doc.get("schema") or "") != VERDICT_SCHEMA:
        raise ValueError(
            f"verdict doc schema must be {VERDICT_SCHEMA!r}, got "
            f"{str(doc.get('schema') or '')!r}")
    if not str(doc.get("claim") or "").strip():
        raise ValueError("verdict doc carries no claim")
    parked = load_input(ws, step)
    if parked is not None \
            and str(parked.get("claim") or "") != str(doc.get("claim")):
        raise ValueError(
            f"verdict doc claim {str(doc.get('claim'))!r} does not "
            f"match the parked claim {str(parked.get('claim'))!r}")
    if str(doc.get("step_id") or "").strip() != step:
        raise ValueError(
            f"verdict doc step_id {str(doc.get('step_id') or '')!r} does "
            f"not match the parked step {step!r}")
    if not str(doc.get("identity") or "").strip():
        raise ValueError(
            "verdict doc carries no grader identity — nothing settles "
            "from an anonymous ruling")
    body = {k: v for k, v in doc.items() if k != "seal"}
    sealed = _seal.sign_row(body)
    blob = json.dumps(sealed, ensure_ascii=False, sort_keys=True) + "\n"
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(blob, encoding="utf-8")
    tmp.replace(p)
    return {"path": rel, "sealed": bool(sealed.get("seal")),
            "doc": sealed}


# ------------------------------------------------------- the sha recheck

def _sha_recheck(ws: Path, input_doc: dict) -> str | None:
    """Every listed artifact's CURRENT bytes must still hash to the
    pinned sha256 — settle over exactly what was blinded. None = ok,
    else the drift reason."""
    from _common import sha256_file
    for a in (input_doc.get("artifacts") or []):
        rel = str((a or {}).get("path") or "")
        want = str((a or {}).get("sha256") or "")
        p = ws / rel
        if not want:
            return f"sha-drift: {rel} carries no pinned sha256"
        if not p.is_file():
            return f"sha-drift: {rel} vanished after the park"
        if sha256_file(p) != want:
            return (f"sha-drift: {rel} changed after the ruling was "
                    f"pinned — settling over unseen bytes would "
                    f"fabricate credit")
    return None


# ------------------------------------------------------- the claim mint

def _claim_status(ws: Path, claim: str) -> str:
    """The claim's CURRENT register status ("" when absent)."""
    for row in (_yaml_doc(ws / REGISTER_REL).get("claims") or []):
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return str(row.get("status") or "").strip().upper()
    return ""


def _claim_transition(ws, claim: str, identity: str, *, settled: bool,
                      oracle_verdict: str, verification: str) -> dict:
    """The claim mint — rides claims_store.apply, never around it.
    pass -> settle_proven (the store refuses without a PASSED
    verification record); fail -> settle_refuted; no decisive oracle
    verdict -> no mint (the credit still settles). The mint's actor is
    the verified ``settler:<id>``. Never raises."""
    event = _MINT_EVENTS.get(str(oracle_verdict or "").strip().lower())
    if not settled or not event:
        return {"ok": False, "from": None, "to": None, "event": event or "",
                "reason": "" if settled else "settlement refused — no mint"}
    target = {"settle_proven": "PROVEN", "settle_refuted": "REFUTED"}.get(event)
    if target and _claim_status(ws, claim) == target:
        return {"ok": True, "from": target, "to": target, "event": event,
                "reason": "already-applied"}
    if event == "settle_proven" and not verification:
        return {"ok": False, "from": None, "to": None, "event": event,
                "reason": "settlement-without-verification: no canonical "
                          "verification record exists — the mint is "
                          "refused (fail-closed)"}
    try:
        import claims_store as _cs  # noqa: PLC0415 — lazy sibling
        res = _cs.apply(ws, claim, event, actor=f"settler:{identity}",
                        evidence=f"informed-settlement {GATE_ROW_SCHEMA}",
                        verification=str(verification or ""),
                        verification_ts=None)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError, yaml.YAMLError,
            RecursionError) as exc:  # fail-closed, never a raise
        warn("rlvr.settlement_gate.claim_transition",
             f"{claim}: {type(exc).__name__}: {exc}")
        return {"ok": False, "from": None, "to": None, "event": event,
                "reason": f"claims_store fault {type(exc).__name__}: {exc}"}
    return {"ok": bool(res.ok), "from": res.from_status, "to": res.to_status,
            "event": event, "reason": res.reason}


# ------------------------------------------------------------ the gate row

def _gate_row(ws, *, claim: str, step_id: str, identity: str,
              input_path: str, verdict_path: str, res: dict, mint: dict,
              oracle_verdict: str, artifacts: int, priced: dict | None,
              now) -> None:
    """The liveness fingerprint row: ONE settlement-gate/1 row per
    settlement EVENT, carrying the VERIFIED settler identity. Fail-open
    telemetry."""
    ts = (now or _now_dt()).strftime(_TS_FMT)
    row = {"schema": GATE_ROW_SCHEMA, "ts": ts, "claim": str(claim),
           "step_id": str(step_id), "identity": str(identity),
           "input_path": input_path, "verdict_path": verdict_path,
           "artifacts": int(artifacts),
           "settled": bool(res.get("settled")),
           "reason": str(res.get("reason") or ""),
           "oracle_verdict": str(oracle_verdict or ""),
           "claim_event": str(mint.get("event") or ""),
           "claim_transition": {"ok": bool(mint.get("ok")),
                                "from": mint.get("from"),
                                "to": mint.get("to"),
                                "reason": str(mint.get("reason") or "")}}
    if priced:
        row["priced"] = priced
    # the reward-regime stamp: every settlement row records the rubric
    # version in force (a later revision never re-opens a recorded
    # settlement)
    try:
        from rlvr import rubric as _rubric  # noqa: PLC0415 — lazy
        row["rubric_version"] = _rubric.current_version(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # the row still lands
        warn("rlvr.settlement_gate.rubric_stamp",
             f"{claim}: {type(exc).__name__}: {exc}")
        row["rubric_version"] = None
    if _gate_row_seen(ws, claim, step_id, row):
        return
    if not cl.append(ws, "settlement", row):
        warn("rlvr.settlement_gate", "gate row not appended (loud)")


def _gate_row_seen(ws: Path, claim: str, step_id: str, row: dict) -> bool:
    """Deterministic dedupe: the SAME event (same docs, same outcome,
    same mint, same pricing) appends once; a changed outcome is a new
    row. Content-hash dedupe, never a clock compare."""
    digest = hashlib.sha256(json.dumps(
        row, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    row["digest"] = digest
    try:
        for prior in cl.read(ws, "settlement"):
            if (str(prior.get("schema") or "") != GATE_ROW_SCHEMA
                    or str(prior.get("claim") or "") != claim
                    or str(prior.get("step_id") or "") != step_id):
                continue
            if str(prior.get("digest") or "") == digest:
                return True
        return False
    except (OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # an unreadable ledger appends
        warn("rlvr.settlement_gate.row_seen",
             f"{claim}: {type(exc).__name__}: {exc}")
        return False


# ------------------------------------------------- the step pricing face

def priced_steps(ws, claim: str) -> set[str]:
    """The step ids this claim's settle face ALREADY priced (one q-cell
    row per step, ever — a replay books once)."""
    try:
        from rlvr import learning_seal as _lseal
        rows = _lseal.trusted_rows(
            cl.read(ws, "experience", schema_prefix="q-cell-obs"),
            op="rlvr.settlement_gate.priced_steps")
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.priced_steps",
             f"{claim}: {type(exc).__name__}: {exc}")
        return set()
    out: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("claim") or "") != str(claim or ""):
            continue
        if str(row.get("credit_kind") or "") \
                != "step_reward":  # q_cells.CREDIT_KIND_STEP_REWARD
            continue  # a dispatch observation row carries a dispatch_id too
        sid = str(row.get("dispatch_id") or "")
        if sid:
            out.add(sid)
    return out


def _verification_floor(ws, claim: str, verification: str | None,
                        credit: float) -> float:
    """The completion the pricing reads: the settler's credit, floored
    at ZERO when the canonical record's verdict word is a FAIL word (a
    failed step never banks positive credit — the low-return quadrant).
    An unreadable record never moves the credit."""
    try:
        import verifier_integrity as _vi
        if verification:
            _p, word, _d = _vi.resolve_verification(Path(ws), claim,
                                                    str(verification))
        else:
            word = ""
            for cand in _vi.canonical_records(claim):
                if (Path(ws) / cand).is_file():
                    _p, word, _d = _vi.resolve_verification(
                        Path(ws), claim, cand)
                    break
        if word in _vi.FAIL_VERDICTS:
            return 0.0
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.price",
             f"{claim}: {type(exc).__name__}: {exc}")
    return credit


def _dispatch_arm_key(ws, claim: str) -> str:
    """The effective arm the claim's latest dispatch observation recorded
    (the sampled route dims included); "" when absent. The priced step
    row folds THAT arm — the posterior is keyed by the executed arm."""
    try:
        from rlvr import q_cells as _qc  # noqa: PLC0415 — lazy sibling
        rows = [r for r in _qc.dispatch_rows(ws)
                if str(r.get("claim") or "") == str(claim or "")
                and str(r.get("action_type") or "dispatch") == "dispatch"
                and str(r.get("arm_key") or "").strip()]
        return str(rows[-1].get("arm_key")) if rows else ""
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.arm_key",
             f"{claim}: {type(exc).__name__}: {exc}")
        return ""


def price_step(ws, *, claim, step_id, credit, cost_tokens=0.0,
               cost_seconds=0.0, family="", tier=None,
               verification=None) -> dict:
    """THE step pricing face — the reward computed ONCE per step through
    ``reward_signal.compute_reward`` (the cost-quadrant rule) and banked
    as one ``q-cell-obs`` row via ``q_cells.observe_step_reward``.

    A FAILED verification never banks positive credit: the canonical
    record's FAIL verdict word floors the completion at zero, so the
    step settles into the low-return quadrant (r = -cost_term). A replay
    (the step already priced) appends nothing and reports ``duplicate``.
    Fail fast at the boundary (a malformed credit is a caller bug);
    fail-open on the append (the recording face never breaks the
    settle)."""
    from rlvr import q_cells as _qc
    from rlvr import reward_signal as _rs
    from rlvr.state import scenario_signature

    completion = _verification_floor(ws, str(claim), verification,
                                     float(credit))
    r_step = _rs.compute_reward(completion, 0.0, float(cost_tokens),
                                float(cost_seconds))
    sig = scenario_signature(ws)
    arm = _dispatch_arm_key(ws, claim)
    if not arm:
        from rlvr.settlement_feed import effective_arm_dims
        ctx_recipe, verif, real_tier, _def = effective_arm_dims({}, tier)
        arm = _qc.arm_key(str(family or "unknown"), ctx_recipe, verif,
                          real_tier)
    row = _qc.observe_step_reward(
        ws, sig, arm, r_step, round(float(cost_tokens)
                                    / _rs.COST_TOKENS_NORM
                                    + float(cost_seconds)
                                    / _rs.COST_SECONDS_NORM, 6),
        dispatch_id=str(step_id), claim=str(claim), agent="kunglao-worker")
    return {"step_id": str(step_id), "signature_hash": sig, "arm_key": arm,
            "r_step": r_step, "completion": completion,
            "credit": credit, "cost_tokens": float(cost_tokens),
            "cost_seconds": float(cost_seconds),
            "appended": bool(row.get("appended"))}


# ----------------------------------------------------- THE ENTRANCE

def _load_pair(ws, step_id) -> tuple:
    """(input_doc, verdict_doc, refusal, input_path, verdict_path,
    n_artifacts): the docs or the refusal naming the missing one — the
    load face of the entrance."""
    try:
        input_path = input_rel(step_id)
        verdict_path = verdict_rel(step_id)
    except ValueError as exc:
        return None, None, {"settled": False, "reason": str(exc)}, "", "", 0
    input_doc = load_input(ws, step_id)
    if input_doc is None:
        return (None, None,
                {"settled": False, "reason": f"input: {input_path} is "
                 f"missing or unparseable — nothing settles"},
                input_path, verdict_path, 0)
    verdict_doc = load_verdict(ws, step_id)
    if verdict_doc is None:
        return (None, None,
                {"settled": False, "reason": f"verdict: {verdict_path} is "
                 f"missing or unparseable — nothing settles"},
                input_path, verdict_path, 0)
    n_arts = len(input_doc.get("artifacts") or [])
    return input_doc, verdict_doc, None, input_path, verdict_path, n_arts


def _resolve_verification_ref(ws, claim: str, input_doc: dict) -> str:
    """The verification reference for the mint: the doc's pinned record,
    else a fresh canonical scan (a record that landed after the park —
    the mint needs one, fail-closed)."""
    verification = str((input_doc.get("verification") or {}).get("path")
                       or "")
    if verification:
        return verification
    try:
        import verifier_integrity as _vi
        for cand in _vi.canonical_records(str(claim)):
            if (ws / cand).is_file():
                return cand
    except ImportError as exc:
        warn("rlvr.settlement_gate.verification",
             f"{claim}: {type(exc).__name__}: {exc}")
    return ""


def _step_credit_of(res: dict, step_id: str):
    """The ruling's credit bound to this step (an action match first,
    the trajectory fallback second); None when nothing binds."""
    actions = (res.get("settlement") or {}).get("trajectory_actions")
    if isinstance(actions, list):
        for action in actions:
            if isinstance(action, dict) \
                    and str(action.get("action_id") or "") == str(step_id):
                return action.get("credit")
    return (res.get("settlement") or {}).get("verifier_credit")


def _price_or_skip(ws, claim, step_id, res, *, family, tier, cost_tokens,
                   cost_seconds, verification) -> dict:
    """The step priced ONCE (a settled ruling only; the priced-steps
    dedupe refuses a replay)."""
    if not res.get("settled"):
        return {}
    already = priced_steps(ws, str(claim))
    if str(step_id) in already:
        return {"step_id": str(step_id), "duplicate": True}
    credit = _step_credit_of(res, str(step_id))
    if not isinstance(credit, (int, float)) or isinstance(credit, bool):
        return {"step_id": str(step_id), "duplicate": False,
                "appended": False, "reason": "no credit bound to the step"}
    priced = price_step(ws, claim=str(claim), step_id=str(step_id),
                        credit=credit, cost_tokens=cost_tokens,
                        cost_seconds=cost_seconds, family=str(family or ""),
                        tier=tier, verification=verification)
    res["steps"] = [priced]
    return priced


def _doc_guards(ws, claim, step_id, input_doc, verdict_doc):
    """The trust wall in settle order: the identity gate, the doc gate,
    the claim/step binding, and the sha recheck. Returns
    ``(identity, None)`` on a pass, ``("", reason)`` on the first miss."""
    ok, why = verified_settler_identity(
        ws, claim, str(verdict_doc.get("identity") or "").strip())
    if not ok:
        return "", why
    identity = str(verdict_doc.get("identity") or "").strip() \
        [len(IDENTITY_PREFIX):].strip()
    gate = scorer.check_input(input_doc)
    if not gate["ok"]:
        return "", gate["reason"]
    if str(verdict_doc.get("claim") or "") != str(claim):
        return ("", f"claim: the ruling names "
                    f"{str(verdict_doc.get('claim'))!r}, not "
                    f"{str(claim)!r}")
    if str(verdict_doc.get("step_id") or "") != str(step_id):
        return ("", f"step: the ruling names "
                    f"{str(verdict_doc.get('step_id'))!r}, not "
                    f"{str(step_id)!r}")
    drift = _sha_recheck(ws, input_doc)
    if drift:
        return "", drift
    return identity, None


def _a1_claim_leg(ws, claim: str, status_word: str) -> dict | None:
    """The claim-level A1 leg on a terminal mint: the episode reward +
    the pool episode (settle_claim_reward's own claim+kind+regime dedupe
    keeps a replay byte-identical). Fail-open telemetry."""
    try:
        from rlvr import reward_signal as _rs
        return _rs.settle_claim_reward(ws, claim, status=status_word)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.a1",
             f"{claim}: {type(exc).__name__}: {exc}")
        return None


def _apply(ws, claim, step_id, verdict_doc, input_doc, verdict_word,
           has_reproducible_evidence, identity, verification, now_dt) -> dict:
    """The deterministic stack: the claim-grained rollout anchor, the
    validator stack, and the claim mint through claims_store.apply."""
    rollout_id = f"task/{claim}"
    try:
        from rlvr import ledger as rl  # noqa: PLC0415 — lazy sibling
        if rl.fold(ws, rollout_id) is None:
            rl.record(ws, kind="task", anchor=str(claim), signals=[],
                      rollout_id=rollout_id,
                      ts=now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.rollout",
             f"{rollout_id}: {type(exc).__name__}: {exc}")
    res = scorer.apply_ruling(
        ws, rollout_id, verdict_doc, input_doc=input_doc,
        oracle_verdict=verdict_word,
        has_reproducible_evidence=bool(has_reproducible_evidence),
        claim=str(claim), now=now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
    mint = _claim_transition(ws, str(claim), identity, settled=bool(
        res.get("settled") or res.get("duplicate")),
        oracle_verdict=verdict_word, verification=verification)
    res["claim_transition"] = mint
    if mint.get("ok") and str(mint.get("to") or "") in (
            "PROVEN", "VERIFIED", "NEGATIVE", "REFUTED"):
        res["a1_reward"] = _a1_claim_leg(ws, str(claim),
                                         str(mint.get("to") or ""))
        res["skill_disposition"] = _skill_claim_leg(
            ws, str(claim), str(mint.get("to") or ""))
    return res


def _skill_claim_leg(ws, claim: str, status_word: str) -> dict | None:
    """The claim-level skill disposition on a terminal mint: attribute
    the pending skill uses from the settled outcome and run the
    failed-use demotion sweep (the settle wire's own face; fail-open
    telemetry, idempotent)."""
    try:
        from rlvr import skill_store as _ss
        return _ss.settle_claim_skills(ws, claim, status_word)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.settlement_gate.skill",
             f"{claim}: {type(exc).__name__}: {exc}")
        return None


def settle(ws, claim, *, step_id, oracle_verdict: str | None = None,
           has_reproducible_evidence: bool = False, family: str = "",
           tier=None, cost_tokens: float = 0.0, cost_seconds: float = 0.0,
           now=None) -> dict:
    """THE settlement entrance (issue 1279): everything books here or
    nowhere — the identity gate, the doc loads, the sha recheck, the
    deterministic validator stack, the claim mint, the gate row, and
    the step priced ONCE. ``oracle_verdict`` (pass/fail, "" = no
    decisive face) drives the mint. Never raises on contract
    violations; the receipt carries ``steps`` + ``claim_transition``."""
    ws = Path(ws)
    now_dt = now or _now_dt()
    n_arts = 0
    input_doc, verdict_doc, refusal, input_path, verdict_path, n_arts = \
        _load_pair(ws, step_id)
    if refusal is not None:
        return refusal

    def _refuse(reason: str) -> dict:
        _gate_row(ws, claim=str(claim), step_id=str(step_id),
                  identity=str(verdict_doc.get("identity") or ""),
                  input_path=input_path, verdict_path=verdict_path,
                  res={"settled": False, "reason": reason},
                  mint={"ok": False, "reason": reason},
                  oracle_verdict=str(oracle_verdict or ""),
                  artifacts=n_arts, priced=None, now=now_dt)
        return {"settled": False, "reason": reason}

    identity, guard_reason = _doc_guards(ws, claim, step_id, input_doc,
                                         verdict_doc)
    if guard_reason is not None:
        return _refuse(guard_reason)
    verification = _resolve_verification_ref(ws, str(claim), input_doc)
    verdict_word = str(oracle_verdict) if oracle_verdict is not None else ""
    res = _apply(ws, claim, step_id, verdict_doc, input_doc, verdict_word,
                 has_reproducible_evidence, identity, verification, now_dt)
    priced = _price_or_skip(ws, str(claim), str(step_id), res, family=family,
                            tier=tier, cost_tokens=cost_tokens,
                            cost_seconds=cost_seconds,
                            verification=verification)
    _gate_row(ws, claim=str(claim), step_id=str(step_id),
              identity=str(verdict_doc.get("identity") or ""),
              input_path=input_path, verdict_path=verdict_path, res=res,
              mint=res.get("claim_transition") or {},
              oracle_verdict=verdict_word, artifacts=n_arts,
              priced=priced or None, now=now_dt)
    return res


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
