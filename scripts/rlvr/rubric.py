# -*- coding: utf-8 -*-
"""rlvr/rubric.py — the VERSIONED reward rubric + the settler-gated
calibration rails.

The base rubric is the A1 reward's documented interval (the completion /
milestone weights and the cost normalization constants). It is coarse
and reward-hackable by design, so it may only be revised through the
mechanically gated settler path:

  TRIGGERS (any, recorded per settlement): a cheating signature (fact
  mass rising while the reward stays non-positive), a goal downgrade
  (the PQ set or the milestone definition rewritten between
  settlements), and obvious stagnation (reward <= 0 with substantial
  work).

  GATE: the SAME trigger must appear in THREE CONSECUTIVE A1 settlements
  (append order — the three most recent rows), each corroborated by an
  independent redteam record AND settlement evidence whose refs resolve
  through the trust spine. Occasional anomalies never count.

  AUTHOR: ``kunglao-settler`` only (maker/worker identities are
  refused). A revision is an append-only ``rubric-revision/1`` row in
  the consolidated settlement ledger: a versioned delta over the
  documented calibratable constants, the evidence refs, and the gate
  receipt. A per-K-settlement cooldown (K = 3) sits between revisions,
  and every settlement stamps the rubric version in force.

Pure reads everywhere except ``author_revision`` (the one append-only
write). Zero telemetry points: refusals return their reason, never a
silent pass.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from kunglao_log import warn

from rlvr import consolidated_ledger as cl

SCHEMA = "reward-rubric/1"
REVISION_SCHEMA = "rubric-revision/1"

#: the base rubric version and its documented constants (policy values,
#: not fitted: A1 = completion + verified milestones - cost)
BASE_VERSION = 1
BASE_RUBRIC = {
    "version": BASE_VERSION,
    "w_completion": 1.0,
    "w_milestone": 1.0,
    "cost_tokens_norm": 10_000.0,
    "cost_seconds_norm": 3_600.0,
}

#: the ONLY calibratable constants and their documented intervals — a
#: revision may move a weight by at most 50% and a cost normalization
#: within the declared band; everything else is frozen.
CALIBRATABLE = {
    "w_completion": (0.5, 1.5),
    "w_milestone": (0.5, 1.5),
    "cost_tokens_norm": (5_000.0, 20_000.0),
    "cost_seconds_norm": (1_800.0, 7_200.0),
}

#: the settler identity face (the blind settlement grader)
SETTLER_IDENTITY = "kunglao-settler"

#: calibration protocol constants (documented, not fitted)
GATE_CONSECUTIVE = 3
COOLDOWN_SETTLEMENTS = 3

TRIGGER_MASS_UP_REWARD_FLAT = "mass_up_reward_flat"
TRIGGER_GOAL_DOWNGRADE = "goal_downgrade"
TRIGGER_STAGNATION = "stagnation"
TRIGGERS = (TRIGGER_MASS_UP_REWARD_FLAT, TRIGGER_GOAL_DOWNGRADE,
            TRIGGER_STAGNATION)

#: the canonical redteam record (the independent corroboration face)
REDTEAM_REL = "runs/verify-redteam-{claim}.md"


# --------------------------------------------------------------- identities

def is_settler_identity(identity) -> bool:
    """Only the settler may author: the exact identity (optionally a
    ``kunglao-settler:<instance>`` suffix). Every other name — maker,
    worker, judge — is refused."""
    name = str(identity or "").strip()
    return name == SETTLER_IDENTITY or name.startswith(SETTLER_IDENTITY + ":")


# ------------------------------------------------------------- the version

def read_revisions(ws) -> list[dict]:
    """The append-only revision rows (consolidated settlement family),
    append order. Unreadable ledger -> [] (the caller refuses on the
    empty gate, never on a crash)."""
    try:
        return [r for r in cl.read(Path(ws), "settlement",
                                   schema_prefix="rubric-revision")
                if isinstance(r, dict)
                and str(r.get("schema") or "") == REVISION_SCHEMA]
    except (OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rubric.revisions", f"{type(exc).__name__}: {exc}")
        return []


def current(ws) -> dict:
    """The rubric in force: the base constants plus every applied
    revision delta, with the highest version stamped."""
    rubric = dict(BASE_RUBRIC)
    for row in read_revisions(ws):
        delta = row.get("delta")
        if not isinstance(delta, dict):
            continue
        for key in CALIBRATABLE:
            value = delta.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                rubric[key] = float(value)
        try:
            rubric["version"] = int(row.get("version")
                                    or rubric["version"])
        except (TypeError, ValueError):
            continue
    rubric["schema"] = SCHEMA
    return rubric


def current_version(ws) -> int:
    return int(current(ws)["version"])


# ---------------------------------------------------------- trigger evidence

def _frontmatter(path: Path) -> dict | None:
    import yaml  # noqa: PLC0415 — the fact schema's own parser
    try:
        parts = path.read_text(encoding="utf-8",
                               errors="replace").split("---", 2)
        meta = yaml.safe_load(parts[1]) if len(parts) >= 3 else None
    except (OSError, yaml.YAMLError):
        return None
    return meta if isinstance(meta, dict) else None


def claim_fact_files(ws, claim) -> list[str]:
    """The workspace-relative fact files whose frontmatter names the
    claim (sorted; the same claim-ref channels the step window reads)."""
    claim = str(claim or "").strip()
    facts_dir = Path(ws) / "facts"
    if not claim or not facts_dir.is_dir():
        return []
    out: list[str] = []
    for path in sorted(facts_dir.glob("F*.md")):
        meta = _frontmatter(path)
        if meta is not None and claim in _claim_refs(meta):
            out.append(path.relative_to(Path(ws)).as_posix())
    return out


def _claim_refs(meta: dict) -> list[str]:
    """The frontmatter claim-ref channels a fact binds (claim_id /
    claim_ids / claims — the claim-ref channels (the retired pricing
    face's helper read them; the rubric's corroboration gate reads the
    same relation)."""
    refs: list[str] = []
    for field in ("claim_id", "claim_ids", "claims"):
        val = meta.get(field)
        if isinstance(val, str) and val.strip():
            refs.append(val.strip())
        elif isinstance(val, list):
            refs.extend(str(v).strip() for v in val if str(v).strip())
    return refs


def fact_mass(ws, claim) -> int:
    """The claim's fact-side mass: facts/*.md whose frontmatter names the
    claim (the same claim-ref channels the step window reads). A
    mechanical count, fail-open to 0."""
    return len(claim_fact_files(ws, claim))


def _canonical_digest(doc) -> str:
    return hashlib.sha256(json.dumps(
        doc, sort_keys=True, ensure_ascii=False,
        default=str).encode("utf-8")).hexdigest()


def pq_digest(ws) -> str:
    """The primary-question set digest (ids + texts, canonical order) —
    a rewrite moves it. Empty task spec = the empty digest."""
    import yaml  # noqa: PLC0415 — the task spec's parser
    try:
        spec = yaml.safe_load(
            (Path(ws) / "task_spec.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        spec = {}
    raw = spec.get("primary_questions") if isinstance(spec, dict) else None
    items = []
    if isinstance(raw, dict):
        items = sorted([str(k), str(v)] for k, v in raw.items())
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                items.append([str(item.get("id") or ""),
                              str(item.get("q") or item.get("question")
                                  or "")])
            elif isinstance(item, str):
                items.append([item, item])
    return _canonical_digest(items)


def goal_digest(ws, milestones=None) -> str:
    """The goal-definition digest: the PQ set plus the episode milestone
    definitions. A weakened completion/milestone definition or a
    rewritten PQ set moves it."""
    ms = []
    for m in (milestones or []):
        if isinstance(m, dict):
            ms.append([str(m.get("id") or ""), str(m.get("desc") or ""),
                       bool(m.get("verified"))])
    return _canonical_digest({"pq": pq_digest(ws),
                              "milestones": sorted(ms)})


def detect_triggers(ws, claim, *, r, cost_term=0.0, milestones=None,
                    prev_block=None) -> dict:
    """The settlement's calibration-trigger receipt: ``(triggers,
    fact_mass, goal_digest)``. ``prev_block`` is the claim's previous A1
    reward block (None on a first settlement): the mass-up/red-flat and
    goal-downgrade signatures are comparisons against it; stagnation is
    a single-settlement signature."""
    mass = fact_mass(ws, claim)
    goal = goal_digest(ws, milestones)
    found = set()
    if isinstance(prev_block, dict):
        prev_mass = prev_block.get("fact_mass")
        prev_r = prev_block.get("r")
        prev_goal = str(prev_block.get("goal_digest") or "")
        mass_up = (isinstance(prev_mass, (int, float))
                   and not isinstance(prev_mass, bool)
                   and mass > int(prev_mass))
        flat = (isinstance(prev_r, (int, float))
                and not isinstance(prev_r, bool)
                and abs(float(r) - float(prev_r)) <= 1e-9)
        if mass_up and float(r) <= 0.0 and flat:
            found.add(TRIGGER_MASS_UP_REWARD_FLAT)
        if prev_goal and goal and goal != prev_goal:
            found.add(TRIGGER_GOAL_DOWNGRADE)
    if float(r) <= 0.0 and (mass > 0 or float(cost_term) > 0.0):
        found.add(TRIGGER_STAGNATION)
    ordered = [t for t in TRIGGERS if t in found]
    return {"triggers": ordered, "fact_mass": mass, "goal_digest": goal}


# ------------------------------------------------------------ A1 settlement
# rows + the corroboration faces

def a1_rows(ws) -> list[dict]:
    """Every sealed A1 reward row in append order (the three-consecutive
    gate's stream). Unreadable store -> []."""
    try:
        from rlvr import learning_seal as _seal  # noqa: PLC0415
        from rlvr import q_cells  # noqa: PLC0415 — the learning store
        rows = _seal.trusted_rows(q_cells.JSONLQStore(Path(ws)).observations(),
                                  op="rlvr.rubric.a1_rows")
        return [r for r in rows if isinstance(r, dict)
                and str(r.get("source") or "") == q_cells.A1_SOURCE
                and r.get("credit") is not None]
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rubric.a1_rows", f"{type(exc).__name__}: {exc}")
        return []


def _register_maker(ws, claim: str) -> str:
    import yaml  # noqa: PLC0415 — the register's parser
    try:
        doc = yaml.safe_load(
            (Path(ws) / "claim-register.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return ""
    for row in ((doc or {}).get("claims") or []):
        if isinstance(row, dict) and str(row.get("id") or "") == claim:
            return str(row.get("maker_identity") or "").strip()
    return ""


def evidence_resolves(ws, claim, ref) -> bool:
    """A settlement-evidence ref resolves through the trust spine: the
    resolver finds the record and parses a verdict word (a decisive PASS
    or FAIL both resolve — the ref names real settlement evidence; a
    missing/escape/unparseable record does not)."""
    ref = str(ref or "").strip()
    if not ref:
        return False
    try:
        from verifier_integrity import resolve_verification  # noqa: PLC0415
        _passed, word, _detail = resolve_verification(
            Path(ws), str(claim), ref)
        return bool(word)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("rlvr.rubric.evidence_resolves",
             f"{type(exc).__name__}: {exc}")
        return False


def redteam_ok(ws, claim, ref=None) -> tuple[bool, str]:
    """The independent-redteam corroboration: the record exists, carries
    a redteam verdict, and names a grader identity that is not the
    claim's maker/worker. ``ref`` defaults to the canonical
    ``runs/verify-redteam-<claim>.md``."""
    rel = str(ref or REDTEAM_REL.format(claim=claim))
    path = Path(ws) / rel
    if not path.is_file():
        return False, f"redteam record missing ({rel})"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, f"redteam record unreadable ({exc})"
    if "RED-TEAM" not in text.upper():
        return False, f"{rel} is not a redteam record"
    identity = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("verifier-identity:"):
            identity = stripped.split(":", 1)[1].strip()
    if not identity:
        return False, f"{rel} names no grader identity"
    low = identity.lower()
    maker = _register_maker(ws, str(claim))
    if low.startswith("kunglao-worker") or "maker" in low \
            or (maker and identity == maker):
        return False, f"redteam identity {identity!r} is the maker"
    return True, ""


def _row_corroboration(ws, row: dict, pattern: str) -> str | None:
    """The per-settlement gate: the pattern is recorded, the settlement
    evidence refs resolve through the trust spine, and an independent
    redteam record corroborates the claim. None = ok, else the reason."""
    claim = str(row.get("claim") or "")
    triggers = [str(t) for t in (row.get("rubric_triggers") or [])]
    if pattern not in triggers:
        return (f"settlement {claim!r} does not carry the pattern "
                f"{pattern!r} (rows: {triggers})")
    refs = [str(r) for r in (row.get("evidence_refs") or [])]
    if not refs:
        return f"settlement {claim!r} carries no settlement evidence refs"
    unresolved = [ref for ref in refs
                  if not evidence_resolves(ws, claim, ref)]
    if unresolved:
        return (f"settlement {claim!r}: evidence refs do not resolve "
                f"through the trust spine ({unresolved})")
    ok, why = redteam_ok(ws, claim, row.get("redteam_ref"))
    return None if ok else f"settlement {claim!r}: {why}"


def _settlement_entry(row: dict) -> dict:
    claim = str(row.get("claim") or "")
    return {"claim": claim, "ts": str(row.get("ts") or ""),
            "evidence_refs": [str(r) for r in
                              (row.get("evidence_refs") or [])],
            "redteam_ref": str(row.get("redteam_ref")
                               or REDTEAM_REL.format(claim=claim)),
            "r": row.get("credit")}


def _cooldown_remaining(ws, n_rows: int) -> int:
    """Settlements still owed before the next revision (K documented)."""
    revisions = read_revisions(ws)
    since = 0
    if revisions:
        try:
            since = int(revisions[-1].get("settlements_at_revision") or 0)
        except (TypeError, ValueError):
            since = 0
    return COOLDOWN_SETTLEMENTS - (n_rows - since)


def evaluate_gate(ws, pattern) -> dict:
    """The mechanical calibration gate over the A1 settlement stream:
    the SAME trigger in the three most recent settlements, each with
    resolving settlement evidence AND an independent redteam record,
    under the per-K-settlement cooldown. Returns ``{"ok", "reason",
    "settlements", "a1_rows", "cooldown_remaining"}`` — never raises."""
    ws = Path(ws)
    pattern = str(pattern or "").strip()
    if pattern not in TRIGGERS:
        return {"ok": False, "reason": f"unknown trigger pattern {pattern!r}",
                "settlements": [], "a1_rows": 0,
                "cooldown_remaining": None}
    rows = a1_rows(ws)
    if len(rows) < GATE_CONSECUTIVE:
        return {"ok": False,
                "reason": (f"{len(rows)} A1 settlement row(s) — the gate "
                           f"needs {GATE_CONSECUTIVE} consecutive"),
                "settlements": [], "a1_rows": len(rows),
                "cooldown_remaining": COOLDOWN_SETTLEMENTS}
    settlements: list[dict] = []
    for row in rows[-GATE_CONSECUTIVE:]:
        why = _row_corroboration(ws, row, pattern)
        if why is not None:
            return {"ok": False, "reason": why,
                    "settlements": settlements, "a1_rows": len(rows),
                    "cooldown_remaining": None}
        settlements.append(_settlement_entry(row))
    remaining = _cooldown_remaining(ws, len(rows))
    if remaining > 0:
        return {"ok": False,
                "reason": (f"cooldown: {remaining} more settlement(s) "
                           f"required before the next revision (K="
                           f"{COOLDOWN_SETTLEMENTS})"),
                "settlements": settlements, "a1_rows": len(rows),
                "cooldown_remaining": remaining}
    return {"ok": True, "reason": None, "settlements": settlements,
            "a1_rows": len(rows), "cooldown_remaining": 0}


# ------------------------------------------------------------- the author

def _clean_delta(delta) -> tuple[dict, str]:
    if not isinstance(delta, dict) or not delta:
        return {}, "delta: a non-empty mapping of calibratable constants " \
                   "is required"
    clean: dict = {}
    for key, value in delta.items():
        if key not in CALIBRATABLE:
            return {}, f"delta key {key!r} is not calibratable " \
                       f"({sorted(CALIBRATABLE)})"
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return {}, f"delta {key!r} must be numeric"
        low, high = CALIBRATABLE[key]
        value = float(value)
        if not low <= value <= high:
            return {}, (f"delta {key!r}={value} is outside its documented "
                        f"interval [{low}, {high}]")
        clean[key] = value
    return clean, ""


def _revision_request(ws, identity, pattern, delta, evidence_refs):
    """Validate one revision request against the rails: settler identity,
    delta bounds, evidence refs, and the mechanical gate. Returns
    ``(clean_delta, refs, gate, refusal)`` — refusal is None when the
    request may be authored."""
    if not is_settler_identity(identity):
        return None, None, None, (
            f"identity: only {SETTLER_IDENTITY} may author a rubric "
            f"revision (got {str(identity)!r})")
    clean, why = _clean_delta(delta)
    if why:
        return None, None, None, why
    refs = [str(r).strip() for r in (evidence_refs or ())
            if str(r).strip()]
    if not refs:
        return None, None, None, (
            "evidence_refs: at least one resolvable settlement-evidence "
            "ref is required")
    gate = evaluate_gate(ws, pattern)
    if not gate["ok"]:
        return None, None, gate, f"gate: {gate['reason']}"
    gate_refs = {ref for row in gate["settlements"]
                 for ref in row["evidence_refs"]}
    foreign = [ref for ref in refs if ref not in gate_refs]
    if foreign:
        return None, None, gate, (
            f"evidence_refs: {foreign} are not among the gate's "
            f"corroborated settlement evidence")
    return clean, refs, gate, None


def _revision_row(ws, identity, pattern, clean, refs, gate,
                  reason) -> dict:
    rubric_before = current(ws)
    version = int(rubric_before["version"]) + 1
    applied = dict(rubric_before)
    applied.update(clean)
    applied["version"] = version
    from harness_common import utc_now_z  # noqa: PLC0415 — one clock face
    return {
        "schema": REVISION_SCHEMA,
        "ts": utc_now_z(),
        "version": version,
        "identity": str(identity),
        "pattern": str(pattern),
        "delta": clean,
        "evidence_refs": refs,
        "reason": str(reason or ""),
        "settlements_at_revision": int(gate["a1_rows"]),
        "gate": {"claims": [s["claim"] for s in gate["settlements"]],
                 "redteam_refs": [s["redteam_ref"]
                                  for s in gate["settlements"]]},
        "rubric": applied,
    }


def author_revision(ws, *, identity, pattern, delta, evidence_refs,
                    reason: str = "") -> dict:
    """The settler's ONLY authoring path: validate the identity, the
    delta bounds and the evidence refs, run the mechanical gate, then
    append ONE versioned ``rubric-revision/1`` audit row. Never raises;
    an ``ok: False`` receipt names the refusal."""
    ws = Path(ws)
    clean, refs, gate, why = _revision_request(
        ws, identity, pattern, delta, evidence_refs)
    if why is not None:
        out = {"ok": False, "reason": why}
        if gate is not None:
            out["gate"] = gate
        return out
    row = _revision_row(ws, identity, pattern, clean, refs, gate, reason)
    if not cl.append(ws, "settlement", row):
        return {"ok": False,
                "reason": "audit append refused — the revision did not "
                          "land (append-only, no in-place write)"}
    return {"ok": True, "version": row["version"], "rubric": row["rubric"],
            "row": row, "gate": gate}
