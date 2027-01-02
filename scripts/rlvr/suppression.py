# -*- coding: utf-8 -*-
"""rlvr/suppression.py — the replay-before-hard-suppression guard (#1306).

Before a family's sampling weight in a scenario drops below the warn
floor (the exclusion level), the settlement ledger
(``runs/experience.jsonl``) is replayed for that family: a family with
PROVEN production history is capped at warn level — a sampling penalty,
never exclusion — while a family with no history suppresses to
exclusion.

The replay is a deterministic projection over the ledger rows (no
state, no inference): the evidence document lists the PROVEN receipts
that justified a cap and carries the sample size with the rule-of-three
upper bound on the PROVEN rate (the ``0-on-n`` shape when no PROVEN
receipt exists).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence

#: the warn floor (exclusion level): a family whose posterior mean
#: sampling weight sits below this number is exclusion-level suppressed
#: unless the replay finds PROVEN production history; the warn level is
#: the capped sampling weight a history-backed suppression lands on
WARN_FLOOR = 0.3

#: the rule-of-three multiplier for the 0-on-n upper bound on the rate
RULE_OF_THREE = 3.0

#: the claim-settlement status a PROVEN production receipt carries
PROVEN_STATUS = "PROVEN"

#: the claim-level A1 settlement row kind
A1_KIND = "a1_reward"

REPLAY_SCHEMA = "suppression-replay/1"


def _row_family(row: Mapping) -> str:
    """The row's method family: the explicit column, else the arm key's
    family segment."""
    family = str(row.get("method_family") or "").strip()
    if family:
        return family
    arm = str(row.get("arm_key") or "").strip()
    return arm.split("|", 1)[0] if arm else ""


def _is_proven(row: Mapping) -> bool:
    """One PROVEN production outcome row: the claim-level A1 settlement
    row whose settlement kind is the PROVEN terminal."""
    if str(row.get("credit_kind") or "") != A1_KIND:
        return False
    block = row.get("reward_block")
    if not isinstance(block, Mapping):
        return False
    return str(block.get("settlement_kind") or "").strip().upper() \
        == PROVEN_STATUS


def _receipt_id(row: Mapping) -> str:
    return str(row.get("dispatch_id") or row.get("claim")
               or row.get("ts") or "")


class SuppressionReplay:
    """The deterministic settlement-ledger replay for ONE family.

    ``rows`` is the trusted experience-row sequence (the ledger is the
    only input — replaying the same rows yields the same document and
    digest).
    """

    def __init__(self, family: str, rows: Sequence[Mapping]) -> None:
        self.family = str(family)
        observations = 0
        receipts: list[str] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            if _row_family(row) != self.family:
                continue
            observations += 1
            if _is_proven(row):
                receipts.append(_receipt_id(row))
        self.sample_size = observations
        self.proven_receipts = sorted(set(r for r in receipts if r))
        self.proven_count = len(receipts)

    @property
    def has_history(self) -> bool:
        """True when the family ever produced a PROVEN outcome."""
        return bool(self.proven_receipts)

    def upper_bound(self) -> float:
        """The sample-size bound on the PROVEN rate: the observed rate
        when history exists, else the rule-of-three 0-on-n bound ``3/n``
        (1.0 on an empty sample)."""
        n = self.sample_size
        if n <= 0:
            return 1.0
        if self.proven_count <= 0:
            return round(min(1.0, RULE_OF_THREE / n), 6)
        return round(min(1.0, self.proven_count / n), 6)

    def bound_shape(self) -> str:
        return "rule-of-three" if not self.proven_receipts else "observed"

    def to_doc(self) -> dict:
        """The evidence document (byte-deterministic for the same rows)."""
        doc = {
            "schema": REPLAY_SCHEMA,
            "family": self.family,
            "proven_receipts": list(self.proven_receipts),
            "proven_count": self.proven_count,
            "sample_size": self.sample_size,
            "proven_rate": round(
                (self.proven_count / self.sample_size)
                if self.sample_size else 0.0, 6),
            "upper_bound": self.upper_bound(),
            "bound_shape": self.bound_shape(),
        }
        canonical = json.dumps(doc, sort_keys=True, ensure_ascii=False)
        doc["digest"] = hashlib.sha256(
            canonical.encode("utf-8")).hexdigest()[:16]
        return doc


def suppressed_level(mean_weight: float) -> bool:
    """True when a family's posterior mean sampling weight sits at the
    exclusion level (below the warn floor)."""
    return float(mean_weight) < WARN_FLOOR


def apply_suppression_guard(weights: Mapping[str, float],
                            mean_weights: Mapping[str, float],
                            rows: Sequence[Mapping]
                            ) -> tuple[dict[str, float], dict[str, dict]]:
    """Replay-before-hard-suppression over one draw's family weights.

    ``weights`` are the drawn per-family sampling weights and
    ``mean_weights`` the posterior mean weight ``E[theta]·multiplier``
    (the suppression gauge). Every family whose mean weight sits below
    the warn floor re-enters the decision: a PROVEN production history
    caps the suppression at warn level — the weight lands on the warn
    floor, a sampling penalty, never exclusion — and no history
    suppresses to exclusion (weight 0.0). Returns ``(weights_out,
    decisions)`` with the evidence document per suppressed family.
    """
    out: dict[str, float] = {}
    decisions: dict[str, dict] = {}
    for family, weight in weights.items():
        w = float(weight)
        gauge = float(mean_weights.get(family, w))
        if not suppressed_level(gauge):
            out[family] = w
            continue
        replay = SuppressionReplay(family, rows)
        if replay.has_history:
            out[family] = WARN_FLOOR
            level = "warn"
        else:
            out[family] = 0.0
            level = "excluded"
        decisions[family] = {
            "level": level,
            "mean_weight": round(gauge, 6),
            "weight_before": round(w, 6),
            "weight_after": round(out[family], 6),
            "replay": replay.to_doc(),
        }
    return out, decisions


def guard_draw(weights: Mapping[str, float],
               draw_params: Mapping[str, tuple],
               rows: Sequence[Mapping]
               ) -> tuple[dict[str, float], dict[str, dict]]:
    """The sampler seam: the suppression gauge per family is the
    posterior mean weight ``E[theta]·multiplier`` read off the draw's
    (alpha, beta, multiplier) parameters."""
    mean_weights = {
        family: (params[0] / (params[0] + params[1])) * params[2]
        for family, params in draw_params.items()}
    return apply_suppression_guard(weights, mean_weights, rows)


def zero_excluded(selected: Mapping[str, float],
                  guard: Mapping[str, dict]) -> dict[str, float]:
    """Excluded families carry zero selection probability; the rest
    renormalize over the surviving support."""
    out = {f: (0.0 if (guard.get(f) or {}).get("level") == "excluded"
               else float(p)) for f, p in selected.items()}
    total = sum(out.values())
    return ({f: v / total for f, v in out.items()} if total > 0.0 else out)


def main(argv: list[str] | None = None) -> int:
    del argv  # no CLI: the sampler consumes the guard directly
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
