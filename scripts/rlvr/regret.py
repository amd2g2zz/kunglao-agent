#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rlvr/regret.py — the belief-regret scoreboard.

Three faces over the decision receipt stream:

  ReceiptLedger           the APPEND face: every ``dispatch-selection/1``
                          receipt is appended whole into the telemetry
                          family (row stamp ``dispatch-selection-receipt/1``)
                          with ``decision_id``, ``seed`` and
                          ``code_version``. The pending decision record
                          is newest-wins (one record per claim), so a
                          superseded decision's receipt survives only
                          here; a settlement joins by ``decision_id``.
  BeliefRegretEstimator   the online estimator: per decision, belief
                          regret E[max u] − E[u_chosen] with
                          u = theta * factor, estimated by sampling the
                          shrunk (alpha, beta) the receipt recorded at
                          decision time; the chosen claim's predicted
                          posterior mean rides beside it and its
                          calibration error is predicted mean minus
                          realized p, where realized p is the raw
                          settlement row's reward mapped through the one
                          update-rule image (r + 1) / 3.
  RegretCurve             the read face: a pure projection of the
                          receipt ledger joined to the raw settlement
                          rows (``q_cells.settlement_rows``) through the
                          chain ledger (decision_id -> dispatch_id).
                          Read-only, no state files, no wall clock, no
                          uuid, no absolute path: the same ledger yields
                          byte-identical JSON. Offline
                          ``eval_matrix_report``'s ``regret_vs_best_arm``
                          stays the post-hoc oracle upper bound; this
                          face is NOT a second posterior and banks no
                          mass anywhere.

Cold / warm: a cell with no settled mass at decision time reads the
flat Beta(1, 1); a warm cell reads the receipt's shrunk (alpha, beta).
The face reports the cold and warm curves separately.

Determinism: the estimator's sampling stream is seeded from the decision
id, so a replayed ledger reproduces every number exactly.

Closed pathway (G-factor ruling recorded in the tracker): the regret
scoreboard stays a READ-ONLY face — no behavioral consumer shapes a
decision. The pre-registered 2^3 ablation matrix measured the G factor
at exactly zero (every G=1 arm equals its G=0 twin; leave-one-out G =
0.0); the ruling is to keep it that way: the reward posteriors are the
only learning signal, regret is the yardstick that measures them (curve
+ calibration error), never a control input. Wiring a regret-conditioned
next-chain pathway would be a fresh behavioral law with its own
pre-registration, not a silent wiring of this face.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from collections.abc import Mapping
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kunglao_log import warn  # canonical warn: ONE implementation

from rlvr import consolidated_ledger as _cl  # the ledger append/read face
from rlvr import learning_seal as _seal  # every ledger row seals
from rlvr import q_cells  # the single posterior store + raw settlement rows

SELECTION_SCHEMA = "dispatch-selection/1"
RECEIPT_SCHEMA = "dispatch-selection-receipt/1"
CURVE_SCHEMA = "regret-curve/1"

#: Monte Carlo draws per decision (paired over the same stream, so one
#: candidate has exactly zero regret; 256 keeps the standard error of a
#: Beta(1, 1) maximum well under 0.02)
DEFAULT_MC_DRAWS = 256

_TELEMETRY_FAMILY = "telemetry"
_ROUND = 6

#: the valuation-factor keys the selection law multiplies (the writer's
#: _factor_product operands, read back from the receipt unchanged)
FACTOR_KEYS = (
    "evidence_factor",
    "dag_factor",
    "hypothesis_factor",
    "deps_factor",
    "negative_factor",
)


def _code_version() -> str:
    """The receipt's code version (the join key's provenance stamp)."""
    try:
        import template_version  # noqa: PLC0415 — scripts-top leaf

        return str(template_version.read_skill_version())
    except (ImportError, OSError, ValueError, RuntimeError) as exc:
        warn("rlvr.regret.code_version", f"{type(exc).__name__}: {exc}")
        return "unknown"


def _stream_seed(decision_id: str) -> int:
    """The estimator's rng seed: a stable digest of the decision id —
    the same decision replays the identical draw stream."""
    digest = hashlib.sha256(str(decision_id or "").encode("utf-8")).hexdigest()
    return int(digest[:16], 16)


