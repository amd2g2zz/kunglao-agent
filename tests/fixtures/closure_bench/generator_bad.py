# -*- coding: utf-8 -*-
"""keygen-challenge WRONG generator — a failure round's artifact.

The scripted worker writes this module into the workspace as
``evidence/generator.py`` on failure rounds. It runs and returns a key,
but its transform is wrong: the fixture checker rejects every output.
"""
from __future__ import annotations

MASK = 0xFFFFFFFF


def generate(challenge_hex: str) -> str:
    # a plausible but wrong transform: missing the rotate/multiply fold
    value = int(str(challenge_hex).strip(), 16) & MASK
    value ^= 0x5A5A5A5A
    return f"{value:016x}"
