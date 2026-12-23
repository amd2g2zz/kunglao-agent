#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/judge_bonus.py — the script-primary reward + judge capped bonus.

The reward paradigm: mechanically verifiable progress pays through the
script faces (the value ladder, the step credit, the rails — untouched).
The LLM judge pays an EXTRA bonus only, and the bonus is CAPPED,
NON-NEGATIVE, and mechanically fenced:

  delta      information increment vs the already-banked evidence set.
             The mechanical dedup: evidence ids an earlier settlement
             recorded (or a banked bonus already paid for) force the
             bonus to 0 — repeating a known conclusion earns nothing.
  direction  the doc names what undecided question/stage the new
             evidence advances; the judge reads the mission context
             (the claim register summary + the situation stream) to
             decide it — the machine never judges direction.
  truth      the citation wall applies to the bonus verdict too: every
             evidence_ref must resolve to an existing fact/claim id in
             the workspace, else the WHOLE doc refuses (fail-closed,
             nothing banks, nothing emits). Banked rows ride the same
             seal the learner already refuses forged rows with.
  oracle     the bonus NEVER touches the terminal anchor: it banks as a
             dense mid-rollout observation that JOINS the residual
             operand, so the claim-terminal calibration still lands the
             cumulative mass exactly on the oracle-anchored ladder
             value. Bonus inside the cap cannot push the terminal past
             the oracle lock.

The judge never punishes. Zero bonus is the structural penalty;
negative signals stay script-owned (the rails, the clawback). The
retired fixed anchors survive only as floor/ceiling RUBRIC INPUTS
echoed through the doc — they never move the grade.

Saturation: N consecutive zero-Δ gradings on one claim emit ONE
``judge-bonus-saturated/1`` signal row into the telemetry family — the
growth loop's mint-claim trigger. The machine emits the signal only;
it never mints a claim itself.

Cost contract: exactly ONE frozen-model call per grading (the
playbook_distill executor precedent: the bench ``claude -p`` seam,
stub-injectable for tests, mechanical gate on the output, fail-closed —
any executor/parse/validation fault banks nothing and warns once on
stderr). The judge acts in its own agent context, distinct from the
worker's (maker-checker): the identity rides every grading row and the
banked credit row's reason column.

stdlib + yaml (the claim-register read face).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Callable

import yaml  # module-level: the except tuple must stay evaluable

if __package__ in (None, ""):
    # direct-path execution: the package parent (scripts/) is NOT on
    # sys.path (path[0] is scripts/rlvr/) — insert it before the sibling
    # imports (the q_cells direct-execution pattern)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rlvr import consolidated_ledger as cl  # noqa: E402
from rlvr import learning_seal as _seal  # noqa: E402
from rlvr import q_cells as qc  # noqa: E402
from rlvr import scalar  # noqa: E402
from rlvr import state as _state  # noqa: E402

#: the bonus verdict doc's schema stamp
BONUS_DOC_SCHEMA = "judge-bonus-verdict/1"

#: every valid grading records one telemetry row (the saturation
#: detector's only state — the log is the counter)
GRADING_SCHEMA = "judge-bonus-grading/1"

#: the saturation signal (the growth loop's mint-claim trigger)
SATURATED_SCHEMA = "judge-bonus-saturated/1"

#: the per-claim bonus budget. Precedent (named, not invented): the
#: round-credit value ladder's own FULL-credit face — scalar.ROUND_
#: CREDIT_FULL, the strongest single credit the script side pays. The
#: judge's total extra credit over one claim can therefore never exceed
#: what the script already pays for one fully-cited artifact. The
#: oracle lock does not depend on this number: the residual calibration
#: claws back every banked bonus, so the terminal lands on the ladder
#: value whatever the budget is.
JUDGE_BONUS_BUDGET: float = float(scalar.ROUND_CREDIT_FULL)

#: zero-Δ rounds that trip the saturated signal. Named precedent: the
#: superseding ruling's worked example — three consecutive rounds of
#: repeated verdicts (GRPC-判定 shape) read as no new information, and
#: the growth loop should mint a fresh claim instead.
SATURATION_ROUNDS = 3

#: the judge call's wall cap (a hang is an infra fault -> fail-closed)
JUDGE_WALL_CAP_S = 600.0

