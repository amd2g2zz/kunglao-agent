# issue-1179-absent-things — design

## Shape

Three independent checkers with one shared posture:

- logic lives in new devkit modules, not in the gate runner;
- the gate runner only invokes them from the existing Engineering Quality
  gate (pre-commit quick set and CI release lane already run it);
- every checker has a pure-ish core (scan / ratchet / text validation)
  that the tests can pin, and a thin CLI;
- every unresolvable precondition has an explicit posture: recorded WARN
  (wiring), fail-with-re-record (compat), REFUSE (disclosure). No check
  silently passes because it could not run.

## Wiring reachability

**Diff base** (first match wins):

1. a non-empty staged diff, or `--staged`: base = `HEAD`, current = index.
   This is the pre-commit posture and reads the index rather than the
   working tree, so a partially staged file cannot hide a new symbol;
2. `--base REF`;
3. `git merge-base origin/dev HEAD`.

An unresolvable base calls the canonical `warn()` naming the reason and
the remedy, and passes. Rationale: a shallow CI clone without `origin/dev`
must not become a red build for an environmental reason, but the skip is
never silent — the warning is the receipt. The base override is a CLI
flag (`--base`), not a runtime switch: the semantics are devkit-only and
do not belong in the product switch registry.

**New symbol** means a public top-level `def` / `async def` / `class` in
the current version of a changed `scripts/**.py` or `hooks/**.py` file
whose name is absent from the base version of the same file. Private
names (leading underscore) are out of scope. Untracked files are unioned
into the changed set in ref mode (git diff does not see them).

**Declared production entrypoints**:

- `scripts/event_loop.py`, `scripts/kunglao-init.py`,
  `scripts/decide_face.py`, `scripts/settle_round_credit.py`;
- every `hooks/*.py` (hooks execute as scripts);
- any other `scripts/*.py` carrying an `if __name__ == "__main__"` guard
  (a CLI face, including a CLI added in the same diff).

**Caller exclusion**: `tests/`, `scripts/e2e/`, `experiments/` and
`scripts/mock_round_harness.py` are not scanned. The reachability graph is
built only from production files, so a harness-only caller cannot
contribute an edge.

**Chain**: a reverse call graph over the production files. Edges come
from `call(...)` (name or attribute callee, with `from ... import x as y`
alias resolution) and from imports (importing a module executes its
body). BFS from the new symbol's callers succeeds when it reaches a node
located in an entrypoint file. File-level entry is deliberate: the gate
reconciles "never called from production", not "the production caller is
itself reachable".

**Allowlist** (`devkit/wiring-allowlist.json`): schema
`wiring-allowlist/1`. An entry carries `symbol` (`path::name`),
`rationale` (non-empty) and `issue` (matching `#<digits>`). Missing fields
fail the gate: an exemption ledger that cannot be audited is not an
exemption. Runtime dispatch (action maps, registry tables) is the only
sanctioned exception class.

## Compat residue ratchet

**Vocabulary** is module-level data (`COMPAT_PATTERNS`), each entry with a
name, a compiled regex and a description:

| id | shape |
|---|---|
| `backcompat` | backward/back compatibility prose |
| `legacy_identifier` | `_legacy_candidate_support`, `LegacyStore`, `LEGACY_*` |
| `legacy_branch` | prose naming a legacy branch/path/fallback |
| `deprecated_since` | deprecated-since alias annotations |
| `old_fallback` | "fall back/fallback to the old/legacy/previous ..." |
| `old_path_marker` | "old/previous/prior path/branch/behavior/logic" |
| `compat_shim` | a compatibility shim/layer/path/branch |

The vocabulary is deliberately narrow: prose about legacy *data* or
legacy *configuration* is not counted; identifiers must carry the
snake/camel/upper shape; fallback forms must name an old target.

**Baseline** (`devkit/compat-baseline.json`, schema `compat-residue/1`)
records per-file totals and the pattern-id list. Generator mode:
`--write`. Ratchet: total above the recorded value fails; a file absent
from the baseline is compared against zero (a new file with any marker
fails); a total below baseline is a note asking for a deliberate
re-record. The pattern-id list is compared against the module constant —
drift fails with the re-record command instead of silently re-baselining.

## Decision disclosure

A handoff must contain:

```
## Decisions beyond the spec

- <discretionary choice>: <sanction>
```

with sanction tokens `owner ruling`, `owner decision`, `issue #N`,
`issue clause`, or `spec clause`; or a first content line
`none — <reason>`. Missing section, empty section, bullets without a
sanction, and inaccessible handoffs all fail.

**Boundary**: enforcement applies to segments with `status = accepted`
whose `updated_at` is at or after `DISCLOSURE_EFFECTIVE_TS`
(2026-12-11T00:00:00Z). Older accepted chains keep the shape they were
written under and are not re-checked. An accepted segment with a missing
or naive `updated_at` cannot be dated and is enforced (the record must be
fixed).

**Wiring**: `devkit/chain_acceptance.py check` appends the disclosure
findings as REFUSE. Handoff lookup defaults to
`<chain-dir>/<segment-id>/handoff.md`; a segment row may override it with
a `handoff` field relative to the chain directory.

## Degrade postures

| check | precondition unresolved | posture |
|---|---|---|
| wiring | diff base unresolvable | canonical `warn()`, gate passes |
| wiring | allowlist malformed | gate fails |
| compat | baseline missing/malformed, vocabulary drift | gate fails with the re-record command |
| disclosure | handoff inaccessible | acceptance REFUSEs |
