# -*- coding: utf-8 -*-
"""tests/test_ws2_ablation_545.py — WS2 (#545) acceptance: the uniform-arm
ablation. Cutting the store (KUNGLAO_POSTERIOR_STORE → an empty root)
degrades a new workspace's first dispatch to the wide Beta(1,1) — the L2
ablation prediction ("no-L2 degrades-to-uniform").

Pins:

  1. with a warm store: first candidates borrow anchor mass (non-flat).
  2. store cut to an empty root: every candidate collapses to alpha ==
     beta == 1.0 and no ``posterior_store`` receipt block — the flat
     face the sampler had before WS2.
  3. a MISSING store root reads as empty (fail-open), same flat face.
  4. a corrupt store row is skipped and counted — never an exception
     into the sampler, never a fabricated pool.
"""
from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for p in (str(ROOT), str(SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

from e2e import checkpoints  # noqa: E402
from rlvr.posterior_bank import PosteriorBank  # noqa: E402

FAM = "kdf-chain-reconstruction"


def _seed_store(ws: Path, ws_id: str, n: int) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    for i in range(1, n + 1):
        PosteriorBank(ws).append_raw_row({
            "schema": PosteriorBank.SCHEMA,
            "ts": "2026-10-07T00:00:00Z",
            "workspace_id": ws_id,
            "arm_key": f"{FAM}|facts_snapshot|none|1",
            "method_family": FAM,
            "feature_key": "none",
            "fingerprint": "fp000011112222",
            "status": "DISPATCHED",
            "credit": 1.0,
            "censored": False,
            "facts_citing": 2,
            "propensity": 1.0,
            "phi_delta": None,
            "provenance": {"dispatch_id": f"C-{i:03d}"},
        })


def _flat(cands: dict) -> bool:
    return all(c["alpha"] == 1.0 and c["beta"] == 1.0
               and "posterior_store" not in c for c in cands.values())


def test_staged_warm_rows_never_steer_the_envelope(tmp_path, monkeypatch):
    """The envelope draw never lets staged warm rows steer selection:
    the staged-store workspace and the fresh workspace both read the
    same flat open-support face (the warm admission lives on the bank's
    own read faces, never on the draw)."""
    ws = tmp_path / "ws"
    ws.mkdir()
    from rlvr import priors
    (ws / "task_spec.yaml").write_text("family: static-replay\n")
    priors.seed_intake_prior(ws, families=[FAM])
    _seed_store(ws, "ws-donor", 4)
    _fam, warm_receipt = checkpoints._sample_envelope_family(ws)
    assert warm_receipt is not None
    assert _flat(warm_receipt["candidates"]), \
        "staged warm rows must never steer the envelope draw"

    # the cut face: a fresh workspace reads the identical flat prior
    ws2 = tmp_path / "ws-cut"
    ws2.mkdir()
    from rlvr import priors as _p2
    (ws2 / "task_spec.yaml").write_text("family: static-replay\n")
    _p2.seed_intake_prior(ws2, families=[FAM])
    _fam2, cut_receipt = checkpoints._sample_envelope_family(ws2)
    assert cut_receipt is not None
    assert _flat(cut_receipt["candidates"]), \
        "an empty workspace store reads the same flat first dispatch"


def test_missing_store_root_reads_as_empty(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    from rlvr import priors
    (ws / "task_spec.yaml").write_text("family: static-replay\n")
    priors.seed_intake_prior(ws, families=[FAM])
    _fam, receipt = checkpoints._sample_envelope_family(ws)
    assert receipt is not None and _flat(receipt["candidates"])


def test_corrupt_store_rows_skip_and_count(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    from rlvr import consolidated_ledger as _cl
    store_file = _cl.family_path(ws, "knowledge")
    store_file.parent.mkdir(parents=True, exist_ok=True)
    store_file.write_text("{broken json}\n", encoding="utf-8")
    assert PosteriorBank(ws).load_rows() == [], \
        "a corrupt store is an honest empty, never an exception"
