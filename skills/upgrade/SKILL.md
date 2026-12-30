---
name: kunglao-agent:upgrade
description: >-
  Migrate a legacy workspace's framework scaffold forward to the current
  kunglao-agent release. Hooks rewire, template refresh, ALWAYS_ARMED hook
  state repair, toolchain manifest refresh, event vocabulary updates, and
  `.agent/` metadata seeding. **User data is never touched** — the
  seven user-data dirs (claims/ facts/ runs/ hypotheses/ notes/ evidence/
  oracle/) are sha256-normalized before/after; any byte difference aborts
  with `RC_IRON_RULE=4` and the pre-upgrade snapshot stays on disk for
  forensics. Use `--dry-run` to print the per-item plan without writing.
  Wraps `scripts/kunglao_upgrade.py` + the post-upgrade git snapshot path
  (legacy no-git workspaces only). Use when an
  initialized workspace's version stamp trails the skill package and you
  want it brought current without losing analysis data.
arguments: [workspace]
argument-hint: <workspace> [--dry-run] — no args → guided workspace prompt
---

# kunglao-agent:upgrade — workspace framework-scaffold migration

Promotes a legacy workspace forward through the migration registry until its
stamp matches the current skill package. The seven user-data directories are
hashed (stamp-line-normalized) before/after; any byte difference aborts and
keeps the pre-upgrade snapshot on disk for forensics.

## The upgrade transaction (the one documented path)

Every real run executes seven steps in order; any failure in steps 2-5 rolls
the workspace back byte-identical to the snapshot:

1. **git snapshot first** — the rollback point is committed (repo-less
   workspaces get `git init` + the snapshot; a dirty repo's state IS the
   snapshot) before any mutation.
2. **REMOVE old files** — every manifest-unknown file in the deployed trees
   (`.claude/` hooks, agents, references, templates, tools, scripts) is
   deleted outright; the snapshot is the safety net, so there is no backup
   step (`git` restores anything the scan got wrong).
3. **Deploy the new files** — the full deployment manifest is copied into
   the workspace (the deployment-copy face; fail-loud on an unreadable
   manifest or an env-import gap).
4. **Update config** — the version migration items run (hooks rewire,
   ledgers, stamps, frame merge) plus the stamp tail.
5. **Self-check** — `hooks_selfcheck` runs as the transaction's test face:
   repairs are attempted first, then the hook-chain verdict gates the run.
   A red chain after the repair face rolls everything back (RC 7). The
   wider operational rows (MCP supply, oracle registration) ride the
   report without gating the migration.
6. **OK -> reload prompt** — the success summary explicitly states a
   session reload is required for the new deployment to take effect (hooks
   are wired but dormant until then): run `/reload-plugins`.
7. **Failure -> rollback** — the tree is restored to the snapshot
   (`reset --hard` + a scoped clean); the stderr trail names the failed
   step.

The sub-command faces keep their names and declare their coverage:
`hook_activation.py --wire-up` covers the config/wiring faces only;
`--deploy-local` covers copy + register only — neither takes the snapshot,
runs the prune, or gates on the selfcheck. The full transaction is this
skill.

## No arguments

Print a guided workspace prompt — `cwd` is a candidate only with explicit
confirm, never guess, never a bare argparse error. The user must point at the
workspace to migrate. A workspace with no version stamp (`RC_UNKNOWN_ORIGIN=3`)
must be initialized first with `/kunglao-agent:init`.

## Exit-code contract (for skill UX mapping)

| RC | Meaning | Skill UX |
|---|---|---|
| `0` | migrated / already at target / dry-run plan printed | "done" |
| `3` | workspace has no version stamp | "refused, run init first" |
| `4` | iron-rule violation — user data drifted | "user-data drift detected, snapshot at `<workspace>/.kunglao-upgrade-pre-snapshot/` kept on disk; restore from snapshot" |
| `6` | dirty owned-repo — migration needs a clean rollback anchor | "refused: commit or stash first (commands on stderr), then re-run" |
| `7` | incomplete — a transaction step failed or the finish sequence aborted; the tree was rolled back to the pre-migration snapshot | "warning: fix the cause named on stderr (deploy face, prune, or the selfcheck hook-chain verdict) and re-run /kunglao-agent:upgrade" |
| `8` | anchors pending — the required intake answers (goal_verbatim / success_criterion / verification_method) are missing from `task_spec.yaml`; the interview rode stdout as pending-decision JSON (flow `kunglao-upgrade`), collect via AskUserQuestion and re-run with `--resolve <answers.json>` | "collect the three anchors, re-run with --resolve" |

