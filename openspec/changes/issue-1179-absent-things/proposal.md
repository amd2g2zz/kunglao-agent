# issue-1179-absent-things — reconcile the absent things mechanically

## Why

Field evidence from a real run plus a wiring audit exposed three recurring
development pathologies that devkit's conformance gates cannot see because
they are *absent things*:

1. **Built but never called.** `priors.seed_intake_prior` — the only writer
   of the candidate-support seed — had exactly one caller, the mock round
   harness. The live run silently fell back to the history-only path and
   the support set stayed size-1 for 14 rounds. `rlvr.expansion.admit` was
   exercised only from `scripts/e2e/`, and `skill_store.record_outcome` /
   `promote` had no production caller at all.
2. **Compat residue accretion.** The owner ruled on 2026-09-01 that the
   repo never carries backward compatibility, yet inline fallbacks,
   aliases and legacy branches never register anywhere; the only compat
   check covers the `DEPRECATED = True` registry.
3. **Unsanctioned policy inventions.** Claim selection became FIFO ("first
   dispatchable claim in register order") as an implementation detail, was
   documented as "deterministic", got pinned by tests, and hardened into a
   de-facto contract. No spec, issue or owner ruling ever specified the
   ordering.

Each failure is a missing reconciliation, not a code bug, so each gets a
mechanical check wired into the surfaces that already run.

## What Changes

- **`devkit/wiring_gate.py` + `devkit/wiring-allowlist.json`** — every NEW
  public top-level function/class in the diff under `scripts/` or `hooks/`
  must have a caller chain reaching a declared production entrypoint.
  Callers under `tests/`, `scripts/e2e/`, `experiments/` and
  `scripts/mock_round_harness.py` do not count. Runtime-dispatched
  exceptions ride an allowlist whose entries require a rationale and an
  issue reference.
- **`devkit/compat_residue.py` + `devkit/compat-baseline.json`** — a fixed,
  documented pattern vocabulary counts backward-compat markers per file
  under `scripts/` + `hooks/`. The ratchet is shrink-only: a file above
  its recorded count fails, a new file starts at zero, and the baseline is
  seeded from the current tree via `--write`.
- **`devkit/decision_disclosure.py` + `devkit/chain_acceptance.py` wiring**
  — an accepted segment handoff must carry `## Decisions beyond the spec`;
  each discretionary policy choice names its sanction (owner ruling /
  issue reference / issue clause / spec clause), or the section says
  `none — <reason>`. Enforcement begins at a fixed effective timestamp so
  older accepted chains are not re-checked.
- **`devkit/quality_gates.py` gate 3** carries the wiring and compat
  checks next to the structure ratchet — the checks ride the existing
  pre-commit and CI lane, adding no new always-on mechanism.
- `devkit/README.md` and `devkit/docs/development-standard.md` document the
  checks, the generate/re-record commands, and the degrade postures.

## Non-goals

- No product behavior change: devkit tools, tests, docs and specs only.
- No new workflow, hook, or background process.
- No automatic retirement of existing compat residue; the baseline records
  it and the ratchet only blocks growth.
