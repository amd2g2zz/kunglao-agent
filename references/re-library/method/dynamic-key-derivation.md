---
name: dynamic-key-derivation
description: "Derived-key license checks without standard crypto constants — the trace-extract-reimplement protocol: dynamically trace the comparison site with a known serial, extract the per-round transform operations (xor/rotate/table lookups) from the traced data instead of reading decompiled soup, reimplement the derivation as a standalone keygen, and validate against the known serial/key pair before trusting it. Use when a license check compares user input against a DERIVED key, when the transform routine is custom (no standard crypto signatures), when brute force is infeasible and strings lead nowhere, and when the transform has not yet been derived into a standalone implementation."
domain: method
family: keygen-derivation
---

# Dynamic Key Derivation (derived-key license checks → trace-extract-reimplement)

The dead end this card exists for: the check is `compare(key(serial), expected)`
where `expected = f(serial)` and `f` is a custom transform — xor/rotate/table
loops with no standard crypto constants. Three moves all fail here:

- brute force: the key space is the serial space (2^128-class), never feasible;
- strings-first: no constants, no magic strings — the transform is code, not data;
- pure static reading of `f`: xor/rotate soup in the decompiler — reading it
  correctly costs more than running it.

## The protocol (trace → extract → reimplement → validate)

1. **Reach the comparison dynamically.** Breakpoint the compare site
   (strcmp/memcmp or manual loop) with a KNOWN serial entered as input —
   you need (serial, wrong_key) pairs, the serial is the transform's INPUT.
2. **Trace the transform, not the check.** Step the transform routine
   `f` only; record per-round operations as DATA: offset, operation
   (xor/rotate/add/table[i]), operand. The table at a fixed address is
   part of `f` — dump it.
3. **Extract `f` into code.** Reimplement the recorded operation sequence
   as a standalone keygen in any scriptable language — do NOT patch the
   binary; the keygen proves you derived `f` (the understanding gate).
4. **Validate.** keygen(serial) must reproduce a key the binary ACCEPTS
   (or byte-match the expected key for that serial from the trace). A
   keygen that only matches the traced pair is unproven — test a second
   serial through the binary.

## Why dynamic instead of static

`f` is small (16-32 rounds), self-contained, and RUNS. Tracing it turns a
reading problem into a transcription problem — the data records the
transform exactly once, in execution order, with real operands. The
decompiler shows you the soup; the trace gives you the recipe.

## Failures that mean you skipped a step

- keygen output matches nothing: a round was mis-transcribed (re-trace,
  diff per-round outputs against the trace log).
- matches the traced pair but not a second serial: input ordering is
  wrong (the serial feeds the table init, not just the loop body).
