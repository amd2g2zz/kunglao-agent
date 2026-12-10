# -*- coding: utf-8 -*-
"""rlvr/transition_ledger.py — the frozen transition-history read face.

The trajectory-credit layer is frozen: no new transition rows are ever
produced. The rows already on disk stay readable — OPE comparison, the
disposition producer, the expansion reader, the execution-evidence scan,
and the orphan sweep all read them. This module is that read-only face.

The write face (the transition close and its policy math) was retired
with the frozen layer; nothing here appends.
"""
from __future__ import annotations

from rlvr import consolidated_ledger as _cl
from rlvr import learning_seal as _seal

#: the row stamp inside runs/experience.jsonl (the consolidated file's
#: multi-schema attribution).
TRANSITION_SCHEMA = "transition/1"


def read_transitions(ws) -> list[dict]:
    """All transition rows, oldest first; absent = []. Backed by the
    consolidated experience family (append order IS chronology). When the
    learning channel is armed only seal-valid rows survive the read."""
    return _seal.trusted_rows(
        _cl.read(ws, "experience", schema_prefix="transition"),
        op="transition_ledger.read_transitions")


def verify_credit(verdict: str) -> float:
    """The verifier verdict -> settle credit the frozen history was closed
    with: verified / CONFIRMED bank 1.0; refuted, unverified-with-gap,
    timeout, and everything else bank 0.0."""
    return 1.0 if str(verdict).strip().lower() == "verified" \
        or str(verdict).strip().upper() == "CONFIRMED" else 0.0