The upgrade completion report states anchor status explicitly: `anchors:
complete` (nothing asked, gates will pass) or `anchors: backfilled via
interview` (the answers were collected and written this run) — so the user
knows the analysis-entry and resume gates will pass before they start. The
interview is the FIRST face of every upgrade run: on a workspace with
missing anchors the pending exit 8 stops the run before any migration item
is applied or the stamp is refreshed. A
legacy workspace (initialized before the anchors existed) is backfilled
here instead of deadlocking: analysis entry and resume both refuse on
missing anchors, and a full re-init would destroy analysis state — the
upgrade interview is the sanctioned repair. Only the missing fields are
written; existing answers are never clobbered.

## CLI

```bash
uv run --project . kunglao upgrade <workspace>            # migrate
uv run --project . kunglao upgrade <workspace> --dry-run  # print plan only
uv run --project . kunglao upgrade <workspace> --resolve <answers.json>
                                 # anchor interview re-entry (after exit 8)
```

JSON envelope (when `--json` lands in a future commit):

```json
{
  "status": "ok" | "dry-run" | "already-current" | "refused"
          | "refused-dirty" | "iron-rule-violation" | "incomplete"
          | "anchors-pending",
  "rc": 0 | 3 | 4 | 6 | 7 | 8,
  "items": [{"name": "hooks_rewire", "action": "applied" | "noop" | "skipped", "detail": "..."}],
  "iron_rule_hash": {"pre": "...", "post": "..."},
  "started_at": "ISO-8601",
  "ended_at": "ISO-8601"
}
```

## Iron rule

The seven user-data directories (`claims/`, `facts/`, `runs/`, `hypotheses/`,
`notes/`, `evidence/`, `oracle/`) are read-only during the migration. Carriers
whose framework stamp rides ON data files (comment form) have the stamp
line normalized away before hashing, so a sanctioned stamp refresh never
trips the rule.

## Update identity (source head hash)

Currency is keyed on the update IDENTITY, not the version string. The
executing source tree's git head hash is recorded in the workspace's
deployment carrier (`<ws>/.claude/deployed-manifest.json`, field
`source_head`; the version stays there as human metadata, `source_version`),
and a workspace carrying deployed copies is refreshed whenever the head
hash differs — even at an equal version string, the re-cut release batch
case. The refresh reports the explicit `<old> -> <new>` hash change;
`already at version ... (source head <hash> — current)` is reported only
when the head hash matches. On non-git installs (plugin/zip copies) the
deploy-manifest digest carries the same identity, so a same-content install
still reports current.

## Out of scope

- Touching user data — abort + snapshot instead.
- Initializing an un-stamped workspace — refuse and direct to `/kunglao-agent:init`.
- Downgrading a workspace to an older stamp — `kunglao upgrade` is forward-only; downgrading is not in scope.

## Related

- This skill is a render surface of `skills/subcommands.yaml` (the
  subcommand UX single source) — keep the frontmatter argument-hint in
  sync with the registry.
- Declarative convergence upgrade (CLI shape + migration registry).
- Post-upgrade git snapshot for legacy no-git workspaces + explicit banner.

## Deploy-surface items (migration entry 0.1.4)

The `0.1.4` migration completes the deployment surface so an older
workspace reaches parity with the current install. Every item is idempotent
and WARN-only (a degraded item never flips the exit code):

| Item | Behavior |
|------|----------|
| `agents_refresh` | ws `.claude/agents/*.md` re-copied byte-exact from the executing install when md5s differ (semantics) |
| `claudemd_merge` | collect-and-merge: frame rebuilt from the CURRENT template; task_spec constraint block + out-of-frame sections stay byte-exact; unplaceable legacy bodies are skipped untouched |
| `mcp_refresh` | missing `.mcp.json` -> init-parity scaffold; existing files are never clobbered |
| `env_manifest_refresh` | missing `env-manifest.yaml` ledger backfilled via channel resolution (defaulted-local WARNs); existing ledgers get only the `kunglao_version` bump |
| `toolchain_manifest` | code-reality face: `runs/.init-report.json skill_version` refreshed; absence reports toward re-init, never fabricates state |
| `uv_sync` | `uv sync --locked --project <install root>`, timeout-bounded; all failures are WARN faces |
| `skill_staleness` | detect-only install lag report (below) |

### Install staleness (`skill_install_staleness`)

Read-only comparison of the executing install's HEAD against its remote
ref (upstream when set, else `origin/<branch>` — no network fetch). The
stderr trail carries the verdict:

```
[event] name=skill_install_staleness status=warn install=... behind=N
[event] name=skill_install_staleness status=ok   install=... behind=0
[event] name=skill_install_staleness status=skip (not a git clone)
```

`behind=N` means the running scaffold itself is older than upstream:
update the skill package (`git -C <install>` pull / plugin update) and
re-run `/kunglao-agent:upgrade` afterwards. Upgrade never self-updates.