def _image(credit: float) -> float:
    """One update-rule image: p = (r + 1) / 3 over the signed rail,
    clamped into [0, 1] — the exact mapping ``q_cells._reward_image``
    banks on the fold."""
    return min(1.0, max(0.0, (float(credit) + 1.0) / 3.0))


def _rail_outcome(row: Mapping) -> bool:
    """Whether a settlement-family row is a rail reward the one update
    rule banks: ``source == "settlement"``, an outcome credit kind (or
    no kind column), and outside the trace information band the fold
    admits nothing from. Credit-amendment rows carry signed bookkeeping
    deltas, never a rail reward — (r+1)/3 on a delta is meaningless."""
    if str(row.get("source") or "") != "settlement":
        return False
    kind = str(row.get("credit_kind") or "")
    if kind and kind not in q_cells.OUTCOME_CREDIT_KINDS:
        return False
    credit = row.get("credit")
    if isinstance(credit, bool) or not isinstance(credit, (int, float)):
        return False
    return not (0.0 < float(credit) <= q_cells.OBSERVATION_BAND_CEIL)


class ReceiptLedger:
    """The append face over the ``dispatch-selection/1`` receipt stream.

    One row per decision (append-only, telemetry family): the full
    selection receipt plus ``decision_id``, ``seed`` and
    ``code_version``. The pending record stays newest-wins; this ledger
    keeps every decision reachable for the settlement join."""

    def __init__(self, ws):
        self.ws = Path(ws)

    def append(self, selection, *, decision_id, seed=None) -> bool:
        """Append the full selection receipt; False + one warn on
        garbage input or a refused append, never a raise."""
        try:
            c_dec = str(decision_id or "").strip()
            if not c_dec or not isinstance(selection, Mapping):
                warn(
                    "rlvr.regret.receipt", "refused: decision_id and a receipt mapping are required"
                )
                return False
            if str(selection.get("schema") or "") != SELECTION_SCHEMA:
                warn(
                    "rlvr.regret.receipt",
                    f"{c_dec}: not a {SELECTION_SCHEMA} receipt "
                    f"(schema={selection.get('schema')!r})",
                )
                return False
            if not str(selection.get("chosen") or "").strip():
                warn("rlvr.regret.receipt", f"{c_dec}: receipt chose no claim — not appended")
                return False
            row = dict(selection)
            row["schema"] = RECEIPT_SCHEMA
            row["decision_id"] = c_dec
            row["seed"] = seed if seed is not None else selection.get("seed")
            row["code_version"] = _code_version()
            return bool(_cl.append(self.ws, _TELEMETRY_FAMILY, _seal.sign_row(row)))
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            warn("rlvr.regret.receipt", f"{type(exc).__name__}: {exc}")
            return False

    def rows(self) -> list[dict]:
        """Every trusted receipt row, append order (tolerant read)."""
        try:
            return [
                r
                for r in _seal.trusted_rows(
                    _cl.read(self.ws, _TELEMETRY_FAMILY), op="rlvr.regret.receipts"
                )
                if isinstance(r, dict) and str(r.get("schema") or "") == RECEIPT_SCHEMA
            ]
        except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            warn("rlvr.regret.receipts", f"{type(exc).__name__}: {exc}")
            return []


def append_receipt(ws, selection, *, decision_id, seed=None) -> bool:
    """Append one selection receipt (module facade over ReceiptLedger)."""
    return ReceiptLedger(ws).append(selection, decision_id=decision_id, seed=seed)