#: how many recent situation rows ride the prompt (documented policy
#: constant, the state.py precedent — mission context, not a fitted
#: parameter)
SITUATION_WINDOW = 20

#: the default rubric anchors: the retired fixed-credit anchors demoted
#: to floor/ceiling INPUTS for the judge's rubric — never the grade
RUBRIC_FLOOR_DEFAULT = 0.0
RUBRIC_CEILING_DEFAULT = 1.0

#: the doc fields the validator demands (fixed set — the dispatch-reject
#: shape-stability posture)
REQUIRED_DOC_FIELDS = ("schema", "claim", "judge", "evidence_refs",
                       "delta_claim", "direction_target", "proposed_bonus",
                       "rubric_floor", "rubric_ceiling")

Executor = Callable[[str], str]


class JudgeExecutorError(RuntimeError):
    """The default executor's fault shape (rc != 0 / spawn failure)."""


def _warn(reason: str) -> None:
    """The loud stderr warn — the fail-closed face is SILENT nowhere."""
    try:
        from kunglao_log import warn  # noqa: PLC0415 — lazy, keeps the
        # module import-light under `import rlvr` (the playbook_distill
        # posture: kunglao_log stays out until needed)
        warn("rlvr.judge_bonus", reason)
    except Exception:  # noqa: BLE001 — the warn must never become the crash
        # the fail-open fallback: kunglao_log itself failed, so raw stderr
        # is the last resort (the logging-arch skip-set exempts fail-open)
        print(f"[kunglao-agent] judge_bonus WARN (fail-open): {reason}",
              file=sys.stderr)


