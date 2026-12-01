# -*- coding: utf-8 -*-
"""tests/test_statusline_chain_hud_b2.py — Card B2's HUD render contract.

The statusline renderer reads ONLY runs/policy-state.json (the
policy-state projection extended with the B2 chain/workers/budget/health/activity
fields — the single data seam) and renders the FIXED HUD template:

    ▶<claim> <w#> <age> │ R<n> s<k>/<total> │ BUD ▓▓▓░░ <p>% │ <health flags>

Honest-rendering law pinned here: absent projection -> no chain segment;
stale within liveness policy -> the idle face (no fabricated live bar);
beyond policy -> DOWN. Density caps pinned by test: the rendered
statusline stays ONE line; the HUD tokens are monochrome-safe (the
glyphs carry the state, color never does).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
RENDERER = SCRIPTS / "statusline_render.mjs"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

NOW_MS = 1_766_000_000_000  # a fixed render clock (epoch ms)


def _proj_doc() -> dict:
    """A policy-state/1 doc with the B2 fields, in the producer's shape."""
    return {
        "schema": "policy-state/1",
        "round": 17,
        "ts": "2026-12-01T11:59:00Z",
        "receipt_ts": "2026-12-01T11:58:30Z",
        "claim": "C-005",
        "candidates": {},
        "admitted": ["dispatch/C-005"],
        "chosen": "dispatch/C-005",
        "posterior": {"state_signature": "sig", "actions": {}},
        "receipt_key": "k" * 64,
        "chain": {"chain_id": "rl-42", "family": "aes-kdf",
                  "action": "dispatch", "steps_done": 1,
                  "plan": ["probe", "derive", "verify"],
                  "opened_ts": "2026-12-01T11:54:00Z", "age_s": 300},
        "workers": {"active": 1, "total": 1},
        "budget": {"pct": 61, "used_s": 1830, "cap_s": 3000},
        "health": {"reject": {"n": 2, "max": 3, "reason": "budget"},
                   "frozen": False, "censored": ["C-009"]},
        "activity": {"status": "pending",
                     "reason": "tick-summary-not-merged"},
    }


def _ws_with_projection(tmp_path: Path, doc: dict | None,
                        age_s: int = 0) -> Path:
    ws = tmp_path / "ws"
    (ws / "runs").mkdir(parents=True)
    (ws / "analysis_state.txt").write_text(
        "# analysis_state\nproject_type=windows\n", encoding="utf-8")
    (ws / "claim-register.yaml").write_text("claims: []\n",
                                            encoding="utf-8")
    if doc is not None:
        p = ws / "runs" / "policy-state.json"
        p.write_text(json.dumps(doc, ensure_ascii=False) + "\n",
                     encoding="utf-8")
        if age_s:
            # aged relative to the renderer's PINNED clock (the
            # KUNGLAO_STATUSLINE_NOW_MS seam), never the host clock
            old = (NOW_MS / 1000.0) - age_s
            os.utime(p, (old, old))
    return ws


def _run_renderer(ws: Path, *, now_ms: int = NOW_MS,
                  no_color: bool = False) -> subprocess.CompletedProcess:
    payload = json.dumps(
        {"workspace": {"current_dir": str(ws)},
         "model": {"display_name": "t"}})
    env = dict(os.environ)
    env["KUNGLAO_STATUSLINE_HUD"] = ""
    env["KUNGLAO_STATUSLINE_NOW_MS"] = str(int(now_ms))
    if no_color:
        env["NO_COLOR"] = "1"
    return subprocess.run(
        ["node", str(RENDERER)], input=payload, capture_output=True,
        text=True, timeout=30, cwd=str(ws.parent), env=env)


def _strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


