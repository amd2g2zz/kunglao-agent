#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_recipe_arms_695.py — issue #695: tool-chain recipe arms
(the learned-action substrate for tool choice).

Owner rulings: tool selection / tool-chain orchestration are first-class
actions of the controller, never a static table (2026-10-11); tool value
is context-dependent with no silver bullet, so the controller must learn
which toolchain to plan per situation, credited from outputs
(2026-10-14). This card is the v0.1.6 SUBSTRATE: arms + propensity +
trusted settlement attribution. Recommendation, never restriction — the
worker (frozen LLM) stays free; the recipe rides as an annotation.

The four faces pinned here:

1. ``test_dispatch_records_recipe_propensity_and_source`` — every
   approved dispatch's q-cell observation row carries
   ``{recipe_id, recipe_propensity, recipe_source}`` with source ∈
   sampled | declared | none (the #691 reconciliation shape, now at the
   tool-chain grain);
2. ``test_settlement_banks_credit_against_recipe_without_worker_narrative``
   — the settlement (``observe_settlement``, the #678 trusted chain)
   banks its credit against the DISPATCH-RECORDED recipe_id and never
   reads a worker narrative (a lying ``steps:`` line cannot move the
   bank — the #881 tool_value anti-pattern stays dead);
3. ``test_recipe_arms_floor_weight_never_deleted`` — every registered
   family carries >= 3 arms, every arm's sampling weight stays strictly
   positive after brutal failure mass (THETA_FLOOR — floored, never
   deleted, revivable) and the floored arm remains samplable;
4. ``test_no_new_reject_surface_for_tool_choice`` — a declared recipe
   that deviates from the gate's sampler draw (or an unregistered one)
   is a RECORDED decision (``recipe_deviation`` event), never a new
   REJECT surface: ``pre_check`` still returns 0.

Plus ``test_replay_reports_arm_level_separation`` (the S2-shape replay:
rerun the sampler over recorded history, report the arm-level
separation and the disagreement rate — offline only, no online switch).
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path


_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE))

_SEED_SIG = "abcdabcdabcd"          # any 12-hex state signature
_FAM = "static-decompile"           # a closed-vocabulary family


# ---------------------------------------------------------------------------
# fixtures (same sink-face harness as tests/test_rl_output_path_691.py:
# minimal paths, v1 envelope + facts-snapshot marker)
# ---------------------------------------------------------------------------

def _min_paths(ws: Path) -> dict:
    import event_loop
    event_loop.register_listener(ws, session="integ")  # the gate face
    ws.mkdir(parents=True, exist_ok=True)
    return {
        'workspace': str(ws),
        'state': ws / 'analysis_state.txt',
        'register': ws / 'claim-register.yaml',
        'deps': ws / 'claim_deps.yaml',
        'task_spec': ws / 'task_spec.yaml',
    }


def _dispatch_payload(prompt: str) -> dict:
    return {'tool_input': {'name': 'w-test', 'description': '',
                           'prompt': prompt}}


def _full_prompt(family: str, recipe_id: str | None = None,
                 claim: str = 'C-001') -> str:
    env = {'version': 1, 'claim': claim, 'tier': 1,
           'tools': ['grep'], 'agent': 'w-test',
           'method_family': family}
    if recipe_id is not None:
        env['recipe_id'] = recipe_id
    return json.dumps({'kunglao_dispatch': env}) + '\nfacts-snapshot: 1 facts'


def _obs_rows(ws: Path) -> list[dict]:
    # #721: ride the read face (consolidated experience file + legacy
    # fallback) — a direct q-cell-log.jsonl read strands after the move.
    from rlvr import q_cells as _qc
    return [r for r in _qc.JSONLQStore(ws).observations()
            if isinstance(r, dict)]


def _dispatch_rows(ws: Path) -> list[dict]:
    return [r for r in _obs_rows(ws) if r.get('source') == 'dispatch']


def _events(ws: Path, action: str) -> list[dict]:
    out: list[dict] = []
    logs = ws / 'runs' / 'logs'
    if not logs.is_dir():
        return out
    for p in sorted(logs.glob('kunglao-*.jsonl')):
        for ln in p.read_text(encoding='utf-8').splitlines():
            if not ln.strip():
                continue
            row = json.loads(ln)
            if row.get('action') == action:
                out.append(row)
    return out


