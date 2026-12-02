# Validation receipt

Synthetic workspaces only (the e2e builder's tmp trees); no sample run, no
real workspace touched, no paid model call.

## RED-first

- `tests/test_rollout_chain.py` before the module existed: collection
  error (`cannot import name 'rollout_chain'`), saved as
  `red-import-fails.txt` under the pipeline's evidence directory.
- One design defect found by running, not reading: the first cut wrapped
  the registry's read-then-append in `consolidated_ledger.family_lock` —
  the lock must never wrap `append` (flock is per open file description;
  the second exclusive flock inside the held one self-deadlocked the
  suite). The single-writer mint posture plus the consolidated face's own
  per-line flock replaced it; the module docstring records the rule.

## GREEN

- `tests/test_rollout_chain.py`: 33 passed (mint + idempotent refusal,
  the index row shape, the liveness pre-seed, the step-line reference,
  unknown/closed-chain refusals, the terminal back-fill with the credit
  reference, the honest gap, censored-stays-censored, unknown terminal
  refused, double close refused, the read view + filter, the dirty
  ledger, the terminal derivation table, the three wires through the
  real production faces, the fault injection at the dispatch wire, the
  shared-fate multi-chain close pin (coverage-red via the disabled-loop
  mutation — the feature worked, the pin is what catches its loss), and
  the refusal-not-masked pin).
- Touched-consumer suites, one at a time: `test_schema_cutover_1004.py` +
  `test_rlvr_facade_756.py` 27 passed; `test_q_cells_429.py` 32 passed;
  `test_subagent_attribution_779.py` + `test_event_wirings_434.py` 25
  passed; `test_deliverable_use_credit_1068.py` 10 passed;
  `test_rl_output_path_691.py` + `test_late_arm_oracle_730.py` 20
  passed; `test_settlement_input_quality_1005.py` 11 passed; the chain +
  closure trio re-run together 56 passed.

## Gates on the final files

- `ruff check` on every touched Python file: passed.
- `python scripts/comment_hygiene_lint.py`: clean (no ledger entry added).
- `devkit/doc_sync.py`: PASS (gate-count scan, references pins, ext index,
  rlvr declared surface consumed, devkit portability).
- `devkit/quality_gates.py 9`: ALL-PASS.
- `python scripts/deploy_manifest.py --write` then `--verify`: 670
  entries verified.
- `openspec validate rollout-chain-identity --strict`: valid.

## Posture notes for the reviewer

- The settle ledger's round_credit rows key on the CLAIM id, so the
  terminal join is `round_credit/<claim>` (the brief said "by dispatch
  id" — the join key that actually exists is the claim; the chain row
  carries both).
- All open chains of a claim close together at the settle pass (shared
  fate). A pending (unverified rule-out) route keeps them open.
- The dispatch-side mint opens only when the q-cell observation appended
  (an undeclared-family dispatch gets no chain row).
- The stop-side dispatch id is resolved from the launch stash BEFORE the
  settle consumes it; the claim-unique fallback covers legacy stashes and
  stays silent when no chain exists (pre-wire workspaces must not
  warn-spam).