# ---- the default executor (the bench convention, mirrored) -----------------
def default_executor(prompt: str) -> str:
    """The real seam: `claude -p` print mode (the playbook_distill
    executor pattern — never --dangerously-skip-permissions; a pure
    text call needs no permission mode). Tests inject a stub instead."""
    try:
        proc = subprocess.run(
            ["claude", "-p", prompt],
            timeout=JUDGE_WALL_CAP_S, capture_output=True, text=True,
            check=False, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        raise JudgeExecutorError(
            f"judge-call-timeout cap={JUDGE_WALL_CAP_S:.0f}s") from exc
    except OSError as exc:
        raise JudgeExecutorError(f"judge-call-spawn-failed: {exc}") from exc
    if proc.returncode != 0:
        raise JudgeExecutorError(
            f"judge-call rc={proc.returncode}: {(proc.stderr or '')[-300:]}")
    return proc.stdout


# ---- the workspace read faces (mechanical anchors) -------------------------
def bonus_resolvable_ids(ws) -> set[str]:
    """The citation registry: every id a bonus doc may legitimately cite
    — the workspace's fact ids (facts/*.md frontmatter, the scalar
    single source) plus the claim register's claim ids. Tolerant read:
    a missing register contributes nothing."""
    ws = Path(ws)
    ids = {str(a["id"]) for a in scalar.fact_artifacts(ws) if a.get("id")}
    try:
        reg = (yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8"))
            or {}).get("claims") or []
        ids |= {str(c.get("id")) for c in reg
                if isinstance(c, dict) and c.get("id")}
    except (OSError, ValueError) as exc:
        # the tolerant read degrades to no register ids — but never
        # silently: one rate-limited trace names the degraded face
        # (the silent-handler discipline: no bare swallow, no pass)
        _warn(f"claim register read degraded to empty: "
              f"{type(exc).__name__}: {exc}")
    except (yaml.YAMLError, RecursionError, AttributeError,
            TypeError) as exc:  # malformed register shape — still loud
        _warn(f"claim register read failed: {type(exc).__name__}: {exc}")
    return ids


def credited_evidence_ids(ws, claim: str) -> set[str]:
    """The already-banked evidence set the novelty dedup reads:
    every fact id an earlier graded settlement credited, plus the
    evidence ids of THIS claim's BANKED bonus gradings (a bonus already
    paid for a citation is never paid again; unpaid zero-Δ rounds do
    not poison the set). The settlement read follows the writer's
    shape — ledger.settle nests the settlement block under the row's
    ``settlement`` key (the rl.fold convention: settlement from the
    last row carrying a non-null settlement), and ``credited`` lives
    inside that block."""
    credited: set[str] = set()
    for row in cl.read(ws, "settlement"):
        doc = row.get("settlement") if isinstance(row, dict) else None
        if not isinstance(doc, dict):
            continue
        for ref in doc.get("credited") or []:
            if isinstance(ref, str):
                credited.add(ref)
    for row in cl.read(ws, "telemetry", schema_prefix=GRADING_SCHEMA):
        if not isinstance(row, dict) \
                or str(row.get("claim") or "") != str(claim) \
                or not bool(row.get("banked")):
            continue
        for ref in row.get("evidence_refs") or []:
            if isinstance(ref, str):
                credited.add(ref)
    return credited


def _judge_bonus_rows(ws, claim: str, dispatch_id: str) -> list[dict]:
    """This claim's banked bonus rows, seal-filtered (a forged row never
    counts toward the budget) — the same read posture the residual
    operand uses."""
    did = str(dispatch_id or "")
    out: list[dict] = []
    for row in _seal.trusted_rows(qc.JSONLQStore(ws).observations(),
                                  op="rlvr.judge_bonus.budget"):
        if not isinstance(row, dict) \
                or str(row.get("credit_kind") or "") \
                != qc.CREDIT_KIND_JUDGE_BONUS:
            continue
        if not (str(row.get("claim") or "") == str(claim)
                or (did and str(row.get("dispatch_id") or "") == did)):
            continue
        out.append(row)
    return out


def bonus_banked_total(ws, claim: str, dispatch_id: str) -> float:
    """The claim's already-banked bonus (the budget's spent side).
    Unreadable log -> 0.0? NO — an unreadable read is not an empty one:
    the caller treats None as skip (fail-closed posture; banking a bonus
    against a fabricated zero read could double-spend)."""
    total = 0.0
    for row in _judge_bonus_rows(ws, claim, dispatch_id):
        c = row.get("credit")
        if isinstance(c, bool) or not isinstance(c, (int, float)):
            continue
        total += float(c)
    return round(total, 6)


# ---- the prompt (mission context, deterministic) ---------------------------
def collect_context(ws, claim: str) -> dict:
    """The judge's mission context: the claim's register summary (the
    direction face's anchor) and the situation stream's tail (the
    ruling: the judge reads the situation stream / claim register
    summary). Deterministic: register row verbatim, situation rows in
    file order, capped. Missing faces contribute nothing."""
    ws = Path(ws)
    summary = None
    try:
        import yaml  # noqa: PLC0415 — lazy
        reg = (yaml.safe_load(
            (ws / "claim-register.yaml").read_text(encoding="utf-8"))
            or {}).get("claims") or []
        for c in reg:
            if isinstance(c, dict) and str(c.get("id")) == str(claim):
                summary = c
                break
    except (OSError, ValueError):
        summary = None
    situations = [{"trigger": r.get("trigger"), "tick": r.get("tick")}
                  for r in _state.read_situations(ws)[-SITUATION_WINDOW:]]
    return {"claim": summary, "situations": situations}


def build_prompt(claim: str, judge: str, context: dict,
                 registry: set[str], budget_remaining: float,
                 rubric_floor: float, rubric_ceiling: float) -> str:
    """The judge prompt: the mission context, the citable registry, the
    remaining budget, the rubric anchors (inputs — the retired fixed
    anchors demoted to floor/ceiling), and the output contract."""
    ctx = json.dumps(context, ensure_ascii=False, sort_keys=True)
    reg = ", ".join(sorted(registry)) or "(none)"
    return (
        "You are the independent judge grading whether a step produced "
        "NEW information worth an extra bonus. Script credit already "
        "paid for mechanically verifiable progress; you may propose an "
        "EXTRA bonus ONLY for evidence that is genuinely novel AND "
        "advances an undecided question or stage. You never punish: "
        "propose 0 when in doubt. Repeating an already-recorded "
        "conclusion is worth 0.\n\n"
        f"CLAIM (register summary): {ctx}\n\n"
        f"CITABLE IDS (cite only these): {reg}\n\n"
        f"REMAINING BONUS BUDGET for this claim: {budget_remaining:.6f} "
        f"(hard cap — propose at most this)\n"
        f"RUBRIC ANCHORS (inputs only, they do not bind the grade): "
        f"floor={rubric_floor:.3f} ceiling={rubric_ceiling:.3f}\n\n"
        "OUTPUT CONTRACT — return ONLY a JSON object (no prose, no code "
        "fences), exactly these fields:\n"
        '{"schema": "%s", "claim": "<the claim id>", '
        '"judge": "<your identity>", '
        '"evidence_refs": ["<id from CITABLE IDS>"], '
        '"delta_claim": "<what NEW information the evidence adds>", '
        '"direction_target": "<the undecided question/stage it '
        'advances>", "proposed_bonus": <number in [0, budget]>, '
        '"rubric_floor": <echo>, "rubric_ceiling": <echo>}\n'
        "Rules: cite at least one real id; a citation already recorded "
        "by an earlier settlement earns 0 regardless of what you "
        "propose; the anchors are echoed verbatim."
        % BONUS_DOC_SCHEMA)


def parse_bonus_doc(text: str) -> dict:
    """The model output -> a bonus doc. Raises ValueError on anything
    that is not a JSON object (the caller fails closed)."""
    raw = str(text or "").strip()
    if raw.startswith("```"):  # tolerate one fenced block
        raw = raw.strip("`")
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("bonus doc is not a JSON object")
    return doc


# ---- the mechanical gate (judge proposes, arithmetic disposes) -------------
def _is_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool))


