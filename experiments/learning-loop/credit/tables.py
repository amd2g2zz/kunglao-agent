# -*- coding: utf-8 -*-
"""learning-loop.credit.tables — the SIM's own evidence-pricing table.

The production evidence-pricing ladder (``rlvr.step_credit``) retired
with the synchronous environment segment: the settle face prices steps
through the A1 quadrant rule now, and the retired module is gone. The
SIM keeps its own closed classification + weights table here so its
scenario battery stays runnable — experiment-local policy constants,
never production faces.
"""
from __future__ import annotations

#: the verification classes (the sim's closed vocabulary)
CROSS_VALIDATED = "cross_validated"
UNVERIFIED = "unverified"
REFUTED = "refuted"

#: the class -> credit rungs (the sim's own table; the production
#: module that owned it is gone)
CREDIT_BY_CLASS = {
    CROSS_VALIDATED: 1.0,
    UNVERIFIED: 0.3,
    REFUTED: 0.0,
}

#: the register statuses each class admits
CROSS_VALIDATED_STATUSES = frozenset({"PROVEN", "VERIFIED", "NEGATIVE"})
REFUTED_STATUSES = frozenset({"REFUTED"})

#: the verify-note gate words
RED_GATE = "fails"
GREEN_GATE = "passes"


def classify_verification(status, verify_status) -> str:
    """The sim's closed classification: the register status x the
    verify-note gate word -> one class token (fail-closed to unverified)."""
    st = str(status or "").strip().upper()
    vs = str(verify_status or "").strip().lower()
    if vs == RED_GATE or st in REFUTED_STATUSES:
        return REFUTED
    if vs == GREEN_GATE and st in CROSS_VALIDATED_STATUSES:
        return CROSS_VALIDATED
    return UNVERIFIED
