# -*- coding: utf-8 -*-
"""keygen-challenge WORKING generator — a success round's artifact.

The scripted worker (the bench's only substituted seam) writes this
module into the workspace as ``evidence/generator.py`` on success
rounds. It exposes ``generate(challenge_hex) -> key_hex`` and its outputs
are accepted by the fixture checker for every challenge vector.
"""
from __future__ import annotations

MASK = 0xFFFFFFFF


def generate(challenge_hex: str) -> str:
    value = int(str(challenge_hex).strip(), 16) & MASK
    value ^= 0xA5A5A5A5
    value = ((value << 13) | (value >> 19)) & MASK
    value = (value * 0x85EBCA6B) & MASK
    value ^= value >> 16
    return f"{value:016x}"
