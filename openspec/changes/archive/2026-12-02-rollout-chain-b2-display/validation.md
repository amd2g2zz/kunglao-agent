# Validation receipt

Synthetic workspaces only (the e2e builder's tmp trees + the renderer
fixtures); no sample run, no real workspace touched, no paid model call.

## RED-first

- `tests/test_chain_display_b2.py`: 24 failed before the faces existed
  (`red-python.txt`); `tests/test_statusline_chain_hud_b2.py`: 7 failed
  (`red-mjs.txt`) — both under the pipeline's evidence directory.

## Design facts found by running, not reading

- The fold's cell address is `(signature_hash, arm_key or family)` —
  the credit row's `arm_key` column is the display's join face (the
  keyed-consumption seam); the first cut joined on `method_family` and
  read an empty cell.
- The observation-band interaction: a banked step credit is clamped to
  the unverified floor when the seal is armed — the decomposition joins
  whatever actually banked (the fold-mass face), never the requested
  value.
- The step ceiling demotion is itself why the settle line's posterior
  move must read `before = after − last credit` off the fold: no
  pre-bank snapshot exists to read.

## GREEN

- Core: `test_chain_display_b2.py` 25 + `test_policy_state_769.py` +
  `test_rl_digest_657.py` + `test_rollout_chain.py` +
  `test_step_grain_690.py` + `test_statusline_chain_hud_b2.py` = 112
  passed (`green-core.txt`).
- Renderer: `test_statusline_v2_142.py` + `test_statusline_chain_hud_b2.py`
  = 61 passed (`green-mjs.txt`); the wider statusline set (assembly /
  health / feed / loop / thompson-TUI / calibration / verification-debt)
  = 152 passed.
- Ruff under the repo ruleset on `scripts/ hooks/`: all checks passed
  (`ruff.txt`).
- `npx openspec validate rollout-chain-b2-display --strict`: valid
  (`openspec.txt`).
- Manifest regenerated and verified: 670 entries OK.

## Honest JOIN limits (documented, not worked around)

- Per-stage credit is not joinable by `step_id` (the bank receipt's
  `step_ref` never rides the durable row): the credit axis renders at
  chain grain in the decomposition line.
- The tick-summary (#1117) and judge-bonus (#1108) faces are not in the
  base: both render the explicit pending rows; the stubs activate when
  the merges land (the projection's activity join probes the module via
  `find_spec`, the snapshot's tick row shares the projection's join
  face — one implementation).

## Impact notes

- GitNexus impact before the edits (run from the main checkout):
  `policy_state.project` HIGH (5 impacted — the production stop path);
  mitigated by additive-only doc keys + unchanged consumers. The
  existing #769/#657 suites pass byte-for-byte behavior (dedup held,
  closure envelope single-message).

## Fix round (review FAIL → comment/lint only)

- Seven new-comment tracker references reworded by authority name (the
  tick-summary face / the policy-state projection / the keyed-
  consumption seam / the judge capped-bonus contract) — zero display
  behavior touched; the pre-existing baseline docstring tokens stay.
- The judge-bonus kind probe's `except ImportError: pass` de-silenced
  (default before the try, the house warn in the except branch — the
  explicit pending row still names the absent face).
- Gates after the fix: formal_code_lint 0 violations; comment_hygiene
  clean; silent-except suites 42 passed; core + statusline suites green
  (B2 34 in the focused run; the wider core+statusline set 163+52);
  ruff `scripts/ hooks/` clean; openspec --strict valid; manifest
  re-minted + verified 670 (the comment edits moved the two file shas).

