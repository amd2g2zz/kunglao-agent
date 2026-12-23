# issue-1190-precommit-hygiene-battery — design

## Context

`devkit/githooks/pre-commit` invokes `devkit/quality_gates.py` with the
explicit gate list `1 3 4 5 6 7 8 9 10`. The release-check `lint-hygiene`
job runs ten repo-owned checks that are not in that list. The two
surfaces drifted apart because nothing mechanically compared them: the
CI job's step list is workflow prose, and the battery is a hardcoded
gate tuple in the hook template.

## Goals / Non-Goals

- Goals: the local battery runs every deterministic lint gate CI runs;
  a violation fails locally with the gate's own message; the parity is
  guarded by a test so the next CI lint step cannot silently skip the
  battery.
- Non-Goals: replacing CI as the authority, changing any hygiene gate's
  detector/baseline/exit code, adding a workflow, or touching the
  deployed `hooks/` `scripts/` `tools/` surface.

## Decisions

### D1 — a dedicated Gate 11, not an extension of Gate 3

Gate 3 already carries the devkit ratchets (structure, compat residue,
wiring) and its failure diagnosis is "engineering quality". The hygiene
battery is a composition of ten independent gates whose failures must be
attributed per check. A dedicated gate is independently selectable
(`quality_gates.py 11`), keeps the failure surface clear, and joins the
battery by name rather than by side effect.

### D2 — the check registry lives in `devkit/hygiene_battery.py`

`quality_gates.py` is close to its file-size limit and is scanned by the
structure ratchet. The new helper owns the registry, subprocess runner,
and output formatting; the runner gains a thin gate function (import +
delegation) so the addition stays small.

### D3 — every check is a subprocess through the current interpreter

The lints are entry scripts with their own CLI (`--root`, `--surface`,
positional root). Running them as subprocesses reuses the exact CI entry
points instead of importing private functions. `sys.executable` is the
interpreter that already runs `quality_gates.py` (the uv project env),
so `pyyaml`/`ruff` resolve without PATH assumptions; cwd is the repo
root so relative defaults (`release-manifest.yaml`) resolve. Ruff rides
`python -m ruff`, keeping the same interpreter coupling.

### D4 — all ten CI lint steps are wired; no sanctioned exclusions

Each check is deterministic, offline, and under one second on the warm
tree. The three that accept a root (`comment_hygiene_lint`,
`silent_except_lint`, `invocation_hygiene_lint`) receive the explicit
repo root so fixture tests can scope them. The rest resolve their repo
from their own location, exactly as in CI. Setup steps (checkout, uv
install, dependency sync) are not lint gates and are excluded by
construction in the parity test.

### D5 — fail closed on an unrunnable check

A missing script, missing interpreter module, or crash is a FAIL with
the check name, never a skip. A skipped hygiene face is the defect this
gate exists to close.

### D6 — the parity test derives the CI list from the workflow

`tests/test_hygiene_battery_1190.py` parses
`.github/workflows/release-check.yml`, extracts the `lint-hygiene` job's
`uv run python <script>` and `uv run ruff ...` commands, and requires a
battery check per command (matched by script filename / command shape).
A future CI lint step without a battery entry fails the test, which is
the same failure the issue reports.

## Risks / Trade-offs

- The battery adds ten subprocesses (~2-4s warm) to every commit. The
  resident hook already runs `pytest --collect-only` and several AST
  scans; the added cost is small against a CI cycle.
- A developer environment missing `ruff` now fails the local gate
  loudly instead of skipping; that is intentional (D5) and the project
  env declares ruff.
