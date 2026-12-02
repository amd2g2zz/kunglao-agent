# rollout-chain-b2-display — tasks

## 1. Baseline (RED first)

- [x] Record RED before the faces exist: `tests/test_chain_display_b2.py`
  24 failed / `tests/test_statusline_chain_hud_b2.py` 7 failed, saved as
  `red-python.txt` / `red-mjs.txt` under the pipeline's evidence
  directory.

## 2. The HUD producer (projection)

- [x] Extend `scripts/policy_state.py` additively: chain/workers/
  budget/health/activity fields, every join fail-open, the dedup
  signature gains the display fields.
- [x] The tick-summary stub (try-import probe, explicit pending row).

## 3. The HUD view (renderer)

- [x] Extend `scripts/statusline_render.mjs`: `findPolicyState` (the
  bounded walk), the fixed HUD template, the honest idle/DOWN faces,
  the flags vocabulary, the one-line density cap.

## 4. The TUI narrative

- [x] Extend `scripts/rl_digest.py`: chain-open / stage / settle lines
  with the charter's exact throttles + content-hash dedup
  (`runs/.rl-digest-chain.json`), the ≤16-line settle snapshot with the
  credit decomposition + the two stub rows, `emit_transcript`.
- [x] Wire the round-closure digest block to print the joined block
  (display-only, inside its existing cage).

## 5. Registration (LAST)

- [x] `scripts/README.md` rows updated (policy_state.py, rl_digest.py);
  README.md statusline paragraph carries the chain HUD.
- [x] Manifest regenerated (`deploy_manifest.py --write`, `--verify` OK
  670 entries).
- [x] OpenSpec change `rollout-chain-b2-display` passing
  `npx openspec validate rollout-chain-b2-display --strict`.
- [x] Fingerprint: no new row — `policy-state-fresh` already gates the
  projection file the HUD consumes; the chain faces add no new ledger.
