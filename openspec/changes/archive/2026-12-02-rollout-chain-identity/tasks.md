# rollout-chain-identity — tasks

## 1. Baseline (RED first)

- [x] Record RED before the module exists: `tests/test_rollout_chain.py`
  collection error (the module is absent), saved under the pipeline's
  evidence directory (`red-import-fails.txt`).

## 2. The registry

- [x] Build `scripts/rlvr/rollout_chain.py`: the mint (`rl-<n>` off the
  open-row count, idempotent per dispatch), the step-line join, the terminal
  back-fill joining the settled credit as references, the folded read view.
- [x] Register the `chains` family in `consolidated_ledger`
  (`FAMILIES` / `CONSOLIDATED` / `NATIVE_SCHEMAS`) and the migration
  registry family key in `scripts/consolidate_ledgers.py`.
- [x] Cover with tests (33): mint + idempotent refusal, the index row
  shape, liveness pre-seed, the step-line reference (content keys refused
  by construction), unknown/closed-chain refusals, terminal back-fill with
  the credit reference, the honest gap, censored-stays-censored, unknown
  terminal refused, double close refused, the read view + status filter,
  unreadable ledger, terminal derivation (success / rule-out / censor /
  pending / unknown), and the three wires through the real production
  faces (dispatch hook helper, round closure, settle CLI) with the
  fail-open fault injection — plus the shared-fate multi-chain close pin
  (two open chains of one claim both fold terminal at settle; a foreign
  claim's chain stays open) and the refusal-not-masked pin (one refused
  close answers False without stopping the loop).
- [x] Make it green; `ruff check` clean on every touched Python file.

## 3. The three wires

- [x] Dispatch ALLOW tail: the mint rides `_qcell_record_dispatch` after
  the observation landed, in its own fail-open cage.
- [x] SubagentStop: the dispatch id resolves from the launch stash before
  the settle consumes it; the step line joins after the settle receipt.
- [x] Settle pass: the terminal back-fill rides `settle_round_credit.run`,
  joining by the claim the settle pass settles on.

## 4. Registration

- [x] `from . import rollout_chain` + the `__all__` entry (the facade
  contract test derives `__all__` from actual consumers, bidirectionally).
- [x] A row in `scripts/README.md` and a pointer in `scripts/rlvr/README.md`.
- [x] `python scripts/deploy_manifest.py --write`, then `--verify` (670
  entries).
- [x] This OpenSpec change; `openspec validate rollout-chain-identity
  --strict`.