def _shape_errors(doc) -> tuple[list[str], list[str]]:
    """The shape pass: (errors, deduped citation refs). Field presence,
    typing and the non-empty unique citation list — the walls the
    caller layers the resolution pass onto."""
    errors: list[str] = []
    for field in REQUIRED_DOC_FIELDS:
        if field not in doc:
            errors.append(f"bonus doc: missing field {field}")
    refs: list[str] = []
    refs_raw = doc.get("evidence_refs")
    if not isinstance(refs_raw, list) or not refs_raw:
        errors.append("bonus doc: evidence_refs must be a non-empty list")
    else:
        seen: set[str] = set()
        for ref in refs_raw:
            token = ref.strip() if isinstance(ref, str) else ""
            if not token:
                errors.append("bonus doc: non-string citation entry")
            elif token in seen:
                errors.append(f"bonus doc: duplicate citation {token}")
            else:
                seen.add(token)
                refs.append(token)
    for field in ("claim", "judge", "delta_claim", "direction_target"):
        value = doc.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"bonus doc: {field} must be a non-empty string")
    for field in ("rubric_floor", "rubric_ceiling"):
        if field in doc and not _is_number(doc.get(field)):
            errors.append(f"bonus doc: {field} must be a number")
    if not _is_number(doc.get("proposed_bonus")):
        errors.append("bonus doc: proposed_bonus must be a number")
    return errors, refs


def validate_bonus_doc(doc, *, resolvable_ids: set[str],
                       credited_ids: set[str],
                       budget_remaining: float) -> dict:
    """The deterministic validator over a parsed bonus doc. ok=False
    means nothing banks and nothing emits — the caller MUST refuse the
    WHOLE doc. Pure: same inputs, same output (the judge's judgment is
    sampled; this gate never is). Passes, in order:

      shape     every required field present and typed; evidence_refs a
                non-empty list of non-empty strings (a grading without
                citations is F-class noise: refused, loud, no bank);
      citation  every evidence_ref resolves in ``resolvable_ids`` — one
                uncitable id refuses the whole doc (fail-closed);
      novelty   ids already in ``credited_ids`` are known conclusions;
                zero novel refs forces bonus 0 (the structural
                penalty); novel refs keep the proposal;
      cap+floor the proposal clamps into [0, budget_remaining] — the
                judge never punishes (negative floors to 0) and never
                exceeds the per-claim budget.

    The echoed rubric anchors are validated as present numbers and then
    IGNORED — they are inputs for the judge's rubric, never the grade.
    The oracle anchor is not a parameter here: the bonus never routes
    near the terminal settlement."""
    if not isinstance(doc, dict):
        return {"ok": False, "errors": ["bonus doc: not a mapping"],
                "bonus": 0.0, "clamped": False, "forced_zero": False,
                "novel_refs": [], "proposed": 0.0}
    errors, refs = _shape_errors(doc)
    if refs and any(ref not in resolvable_ids for ref in refs):
        unresolved = [ref for ref in refs if ref not in resolvable_ids]
        errors.append(f"bonus doc: unresolved citations: {unresolved}")
    ok = not errors
    if not ok:
        return {"ok": False, "errors": errors, "bonus": 0.0,
                "clamped": False, "forced_zero": False,
                "novel_refs": [], "proposed": 0.0}
    novel = [ref for ref in refs if ref not in credited_ids]
    clamped = False
    value = float(doc.get("proposed_bonus"))
    if value < 0.0:
        value, clamped = 0.0, True
    ceiling = max(0.0, float(budget_remaining))
    if value > ceiling:
        value, clamped = ceiling, True
    forced_zero = not novel
    if forced_zero:
        value = 0.0
    return {"ok": True, "errors": [], "bonus": round(value, 6),
            "clamped": clamped, "forced_zero": forced_zero,
            "novel_refs": novel, "proposed": float(doc["proposed_bonus"])}


