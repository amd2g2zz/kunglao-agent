#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D6 one-representation invariant: subskill_store is retired and
family_playbook is the ONE strategy-fact store (issue 1138, task 2.2).

The retirement (issue 1138 design D6) removes rlvr/subskill_store —
the production-dead second representation of learned strategy —
together with its eval-harness producer/injector. These pins hold the
line afterwards:

  1. structural: the module is GONE and the production tree
     (scripts/) greps clean of "subskill" — any reintroduction goes
     red;
  2. structural: session_block exists ONLY as family_playbook's own
     face (its definition plus the single eval-loop injection call
     through that face) — a second store exposing an injection face
     is what the two assertions catch;
  3. functional: the eval runner's injection block is EXACTLY
     family_playbook's session_block — a decoy file planted at the
     retired store's old operator root must not ride the prompt;
  4. functional: playbook_distill carries NO sub-skill target — the
     distill signature has no subskill arm and the prompt carries no
     sub-skill store routing instruction.

The tests below are red before the retirement holds (the module
exists, the second call site exists, the decoy rides, the arm exists).
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from rlvr import family_playbook as fpb  # noqa: E402
from rlvr import playbook_distill as pd  # noqa: E402

import eval_loop_runner as lr  # noqa: E402

FAMILY = "tf-snake"

PLAYBOOK_MD = (
    "# playbook: tf-snake\n"
    "<!-- kunglao-playbook/1; injected whole at init; hard line budget -->\n"
    "\n"
    "### when the beacon pre-fires\n"
    "collect the beacon trace before the network sweep.\n"
    "evidence: facts/F-001.md\n"
)

#: the retired store's file shape (rollout-subskill/1) — a DECOY at
#: the old operator root: before the retirement this file rode the
#: injection block (the second overlapping representation)
SUBSKILL_MD = (
    "# subskill: tf-snake\n"
    "<!-- kunglao-rollout-subskill/1; injected whole at init; "
    "hard line budget -->\n"
    "\n"
    "### before deep emulation\n"
    "recover static symbols first.\n"
    "evidence: facts/F-001.md\n"
)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# --------------------------------------------------------------------------
# 1. the store is gone; the production tree greps clean
# --------------------------------------------------------------------------
def test_subskill_store_module_is_gone():
    assert not (SCRIPTS / "rlvr" / "subskill_store.py").exists(), \
        "rlvr/subskill_store.py is retired (D6) — one representation"


def test_production_tree_greps_clean_of_subskill():
    offenders = [str(p.relative_to(REPO)) for p in sorted(SCRIPTS.rglob("*"))
                 if p.suffix in (".py", ".md") and p.is_file()
                 and "subskill" in _read(p)]
    assert offenders == [], offenders


# --------------------------------------------------------------------------
# 2. session_block exists only as family_playbook's own face
# --------------------------------------------------------------------------
#: the sanctioned consumers of the ONE playbook injection face. Both call
#: the SAME ``family_playbook.session_block`` face — the STORE stays
#: singular (D6: no second strategy representation); this explicit list
#: refuses any third caller. The eval loop injects the block at init; the
#: production dispatch brief injects it per dispatch.
SANCTIONED_SESSION_BLOCK_CALLERS = (
    "scripts/eval_loop_runner.py",
    "scripts/rlvr/signal_binding.py",
)


def test_session_block_is_exactly_family_playbooks_face():
    fpb_rel = "scripts/rlvr/family_playbook.py"
    hits = [(str(p.relative_to(REPO)), line.strip())
            for p in sorted(SCRIPTS.rglob("*.py"))
            for line in _read(p).splitlines()
            if "session_block" in line]
    own = [h for h in hits if h[0] == fpb_rel]
    other = [h for h in hits if h[0] != fpb_rel]
    # the face itself stays (D6: family_playbook is the strategy-fact
    # layer this change keeps)
    assert any(line.startswith("def session_block(")
               for _, line in own), own
    # exactly the sanctioned consumers, each through the family_playbook
    # face — a second STORE exposing an injection face is what the D6
    # contract refuses
    assert [h[0] for h in other] == list(SANCTIONED_SESSION_BLOCK_CALLERS), other
    for _, line in other:
        assert "family_playbook.session_block(" in line, other
        assert "subskill" not in line, other


# --------------------------------------------------------------------------
# 3. the injection block is EXACTLY the family_playbook face
# --------------------------------------------------------------------------
def test_injection_block_is_exactly_the_family_playbook_face(
        monkeypatch, tmp_path):
    pb_root = tmp_path / "playbooks"
    pb_root.mkdir()
    (pb_root / f"{FAMILY}.md").write_text(PLAYBOOK_MD, encoding="utf-8")
    # the retired store's old operator root, decoy file planted:
    # pre-retirement this file rode the block; post-retirement nothing
    # reads it
    ss_root = tmp_path / "subskills"
    ss_root.mkdir()
    (ss_root / f"{FAMILY}.md").write_text(SUBSKILL_MD, encoding="utf-8")
    monkeypatch.setenv(lr.ENV_PLAYBOOK, "1")
    monkeypatch.setenv("KUNGLAO_PLAYBOOK_ROOT", str(pb_root))
    monkeypatch.setenv("KUNGLAO_SUBSKILL_ROOT", str(ss_root))

    expected = fpb.session_block(FAMILY)
    assert expected, "fixture sanity: the playbook face must be non-empty"
    assert "### when the beacon pre-fires" in expected
    assert "### before deep emulation" not in expected

    block = lr.playbook_injection_block(FAMILY)
    assert block == expected, \
        "a second strategy store rode the injection block"


# --------------------------------------------------------------------------
# 4. playbook_distill carries no sub-skill target
# --------------------------------------------------------------------------
def test_distill_has_no_subskill_target(monkeypatch, tmp_path):
    pb_root = tmp_path / "playbooks"
    pb_root.mkdir()
    monkeypatch.setenv("KUNGLAO_PLAYBOOK_ROOT", str(pb_root))
    ws = tmp_path / "ws"
    (ws / "facts").mkdir(parents=True)
    (ws / "facts" / "F-001.md").write_text(
        "F-001: the beacon latch reads headless-cgevent.\n", encoding="utf-8")
    prompts: list[str] = []

    def recorder(prompt: str) -> str:
        prompts.append(prompt)
        return "[]"

    assert "subskill" not in inspect.signature(pd.distill).parameters, \
        "the distill signature still carries the retired sub-skill arm"
    summary = pd.distill(ws, FAMILY,
                         playbook_path=pb_root / f"{FAMILY}.md",
                         executor=recorder)
    assert "subskill" not in summary
    assert prompts, "fixture sanity: the executor must have been called"
    assert "subskill" not in prompts[0] and "sub-skill" not in prompts[0], \
        "the distill prompt still routes ops to a sub-skill store"
