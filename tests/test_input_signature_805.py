#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_input_signature_805.py — input-signature persistence as a
shared primitive (issue 805, task 2).

The #750 round-close input-signature gate (verification_ladder — the RC1
fix) was site-local: the silence-on-no-change discipline lived and died
in one function. This file pins the extracted shared primitive
(scripts/input_signature.py) and its adoption:

  - the primitive: canonical signature + doc-carried and state-carried
    suppression checks (immutable stamping — a new doc, never mutation);
  - T2 (the extraction source) migrates WITHOUT behavior change: the
    unchanged shape still persists and emits nothing;
  - digest_build.write_digest — previously an UNCONDITIONAL write —
    defaults to signature-gated persistence;
  - the policy-state projection keeps its silence-on-unchanged contract,
    now flowing through the shared primitive;
  - PIN: the periodic faces [t2, digest] emit/persist
    NOTHING on an unchanged input signature — the system-wide honest
    idle, not a per-site accident.

Adjudicated exceptions (declared, not silent): the statusline snapshot
FILE stays fresh-by-design (#801: display truth; only its ledger EVENT is
value-gated) and rank_feeds stays per-run (#801 R2b: the replay spine).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts"))

