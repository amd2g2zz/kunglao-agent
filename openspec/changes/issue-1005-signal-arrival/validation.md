# Validation receipt

The tests use synthetic workspaces only. No sample was executed on the
host. Workspaces are built through the public faces production calls
(`claims_store.begin_dispatch`, `q_cells.record_dispatch_observation`,
`q_cells.observe_settlement`, `q_cells.amend_settlement`,
`q_cells.observe_step_credit`, `q_cells.observe_step_calibration`,
`priors.seed_intake_prior`, `compose.write_seam`, `policy_state.run_face`,
`consolidated_ledger.append`, `kunglao_log.emit`); two artifacts have no
public writer and are written in their production shape (the staged
decision receipt and the plan receipt). Evidence files are under the
pipeline's evidence directory, outside the repository.

Before the module existed:

- RED: `tests/test_signal_arrival_1005.py` — 41 failed, every failure the
  absent script.
- RED for one regression found by reading the module: a `~` workspace path
  was checked after `expanduser` but read without it, so the report printed
  "no data" for every count; the new test failed on that code
  (`'no data' == 1`) before the fix.

After the first review, on the module as it was reviewed:

- RED: the new and changed tests — 8 failed, 44 passed of 52 cases: three
  for the settlement count, two for a dispatch id of the wrong type, one
  for an empty dispatch id, two for the build block.
- RED for the three items that change tests only (the read-only proof, the
  empty-list rule, a source of the wrong kind): on a copy of the tree the
  matching mutants survive the tests as they were reviewed and fail the new
  ones; the external bracket reported no difference for a file created and
  deleted in the workspace root, and reports one now.
- RED for one crash found while verifying, after the review's items: a JSON
  line or document nested deeper than the decoder can go — 2 failed with
  `RecursionError`. The crash depends on the interpreter: the project's
  interpreter here (3.11) refuses a nesting of 1000, the newest on the host
  (3.15) refuses only the larger depth the test uses.
- GREEN: `tests/test_signal_arrival_1005.py` 54 passed; with
  `tests/test_rlvr_facade_756.py` 58 passed.

Gates on the final files:

- `tests/test_formal_code_lint.py` and `tests/test_comment_hygiene_lint.py`:
  34 passed. Both failed on the first version of the new files (an issue
  number in the module docstring; tracker references in docstrings and
  comments) and pass since the comments were rewritten; no ledger entry was
  added.
- `ruff check` on the module, the test file and `scripts/rlvr/__init__.py`:
  passed.
- Registration modules (declaration scan, release receipt, deployment
  manifest, closure and inversion, deploy shim, facade, dependency surface
  gate, doc sync, plugin manifest, entry registration): 159 passed.
- 31 hygiene and lint modules: 440 passed, 2 skipped; 27 gates that walk
  the tree's Python files: 425 passed.
- The tier tests under a whole-tree collection: 20 passed, 1 skipped. The
  two `tests/test_tier_census.py` tests fail when that module is run on a
  subset, by design.
- A whole-tree collection without executing anything: 14791 tests, 54 of
  them the new module, no collection error.
- `python scripts/deploy_manifest.py --verify`: 664 entries verified.
- `openspec validate issue-1005-signal-arrival --strict`: valid.
- Mutants of the module, each alone on a copy of the tree: 28, of which 27
  are caught by the tests. The one that survives removes the numeric-credit
  guard of the credit rows; no production writer can write a non-numeric
  credit.
- The fourteen damaged shapes of the first review (a list or an object as a
  dispatch id, wrong kinds and wrong types in every column, odd bytes): all
  read, exit 0.

Not re-run after the review's fixes, and standing from the first leg's
files: the six deployment suites (95 passed).

Read-only proof on the two real workspaces the pipeline notes name. Each
run is bracketed by a sha256 + mtime snapshot of every entry (files,
directories, symlinks) and of the workspace root: both pairs of snapshots
are identical, the report exits 0 with empty stderr, and no file appears.
The bracket reports a difference when a file is created between its two
snapshots, when one is created and deleted in the workspace root, and when
one is created and deleted under `runs/`. Neither workspace changed between
the first leg's runs and the runs after the review's fixes. The reports stay
under the pipeline's evidence directory, outside the repository; their
numbers are in the pipeline notes.

Not verified: the per-family q-cell posterior (not computed — its reader
writes when the seal is armed), results at the pinned tip (the paid half
of slice N0 waits for the model channel), and the full test suite (not
run). This change does not close issue #1005.