# ---- the saturation detector (stateless — the log is the counter) ----------
def _grading_history(ws, claim: str) -> list[dict]:
    return [row for row
            in cl.read(ws, "telemetry", schema_prefix=GRADING_SCHEMA)
            if isinstance(row, dict)
            and str(row.get("claim") or "") == str(claim)]


def detect_saturation(ws, claim: str, now: str | None = None) -> bool:
    """The saturated signal: SATURATION_ROUNDS consecutive zero-Δ
    gradings on one claim emit ONE ``judge-bonus-saturated/1`` telemetry
    row — the growth loop's mint-claim trigger. Signal ONLY: the
    machine never mints the claim. Idempotent per episode: a saturated
    row stamped at or after the trailing streak's start blocks a second
    emission for the same streak (same-second ties block —
    conservative). A paying grading breaks the streak. Fault rounds
    (executor/parse/validation faults) record no grading row, so they
    neither extend nor break the streak. Fail-open: a failed append
    warns once and returns False."""
    rows = _grading_history(ws, claim)
    streak = 0
    for row in reversed(rows):
        if float(row.get("effective") or 0.0) != 0.0:
            break
        streak += 1
    if streak < SATURATION_ROUNDS:
        return False
    streak_start = str(rows[len(rows) - streak].get("ts") or "")
    for row in cl.read(ws, "telemetry", schema_prefix=SATURATED_SCHEMA):
        if isinstance(row, dict) \
                and str(row.get("claim") or "") == str(claim) \
                and str(row.get("ts") or "") >= streak_start:
            return False  # this episode already signaled
    ts = now or _now_z()
    row = {"schema": SATURATED_SCHEMA, "ts": ts, "claim": str(claim),
           "streak": streak, "trigger": "judge-bonus-saturation"}
    if not cl.append(ws, "telemetry", row):
        _warn(f"saturation signal append failed for {claim!r}")
        return False
    return True


def _now_z() -> str:
    from datetime import datetime, timezone  # noqa: PLC0415 — lazy
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _record_grading_row(ws, claim: str, judge: str,
                        validation: dict, banked: bool,
                        now: str | None) -> None:
    """One telemetry row per VALID grading (the saturation detector's
    only state). Fail-open: a failed append warns once — the grading
    itself stands."""
    row = {"schema": GRADING_SCHEMA, "ts": now or _now_z(),
           "claim": str(claim), "judge": str(judge),
           "evidence_refs": list(validation["novel_refs"]),
           "novel_count": len(validation["novel_refs"]),
           "effective": validation["bonus"],
           "banked": bool(banked)}
    if not cl.append(ws, "telemetry", row):
        _warn(f"grading row append failed for {claim!r}")


