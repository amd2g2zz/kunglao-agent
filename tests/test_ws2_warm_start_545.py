# -*- coding: utf-8 -*-
"""tests/test_ws2_warm_start_545.py — WS2 cross-task posterior store +
keyed consumption (#545) RED-first pins: the warm start.

The honest framing (EXP-WS2-A, experiments/exp-ws2-pooling.md — local-only,
never committed): leave-one-workspace-out replay over the 12 real
2026-10-07 workspaces changed NO ranking anywhere (0/12) because the corpus
carries exactly ONE family (hypothesis-falsification). The store lands as
the MECHANISM (warm start, keyed consumption, declared-ride propensity,
holdout firewall); the re-ranking claim stays unproven at current N and the
PR says so.

What is pinned here:

  1. warm start: a second workspace on the same family starts NON-FLAT at
     its first dispatch — the store's λ=0.25-tempered rows enter ONLY as
     anchor mass (the cell_posterior anchor face), and the candidate
     receipt carries the additive ``posterior_store`` block (traceable,
     逐句可归因).
  2. the store NEVER writes into local cells: the warm sample leaves the
     workspace's own q-cell log untouched (per-workspace log stays
     authoritative for local cells).
  3. keyed consumption: ``fold`` groups by the 4-dim ``arm_key`` column
     (dual-written since WS1 #543); old logs without arm_key fall back to
     method_family (the dual-write tolerance mirrored); ``family_mass``
     and therefore the termination alive-face keep reading by FAMILY
     (prefix face over arm keys).
  4. λ tempering is real: the pool masses are LAMBDA-scaled (imported
     from meta_arms, never duplicated).
  5. store-root resolution: env KUNGLAO_POSTERIOR_STORE overrides the
     default skill-dir patterns path; reads are tolerant (missing/corrupt
     = empty, fail-open with the canonical warn).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from e2e import checkpoints  # noqa: E402
from rlvr import meta_arms  # noqa: E402
from rlvr import q_cells  # noqa: E402
from rlvr import strategy_store  # noqa: E402

FAM_WARM = "kdf-chain-reconstruction"      # has store rows
FAM_COLD = "obfuscation-peeling"           # no store rows


def _store_rows(ws_id: str, n_fail: int) -> list[dict]:
    return [{
        "schema": strategy_store.STORE_SCHEMA,
        "ts": "2026-10-07T00:00:00Z",
        "workspace_id": ws_id,
        "arm_key": f"{FAM_WARM}|facts_snapshot|none|1",
        "method_family": FAM_WARM,
        "feature_key": "none",
        "fingerprint": "fp000011112222",
        "status": "TIMEOUT",
        "credit": 0.0,
        "censored": False,
        "facts_citing": 2,
        "propensity": 1.0,
        "phi_delta": None,
        "provenance": {"dispatch_id": f"C-{i:03d}"},
    } for i in range(1, n_fail + 1)]


def _seed_donor(ws):
    """Stage warm rows from ANOTHER workspace into the
    workspace-under-test's own store (the leave-one-out shape: own rows
    never pool; foreign-stamped rows do). The store is workspace-local
    (cross-project off) — a donor's rows reach a workspace only as
    staged fixture data inside it."""
    for row in _store_rows("ws-donor", 4):
        strategy_store.append_row(ws, row)


# --------------------------------------------------------------- 1. warm start

def test_second_workspace_starts_warm_nonflat_and_traceable(
        tmp_path):
    """A fresh workspace's FIRST candidates are non-flat: the warm family
    borrows anchor mass from the store (alpha+beta > 2), the cold family
    stays the wide Beta(1,1) (alpha == beta == 1), and the warm family's
    receipt block names the exact store rows (traceable)."""
    ws = tmp_path / "ws-second"
    ws.mkdir()
    _seed_donor(ws)
    from rlvr import priors
    (ws / "task_spec.yaml").write_text("family: static-replay\n")
    priors.seed_intake_prior(ws, families=[FAM_WARM, FAM_COLD])
    _fam, receipt = checkpoints._sample_envelope_family(ws)
    assert receipt is not None, "the first dispatch must sample"
    cands = receipt["candidates"]
    warm, cold = cands[FAM_WARM], cands[FAM_COLD]
    assert warm["alpha"] + warm["beta"] > 2.0, \
        "warm family must borrow store anchor mass at the first dispatch"
    assert cold["alpha"] == 1.0 and cold["beta"] == 1.0, \
        "a family with no store rows stays the wide Beta(1,1)"
    block = warm.get("posterior_store")
    assert isinstance(block, dict) and block.get("rows") == 4, \
        "the receipt must trace the warm mass to the store rows"
    assert "posterior_store" not in cold, \
        "a zero-mass pool never rides the receipt"


# ------------------------------------------------- 2. never writes local cells

def test_warm_read_never_writes_local_cells(tmp_path):
    ws = tmp_path / "ws-warm"
    ws.mkdir()
    _seed_donor(ws)
    checkpoints._sample_envelope_family(ws)
    log = ws / "runs" / "q-cell-log.jsonl"
    assert not log.exists() or not log.read_text(encoding="utf-8").strip(), \
        "the store read must never write into the local q-cell log"


# ------------------------------------------------------- 3. keyed consumption

def _obs(sig, fam, credit, arm_key=None):
    return {"schema": q_cells.OBS_SCHEMA, "ts": "2026-10-07T00:00:00Z",
            "source": "settlement", "signature_hash": sig,
            "method_family": fam, "claim": None, "agent": None,
            "credit": credit, "arm_key": arm_key}


def test_fold_groups_by_arm_key_and_family_mass_keeps_prefix_face():
    sig = "aaaa0000aaaa"
    rows = [
        _obs(sig, "famA", 1.0, arm_key="famA|full|replay|2"),
        _obs(sig, "famA", 0.0, arm_key="famA|minimal|none|1"),
        # #804 de-compat: the third row (arm_key=None) used to fall back
        # to the bare family cell — retired; it banks nothing and counts
        # in Fold.unkeyed (pinned exhaustively in test_decompat_804.py).
        _obs(sig, "famA", 0.0, arm_key=None),
    ]
    view = q_cells.fold(q_cells.InMemoryStore(rows), gamma=1.0)
    assert set(k[1] for k in view.cells) == {
        "famA|full|replay|2", "famA|minimal|none|1"}, \
        "cells group by the 4-dim arm_key; the unkeyed row is the loud gap"
    assert view.unkeyed == 1
    s, f = view.family_mass("famA")
    # #804: the unkeyed row no longer feeds the bare family cell, so the
    # family mass is the two KEYED cells only.
    assert s == 1.0 and f == 1.0, \
        "family_mass pools every arm_key cell whose family part matches"


def test_cell_posterior_pools_the_legacy_fallback_cell():
    """#804 de-compat REVERSAL of the former tolerance pin: the bare
    family cell never pools into a keyed local read — see
    test_decompat_804.py::test_keyed_local_read_never_pools_the_bare_
    family_cell for the exact-mass pin."""
    sig = "bbbb0000bbbb"
    view = q_cells.fold(q_cells.InMemoryStore(
        [_obs(sig, "famB", 1.0, arm_key=None)]), gamma=1.0)
    assert view.unkeyed == 1 and view.cells == {}, \
        "an unkeyed row banks nowhere; the keyed lookup sees an empty cell"
    a, b = q_cells.cell_posterior(
        view, sig, "famB", arm_key="famB|full|replay|2")
    assert (a, b) == (1.0, 1.0), \
        "no legacy pooling: the keyed read stands on the wide prior"


def test_old_logs_without_arm_key_fold_unchanged():
    """#804 de-compat REVERSAL: old-log rows without arm_key no longer
    fold at the family key — they are the loud Fold.unkeyed gap."""
    sig = "cccc0000cccc"
    view = q_cells.fold(q_cells.InMemoryStore(
        [_obs(sig, "famC", 1.0), _obs(sig, "famC", 0.0)]), gamma=1.0)
    assert view.cells == {} and view.unkeyed == 2, \
        "unkeyed old-log rows: no cells, counted gap"


# ------------------------------------------------------------ 4. λ tempering

def test_warm_pools_are_lambda_tempered(tmp_path):
    ws = tmp_path / "ws-any"
    ws.mkdir()
    _seed_donor(ws)
    pools = strategy_store.warm_pools(ws, [FAM_WARM])
    pool = pools[FAM_WARM]
    assert pool.rows == 4
    assert pool.failure == pytest.approx(meta_arms.LAMBDA * 4.0), \
        "cross-task rows enter at the LAMBDA temper, never full weight"
    assert pool.success == 0.0


# ------------------------------------------------------- 5. root resolution

def test_store_root_resolves_inside_the_workspace(tmp_path, monkeypatch):
    """issue-1005: the root is the workspace's own store dir; an env
    override INSIDE the workspace is honored, one OUTSIDE is refused
    (cross-project off) and the workspace default is used."""
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.delenv("KUNGLAO_POSTERIOR_STORE", raising=False)
    assert strategy_store.store_root(ws) == ws / "runs" / "posterior"
    inside = ws / "runs" / "alt"
    monkeypatch.setenv("KUNGLAO_POSTERIOR_STORE", str(inside))
    assert strategy_store.store_root(ws) == inside
    monkeypatch.setenv("KUNGLAO_POSTERIOR_STORE",
                       str(tmp_path / "outside-store"))
    assert strategy_store.store_root(ws) == ws / "runs" / "posterior"


def test_workspace_ids_do_not_collide_for_same_named_workspaces(tmp_path):
    """The workspace identity digest separates same-named workspaces in
    different parents (the former directory-name identity aliased
    them)."""
    a = tmp_path / "a" / "ws"
    b = tmp_path / "b" / "ws"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    assert strategy_store.workspace_id_of(a) != \
        strategy_store.workspace_id_of(b)
    assert strategy_store.workspace_id_of(a) == \
        strategy_store.workspace_id_of(a)


def test_store_read_tolerant_on_missing_and_corrupt(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert strategy_store.load_rows(ws) == []
    store = ws / "runs" / "posterior"
    store.mkdir(parents=True)
    (store / "knowledge-store.jsonl").write_text(
        "{not json}\n"
        + json.dumps({"schema": "posterior-store/1",
                      "workspace_id": "w"}) + "\n",
        encoding="utf-8")
    rows = strategy_store.load_rows(ws)
    assert len(rows) == 1, "corrupt rows skip, valid rows survive"
