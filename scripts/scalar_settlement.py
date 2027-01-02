# -*- coding: utf-8 -*-
"""scalar_settlement.py — the #420 Phase-2 adapter shim.

The implementation body lives in ``rlvr.scalar`` (issue #420 Phase 2:
consolidation into the unified RLVR package, per scripts/rlvr/README.md).
This module is the explicit re-export surface only — no logic — so the
surviving importer (scripts/gap_notes.py) keeps working unchanged. The
package is the truth; the shim is the compat surface.
"""
from __future__ import annotations

from rlvr.scalar import (  # noqa: F401 — the shim surface
    classify_tier, clamp_credit, extract_dimensions, fact_artifacts,
    normal_gamma_update, merge_normal_gamma_posts, scalar_observations,
    rail_of, tuples, settle_workspace_scalars,
    validate_verdict_doc, apply_trajectory_settlement,
    resolvable_registry)




if __name__ == "__main__":  # pragma: no cover — library module
    print(__doc__)