@pytest.mark.skipif(shutil.which("node") is None, reason="node unavailable")
class TestChainHudB2:
    def test_hud_renders_the_fixed_template(self, tmp_path):
        r = _run_renderer(_ws_with_projection(tmp_path, _proj_doc()))
        assert r.returncode == 0, r.stderr
        out = _strip_ansi(r.stdout)
        assert "▶C-005" in out
        assert "w1" in out
        assert "5m" in out                 # the chain age
        assert "R17" in out
        assert "s1/3" in out               # steps_done / plan total
        assert "BUD ▓▓▓░░ 61%" in out      # the fixed budget bar + pct
        assert "reject 2/3" in out
        assert "censor C-009" in out
        assert "FROZEN" not in out         # resolved flags never render
        assert "│" in out                  # the fixed segment separator

    def test_hud_is_exactly_one_line(self, tmp_path):
        """The density cap: HUD is 1 line of tokens — the rendered
        statusline (snapshot chips + chain HUD) stays one physical line."""
        r = _run_renderer(_ws_with_projection(tmp_path, _proj_doc()))
        assert r.returncode == 0, r.stderr
        lines = [l for l in r.stdout.split("\n") if l.strip()]
        assert len(lines) == 1, lines

    def test_hud_frozen_flag_renders_when_held(self, tmp_path):
        doc = _proj_doc()
        doc["health"] = {"reject": None, "frozen": True, "censored": []}
        r = _run_renderer(_ws_with_projection(tmp_path, doc))
        out = _strip_ansi(r.stdout)
        assert "FROZEN" in out
        assert "reject" not in out and "censor" not in out

    def test_hud_without_flags_omits_the_flag_segment(self, tmp_path):
        """The absent face, never a placeholder: no health condition ->
        no flags token and no dangling separator."""
        doc = _proj_doc()
        doc["health"] = {"reject": None, "frozen": False, "censored": []}
        r = _run_renderer(_ws_with_projection(tmp_path, doc))
        out = _strip_ansi(r.stdout)
        assert "reject" not in out and "FROZEN" not in out \
            and "censor" not in out
        assert not out.rstrip().endswith("│")

    def test_hud_absent_projection_renders_no_chain_segment(
            self, tmp_path):
        r = _run_renderer(_ws_with_projection(tmp_path, None))
        assert r.returncode == 0, r.stderr
        out = _strip_ansi(r.stdout)
        assert "▶" not in out and "BUD" not in out

    def test_hud_stale_within_policy_renders_idle(self, tmp_path):
        """Stale-but-within-policy: the idle face — no live budget bar,
        no fabricated chain progress (the honest-rendering law)."""
        r = _run_renderer(_ws_with_projection(tmp_path, _proj_doc(),
                                              age_s=6 * 60))
        assert r.returncode == 0, r.stderr
        out = _strip_ansi(r.stdout)
        assert "chain idle" in out
        assert "BUD" not in out

    def test_hud_beyond_policy_renders_down(self, tmp_path):
        r = _run_renderer(_ws_with_projection(tmp_path, _proj_doc(),
                                              age_s=36 * 60))
        assert r.returncode == 0, r.stderr
        out = _strip_ansi(r.stdout)
        assert "chain DOWN" in out
        assert "BUD" not in out

    def test_hud_steps_render_without_a_plan(self, tmp_path):
        doc = _proj_doc()
        doc["chain"] = {"chain_id": "rl-42", "family": "aes-kdf",
                        "action": "dispatch", "steps_done": 3,
                        "plan": [], "opened_ts": "2026-12-01T11:54:00Z",
                        "age_s": 300}
        r = _run_renderer(_ws_with_projection(tmp_path, doc))
        out = _strip_ansi(r.stdout)
        assert "s3" in out, "no plan -> the count renders without /total"

    def test_hud_monochrome_safe_glyphs_carry_the_state(self, tmp_path):
        r = _run_renderer(_ws_with_projection(tmp_path, _proj_doc()),
                          no_color=True)
        assert r.returncode == 0, r.stderr
        assert "\x1b[" not in r.stdout
        out = _strip_ansi(r.stdout)
        assert "▶C-005" in out and "│" in out
