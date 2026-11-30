# -*- coding: utf-8 -*-
"""The mock-unit-v1 oracle client: a strict-era mechanical checker.

The implementation-under-test for the fixture unit's armed case: it
proves liveness (the strict-era contract) and answers the case's
single expected field from the artifact bytes. The artifact path is
resolved against the workspace root (the client's own location:
``<ws>/oracle/client.py`` -> parents[1] is the workspace), so the case
runs without any cwd coupling.
"""
from __future__ import annotations

from pathlib import Path

LIVENESS_CONTRACT = 2
LIVENESS_MARKER = "liveness_marker"
LIVENESS_ALIVE = "alive"

#: the deterministic fixture payload (evidence/blob.bin's exact bytes)
PAYLOAD = b"KUNGLAO-PROBE-PAYLOAD-0123456789ABCDEF\n"


def compute(params: dict) -> dict:
    ws = Path(__file__).resolve().parents[1]
    artifact = ws / str(params.get("artifact") or "")
    return {
        "liveness_marker": LIVENESS_ALIVE,
        "artifact_present": artifact.read_bytes() == PAYLOAD,
    }
