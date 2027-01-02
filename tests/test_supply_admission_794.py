#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_supply_admission_794.py — #794 admission with teeth.

The dispatch-gate eligibility face: a claim cannot reach dispatch without
>= 1 OPEN hypothesis linked to it (claim_id map face, or the register's
hypothesis_ref face) carrying >= 1 non-empty candidate.

Teeth scope (owner task directive 2026-10-24 — the panel's Phase-1
advisory is superseded for THIS face):
  store READABLE + no linked open hypothesis -> REJECT (exit 2,
  evidence-class charter face) with guidance naming the fix;
  store UNREADABLE -> fail-open (WARN + hypothesis_supply_fail_open trace),
  the #103/#801 scope retained for outages only.

Sleeping faces: hypotheses/ carrier absent (pre-#538 workspace), claim not
in the register, verifier-remediation dispatches (#237 D2 honest path).
"""
from __future__ import annotations

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------- fixtures ----------

def _write_yaml(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True,
                                   sort_keys=False), encoding="utf-8")


# ---------- 1. the teeth ----------

# ---------- 2. fail-open retained ONLY for the unreadable carrier -------

# ---------- 3. sleeping faces ----------

# ---------- 4. the wiring: the full gate blocks end-to-end --------------

