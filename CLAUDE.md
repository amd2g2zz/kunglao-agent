<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **kunglao-agent** (58995 symbols, 126384 relationships, 300 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

> Index stale? Run `node .gitnexus/run.cjs analyze` from the project root — it auto-selects an available runner. No `.gitnexus/run.cjs` yet? `npx gitnexus analyze` (npm 11 crash → `npm i -g gitnexus`; #1939).

## Always Do

- **MUST run impact analysis before editing any symbol.** Before modifying a function, class, or method, run `impact({target: "symbolName", direction: "upstream"})` and report the blast radius (direct callers, affected processes, risk level) to the user.
- **MUST run `detect_changes()` before committing** to verify your changes only affect expected symbols and execution flows. For regression review, compare against the default branch: `detect_changes({scope: "compare", base_ref: "master"})`.
- **MUST warn the user** if impact analysis returns HIGH or CRITICAL risk before proceeding with edits.
- When exploring unfamiliar code, use `query({search_query: "concept"})` to find execution flows instead of grepping. It returns process-grouped results ranked by relevance.
- When you need full context on a specific symbol — callers, callees, which execution flows it participates in — use `context({name: "symbolName"})`.
- For security review, `explain({target: "fileOrSymbol"})` lists taint findings (source→sink flows; needs `analyze --pdg`).

## Never Do

- NEVER edit a function, class, or method without first running `impact` on it.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis.
- NEVER rename symbols with find-and-replace — use `rename` which understands the call graph.
- NEVER commit changes without running `detect_changes()` to check affected scope.

## Resources

| Resource | Use for |
|----------|---------|
| `gitnexus://repo/kunglao-agent/context` | Codebase overview, check index freshness |
| `gitnexus://repo/kunglao-agent/clusters` | All functional areas |
| `gitnexus://repo/kunglao-agent/processes` | All execution flows |
| `gitnexus://repo/kunglao-agent/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
|------|---------------------|
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
<!-- kunglao:gitnexus-fallback:start -->
## Unindexed trees — conditional detect_changes mandate and recorded fallback

This hand-maintained section governs when the generated GitNexus block above cannot be satisfied. A fresh chain worktree has no `.gitnexus/`, so `detect_changes()` cannot run there — `detect-changes` only reads the diff of the tree it runs in, and there is no cross-tree option.

- The commit mandate is conditional: run `detect_changes()` before committing **when the tree you commit from has a current index**. A stale-index verdict is not trusted — the existing index-freshness requirement applies before any verdict.
- The sanctioned fallback is explicit and recorded; a skipped `detect_changes` is never silent:
  1. Run `impact -r <repo>` on each changed symbol to establish blast radius cross-tree (this works from any tree).
  2. Record in the handoff: `detect_changes unavailable: no index for <tree>`.
- Never run an indexer in the main checkout that rewrites the context files (`CLAUDE.md` / `AGENTS.md`) — overwriting the owner's context files is forbidden. When a refresh is needed, use the safe path: `node .gitnexus/run.cjs analyze --skip-agents-md`.
<!-- kunglao:gitnexus-fallback:end -->
## GitHub Workflow

- Repository: `amd2g2zz/kunglao-agent` (public, canonical). Issues and PRs are written in English only — milestones, titles, and bodies.
- **Privacy — public surfaces are public domain.** Never write into issues/PRs/docs: target-site identity (domains, companies, business semantics), protection-vendor names or mechanism details (bot-manager products, challenge mechanics, response tokens), target-combinable details, owner/session quotes, or process narrative (timelines, spend). Real-run cases are always generalized ("the target site's commercial bot-manager", "a JS-challenge handshake"); issue bodies are pure technical description. Internal workspace codenames are fine. Grep for target-identifying terms before filing.
- **Skip all issues and PRs not authored by our own account** (`kunglao-agent` or `amd2g2zz`). Do not triage, translate, reply to, close, or act on external contributions unless the owner explicitly asks. Community issue #52 is the reference case: acknowledged once by owner decision, then left alone.

## Python Environment Discipline (uv-only)

- Every python invocation that needs the project env runs through `uv run python ...` — uv puts the project `.venv/bin` first on the child PATH, so hooks and subprocesses inherit the right interpreter.
- Never `pip install` / `pip3 install`: dependencies live in `pyproject.toml`; apply them with `uv sync` (uv.lock is the truth). Ad-hoc tool installs use `uv pip install` (uv-prefixed only), never bare pip.
- Never bare `python3` for env-dependent work: on real machines PATH is unreliable — a stray venv can shadow the system python, and `pip3` and `python3` can be different interpreters.
- Missing uv? `curl -LsSf https://astral.sh/uv/install.sh | sh`.
