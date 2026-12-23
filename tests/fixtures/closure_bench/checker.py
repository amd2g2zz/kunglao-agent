# -*- coding: utf-8 -*-
"""keygen-challenge checker — the closure-bench fixture task's deterministic oracle.

The fixture task is "recover the mutated key transform and produce a
generator whose keys the checker accepts". Everything here is local and
deterministic: no network, no model, no randomness. The algorithm is a
tiny mutated 32-bit key transform (XOR / rotate / multiply / fold); a key
is accepted when it equals the transform's output for the challenge.

The workspace bootstrap copies this file into the workspace as the
"captured artifact". The oracle client executes it against the
generator's output; the scripted worker never needs to touch it.
"""
from __future__ import annotations

MASK = 0xFFFFFFFF
MUTATION_XOR = 0xA5A5A5A5
MUTATION_ROTL = 13
MUTATION_MUL = 0x85EBCA6B

#: The challenge vectors the generator must answer. Deterministic.
CHALLENGES = (
    "00000000deadbeef",
    "1111222233334444",
    "cafebabef00dface",
    "0f1e2d3c4b5a6978",
)


def _rotl32(value: int, count: int) -> int:
    return ((value << count) | (value >> (32 - count))) & MASK


def derive(challenge_hex: str) -> str:
    """The accepted key (16 lowercase hex chars) for one challenge."""
    value = int(str(challenge_hex).strip(), 16) & MASK
    value ^= MUTATION_XOR
    value = _rotl32(value, MUTATION_ROTL)
    value = (value * MUTATION_MUL) & MASK
    value ^= value >> 16
    return f"{value:016x}"


def check(challenge_hex: str, key_hex: str) -> bool:
    """True iff ``key_hex`` is the checker's accepted key for the challenge."""
    try:
        return derive(challenge_hex) == str(key_hex).strip().lower()
    except (TypeError, ValueError):
        return False


def main() -> int:
    """Tiny CLI used by the fixture bootstrap to prove the checker runs."""
    import sys

    if len(sys.argv) == 2:
        print(derive(sys.argv[1]))
        return 0
    print("usage: checker.py <challenge-hex>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