# ---- the registered seam ----------------------------------------------------
def grade_bonus(ws, claim: str, dispatch_id: str, *, judge: str,
                executor: Executor | None = None,
                rubric_floor: float = RUBRIC_FLOOR_DEFAULT,
                rubric_ceiling: float = RUBRIC_CEILING_DEFAULT,
                now: str | None = None) -> dict:
    """THE judge grading call: one frozen-model call -> mechanical gate
    -> (bonus > 0) bank through the arm_key join -> saturation check.

    Returns a receipt — ``graded`` (a VALID doc was produced and
    gated), ``banked`` (the bonus landed in the q cell), ``bonus`` (the
    effective value, 0.0 on ANY fault), ``reason`` (machine-readable),
    ``calls`` (model calls spent: 0 or 1 — the cost contract), and
    ``saturated`` (this grading tripped the signal). Fail-closed: any
    executor/parse/validation fault banks nothing, emits nothing, and
    warns once on stderr. The judge identity is required (maker-checker:
    no named judge, no grading)."""
    ws = Path(ws)
    if not str(judge or "").strip():
        return fail_receipt("judge-identity-required")
    if not str(claim or "").strip():
        return fail_receipt("claim-required")
    executor = executor or default_executor
    receipt: dict = {"graded": False, "banked": False, "bonus": 0.0,
                     "reason": "", "calls": 0, "saturated": False}

    def fail(reason: str) -> dict:
        receipt["reason"] = reason
        _warn(f"{claim}: {reason} — no bonus banked")
        return receipt

    registry = bonus_resolvable_ids(ws)
    credited = credited_evidence_ids(ws, str(claim))
    budget_remaining = round(
        JUDGE_BONUS_BUDGET - bonus_banked_total(ws, str(claim),
                                                str(dispatch_id)), 6)
    context = collect_context(ws, str(claim))
    prompt = build_prompt(str(claim), str(judge), context, registry,
                          budget_remaining, float(rubric_floor),
                          float(rubric_ceiling))
    # the cost contract counts the ATTEMPT: a spent-but-faulted call is
    # real money — calls=1 from the moment the executor is invoked
    receipt["calls"] = 1
    try:
        raw = executor(prompt)
    except Exception as exc:  # noqa: BLE001 — the model face fails closed
        return fail(f"executor-fault:{type(exc).__name__}:{str(exc)[:200]}")
    try:
        doc = parse_bonus_doc(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return fail(f"parse-fault:{type(exc).__name__}:{str(exc)[:200]}")
    validation = validate_bonus_doc(doc, resolvable_ids=registry,
                                    credited_ids=credited,
                                    budget_remaining=budget_remaining)
    if not validation["ok"]:
        receipt["reason"] = "invalid-bonus-doc"
        receipt["errors"] = list(validation["errors"])
        return fail("invalid-bonus-doc")
    banked = False
    if validation["bonus"] > 0.0:
        bank = qc.observe_judge_bonus(
            ws, str(dispatch_id), validation["bonus"],
            reason=f"judge-bonus:{judge}")
        banked = bool(bank.get("appended")) and bool(bank.get("matched"))
        if not banked:
            _warn(f"{claim}: bonus {validation['bonus']} not banked "
                  f"(unmatched dispatch — the honest gap)")
    _record_grading_row(ws, str(claim), str(judge), validation, banked, now)
    receipt.update({"graded": True, "banked": banked,
                    "bonus": validation["bonus"], "reason": "ok",
                    "forced_zero": validation["forced_zero"],
                    "novel_refs": list(validation["novel_refs"]),
                    "doc": doc})
    receipt["saturated"] = detect_saturation(ws, str(claim), now)
    return receipt


def fail_receipt(reason: str) -> dict:
    """The identity-boundary refusal shape (no model call spent)."""
    receipt: dict = {"graded": False, "banked": False, "bonus": 0.0,
                     "reason": reason, "calls": 0, "saturated": False}
    _warn(f"{reason} — no grading, no bonus")
    return receipt


def main(argv: list[str] | None = None) -> int:
    """Operator CLI: one judge grading over a claim.
    `python scripts/rlvr/judge_bonus.py <ws> <claim> <dispatch_id> --judge <id>`"""
    import argparse  # noqa: PLC0415 — CLI-only import
    ap = argparse.ArgumentParser(
        prog="judge_bonus.py",
        description="kunglao judge capped-bonus grading (the WP-R7 shape)")
    ap.add_argument("ws", help="the rollout's workspace")
    ap.add_argument("claim", help="the claim id being graded")
    ap.add_argument("dispatch_id", help="the dispatch identity the bonus "
                                        "banks against")
    ap.add_argument("--judge", required=True,
                    help="the judge's identity (maker-checker)")
    ap.add_argument("--json", action="store_true",
                    help="print the receipt on stdout")
    args = ap.parse_args(argv)
    receipt = grade_bonus(args.ws, args.claim, args.dispatch_id,
                          judge=args.judge)
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
