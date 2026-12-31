# -*- coding: utf-8 -*-
"""rlvr/posterior_bank.py — the knowledge-family posterior row face.

The bank rows (the cross-task ``posterior-store/1`` population) and the
ws credit series ride the knowledge family file; ``consolidated_ledger``
is the substrate (the store root and the workspace identity resolve
through it). One class, one workspace: every append runs the holdout
firewall BEFORE the family append and the seal precedes it; the bank
read excludes the credit-series population; the warm admission predicate
mirrors the fold's own refusal faces. Fail-open telemetry on every face
(a store fault never breaks the settle that called it).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import warn  # noqa: E402

from rlvr import consolidated_ledger as _cl  # noqa: E402
from rlvr import learning_seal as _seal  # noqa: E402
from rlvr import q_cells as _qc  # noqa: E402 — the fold's read faces

class PosteriorBank:
    """The knowledge-family posterior row face over ONE workspace.

    The bank rows and the ws credit series ride the knowledge family
    file (``consolidated_ledger`` is the substrate; the root and the
    workspace identity resolve through it). One class, one workspace:
    every append runs the holdout firewall BEFORE the family append and
    the seal precedes it; the bank read excludes the credit-series
    population; fail-open telemetry on every face (a store fault never
    breaks the settle that called it)."""

    SCHEMA = "posterior-store/1"

    def __init__(self, ws) -> None:
        self.ws = ws
        self._cl = _cl

    # ------------------------------------------------------------ identity

    @staticmethod
    def workspace_id(ws) -> str:
        """The workspace identity (the leave-one-out join key)."""
        return _cl.workspace_id_of(ws)

    # ------------------------------------------------------------ firewall

    @staticmethod
    def _holdout_unit_ids() -> set[str]:
        """The holdout unit-ids from eval/v1/split.yaml (READ-ONLY —
        the never-write wall). Fail-open to an EMPTY filter with a loud
        warn: a broken filter read can never block settlement, and the
        lint face (eval_split_lint) remains the enforcement wall."""
        try:
            import yaml  # noqa: PLC0415 — the split doc reader
            p = Path(__file__).resolve().parents[2] / "eval" / "v1" \
                / "split.yaml"
            doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            hold = doc.get("holdout") or {}
            ids = list(hold.get("interpolation") or []) \
                + list(hold.get("extrapolation") or [])
            return {str(u).lower() for u in ids if u}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError, yaml.YAMLError) as exc:
            warn("q_cells.holdout_ids",
                 f"split.yaml unreadable ({type(exc).__name__}: {exc}) — "
                 f"holdout filter empty; eval_split_lint stays the wall")
            return set()

    @classmethod
    def _holdout_hit(cls, row: dict) -> str | None:
        """The firewall predicate — the holdout unit-id a row's
        serialized form carries, or None."""
        payload = json.dumps(row, ensure_ascii=False).lower()
        return next((u for u in sorted(cls._holdout_unit_ids())
                     if u in payload), None)

    # ------------------------------------------------------------ builders

    @staticmethod
    def _feature_key_of(ws) -> str:
        """The workspace's FEATURE key (feature-keyed, never
        identity-keyed): a stable digest over the mined feature tokens.
        Fail-open to the inert "none" (a broken miner never blocks
        settlement)."""
        try:
            from rlvr import feature_prior as _fp  # noqa: PLC0415
            feats = _fp.features_from_workspace(ws)
            toks = sorted(_fp.feature_tokens(feats or {}))
            if not toks:
                return "none"
            return hashlib.sha256(
                "|".join(toks).encode("utf-8")).hexdigest()[:12]
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("q_cells.feature_key",
                 f"{type(exc).__name__}: {exc} (feature_key=none)")
            return "none"

    @classmethod
    def _build_store_row(cls, ws=None, *, method_family: str, status: str,
                         credit, censored: bool = False,
                         facts_citing: int = 0, propensity=None,
                         phi_delta=None, dispatch_id: str | None = None,
                         arm_key: str | None = None,
                         feature_key: str | None = None,
                         fingerprint: str | None = None,
                         agent_type: str | None = None,
                         claim: str | None = None,
                         credit_kind: str | None = None,
                         outcome_class: str = "",
                         ts: str | None = None) -> dict:
        """THE ``posterior-store/1`` row builder — one shape for every
        writer. Every column and boundary validation lives here
        exactly once."""
        from harness_common import utc_now_z  # noqa: PLC0415
        row = {
            "schema": cls.SCHEMA,
            "ts": ts or utc_now_z(),
            "workspace_id": (_cl.workspace_id_of(ws)
                             if ws is not None else "unknown"),
            "arm_key": str(arm_key) if arm_key else str(method_family),
            "method_family": str(method_family),
            "feature_key": str(feature_key) if feature_key
            else (cls._feature_key_of(ws) if ws is not None else "none"),
            "fingerprint": fingerprint,
            "status": str(status),
            "credit": (max(0.0, min(1.0, float(credit)))
                       if isinstance(credit, (int, float))
                       and not isinstance(credit, bool) else None),
            "censored": bool(censored),
            "facts_citing": int(facts_citing),
            "propensity": (float(propensity)
                           if isinstance(propensity, (int, float))
                           and not isinstance(propensity, bool) else None),
            "phi_delta": (round(float(phi_delta), 6)
                          if isinstance(phi_delta, (int, float))
                          and not isinstance(phi_delta, bool) else None),
            "provenance": {"dispatch_id": str(dispatch_id or "")},
            **({"outcome_class": str(outcome_class)} if outcome_class else {}),
        }
        for key, val in (("agent_type", agent_type), ("claim", claim),
                         ("credit_kind", credit_kind)):
            if val:
                row[key] = str(val)
        return row

    # ------------------------------------------------------------ appends

    def append_raw_row(self, row: dict) -> dict:
        """Filter-and-append one caller-built store row. THE HOLDOUT
        FILTER PRECEDES THE APPEND: any row whose serialized form
        carries a holdout unit-id is refused with a loud warn (the same
        predicate eval_split_lint enforces — belt and suspenders). The
        row rides the workspace's knowledge family file — the seal
        (``sign_row``) precedes the family append. A workspace-less
        bank cannot resolve a store (cross-project off) and fails-open
        telemetry: nothing appended, one warn. Fail-open telemetry: a
        store failure never breaks settlement."""
        try:
            hit = self._holdout_hit(row)
            if hit is not None:
                warn("q_cells.append_raw_row",
                     f"holdout unit-id {hit!r} refused — the firewall "
                     f"filter precedes the append")
                return {"appended": False,
                        "reason": f"holdout-filter:{hit}"}
            if self.ws is None:
                warn("q_cells.append_raw_row",
                     "no workspace — a store row cannot be written "
                     "outside a workspace (cross-project learning is off)")
                return {"appended": False, "reason": "no-workspace"}
            ok = _cl.append(self.ws, "knowledge", _seal.sign_row(row))
            return {"appended": bool(ok),
                    "reason": None if ok else "write-failed"}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("q_cells.append_raw_row", f"{type(exc).__name__}: {exc}")
            return {"appended": False,
                    "reason": f"error:{type(exc).__name__}"}

    def append_store_row(self, *, method_family: str, status: str,
                         credit, censored: bool = False,
                         facts_citing: int = 0, propensity=None,
                         phi_delta=None, dispatch_id: str | None = None,
                         arm_key: str | None = None,
                         feature_key: str | None = None,
                         fingerprint: str | None = None,
                         agent_type: str | None = None,
                         claim: str | None = None,
                         outcome_class: str = "",
                         ts: str | None = None) -> dict:
        """Build and append one ``posterior-store/1`` bank row: schema
        stamp, ts, workspace identity, feature key, the 4-dim arm key,
        the settled credit, the censoring flag, the fact signal, the
        OPE propensity and the Φ tiebreaker. Delegates through the
        holdout firewall (filter precedes the append, fail-open
        telemetry)."""
        row = self._build_store_row(
            self.ws, method_family=method_family, status=status,
            credit=credit, censored=censored, facts_citing=facts_citing,
            propensity=propensity, phi_delta=phi_delta,
            dispatch_id=dispatch_id, arm_key=arm_key,
            feature_key=feature_key, fingerprint=fingerprint,
            agent_type=agent_type, claim=claim,
            outcome_class=outcome_class, ts=ts)
        try:
            hit = self._holdout_hit(row)
            if hit is not None:
                warn("q_cells.append_store_row",
                     f"holdout unit-id {hit!r} refused — the firewall "
                     f"filter precedes the append")
                return {"appended": False,
                        "reason": f"holdout-filter:{hit}"}
            ok = _cl.append(self.ws, "knowledge", _seal.sign_row(row))
            return {"appended": bool(ok),
                    "reason": None if ok else "write-failed"}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("q_cells.append_store_row",
                 f"{type(exc).__name__}: {exc}")
            return {"appended": False,
                    "reason": f"error:{type(exc).__name__}"}

    def append_workspace_credit_row(self, *, method_family: str,
                                    status: str, credit,
                                    claim: str | None = None,
                                    dispatch_id: str | None = None,
                                    credit_kind: str | None = None,
                                    ts: str | None = None) -> dict:
        """The workspace credit-series face (the degeneracy breaker's
        population): append one credit row to the knowledge family
        file, where ``rlvr.signal_guard.recent_credits`` reads the
        series and the rl-posterior-moved fingerprint counts. The row
        is the SAME ``posterior-store/1`` shape as the bank's; the
        holdout filter precedes the append exactly as on the bank face
        and the seal precedes the family append. Fail-open telemetry:
        a failure is one counted result, never a settle break."""
        row = self._build_store_row(
            self.ws, method_family=method_family, status=status,
            credit=credit, claim=claim, dispatch_id=dispatch_id,
            credit_kind=credit_kind, ts=ts)
        try:
            hit = self._holdout_hit(row)
            if hit is not None:
                warn("q_cells.workspace_credit",
                     f"holdout unit-id {hit!r} refused — the firewall "
                     f"filter precedes the append")
                return {"appended": False,
                        "reason": f"holdout-filter:{hit}"}
            ok = _cl.append(self.ws, "knowledge", _seal.sign_row(row))
            return {"appended": bool(ok),
                    "reason": None if ok else "write-failed"}
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("q_cells.workspace_credit",
                 f"{type(exc).__name__}: {exc}")
            return {"appended": False,
                    "reason": f"error:{type(exc).__name__}"}

    # ------------------------------------------------------------ reads

    def load_rows(self) -> list[dict]:
        """The tolerant read of the WORKSPACE's own bank: schema-filtered
        rows, oldest first (the knowledge family read). The store file
        is workspace data (cross-project off), so the bank population
        is exactly what this workspace wrote (plus any foreign-stamped
        rows an eval arm staged into it); the leave-one-out consumers
        (warm pools) apply the workspace-id exclusion on top. Missing
        store = [], corrupt lines skip, unknown schemas skip. The
        credit-series rows (non-empty ``credit_kind``) are EXCLUDED so
        every consumer sees exactly the bank population; the credit
        series' only reader is ``rlvr.signal_guard.recent_credits``,
        which reads the family directly."""
        try:
            rows = [r for r in _cl.read(self.ws, "knowledge",
                                        schema_prefix="posterior-store")
                    if isinstance(r, dict)]
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:
            warn("q_cells.load_rows", f"{type(exc).__name__}: {exc}")
            return []
        rows = [r for r in rows if not r.get("credit_kind")]
        return _seal.trusted_rows(rows, op="q_cells.load_rows")

    # ------------------------------------------------------------ warm

    @staticmethod
    def warm_row_exclusion_reason(row: dict) -> str | None:
        """The ONE warm-admission predicate: why a store row is not
        warm value (None = admissible). ``verification`` confirms,
        never produces; ``infra`` is an environment refusal;
        ``unkeyed`` (no real arm key), ``censored`` (a censored outcome
        never banks), and ``inconsistent`` (its sampler pair names
        another arm) are rows the fold itself refuses; ``unsettled``
        rows carry no outcome. The warm pool and the warm-source
        admissibility count read THIS face, so a row admitted nowhere
        can never masquerade as warm value."""
        if str(row.get("credit_kind") or "solve") == "verification":
            return "verification"
        from rlvr.scalar import OUTCOME_INFRA  # noqa: PLC0415 — the class vocab
        if str(row.get("outcome_class") or "") == OUTCOME_INFRA:
            return "infra"
        ak = str(row.get("arm_key") or "").strip()
        if not ak or "|" not in ak:
            return "unkeyed"
        if row.get("censored"):
            return "censored"
        if not _qc.attribution_consistent(row):
            return "inconsistent"
        c = row.get("credit")
        if isinstance(c, bool) or not isinstance(c, (int, float)):
            return "unsettled"
        return None

    def warm_pools(self, families) -> dict:
        """The read face — cross-workspace rows as LAMBDA-tempered
        anchor pools. Rows stamped with another workspace's id
        contribute LAMBDA · tiebroken_credit mass to their family's
        pool (the tempering convention of meta_arms.hierarchical_prior,
        applied at the store face; the Φ tiebreaker rides the credit).
        NEVER full weight, NEVER a local-cell write. Leave-one-out: the
        workspace's OWN rows never pool — and with cross-project
        learning off a production store carries only own rows, so the
        pools read empty (the honest cold start; an eval arm can stage
        foreign-stamped fixture rows to measure the warm face).
        Returns {family → FeaturePool} — families without pool rows
        are absent (a zero-mass pool is a no-op at the anchor)."""
        return self._warm_rows(families)[0]

    def warm_exclusions(self, families) -> list[dict]:
        """The named refusal face of ``warm_pools``: every store row
        that cannot be attributed is listed as ``{arm_key, reason}``.
        Reasons: ``unkeyed``, ``censored``, ``inconsistent``. Pure
        read; [] when every row admits."""
        return self._warm_rows(families)[1]

    def _warm_rows(self, families) -> tuple[dict, list[dict]]:
        """The warm pool + named exclusion read (ONE store scan behind
        both faces). Admission mirrors the fold's own refusal faces;
        the silent-skip reasons (verification/infra) keep the
        pre-existing posture, the mis-attribution reasons are named."""
        rows = [r for r in self.load_rows()
                if str(r.get("workspace_id") or "")
                != _cl.workspace_id_of(self.ws)]
        if not rows:
            return {}, []
        wanted = set(families)
        acc: dict[str, tuple[float, float, int]] = {}
        excluded: list[dict] = []
        from rlvr import meta_arms as _ma  # noqa: PLC0415 — the temper
        from rlvr.credit_keys import WarmExclusion  # noqa: PLC0415 — shape
        for r in rows:
            fam = str(r.get("method_family") or "")
            if fam not in wanted:
                continue
            reason = self.warm_row_exclusion_reason(r)
            if reason in ("unkeyed", "censored", "inconsistent"):
                ak = str(r.get("arm_key") or "").strip()
                excluded.append(WarmExclusion(
                    arm_key=ak or fam, reason=reason).model_dump())
                continue
            if reason is not None:
                continue  # verification/infra/unsettled: the silent skips
            eff = _qc.tiebroken_credit(float(r.get("credit")),
                                   r.get("phi_delta"))
            s, f, n = acc.get(fam, (0.0, 0.0, 0))
            acc[fam] = (s + _ma.LAMBDA * eff,
                        f + _ma.LAMBDA * (1.0 - eff), n + 1)
        if not acc:
            return {}, excluded
        from rlvr import feature_prior as _fp  # noqa: PLC0415 — duck type
        pools = {fam: _fp.FeaturePool(s, f, n)
                 for fam, (s, f, n) in sorted(acc.items())}
        return pools, excluded
