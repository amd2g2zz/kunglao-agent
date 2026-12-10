# issue-1179-absent-things — tasks

## 1. RED

- [x] 1.1 `tests/test_wiring_gate.py`: the mock-only caller shape fails;
      production and attribute call chains pass; tests/e2e callers do not
      count; classes follow the rule; the allowlist requires rationale +
      issue; an unresolvable base is a recorded WARN; staged mode reads
      the index; private and pre-existing symbols are ignored; a new CLI
      with a `__main__` guard is an entrypoint.
- [x] 1.2 `tests/test_compat_residue.py`: `--write` seeds and check is
      clean; a newly added legacy branch fails; a new file starts at
      zero; shrinking passes with a re-record note; legacy identifiers
      are counted; the vocabulary is baseline data and drift fails.
- [x] 1.3 `tests/test_decision_disclosure.py`: missing section fails;
      `none — reason` and sanctioned entries pass; an unsanctioned FIFO
      ordering fails; empty section fails; chain acceptance refuses a
      post-boundary accepted segment without a handoff and passes with
      one; pre-boundary accepted segments are not re-checked;
      non-accepted segments are not checked.

## 2. GREEN — wiring

- [x] 2.1 `devkit/wiring_gate.py`: diff-base resolution (staged /
      `$KUNGLAO_DIFF_BASE` / merge-base), new-public-symbol extraction,
      duplicate-aware caller graph, entrypoint set, allowlist loader,
      recorded-WARN degrade.
- [x] 2.2 `devkit/wiring-allowlist.json`: schema + empty entry list.

## 3. GREEN — compat residue

- [x] 3.1 `devkit/compat_residue.py`: fixed pattern vocabulary,
      per-file scan, shrink-only ratchet, vocabulary-drift guard,
      `--write` generator.
- [x] 3.2 `devkit/compat-baseline.json`: seeded from the current tree
      with `--write`.

## 4. GREEN — decision disclosure

- [x] 4.1 `devkit/decision_disclosure.py`: section parser, sanction
      vocabulary, `none — reason` form, effective-timestamp boundary,
      per-record check, standalone `check-handoff` CLI.
- [x] 4.2 `devkit/chain_acceptance.py`: append disclosure findings as
      REFUSE; import failure is unverifiable (exit 2).

## 5. Wire and document

- [x] 5.1 `devkit/quality_gates.py` gate 3 runs compat residue and
      wiring next to the structure ratchet (import failure fails the
      gate).
- [x] 5.2 `devkit/README.md` documents the three checks, their commands
      and their degrade postures.
- [x] 5.3 `devkit/docs/development-standard.md` adds the disclosure
      section to the handoff fixed fields.

## 6. Verification

- [x] 6.1 The three new test files green on the implementing tree.
- [x] 6.2 `tests/test_deploy_manifest_783.py` + `tests/test_declaration_scan.py` green.
- [x] 6.3 `devkit/quality_gates.py 3 --quiet` ALL-PASS.
- [x] 6.4 `scripts/deploy_manifest.py --verify` OK (devkit files are not
      deployed, so the count is unchanged).
- [x] 6.5 `openspec validate issue-1179-absent-things --strict` green.
- [x] 6.6 `ruff check` clean on the new modules and tests.
