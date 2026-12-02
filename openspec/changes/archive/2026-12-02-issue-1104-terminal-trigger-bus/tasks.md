# Tasks — issue-1104-terminal-trigger-bus

- [x] SDD proposal + design + spec delta (this change)
- [x] GitNexus impact from the main checkout (index degraded — binder
      exception, all queries 0-impacted/UNKNOWN lower bound; caller faces
      confirmed by text search, recorded in the pipeline notes)
- [x] RED: store face — a store-minted terminal transition emits
      `claim_settled` (injection: no Edit/Write tool call);
      `tests/test_terminal_trigger_1104.py` (fails on HEAD; red output in
      `.claude/PRPs/relay/evidence/v016-rc4/1104-fix/red.txt`)
- [x] RED: sweep face — empty event batch + pending terminal claim runs
      `notes_rollup` (injection: zero claim_settled rows)
- [x] RED: stop face — `worker-status-w1.md` (worker-id naming, claim
      binding) decides the outcome; SubagentStop scans the launch-stash
      namespace (spy on `sweep_orphan_launches`)
- [x] GREEN: `claims_store.apply` terminal-edge emission (fail-open cage;
      actor `claims_store:<event>`) + `emit_settlements` actor parameter
      (default `hook:write_guard`, row shape pinned)
- [x] GREEN: `terminal_pending` gate in `mechanism_scheduler` +
      `mechanisms.yaml` notes_rollup flip (H1 amendment recorded in the
      entry description)
- [x] GREEN: `_worker_outcome` claim-binding scan (newest mtime wins
      across naming shapes; claim-named lookup kept) + `_kernel_faces`
      orphan-sweep cage
- [x] Wall-tax pin: nothing pending skips the sweep; non-terminal churn
      and refused mints emit nothing
- [x] Cage pin: a scan fault never disturbs the stop path (rc 0 + closure
      row lands)
- [x] Re-pin the H1 integration test to the amended contract
      (`tests/test_mechanism_scheduler_878.py` — settlement lands BETWEEN
      passes; the two faces agree)
- [x] Liveness fingerprints registered (`store-settlement-event`,
      `terminal-sweep-pending`, `orphan-sweep-loud`) + doc rows
- [x] Production-shape replay fixture `terminal-settlement-1104.json` +
      registered assertion (empty batch -> pending-only sweep ->
      SETTLED_RED polarity row); replay gate all green on committed shapes
- [x] Real-workspace copy replay (/tmp/kl-1104-fix/ws-replay2 — copy of
      ws-…-89538): store settle -> claim_settled; mech pass sweeps;
      task row SETTLED_RED/task-oracle-red; legacy stash refused #799 and
      NAMED by the stop-face sweep; three fingerprints PASS
      (evidence/v016-rc4/1104-fix/replay.txt)
- [x] deploy_manifest --write + --verify (658 entries OK)
- [x] `openspec validate issue-1104-terminal-trigger-bus --strict` exits 0
- [x] Full `uv run pytest -q` at the worktree root: no NEW failures vs the
      3-failure armed-seal env baseline (`tests/test_seal_799.py` unarmed
      faces fail on any machine whose learning key exists — pre-existing,
      confirmed by stash-run without the change) + the pre-existing
      `test_bash_fact_guard_faces_818` failure (confirmed on the CLEAN
      base commit 530e8f39 in a throwaway worktree)
- [x] detect-changes on the branch diff: no out-of-scope symbols
- [x] Supplement (orchestrator, R1 same-family gap): the scalar settlement
      pass rides the deterministic stop face — RED (full sanctioned chain
      asserts a q-cell-obs source=settlement row; fails on HEAD),
      GREEN (`_kernel_faces` settle-pass cage), posteriors consumer face
      pinned; `qcell-settlement-banked` fingerprint registered;
      acceptance replay (fresh ws-…-89538 copy + redeploy receipt):
      source=settlement row + posterior-store row keyed by the dispatch +
      compute_priors readable (evidence/v016-rc4/1104-fix/replay.txt).
      compute_priors stays CLI (cross-workspace aggregate; no
      single-workspace host) — reported to the orchestrator.
