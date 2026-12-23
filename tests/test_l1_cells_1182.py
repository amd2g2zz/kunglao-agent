# -*- coding: utf-8 -*-
"""tests/test_l1_cells_1182.py — the live L1 value-cell read/fold face.

The successor of the retired L1 module keeps what the planner consumes:
the observation store, the DTS-discounted fold over existing history, the
Beta posteriors and draws, the seed source, and the offline table. The
rollout-return recording face is retired with the frozen layer.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import l1_cells  # noqa: E402

SIG = "abcdef012345"


def _ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def test_store_append_and_read(tmp_path) -> None:
    ws = _ws(tmp_path)
    out = l1_cells.record_observation(
        ws, SIG, "dispatch", 1.0, claim="C-1", steps=2)
    assert out["appended"] is True
    store = l1_cells.default_store(ws)
    assert l1_cells.has_observations(store)
    (row,) = store.observations()
    assert row["schema"] == l1_cells.OBS_SCHEMA
    assert row["state_signature"] == SIG
    assert row["return"] == 1.0


def test_fold_splits_positive_and_negative_returns(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert l1_cells.record_observation(ws, SIG, "dispatch", 1.0)["appended"]
    assert l1_cells.record_observation(ws, SIG, "dispatch", -0.5)["appended"]
    fold = l1_cells.fold(l1_cells.default_store(ws), gamma=0.5)
    cell = fold.cell(SIG, "dispatch")
    # newest row weight 1.0 (failure 0.5), older row weight 0.5
    assert cell.success == 0.5
    assert cell.failure == 0.5
    assert cell.n == 2


def test_posterior_and_sample_draw(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert l1_cells.record_observation(ws, SIG, "dispatch", 1.0)["appended"]
    fold = l1_cells.fold(l1_cells.default_store(ws))
    alpha, beta = l1_cells.cell_posterior(fold, SIG, "dispatch")
    assert alpha == 2.0 and beta == 1.0
    draw = l1_cells.sample_value(fold, SIG, "dispatch", random.Random(7))
    assert 0.0 < draw < 1.0


def test_seed_state_is_deterministic(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert l1_cells.record_observation(ws, SIG, "dispatch", 1.0)["appended"]
    rng_a, round_a = l1_cells.seed_state(ws)
    rng_b, round_b = l1_cells.seed_state(ws)
    assert round_a == round_b
    assert rng_a.random() == rng_b.random()


def test_value_table_is_the_offline_report(tmp_path) -> None:
    ws = _ws(tmp_path)
    assert l1_cells.record_observation(ws, SIG, "dispatch", 1.0)["appended"]
    table = l1_cells.value_table(ws)
    assert table["schema"] == l1_cells.TABLE_SCHEMA
    (cell,) = table["cells"]
    assert cell["state_signature"] == SIG
    assert cell["action_kind"] == "dispatch"
    assert cell["n"] == 1


def test_sample_value_matches_the_bare_betavariate_draw(tmp_path) -> None:
    """The sampling face is the bare Beta draw with the caller's rng:
    the planner's seam delegates here, so the identity is pinned."""
    ws = _ws(tmp_path)
    assert l1_cells.record_observation(ws, SIG, "dispatch", 1.0)["appended"]
    fold = l1_cells.fold(l1_cells.default_store(ws))
    alpha, beta = l1_cells.cell_posterior(fold, SIG, "dispatch")
    assert l1_cells.sample_value(fold, SIG, "dispatch", random.Random(7)) == \
        random.Random(7).betavariate(alpha, beta)
