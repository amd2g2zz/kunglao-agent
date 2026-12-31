# -*- coding: utf-8 -*-
"""tests/test_readme_mechanism_drift.py — the README mechanism-drift gate.

The README is the project introduction, not a changelog: it must
describe the mechanisms the release actually ships. When a mechanism
changes shape, the README prose is a drift surface this gate pins:

  Pin 1  the action-space claim — the README names the loop's policy
         action vocabulary as a `a / b / ...` token list next to the
         `scripts/event_loop.py` anchor; the extracted set must equal
         the shipped ``event_loop.ACTION_SPACE``. A retired action that
         survives in prose, or a new action that never reached the
         README, fails here instead of misleading readers.
  Pin 2  the section skeleton — both language READMEs exist and carry
         exactly the pinned top-level heading list (EN and ZH pinned
         separately; the pair must stay length-mirrored). Content pins
        that already live in their own contract tests (install commands,
        subcommand table, deployment boundary) are NOT restated here —
        this pin owns the shared skeleton only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_loop  # noqa: E402 — the ACTION_SPACE single source

README_EN = ROOT / "README.md"
README_ZH = ROOT / "README.zh-CN.md"

#: the stable marker line the action list hangs on (EN + ZH mirror)
_EN_MARKER = "The action space"
_ZH_MARKER = "动作空间是"

#: the pinned top-level skeleton (keep EN/ZH mirrored section-for-section)
_EN_SECTIONS = (
    "## 📖 Introduction",
    "## 🖥️ Showcase",
    "## ✨ Core technology",
    "## 🧠 kunglao × Claude Code",
    "## 🎛️ Online RL: the loop gets better while it works",
    "## 📋 Requirements",
    "## Quick start",
    "## Subcommands",
    "## What a run looks like",
    "## 📖 Stating the task",
    "## 🧰 The run you watch",
    "## 📚 Case studies",
    "## 🧪 Evaluation and measured results",
    "## 🏗️ Architecture",
    "## Bring your own environment",
    "## MCP servers",
    "## 🗓️ Roadmap",
    "## ❓ FAQ",
    "## 🔐 Safety",
    "## 🧪 Development",
    "## 📝 License",
)
_ZH_SECTIONS = (
    "## 📖 它是什么",
    "## 🖥️ 运行实况",
    "## ✨ 核心技术",
    "## 🧠 kunglao × Claude Code",
    "## 🎛️ 在线 RL：循环边干活边变强",
    "## 📋 环境要求",
    "## 🚀 快速开始",
    "## 命令",
    "## 一次运行长什么样",
    "## 📖 怎么写任务描述",
    "## 🧰 你看的运行面",
    "## 📚 实战案例",
    "## 🧪 评估与实测结果",
    "## 🏗️ 架构",
    "## 自带分析环境",
    "## MCP 服务器",
    "## 🗓️ 路线图",
    "## ❓ 常见问题与处理方法",
    "## 🔐 安全",
    "## 🧪 开发",
    "## 📝 许可证",
)


def _top_level_headings(text: str) -> tuple[str, ...]:
    return tuple(line.rstrip() for line in text.splitlines()
                 if line.startswith("## "))


def _action_tokens(text: str, marker: str) -> set[str]:
    """The `a / b / ...` token list in the sentence following the
    action-space marker."""
    idx = text.find(marker)
    assert idx >= 0, (
        f"README lost its action-space sentence (marker {marker!r}) — "
        f"restore the claim naming scripts/event_loop.py's vocabulary")
    window = text[idx:idx + 400]
    m = re.search(r"`([^`]+)`", window)
    assert m, "no backticked action list after the action-space marker"
    return {part.strip() for part in m.group(1).split("/")}


def test_readme_action_space_matches_event_loop():
    """Pin 1 (EN): the README's action vocabulary IS the shipped
    ACTION_SPACE — no retired action survives in prose, none is missing."""
    tokens = _action_tokens(README_EN.read_text(encoding="utf-8"),
                            _EN_MARKER)
    assert tokens == set(event_loop.ACTION_SPACE), (
        f"README action space {sorted(tokens)} != shipped "
        f"ACTION_SPACE {sorted(event_loop.ACTION_SPACE)}")


def test_readme_zh_action_space_matches_event_loop():
    """Pin 1 (ZH mirror): the translated sentence carries the same set."""
    tokens = _action_tokens(README_ZH.read_text(encoding="utf-8"),
                            _ZH_MARKER)
    assert tokens == set(event_loop.ACTION_SPACE), (
        f"ZH README action space {sorted(tokens)} != shipped "
        f"ACTION_SPACE {sorted(event_loop.ACTION_SPACE)}")


def test_readme_en_section_skeleton():
    """Pin 2: the EN skeleton is exactly the pinned section list."""
    assert _top_level_headings(README_EN.read_text(encoding="utf-8")) \
        == _EN_SECTIONS


def test_readme_zh_section_skeleton():
    """Pin 2: the ZH skeleton is exactly the pinned section list."""
    assert _top_level_headings(README_ZH.read_text(encoding="utf-8")) \
        == _ZH_SECTIONS


def test_readme_skeletons_are_mirrored():
    """Pin 2: both READMEs exist and stay section-for-section mirrored."""
    assert README_EN.is_file() and README_ZH.is_file()
    en = _top_level_headings(README_EN.read_text(encoding="utf-8"))
    zh = _top_level_headings(README_ZH.read_text(encoding="utf-8"))
    assert len(en) == len(zh), (
        f"EN/ZH section skeletons diverged: {len(en)} vs {len(zh)} "
        f"top-level sections")
