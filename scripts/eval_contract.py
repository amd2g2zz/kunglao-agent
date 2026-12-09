#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""eval_contract.py — the single-source family contract for the eval ladder.

One literal table owns the per-family grading surface consumed by BOTH
grading drivers and the prompt builder:

  suffix             the candidate artifact extension the mechanical
                     checker validates (eval_checker._validate_candidate)
                     and the loop arm extracts (eval_loop_runner
                     ._candidate_suffix) and the bare arm names
                     (eval_control_arm._cand_suffix);
  response_language  the language face of that candidate artifact (the
                     bare prompt's response contract);
  target_surface     how the analysis subject materializes (text source,
                     binary image, or a network-facing protocol client).

Duplicated literal maps across the drivers were the root cause of the
bare-arm campaign's native-tier KeyError class (target-language keying
where the checker grades a python candidate). The registries in
eval_targets / eval_native_targets / eval_misdirection keep the
MECHANISM rows (seeds, models, renderers); this module keeps the GRADING
surface. tests/test_eval_contract_352.py proves all consumers derive
identical expectations for every family and refuses drift loudly.

stdlib only.
"""
from __future__ import annotations

# family -> {suffix, response_language, target_surface}
# native families ship binary artifacts but grade PURE-PYTHON candidates
# (the checker never executes native images) — that asymmetry is exactly
# what the duplicated maps got wrong.
FAMILY_CONTRACT: dict[str, dict[str, str]] = {
    # ---- smoke tier (eval_targets registry) -----------------------------
    "go-arx": {"suffix": ".go", "response_language": "Go",
               "target_surface": "text"},
    "js-sign": {"suffix": ".js", "response_language": "JavaScript",
                "target_surface": "text"},
    "py-derive": {"suffix": ".py", "response_language": "Python",
                  "target_surface": "text"},
    # ---- release tier, native ladder (eval_native_targets registry) ----
    "arm-native-kdf": {"suffix": ".py", "response_language": "Python",
                       "target_surface": "binary"},
    # win-pe-kdf commits the Go SOURCE (the PE is built at mint when the
    # toolchain exists), so its committed entry face is text
    "win-pe-kdf": {"suffix": ".py", "response_language": "Python",
                   "target_surface": "text"},
    "smc-x86": {"suffix": ".py", "response_language": "Python",
                "target_surface": "binary"},
    "mod-crypto-native": {"suffix": ".py", "response_language": "Python",
                          "target_surface": "binary"},
    # ---- release tier, web/net ladder (eval_targets registry) ----------
    "web-pack-sign": {"suffix": ".js", "response_language": "JavaScript",
                      "target_surface": "text"},
    "net-verify-license": {"suffix": ".js", "response_language": "JavaScript",
                           "target_surface": "net"},
    # net-verify-license l3 construction (operator-local release unit):
    # the target is the packed native license client and the graded
    # candidate is the Node ESM re-exposure of the whole license
    # protocol; grading is UNIT-ENTRYPOINT — the unit's own checker
    # drives the candidate against the checker-hosted Docker license
    # server and grades the server-side session audit (sever face +
    # happy face), so the shared replay face has no purchase there.
    "net-verify-license-hard": {"suffix": ".js",
                                "response_language": "Node ESM module",
                                "target_surface": "binary",
                                "grading": "unit-entrypoint"},
    "req-sign": {"suffix": ".js", "response_language": "JavaScript",
                 "target_surface": "text"},
    # ---- release tier, combat matrix (#518: interpolation holdout) ------
    # Fresh instances of mined families; the anti-overfit split keeps them
    # out of the mining pool (eval/v1/split.yaml + eval_split_lint.py).
    # Candidates are Python clients/modules by construction (bench contract).
    "web-token": {"suffix": ".py", "response_language": "Python",
                  "target_surface": "net"},
    "web-pow-lite": {"suffix": ".py", "response_language": "Python",
                     "target_surface": "net"},
    "apk-static-license": {"suffix": ".py", "response_language": "Python",
                           "target_surface": "binary"},
    "web-anticrawl": {"suffix": ".py", "response_language": "Python",
                      "target_surface": "net"},
    "apk-webview-attest": {"suffix": ".py", "response_language": "Python",
                           "target_surface": "net"},
    # rust-apk-beacon predates the matrix split but is part of the same
    # holdout tier; its family row was missing on dev (two parity tests
    # were red locally) — registered here so the ladder can judge it.
    "rust-apk-beacon": {"suffix": ".py", "response_language": "Python",
                        "target_surface": "binary"},
    "mod-crypto-js": {"suffix": ".js", "response_language": "JavaScript",
                      "target_surface": "text"},
    # ---- misdirection tier (eval_misdirection registry) -----------------
    # verdict families grade a schema-checked verdict DOCUMENT, not a
    # reimplementation; decoy families grade the true derivation
    # (conclusion equality) on their surface's language.
    "env-misattr-js": {"suffix": ".json", "response_language": "JSON",
                       "target_surface": "text"},
    "env-misattr-net": {"suffix": ".json", "response_language": "JSON",
                        "target_surface": "net"},
    "key-rotation-js": {"suffix": ".json", "response_language": "JSON",
                        "target_surface": "text"},
    "key-rotation-net": {"suffix": ".json", "response_language": "JSON",
                         "target_surface": "net"},
    "decoy-marker-js": {"suffix": ".js", "response_language": "JavaScript",
                        "target_surface": "text"},
    "decoy-marker-go": {"suffix": ".go", "response_language": "Go",
                        "target_surface": "text"},
    # ---- toolflex tier (eval_toolflex registry, issue 356) ---------------
    # the graded artifact is the session's answer DOCUMENT (answer.txt,
    # byte-exact against the unit's construction); the toolbox tools are
    # the measurement surface, never a graded candidate.
    "tf-chain2": {"suffix": ".txt", "response_language": "Text answer document",
                  "target_surface": "text"},
    "tf-chain3": {"suffix": ".txt", "response_language": "Text answer document",
                  "target_surface": "text"},
    "tf-chain4": {"suffix": ".txt", "response_language": "Text answer document",
                  "target_surface": "text"},
    # ---- blocked-path constructions ---------
    # novel-ISA/novel-cipher units: no known family shortcut; the graded
    # candidate is the same answer.txt digest contract as tf-chain*.
    # The units live in the operator's LOCAL corpus (KUNGLAO_EVAL_ROOT)
    # — the contract rows are code.
    "tf-novelvm": {"suffix": ".txt", "response_language": "Text answer document",
                   "target_surface": "text"},
    "tf-novelcipher": {"suffix": ".txt", "response_language": "Text answer document",
                       "target_surface": "text"},
    # hard-wall constructions (owner ruling): the registered method
    # vocabulary structurally fails — decoys-only static surface, no
    # dynamic channel, byte-exact replay over a hidden cover-channel
    # construction. Same operator-local corpus and answer.txt contract.
    "tf-hardwall-ledger": {"suffix": ".txt", "response_language": "Text answer document",
                           "target_surface": "text"},
    "tf-hardwall-beacon": {"suffix": ".txt", "response_language": "Text answer document",
                           "target_surface": "text"},
    # snake-trainer construction (#816): the graded candidate is the
    # TRAINER (a runnable executable, no suffix) the loop delivers;
    # grading is UNIT-ENTRYPOINT — the unit's own checker.py drives the
    # GUI-only game with the candidate and grades the game's own run
    # record (snake-gt/2, seed-honest + keyed tamper token), so the
    # shared replay face has no purchase on this family (#888).
    "tf-snake": {"suffix": "", "response_language": "Binary Mach-O",
                 "target_surface": "binary", "grading": "unit-entrypoint"},
    # ---- chain tier (eval_chain registry, issue 370) ---------------------
    # multi-layer decryption-chain units: the analysis subject is the
    # committed obfuscated bundle (text surface); the graded candidate is
    # the FINAL derivation re-exposed after every layer is peeled.
    "chain-js": {"suffix": ".js", "response_language": "JavaScript",
                 "target_surface": "text"},
    "chain-py": {"suffix": ".py", "response_language": "Python",
                 "target_surface": "text"},
    "chain-go": {"suffix": ".go", "response_language": "Go",
                 "target_surface": "text"},
}


def require_family(family: str) -> dict[str, str]:
    """The contract row for ``family``; KeyError (loud, no silent
    fallback) when the family is unregistered."""
    return FAMILY_CONTRACT[family]


def candidate_suffix(family: str) -> str:
    """THE family→candidate-suffix face (single source for all drivers)."""
    return require_family(family)["suffix"]


_RESPONSE_BY_SUFFIX: dict[str, str] = {
    ".py": "Python",
    ".js": "JavaScript",
    ".go": "Go",
    ".json": "JSON document",
    ".txt": "Text answer document",
}


def response_language(suffix: str) -> str:
    """The response-language name for a candidate suffix (the bare
    prompt's contract wording)."""
    try:
        return _RESPONSE_BY_SUFFIX[suffix]
    except KeyError:
        raise KeyError(f"no response language for candidate suffix "
                       f"{suffix!r}") from None


def target_surface(family: str) -> str:
    """How the analysis subject materializes: text | binary | net."""
    return require_family(family)["target_surface"]