class BeliefRegretEstimator:
    """Per-decision belief regret and calibration inputs.

    u = theta * factor (the decision's cost is one value for every
    candidate, so it cancels in the selection argmax and in the regret).
    A cold candidate (no settled mass at decision time) reads the flat
    Beta(1, 1); a warm candidate reads the receipt's shrunk (alpha,
    beta). E[max u] and E[u_chosen] are the paired mean over the same
    seeded draws, so one candidate has exactly zero regret and a draw
    whose chosen arm is the belief leader has none either."""

    def __init__(self, *, draws: int = DEFAULT_MC_DRAWS):
        if isinstance(draws, bool) or not isinstance(draws, int) or draws < 1:
            raise ValueError(f"rlvr.regret: draws must be a positive int, got {draws!r}")
        self.draws = draws

    @staticmethod
    def _cell_mass(candidate: Mapping) -> float:
        """The candidate cell's settled mass (success + failure); zero
        is the cold cell."""
        cell = candidate.get("cell")
        if not isinstance(cell, Mapping):
            raise ValueError("receipt candidate carries no cell block")
        mass = 0.0
        for key in ("success", "failure"):
            value = cell.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"receipt candidate cell.{key} is not numeric")
            mass += float(value)
        return mass

    @classmethod
    def _belief(cls, candidate: Mapping) -> tuple[float, float]:
        """The decision-time (alpha, beta) to sample: the shrunk receipt
        parameters for a warm cell, the flat Beta(1, 1) for a cold one."""
        if cls._cell_mass(candidate) <= 0.0:
            return q_cells.BASE_ALPHA, q_cells.BASE_BETA
        cal = candidate.get("calibration")
        if not isinstance(cal, Mapping):
            raise ValueError("warm candidate carries no calibration block")
        alpha = cal.get("alpha")
        beta = cal.get("beta")
        for value in (alpha, beta):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not (float(value) > 0.0)
            ):
                raise ValueError(
                    "warm candidate calibration alpha/beta must be "
                    f"positive numbers, got alpha={alpha!r} beta={beta!r}"
                )
        return float(alpha), float(beta)

    @staticmethod
    def _factor(candidate: Mapping) -> float:
        """The selection law's valuation factor product (the same five
        keys; an absent key is the neutral 1.0)."""
        prior = candidate.get("prior")
        prior = prior if isinstance(prior, Mapping) else {}
        product = 1.0
        for key in FACTOR_KEYS:
            product *= float(prior.get(key) or 1.0)
        return product

    def _params(self, candidates: Mapping) -> dict[str, tuple[float, float, float]]:
        """Per-candidate (alpha, beta, factor) sampled at decision time."""
        params: dict[str, tuple[float, float, float]] = {}
        for claim in sorted(candidates):
            cand = candidates[claim]
            if not isinstance(cand, Mapping):
                raise ValueError(f"candidate {claim!r} is not a mapping")
            alpha, beta = self._belief(cand)
            params[claim] = (alpha, beta, self._factor(cand))
        return params

    def _paired_draws(
        self, params: Mapping, chosen: str, rng: random.Random
    ) -> tuple[float, float]:
        """Paired Monte Carlo over one stream: (sum of E[max u] draws,
        sum of u_chosen draws) — the same draws for every candidate."""
        best_sum = 0.0
        chosen_sum = 0.0
        for _ in range(self.draws):
            best = 0.0
            chosen_u = 0.0
            for claim in sorted(params):
                alpha, beta, factor = params[claim]
                u = rng.betavariate(alpha, beta) * factor
                if claim == chosen:
                    chosen_u = u
                if u > best:
                    best = u
            best_sum += best
            chosen_sum += chosen_u
        return best_sum, chosen_sum

    def per_decision(
        self, receipt, *, decision_id: str = "", true_p: Mapping | None = None
    ) -> dict:
        """One decision's block: belief regret, the chosen predicted
        posterior mean, the cold/warm mode and — when a true-p table is
        supplied — the true regret against that oracle table."""
        if not isinstance(receipt, Mapping):
            raise ValueError("receipt must be a mapping")
        candidates = receipt.get("candidates")
        if not isinstance(candidates, Mapping) or not candidates:
            raise ValueError("receipt carries no candidates")
        chosen = str(receipt.get("chosen") or "")
        if chosen not in candidates:
            raise ValueError(f"chosen {chosen!r} not among the candidates")
        params = self._params(candidates)
        rng = random.Random(_stream_seed(decision_id))
        best_sum, chosen_sum = self._paired_draws(params, chosen, rng)
        alpha_c, beta_c, _ = params[chosen]
        warm = self._cell_mass(candidates[chosen]) > 0.0
        block = {
            "mode": "warm" if warm else "cold",
            "n_candidates": len(params),
            "expected_best": round(best_sum / self.draws, _ROUND),
            "expected_chosen": round(chosen_sum / self.draws, _ROUND),
            "belief_regret": round((best_sum - chosen_sum) / self.draws, _ROUND),
            "predicted_mean": round(alpha_c / (alpha_c + beta_c), _ROUND),
            "true_regret": None,
            "mc_draws": self.draws,
        }
        if true_p is not None:
            block["true_regret"] = self._true_regret(chosen, params, true_p)
        return block

    @staticmethod
    def _true_regret(chosen: str, params: dict, true_p: Mapping) -> float:
        """The oracle gap max_i (p_i * factor_i) − p_chosen * factor_chosen
        against a preset true-p table (all candidates required)."""
        if not isinstance(true_p, Mapping):
            raise ValueError("true_p must be a {claim: p} mapping")
        missing = sorted(c for c in params if c not in true_p)
        if missing:
            raise ValueError(f"true_p is missing candidates: {missing}")
        true_u: dict[str, float] = {}
        for claim, (_, _, factor) in params.items():
            p = true_p[claim]
            if (
                isinstance(p, bool)
                or not isinstance(p, (int, float))
                or not (0.0 <= float(p) <= 1.0)
            ):
                raise ValueError(f"true_p[{claim!r}] must be a probability in [0, 1], got {p!r}")
            true_u[claim] = float(p) * factor
        return round(max(true_u.values()) - true_u[chosen], _ROUND)


