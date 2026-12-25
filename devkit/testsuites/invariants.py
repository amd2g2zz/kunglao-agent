# -*- coding: utf-8 -*-
"""devkit/testsuites/invariants.py — the ledger invariant set (Jepsen-style).

Spec sentence (owner 12-25, the QA-upgrade section): ∀ settlement —
carries settler identity ∧ FAILED⇒credit≤0 ∧ α monotone ∧ (claim,event)
idempotent; ∀ decision — carries receipt ∧ steps all actionType
vocabulary members; ∀ claim — promotion traceable (promoting fact id
visible); posterior version monotone.

Every invariant is a PURE function (workspace) → violations[]: it reads
the consolidated ledger families / register / posterior file and names
every violation with subject + reason. No repair, no mutation, no
raise into a dirty ledger — a dirty row is named, never healed. This is
the detection leg of the giant TDD baseline: fault scenarios inject the
regression forms through REAL production faces; these checks catch what
the faces failed to prevent.

Conservative-by-construction: an invariant that cannot establish a link
(claim → settlement row, case → observation) reports NOTHING — absence
of a claim is not a violation (the rlvr.invariants house rule); the
violations it does name are exact, each carrying the row/claim subject.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

SCHEMA_WIRE = "settlement-wire/1"
SCHEMA_POSTERIOR = "posterior-store/1"
FAIL_ORACLE_WORDS = frozenset({"fail", "blocked", "failed", "error"})
#: the register's decisive failure statuses (settle_round_credit face)
REGISTER_FAIL_STATUSES = frozenset({"NEGATIVE", "REFUTED", "DEAD"})
#: the register's decisive pass statuses
REGISTER_PASS_STATUSES = frozenset({"PROVEN", "VERIFIED"})
#: the trace-rail cap a FAILED outcome's credit may never exceed
#: (scalar.FAIL_CREDIT_CAP — the sanctioned refuted-with-evidence trace)
FAILED_POSTERIOR_CAP = 0.05
#: the exact pass/fail pair-status vocabularies (settle_round_credit)
CASE_PASS_STATUSES = frozenset({"PROVEN", "VERIFIED"})
CASE_FAIL_STATUSES = frozenset({"NEGATIVE", "REFUTED"})


@dataclass(frozen=True)
class Violation:
    """One named violation: the invariant, the subject row/claim, the reason."""
    invariant: str
    subject: str
    reason: str

    def as_dict(self) -> dict:
        return {"invariant": self.invariant, "subject": self.subject,
                "reason": self.reason}


def _runs(ws: Path) -> Path:
    return Path(ws) / "runs"


def _register(ws: Path) -> list[dict]:
    try:
        doc = yaml.safe_load((Path(ws) / "claim-register.yaml")
                             .read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return []
    claims = (doc or {}).get("claims")
    return [c for c in claims if isinstance(c, dict)] if isinstance(
        claims, list) else []


def _ledger(ws: Path, family: str) -> list[dict]:
    """The consolidated family read (fail-open per the ledger's own
    posture: a dirty/absent ledger is named by its reader, never a
    raise into the invariant face)."""
    try:
        from rlvr import consolidated_ledger
        return consolidated_ledger.read(ws, family)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError):
        return []


def _wire_rows(ws: Path) -> list[dict]:
    return [r for r in _ledger(ws, "settlement")
            if r.get("schema") == SCHEMA_WIRE]


def _settlement_block_rows(ws: Path) -> list[dict]:
    return [r for r in _ledger(ws, "settlement")
            if isinstance(r.get("settlement"), dict)]


def _credit_rows(ws: Path) -> list[dict]:
    """The learner feed's credit-bearing rows (the experience family's
    q-cell observations): credit landed without a named grader is the
    self-settlement form — the invariant reads them alongside the wire
    rows."""
    out = []
    for r in _ledger(ws, "experience"):
        if r.get("schema") not in ("q-cell-action/1", "q-cell-result/1",
                                   "q-cell-obs/1", "transition/1"):
            continue
        credit = r.get("credit")
        if isinstance(credit, (int, float)) and not isinstance(
                credit, bool) and credit != 0:
            out.append(r)
    return out


def _parked_identity(ws: Path, claim: str) -> str | None:
    p = _runs(ws) / f"settlement-input-{claim}.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    identity = doc.get("identity")
    return str(identity) if isinstance(identity, str) and identity.strip() \
        else None


def _posteriors_doc(ws: Path) -> dict:
    try:
        doc = yaml.safe_load(
            (_runs(ws) / "posteriors.yaml").read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _case_observation_rows(ws: Path) -> list[dict]:
    return [r for r in _ledger(ws, "experience")
            if r.get("schema") == "case-observation/1"]


class InvariantSet:
    """The seven ledger invariants; ``check`` runs all, ``check_one`` one."""

    INVARIANT_IDS = (
        "settlement-identity",
        "settlement-idempotent",
        "failed-credit-sign",
        "decision-receipt-typed",
        "promotion-traceable",
        "posterior-monotone",
        "settler-session-registration",
    )

    def check(self, ws: Path) -> list[Violation]:
        """Run every invariant; return the full violation list."""
        out: list[Violation] = []
        for inv in self.INVARIANT_IDS:
            out.extend(self.check_one(ws, inv))
        return out

    def check_one(self, ws: Path, invariant_id: str) -> list[Violation]:
        """One invariant by id — unknown id refuses (fail loud)."""
        faces = {
            "settlement-identity": self.settlement_identity,
            "settlement-idempotent": self.settlement_idempotent,
            "failed-credit-sign": self.failed_credit_sign,
            "decision-receipt-typed": self.decision_receipt_typed,
            "promotion-traceable": self.promotion_traceable,
            "posterior-monotone": self.posterior_monotone,
            "settler-session-registration": self.settler_session_registration,
        }
        face = faces.get(invariant_id)
        if face is None:
            raise ValueError(f"unknown invariant {invariant_id!r} "
                             f"(known: {self.INVARIANT_IDS})")
        return face(ws)

    # -- settlement family ------------------------------------------------

    def settlement_identity(self, ws: Path) -> list[Violation]:
        """∀ settled wire row: non-empty settler identity, and equal to
        the parked blind input's identity (the grader that ruled is the
        grader that was blinded — the self-settlement wall)."""
        out: list[Violation] = []
        for row in _wire_rows(ws):
            if not row.get("settled"):
                continue
            claim = str(row.get("claim") or "")
            identity = str(row.get("identity") or "")
            if not identity.strip():
                out.append(Violation(
                    "settlement-identity", f"wire:{claim}",
                    "settled wire row carries an empty settler identity"))
                continue
            parked = _parked_identity(ws, claim)
            if parked is not None and parked != identity:
                out.append(Violation(
                    "settlement-identity", f"wire:{claim}",
                    f"settler identity {identity!r} != blinded grader "
                    f"{parked!r} (the blind wall was bypassed)"))
        settled_claims = {str(r.get("claim") or "")
                          for r in _wire_rows(ws) if r.get("settled")}
        for row in _credit_rows(ws):
            claim = str(row.get("claim") or "")
            if claim and claim not in settled_claims:
                out.append(Violation(
                    "settlement-identity", f"credit:{claim}",
                    f"credit {row.get('credit')} banked without a named "
                    f"grader (no settled wire row for the claim — the "
                    f"self-settlement / session-settlement form)"))
        out.extend(self._informed_settler(ws, settled_claims))
        return out

    def _informed_settler(self, ws: Path,
                          settled_claims: set[str]) -> list[Violation]:
        """The informed-settler clause (#1269 Scope B): a settlement that
        landed while its claim has NO red-team audit on disk priced in
        the dark — the settler must read the audit + the step outputs
        before ruling (never re-verify)."""
        runs = Path(ws) / "runs"
        out: list[Violation] = []
        for claim in sorted(settled_claims):
            if claim and not (runs / f"rt-audit-{claim}.md").is_file():
                out.append(Violation(
                    "settlement-identity", f"wire:{claim}",
                    "settlement landed with no red-team audit on disk "
                    "(the blind-settler form: priced without the "
                    "informed-settler input)"))
        return out

    def settlement_idempotent(self, ws: Path) -> list[Violation]:
        """(claim, event) idempotency: one settled wire row per digest
        (a replayed event appends twice only when the wire dedupe is
        bypassed), and one settlement block per distinct core per
        rollout (a replayed amendment through any entrance)."""
        out: list[Violation] = []
        seen: dict[str, str] = {}
        for row in _wire_rows(ws):
            if not row.get("settled"):
                continue
            digest = str(row.get("digest") or "")
            subject = f"wire:{row.get('claim')}"
            if not digest:
                out.append(Violation(
                    "settlement-idempotent", subject,
                    "settled wire row carries no content digest"))
                continue
            if digest in seen:
                out.append(Violation(
                    "settlement-idempotent", subject,
                    f"settlement event replayed: same digest also on "
                    f"{seen[digest]}"))
            else:
                seen[digest] = subject
        cores: dict[tuple[str, str], int] = {}
        for row in _settlement_block_rows(ws):
            st = dict(row.get("settlement") or {})
            st.pop("settled_ts", None)
            rid = str(row.get("rollout_id") or "")
            try:
                key = (rid, json.dumps(st, sort_keys=True, ensure_ascii=False))
            except (TypeError, ValueError):
                key = (rid, repr(st))
            cores[key] = cores.get(key, 0) + 1
        for (rid, _core), count in cores.items():
            if count > 1:
                out.append(Violation(
                    "settlement-idempotent", f"rollout:{rid}",
                    f"identical settlement block appended {count}x "
                    f"(replay through an un-deduped entrance)"))
        return out

    def failed_credit_sign(self, ws: Path) -> list[Violation]:
        """FAILED ⇒ credit ≤ the trace cap: a claim whose settled wire
        row carries a fail oracle verdict must not bank a reward above
        the trace cap (the capped refuted-with-evidence trace credit is
        the sanctioned shape — scalar.FAIL_CREDIT_CAP; anything above it
        is the FAILED+positive-credit form). Conservative: no wire row
        ties the outcome → no violation (unmeasured is not measured)."""
        failed_claims = {
            str(r.get("claim") or "")
            for r in _wire_rows(ws)
            if r.get("settled")
            and str(r.get("oracle_verdict") or "").strip().lower()
            in FAIL_ORACLE_WORDS}
        out: list[Violation] = []
        for row in _settlement_block_rows(ws):
            rid = str(row.get("rollout_id") or "")
            claim = rid.rsplit("/", 1)[-1]
            if claim not in failed_claims:
                continue
            reward = row.get("reward")
            if isinstance(reward, (int, float)) and not isinstance(
                    reward, bool) and reward > FAILED_POSTERIOR_CAP:
                out.append(Violation(
                    "failed-credit-sign", f"rollout:{rid}",
                    f"failed claim {claim!r} banks reward {reward} above "
                    f"the trace cap {FAILED_POSTERIOR_CAP} "
                    f"(FAILED⇒credit≤{FAILED_POSTERIOR_CAP} violated)"))
        return out

    # -- decision / chain family ------------------------------------------

    def decision_receipt_typed(self, ws: Path) -> list[Violation]:
        """∀ decision row: carries a dispatch receipt, and the chain's
        action + every plan step is an actionType vocabulary member."""
        try:
            from action_space import ACTIONS
        except ImportError:
            ACTIONS = {}
        out: list[Violation] = []
        for row in _ledger(ws, "chains"):
            rid = str(row.get("chain_id") or "")
            if row.get("status") == "open":
                if not str(row.get("dispatch_id") or "").strip():
                    out.append(Violation(
                        "decision-receipt-typed", f"chain:{rid}",
                        "chain mint carries no dispatch receipt"))
                action = str(row.get("action") or "")
                if action and ACTIONS and action not in ACTIONS:
                    out.append(Violation(
                        "decision-receipt-typed", f"chain:{rid}",
                        f"chain action {action!r} is not an actionType "
                        f"vocabulary member"))
            plan = row.get("plan")
            if isinstance(plan, list):
                for i, step in enumerate(plan):
                    word = str(step) if not isinstance(step, dict) \
                        else str(step.get("action") or step.get("type") or "")
                    if ACTIONS and word and word not in ACTIONS:
                        out.append(Violation(
                            "decision-receipt-typed", f"chain:{rid}",
                            f"plan step {i} {word!r} is not an actionType "
                            f"vocabulary member"))
        return out

    # -- register / fact face ----------------------------------------------

    def promotion_traceable(self, ws: Path) -> list[Violation]:
        """∀ claim promoted to a decisive pass status: a promoting fact
        id is visible — a facts/F*.md whose frontmatter names the claim
        (claim_id) with a terminal fact status."""
        out: list[Violation] = []
        promoted = {str(c.get("id") or ""): c for c in _register(ws)
                    if str(c.get("status") or "").upper()
                    in REGISTER_PASS_STATUSES}
        if not promoted:
            return out
        fact_dir = Path(ws) / "facts"
        links: dict[str, str] = {}
        if fact_dir.is_dir():
            for p in sorted(fact_dir.glob("F*.md")):
                doc = _frontmatter(p)
                cid = str(doc.get("claim_id") or "")
                if cid:
                    links.setdefault(cid, str(doc.get("id") or p.stem))
        for cid in sorted(promoted):
            if cid not in links:
                out.append(Violation(
                    "promotion-traceable", f"claim:{cid}",
                    "claim holds a decisive pass status but no fact file "
                    "names it as claim_id (promoting fact id invisible)"))
        return out

    # -- posterior face -----------------------------------------------------

    def posterior_monotone(self, ws: Path) -> list[Violation]:
        """Posterior monotonicity: per (arm_key, fingerprint) group in
        file order the ts never regresses and credit stays bounded; the
        case posteriors (runs/posteriors.yaml) reconcile with the
        case-observation rows: alpha-1 == the case's passed observations
        and beta-1 == the failed ones (a posterior that moved without
        its observation is the alpha-reversal form)."""
        out: list[Violation] = []
        last_ts: dict[tuple[str, str], str] = {}
        for row in _ledger(ws, "knowledge"):
            if row.get("schema") != SCHEMA_POSTERIOR:
                continue
            key = (str(row.get("arm_key") or ""),
                   str(row.get("fingerprint") or ""))
            ts = str(row.get("ts") or "")
            subject = f"posterior:{key[0]:<12}:{key[1][:8]}"
            if ts and key in last_ts and ts < last_ts[key]:
                out.append(Violation(
                    "posterior-monotone", subject,
                    f"ts regressed ({last_ts[key]} -> {ts}) — replay form"))
            if ts:
                last_ts[key] = ts
            credit = row.get("credit")
            if isinstance(credit, (int, float)) and not isinstance(
                    credit, bool) and not 0.0 <= float(credit) <= 1.0:
                out.append(Violation(
                    "posterior-monotone", subject,
                    f"credit {credit} outside [0,1] — the clamp wall was "
                    f"bypassed"))
        out.extend(self._alpha_direction(ws))
        out.extend(self._failed_posterior_cap(ws))
        return out

    def _failed_posterior_cap(self, ws: Path) -> list[Violation]:
        """The failed-credit cap on the posterior face: a claim whose
        settled wire row carries a fail oracle verdict must not carry a
        posterior credit above the trace cap (the uncapped bank of a
        failed outcome is the FAILED+positive-credit form)."""
        failed = {
            str(r.get("claim") or "")
            for r in _wire_rows(ws)
            if r.get("settled")
            and str(r.get("oracle_verdict") or "").strip().lower()
            in FAIL_ORACLE_WORDS}
        if not failed:
            return []
        out: list[Violation] = []
        for row in _ledger(ws, "knowledge"):
            if row.get("schema") != SCHEMA_POSTERIOR:
                continue
            claim = str(row.get("claim") or "")
            credit = row.get("credit")
            if claim in failed and isinstance(credit, (int, float)) \
                    and not isinstance(credit, bool) \
                    and float(credit) > FAILED_POSTERIOR_CAP:
                out.append(Violation(
                    "posterior-monotone", f"posterior:{claim}",
                    f"failed claim {claim!r} carries posterior credit "
                    f"{credit} above the trace cap {FAILED_POSTERIOR_CAP} "
                    f"(FAILED+positive-credit form)"))
        return out

    def _alpha_direction(self, ws: Path) -> list[Violation]:
        """The α-direction reconciliation: posteriors.yaml cases against
        the case-observation rows (α 单调：alpha tracks the observations
        exactly; a case whose alpha exceeds its pass-count moved without
        the observation)."""
        cases = self._posterior_cases(ws)
        if not cases:
            return []
        counts: dict[str, list[int]] = {}
        for row in _case_observation_rows(ws):
            cid = str(row.get("case_id") or "")
            slot = counts.setdefault(cid, [0, 0])
            slot[0 if row.get("passed") else 1] += 1
        out: list[Violation] = []
        for cid, post in cases.items():
            obs = counts.get(cid)
            if obs is None:
                continue  # conservative: no observations, no claim
            alpha, beta = post
            if alpha - 1 != obs[0]:
                out.append(Violation(
                    "posterior-monotone", f"case:{cid}",
                    f"alpha {alpha} != 1 + {obs[0]} passed observations "
                    f"(alpha moved without its observation — the "
                    f"alpha-reversal form)"))
            if beta - 1 != obs[1]:
                out.append(Violation(
                    "posterior-monotone", f"case:{cid}",
                    f"beta {beta} != 1 + {obs[1]} failed observations"))
        return out

    def _posterior_cases(self, ws: Path) -> dict:
        """posteriors.yaml's per-case (alpha, beta) — absent/dirty -> {}."""
        doc = _posteriors_doc(ws)
        cases = doc.get("cases")
        if not isinstance(cases, dict):
            return {}
        out = {}
        for cid, c in cases.items():
            if isinstance(c, dict) and isinstance(
                    c.get("alpha"), (int, float)) and isinstance(
                    c.get("beta"), (int, float)):
                out[str(cid)] = (float(c["alpha"]), float(c["beta"]))
        return out

    # -- session / identity face --------------------------------------------

    def settler_session_registration(self, ws: Path) -> list[Violation]:
        """Session-process settlement is refused: a settled wire row
        whose identity names a session/process face (session:, sweep:,
        subagent-stop:) instead of a registered settler identity — the
        scattered-entrance form the write-side gate must kill."""
        out: list[Violation] = []
        for row in _wire_rows(ws):
            if not row.get("settled"):
                continue
            identity = str(row.get("identity") or "").strip().lower()
            for prefix in ("session:", "sweep:", "subagent-stop:"):
                if identity.startswith(prefix):
                    out.append(Violation(
                        "settler-session-registration",
                        f"wire:{row.get('claim')}",
                        f"settled by a session-process identity "
                        f"{identity!r} (non-settler identity not refused)"))
        return out


def _frontmatter(path: Path) -> dict:
    """Minimal fact-file frontmatter reader (--- fenced YAML head)."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    head = text.split("---", 2)
    try:
        doc = yaml.safe_load(head[1]) if len(head) > 1 else None
    except yaml.YAMLError:
        return {}
    return doc if isinstance(doc, dict) else {}