def _detail(row: dict) -> dict:
    det = row.get('detail')
    if isinstance(det, str):
        return json.loads(det)
    return det or {}


def _draw(ws: Path, family: str) -> str:
    """The sampler's own cold-state draw — the on-policy arm to declare."""
    from rlvr import recipe_arms
    return recipe_arms.sample_recipe(ws, family)['recipe_id']


# ---------------------------------------------------------------------------
# 1. the dispatch observation records recipe + propensity + source
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 2. settlement banks credit against recipe_id — never a worker narrative
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 3. >= 3 arms per family; the floor weight is never deleted
# ---------------------------------------------------------------------------

def test_recipe_arms_floor_weight_never_deleted(tmp_path):
    """#695 T4: the registry carries >= 3 arms per registered family
    (cold-start static prior with gravity — overturnable, never policy).
    An arm hammered by failure mass keeps a strictly positive weight at
    THETA_FLOOR (floored, never zeroed — the PARK posture) and stays
    samplable; the other arms are never deleted to make room."""
    from rlvr import q_cells, recipe_arms
    for family, arm_ids in recipe_arms.ARMS_BY_FAMILY.items():
        assert len(arm_ids) >= 3, (family, arm_ids)
    ws = tmp_path / 'ws'
    arms = recipe_arms.arm_ids_for(_FAM)
    beaten, survivor = arms[0], arms[1]
    before = recipe_arms.arm_weights(ws, _FAM)
    prior = recipe_arms.ARMS_BY_ID[beaten].prior
    # brutal failure mass — 30 settled zeros against one arm
    for i in range(30):
        q_cells.append_observation(ws, _SEED_SIG, _FAM, 0.0,
                                   source='settlement', claim=f'f-{i}',
                                   recipe_id=beaten,
                                   recipe_source='declared')
    weights = recipe_arms.arm_weights(ws, _FAM)
    # floor-not-delete: every arm still present, still strictly positive
    assert set(weights) == set(arms)
    assert all(w > 0.0 for w in weights.values()), weights
    # the beaten arm is floored at prior * THETA_FLOOR, never zeroed
    assert weights[beaten] <= before[beaten]
    assert abs(weights[beaten]
               - prior * recipe_arms.THETA_FLOOR) < 1e-9
    # revivable + samplable: the floored arm still appears in draws
    hits = sum(
        1 for i in range(128)
        if recipe_arms.sample_recipe(
            ws, _FAM, rng=random.Random(i))['recipe_id'] == beaten)
    assert hits > 0, hits


# ---------------------------------------------------------------------------
# 4. no new REJECT surface for tool choice
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 5. S2-shape replay: arm-level separation before any online switch
# ---------------------------------------------------------------------------

def test_replay_reports_arm_level_separation(tmp_path):
    """#695 T5: over recorded history the replay reruns the sampler
    (S2 shape — offline only, no online switch) and reports arm-level
    separation: one arm settled high, one low, and the disagreement
    rate between the recorded recipes and the current argmax arm."""
    from rlvr import q_cells, recipe_arms
    ws = tmp_path / 'ws'
    winner, loser = recipe_arms.arm_ids_for(_FAM)[:2]
    for i in range(6):
        q_cells.append_observation(
            ws, _SEED_SIG, _FAM, None, source='dispatch', claim=f'w-{i}',
            recipe_id=winner, recipe_propensity=1.0,
            recipe_source='declared')
        q_cells.append_observation(
            ws, _SEED_SIG, _FAM, 1.0, source='settlement', claim=f'w-{i}',
            recipe_id=winner)
        q_cells.append_observation(
            ws, _SEED_SIG, _FAM, None, source='dispatch', claim=f'l-{i}',
            recipe_id=loser, recipe_propensity=1.0,
            recipe_source='declared')
        q_cells.append_observation(
            ws, _SEED_SIG, _FAM, 0.0, source='settlement', claim=f'l-{i}',
            recipe_id=loser)
    rep = recipe_arms.replay_report(ws)
    assert rep['shape'] == 'S2'
    assert rep['rows'] == 12, rep
    fam = rep['families'][_FAM]
    assert fam['argmax'] == winner, fam
    assert fam['mean_credit'][winner] == 1.0
    assert fam['mean_credit'][loser] == 0.0
    # the 6 loser rows disagree with the current argmax -> rate 0.5
    assert abs(rep['disagreement_rate'] - 0.5) < 1e-9