class SettlementJoin:
    """The deterministic ledger join: decision_id -> dispatch_id from the
    chain ledger, dispatch_id -> realized p from the raw settlement rows
    (``q_cells.settlement_rows``). A synchronous chain's settlement rows
    carry their step ids (``<chain_id>-s<N>``), so a decision whose chain
    dispatch id has no rows resolves through the chain's step prefix.
    First match wins on the chain map, file order on the settlement rows;
    no wall clock anywhere."""

    def __init__(self, ws):
        self.ws = Path(ws)
        self._dispatch: dict[str, str] | None = None
        self._chains: dict[str, str] | None = None
        self._by_dispatch: dict[str, list[float]] | None = None

    def _dispatch_map(self) -> dict[str, str]:
        if self._dispatch is None:
            out: dict[str, str] = {}
            try:
                from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling

                views = rollout_chain.chains(self.ws)
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                warn("rlvr.regret.chains", f"{type(exc).__name__}: {exc}")
                views = []
            for view in views:
                if not isinstance(view, Mapping):
                    continue
                did = str(view.get("decision_id") or "")
                disp = str(view.get("dispatch_id") or "")
                if did and disp and did not in out:
                    out[did] = disp
            self._dispatch = out
        return self._dispatch

    def _chain_map(self) -> dict[str, str]:
        """decision_id -> chain_id from the same chain ledger read."""
        if self._chains is None:
            out: dict[str, str] = {}
            try:
                from rlvr import rollout_chain  # noqa: PLC0415 — lazy sibling

                views = rollout_chain.chains(self.ws)
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                warn("rlvr.regret.chain_map", f"{type(exc).__name__}: {exc}")
                views = []
            for view in views:
                if not isinstance(view, Mapping):
                    continue
                did = str(view.get("decision_id") or "")
                cid = str(view.get("chain_id") or "")
                if did and cid and did not in out:
                    out[did] = cid
            self._chains = out
        return self._chains

    def _settlement_map(self) -> dict[str, list[float]]:
        if self._by_dispatch is None:
            out: dict[str, list[float]] = {}
            try:
                rows = q_cells.settlement_rows(self.ws)
            except (ImportError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                warn("rlvr.regret.settlements", f"{type(exc).__name__}: {exc}")
                rows = []
            for row in rows:
                if not isinstance(row, Mapping) or not _rail_outcome(row):
                    continue
                disp = str(row.get("dispatch_id") or "")
                if not disp:
                    continue
                out.setdefault(disp, []).append(_image(float(row.get("credit"))))
            self._by_dispatch = out
        return self._by_dispatch

    def realizations(self, decision_id: str) -> tuple[float | None, int]:
        """The decision's realized p (mean of the raw settlement values
        of its dispatch, mapped through (r+1)/3) and the row count;
        (None, 0) when the decision has no settled dispatch."""
        key = str(decision_id or "")
        dispatch_id = self._dispatch_map().get(key)
        chain_id = self._chain_map().get(key)
        if not dispatch_id and not chain_id:
            return None, 0
        rows = self._settlement_map()
        images = rows.get(dispatch_id or "") or []
        if not images and chain_id:
            prefix = f"{chain_id}-"
            images = [image for disp, values in rows.items()
                      if disp.startswith(prefix) for image in values]
        if not images:
            return None, 0
        return round(sum(images) / len(images), _ROUND), len(images)


class RegretCurve:
    """The read face: a pure projection of the receipt ledger joined to
    the raw settlement rows. Zero state, zero inference — no file is
    written and the only sampling is the decision-seeded estimator."""

    def __init__(self, ws, *, estimator: BeliefRegretEstimator | None = None):
        self.ws = Path(ws)
        self.estimator = estimator or BeliefRegretEstimator()

    def build(self) -> dict:
        """The regret-curve face (see module docstring)."""
        receipts = ReceiptLedger(self.ws).rows()
        join = SettlementJoin(self.ws)
        decisions: list[dict] = []
        skipped = 0
        for row in receipts:
            decision_id = str(row.get("decision_id") or "")
            try:
                block = self.estimator.per_decision(row, decision_id=decision_id)
            except (ValueError, KeyError, TypeError) as exc:
                warn(
                    "rlvr.regret.curve",
                    f"{decision_id or '<no decision id>'}: {type(exc).__name__}: {exc}",
                )
                skipped += 1
                continue
            realized_p, n_rows = join.realizations(decision_id)
            decisions.append(
                {
                    "decision_id": decision_id,
                    "claim": str(row.get("chosen") or ""),
                    "family": str(row.get("family") or ""),
                    "anchor": str(row.get("anchor") or ""),
                    "mode": block["mode"],
                    "n_candidates": block["n_candidates"],
                    "belief_regret": block["belief_regret"],
                    "predicted_mean": block["predicted_mean"],
                    "realized_p": realized_p,
                    "calibration_error": (
                        round(block["predicted_mean"] - realized_p, _ROUND)
                        if realized_p is not None
                        else None
                    ),
                    "n_settled_rows": n_rows,
                }
            )
        return {
            "schema": CURVE_SCHEMA,
            "n_receipts": len(receipts),
            "n_decisions": len(decisions),
            "n_settled": sum(1 for d in decisions if d["realized_p"] is not None),
            "n_skipped": skipped,
            "cold": self._aggregate([d for d in decisions if d["mode"] == "cold"]),
            "warm": self._aggregate([d for d in decisions if d["mode"] == "warm"]),
            "decisions": decisions,
        }

    @staticmethod
    def _aggregate(rows: list[dict]) -> dict:
        """One mode's curve: counts, mean belief regret, the running
        cumulative belief regret and the calibration-error means."""
        n = len(rows)
        settled = [r for r in rows if r["realized_p"] is not None]
        cumulative: list[float] = []
        running = 0.0
        for row in rows:
            running += row["belief_regret"]
            cumulative.append(round(running, _ROUND))
        errors = [r["calibration_error"] for r in settled]
        return {
            "n_decisions": n,
            "n_settled": len(settled),
            "mean_belief_regret": (
                round(sum(r["belief_regret"] for r in rows) / n, _ROUND) if n else None
            ),
            "cumulative_belief_regret": cumulative,
            "mean_calibration_error": (
                round(sum(errors) / len(errors), _ROUND) if errors else None
            ),
            "mean_abs_calibration_error": (
                round(sum(abs(e) for e in errors) / len(errors), _ROUND) if errors else None
            ),
        }


def face(ws, *, estimator: BeliefRegretEstimator | None = None) -> dict:
    """The regret-curve face (module facade over RegretCurve)."""
    return RegretCurve(ws, estimator=estimator).build()


def to_json(face_doc) -> str:
    """Canonical byte-stable JSON of the face (sorted keys, no padding)."""
    return json.dumps(face_doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
