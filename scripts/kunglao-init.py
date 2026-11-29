#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kunglao-init — workspace initialization + re-init protection (phase 3.5, E-init.1-4).

Standalone CLI (not a kunglao.py subcommand, module-design L448):
    python kunglao-init.py [<workspace>] [--type windows|linux|android|web|macos]
        [--target <bins/ file>] [--resolve <answers.json>] [--force]
        [--hooks-json <path>] [--profile-root <path>]

#455 target alignment (intake step 0): the analysis TARGET is an explicit
    user-aligned input, never the first file in bins/ by sort order. Any
    undecided intake item (workspace / target / target_object / type) makes
    init print a structured pending-decision JSON to stdout and exit
    RC_PENDING_DECISIONS=8 (fail-closed, zero scaffold) — the AGENT layer
    collects answers via Claude Code's native question capability and
    re-runs with --resolve <answers.json>. Scripts NEVER read stdin as a
    user channel (stdin is not the user in Claude Code; isatty is
    untrustworthy) — all input()/confirm sites are gone. Containers
    (MSI/CFBF, APK/zip) are detected, their contents listed, and their
    type is never guessed. The persisted type (explicit > --resolve answer
    > analysis_state.txt) selects the toolchain contract; android never
    touches the VMware/VBox channel (toolchain.CHECK_SETS).

Structural oracle-anchor intake: after target alignment, init ASKS for
    the three required task_spec answers (goal_verbatim / success_criterion
    / verification_method) through the same pending channel — the asking
    lives in the script, not in agent goodwill. A run without them pends
    (exit 8, nothing scaffolded); the --resolve re-entry fills only the
    missing fields and pre-fills the completion oracle's task_text from
    the verbatim goal. No exit path reports success with blank anchors;
    the analysis-entry/resume refusal (rc 7) stays as the second line of
    defense.

#304 type-aware extension:
    --type explicit > --resolve answer > persisted project_type >
    pending (sniff suggestion rides in pending context ONLY — never
    adopted). The type is persisted to analysis_state.txt
    project_type=<type>; the template is chosen by type.
    Init-completeness = [initialized] marker AND project_type declared

#451 init negotiation interface: the toolchain gate's FAIL surface is
    split per the #448 taxonomy — WARN-degradable tool misses
    (pefile/floss/die) become an enumerated menu (disk candidates from
    KUNGLAO_TOOL_DIRS first, then install / use-path:<candidate> / skip /
    degrade) pended through the #455 channel (exit 8 + --resolve
    answers, decision ids `install:<item>`); any non-negotiable HARD
    miss keeps the #304 human-event refusal exit 4 for that round. Every
    FAIL prints a machine-parseable next-action (action:/command:/
    option N: lines) and the refusal flushes stdout before its stderr
    block; stderr is utf-8 on every path.

#304 amendment (comment 304-5289955958): toolchain verification =
    verify-first + notify the human + refuse + cleanup.
    Flow: Phase 0 flag guard → resume check → no-sample friendly prompt
    (exit 5) → type determination → toolchain.check preflight (HARD items)
    → on FAIL: per-item install commands + refuse (exit 4) + cleanup.
    Cleanup removes ONLY entries created by this run (cleanup_scaffold,
    created list) — anything not created by this run is never deleted
    (real facts/ content must survive, F2).
    Only on PASS: scaffold + [initialized].
    --skip-toolchain is the test/ops escape hatch; the production path
    never skips.

#304 amendment 2 (review F1): a pre-#304 workspace whose [initialized]
    marker exists but lacks project_type → no longer a direct resume exit 0
    (env_check_gate would reject it forever with no mechanical repair
    path); instead write project_type (explicit > state > sniff >
    confirm) then exit 0.

#411 workspace-path shape gate: before any write (including hook install)
    the resolved workspace is classified (workspace_shape) — an existing
    workspace root (bins/ or claim-register.yaml), a creatable directory,
    or a refuse case. A sample directory (has bin/ but NO bins/) or a file
    passed as the workspace → REFUSE (exit 6, RC_PATH_SHAPE) with guidance,
    ZERO files written; .claude/ and every scaffold entry stay under the
    workspace root. The type sniffer and sample detector read bins/ ONLY
    (never bin/).

Init-completeness predicate (F6): single source in scripts/init_state.py;
this file imports it.


Phase 0 (#276): environment guard — CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS
    defaults to 0 (disabled).
    - flag truthy in process env (1/true/yes/on) → HARD refuse to
      scaffold (exit 3), repair guidance: unset then restart the session;
      do not use the teammate channel
    - unset/0 → in-session os.environ[flag]="0" + analysis_state.txt
      records agent_teams_flag=0 (default disabled)
    - Persisted settings: shell_defaults.apply ensures an existing user
      PowerShell profile (Documents/PowerShell and
      Documents/WindowsPowerShell) contains
      CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=0; actions are logged to init
      output (--profile-root injectable for tests; default Path.home())

Three-phase re-init-protected state machine:
    Phase 1 existence check: claim-register.yaml contains the
    `[initialized]` marker → resume mode
        - state_hash unchanged → exit 0, output "resume"
        - state_hash drifted (external edit) → stderr WARNING (drift),
          still exit 0 resume
    Phase 2 fresh initialization: scaffold (analysis_state.txt /
    global_plan.txt / runs/ etc.)
        + 3 structural seed claims (C-001 sample artifact identity /
        C-002 project type / C-003 sample hash — scaffold facts only,
        #412: init performs NO analysis)
        + idempotent hook deployment
    Phase 3 idempotency verify: marker present + seed count; a rerun does
    not re-seed / re-deploy hooks

state_hash = sha256(claim-register.yaml content (state_hash field
            normalized) + facts/_INDEX.md content + facts/ file listing
            concatenated sorted by name) — recorded in the [initialized]
            marker.

Hook deployment boundary (hard constraint): NEVER write the production
~/.claude/settings.json. Write only:
    - a settings.json copy specified by `--hooks-json <path>` (created if
      absent), or
    - <workspace>/.claude/settings.json (if it exists)
    Neither → skip deployment (log an explanation), never touch HOME.
"""
from __future__ import annotations



# issue 275 batch-3: fail-open handlers keep their liveness posture (never
# raise, never change the return shape) but must leave ONE trace - a stderr
# WARN naming the operation + reason, rate-limited to once per op until the
# reason changes (the _zof_warn pattern of issue 276; one ws per process,
# so op is the key).
import sys
_WARN_LAST: dict[str, str] = {}


# the boot-order warn twin: kunglao_log.warn is canonical, but this
# module runs before that import lands — the shape is deliberate,
# the rate-limit state is NOT shared with the canonical face.
def warn(op: str, reason: str) -> None:
    if _WARN_LAST.get(op) == reason:
        return
    _WARN_LAST[op] = reason
    print(f"[kunglao-agent] kunglao-init WARN (fail-open): "
          f"{op}: {reason}",
          file=sys.stderr)
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from collections.abc import Collection
from pathlib import Path

# #276: reusable CLI manages shell environment default lines (no inline
# execution). Per repo convention, inject scripts/ into sys.path before
# importing sibling modules (compatible with `python -m` style invocations).
from _common import scripts_bootstrap  # noqa: E402  (leaf prologue; sibling imports below)

_SCRIPT_DIR = scripts_bootstrap()
import shell_defaults  # noqa: E402
import toolchain  # noqa: E402  # #304: type-aware toolchain probes (check-before-scaffold gate)
import intake_promise  # noqa: E402  # #813: Phase 0 prescan promise (apkid/DIE/混淆先验/java 可达性显式落盘)
import intake_battery  # noqa: E402  # #460: intake probe battery (die-probe + apkid-prescan instrument, features from run #1)
import difficulty_calibration  # noqa: E402  # #15: sample difficulty calibration (intrinsic factors -> evidence/difficulty.json + task_spec difficulty: 键)
import init_channel_default  # noqa: E402  # #727 channel resolution (local fallback)
import oracle_anchors  # noqa: E402  # the three required intake answers (task_spec first-class fields)
import lane_spec  # noqa: E402  # issue 208: the task LANE (analysis material contract)
# #408: ask-then-install — interactive install prompts + MCP registration +
# re-probe (graceful degrade on decline; --assume-yes for CI/headless).
# #455: the interactive consent channel is gone (no stdin); ask_then_install
# runs only under --assume-yes, decline semantics preserved.
import toolchain_install  # noqa: E402
# #455: shared pending-decision schema — the structured intake channel
# (stdout JSON + --resolve re-entry) shared with #449/#451.
import decision_pending  # noqa: E402
# #451: init negotiation interface — the install/use-path/skip/degrade
# menu for WARN-degradable tool misses (enumerate -> choose via the #455
# pending channel) + the exit-4 human-event lane split (#448 taxonomy).
import toolchain_negotiation  # noqa: E402
# F6 (#304 review): init-completeness predicate = single source in init_state.py
from init_state import VALID_TYPES, is_init_complete, read_project_type, write_init_marker  # noqa: E402
import mcp_probe  # noqa: E402  (#316: MCP supply manifest/scaffold single source of truth)
# #454: wiring≠activation — the hooks-deployed output names the activation
# TTL window from the single source (never a second hardcoded 30).
from hook_activation import DEFAULT_TTL_MINUTES as HOOK_TTL_MINUTES  # noqa: E402
# #362: CLAUDE.md renders through the shared {{param}} engine (single
# rendering system with scripts/template_gen.py — leftover detection included)
import template_render  # noqa: E402
# #445: hook-entry construction + post-write self-check derive from THE
# canonical registration entry — init deploys a worker_budget subset but no
# longer hand-rolls its own entry shape or skips verification.
import hook_activation  # noqa: E402
import yaml  # noqa: E402  # #455: task_spec.yaml -> CLAUDE.md constraint section
# #450: environment facts single source — the CLAUDE.md "VM required" line
# is conditionalized per the resolved env manifest (manifest > task_spec
# derivation > conservative default; #449's requirements are consumed
# through env_manifest, never re-implemented here).
import env_manifest  # noqa: E402
# #536: template version stamp — single source pyproject.toml, written on
# the three text carriers at init, verified by hooks_selfcheck/env_check.
import claudemd_frame  # noqa: E402  (#755 G2: frame marker wrap on render)
import template_version  # noqa: E402
# #534: observability lifeline — every init phase emits one structured
# event under runs/logs/ (scaffold/toolchain/wire-up/cron-verify/render/
# exit). A missing row would break the observability chain end-to-end.
import kunglao_log  # noqa: E402

# #538 item 2: workspace carrier manifest — the disk-side snapshot resume
# (#466) diffs against. tools/_lib is a pythonpath root under pytest but
# NOT for standalone `python kunglao-init.py`, so load by file location
# (same pattern the tools/* CLIs use for lib_disasm).
_LIB_DIR = _SCRIPT_DIR.parent / "tools" / "_lib"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
import workspace_manifest  # noqa: E402


def write_workspace_manifest(ws: Path) -> Path:
    """#538: snapshot the carrier set (thin seam over tools/_lib)."""
    return workspace_manifest.write_manifest(ws)


MARKER = "[initialized]"
SEED_MIN = 3
HOOK_FILES = ("worker_budget.py",)  # DESIGN §7 0.3: PreToolUse + PostToolUse → worker_budget

# #478 deploy_env — the workspace engineering-environment layer (L1 hooks /
# L2 subagents / L3 MCP record / L4 skills). CORE_AGENTS deploy for every
# type; RE specialists stay orchestrator-dispatched (their routing table
# moved into routing, #135), never workspace-copied. AGENTS_SRC/SKILLS_SRC
# are the REPO's own tracked dirs — a workspace copy is the user's runtime
# artifact.
CORE_AGENTS = ("kunglao-worker.md", "kunglao-redteam.md",
               "kunglao-init-worker.md")
AGENTS_SRC = _SCRIPT_DIR.parent / "agents"
SKILLS_SRC = _SCRIPT_DIR.parent / "skills"
ENV_MANIFEST = "env-manifest.yaml"
HASH_RE = re.compile(r"state_hash=([0-9a-f]{64})")

# #367: review-gate pre-commit template + its install-time key placeholder.
# The template must never ship a real key path (the pre-#367 template
# hardcoded the author's Windows user path — dead gate everywhere else);
# the human-run --install-git-hooks stamps the installing user's absolute
# key path into the .git/hooks/pre-commit copy ONCE, at install time. The
# stamped literal preserves #147 anti-forgery: a commit-time HOME/USERPROFILE
# redirection cannot alter it.
REVIEW_HOOK_TEMPLATE = _SCRIPT_DIR.parent / ".claude" / "git-hooks" / "pre-commit"
REVIEW_KEY_PLACEHOLDER = "__KUNGLAO_REVIEW_KEY__"
REVIEW_KEY_NAME = "kunglao-review.key"
# #389: the review-gate hook runs via `uv run --project <skill_root>` — the
# skill root is stamped at install time (same stamp-once pattern as the key).
SKILL_ROOT_PLACEHOLDER = "__KUNGLAO_SKILL_ROOT__"

FLAG_NAME = "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS"  # #276: defaults to 0 (disabled)
AGENT_TEAMS_STATE_LINE = "agent_teams_flag=0 (default disabled)"

# #304 amendment exit codes (callers branch on codes, not stderr text):
RC_OK = 0
RC_ERROR = 1        # generic (argparse / fatal verify)
RC_FATAL_VERIFY = 2  # post-init idempotency verify failed
RC_FLAG_REJECT = 3   # Phase 0 (#276) agent-teams flag truthy
RC_TOOLCHAIN_REFUSE = 4  # toolchain HARD FAIL — human must install, no scaffold
RC_NO_SAMPLE = 5     # bins/ empty — friendly prompt (place a sample into bins/)
RC_PATH_SHAPE = 6    # #411: target is a sample dir / file, not a workspace root — refuse with guidance
RC_HOOK_WIRING = 7   # #445: hook deployment self-check FAILED (written layer/coverage/shape mismatch) — init FAIL, never a WARN
RC_PENDING_DECISIONS = 8  # #455: undecided intake item (workspace/target/
                          # target_object/type) — pending list on stdout,
                          # agent re-enters with --resolve; zero scaffold
RC_VERSION_MISMATCH = 9  # 0.1.6 sweep: existing-workspace stamp != skill
                         # version — the transactional upgrade is the only
                         # path forward (older AND newer refuse)

# #534: structured init report — same envelope shape as runs/.env-check.json
# (ts / phases[] / overall / exit). Phases are the six face labels from the
# #534 acceptance (scaffold / toolchain / wire-up / cron-verify / render /
# exit). Written BEFORE the exit so a crash leaves a non-empty report.
INIT_REPORT_PATH = Path("runs") / ".init-report.json"
# Phase labels — must match the keys in the phases list exactly so dashboards
# and tests can index by name. Adding a new phase = add a label + a writer.
INIT_PHASES = ("scaffold", "toolchain", "wire-up", "cron-verify", "render", "exit")


def _parse_init_report_keep() -> int:
    """Retention count, default declared by the registry. Parse failures,
    zero and negative values resolve to the default — a mistyped switch
    must not break init (fail-open class)."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    n = runtime_switches.get_int("KUNGLAO_INIT_REPORT_KEEP")
    return n if n >= 1 else 5


_INIT_ARCHIVE_RE = re.compile(r"\.init-report\.(\d+)\.json$")


def archive_previous_init_report(target: Path) -> Path | None:
    """#700 D1: rotate the existing report at `target` to a fresh numbered
    sibling (n = max+1) and prune the archive set to KUNGLAO_INIT_REPORT_KEEP.
    Never raises — history rotation must not break init (spec: rotation
    never breaks init). Returns the archive path, or None when nothing was
    rotated. Non-numeric siblings (e.g. user-created `.init-report.abc.json`)
    are ignored at scan, count, and prune."""
    if not target.exists():
        return None
    parent = target.parent
    max_n = 0
    try:
        for p in parent.iterdir():
            m = _INIT_ARCHIVE_RE.fullmatch(p.name)
            if m:
                n = int(m.group(1))
                if n > max_n:
                    max_n = n
    except OSError:
        return None
    archive = parent / f".init-report.{max_n + 1}.json"
    try:
        target.replace(archive)
    except OSError:
        return None
    try:
        print(f"kunglao-init: archived previous init report -> {archive}",
              file=sys.stderr)
    except Exception as exc:
        warn("archive_previous_init_report", f"{type(exc).__name__}: {exc}")
    keep = _parse_init_report_keep()
    try:
        archives: list[tuple[int, Path]] = []
        for p in parent.iterdir():
            m = _INIT_ARCHIVE_RE.fullmatch(p.name)
            if m:
                archives.append((int(m.group(1)), p))
        archives.sort()  # oldest first
        for _, p in archives[:-keep] if len(archives) > keep else []:
            try:
                p.unlink()
            except OSError as exc:
                warn("archive_previous_init_report_2", f"{type(exc).__name__}: {exc}")
    except OSError as exc:
        warn("archive_previous_init_report_3", f"{type(exc).__name__}: {exc}")
    return archive


def write_init_report(ws: Path, phases: list[dict], overall: str,
                      exit_code: int, *,
                      channel: dict | None = None) -> Path | None:
    """#534 + #700 + #727: write runs/.init-report.json — the structured init
    telemetry envelope. Rotates any prior report to runs/.init-report.{n}.json
    (n = max+1, pruned to KUNGLAO_INIT_REPORT_KEEP, default 5) so a failed
    cycle preserves the previous cycle's telemetry for resume (#466).
    Idempotent modulo the archive. #727: optional channel block
    (init_channel_default resolution) — omitted when None so pre-#727
    callers/tests stay byte-identical. Never raises — logging must never
    break analysis. Returns the path on success, None on OSError (degraded
    to stderr warning)."""
    try:
        from template_version import read_skill_version
        skill_version = read_skill_version()
    except Exception:
        skill_version = "unknown"
    doc = {
        "ts": utc_now(),
        "skill_version": skill_version,
        "phases": phases,
        "overall": overall,
        "exit": exit_code,
    }
    if channel is not None:
        doc["channel"] = channel  # #727: resolved channel decision block
    target = ws / INIT_REPORT_PATH
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"kunglao-init: WARNING cannot mkdir {target.parent}: {exc}",
              file=sys.stderr)
        return None
    # #700: rotate the prior report — fail-open at the call site too. The
    # helper itself is fail-open (D1) and returns None on any I/O fluke,
    # but a pathological archive (monkeypatched helper in tests, future
    # bug, or a Windows rename race) must NOT abort the fresh write —
    # the spec scenario pins this: "rotation never breaks init".
    try:
        archive_previous_init_report(target)
    except Exception as exc:
        warn("write_init_report", f"{type(exc).__name__}: {exc}")
    try:
        atomic_write(target, json.dumps(doc, sort_keys=True,
                                        separators=(",", ":"),
                                        ensure_ascii=False) + "\n")
    except OSError as exc:
        print(f"kunglao-init: WARNING cannot write {target}: {exc}",
              file=sys.stderr)
        return None
    return target

# #739 workspace git snapshot layer ------------------------------------------

GIT_SNAPSHOT_COMMIT_MSG = "kunglao-init: initial workspace commit"
GIT_SNAPSHOT_AUTHOR_NAME = "kunglao-init"
GIT_SNAPSHOT_AUTHOR_EMAIL = "init@kunglao.local"

# Snapshot hygiene (#739): git is the SNAPSHOT layer, not the state
# authority — immutable input and runtime noise never belong in commits.
# .venv/ goes beyond the #739 spec list as a measured pollution source:
# the workspace venv sits under ws/ and would swamp the initial commit.
GITIGNORE_SNAPSHOT = """\
# kunglao-init snapshot hygiene (#739): git is the snapshot layer, not
# the state authority. Immutable input + runtime noise stay out of commits.
# bins/  = sample binary: immutable analysis input, never rewritten
# runs/  = runtime telemetry noise (worker status, heartbeats, logs, init reports)
# .venv/ = workspace virtualenv: environment artifact, not reviewable state
bins/
__pycache__/
*.pyc
*.log
runs/
.venv/
"""


def _git_cmd(ws: Path, *args: str) -> str:
    """Run one `git -C <ws> ...` command (never a bare git: the workspace
    may live inside a host repo and a bare git would walk up and hit the
    WRONG repository). Raises FileNotFoundError (git binary missing) or
    CalledProcessError (git refused) to the caller."""
    cp = subprocess.run(["git", "-C", str(ws), *args],
                        capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
    if cp.returncode != 0:
        raise subprocess.CalledProcessError(
            cp.returncode, cp.args, output=cp.stdout, stderr=cp.stderr)
    return cp.stdout.strip()


def init_workspace_git(ws: Path) -> dict:
    """#739: final init step — turn the workspace into a git repo with one
    initial commit (the SNAPSHOT layer: review history / undo / experiment
    branches). Never the state authority: convergence decisions read disk,
    never git status.

    Semantics:
      - ws/.git already exists -> idempotent skip, {"status": "existing"};
      - git binary missing / git failure -> WARN (stderr + kunglao_log
        git_snapshot_skipped), return {"status": "skipped", ...}; init
        never fails on this (WARN tier, not HARD — #739);
      - success -> .gitignore + git init + add -A + initial commit with a
        bot author (no dependency on the host git identity config), then
        the multi-line [git-snapshot] banner teaching the three uses —
        always in `git -C <workspace>` form (nested-repo discipline).

    Returns {"status": "created", "commit": sha} on success.
    """
    if (ws / ".git").exists():
        print("[git-snapshot] workspace is already a git repo — "
              "snapshot layer kept as-is")
        return {"status": "existing"}
    try:
        # never clobber a user-written .gitignore (scaffold discipline)
        gitignore = ws / ".gitignore"
        if not gitignore.exists():
            atomic_write(gitignore, GITIGNORE_SNAPSHOT)
        _git_cmd(ws, "init")
        _git_cmd(ws, "add", "-A")
        _git_cmd(ws, "-c", f"user.name={GIT_SNAPSHOT_AUTHOR_NAME}",
                 "-c", f"user.email={GIT_SNAPSHOT_AUTHOR_EMAIL}",
                 "commit", "-m", GIT_SNAPSHOT_COMMIT_MSG)
        sha = _git_cmd(ws, "rev-parse", "HEAD")
    except FileNotFoundError:
        print("kunglao-init: WARNING git binary not found — workspace git "
              "snapshot skipped (init continues without the snapshot layer)",
              file=sys.stderr)
        kunglao_log.emit(ws, actor="init", action="git_snapshot_skipped",
                         detail="git binary not found")
        return {"status": "skipped", "reason": "git-not-found"}
    except (OSError, subprocess.CalledProcessError) as exc:
        stderr_txt = ""
        rc: int | None = None
        if isinstance(exc, subprocess.CalledProcessError):
            rc = exc.returncode
            stderr_txt = exc.stderr or ""
        hint = stderr_txt.strip().splitlines()
        last = hint[-1] if hint else f"git unavailable ({exc})"
        print(f"kunglao-init: WARNING git snapshot failed ({last}) — "
              "skipped (init continues)", file=sys.stderr)
        kunglao_log.emit(ws, actor="init", action="git_snapshot_skipped",
                         exit=rc, detail=last)
        return {"status": "skipped", "reason": "git-error"}
    print("[git-snapshot] workspace is now a git repo (initial commit done)")
    print("[git-snapshot] review history : git -C <workspace> log --oneline")
    print("[git-snapshot] undo a mistake : git -C <workspace> revert <sha>   (snapshot layer — disk is truth, git is NOT the state authority)")
    print("[git-snapshot] risky experiment: git -C <workspace> checkout -b exp/<name>  (merge back or abandon)")
    return {"status": "created", "commit": sha}


# #455: intake interaction order (zero-arg entry walks this sequence).
INTAKE_GUIDANCE = (
    "Intake order: workspace path -> analysis target (bins/ file) -> "
    "project type -> task requirements (#449 needs-first intake). Collect "
    "answers for each decision via the Claude Code native question "
    "capability (never script stdin), write them to a JSON file as "
    "{decision_id: value}, and re-run with --resolve <answers.json>."
)

# #538 eager scaffold: every docs/workspace-manifest.md directory row is
# materialized at init (no lazy ambiguity — "absent" must never mean "not
# yet decided"). runs/logs/ included per C-3 (the event dir was lazy).
# hypotheses/ landed its real writer with #528 (scripts/hypothesis_store.py).
# The rl-v2 ledger substrate is NOT here by ruling: runs/experience.jsonl
# is loop-owned — the learning loop's bootstrap creates it on first run,
# and init seeding it would pre-stage a state file the loop then trusts
# as its own history (the same face owns the one-workspace-one-run guard).
SCAFFOLD_DIRS = (
    "facts",
    "notes",
    "analyses",
    "evidence",
    "blockers",
    "runs",
    "runs/logs",
    "hypotheses",
    "scratch",
)
# #538 item 1: self-describing stubs for the agent-facing carriers ("本文件由
# init 创建; X 落于此当…"). Workers landing cold read these to know what each
# dir is for. Non-empty files are never clobbered (scaffold idempotency).
CARRIER_READMES = {
    "notes": (
        "# notes/ — 结果层 (results layer)\n\n"
        "本文件由 kunglao-init 创建。notes/ 落分析结果层 note 文件\n"
        "(frontmatter: id / claim_id / verify_status — convergence note 层读它)。\n"
        "可改正:先判 A 后改 B → 修 notes 并保留 supersedes: <prior-id> 链 (#528)。\n"
        "假设记录(claim 动机/竞态猜想)不落这里 — 那是 hypotheses/ 层 (#528)。\n"
    ),
    "analyses": (
        "# analyses/ — longer-form analysis\n\n"
        "本文件由 kunglao-init 创建。analyses/ 落长形态分析:\n"
        "failure-*.yaml 失败记录 (#496)、跨 fact 的综合分析。\n"
    ),
    "evidence": (
        "# evidence/ — raw evidence\n\n"
        "本文件由 kunglao-init 创建。evidence/ 落原始证据工件\n"
        "(pcap、capture、静态 dump、现场脚本)。索引由\n"
        "tools/pipelines/build_evidence_index.py 生成 (eids 按 path 顺序)。\n"
    ),
    "blockers": (
        "# blockers/ — active blockers\n\n"
        "本文件由 kunglao-init 创建。blocker-<id>.md 由 convergence/agent 写入;\n"
        "resume 简报与 kunglao-status 读它。README.md 是载体 stub,\n"
        "不计入 active blockers;INVALIDATED 标记解除阻塞。\n"
    ),
    "hypotheses": (
        "# hypotheses/ — hypothesis layer (#528)\n\n"
        "本文件由 kunglao-init 创建。hypotheses/ 落假设层 H-*.md 文件\n"
        "(frontmatter: id / claim_id / competitor_group / candidates /\n"
        "status — claim 动机与竞态猜想,判官未裁决前的持久层)。\n"
        "写入器: scripts/hypothesis_store.py (状态机 open → refuted |\n"
        "superseded;refuted 必须带 refuting_fact_id,superseded 必须带\n"
        "superseded_by;终态不可重开)。\n"
        "读取器: digest_build sec_g(冷启动第 9 文 runs/digest.md 只列\n"
        "open 假设)+ state_anchor hyps 段。\n"
        "结果不落这里 — 那是 notes/ 结果层(修正走 supersedes 链)。\n"
    ),
    "scratch": (
        "# scratch/ — free-zone (非契约工件)\n\n"
        "本文件由 kunglao-init 创建。scratch/ 是 free-zone:\n"
        "- 任何非契约工件(探索脚本、FINDINGS.md 草稿)可无仪式写入;\n"
        "- init 不 diff、不清理本目录;导出工具按独立 zone 分流;\n"
        "- 本目录内容不得成为 gate/convergence 的承重件 ——\n"
        "  承重的脚本必须升格到 analyses/ 或 evidence/。\n"
    ),
}
# The subagent rules (dispatched-act discipline): rendered to
# <ws>/.claude/rules/kunglao-subagent.md at scaffold. Deliberately free
# of version markers and issue references — formal content stays clean.
SUBAGENT_RULES = (
    "# Subagent rules — dispatched workers, verifiers, red-team acts\n"
    "\n"
    "You were dispatched with a contract. These rules hold for every dispatch.\n"
    "\n"
    "## Scope\n"
    "\n"
    "- Work the dispatched claim ONLY. New needs belong to the orchestrator —\n"
    "  report them, do not wander.\n"
    "- The dispatch names your kill time (ACT BUDGET). Deliverables land before\n"
    "  70% of the budget; end before the cap. A killed act banks its artifacts\n"
    "  but the claim stays open.\n"
    "\n"
    "## Before you build\n"
    "\n"
    "- Search the tool catalog first — the recall face in the handbook\n"
    "  (`tools/tool-search.py --find W1 W2 ...`). A registered tool, template,\n"
    "  or reference may already do the job; writing a new script is the last\n"
    "  resort, and a reusable script becomes one under `scripts/` with\n"
    "  parameters, never inline one-offs.\n"
    "\n"
    "## Write contracts\n"
    "\n"
    "- Facts land in `facts/F<NNN>.md` with the frontmatter the handbook\n"
    "  defines; every fact cites byte-anchored artifacts (path + sha256) and\n"
    "  carries a `reproduce:` command. A conclusion without evidence is a\n"
    "  note, not a fact.\n"
    "- State files (`claim-register.yaml`, `task_spec.yaml`, ...) change ONLY\n"
    "  through `python3 scripts/ws_yaml.py set|del` — single-writer contract;\n"
    "  direct writes are refused by the write guard.\n"
    "- Workers make; they never sign off. Verifier acts verify ONLY (never\n"
    "  read the maker's reasoning). Red-team acts attack: refute by\n"
    "  independent derivation from raw evidence.\n"
    "\n"
    "## Report shape\n"
    "\n"
    "- End with `STATUS: DONE` or `STATUS: BLOCKED`.\n"
    "- Findings summary at most 10 lines; artifacts listed by path.\n"
    "- A BLOCKED report names the exact blocker and what you tried.\n"
)

SCAFFOLD_FILES = {
    "analysis_state.txt": (
        "# analysis_state — kunglao-init scaffold (empty-structure stubs, DESIGN §7 0.4)\n"
        f"{AGENT_TEAMS_STATE_LINE}\n"
    ),
    "global_plan.txt": "# global_plan — kunglao-init v1 stub\n",
    "claim_deps.yaml": "depends_on: {}\n",
    # #538 C-4: task_spec_snapshot.yaml stub DELETED — the forever-3B "{}\n"
    # was same-name-different-meaning vs task_spec.yaml and misled handoff.
    # intake writes the real snapshot or the file does not exist; resume
    # (#466) handles both cases.
    "facts/_INDEX.md": (
        # #536: template version stamp rides the stub header — comment form
        # survives update_index row rewrites (comment preservation).
        template_version.stamp_line(template_version.read_skill_version()) + "\n# _INDEX\n"
    ),
}


from harness_common import utc_now_z as utc_now  # #863 Family F: single source (was a local def)


# single source in _boot (the stdio-insurance boot module);
# alias binds the SHARED function; the call site stays in main() unchanged.
from _boot import ensure_utf8_stderr as _ensure_utf8_stderr  # noqa: E402


def atomic_write(path: Path, text: str) -> None:
    """M0.2 store_atomic: write temp → rename (crash-safe)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="kunglao-init",
        description="workspace initialization + re-init protection (standalone CLI, not a kunglao.py subcommand)",
    )
    # #455: workspace is OPTIONAL — a zero-arg invocation emits a pending
    # workspace decision (defined interaction order) instead of a bare
    # argparse usage error; --resolve supplies it on re-entry.
    parser.add_argument("workspace", nargs="?", default=None,
                        help="target workspace path (holds bins/, claim-register.yaml, etc.); "
                             "omitted -> pending decision")
    parser.add_argument("--type", choices=VALID_TYPES, default=None,
                        help="project type: windows|linux|android|web|macos (web=labs)")
    parser.add_argument("--lane", choices=lane_spec.LANES, default=None,
                        help="issue 208 analysis lane: "
                             + "|".join(lane_spec.LANES)
                             + " (default: the declared task_spec.yaml lane; "
                               "a lane-less contract keeps the malware lane's "
                               "current behavior; a workspace with no contract "
                               "and no sample is asked)")
    parser.add_argument("--target", metavar="NAME", default=None,
                        help="explicit analysis target — a file name under bins/ "
                             "(containers get a target_object round)")
    parser.add_argument("--host-exec-protection", choices=("enabled", "disabled"),
                        default=None,
                        help="#919: declare whether host exec protection "
                             "(block_malware_exec) applies to this workspace; "
                             "asked via pending decisions when absent")
    parser.add_argument("--force", action="store_true",
                        help="rebuild: back up claim-register first, then re-initialize")
    parser.add_argument("--skip-toolchain", action="store_true",
                        help="skip the toolchain preflight gate (test/ops escape "
                             "hatch from the amendment; the production "
                             "path never skips)")
    parser.add_argument("--hooks-json", metavar="PATH", default=None,
                        help="target settings.json copy for hook deployment; default <workspace>/.claude/settings.json if present, never write HOME")
    parser.add_argument("--profile-root", metavar="PATH", default=None,
                        help="profile root directory (default Path.home(); injectable for tests;)")
    parser.add_argument("--no-mcp", action="store_true",
                        help="skip workspace .mcp.json scaffold")
    parser.add_argument("--install-git-hooks", action="store_true",
                        help="install the review-gate pre-commit hook: copy "
                             ".claude/git-hooks/pre-commit to .git/hooks/pre-commit with "
                             "this user's key path stamped in place of the placeholder")
    parser.add_argument("--no-hooks", action="store_true",
                        help="skip hook deployment entirely (the ONLY "
                             "legal hooks skip; default deploys "
                             "<ws>/.claude/settings.json + self-check)")
    parser.add_argument("--builtin-skills", metavar="A,B", default=None,
                        help="deploy kunglao's BUILT-IN auxiliary skills "
                             "(comma-separated names under skills/) to "
                             "<ws>/.claude/skills/ — pure opt-in, nothing "
                             "installed without the flag; NOT for "
                             "globally-installed skills (#25 D2)")
    parser.add_argument("--assume-yes", action="store_true",
                        help="consent to every ask-then-install prompt "
                             "(CI/headless; non-interactive stdin declines by default)")
    parser.add_argument("--resolve", metavar="PATH", default=None,
                        help="answers file ({decision_id: value} JSON) collected "
                             "by the agent after a pending-decision exit 8")
    try:
        return parser.parse_args(argv)
    except SystemExit as exc:
        # #414: argparse exits 2 on usage errors by default — that collides
        # with RC_FATAL_VERIFY=2, so a caller would read a trivial invocation
        # mistake as a post-init idempotency-verify failure. Normalize the
        # usage-exit to the documented generic RC_ERROR=1. A --help exit (0)
        # is untouched.
        if exc.code == RC_FATAL_VERIFY:
            raise SystemExit(RC_ERROR) from exc
        raise


def is_truthy(value: str | None) -> bool:
    """Truthy check: 1/true/yes/on, case-insensitive (#276 default-off semantics)."""
    return value is not None and value.strip().lower() in ("1", "true", "yes", "on")


def profile_candidates(profile_root: Path | None = None) -> list[Path]:
    """User PowerShell profile candidates (Documents/PowerShell and Documents/WindowsPowerShell)."""
    root = Path(profile_root) if profile_root is not None else Path.home()
    docs = root / "Documents"
    return [
        docs / "PowerShell" / "Microsoft.PowerShell_profile.ps1",
        docs / "WindowsPowerShell" / "Microsoft.PowerShell_profile.ps1",
    ]


def guard_agent_teams(profile_root: Path | None = None) -> tuple[int, list[str]]:
    """Phase 0 (#276): flag environment guard.

    - flag truthy in process env → HARD refuse (exit 3), no scaffold, with
      repair guidance: unset then restart the session; do not use the
      teammate channel
    - unset/0 → in-session os.environ[flag]="0" + existing PowerShell
      profile gets CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=0 via
      shell_defaults.apply
    Returns (exit_code, log_lines).
    """
    log: list[str] = []
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    val = runtime_switches.raw(FLAG_NAME)
    if is_truthy(val):
        log.append(
            f"kunglao-init: HARD REJECT — {FLAG_NAME} is truthy ({val!r}); "
            f"scaffold blocked. Fix: unset {FLAG_NAME} in the launching shell "
            f"and RESTART this session; do NOT dispatch through the teammate "
            f"channel (kunglao #88, 2026-08-12 incident)."
        )
        return 3, log
    os.environ[FLAG_NAME] = "0"
    log.append(f"kunglao-init: env {FLAG_NAME}=0 (default disabled)")
    found = False
    for profile in profile_candidates(profile_root):
        if not profile.exists():
            continue
        found = True
        result = shell_defaults.apply(profile, FLAG_NAME, "0", shell="powershell")
        log.append(f"kunglao-init: profile {profile}: {result['change']}")
    if not found:
        log.append("kunglao-init: no PowerShell profile found — profile write skipped")
    return 0, log


def ensure_agent_teams_state(ws: Path) -> bool:
    """Record agent_teams_flag=0 (default disabled) in analysis_state.txt; append if missing."""
    p = ws / "analysis_state.txt"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    if "agent_teams_flag=" in text:
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    if text and not text.endswith("\n"):
        text += "\n"
    atomic_write(p, text + f"{AGENT_TEAMS_STATE_LINE}\n")
    return True


def normalize_marker(text: str) -> str:
    """Normalize the state_hash field inside the [initialized] marker (self-consistency hash)."""
    return HASH_RE.sub("state_hash=", text)


def extract_hash(text: str) -> str | None:
    """Read the recorded state_hash out of the [initialized] marker."""
    m = HASH_RE.search(text)
    return m.group(1) if m else None


def compute_state_hash(ws: Path, register_text: str | None = None) -> str:
    """state_hash = sha256(claim-register normalized content + facts/_INDEX.md content + facts/ file manifest).

    The manifest = fact filenames under facts/ concatenated sorted by name
    (design contract wording).
    """
    h = hashlib.sha256()
    if register_text is not None:
        h.update(b"claim-register.yaml:" + normalize_marker(register_text).encode("utf-8"))
    else:
        reg = ws / "claim-register.yaml"
        if reg.exists():
            h.update(b"claim-register.yaml:" + normalize_marker(reg.read_text(encoding="utf-8")).encode("utf-8"))
    facts = ws / "facts"
    idx = facts / "_INDEX.md"
    if idx.exists():
        h.update(b"_INDEX.md:" + idx.read_bytes())
    if facts.is_dir():
        names = sorted(p.name for p in facts.iterdir() if p.is_file())
        h.update(b"facts-manifest:" + "\n".join(names).encode("utf-8"))
    return h.hexdigest()


def seed_claims(sample: str, project_type: str, sample_sha: str,
                lane: str | None = None) -> list[dict]:
    """Structural seed claims (scaffold facts only — no analysis).

    Malware / legacy (lane absent): C-001 sample artifact identity / C-002
    project type / C-003 sample sha256 — unchanged, byte-for-byte.

    Issue 208: a non-malware lane has NO artifact to identify — the seeds
    are its scaffold decisions instead (lane / project type / material),
    so no sample claim is fabricated for a workspace that mounts none.

    Init performs NO analysis — family/verdict/attribution/capability
    guesses are forbidden here (issue #412); the operator defines the
    analysis task (primary_questions) after init, and claim seeding from
    task_spec happens in the loop (DESIGN §7 0.9).

    Issue 212 (field diagnosis): the seeds are CLOSED at the success-point write,
    status PROVEN with init's own evidence attached — init verified each
    identity fact by construction (it computed the values it wrote), so
    leaving them OPEN made the statusline state machine lie "analyzing"
    forever on an idle workspace. One atomic write at the init success
    point: no post-write mutation, no state_hash drift, and the failed-init
    cleanup path is unchanged (the register is removed as a this-run
    artifact like before).
    """
    evidence = "init-verified by construction (scaffold gate)"
    if lane is not None and lane != lane_spec.DEFAULT_LEGACY:
        return [
            {"id": "C-001", "status": "PROVEN", "claim_class": "scaffold",
             "boundary_type": "positive_observation",
             "evidence_tier_attempted": 0, "promotion_attempts": 0,
             "depends_on": [], "evidence": evidence,
             "title": f"Analysis lane — {lane} (scaffold decision)"},
            {"id": "C-002", "status": "PROVEN", "claim_class": "scaffold",
             "boundary_type": "positive_observation",
             "evidence_tier_attempted": 0, "promotion_attempts": 0,
             "depends_on": [], "evidence": evidence,
             "title": f"Project type — {project_type} (scaffold decision)"},
            {"id": "C-003", "status": "PROVEN", "claim_class": "scaffold",
             "boundary_type": "positive_observation",
             "evidence_tier_attempted": 0, "promotion_attempts": 0,
             "depends_on": [], "evidence": evidence,
             "title": f"Analysis material — {lane_spec.material(lane)} "
                      f"(scaffold decision)"},
        ]
    return [
        {"id": "C-001", "status": "PROVEN", "claim_class": "scaffold", "boundary_type": "positive_observation",
         "evidence_tier_attempted": 0, "promotion_attempts": 0, "depends_on": [],
         "evidence": evidence,
         "title": f"Sample artifact identity — {sample} (filename; sha256 in C-003)"},
        {"id": "C-002", "status": "PROVEN", "claim_class": "scaffold", "boundary_type": "positive_observation",
         "evidence_tier_attempted": 0, "promotion_attempts": 0, "depends_on": [],
         "evidence": evidence,
         "title": f"Project type — {project_type} (scaffold decision)"},
        {"id": "C-003", "status": "PROVEN", "claim_class": "scaffold", "boundary_type": "positive_observation",
         "evidence_tier_attempted": 0, "promotion_attempts": 0, "depends_on": [],
         "evidence": evidence,
         "title": f"Sample sha256 — {sample_sha}"},
    ]


def claim_register_text(sample: str, sample_sha: str, state_hash: str,
                        project_type: str, lane: str | None = None) -> str:
    """Full claim-register.yaml text: [initialized] marker header + structural seed claims body."""
    claims = seed_claims(sample, project_type, sample_sha, lane)
    if lane is not None and lane != lane_spec.DEFAULT_LEGACY:
        identity = f"lane={lane}"
    else:
        identity = f"sample={sample}"
    lines = [
        f"# [initialized] kunglao-init state_hash={state_hash} seeds={len(claims)} {identity}",
        (f"# sha256={sample_sha} ts={utc_now()}" if lane is None
         or lane == lane_spec.DEFAULT_LEGACY
         else f"# lane={lane} ts={utc_now()}"),
        # #536: template version stamp — init writes, hooks_selfcheck/
        # env_check verify (same shape as state_hash). Comment form keeps
        # the register YAML-parseable.
        template_version.stamp_line(template_version.read_skill_version()),
        ("# kunglao-init structural seed claims — scaffold facts only "
         "(lane / project type / material; #412: no analysis conclusions)"
         if lane is not None and lane != lane_spec.DEFAULT_LEGACY else
         "# kunglao-init structural seed claims — scaffold facts only "
         "(artifact identity / project type / sample hash; #412: no analysis conclusions)"),
        "claims:",
    ]
    for c in claims:
        lines.append(f"- id: {c['id']}")
        lines.append(f"  status: {c['status']}")
        # local-fix: claim_class was silently dropped by this hand-rolled
        # serializer — seed_claims stamps "scaffold" (the orphan-check
        # exemption, matrix4b) but the written register never carried it,
        # so convergence_check held CONVERGED hostage on the scaffold
        # seeds in every fresh workspace. Tolerate absence for legacy shapes.
        if c.get("claim_class"):
            lines.append(f"  claim_class: {c['claim_class']}")
        lines.append(f"  boundary_type: {c['boundary_type']}")
        lines.append(f"  evidence_tier_attempted: {c['evidence_tier_attempted']}")
        lines.append(f"  promotion_attempts: {c['promotion_attempts']}")
        lines.append(f"  depends_on: {c['depends_on']}")
        lines.append(f"  evidence: \"{c['evidence']}\"")
        lines.append(f"  title: \"{c['title']}\"")
    return "\n".join(lines) + "\n"


# #411: workspace-path shape classification. A workspace root is a directory
# that IS or CAN BE a kunglao workspace — the sample container is bins/
# (plural), never bin/. A directory whose only sample-looking subdir is bin/
# (singular) is the sample directory itself, not a workspace root.

def workspace_shape(ws: Path) -> str:
    """Classify a target path's workspace shape (#411).

    Returns one of:
      "workspace"  — existing workspace root (bins/ or claim-register.yaml present)
      "creatable"  — not a workspace yet, but a directory that can hold bins/
                     (also a non-existent path with no file suffix — fresh root)
      "sample_dir" — the target is a sample container (named bin/bins) or has
                     a bin/ subdir and no bins/: init must refuse — .claude/
                     would land inside the sample dir
      "file"       — target is a regular file, or a non-existent path named
                     like a sample file (has a suffix): not a workspace
    """
    if ws.is_file():
        return "file"
    if ws.is_dir():
        if (ws / "bins").is_dir() or (ws / "claim-register.yaml").is_file():
            return "workspace"
        # #411: a directory named bin/ or bins/ IS the sample container —
        # running init on it would scatter .claude/ and scaffold files INTO
        # the samples. Refuse (the workspace root is its parent).
        if ws.name.lower() in ("bin", "bins"):
            return "sample_dir"
        if (ws / "bin").is_dir():
            return "sample_dir"
        return "creatable"
    # Non-existent: a fresh path is fine when it can hold bins/. A path named
    # like a sample file (has a suffix) is a misplaced sample, not a workspace.
    if ws.suffix:
        return "file"
    return "creatable"


def _assert_workspace_boundary(ws: Path) -> None:
    """#411 (E-init.5): assert the workspace root is a directory — every
    scaffold write (analysis_state.txt, claim-register.yaml, .claude/, .mcp.json,
    runs/, ...) is an entry under ws. A file at the root would silently scatter
    scaffold files INTO its parent, so fail fast instead."""
    if ws.is_file():
        raise AssertionError(
            f"internal error: workspace root resolved to a file {ws} — "
            "refusing to scaffold outside a workspace directory"
        )


def refuse_version_mismatch(ws: Path, *, force: bool) -> int | None:
    """0.1.6 sweep version-consistency gate (init intake face).

    An existing initialized workspace whose format stamp != the executing
    skill version — OLDER AND NEWER — refuses init re-entry (resume /
    anchor repair / type repair): the transactional kunglao_upgrade is
    the ONLY path forward for a mismatched workspace. A marker-carrying
    register with NO stamp refuses the same way (same refusal family).
    `--force` bypasses (explicit rebuild is the operator's own act).
    Returns RC_VERSION_MISMATCH on refusal, None when init may proceed.
    Nothing is written on the refusal path."""
    reg = ws / "claim-register.yaml"
    if force:
        return None  # explicit rebuild is the operator's own act
    if not reg.is_file():
        return None  # fresh/creatable — scaffold owns stamping
    text = reg.read_text(encoding="utf-8", errors="replace")
    if MARKER not in text:
        return None  # not initialized — fresh scaffold owns stamping
    mismatch = template_version.version_mismatch(ws)
    if mismatch is None:
        return None
    print(
        f"kunglao-init: REFUSE — {mismatch}. An initialized workspace must "
        "match the executing skill version; no best-effort analysis of "
        "old-format workspaces. Run: python scripts/kunglao_upgrade.py "
        f"{ws} — the transactional upgrade is the only path forward, then "
        "re-run init if a repair re-entry is still needed.",
        file=sys.stderr,
    )
    print("kunglao-init: NOT re-entered (no scaffold, no state write)",
          file=sys.stderr)
    return RC_VERSION_MISMATCH


def refuse_path_shape(ws: Path, shape: str) -> int:
    """#411: print path-shape refusal guidance; exit RC_PATH_SHAPE. Nothing is written."""
    if shape == "sample_dir":
        print(
            f"kunglao-init: REFUSE — {ws} is a SAMPLE DIRECTORY, not a workspace root. "
            "A kunglao workspace holds samples under bins/ (plural); the target "
            "has bin/ (singular) and no bins/. Run init on the workspace root and "
            f"place the sample under {ws.parent / 'bins'} — never inside the sample dir.",
            file=sys.stderr,
        )
    elif shape == "file":
        print(
            f"kunglao-init: REFUSE — {ws} is a FILE, not a workspace root. "
            "Run init on the workspace directory that will hold bins/ "
            "(place the sample into <ws>/bins/).",
            file=sys.stderr,
        )
    else:  # defensive: unknown shape must still refuse, never scaffold
        print(
            f"kunglao-init: REFUSE — {ws} is not a workspace root (shape={shape}). "
            "Run init on the workspace directory that holds (or will hold) bins/.",
            file=sys.stderr,
        )
    print(
        "kunglao-init: NOT initialized (no scaffold written, no .claude/ created)",
        file=sys.stderr,
    )
    return RC_PATH_SHAPE


def detect_sample(ws: Path, target: str) -> tuple[str, str]:
    """The ALIGNED analysis target under bins/ as the sample: (filename, sha256).

    #455: the target is explicit (flag / --resolve / unique file) — never
    the first file by sort order. Unknown target -> ("unknown", "")."""
    p = ws / "bins" / target if target else None
    if p is None or not p.is_file():
        return "unknown", ""
    try:
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        sha = ""
    return p.name, sha


# issue 215: the memory gate is a PROBE run at init for the ALIGNED android
# target (lane gating stays issue 208's work). The tool stays the sole
# writer of evidence/apk_mem_gate.json — the provider router's authoritative
# copy — while the verdict is mirrored into the env facts so the analysis
# loop reads the budget state instead of re-deriving it.
MEM_GATE_TOOL_REL = Path("tools") / "static" / "apk_mem_gate.py"
MEM_GATE_TIMEOUT_S = 120


def _run_mem_gate_cli(ws: Path, target_path: Path,
                      timeout: int = MEM_GATE_TIMEOUT_S) -> dict:
    """Run tools/static/apk_mem_gate.py <ws> <target>; return its ONE-LINE
    JSON verdict. Fail-open: every failure path returns an explicit
    {"verdict": "unavailable", "reason": ...} — an android init must not
    die because the estimator could not run (and a silent skip is the
    pathology this probe exists to kill)."""
    tool = _SCRIPT_DIR.parent / MEM_GATE_TOOL_REL
    if not tool.is_file():
        return {"verdict": "unavailable",
                "reason": f"{MEM_GATE_TOOL_REL.as_posix()} not found"}
    try:
        proc = subprocess.run(
            [sys.executable, str(tool), str(ws), str(target_path)],
            capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"verdict": "unavailable", "reason": str(exc)[:200]}
    if proc.returncode != 0:
        return {"verdict": "unavailable",
                "reason": f"exit {proc.returncode}: "
                          f"{(proc.stderr or '').strip()[:160]}"}
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("verdict"):
            return data
    return {"verdict": "unavailable",
            "reason": "no JSON verdict line on stdout"}


def record_mem_gate_verdict(ws: Path, project_type: str | None,
                            target: str | None) -> dict | None:
    """Probe the memory gate for the aligned android target and record the
    verdict as an env fact (issue 215).

    Returns the recorded dict, or None when the project type keeps the
    android lane out. An unaligned target is recorded as an explicit
    `unavailable` — never a silent skip, never a fabricated verdict. The
    env-fact write is best-effort: a defect in env-facts.yaml warns and
    leaves init running (the router's evidence copy is unaffected)."""
    if project_type != "android":
        return None
    target_path = (ws / "bins" / target) if target else None
    if target_path is None or not target_path.is_file():
        rec = {"verdict": "unavailable",
               "reason": ("no aligned target under bins/ — align the target, "
                          "then re-probe")}
    else:
        rec = _run_mem_gate_cli(ws, target_path)
        if rec.get("verdict") not in env_manifest.MEM_GATE_VERDICTS:
            rec = {"verdict": "unavailable",
                   "reason": f"unrecognized verdict {rec.get('verdict')!r}"}
    try:
        env_manifest.record_mem_gate(
            ws, rec["verdict"],
            est_heap_gb=rec.get("est_heap_gb"),
            budget_gb=rec.get("budget_gb"),
            reason=str(rec.get("reason") or ""))
    except (OSError, ValueError) as exc:
        print(f"kunglao-init: WARNING mem-gate env fact not recorded: {exc}",
              file=sys.stderr)
    return rec


# ---------- #455: target alignment (intake step 0) ----------

# CFBF composite-document signature (MSI / legacy OLE containers).
MAGIC_CFBF = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
CONTAINER_KINDS = ("msi", "zip", "apk")

# Kind -> type suggestion for the pending context ONLY (never adopted —
# the whole point of #455). Containers deliberately have NO hint.
KIND_TYPE_HINT: dict[str, str] = {"pe": "windows", "elf": "linux"}

# Container contents listing bound (options stay askable; the full list
# rides in context.contents_full).
CONTAINER_OPTIONS_MAX = 12


def file_kind(path: Path) -> str:
    """Magic-byte classification: pe | elf | apk | zip | msi | unknown."""
    try:
        head = path.read_bytes()[:512]
    except OSError:
        return "unknown"
    if head[:8] == MAGIC_CFBF:
        return "msi"
    if head[:4] == b"PK\x03\x04":
        return "apk" if b"classes.dex" in head else "zip"
    if head[:4] == b"\x7fELF":
        return "elf"
    if head[:2] == b"MZ":
        return "pe"
    return "unknown"


def is_container(kind: str) -> bool:
    """MSI/APK/zip are containers — the analysis target is an embedded
    object; the container's own type is never guessed."""
    return kind in CONTAINER_KINDS


def survey_bins(ws: Path) -> list[dict]:
    """Every file under bins/ (name, size, kind), sorted for DISPLAY only —
    no selection decision ever follows from the order (#455). Reads bins/
    ONLY, never bin/ (#411 boundary)."""
    bins = ws / "bins"
    if not bins.is_dir():
        return []
    out: list[dict] = []
    for p in sorted(bins.iterdir()):
        if not p.is_file():
            continue
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        out.append({"name": p.name, "size": size, "kind": file_kind(p)})
    return out


def zip_contents(path: Path) -> list[str]:
    """zip/APK contents listing (entry names)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return zf.namelist()
    except (zipfile.BadZipFile, OSError):
        return []


def _cfb_sector_base(sector: int, sector_size: int) -> int:
    """MS-CFB: sector N lives at (N+1)*sector_size — the 512-byte header
    heads the file and for v4 (4096-byte sectors; every real-world MSI)
    bytes [512, sector_size) are padding. A naive 512+N*sector_size only
    coincides with the spec for 512-byte sectors and silently misaligns
    every v4 inventory (review HIGH-1)."""
    return (sector + 1) * sector_size


def _cfb_fat_ids(data: bytes, sector_size: int) -> list[int] | None:
    """FAT sector ids: header DIFAT[0..108] plus the extended DIFAT chain
    (first at 0x44, count at 0x48) — required once a file has more than
    109 FAT sectors (a 607MB MSI measured during the fix carries 145).
    None on out-of-bounds structure."""
    special = 0xFFFFFFFC  # FATSECT/DIFSECT/ENDOFCHAIN/FREESECT and above
    ids: list[int] = []
    for i in range(109):
        s = struct.unpack_from("<I", data, 0x4C + 4 * i)[0]
        if s < special:
            ids.append(s)
    per_sector = sector_size // 4
    next_dif = struct.unpack_from("<I", data, 0x44)[0]
    seen: set[int] = set()
    while next_dif < special and next_dif not in seen:
        seen.add(next_dif)
        base = _cfb_sector_base(next_dif, sector_size)
        if base + sector_size > len(data):
            return None
        for i in range(per_sector - 1):  # last slot = next DIFAT pointer
            s = struct.unpack_from("<I", data, base + 4 * i)[0]
            if s < special:
                ids.append(s)
        next_dif = struct.unpack_from(
            "<I", data, base + 4 * (per_sector - 1))[0]
    return ids


def _cfb_fat(data: bytes, sector_size: int) -> dict[int, int] | None:
    """FAT from the DIFAT (header + extended chain), spec sector offsets.
    None when the structure is unparseable/out of bounds."""
    fat_sector_ids = _cfb_fat_ids(data, sector_size)
    if fat_sector_ids is None:
        return None
    fat: dict[int, int] = {}
    entries_per_sector = sector_size // 4
    for fat_sector in fat_sector_ids:
        base = _cfb_sector_base(fat_sector, sector_size)
        if base + sector_size > len(data):
            return None
        for j in range(entries_per_sector):
            fat[fat_sector * entries_per_sector + j] = \
                struct.unpack_from("<I", data, base + 4 * j)[0]
    return fat


def cfb_stream_names(data: bytes) -> list[str]:
    """Names-level CFBF (MSI) directory listing per MS-CFB: sector N at
    (N+1)*sector_size, FAT via the DIFAT (header + extended chain),
    directory sectors walked along the FAT chain. Only STREAM entries
    (type 2) are listed — storages (1) and the root entry (5) are
    container structure, not embedded objects (review HIGH-1/LOW-4).
    Payloads/tables are NOT parsed — the #455 contract is an inventory.

    Unparseable structure -> [] (the caller surfaces the failure as an
    empty inventory in the pending context, never a crash)."""
    if len(data) < 512 or data[:8] != MAGIC_CFBF:
        return []
    ssz = struct.unpack_from("<H", data, 0x1E)[0]
    if not 6 <= ssz <= 20:
        return []
    sector_size = 1 << ssz
    first_dir = struct.unpack_from("<I", data, 0x30)[0]
    fat = _cfb_fat(data, sector_size)
    if fat is None:
        return []

    names: list[str] = []
    seen: set[int] = set()
    sector = first_dir
    while 0 <= sector < 0xFFFFFFFC and sector not in seen:
        seen.add(sector)
        base = _cfb_sector_base(sector, sector_size)
        if base + sector_size > len(data):
            break
        for i in range(sector_size // 128):
            entry = base + i * 128
            if data[entry + 66] != 2:  # streams only, structure excluded
                continue
            name_len = struct.unpack_from("<H", data, entry + 64)[0]
            raw = data[entry:entry + max(0, name_len - 2)]
            try:
                name = raw.decode("utf-16-le")
            except UnicodeDecodeError:
                continue
            if name and name not in names:
                names.append(name)
        sector = fat.get(sector, 0xFFFFFFFE)
    return names


def container_contents(path: Path, kind: str) -> list[str]:
    """Contents inventory for a container target (names level)."""
    if kind in ("zip", "apk"):
        return zip_contents(path)
    if kind == "msi":
        try:
            return cfb_stream_names(path.read_bytes())
        except OSError:
            return []
    return []


def emit_pending(ws: Path | None,
                 decisions: list["decision_pending.PendingDecision"],
                 ) -> int:
    """Print the pending-decision list (stdout = machine channel, stderr =
    human guidance) and return RC_PENDING_DECISIONS. Zero scaffold is the
    caller's invariant: this runs before any write."""
    doc = decision_pending.build_pending_doc(
        flow="kunglao-init",
        workspace=str(ws) if ws is not None else None,
        guidance=INTAKE_GUIDANCE,
        decisions=decisions,
        resume={"argv": ["kunglao-init.py",
                         str(ws) if ws is not None else "<workspace>",
                         "--resolve", "<answers.json>"]},
    )
    print(decision_pending.pending_doc_json(doc))
    print(
        "kunglao-init: PENDING user decisions — collect via the agent's "
        "native question channel (AskUserQuestion), then re-run with "
        "--resolve <answers.json> (zero scaffold written)",
        file=sys.stderr,
    )
    return RC_PENDING_DECISIONS


ANCHOR_QUESTIONS: dict[str, str] = {
    "goal_verbatim": ("Your goal for this workspace, restated "
                      "verbatim — what do you want?"),
    "success_criterion": ("What counts as done — the checkable "
                          "end-state the result is judged against?"),
    "verification_method": ("How is the result verified?"),
}


def anchor_pending_decisions(
        gaps: list[str]) -> list["decision_pending.PendingDecision"]:
    """The oracle-anchor interview as pending decisions — mirror of the
    upgrade runner's interview (kunglao_upgrade.build_anchor_pending_doc):
    same decision ids, same kinds, same options, same re-entry contract."""
    out: list[decision_pending.PendingDecision] = []
    for name in gaps:
        if name == "verification_method":
            out.append(decision_pending.PendingDecision(
                decision_id=name, question=ANCHOR_QUESTIONS[name],
                kind=decision_pending.KIND_CHOICE,
                options=tuple(oracle_anchors.METHOD_OPTIONS), default=None))
        else:
            out.append(decision_pending.PendingDecision(
                decision_id=name, question=ANCHOR_QUESTIONS[name],
                kind=decision_pending.KIND_VALUE, options=(), default=None))
    return out


def lane_decision() -> "decision_pending.PendingDecision":
    """The lane question (issue 208) as a pending decision — no default.

    The lane is the analysis-material contract: it decides whether a
    binary sample under bins/ is REQUIRED (malware) or not. Nothing in the
    workspace state can imply it (a lane-less task_spec keeps the legacy
    malware behavior; a workspace with no contract at all has no signal),
    so the runtime asks instead of guessing."""
    return decision_pending.PendingDecision(
        decision_id="lane",
        question="Analysis lane — what is the material this task analyzes?",
        kind=decision_pending.KIND_CHOICE,
        options=tuple(lane_spec.LANES),
        default=None,  # never guessed from context
        context={
            "materials": {lane: lane_spec.material(lane)
                          for lane in lane_spec.LANES},
            "note": ("lane=malware keeps the binary-sample contract "
                     "(bins/<sha> required, RC_NO_SAMPLE retained); every "
                     "other lane binds the toolchain gate to its material "
                     "instead of the MCP/RE analysis tools"),
        },
    )


def _lane_intake(ws: Path, explicit_lane: str | None,
                 answers: dict[str, str], files: "list[dict]",
                 ) -> tuple[str | None, int | None]:
    """The lane intake (issue 208): resolve | ask, before the no-sample gate.

    Precedence (shared pending-decision contract): --lane > --resolve answer >
    task_spec.yaml lane:. An explicit/answered lane is persisted into the
    contract so later runs never re-ask. An undeclared lane falls back to
    the LEGACY default (malware) when the workspace already carries a task
    contract or a mounted sample — the pre-lane behavior, byte-identical.
    A workspace that declares NOTHING (no lane, no contract, no sample) is
    ASKED: exit RC_PENDING_DECISIONS with the lane decision, zero scaffold.
    Returns (lane, exit_code | None)."""
    lane, source, error = lane_spec.resolve(ws, explicit_lane, answers)
    if error is not None:
        print(f"kunglao-init: ERROR lane refused: {error}", file=sys.stderr)
        return None, RC_ERROR
    if lane is not None:
        if source in ("explicit", "answer"):
            try:
                lane_spec.persist(ws, lane)
            except ValueError as exc:
                print(f"kunglao-init: ERROR lane not recorded: {exc}",
                      file=sys.stderr)
                return None, RC_ERROR
            print(f"kunglao-init: lane={lane} recorded (task_spec.yaml)")
        return lane, None
    if (ws / lane_spec.TASK_SPEC_FILENAME).exists() or files:
        # Legacy contract: a task_spec without the field, or a mounted
        # sample (the malware lane's structural signature). Current
        # behavior, never re-interviewed.
        return lane_spec.DEFAULT_LEGACY, None
    return None, emit_pending(ws, [lane_decision()])


def _anchor_intake(ws: Path, answers: dict[str, str]) -> int | None:
    """Structural oracle-anchor intake: the script itself asks.

    Inspects the required answers in task_spec.yaml and returns None when
    they are complete (the caller proceeds) or the exit code that ends the
    run: RC_PENDING_DECISIONS after emitting the pending document for the
    missing answers, RC_ERROR on a fail-closed answer refusal. Answers
    carried by the --resolve payload are applied FIRST (only missing
    fields are filled, existing answers never clobbered) so a re-entry
    completes in one more run and the completion-oracle pre-fill sees the
    verbatim goal. No scaffold: callers run this before the toolchain
    probe and every scaffold write — the only write the intake itself
    makes is the sanctioned answer-merge into task_spec.yaml.

    An unreadable contract is NOT interviewed (a re-entry could never
    satisfy the pend — the repair refuses corrupt contracts and directs
    to full re-init); the caller's render path fails the run loudly.
    Unreadable means any inspect failure — the byte-level decode errors
    belong to the toolchain gate's WARNING + conservative-HARD contract,
    never a traceback out of the intake.
    """
    try:
        ok, gaps, state = oracle_anchors.inspect(ws)
    except ValueError:
        return None
    if ok:
        return None
    if state == oracle_anchors.STATE_CORRUPT:
        return None
    supplied = {k: answers[k] for k in oracle_anchors.FIELDS
                if answers.get(k) is not None and str(answers[k]).strip()}
    if supplied:
        try:
            oracle_anchors.validate_values(supplied)
        except ValueError as exc:
            print(f"kunglao-init: ERROR anchor answers refused: {exc}",
                  file=sys.stderr)
            return RC_ERROR
        oracle_anchors.apply(ws, supplied)
        ok, gaps, _state = oracle_anchors.inspect(ws)
        if ok:
            print("kunglao-init: oracle anchors recorded "
                  "(goal_verbatim, success_criterion, verification_method)")
            return None
    return emit_pending(ws, anchor_pending_decisions(gaps))


def _aligned_target(files: list[dict], explicit_target: str | None,
                    answers: dict[str, str],
                    ) -> tuple[str | None, str | None, int | None]:
    """Target name decision: explicit --target > --resolve answer > unique
    file in bins/. A multi-file bins/ returns (None, None, None) — the
    caller pends; sort order is NEVER a tiebreaker (#455). Malformed
    resolved target -> RC_ERROR."""
    names = [f["name"] for f in files]
    target = explicit_target or answers.get("target") or None
    if target is not None:
        if target not in names:
            print(
                f"kunglao-init: ERROR resolved target {target!r} is not a "
                f"file under bins/ (available: {', '.join(names) or 'none'})",
                file=sys.stderr)
            return None, None, RC_ERROR
        return target, next(f["kind"] for f in files if f["name"] == target), None
    if len(files) == 1:
        # Uniqueness is determinism, not sort-order arbitrariness.
        return files[0]["name"], files[0]["kind"], None
    return None, None, None


def _container_object(ws: Path, target: str, kind: str,
                      answers: dict[str, str],
                      ) -> tuple[str | None,
                                 "decision_pending.PendingDecision | None",
                                 int | None]:
    """target_object decision for a container target: a --resolve answer
    (validated against the real contents inventory; `__container__` analyzes
    the container itself) or a pending decision listing the contents."""
    contents = container_contents(ws / "bins" / target, kind)
    target_object = answers.get("target_object") or None
    if target_object is not None:
        if target_object not in contents and target_object != "__container__":
            print(
                f"kunglao-init: ERROR resolved target_object "
                f"{target_object!r} is not in the {kind} inventory",
                file=sys.stderr)
            return None, None, RC_ERROR
        return target_object, None, None
    decision = decision_pending.PendingDecision(
        decision_id="target_object",
        question=f"The target {target!r} is a {kind} container — "
                 "which embedded object is the analysis target?",
        kind=decision_pending.KIND_CHOICE,
        options=tuple(contents[:CONTAINER_OPTIONS_MAX] + ["__container__"]),
        default=None,
        context={"kind": kind, "contents_full": contents},
    )
    return None, decision, None


def _aligned_type(ws: Path, kind: str | None, explicit_type: str | None,
                  answers: dict[str, str],
                  ) -> tuple[str | None,
                             "decision_pending.PendingDecision | None",
                             int | None]:
    """Project-type decision: explicit --type > --resolve answer > persisted
    state > pending. A sniff hint (KIND_TYPE_HINT) is pending CONTEXT only —
    never adopted, never a default (#455). Malformed -> RC_ERROR."""
    project_type = explicit_type or answers.get("type") or None
    if project_type is not None and project_type not in VALID_TYPES:
        print(f"kunglao-init: ERROR resolved type {project_type!r} is not "
              f"one of {', '.join(VALID_TYPES)}", file=sys.stderr)
        return None, None, RC_ERROR
    if project_type is None:
        project_type = read_project_type(ws)
        if project_type not in VALID_TYPES:
            project_type = None
    if project_type is not None:
        return project_type, None, None
    suggested = KIND_TYPE_HINT.get(kind) if kind else None
    decision = decision_pending.PendingDecision(
        decision_id="type",
        question="Project type (environment contract selector)?",
        kind=decision_pending.KIND_CHOICE,
        options=tuple(VALID_TYPES),
        default=None,  # a sniff hint is never a default (#455)
        context={"suggested_type": suggested},
    )
    return None, decision, None


HOST_EXEC_PROTECTION_HOST_TYPES = frozenset({"windows", "linux", "macos"})


def _aligned_host_exec_protection(
        answers: dict[str, str], project_type: str | None,
        lane: str | None = None,
        ) -> tuple[str | None, "decision_pending.PendingDecision | None", int | None]:
    """#919 C: host exec protection (block_malware_exec) applies-or-not is a
    USER decision, never a written-in default — the sample-exec guard is
    host-safety posture, and only the operator knows their host setup.

    Scope: the ask fires only for host-executable sample types
    (windows/linux/macos). web/android targets never execute on the host,
    so the question is noise there — recorded as not-applicable.
    Issue 208: a non-malware lane has no sample to execute on the host at
    all — the guard is recorded not-applicable there too (an explicit
    answer still wins).
    CLI flag > --resolve answer (validated against {enabled, disabled,
    not-applicable}) > pending ask."""
    val = answers.get("host_exec_protection") or None
    if val is not None:
        if val not in ("enabled", "disabled", "not-applicable"):
            print(f"kunglao-init: ERROR resolved host_exec_protection "
                  f"{val!r} is not one of enabled, disabled, not-applicable",
                  file=sys.stderr)
            return None, None, RC_ERROR
        return val, None, None
    if lane is not None and lane != lane_spec.DEFAULT_LEGACY:
        return "not-applicable", None, None  # issue 208: no host-executable sample
    if project_type is not None and project_type not in HOST_EXEC_PROTECTION_HOST_TYPES:
        return "not-applicable", None, None
    decision = decision_pending.PendingDecision(
        decision_id="host_exec_protection",
        question="Enable host exec protection (block_malware_exec guard: "
                 "samples never execute on the host — VM-only)?",
        kind=decision_pending.KIND_CHOICE,
        options=("enabled", "disabled"),
        default=None,  # a safety posture is never silently defaulted (#919)
        context={"mechanism": "block_malware_exec",
                 "note": "mechanism ships with your host; this records "
                         "whether THIS workspace declares it enforced"},
    )
    return None, decision, None


def align_target(ws: Path, files: list[dict],
                 explicit_target: str | None, explicit_type: str | None,
                 answers: dict[str, str] | None,
                 lane: str | None = None,
                 ) -> tuple[str | None, str | None, str | None, int | None]:
    """#455 intake step 0 decision matrix.

    Returns (target_name, target_object, project_type, pending_exit) —
    pending_exit is RC_PENDING_DECISIONS when a user decision is missing
    (the three values are then None / partial), None when aligned. Raises
    nothing; malformed resolved values are reported to stderr by the
    caller via the returned exit (fail-closed RC_ERROR handled in run()).

    Order: target (multi-file asks; unique file is deterministic) ->
    target_object (containers list contents, type never guessed) -> type
    (sniff hint is context only).

    Issue 208: a non-malware lane has no bins/ sample to align — the
    target/target_object round is skipped when bins/ is empty (it would
    otherwise pend an empty option list), and the host-exec posture is
    not-applicable."""
    answers = answers or {}
    target, kind, err = _aligned_target(files, explicit_target, answers)
    if err is not None:
        return None, None, None, err

    pending: list[decision_pending.PendingDecision] = []
    target_object: str | None = None
    if target is not None and kind is not None and is_container(kind):
        target_object, decision, err = _container_object(
            ws, target, kind, answers)
        if err is not None:
            return None, None, None, err
        if decision is not None:
            pending.append(decision)
    elif target is None and files:
        # a non-malware lane with an empty bins/ has no target to align
        pending.append(decision_pending.PendingDecision(
            decision_id="target",
            question="bins/ holds multiple files — which one is the "
                     "analysis target?",
            kind=decision_pending.KIND_CHOICE,
            options=tuple(f["name"] for f in files),
            default=None,  # sort order is NOT a suggestion
            context={"bins": files},
        ))

    project_type, decision, err = _aligned_type(ws, kind, explicit_type,
                                                answers)
    if err is not None:
        return None, None, None, err
    if decision is not None:
        pending.append(decision)

    host_exec_protection, decision, err = _aligned_host_exec_protection(
        answers, project_type, lane)
    if err is not None:
        return None, None, None, err
    if decision is not None:
        pending.append(decision)

    if pending:
        return target, target_object, project_type, emit_pending(ws, pending)
    return target, target_object, host_exec_protection, None


def write_project_type(ws: Path, project_type: str) -> bool:
    """Write project_type=<type> to analysis_state.txt. Returns True if written."""
    p = ws / "analysis_state.txt"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    if "project_type=" in text:
        # Already has project_type — update it
        lines = text.splitlines()
        new_lines = []
        for line in lines:
            if line.strip().startswith("project_type="):
                new_lines.append(f"project_type={project_type}")
            else:
                new_lines.append(line)
        atomic_write(p, "\n".join(new_lines))
        return True
    # Append
    if text and not text.endswith("\n"):
        text += "\n"
    atomic_write(p, text + f"project_type={project_type}\n")
    return True


CLAUDEMD_TMPL = Path(__file__).resolve().parent.parent / "templates" / "CLAUDE.md.base.tmpl"

# #920: the Roles quick-reference table is derived from the agent
# definitions themselves (frontmatter name/description) — this directory is
# the single source; the table never hand-copies a description.
AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"

# #728: quickref single-source for web workspace CLAUDE.md injection.
# If missing, write_claudemd fails closed (never silently partial).
WEB_RE_QUICKREF = (Path(__file__).resolve().parent.parent / "references" / "re-library" / "web" / "labs" / "web-re-quickref.md")
SKILL_DIR = Path(__file__).resolve().parent.parent

# #356 W2: per-OS constraint blocks injected into the base template's
# <TYPE_SECTION> slot at render time. Single handwritten source (base.tmpl) +
# these deltas replace the 4 pre-#356 template files (copy-drift defect).
OS_SECTIONS: dict[str, str] = {
    "windows": """## Hard constraints (windows)

- **x64dbg**: only `connect_remote(host=..., ...)` — never `start_session` / `connect_to_session` / `connect_to_instance` / `terminate_session`.
- **VM required**: `KUNGLAO_VM_HOST` must be set and VM must be reachable for T2+ analysis.
""",
    "linux": """## Hard constraints (linux)

- **gdbserver**: primary remote debugger for Linux ELF targets on VM.
- **VM required**: `KUNGLAO_VM_HOST` must be set and VM must be reachable for T2+ analysis.
- **eBPF tracing**: requires kernel >= 6.0 (`uname -r`). Not available on older kernels — this is a WARN gate, not a hard blocker. Other analysis paths proceed normally.
""",
    "android": """## Hard constraints (android)

- **ADB required (root dependency)**: `adb devices` must show at least one device. ADB missing means frida-server/android_server discovery impossible; all downstream dynamic checks cascade from ADB.
- **Device root required**: `adb shell su -c id` must return uid=0. Non-rooted devices cannot run frida-server or perform dynamic analysis. This is a HARD gate.
- **Debug flag (HARD, init-enforced)**: manifest debuggable or `am set-debug-app` / setprop. Must be set and read back for verification — kunglao-init's toolchain check verifies `adb shell getprop ro.debuggable` returns 1; if not settable, init refuses (exit 4) with fix guidance.
- **frida-server (HARD, init-enforced; renamed + custom port)**: Device-side binary must NOT use the default name; custom port (default convention: 1337). kunglao-init verifies it via `adb forward tcp:<port>` + TCP connect; unreachable means init refuses with deployment guidance.
- **GitNexus required**: `gitnexus --version` must succeed. Post-decompile graph building is a mandatory step in the Android flow.
- **IDA android_server (HARD, init-enforced)**: Must be present on device for IDA remote debugging. kunglao-init verifies it via `adb forward tcp:23946` + TCP connect; unreachable means init refuses with deployment guidance.
- **JDWP debugging (WARN, informational; #474 follow-up 2026-08-19)**: NOT a hard requirement — static-only and frida-driven flows never touch jdb. kunglao-init reports JDWP agent reachability via the raw 14-byte `JDWP-Handshake` echo (`adb forward tcp:8700 jdwp:<pid>` then handshake — side-effect-free, never `jdb -attach`). A miss is surfaced to the orchestrator as a capability-absence signal; whether to repair it (start the debuggable app / `am set-debug-app`) is the orchestrator's per-task decision, not an init gate. jdb remains the interactive driver for the analyst (`jdb -connect com.sun.jdi.SocketAttach:...`).
- **eBPF tracing (WARN)**: Requires Android SDK >= 31 (getprop ro.build.version.sdk). SDK < 31 means eBPF unavailable (not blocking).
- **unidbg (WARN, fallback)**: Requires java + unidbg library. Only used when static+debug+frida all fail. AND-gated: frida data sufficient + decompilation done + still stuck.

## Android analysis flow

```
APK -> aapt/apktool unpack -> jadx DEX->Java
    -> gitnexus analyze(decompiled output dir, build knowledge graph; serve/graph data as analysis artifact)
    -> static analysis(graph-assisted class/call-chain/malicious-logic-entry location)
    -> dynamic needed: ADB -> root -> debug flag -> frida(renamed+port) or android_server
    -> stuck fallback: frida hook + unidbg hybrid (AND three conditions)
```
""",
    "web": """## Hard constraints (web)

- **Channel: docker** — `KUNGLAO_CHANNEL=docker` is the web default; set explicitly to override.
- **camoufox-reverse MCP** — browser JS reverse engineering supply; ships with
  the kunglao-agent plugin (`.claude-plugin/plugin.json` mcpServers, #408) —
  enable the plugin (workspace settings `enableAllProjectMcpServers: true`);
  dep auto-installs from the pinned source `git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1`
  (verify: `uv run --no-project --with git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1 python -m camoufox_reverse_mcp --help`; optional flags: `--proxy`, `--geoip`, `--humanize`).
- **No VM channel** — web dynamic analysis is the browser; VM channels (vmr-shell) do not apply.
- **static-only analysis**: `KUNGLAO_CHANNEL` unset + no docker = local mode — no dynamic tooling, no dynamic RE. Read the CLAUDE.md quick-reference sections first.

## Solution pattern decision tree

Choose the delivery shape by evidence characteristics:

| Evidence | Pattern | Delivery |
|---|---|---|
| Crypto logic extractable, no browser deps | **A: Pure Algorithm** | Standalone Node.js / Python protocol script |
| Server ships obfuscated JS for cookie/token | **B: VM Sandbox** | jsdom + env-patches or sdenv |
| Encryption inside WebAssembly | **C: WASM Loader** | wasm-loader template |
| TLS fingerprint / complex env deps | **D: Browser Automation** | camoufox MCP (analysis only, not delivery) |
| Algorithm bound to env, unextractable | **E: Environment Emulation** | Boundary strategy (hook I/O, not full devirtualization) |

## camoufox operations card (core)

```bash
# Supply (#408: plugin-carried, zero registration — never a user-level claude mcp add)
# dep: auto from pinned source git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1  (plugin entry: uv run --no-project --with git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1 python -m camoufox_reverse_mcp)

# Launch + navigate
camoufox.launch_browser()            # anti-detection Firefox
camoufox.navigate(url=..., pre_inject_hooks=[...])

# Network
camoufox.network_capture(action="start")
camoufox.get_request_initiator(request_id)  # golden path to crypto code

# Hooks
camoufox.inject_hook_preset("xhr")           # preset: xhr/fetch/crypto/websocket/...
camoufox.hook_function(function_path="sign", hook_code=..., position="before")
camoufox.get_console_logs()                  # collect hook output

# Verification
camoufox.verify_signer_offline(request_id, signature)   # independent replay check
```

## Next: read the quick-reference sections below

The six-section quick-reference (Hook & Breakpoint Quick Reference through Advanced Topics)
documents the signed-parameter location workflow, layered peeling routing, crypto
signatures, anti-patterns, and the advanced-topic index. Read it before opening
the browser — it replaces the binary-RE playbook for web targets.
""",
    # #760: labs Mach-O type — Hard constraints 最小集 (static needs the
    # class-dump/otool family; dynamics need a Darwin environment).
    "macos": """## Hard constraints (macos)

- **Static Mach-O analysis** needs the otool/class-dump family (`xcode-select --install` provides otool/swift-demangle; class-dump is a manual build) plus a disassembler face (Ghidra headless or IDA).
- **Dynamic analysis needs Darwin** — Mach-O debugging/frida runs natively on a macOS host; there is NO VM channel for this type (`vm_reachable`/`remote_debugger` are NEVER_CHECKS, windows/linux contract only).
- **Labs posture**: toolchain checks are WARN-only; a missing tool degrades capability reporting but never blocks scaffold.
""",
}


# ---- #919: type-conditional CLAUDE.md section builders ----
# The base template stays type-agnostic; per-type deltas are DATA (the
# tuples/dicts below + the mcp_probe.MANIFEST types filter) injected
# through template slots — the same pattern as {{type_section}}, never
# if-elif chains in the template.
#
# VM channel contract: windows/linux only. #760: macos has NO VM channel
# (vm_reachable/remote_debugger are NEVER_CHECKS there); android dynamics
# run on the adb device; web dynamics run in the browser.
VM_CHANNEL_TYPES: tuple[str, ...] = ("windows", "linux")

VM_CONSTRAINT_LINE = (
    "- **Dynamic tools VM-only**: x64dbg, Frida, sample execution must run "
    "on VM. Never launch/debug/inject on host.\n")

VM_ENV_ROWS = (
    "| `KUNGLAO_VM_HOST` | unset | VM lease host for dynamic analysis "
    "(vmr-shell / Frida ports). Unset = dynamic analysis (T3) blocked; "
    "static analysis may proceed. |\n"
    "| `KUNGLAO_VM_SHELL_PORT` | `9876` | vmr-shell TCP port on the VM. |\n"
    "| `KUNGLAO_FRIDA_PORT` | `1337` | Custom Frida port (renamed "
    "frida-server convention). |\n")

# CLAUDE.md MCP-table display rows (pre-#919 template rows, byte-pinned by
# the claudemd-golden fixtures). Tier/supply membership lives in
# mcp_probe.MANIFEST (single source); this dict carries presentation text.
MCP_ROW_TEXT: dict[str, str] = {
    "ghidra":
        "| `ghidra` | HARD | all types | Ghidra decompile/static analysis "
        "| `claude mcp add ghidra -- <path>/bridge-mcp-ghidra.exe` |\n",
    "sequential-thinking":
        "| `sequential-thinking` | HARD | all types | structured reasoning "
        "| `claude mcp add sequential-thinking -- npx -y "
        "@modelcontextprotocol/server-sequential-thinking` |\n",
    "x64dbg":
        "| `x64dbg` | HARD | Windows T3 | dynamic debugging (VM remote) "
        "| `claude mcp add x64dbg -- x64dbg-automate-mcp` |\n",
    "volatility":
        "| `volatility` | WARN | Windows T3 | memory forensics "
        "| `claude mcp add volatility -- python <path>/volatility_mcp_server.py` |\n",
    "ida-pro-mcp":
        "| `ida-pro-mcp` | WARN | when IDA chosen | IDA remote analysis "
        "| `claude mcp add --transport http ida-pro-mcp <ida-mcp-url>` |\n",
    "gitnexus":
        "| `gitnexus` | HARD | Android graph flow | post-decompile knowledge "
        "graph | `claude mcp add gitnexus -- gitnexus mcp` |\n",
    "virustotal":
        "| `virustotal` | WARN | CTI | intelligence (family attribution) "
        "| `claude mcp add virustotal -- npx -y "
        "@burtthecoder/mcp-virustotal` |\n",
    "ssh-mcp":
        "| `ssh-mcp` | WARN | channel | ssh execution control plane "
        "(KUNGLAO_CHANNEL=ssh dynamics; CLI ssh fallback) "
        "| `claude mcp add ssh-mcp -- ssh-mcp` |\n",
    "camoufox-reverse":
        "| `camoufox-reverse` | HARD | web | browser JS reverse engineering "
        "(anti-detection Firefox) — REQUIRED on web "
        "| ships with the kunglao-agent plugin (.claude-plugin/plugin.json "
        "mcpServers) — enable the plugin; dep auto-installs from the pinned "
        "source git+https://github.com/WhiteNightShadow/"
        "camoufox-reverse-mcp.git@v1.1.1 |\n",
}

# Presentation order (pre-#919 template row order — golden-anchored).
MCP_ROW_ORDER: tuple[str, ...] = (
    "ghidra", "sequential-thinking", "x64dbg", "volatility", "ida-pro-mcp",
    "gitnexus", "virustotal", "ssh-mcp", "camoufox-reverse")


def vm_constraint_line(project_type: str | None) -> str:
    """#919: the VM-only hard constraint is a VM-channel statement —
    desktop VM types only (empty string = line absent from the render)."""
    return VM_CONSTRAINT_LINE if project_type in VM_CHANNEL_TYPES else ""


def vm_env_rows(project_type: str | None) -> str:
    """#919: VM env-var table rows for VM-channel types only."""
    return VM_ENV_ROWS if project_type in VM_CHANNEL_TYPES else ""


def mcp_rows(project_type: str | None) -> str:
    """#919: per-type MCP manifest rows — mcp_probe.MANIFEST `types` is the
    filter (mapping-driven, no if-elif chain). A type with zero manifest
    members (labs posture, #760) renders an explicit note row instead of an
    empty table body."""
    pt = project_type if project_type in VALID_TYPES else "windows"
    applicable = {i.name for i in mcp_probe.MANIFEST if pt in i.types}
    rows = [MCP_ROW_TEXT[n].rstrip("\n")
            for n in MCP_ROW_ORDER if n in applicable]
    if not rows:
        return (f"_(no MCP manifest members for this type — labs posture; "
                f"`mcp_probe.py . --type {pt}` has nothing to require)_")
    # The template slot line carries its own newline (same contract as the
    # task_spec slot): rows must NOT end with one, or the render grows a
    # stray blank line inside the table.
    return "\n".join(rows)


# ---- #920: living-handbook builders (roles / layout / quick start) ----
# The base template carries the section shells + governance text; the
# per-workspace DATA (agent roster, directory semantics, opening moves) is
# derived here from single sources (agents/*.md frontmatter, the scaffold
# contract, per-type methodology) — never hand-copied, so the handbook
# cannot drift from what it describes. The north star is agent
# informativeness: these sections stay index-short, budgets enforced by
# tests/test_claudemd_handbook_920.py.

# The dispatch-trigger column — the one field no frontmatter carries. Keyed
# by agent name; roles_rows() fails closed on roster drift (a new agent
# definition must land with its dispatch entry, never a table hole).
ROLE_DISPATCH: dict[str, str] = {
    "kunglao-worker":
        "default executor for any claim without a stage-specific agent",
    "kunglao-init-worker":
        "workspace init, env repair, handbook cultivation",
    "kunglao-redteam":
        "attack-test a claim before it is promoted to PROVEN",
    "verdict-scorer":
        "score verdict.json against task_spec primary_questions",
    "kunglao-settler":
        "blind step settlement from raw artifacts (never producer narrative)",
    "web-re-worker":
        "web/browser JS claims (unpack, deobfuscate, signed parameters)",
    "ghidra-light":
        "light static recon for Go/Rust/OLLVM/C/C++/.NET local samples",
    "go-symbols":
        "Go symbol recovery when die.json reports language=Go",
    "pefile-signature":
        "authenticode + packer family identification on PE samples",
    "floss-filter":
        "de-noise flare-floss output into per-category string evidence",
}

# Table-cell budget for the derived responsibility text.
ROLE_BRIEF_CAP = 90


def _agent_brief(description: str) -> str:
    """Derive the Roles responsibility cell from the agent's own
    frontmatter description (first sentence, orchestrator boilerplate
    stripped, cell-capped). Derived — never hand-copied — so the cell
    follows the definition."""
    head = re.split(r"\.\s", description.strip(), maxsplit=1)[0]
    head = head.replace("for the kunglao-agent orchestrator", "")
    head = " ".join(head.split()).strip(" ,-—:")
    if len(head) > ROLE_BRIEF_CAP:
        head = head[:ROLE_BRIEF_CAP - 1].rsplit(" ", 1)[0] + "…"
    return head.replace("|", "\\|")


def _agent_roster() -> dict[str, str]:
    """Parse agents/*.md frontmatter into {name: description}. Fail-closed:
    a missing/unreadable agents dir is a deployment defect, never a
    silently-thin Roles table."""
    files = sorted(AGENTS_DIR.glob("*.md"))
    if not files:
        raise template_render.TemplateRenderError(
            f"no agent definitions found: {AGENTS_DIR}")
    roster: dict[str, str] = {}
    for path in files:
        text = path.read_text(encoding="utf-8")
        if not text.startswith("---"):
            raise template_render.TemplateRenderError(
                f"agent file without frontmatter: {path.name}")
        meta = yaml.safe_load(text.split("---", 2)[1]) or {}
        name, desc = meta.get("name"), meta.get("description")
        if not name or not desc:
            raise template_render.TemplateRenderError(
                f"agent file missing name/description: {path.name}")
        roster[str(name)] = str(desc)
    return roster


def roles_rows() -> str:
    """Roles quick-reference rows: roster + responsibility cells derived
    from agents/*.md; the when-to-dispatch column from ROLE_DISPATCH.
    Presentation order is ROLE_DISPATCH order; roster drift fails the
    render (fail-closed, never a hole in the handbook)."""
    roster = {name: _agent_brief(desc) for name, desc in _agent_roster().items()}
    missing = sorted(set(roster) - set(ROLE_DISPATCH))
    if missing:
        raise template_render.TemplateRenderError(
            f"agent definitions without a ROLE_DISPATCH entry: {missing}")
    extra = sorted(set(ROLE_DISPATCH) - set(roster))
    if extra:
        raise template_render.TemplateRenderError(
            f"ROLE_DISPATCH entries without an agent definition: {extra}")
    return "\n".join(
        f"| `{name}` | {roster[name]} | {ROLE_DISPATCH[name]} |"
        for name in ROLE_DISPATCH)


# Directory semantics: (dir, meaning, caveat). Semantics distilled from the
# scaffold contract (SCAFFOLD_DIRS + CARRIER_READMES) and the skill's F2
# read/write boundary — one caveat per dir, the pitfall an agent actually
# trips on. Keys must mirror SCAFFOLD_DIRS (+ bins/); the anchor test
# pins the set so a scaffold change drags the handbook along.
LAYOUT_ROWS: tuple[tuple[str, str, str], ...] = (
    ("bins/", "Samples + mounted inputs (sha-anchored)",
     "read-only: never edit or rename a mounted sample; the hash is identity"),
    ("facts/", "Claim fact base (F<NNN>.md + _INDEX.md)",
     "workers only; byte-anchored, reproducible, frontmatter contract"),
    ("evidence/", "Raw evidence artifacts (JSON, dumps, captures)",
     "never reshape an artifact to fit a claim"),
    ("notes/", "Results layer (verify_status notes)",
     "corrections supersede via the supersedes chain, never silent edits"),
    ("analyses/", "Long-form analysis + failure records",
     "cross-fact synthesis lives here, not in facts/"),
    ("hypotheses/", "Assumption layer (H-*.md, competing candidates)",
     "terminal states (refuted/superseded) never reopen"),
    ("blockers/", "Unresolvable env/tooling gaps",
     "closes only when the root cause is resolved and recorded"),
    ("runs/", "Machine channel: status, heartbeat, logs (runs/logs), ledger",
     "machines write here; human notes belong in notes/"),
    ("scratch/", "Free zone for non-contract artifacts",
     "nothing here may carry gate or convergence weight"),
)

# Skill-side row (not a workspace scaffold dir; rendered after LAYOUT_ROWS).
SKILL_LAYOUT_ROW = (
    "tools/ + scripts/",
    "Registered tools (tools/_INDEX.yaml) + reusable CLIs",
    "check the registry before writing anything new")


def layout_rows() -> str:
    """Project-layout table rows: one line per directory, semantics +
    pitfall, from the scaffold contract (never invented rules)."""
    rows = [f"| `{d}` | {m} | {c} |" for d, m, c in LAYOUT_ROWS]
    rows.append("| `{}` | {} | {} |".format(*SKILL_LAYOUT_ROW))
    return "\n".join(rows)


# Opening-move scaffolds per project type, distilled from the existing
# methodology sources (five-layer analysis principle, the android flow in
# OS_SECTIONS, the web quickref five-section loop, the macos labs posture).
# First init renders ONLY this scaffold (init stays purely mechanical);
# kunglao-init-worker then cultivates it into THIS task's concrete quick
# start — render + cultivate, never render-and-freeze.
QUICK_START_SCAFFOLDS: dict[str, str] = {
    "windows": (
        "**Target**: `bins/{target}` — binary RE, static-first loop.\n"
        "1. Identify: DIE (language/packer) + `file` + sha256 anchor.\n"
        "2. Static sweep: strings/floss -> pefile-signature -> ghidra-light\n"
        "   (function list + imports + suspicious-API xrefs).\n"
        "3. Each unresolved static observation becomes ONE claim in\n"
        "   claim-register.yaml; dispatch one worker per claim.\n"
        "4. Dynamic only for static survivors: VM debugger/Frida channel,\n"
        "   dispatch carries the static gap list.\n"
        "5. Close: verdict-scorer answers primary_questions; red-team\n"
        "   before PROVEN."),
    "linux": (
        "**Target**: `bins/{target}` — ELF RE, static-first loop.\n"
        "1. Identify: DIE + `file` + sha256 anchor.\n"
        "2. Static sweep: strings/floss -> ghidra-light (functions +\n"
        "   imports + suspicious-API xrefs).\n"
        "3. Each unresolved static observation becomes ONE claim; one\n"
        "   worker per claim, facts back per the frontmatter contract.\n"
        "4. Dynamic only for static survivors: gdbserver on VM as the\n"
        "   primary remote debugger.\n"
        "5. Close: verdict-scorer answers primary_questions; red-team\n"
        "   before PROVEN."),
    "android": (
        "**Target**: `bins/{target}` — APK flow, graph-assisted.\n"
        "1. Unpack: aapt/apktool -> jadx (DEX to Java).\n"
        "2. gitnexus analyze on the decompiled tree; drive class/\n"
        "   call-chain static analysis off the graph.\n"
        "3. Static conclusions first; then the dynamic chain only as\n"
        "   needed: ADB -> root -> debug flag -> renamed frida-server\n"
        "   (custom port) or android_server.\n"
        "4. Stuck fallback: frida hook + unidbg hybrid (AND gate: frida\n"
        "   data sufficient + decompile done + still stuck)."),
    "web": (
        "**Target**: web/JS — the quickref five-section loop (read the\n"
        "quick-reference sections below before opening a browser).\n"
        "1. Unpack: wakaru/webcrack split by bundler traits.\n"
        "2. Deobfuscate + index the module tree.\n"
        "3. Trace the signed parameter: hook request/algorithm/state\n"
        "   boundaries (preset xhr/fetch/crypto), capture the stack at\n"
        "   the boundary.\n"
        "4. Verify by replay: extract the algorithm, replay offline\n"
        "   (verify_signer_offline) — a match closes the claim."),
    "macos": (
        "**Target**: `bins/{target}` — Mach-O, labs posture (WARN-only\n"
        "toolchain, no VM channel).\n"
        "1. Static: otool/class-dump family + Ghidra headless recon.\n"
        "2. Claims from static observations; one worker per claim.\n"
        "3. Dynamic needs a native Darwin host — debugger/Frida run\n"
        "   locally, never in a VM."),
}


# #432: the dispatch-envelope doc face — every scaffold (lane and type
# alike) teaches the v1 envelope WITH the method_family field. One shared
# line, never per-type drift; the registry (scripts/method_families.yaml)
# is the closed vocabulary the field draws from.
DISPATCH_ENVELOPE_LINE = (
    "\nDispatch shape (protocol v1): {\"kunglao_dispatch\": "
    "{\"version\": 1, \"claim\": \"C-NNN\", \"tier\": 1, \"tools\": [...], "
    "\"agent\": \"...\", \"method_family\": \"<token>\"}} — method_family "
    "names the APPROACH (registry: scripts/method_families.yaml; "
    "other(<one-line>) when nothing fits).")


def quick_start_scaffold(project_type: str | None,
                         target_name: str | None = None,
                         lane: str | None = None) -> str:
    """Opening-moves skeleton for the Quick start section.

    Unknown/None type falls back to the windows scaffold (same default as
    the {{type}} slot). Always non-empty: an empty slot would read as
    "cultivated" when it is not — the scaffold is the UNcultivated state
    and says so by being generic.

    Issue 208: a non-malware lane has no `bins/<sha>` target — its scaffold
    is the lane's material workflow (the per-type scaffolds above all open
    on a binary sample). The stub lanes get the same shape, with their
    material line naming what they consume.

    #432: both faces append the dispatch-envelope line (the envelope
    template doc face — method_family is a required, gate-validated
    field)."""
    if lane is not None and lane != lane_spec.DEFAULT_LEGACY:
        return (
            f"**Material**: {lane_spec.material(lane)}.\n"
            f"**Lane**: `{lane}` — no binary sample is mounted; the "
            "toolchain gate probes uv + python + the lane's registered "
            "checks (web adds its supply faces), not the MCP/RE supply.\n"
            "1. Declare the task: `task_spec.yaml` primary_questions + "
            "oracle anchors (env derives from the task, not the reverse).\n"
            "2. Mount the material under the workspace (`corpora/`, "
            "`references/`, `dataset/`, or the lane's own dir) and record "
            "its provenance (path + sha256) before deriving anything.\n"
            "3. Each unresolved observation becomes ONE claim in "
            "claim-register.yaml; one worker per claim.\n"
            f"4. Close: verify each answer by the declared method "
            "(reproduction / replay-evidence against recorded pairs); "
            "red-team before PROVEN."
            + DISPATCH_ENVELOPE_LINE)
    key = project_type if project_type in QUICK_START_SCAFFOLDS else "windows"
    return (QUICK_START_SCAFFOLDS[key].format(
        target=target_name or "sample") + DISPATCH_ENVELOPE_LINE)


def _setup_web_env(ws: Path) -> None:
    """#728: write the docker channel default into analysis_state.txt when
    absent, and emit setup guidance to stderr (same channel as MCP notices).
    Idempotent: second call leaves an existing channel line untouched.
    Called from deploy_env when project_type == "web"."""
    state = ws / "analysis_state.txt"
    existing = state.read_text(encoding="utf-8") if state.exists() else ""
    has_channel = any(
        line.strip().startswith("KUNGLAO_CHANNEL=")
        for line in existing.splitlines()
    )
    if not has_channel:
        write_state_line(ws, "KUNGLAO_CHANNEL", "docker")
    print("kunglao-init: web (labs) setup guidance:", file=sys.stderr)
    print("  channel: KUNGLAO_CHANNEL=docker (set explicitly to override)", file=sys.stderr)
    print("  MCP: camoufox-reverse ships with the plugin (#408 mcpServers) — enable the plugin; dep auto-installs from the pinned source git+https://github.com/WhiteNightShadow/camoufox-reverse-mcp.git@v1.1.1", file=sys.stderr)
    print("  docs: references/re-library/web/labs/web-re-quickref.md (auto-injected into workspace CLAUDE.md)", file=sys.stderr)


def os_section(project_type: str | None) -> str:
    """OS constraint block for <TYPE_SECTION>; unknown/None -> empty."""
    return OS_SECTIONS.get(project_type or "", "")


def write_state_line(ws: Path, key: str, value: str) -> bool:
    """Write `key=value` to analysis_state.txt (upsert, like
    write_project_type's append-or-replace). Returns True if written."""
    p = ws / "analysis_state.txt"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    prefix = f"{key}="
    if any(line.strip().startswith(prefix) for line in text.splitlines()):
        new_lines = [f"{key}={value}" if line.strip().startswith(prefix)
                     else line for line in text.splitlines()]
        atomic_write(p, "\n".join(new_lines))
        return True
    if text and not text.endswith("\n"):
        text += "\n"
    atomic_write(p, text + f"{key}={value}\n")
    return True


def task_spec_section(ws: Path) -> str:
    """#455: render the task_spec-driven constraint block for CLAUDE.md.

    Absent task_spec.yaml -> "" (init legitimately precedes the needs-first
    intake; #449 fills it later). Unparseable/non-mapping task_spec ->
    TemplateRenderError -> the run() cleanup path (fail-closed: a corrupt
    contract never renders a silently-partial CLAUDE.md)."""
    p = ws / "task_spec.yaml"
    if not p.exists():
        return ""
    try:
        spec = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise template_render.TemplateRenderError(
            f"task_spec.yaml unparseable: {exc}") from exc
    if not isinstance(spec, dict):
        raise template_render.TemplateRenderError(
            "task_spec.yaml must be a YAML mapping")
    constraints = spec.get("constraints") or {}
    scope = spec.get("scope") or {}
    if not isinstance(constraints, dict) or not isinstance(scope, dict):
        raise template_render.TemplateRenderError(
            "task_spec.yaml constraints/scope must be mappings")
    lines: list[str] = ["## Task constraints (task_spec)", ""]
    if "vm_detonation" in constraints:
        lines.append(f"- vm_detonation: {constraints['vm_detonation']}")
    if "dynamic_re" in constraints:
        lines.append(f"- dynamic_re: {constraints['dynamic_re']}")
    if "time_budget_minutes" in constraints:
        lines.append(f"- time_budget_minutes: {constraints['time_budget_minutes']}")
    out = scope.get("out") or []
    if out:
        lines.append("- scope excluded: " + ", ".join(str(o) for o in out))
    if "depth" in spec:
        lines.append(f"- depth: {spec['depth']}")
    # The block carries its own trailing blank line: the template emits
    # `{{task_spec_section}}## Success criteria` with NO separator newline,
    # so an absent task_spec renders byte-identical to the pre-slot
    # template (zero drift for workspaces without task_spec.yaml).
    lines.append("")
    lines.append("")
    return "\n".join(lines)


def material_section(sample_name: str, sample_sha: str,
                     lane: str | None = None,
                     sample_type: str | None = None,
                     sample_path: str | None = None) -> str:
    """The CLAUDE.md material block (issue 208).

    Malware / legacy (lane absent): the sample identity table, byte-identical
    to the pre-lane render (the shipped goldens anchor it). Any other lane
    renders ITS material contract instead — no SHA rows for an artifact the
    lane does not have, and no `bins/` path baked in as the only shape.

    sample_type / sample_path are the upgrade-parity overrides
    (the collect-and-merge face carries the old render's values forward); None keeps init's defaults."""
    if lane is None or lane == lane_spec.DEFAULT_LEGACY:
        return (
            "## Sample under analysis\n"
            "\n"
            "| Field | Value |\n"
            "|-------|-------|\n"
            f"| SHA1 (filename) | `{sample_name}` |\n"
            f"| SHA256 | `{sample_sha}` |\n"
            f"| Type | `{sample_type or '(detected at analysis time)'}` |\n"
            f"| Path | `{sample_path or f'bins/{sample_name}'}` |"
        )
    return (
        f"## Analysis material (lane: {lane})\n"
        "\n"
        "| Field | Value |\n"
        "|-------|-------|\n"
        f"| Lane | `{lane}` |\n"
        f"| Material | {lane_spec.material(lane)} |\n"
        "| Binary sample | none — this lane is not bound to a `bins/<sha>` "
        "artifact (no sample hash, no `RC_NO_SAMPLE`) |\n"
        "| Contract | `task_spec.yaml` (`lane:` + the oracle anchors) |"
    )


def write_claudemd(ws: Path, sample_name: str, sample_sha: str,
                  project_type: str | None = None,
                  lane: str | None = None,
                  deployed: bool = False) -> Path | None:
    """Write CLAUDE.md from template with project info filled in.

    #362: renders through the shared template_render engine ({{param}}
    single-pass + fail-closed leftover detection — an unfilled placeholder
    is a TemplateRenderError, never a silent partial file).

    Issue 208: the material block is lane-rendered ({{material_section}}) —
    a non-malware lane renders its own material contract, so no unresolved
    {{sample_*}} placeholder can survive there.

    Idempotent: if CLAUDE.md exists and is non-empty, skip (do not clobber).
    Returns the written path or None if skipped.
    """
    target = ws / "CLAUDE.md"
    if target.exists() and target.read_text(encoding="utf-8").strip():
        return None
    # Single-source base template (#356 W2); OS delta injected at render
    tmpl_path = CLAUDEMD_TMPL
    if not tmpl_path.exists():
        return None
    tmpl = tmpl_path.read_text(encoding="utf-8")

    # #450: condition the template's unconditional "VM required" line on
    # the resolved env manifest (env = f(task_spec) closed the #449
    # leftover). No manifest + no task_spec -> vm_requirement_for returns
    # None -> the line stays byte-identical (renderer golden anchor);
    # garbage manifest -> conservative unconditional line + a warning.
    type_section = os_section(project_type)
    vm_req = env_manifest.vm_requirement_for(ws)
    if vm_req is not None and not vm_req[0]:
        type_section = env_manifest.conditionalize_vm_required(
            type_section, vm_req[1])

    # Detect venv path
    venv_candidate = ws / ".venv"
    venv_path = str(venv_candidate) if venv_candidate.exists() else ".venv/"

    etype = project_type or "windows"  # #919: resolved type for the slots
    params = {
        "type_section": type_section,
        "task_spec_section": task_spec_section(ws),  # #455: user contract
        "type": etype,
        # #919: type-conditional sections (VM channel + MCP manifest rows)
        "vm_constraint_line": vm_constraint_line(etype),
        "mcp_rows": mcp_rows(etype),
        "vm_env_rows": vm_env_rows(etype),
        # #920: living-handbook sections (data-driven; quick start renders
        # the type scaffold only — kunglao-init-worker cultivates it after)
        "roles_rows": roles_rows(),
        "layout_rows": layout_rows(),
        "quick_start_section": quick_start_scaffold(etype, sample_name, lane),
        # issue 208: the material block is lane-rendered — malware keeps the
        # sample identity table byte-for-byte; other lanes render their
        # material contract (no {{sample_*}} placeholder exists any more).
        "material_section": material_section(sample_name, sample_sha, lane),
        # as_posix(): the skill dir lands in CLAUDE.md BASH command lines
        # (`python <skill>/scripts/convergence_check.py "$PWD"`) where backslashes
        # are shell escapes — str(Path) breaks every rendered command on
        # win32 and drifts the portable golden contract (#457 triage #9-#11;
        # same rule as the #367 hook stamping).
        # a deployed workspace is self-contained — render the
        # WORKSPACE runtime root (<ws>/.claude, where scripts/hooks/tools/
        # references actually live) instead of the executing install. The
        # deploy runs AFTER this render on the init path, so the caller
        # passes the intent (`deployed`), never a present-tense probe.
        "skill_dir": (
            (ws / ".claude").as_posix() if deployed
            else SKILL_DIR.as_posix()),
        "venv_path": venv_path,
    }
    text = template_render.render_strict(
        tmpl, params, source=str(tmpl_path))

    # Append Python version note to the venv section (post-render step:
    # the version is runtime state, not a template parameter)
    py_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    text = text.replace(
        "Activate before running scripts.",
        f"Activate before running scripts. Python {py_version}."
    )
    # #728: inject quickref for web workspaces (fail-closed if missing).
    if project_type == "web":
        if not WEB_RE_QUICKREF.exists():
            raise template_render.TemplateRenderError(
                f"web quickref not found: {WEB_RE_QUICKREF} — "
                "cannot render a partial web CLAUDE.md")
        qr_text = WEB_RE_QUICKREF.read_text(encoding="utf-8")
        if qr_text.startswith("---\n"):
            # frontmatter is the machine-consumed metadata home; the
            # workspace handbook carries the card body only
            qr_text = qr_text.split("---\n", 2)[2].lstrip("\n")
        text += chr(10) + qr_text

    # #755 G2: the render ships wrapped in the versioned frame-marker pair
    # (three-segment collect-and-merge contract; tests/fixtures/claudemd-golden
    # are regenerated through the same sentinel path).
    text = claudemd_frame.wrap_frame(text)

    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, text)
    return target


def scaffold(ws: Path) -> list[Path]:
    """Idempotent scaffold (DESIGN §7 0.4): mkdir dirs; skip existing non-empty files (no clobber).

    #538: mkdir covers EVERY contract dir (eager, not lazy); each agent-facing
    carrier ships a self-describing README stub; the workspace manifest
    (.workspace-manifest.json) is snapshotted last for kunglao-resume (#466)."""
    created: list[Path] = []
    for name in SCAFFOLD_DIRS:
        d = ws / name
        if not d.is_dir():
            d.mkdir(parents=True)
            created.append(d)
    for carrier, text in CARRIER_READMES.items():
        p = ws / carrier / "README.md"
        if p.exists() and p.read_text(encoding="utf-8").strip():
            continue  # user/agent-owned stub or rewrite — never clobber
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, text)
        created.append(p)
    # the subagent rules file: every dispatched act (worker / verifier /
    # red-team) runs as a Claude session cwd'd at the workspace, and the
    # .claude/rules/ surface loads into those sessions — the dispatch
    # contract's ambient half. Static content, no-clobber, registered for
    # cleanup like every scaffold entry.
    rules_path = ws / ".claude" / "rules" / "kunglao-subagent.md"
    if not (rules_path.exists()
            and rules_path.read_text(encoding="utf-8").strip()):
        rules_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(rules_path, SUBAGENT_RULES)
        created.append(rules_path)
    for name, stub in SCAFFOLD_FILES.items():
        p = ws / name
        if p.exists() and p.read_text(encoding="utf-8").strip():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(p, stub)
        created.append(p)
    # Mission-ledger baseline (issue 212 field diagnosis — the progress segment
    # rendered nothing because runs/mission_ledger.yaml was never
    # initialized). mission_ledger.init derives the 0/N PQ baseline from the
    # needs-first task_spec (idempotent-refusing: an existing ledger is
    # never rewritten); it is a starting baseline, never a cap — new claims
    # grow N on the live ledger at runtime.
    try:
        from mission_ledger import init as _ml_init
        _ml_init(ws)
    except FileExistsError as exc:
        warn("scaffold", f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 — baseline is WARN-tier
        print(f"kunglao-init: WARN mission-ledger baseline skipped ({exc})",
              file=sys.stderr)
    write_workspace_manifest(ws)  # #538 item 2: resume diff source
    return created


def scaffold_mcp(ws: Path) -> str:
    """#316: workspace .mcp.json scaffold (MCP supply manifest template).

    Idempotent: file already exists → do not overwrite (return "exists");
    otherwise write the valid JSON built by mcp_probe (mcpServers left
    empty, mcp_manifest carries the per-type list + each item's
    purpose/source/register command template).
    """
    target = ws / ".mcp.json"
    if target.exists():
        return "exists"
    text = json.dumps(mcp_probe.build_scaffold_json(), indent=2, ensure_ascii=False)
    atomic_write(target, text + "\n")
    return "created"


def _ensure(entries: list, matcher: str, hook_file: str, hook_dir: Path,
            project: Path | None = None) -> tuple[list, bool]:
    """Same-named hook command already present under the matcher → skip (idempotent); else append.

    #389/#445: entry construction is delegated to THE canonical builder
    (hook_activation.build_hook_entry — uv-form, POSIX path). Same-name is
    not enough: a legacy bare-python entry with the same name must be
    REPLACED in place (position kept, no duplicate append) — the
    fixed-point pattern shared with external_kicker.

    `project` roots the uv env at the workspace (<ws>/.claude) —
    the generated env project — instead of the global install root.
    """
    canonical = hook_activation.build_hook_entry(hook_dir, hook_file,
                                                 matcher, project=project)
    command = canonical["hooks"][0]["command"]
    new = [e for e in entries if e.get("matcher") == matcher]
    other = [e for e in entries if e.get("matcher") != matcher]
    for idx, e in enumerate(new):
        for h in e.get("hooks", []):
            if h.get("command", "").replace("\\", "/").rsplit("/", 1)[-1] == hook_file:
                if h.get("command", "") == command:
                    return other + new, False  # canonical form already — fixed point
                replaced = list(new)
                replaced[idx] = canonical  # legacy form → replace in place
                return other + replaced, False
    new.append(canonical)
    return other + new, True


def _patch_settings(path: Path, hook_dir: Path,
                    project: Path | None = None) -> int:
    """Merge the kunglao hook into settings.json (other keys preserved); return count of added entries."""
    existing: dict = {}
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise RuntimeError(f"settings.json unparseable: {path} ({exc})") from exc
    hooks = existing.get("hooks") or {}
    pre = hooks.get("PreToolUse") or []
    post = hooks.get("PostToolUse") or []
    count = 0
    for event, matcher, hook_file in (
        ("PreToolUse", "Agent", HOOK_FILES[0]),
        ("PostToolUse", "Agent", HOOK_FILES[0]),
    ):
        entries, added = _ensure(pre if event == "PreToolUse" else post,
                                 matcher, hook_file, hook_dir, project=project)
        if event == "PreToolUse":
            pre = entries
        else:
            post = entries
        count += added
    hooks["PreToolUse"] = pre
    hooks["PostToolUse"] = post
    existing["hooks"] = hooks
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(existing, indent=2, ensure_ascii=False))
    return count


def hook_deploy_rc(report: dict) -> int:
    """#445: hook-deployment report -> init exit code.

    A DEPLOYED registration whose post-write self-check FAILED is a FAIL
    (RC_HOOK_WIRING) — never a warning + RC_OK (the issue's explicit
    demand: hooks written to a layer that does not fire must stop init).
    The nothing-written skip (no settings file present) stays benign —
    nothing was written, so there is nothing to mis-layer.
    """
    if report.get("deployed") and not report.get("selfcheck", {}).get("ok"):
        return RC_HOOK_WIRING
    return RC_OK


def deploy_statusline(ws: Path) -> dict:
    """Issue 212, FIRST step of init (owner priority update): the statusline is
    the operator's only visible success/failure signal, so its wiring runs
    BEFORE the toolchain probe / anchor interview / any scaffold write.

    Writes ONLY the kunglao-owned `statusLine` key of
    <ws>/.claude/settings.json via hook_activation.register_statusline (THE
    registration entry; single source of the entry shape incl. the timeout).
    Cosmetic face: a failed registration is a stderr WARN, never an init
    failure. --no-hooks / plugin_mode callers skip this (the documented
    opt-out). Later init phases (deploy_workspace_copy at deploy_hooks,
    register_hooks at bootstrap) re-register at the fixed point: once the
    workspace-local renderer copy exists, the command converges to it.
    """
    try:
        res = hook_activation.register_statusline(ws)
    except Exception as exc:  # noqa: BLE001 — cosmetic, never fails init
        print(f"kunglao-init: WARN statusline registration failed ({exc})",
              file=sys.stderr)
        return {"ok": False, "error": str(exc)}
    # stderr only: stdout is the machine channel — a pending exit-8 run
    # must emit parseable JSON alone (the 455 contract), and this step runs BEFORE the
    # intake, so any stdout line here would corrupt that contract.
    if res.get("ok"):
        print(f"kunglao-init: statusline registered -> {res.get('command')}",
              file=sys.stderr)
    else:
        print(f"kunglao-init: WARN statusline registration self-check "
              f"failed ({res.get('target')})", file=sys.stderr)
    return res


def deploy_hooks(ws: Path, hooks_json: Path | None) -> dict:
    """Idempotent hook deployment (E-init.2). Target: the --hooks-json copy, or <ws>/.claude/settings.json (if present).

    HOME is never a deployment target by default — if neither exists,
    skip with an explanation.

    #445: construction comes from hook_activation.build_hook_entry (the
    canonical entry's single construction source) and every write is
    followed by the canonical post-write self-check (layer vs fire layers /
    coverage / command shape). Mismatch lands in the report as
    selfcheck.ok=False and maps to RC_HOOK_WIRING via hook_deploy_rc —
    init FAIL, not a WARN.
    """
    # #752 D4+: the hooks dir is DERIVED from the executing install
    # (durable ~/.claude/skills/<name>/ co-installs resolve to themselves;
    # ephemeral checkouts/worktrees fall back to the production install) —
    # previously this stamped its own module location into BOTH the written
    # commands and the checker variable, the self-certifying loop of #752.
    # #783 default-flip: init materializes the deployment manifest (hooks +
    # agents + scaffold closure, WITH the #783 T5 digest carrier) BEFORE any
    # registration, so bootstrap_observability's register_hooks hits the
    # phase-2 resolve_deployment inversion and the workspace becomes
    # self-contained (uv project = workspace). --no-hooks never reaches this
    # function (deploy_env routes it away) — the opt-out face is unchanged.
    deployed_manifest = hook_activation.deploy_workspace_copy(ws)
    # once the manifest is materialized, the workspace copies ARE the
    # runtime — register against <ws>/.claude/hooks with the workspace env
    # project, and self-check with deployed_project=ws. Using the canonical
    # install here wrote global-rooted commands that only the later
    # bootstrap re-registration repaired.
    hook_dir = ws / ".claude" / "hooks"
    if hooks_json is not None:
        target = Path(hooks_json).resolve()
        layer = "operator-declared"  # the operator named the file explicitly
    else:
        target = ws / ".claude" / "settings.json"
        layer = "project"
        if not target.exists():
            return {"deployed": False, "target": None,
                    "reason": "no <workspace>/.claude/settings.json (HOME settings never written)"}
    added = _patch_settings(target, hook_dir, project=ws)
    selfcheck = hook_activation.selfcheck_registration(
        target, expected_files=HOOK_FILES,
        workspace=ws, layer=layer,
        deployed_project=ws)  # workspace-rooted shape is the truth
    return {"deployed": True, "target": str(target), "added": added,
            "selfcheck": selfcheck,
            "deployed_manifest": {
                "entries": deployed_manifest["entries"],
                "digest": deployed_manifest["digest"],
            }}


def _deploy_agents(ws: Path) -> list[dict]:
    """#478 L2: copy CORE_AGENTS repo -> <ws>/.claude/agents/, sha256-guarded.

    Idempotent: target hash == source hash -> unchanged; differs -> update
    (the repo source is the truth); absent -> create. Returns the manifest
    component entries. Copy failures raise (OSError) — the caller maps to
    RC_ERROR (fail fast, never a half-deployed agents dir).
    """
    comps: list[dict] = []
    dst_dir = ws / ".claude" / "agents"
    dst_dir.mkdir(parents=True, exist_ok=True)
    for name in CORE_AGENTS:
        src = AGENTS_SRC / name
        if not src.is_file():
            raise RuntimeError(
                f"#478 L2: core agent source missing: {src} "
                f"(repo layout defect — agents/ must carry {CORE_AGENTS})")
        dst = dst_dir / name
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        status = "unchanged"
        if not dst.exists() or hashlib.sha256(dst.read_bytes()).hexdigest() != digest:
            atomic_write(dst, src.read_text(encoding="utf-8"))
            status = "deployed"
        comps.append({
            "name": f"agent:{name.removesuffix('.md')}",
            "path": f".claude/agents/{name}",
            "sha256": digest,
            "status": status,
        })
    return comps


def _deploy_skills(ws: Path, skills: list[str] | None) -> dict:
    """#478 L4: pure opt-in skill deployment (`--builtin-skills a,b`).

    Copies <repo>/skills/<name>/ -> <ws>/.claude/skills/<name>/ recursively.
    No flag -> nothing installed. Unknown name -> ValueError (caller maps
    to RC_ERROR with the valid-names list — fail fast on typo'd flags).
    #25 D2: renamed to the builtin spelling — the bare skills name read as
    "deploy any skills" and collided with the global-skill semantic; this
    flag accepts kunglao-BUILT-IN names only (no compat alias, owner
    ruling 2026-09-01).
    Returns the manifest component entry.
    """
    dst_root = ws / ".claude" / "skills"
    if not skills:
        return {"name": "skills", "path": ".claude/skills/",
                "status": "none", "detail": "opt-in (--builtin-skills a,b)"}
    valid = sorted(d.name for d in SKILLS_SRC.iterdir() if d.is_dir())
    unknown = [s for s in skills if s not in valid]
    if unknown:
        raise ValueError(
            f"unknown --builtin-skills name(s): {', '.join(unknown)} "
            f"(available: {', '.join(valid)})")
    # HIGH-2: the framework skill package now deploys to
    # <ws>/.claude/skills/kunglao-agent as part of the deployment manifest.
    # The L4 opt-in copy rmtree's its target first, so accepting this name
    # would DELETE the deployed package (router SKILL.md + per-command
    # skills) and replace it with the bare skills/kunglao-agent source.
    framework_name = "kunglao-agent"
    if framework_name in skills:
        raise ValueError(
            f"--builtin-skills {framework_name} is not allowed: the "
            f"framework skill package is deployed by the deployment "
            f"manifest (issue #1002); the opt-in flag only copies the "
            f"per-command skills ("
            f"{', '.join(s for s in valid if s != framework_name)})")
    for name in skills:
        src = SKILLS_SRC / name
        dst = dst_root / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
    return {"name": "skills", "path": ".claude/skills/",
            "status": f"deployed({','.join(skills)})"}


def _record_mcp(ws: Path, project_type: str) -> list[dict]:
    """#478 L3: probe MCP supply via the SINGLE enumeration
    (mcp_probe.registered_names / check_mcp — reused, never copied) and
    RECORD the state. Registration is NEVER executed by init: the manifest
    register commands carry <path>/<ida-url> placeholders only a human can
    fill, and a broken auto-registration would shadow a working user-level
    one (the exact hazard the empty-scaffold rule avoids). Interactive
    consent (auto-register / custom path / skip) is #451's channel.
    Degradation is WARN: recorded in the manifest + named on stderr —
    never silent, never a FAIL RC (#474: registered != usable).

    #478 review MEDIUM-1: ws must be passed explicitly — `Path(".")` made
    the workspace-level .mcp.json lookup depend on process cwd (workspace
    registrations were missed whenever init ran from another directory).
    """
    comps: list[dict] = []
    for check in mcp_probe.check_mcp(ws, project_type):
        if check.status == "PASS":
            comps.append({"name": f"mcp:{check.name}", "status": "pass",
                          "detail": check.detail})
            continue
        comps.append({
            "name": f"mcp:{check.name}", "status": "manual",
            "tier": check.tier,
            "detail": f"not registered — register: {check.fix}",
        })
        print(f"kunglao-init: mcp {check.tier}-missing {check.name} — "
              f"manual registration recorded in {ENV_MANIFEST} "
              f"(fix: {check.fix})", file=sys.stderr)
    return comps


def deploy_env(ws: Path, project_type: str, hooks_json: Path | None = None,
               no_hooks: bool = False, skills: list[str] | None = None,
               plugin_mode: bool = False,
               host_exec_protection: str | None = None) -> dict:
    """#478: the workspace engineering-environment layer — L1 hooks /
    L2 subagents / L3 MCP record / L4 skills + the env-manifest ledger.

    Uniform contract per component: 落位 + probe 验证 + 登记 env manifest +
    降级明示. Returns a report {"hook_report", "manifest"}; hook failures
    surface through hook_report (the #445 RC_HOOK_WIRING channel — deploy
    failure is hook-wiring failure, no new RC). plugin_mode=True is the
    #364 seam: a plugin's hooks.json declares L1/L2, so init skips them
    (behavior locked by test; no plugin form implemented here).
    """
    components: list[dict] = []
    hook_report: dict = {"deployed": False,
                         "reason": "--no-hooks (explicit opt-out)"}
    if plugin_mode:
        # #364 seam: L1/L2 belong to the plugin declaration — skipped.
        hook_report = {"deployed": False,
                       "reason": "plugin_mode (#364 seam: hooks.json owns L1/L2)"}
        components.append({"name": "hooks", "status": "skipped",
                           "detail": hook_report["reason"]})
        components.append({"name": "agents", "status": "skipped",
                           "detail": hook_report["reason"]})
    elif no_hooks:
        components.append({"name": "hooks", "status": "skipped",
                           "detail": "--no-hooks (explicit opt-out)"})
        components.extend(_deploy_agents(ws))
    else:
        # L1: create-then-deploy — the #478 deadlock fix. The scaffold
        # never created .claude/, deploy_hooks required it to exist, so the
        # default path ALWAYS skipped. Absence is no longer a legal default:
        # create the minimal file, then deploy through the #445 canonical
        # path (construction + self-check unchanged).
        settings = ws / ".claude" / "settings.json"
        if hooks_json is None and not settings.exists():
            settings.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(settings, json.dumps({"hooks": {}}, indent=2))
        hook_report = deploy_hooks(ws, hooks_json)
        if hook_report.get("deployed"):
            components.append({
                "name": "hooks", "path": ".claude/settings.json",
                "sha256": hashlib.sha256(
                    Path(hook_report["target"]).read_bytes()).hexdigest(),
                "status": "deployed",
                "detail": f"selfcheck ok={hook_report['selfcheck'].get('ok')}",
            })
        else:
            components.append({"name": "hooks", "status": "skipped",
                               "detail": hook_report.get("reason", "?")})
        components.extend(_deploy_agents(ws))
    components.extend(_record_mcp(ws, project_type))
    # #728: web setup handler — idempotent docker-default channel write
    if project_type == "web":
        _setup_web_env(ws)
    try:
        components.append(_deploy_skills(ws, skills))
    except ValueError as exc:
        # fail fast AFTER recording the rest — but the run is RC_ERROR; the
        # caller re-raises via the report.
        return {"hook_report": hook_report, "manifest": None,
                "skills_error": str(exc)}
    manifest = {
        "generated": utc_now(),
        "project_type": project_type,
        "components": components,
    }
    if host_exec_protection is not None:
        # #919: the operator's ask answer lands in the ledger so upgrade /
        # env surfaces respect the declared posture instead of re-asking or
        # assuming.
        manifest["host_exec_protection"] = host_exec_protection
    atomic_write(ws / ENV_MANIFEST,
                 yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True))
    return {"hook_report": hook_report, "manifest": manifest,
            "skills_error": None}


def backup_register(path: Path) -> Path:
    """Back up claim-register before a --force rebuild (E-init.4): claim-register.yaml.bak-<ts>."""
    ts = utc_now().replace(":", "-")
    backup = path.with_name(f"{path.name}.bak-{ts}")
    shutil.copy2(path, backup)
    return backup


def install_git_hooks(ws: Path, home: Path | None = None) -> tuple[bool, str]:
    """#367: install the review-gate pre-commit hook with install-time stamping.

    Copies the tracked template (.claude/git-hooks/pre-commit) to
    <ws>/.git/hooks/pre-commit, substituting two install-time placeholders:
      - the installer's $HOME/.claude/kunglao-review.key (resolved ONCE,
        here — by the human running the installer) for the
        __KUNGLAO_REVIEW_KEY__ placeholder;
      - this script's skill root (_SCRIPT_DIR.parent) for the
        __KUNGLAO_SKILL_ROOT__ placeholder — #389: the gate runs via
        `uv run --project <skill_root>`, which removes both the bare-python
        2.x hazard and the $repo/scripts/ dependency (the workspace is not
        the skill repo).
    The stamped paths are literals in the installed hook: commit-time
    HOME/USERPROFILE redirection cannot alter them (#147 anti-forgery
    preserved). Fail-closed: if the key is absent the hook is still
    installed (its placeholder-residue/missing-key branches block commits
    until a key exists); the human is guided to review_gate.py key-init.

    Returns (installed, message).
    """
    git_dir = ws / ".git"
    if not git_dir.is_dir():
        return False, (f"no git repository at {ws} — --install-git-hooks "
                       "needs .git/hooks/ to install into")
    if not REVIEW_HOOK_TEMPLATE.is_file():
        return False, f"template missing: {REVIEW_HOOK_TEMPLATE}"
    home = Path(home) if home is not None else Path.home()
    key_path = (home / ".claude" / REVIEW_KEY_NAME).resolve()
    skill_root = _SCRIPT_DIR.parent.resolve()
    text = REVIEW_HOOK_TEMPLATE.read_text(encoding="utf-8")
    for placeholder in (REVIEW_KEY_PLACEHOLDER, SKILL_ROOT_PLACEHOLDER):
        if placeholder not in text:
            return False, (f"template carries no {placeholder} "
                           "placeholder — refusing to install an unstampable hook")
    # The comparison guards use the placeholder BOTH sides: replace only the
    # ASSIGNMENTS (right side of key=... / skill_root=...), never the
    # [ "$key" = ... ] / [ "$skill_root" = ... ] literals — replacing all
    # occurrences would neuter the installed copy's own unstamped-hook
    # fail-closed branches into tautologies.
    stamped = re.sub(
        rf'key="{REVIEW_KEY_PLACEHOLDER}"',
        f'key="{key_path.as_posix()}"',
        text, count=1)
    stamped = re.sub(
        rf'skill_root="{SKILL_ROOT_PLACEHOLDER}"',
        f'skill_root="{skill_root.as_posix()}"',
        stamped, count=1)
    if REVIEW_KEY_PLACEHOLDER in re.search(
            r'key="[^"\n]*"', stamped).group(0):
        return False, "internal error: key stamp failed (placeholder not replaced)"
    if SKILL_ROOT_PLACEHOLDER in re.search(
            r'skill_root="[^"\n]*"', stamped).group(0):
        return False, "internal error: skill-root stamp failed (placeholder not replaced)"
    target = git_dir / "hooks" / "pre-commit"
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(target, stamped)
    target.chmod(0o755)
    msg = (f"review-gate pre-commit installed -> {target} "
           f"(skill root stamped: {skill_root.as_posix()}; "
           f"key path stamped: {key_path.as_posix()})")
    if not key_path.is_file():
        msg += (f"; key ABSENT — create it (human-run): "
                f"uv run --project {skill_root.as_posix()} "
                f"{skill_root.as_posix()}/scripts/review_gate.py key-init "
                f"{key_path.as_posix()}")
    return True, msg


def _provision_learning_seal(ws: Path) -> int:
    """Provision/arms the learning-channel seal for this host
    (RC_OK = armed, RC_ERROR = refused). Idempotent: an existing valid
    key is kept, never rotated; a short or unreadable key file is
    refused loudly with the by-hand repair path — never auto-replaced.
    A genuine provisioning failure (unwritable key directory, chmod
    that cannot harden) refuses the init BEFORE scaffold, mirroring the
    toolchain gate's verify-first symmetry. The key material never
    reaches stdout, stderr, or the event ledger — the receipt names the
    key path and a short sha256 id only."""
    try:
        from rlvr.learning_seal import provision
    except Exception as exc:  # noqa: BLE001 — a broken skill install is
        # an environment fault: refuse loudly, never scaffold unarmed.
        print(f"kunglao-init: REFUSE — learning-seal module "
              f"unimportable ({type(exc).__name__}: {exc}); the learning "
              f"channel must not initialize unarmed", file=sys.stderr)
        return RC_ERROR
    st = provision()
    if st.get("armed"):
        line = (f"kunglao-init: learning seal ARMED "
                f"(key path: {st['path']}")
        if st.get("key_id"):
            line += f", key id: sha256:{st['key_id']}"
        # stderr, never stdout: the pending-decision channel (exit 8)
        # owns a PURE-JSON stdout contract, and this receipt prints
        # before any pending point.
        print(line + ("; " + st["note"] if st.get("note")
                      else "") + ")", file=sys.stderr)
        try:
            kunglao_log.emit(ws, actor="init", action="dispatch",
                             detail="learning seal provisioned/armed "
                                    f"({st.get('note') or 'key created'})")
        except Exception as exc:  # noqa: BLE001 — telemetry never deadlocks init
            kunglao_log.warn("init.seal_emit",
                             f"{type(exc).__name__}: {exc}")
        return RC_OK
    print("kunglao-init: REFUSE — learning-seal provisioning failed: "
          f"{st.get('note') or 'channel not armed'} (key path: "
          f"{st.get('path')}); repair the key by hand, then re-run "
          "kunglao-init", file=sys.stderr)
    return RC_ERROR


def resume(ws: Path, text: str) -> int:
    """Phase 1 resume mode: no drift → exit 0; drift → stderr WARNING, still exit 0."""
    recorded = extract_hash(text)
    current = compute_state_hash(ws)
    if recorded and current != recorded:
        print(f"kunglao-init: WARNING state drift detected (recorded {recorded}, computed {current}) — external edits present",
              file=sys.stderr)
    print(f"kunglao-init: resume — {ws} already initialized")
    return 0


# #461: heartbeat bootstrap — the init success path arms the observer spine
# itself (--wire-up + --heartbeat-on), so "init 后自活" is file state rather
# than the SKILL.md Phase-1 manual 6-step chain the orchestrator forgets
# (2026-08-18 field report: worker dispatched, monitoring/heartbeat/events
# all absent). Idempotent: register_hooks merges by command basename
# (replace, never stack); heartbeat_register rewrites fresh timestamps while
# preserving a proven loop_registered marker.
def bootstrap_observability(ws: Path, hooks_json: Path | None = None,
                            no_hooks: bool = False,
                            plugin_mode: bool = False) -> int:
    """#461: LAST step of every init exit-0 path (fresh initialize / resume
    / legacy type-upgrade). Wire the full hook registry through THE #445
    canonical registration entry and register the heartbeat.

    Skip semantics:
      - no_hooks / plugin_mode: the engineering layer is explicitly opted
        out — skip both (#478 pin: --no-hooks must not even create
        .claude/settings.json);
      - hooks_json given: the operator owns the hook target file — skip the
        wire-up (never write a file the operator did not name), still
        register the heartbeat (workspace monitoring state, not a hook
        entry).

    Wiring failures surface through the #445 channel (RC_HOOK_WIRING —
    init FAIL, never a WARN). The heartbeat registers with
    loop_registered=false: init alone never fakes cron registration;
    heartbeat_loop_prompt.py --verify is the HARD acceptance check.
    """
    if no_hooks or plugin_mode:
        print("kunglao-init: heartbeat bootstrap skipped — engineering layer "
              "opted out (--no-hooks / plugin seam)")
        return RC_OK
    if hooks_json is None:
        try:
            n = hook_activation.register_hooks(workspace=ws)
        except hook_activation.HookWiringSelfcheckError as exc:
            print(f"kunglao-init: hooks selfcheck FAILED — {exc}", file=sys.stderr)
            return RC_HOOK_WIRING
        print(f"kunglao-init: hooks wired ({n} entries, canonical "
              f"registration + selfcheck PASS bootstrap)")
    else:
        print("kunglao-init: full wire-up skipped — operator owns the hook "
              "target (--hooks-json)")
    from heartbeat import heartbeat_register
    heartbeat_register(ws)
    emit_activation_handoff(ws)
    return RC_OK


def emit_activation_handoff(ws) -> int:
    """#593+#598 机械交接, reworked by #754 (both red lines PRESERVED):

    #754 precise semantics of the red line: "init 不伪造 loop_registered"
    forbids init from touching runs/.heartbeat.json tick evidence — the
    marker's definition (#461) is "the /loop prompt BODY really executed".
    Writing the DURABLE SCHEDULER REGISTRY (<ws>/.claude/
    scheduled_tasks.json via loop_scheduler.upsert_durable_loop) is a
    different artifact entirely: it is Claude Code's own resume source for
    durable schedules (#616 — session-only CronCreate dies with the process)
    and carries no tick evidence. So init now:

      1. upserts the durable schedule itself (no human CronCreate wait — the
         2026-08-27 adjudication: users who don't know the heartbeat
         machinery never reach a printed hint);
      2. still emits the real /loop prompt body (via the emitter) for
         transparency + the verify/activate commands;
      3. prints the 7-day Claude Code expiry cap note.

    loop_registered stays FALSE until the scheduled prompt's first real
    execution; heartbeat_loop_prompt.py --verify remains the acceptance
    check. Hooks stay dormant until orchestrator Phase 0.
    """
    try:
        from loop_scheduler import upsert_durable_loop
        upsert_durable_loop(ws)
    except Exception as exc:  # scheduler write failure must not fail init,
        # but it must be LOUD — a silent gap here would reopen the #754
        # "cron never existed yet gate passed" blind spot downstream.
        print(f"kunglao-init: durable /loop registration FAILED ({exc}) — "
              f"register manually: python "
              f"{Path(__file__).resolve().with_name('loop_scheduler.py')} "
              f"{ws}", file=sys.stderr)
    try:
        from heartbeat_loop_prompt import build_prompt
        prompt = build_prompt(str(ws))
        print("kunglao-init: durable /loop registered above — prompt body "
              "(for reference / manual recreation):")
        print("---- /loop prompt body ----")
        print(prompt)
        print("---- end prompt body ----")
    except Exception as exc:  # emitter failure must not fail init
        print(f"kunglao-init: /loop prompt emitter unavailable ({exc}) — "
              "run heartbeat_loop_prompt.py manually", file=sys.stderr)
    ha = Path(__file__).resolve().with_name("hook_activation.py")
    ls = Path(__file__).resolve().with_name("loop_scheduler.py")
    print("kunglao-init: next steps (mechanical, copy-paste):")
    print(f"  1. first tick  : the registered schedule fires within one "
          "interval; after TWO consecutive ticks accept it:")
    print(f"                   python heartbeat_loop_prompt.py {ws} --verify")
    print(f"  2. arm hooks   : python {ha} {ws} --tier advisory "
          "(or --set-active dispatch_gate,worker_pulse) — hooks stay "
          "dormant until this Phase-0 arm (default-inactive)")
    print(f"  3. re-register : python {ls} {ws} (idempotent; also run at "
          "any analysis entry — or just re-run init) when the 7-day "
          "Claude Code durable-schedule cap expires")
    print("kunglao-init: heartbeat registered (runs/.heartbeat.json); "
          "durable /loop schedule registered (.claude/scheduled_tasks.json) "
          "— loop_registered flips true on the schedule's FIRST real "
          "execution, then accept with two ticks + --verify")
    print("kunglao-init: NOTE (#415) the durable cron takes effect from the "
          "NEXT Claude Code session start — until then the session re-arm "
          "chain (hook_activation --heartbeat-on / heartbeat_tick) is the "
          "tick source; a quiet gap right after registration is deploy-day "
          "shape, not a dead cron (heartbeat_tick.py --reset-continuity "
          "re-arms a verified fresh deploy)")
    return RC_OK


# #473: task-oracle skeleton — the completion-gate power line. Content is
# deliberately structural (no analysis, no task invention): task_text carries
# a backfill marker the orchestrator's Phase 1 replaces with the user's
# verbatim task; open_items/deferrals start empty; registered_ts proves the
# file is non-empty on disk.
ORACLE_BACKFILL_MARKER = "pending-user-input-backfill"

ORACLE_FILE = "task-oracle.yaml"


def write_task_oracle_skeleton(ws: Path,
                               task_text: str | None = None) -> bool:
    """#473: write the workspace task-oracle.yaml skeleton. Returns True when
    written; an existing non-empty oracle is never clobbered (Phase-0
    backfill survives re-inits); empty/corrupt remnants are replaced.
    `task_text` pre-fills the verbatim goal when the init interview already
    collected it (task_spec.yaml goal_verbatim) — the completion gate then
    judges a real anchor from the first tick instead of the backfill
    marker; None keeps the marker (the orchestrator backfills at Phase 1)."""
    target = ws / ORACLE_FILE
    if target.exists() and target.read_text(encoding="utf-8").strip():
        return False
    if task_text and str(task_text).strip():
        task_line = f"task_text: {json.dumps(str(task_text), ensure_ascii=False)}\n"
        backfill_note = (
            "# task_text came from the init intake (task_spec.yaml\n"
            "# goal_verbatim); the orchestrator restates it at the delivery\n"
            "# receipt.\n")
    else:
        task_line = f"task_text: {ORACLE_BACKFILL_MARKER}\n"
        backfill_note = (
            "# Skeleton written by kunglao-init; the orchestrator backfills\n"
            "# task_text with the user's verbatim task at Phase 1 (SKILL.md)\n"
            "# before the first dispatch.\n")
    text = (
        "# task-oracle.yaml — pre-registered completion anchor (#55, #473).\n"
        + backfill_note
        + task_line
        + "open_items: []\n"
        "deferrals: []\n"
        "adjudication:\n"
        "  stop_hook_active:\n"
        "    second_stop: false\n"
        "    last_decision: \"\"\n"
        "    last_decision_at: \"\"\n"
        f"registered_ts: {utc_now()}\n"
    )
    atomic_write(target, text)
    return True


def initialize(ws: Path, hooks_json: Path | None,
                project_type: str | None = None, no_mcp: bool = False,
                created: "Collection[Path] | None" = None,
                target: str | None = None,
                target_object: str | None = None,
                no_hooks: bool = False,
                skills: "list[str] | None" = None,
                plugin_mode: bool = False,
                host_exec_protection: str | None = None,
                lane: str | None = None) -> int:
    """Phase 2 fresh initialization + Phase 3 idempotency verify.

    Returns the exit code (0 success / RC_FATAL_VERIFY verify-failure).
    `created` is the scaffold manifest produced by scaffold() — the caller
    (run) keeps it in its own frame so a mid-init failure (template defect)
    can clean up exactly this run's artifacts; pre-existing content is never
    in the manifest and therefore never deleted (L2, #414).

    Issue 208: lane=malware/None keeps every step byte-identical; a
    non-malware lane skips the sample-only probes (memory gate) and renders
    its own material block + seeds.
    """
    _is_malware_lane = lane is None or lane == lane_spec.DEFAULT_LEGACY
    if created is None:
        created = scaffold(ws)
    if ensure_agent_teams_state(ws):
        print(f"kunglao-init: analysis_state {AGENT_TEAMS_STATE_LINE}")
    # #455: sample identity follows the ALIGNED target (never sorted-first)
    sample, sample_sha = detect_sample(ws, target)
    if target_object:
        write_state_line(ws, "analysis_target_object", target_object)

    # issue 215: the memory gate runs as a PROBE right after target
    # alignment — its verdict (jadx-ok / targeted-jadx / smali-only /
    # refuse / unavailable) lands in the env facts, so formal analysis reads
    # the decompile-provider budget state instead of discovering it by
    # thrashing the host. Issue 208: it is a SAMPLE probe — a non-malware
    # lane has no sample to budget for.
    if _is_malware_lane:
        mem_gate = record_mem_gate_verdict(ws, project_type, target)
        if mem_gate is not None:
            _mg_note = f" ({mem_gate['reason']})" if mem_gate.get("reason") else ""
            print(f"kunglao-init: mem-gate verdict={mem_gate['verdict']}{_mg_note}")

    # #304: write the resolved project type
    write_project_type(ws, project_type)
    print(f"kunglao-init: project_type={project_type}")
    if not _is_malware_lane:
        # the lane is the material contract — recorded on the state line so
        # a cold start reads it without parsing task_spec.yaml
        write_state_line(ws, "lane", lane)
        print(f"kunglao-init: lane={lane}")

    # Write CLAUDE.md from type-specific template (idempotent: skip if exists)
    write_claudemd(ws, sample, sample_sha, project_type=project_type,
                   lane=lane, deployed=not (no_hooks or plugin_mode))
    # #536: stamp CLAUDE.md with the template version (post-render so the
    # golden render contract stays byte-identical; idempotent refresh also
    # upgrades a behind workspace on --force re-init). The register and
    # facts/_INDEX.md carry the stamp from their creation text above.
    stamped = template_version.stamp_workspace(ws)
    if stamped:
        print(f"kunglao-init: template_version stamped {stamped}")
    # #316: workspace .mcp.json MCP supply scaffold (idempotent; --no-mcp skips)
    if no_mcp:
        print("kunglao-init: .mcp.json skipped (--no-mcp)")
    else:
        outcome = scaffold_mcp(ws)
        if outcome == "created":
            print("kunglao-init: .mcp.json created (MCP supply scaffold)")
        else:
            print("kunglao-init: .mcp.json skipped (exists — idempotent, not overwritten)")
    draft = claim_register_text(sample, sample_sha, state_hash="", project_type=project_type, lane=lane)
    digest = compute_state_hash(ws, register_text=draft)
    reg = ws / "claim-register.yaml"
    atomic_write(reg, claim_register_text(sample, sample_sha, state_hash=digest, project_type=project_type, lane=lane))
    # #625: dedicated state file is the PRIMARY completeness truth (YAML
    # comment stays as legacy fallback) — a YAML rewrite can no longer drop it.
    write_init_marker(ws, state_hash=digest, project_type=project_type,
                      seed_count=reg.read_text(encoding="utf-8").count("id: C-"))

    written = reg.read_text(encoding="utf-8")
    seed_count = written.count("id: C-")
    if MARKER not in written or seed_count < SEED_MIN:
        print("kunglao-init: FATAL verify failed — marker or seeds missing after init", file=sys.stderr)
        return RC_FATAL_VERIFY
    # #478 deploy_env: the engineering-environment layer (hooks/agents/
    # mcp-record/skills + env-manifest ledger). Hook failures keep the #445
    # channel (RC_HOOK_WIRING); agents/skills copy failures are RC_ERROR.
    env_report = deploy_env(ws, project_type, hooks_json=hooks_json,
                            no_hooks=no_hooks, skills=skills,
                            plugin_mode=plugin_mode,
                            host_exec_protection=host_exec_protection)
    if env_report.get("skills_error"):
        print(f"kunglao-init: ERROR {env_report['skills_error']}", file=sys.stderr)
        return RC_ERROR
    hook_report = env_report["hook_report"]
    rc = hook_deploy_rc(hook_report)  # #445: self-check mismatch FAILs init
    if rc != RC_OK:
        print(f"kunglao-init: hooks selfcheck FAILED — "
              f"{hook_report.get('selfcheck', {}).get('mismatches')}", file=sys.stderr)
        return rc

    # #473 gate power-on: register the task-oracle skeleton. The closing gate
    # chain (completion_gate -> premature_termination_detect) is dead without
    # a workspace oracle — nobody registered one. Init has no user task text,
    # so this writes the STRUCTURE (pending-user-input marker + empty ledgers
    # + registered_ts); the orchestrator backfills task_text at Phase 1
    # (SKILL.md). Idempotent: a pre-existing oracle is never clobbered, and
    # the file is deliberately OUTSIDE the state-hash inputs (it is a
    # workspace artifact, not scaffold state).
    # The verbatim goal is always present here: the structural anchor intake
    # above refuses the scaffold while any answer is missing, so the
    # registered oracle opens with the real completion anchor.
    _goal = oracle_anchors.load(ws).get("goal_verbatim")
    oracle_written = write_task_oracle_skeleton(
        ws, task_text=_goal if isinstance(_goal, str)
        and bool(_goal.strip()) else None)
    if oracle_written:
        print("kunglao-init: task-oracle.yaml registered "
              "(task_text pre-filled from the intake goal)")

    # growth loop: produce + validate the oracle client BEFORE the case
    # arming — the arming gate. A workspace without a registered client
    # starves the cadence at client_not_registered (every armed case
    # pends forever, the reward channel never produces a verdict), so
    # init emits the scaffold instrument and the runner's own faces
    # (load_client + probe_quality_gate) validate it before a single
    # case is armed. Fail-open WARN: a refused client is loud and the
    # arming stays shut (cases a dead instrument cannot run are never
    # armed).
    _client_validated = True
    try:
        from oracle_client_producer import produce_and_arm as _produce_arm
        _pc = _produce_arm(ws)
        _client_validated = bool(_pc["client"].get("validated"))
        if _client_validated:
            _arm_note = (_pc.get("arm") or {}).get("message") or ""
            if _arm_note:
                print(f"kunglao-init: oracle client produced + "
                      f"{_arm_note} (growth loop)")
            else:
                print("kunglao-init: oracle client produced+validated "
                      "(growth loop)")
        else:
            print(f"kunglao-init: WARN oracle client refused: "
                  f"{_pc['client'].get('refusal')} — case arming stayed "
                  f"shut (fail-closed)", file=sys.stderr, flush=True)
    except Exception as _pc_exc:  # noqa: BLE001 — fail-open WARN
        _client_validated = False
        print(f"kunglao-init: WARN oracle client production failed "
              f"({_pc_exc!r}) — case arming stayed shut (fail-closed)",
              file=sys.stderr, flush=True)

    # #773 W1: the reward source — compile the intake anchors into armed
    # oracle cases (one per primary question). Without armed cases the
    # case posteriors never move (the live-workspace forensics: "no
    # armed oracle cases — case posteriors never move") and the RL loop
    # is decorative. GATED on the produced client: a refused instrument
    # arms nothing. Fail-open WARN: an unexpected compile failure is
    # loud here and the liveness gate (devkit) catches the gap at the
    # release tier; the anchors-blank refusal already happened above.
    if _client_validated:
        try:
            from arm_oracle_cases import arm as _arm_cases
            _arm_rc, _arm_msg = _arm_cases(ws)
            if _arm_rc == 0:
                print(f"kunglao-init: {_arm_msg} (#773 W1)")
            else:
                print(f"kunglao-init: WARN oracle-case arming declined: "
                      f"{_arm_msg}", file=sys.stderr, flush=True)
        except Exception as _arm_exc:  # noqa: BLE001 — fail-open WARN
            print(f"kunglao-init: WARN oracle-case arming failed "
                  f"({_arm_exc!r})", file=sys.stderr, flush=True)

    # #412: the exit message lists what init did (scaffold + env + type) and
    # does NOT summarize sample content (no sample= in the output).
    print(f"kunglao-init: initialized {ws} (scaffold={seed_count} structural seeds project_type={project_type})")
    print(f"kunglao-init: state_hash={digest}")
    if hook_report["deployed"]:
        print(f"kunglao-init: hooks -> {hook_report['target']} ({hook_report['added']} entries, idempotent)")
        # #454: wiring != activation — wired hooks are DORMANT by design
        # (v1.9.7 default-inactive: no .hook_state.json -> hooks sleep). The
        # wired line must never read as armed: activation is orchestrator-
        # owned (Phase 0) and short-lived (TTL renewed by --renew).
        print(f"kunglao-init: hooks wired but dormant - activation is "
              f"orchestrator-owned (Phase 0, hook_activation.py --tier/--set-active) "
              f"with a {HOOK_TTL_MINUTES}-min TTL renewed by --renew; "
              f"no .hook_state.json -> hooks sleep")
    else:
        print(f"kunglao-init: hooks skipped — {hook_report['reason']}")  # reachable ONLY via --no-hooks / plugin seam (#478)

    # #461: heartbeat bootstrap — LAST step of the init success path: the
    # observer spine must be armed by init itself (exit 0 only with the
    # heartbeat file on disk and the full registry wired), never left to
    # the SKILL.md Phase-1 manual chain.
    rc = bootstrap_observability(ws, hooks_json=hooks_json, no_hooks=no_hooks,
                                 plugin_mode=plugin_mode)
    if rc != RC_OK:
        return rc
    # #753 B3 — same activation hint as upgrade's success path: the skill
    # package scaffold just landed; Claude Code only sees it after a reload.
    print("kunglao-init: skill package installed — run /reload-plugins in "
          "Claude Code to activate")
    return RC_OK


def run(ws: Path | None, force: bool = False, hooks_json: Path | None = None,
        profile_root: Path | None = None,
        project_type: str | None = None,
        skip_toolchain: bool = False, no_mcp: bool = False,
        install_git_hooks_flag: bool = False,
        assume_yes: bool = False,
        target: str | None = None,
        answers: dict[str, str] | None = None,
        host_exec_protection_flag: str | None = None,
        no_hooks: bool = False,
        skills: list[str] | None = None,
        plugin_mode: bool = False,
        lane: str | None = None) -> int:
    """State-machine entry (#304 amended flow, comment 304-5289955958;
    #455 target alignment as intake step 0):

    Phase 0 environment guard → workspace resolution (missing → pending
    `workspace` decision, exit 8 — the zero-arg interaction order is
    defined, never a bare argparse error) → re-init check (resume; if
    project_type is missing, upgrade by writing it then exit 0, F1) →
    no-sample friendly prompt → **target alignment** (multi-file /
    container / undecided type → structured pending list, exit 8, zero
    scaffold; a sniff hint is context only, never adopted) →
    **toolchain.check preflight** (HARD FAIL → #408 ask-then-install ONLY
    under --assume-yes — stdin is not a user channel (#455); the headless
    refusal with per-item install guidance + cleanup is the default) →
    only on PASS: scaffold + [initialized] marker + project_type.

    #362: template render defects (unfilled {{placeholder}}) surface as a
    clear stderr message + exit RC_ERROR — never a silent partial CLAUDE.md.

    #367: --install-git-hooks installs the review-gate pre-commit hook with
    install-time key-path stamping; it runs on EVERY exit path after the
    flag guard (resume and fresh alike — hook install is orthogonal to
    scaffolding). Install failure (non-git workspace) is a HARD refuse.

    #408: --assume-yes consents to every ask-then-install prompt (CI/headless).
    Non-interactive stdin without it declines by default (no silent install).
    #411: the workspace-path shape gate runs immediately after path
    resolution, BEFORE the hook install and any scaffold write — a sample
    directory passed as the workspace is refused (exit RC_PATH_SHAPE) with
    guidance, and no file is ever written outside the workspace root.
    """
    guard_rc, guard_log = guard_agent_teams(profile_root)
    if guard_rc != 0:
        for line in guard_log:  # HARD REJECT guidance goes to stderr
            print(line, file=sys.stderr)
        return guard_rc
    # #534: every exit path of run() must produce a non-empty phase log +
    # a final init-report.json + a kunglao_log row. The wrap below uses
    # try/finally — the finally block writes the report regardless of
    # early-return / exception / success, so a crash mid-run leaves
    # evidence on disk for the operator to diagnose.
    phase_log: list[dict] = []
    overall = "PASS"
    final_rc: int = RC_ERROR  # default = generic error if we never set it

    # #455: stdout is the MACHINE channel (pending-decision JSON must be
    # parseable alone) — informational guard lines go to stderr.
    for line in guard_log:
        print(line, file=sys.stderr)

    # #455 intake step 0a — workspace resolution. A missing workspace is a
    # PENDING DECISION (defined interaction order), not an argparse error;
    # the --resolve answers may carry it on re-entry.
    answers = answers or {}
    if ws is None:
        ws_answer = answers.get("workspace")
        if not ws_answer:
            return emit_pending(None, [decision_pending.PendingDecision(
                decision_id="workspace",
                question="Workspace path (the directory that holds or will "
                         "hold bins/)?",
                kind=decision_pending.KIND_VALUE,
                options=(), default=None,
            )])
        ws = Path(ws_answer)
    ws = Path(ws).resolve()

    # #411: workspace-path shape gate — BEFORE any write (including hook
    # install). A sample directory passed as the workspace would place
    # .claude/ and every scaffold file INSIDE the sample dir; refuse with
    # guidance and write nothing. A valid workspace root (bins/ or
    # claim-register.yaml) or a creatable directory passes through.
    shape = workspace_shape(ws)
    if shape != "workspace" and shape != "creatable":
        return refuse_path_shape(ws, shape)

    # #411 invariant (E-init.5): no scaffold file — including .claude/ — may
    # be written outside the resolved workspace root. Fail fast on a defect
    # rather than polluting a sibling directory.
    _assert_workspace_boundary(ws)

    # 0.1.6 version-consistency gate — BEFORE any write (statusline, hooks,
    # scaffold): an initialized workspace stamped != the executing skill
    # version refuses re-entry (resume / anchor repair / type repair);
    # --force is the operator's explicit rebuild bypass.
    gate_rc = refuse_version_mismatch(ws, force=force)
    if gate_rc is not None:
        return gate_rc

    # STATUSLINE DEPLOYMENT IS THE FIRST STEP of init (issue 212 owner priority
    # update). Before the toolchain probe, before the anchor interview, so
    # the operator's success/failure signal exists before anything else.
    # --no-hooks / plugin_mode is the documented opt-out.
    if not no_hooks and not plugin_mode:
        deploy_statusline(ws)

    # #367: hook install first — it must also run for resume-mode workspaces
    if install_git_hooks_flag:
        installed, msg = install_git_hooks(ws)
        print(f"kunglao-init: {msg}")
        if not installed:
            return RC_ERROR

    reg = ws / "claim-register.yaml"
    if reg.exists() and not force:
        text = reg.read_text(encoding="utf-8")
        if MARKER in text:
            if is_init_complete(ws):
                # Anchor repair re-entry: the intake answers fill ONLY the
                # missing required fields — existing answers and all
                # analysis state are untouched. A bad method value fails
                # closed (never written); the analysis-entry gate keeps
                # refusing until every anchor is present.
                _repair = {k: answers[k] for k in oracle_anchors.FIELDS
                           if answers.get(k) is not None
                           and str(answers[k]).strip()}
                if _repair:
                    # An unreadable contract is NOT repairable in place:
                    # the merge would see an empty document and replace the
                    # whole intake record with the three anchors. Same
                    # posture as the upgrade backfill — refuse, name the
                    # full re-init, write nothing.
                    _view, _state = oracle_anchors.read_state(ws)
                    if _state == oracle_anchors.STATE_CORRUPT:
                        print("kunglao-init: ERROR anchor repair refused - "
                              + oracle_anchors.refusal_hint(
                                  oracle_anchors.missing(_view), _state),
                              file=sys.stderr)
                        return RC_ERROR
                    try:
                        oracle_anchors.validate_values(_repair)
                    except ValueError as exc:
                        print(f"kunglao-init: ERROR anchor repair refused: "
                              f"{exc}", file=sys.stderr)
                        return RC_ERROR
                    oracle_anchors.apply(ws, _repair)
                    _remaining = oracle_anchors.missing(
                        oracle_anchors.load(ws))
                    if _remaining:
                        print(f"kunglao-init: anchor repair applied but "
                              f"still missing: {', '.join(_remaining)} "
                              f"(analysis entry refuses until collected)",
                              file=sys.stderr)
                    else:
                        print("kunglao-init: anchor repair complete - "
                              "analysis entry re-run will pass the anchor "
                              "gate")
                # The resume path never reports success with blank anchors
                # either: the interview fires here too (the analysis-entry
                # refusal stays as the second line of defense).
                anchor_rc = _anchor_intake(ws, answers)
                if anchor_rc is not None:
                    return anchor_rc
                # #461: resume is also an exit-0 path — re-arm the observer
                # spine (idempotent bootstrap) before reporting resume.
                rc = bootstrap_observability(ws, hooks_json=hooks_json,
                                             no_hooks=no_hooks,
                                             plugin_mode=plugin_mode)
                if rc != RC_OK:
                    return rc
                # the seal provisioning is idempotent host state, not
                # workspace state: a re-run on an initialized workspace
                # keeps the channel armed (a deleted key re-provisions).
                seal_rc = _provision_learning_seal(ws)
                if seal_rc != RC_OK:
                    return seal_rc
                return resume(ws, text)
            # F1 (#304 review): marker present but project_type missing
            # (pre-#304 workspace). resume() alone would exit 0 forever and
            # env_check_gate would keep rejecting — no mechanical repair path.
            # Write the missing type (explicit > --resolve > state >
            # pending) and exit 0; register/marker/seeds untouched.
            if project_type is None:
                project_type = answers.get("type") or read_project_type(ws)
                if project_type not in VALID_TYPES:
                    # #455: no sniff-and-accept — pending decision instead
                    return emit_pending(ws, [decision_pending.PendingDecision(
                        decision_id="type",
                        question="Project type (environment contract selector)?",
                        kind=decision_pending.KIND_CHOICE,
                        options=tuple(VALID_TYPES), default=None,
                        context={"suggested_type": None},
                    )])
            write_project_type(ws, project_type)
            print(
                f"kunglao-init: upgraded {ws} — wrote project_type={project_type} "
                f"(pre-issue- workspace: [initialized] without project_type)"
            )
            # The legacy type-upgrade never reports success with blank
            # anchors: interview before the success report (the project_type
            # write above is state repair, not scaffold).
            anchor_rc = _anchor_intake(ws, answers)
            if anchor_rc is not None:
                return anchor_rc
            # #461: legacy type-upgrade is an exit-0 path too — bootstrap
            # the observer spine so the upgraded workspace is self-armed.
            rc = bootstrap_observability(ws, hooks_json=hooks_json,
                                         no_hooks=no_hooks,
                                         plugin_mode=plugin_mode)
            if rc != RC_OK:
                return rc
            return 0
    if force and reg.exists():
        backup = backup_register(reg)
        print(f"kunglao-init: --force backup -> {backup}")

    # no-sample cold start -> friendly prompt, refuse (exit 5).
    # Issue 208: the lane decides whether a sample is required AT ALL —
    # the lane intake runs first (it may pend the lane question with zero
    # scaffold), and only the malware lane reaches the prompt below.
    files = survey_bins(ws)
    lane, lane_rc = _lane_intake(ws, lane, answers, files)
    if lane_rc is not None:
        return lane_rc
    assert lane is not None  # resolved: explicit | answer | declared | legacy
    if not files and lane == lane_spec.DEFAULT_LEGACY:
        print(
            "kunglao-init: no analysis target found — place a sample into bins/ "
            "or specify a path, then re-run "
            "kunglao-init.py <ws> --type <windows|linux|android|web|macos>. "
            "A task with no binary sample is not a sample problem: declare "
            "its lane (--lane algorithm|protocol|web|data|app, or `lane:` in "
            "task_spec.yaml) and init proceeds without bins/.",
            file=sys.stderr,
        )
        return RC_NO_SAMPLE

    # #455 intake step 0 — target alignment BEFORE any file is written:
    # target (multi-file must ask; unique file is deterministic) ->
    # target_object (containers list contents, type never guessed) ->
    # type (sniff hint is context only). Any undecided item -> pending
    # list (exit RC_PENDING_DECISIONS), zero scaffold.
    if host_exec_protection_flag is not None:
        # explicit CLI flag wins over a --resolve answer (same precedence
        # as --type > answer > persisted)
        answers = dict(answers or {})
        answers["host_exec_protection"] = host_exec_protection_flag
    target_name, target_object, host_exec_protection, pending_rc = align_target(
        ws, files, target, project_type, answers, lane)
    if pending_rc is not None:
        return pending_rc
    if lane == lane_spec.DEFAULT_LEGACY:
        # the malware gate guarantees a bins/ sample; a non-malware lane
        # has no sample to align (issue 208)
        assert target_name is not None
    if project_type is None:
        # align_target resolved the type from answers/persisted state —
        # mirror its precedence so the local matches what was aligned.
        project_type = answers.get("type") or read_project_type(ws)
    assert project_type is not None  # aligned
    assert host_exec_protection is not None  # #919: asked, never defaulted

    # Structural oracle-anchor intake: the script asks for the three
    # required answers itself — a run without them never reaches the
    # scaffold (pending exit, zero writes), and --resolve answers are
    # applied here so the completion-oracle pre-fill below sees the
    # verbatim goal. Ahead of the toolchain probe on purpose: the task
    # answers come before any environment decision (needs-first).
    anchor_rc = _anchor_intake(ws, answers)
    if anchor_rc is not None:
        return anchor_rc

    # The learning-channel seal provisions HERE (pre-scaffold, verify-
    # first symmetry): an unprovisioned host rides the unarmed legacy
    # faces forever, so provisioning is part of initialization, not an
    # operator chore. Idempotent (an existing valid key is never
    # touched); a genuine provisioning failure refuses the init loudly
    # BEFORE any scaffold is written. The key material never prints.
    seal_rc = _provision_learning_seal(ws)
    if seal_rc != RC_OK:
        return seal_rc

    # #304: toolchain.check BEFORE scaffold — HARD FAIL => #408
    # ask-then-install, then refuse + cleanup only for items still HARD.
    # Verify-first: a refused init leaves no half-initialized state behind.
    # #455: stdin is NOT a user channel (isatty untrustworthy) — the
    # interactive ask branch is gone. ask_then_install runs ONLY under
    # --assume-yes; otherwise the #304 headless refusal (per-item install
    # guidance, exit 4) is the single non-consent path. The consent MENU
    # as an AskUserQuestion flow is #451's change.
    # #447 three-state charter: init's behaviour here corresponds to the
    # "must-ask" lane (Type D) — pending decisions + RC_PENDING_DECISIONS=8
    # are the MUST-ASK enforcement surface at intake. See
    # references/contracts/agent-three-state-charter.md (single source). For runtime events
    # (post-init dispatch / mid-analysis), the executors are
    # scripts/ask_for_direction_gate.py + hooks/dispatch_gate.py.
    if not skip_toolchain:
        # #449 needs-first (env = f(task_spec)): the gate derives its layers
        # from task_spec.yaml when the needs-first intake (SKILL.md Flow
        # step 0) has filled it. Absent → conservative defaults (every
        # unreadable field stays HARD, byte-identical to the pre-#449 gate)
        # + one guidance line; unparseable → WARNING + conservative HARD
        # (the CLAUDE.md render fails closed on the same defect later).
        # The 2-arg check() call is preserved on the no-spec path — stable
        # call shape for test fakes and direct consumers.
        try:
            task_spec = toolchain.load_task_spec(ws)
        except ValueError as exc:
            print(f"kunglao-init: WARNING {exc} — toolchain layers stay "
                  "conservative HARD; fix task_spec.yaml at needs-first "
                  "intake (Flow step 0)", file=sys.stderr)
            task_spec = None
        else:
            if task_spec is None:
                print("kunglao-init: task_spec.yaml absent — toolchain "
                      "layers default to HARD; fill it at needs-first intake "
                      "(Flow step 0) so env derives from the task",
                      file=sys.stderr)
        if task_spec is None:
            report = toolchain.check(ws, project_type)
        else:
            report = toolchain.check(ws, project_type, task_spec=task_spec)
        if report.overall_status == toolchain.Status.FAIL:
            if assume_yes:
                # #449 review M1: the re-probe inside ask_then_install must
                # derive from the SAME task_spec as the gate above — a
                # static-only spec must not have vm_reachable re-hardened
                # after an installable item (die/pefile) is installed. Same
                # no-spec call-shape rule as check() above (test fakes).
                if task_spec is None:
                    resolved = toolchain_install.ask_then_install(
                        report, ws, report.project_type, assume_yes=True)
                else:
                    resolved = toolchain_install.ask_then_install(
                        report, ws, report.project_type, assume_yes=True,
                        task_spec=task_spec)
                if resolved.overall_status == toolchain.Status.FAIL:
                    return refuse_toolchain(ws, resolved)
            else:
                # #451 negotiation (#448 taxonomy split): WARN-degradable
                # misses become an enumerated menu (disk candidates first)
                # pended via the #455 channel (exit 8 + --resolve re-entry)
                # — but ONLY when the menu is the sole blocker. Any
                # non-negotiable HARD miss keeps the #304 human-event
                # refusal exit 4 for this round (the menu defers to the
                # round after the human acts). Malformed answers fail
                # closed (RC_ERROR), never a silent default.
                try:
                    resolved, menu = toolchain_negotiation.negotiate(
                        report, ws, report.project_type, answers,
                        task_spec=task_spec)
                except ValueError as exc:
                    print(f"kunglao-init: ERROR --resolve {exc}",
                          file=sys.stderr)
                    return RC_ERROR
                if menu and not toolchain_negotiation.has_non_negotiable_hard_fail(
                        report):
                    return emit_pending(ws, menu)
                if resolved.overall_status == toolchain.Status.FAIL:
                    return refuse_toolchain(ws, resolved)

        mcp_rc = refuse_missing_required_mcp(ws, project_type)
        if mcp_rc is not None:
            return mcp_rc

        # apkid recommendation summary (issue 209): the gate probed
        # presence only; the first-claim run decision stays with the agent.
        for _rec in apkid_summary_lines(report):
            print(f"kunglao-init: {_rec}")

        # Evidence probe persistence (issue 225): route_capability's jadx
        # preconditions (jadx_bin / jvm) read evidence/tool-probes.json,
        # which had no production writer — the tokens could only ever be
        # `unverified`, so a probed-false JVM could not block the provider.
        # Best-effort: a write failure leaves the token unverified and never
        # blocks init (the gate result itself already stands).
        try:
            probes_path = toolchain.persist_tool_probes(ws, report)
        except OSError as exc:
            print(f"kunglao-init: WARNING tool-probes not persisted: {exc}",
                  file=sys.stderr)
        else:
            if probes_path is not None:
                print(f"kunglao-init: tool probes persisted: {probes_path}")

    # uv env deployment (the uv-managed .venv the shipped
    # faces resolve through) + host learning-plugin detection warning.
    warn_learning_style_plugins()
    if not skip_toolchain:
        uv_env = uv_sync_workspace()
        if uv_env["ok"] and uv_env["venv"]:
            record_venv_path(ws, uv_env["venv"])
            print(f"kunglao-init: uv env ready: {uv_env['venv']}")
        else:
            print(f"kunglao-init: WARNING uv env not materialized: "
                  f"{uv_env['detail']}", file=sys.stderr)

    # MCP liveness + bounded self-repair (owner ruling 2026-10-10): every
    # declared server is TESTED at connect level (real MCP initialize
    # handshake via scripts/mcp_repair.py) — a registered-but-dead server
    # must not pass init and then fail every worker live (the observed
    # 2026-10-10 field case: PATH-resolved `python` poisoned by a foreign
    # VIRTUAL_ENV). R1 pins entries to absolute paths; R2 falls back to
    # verified family candidates; still-failing servers are a loud WARNING
    # with the fix hint attached.
    if not skip_toolchain:
        try:
            import mcp_repair as _mcp_repair
            _rows = [_mcp_repair.repair_server(_n, _e,
                                               _mcp_repair.DEFAULT_TIMEOUT_S)
                     for _n, _e in sorted(
                         _mcp_repair.declared_servers(ws).items())]
            for _r in _rows:
                _p = _r.get("probe") or {}
                _rep = _r.get("repair") or {}
                if _p.get("ok"):
                    _how = (f" (repaired via {_rep['action']})"
                            if _rep.get("action") not in (None, "none")
                            else "")
                    print(f"kunglao-init: MCP {_r['name']}: connect OK"
                          f"{_how} — {_p.get('detail')}")
                else:
                    print(f"kunglao-init: WARNING MCP {_r['name']}: "
                          f"connect FAILED — {_p.get('detail')}; repair: "
                          f"{_rep.get('detail') or _rep.get('action')}",
                          file=sys.stderr)
        except Exception as _exc:  # noqa: BLE001 — fail-open lifeline
            print(f"kunglao-init: WARNING mcp liveness probe skipped: "
                  f"{type(_exc).__name__}: {_exc}", file=sys.stderr)

    # #460 intake probe battery (the instrument face): die-probe +
    # apkid-prescan run ONCE over the aligned sample BEFORE the promise
    # block (probe, then record) — die/apkid features exist from run #1,
    # feeding the feature-conditioned prior and the mined table instead
    # of waiting for learned ordering. WARN-tier instrument: every probe
    # failure records an absence fact in evidence/intake-battery.json and
    # never blocks init; instruments degrade, they don't gate. An
    # unexpected defect follows the promise block's pattern (ERROR line +
    # env_incident — silent skipping is the pathology, #813).
    if not skip_toolchain:
        try:
            _battery = intake_battery.run_battery(ws, target_name, lane)
            _outcomes = ", ".join(
                f"{_r['probe']}={_r['outcome']}" for _r in _battery["probes"])
            print(f"kunglao-init: intake-battery written: "
                  f"evidence/intake-battery.json ({_outcomes})")
        except Exception as exc:  # noqa: BLE001 — instrument, never gates
            print(f"kunglao-init: ERROR intake-battery failed: {exc}",
                  file=sys.stderr)
            try:
                kunglao_log.emit(ws, actor="init", action="env_incident",
                                 detail=f"intake-battery: {exc}")
            except Exception as exc:  # noqa: BLE001 — telemetry never deadlocks
                warn("run_3", f"{type(exc).__name__}: {exc}")

    # #813: Phase 0 预扫描 promise — apkid/DIE 探测状态、混淆先验、java
    # 可达性显式落盘（消灭"跳过且不记录"）。WARN-tier：promise 写失败不卡
    # init，但必须 ERROR + env_incident 落账——静默跳过才是病理。
    if not skip_toolchain:
        try:
            _promise = intake_promise.build(report, task_spec, ws)
            _promise_path = intake_promise.apply(ws, _promise)
            print(f"kunglao-init: intake-promise written: {_promise_path}")
        except Exception as exc:  # noqa: BLE001 — 不卡 init，但要显式可见
            print(f"kunglao-init: ERROR intake-promise failed: {exc}",
                  file=sys.stderr)
            try:
                kunglao_log.emit(ws, actor="init", action="env_incident",
                                 detail=f"intake-promise: {exc}")
            except Exception as exc:  # noqa: BLE001 — telemetry never deadlocks
                warn("run", f"{type(exc).__name__}: {exc}")

    # #407 (0.1.6 sweep): scaffold goal-operationalization.yaml — the first
    # dispatch refuses an unaudited translation, and before this scaffold
    # the operator had to hand-write the whole file. Init pre-fills the
    # goal verbatim + the required structure in DRAFT form (generalization
    # stays `required`, no --stamp-dispatch): the validator gate still
    # refuses until the operator fills + verifies + stamps it. Written ONLY
    # when absent (never clobbers an audited translation).
    goal_op_path = ws / "goal-operationalization.yaml"
    if not goal_op_path.exists():
        try:
            _spec = (yaml.safe_load((ws / "task_spec.yaml")
                                    .read_text(encoding="utf-8"))
                     if (ws / "task_spec.yaml").is_file() else {}) or {}
            _goal = str((_spec or {}).get("goal_verbatim")
                        or "(fill: the user's goal, verbatim)")
            goal_op_path.write_text(yaml.safe_dump({
                "schema": "goal-operationalization/1",
                "draft": True,
                "goal_verbatim": _goal,
                "deliverables": [],
                "acceptance": [],
                "not_done": [],
                "constraint_witness": {
                    "schema": "constraint-witness/1",
                    "witnesses": {},
                },
                "diff_vs_verbatim": "",
                "generalization": "required",
                # the intake design: declared_ts stamps ONLY when the draft
                # is confirmed (intake_draft.py --confirm) — a scaffold-
                # stamped timestamp would let the confirm dialogue be
                # skipped (obligations that are only taught, never gated,
                # get skipped under pressure). Until confirm, this file
                # is the convergence INVALID face's business.
                "declared_ts": "",
            }, sort_keys=False, allow_unicode=True), encoding="utf-8")
            print(f"kunglao-init: goal-operationalization scaffold written "
                  f"(DRAFT, UNSTAMPED — confirm the intake draft "
                  f"(intake_draft.py --confirm), fill deliverables/"
                  f"acceptance/not_done, then goal_operationalization.py "
                  f"--stamp-dispatch before the first dispatch): "
                  f"{goal_op_path}")
        except OSError as exc:
            print(f"kunglao-init: WARNING goal-operationalization scaffold "
                  f"skipped: {exc}", file=sys.stderr)

    # the bounded-intelligent intake draft — the dialogue's
    # durable face (classification consequence echo + empty distillation
    # lists, confirmed: false). WARN-tier: a scaffold failure never
    # blocks init, but is never silent (the silent-skip pathology line).
    if not skip_toolchain:
        try:
            import intake_draft as _intake_draft
            _draft_path = _intake_draft.scaffold(ws)
            print(f"kunglao-init: intake-draft scaffold written "
                  f"(UNCONFIRMED — draft the distillation during the "
                  f"intake dialogue, then intake_draft.py --confirm): "
                  f"{_draft_path}")
        except Exception as exc:  # noqa: BLE001 — 不卡 init，但要显式可见
            print(f"kunglao-init: ERROR intake-draft scaffold failed: "
                  f"{exc}", file=sys.stderr)
            try:
                kunglao_log.emit(ws, actor="init", action="env_incident",
                                 detail=f"intake-draft scaffold: {exc}")
            except Exception as exc:  # noqa: BLE001 — telemetry never deadlocks
                warn("run_intake_draft", f"{type(exc).__name__}: {exc}")

    # #15: sample difficulty calibration — 证据面(扫描器输出) -> easy/medium/
    # hard/max 内在难度，落 evidence/difficulty.json + task_spec `difficulty:`
    # 键（#16 的开环输入）。init 时证据通常未产出 → 显式 easy+evidence_gap
    # 记录（缺证据永不计为难度）；WARN-tier：写失败不卡 init，ERROR +
    # env_incident 落账（与 #813 同一病理防线：静默跳过才是病）。
    if not skip_toolchain:
        try:
            _diff = difficulty_calibration.calibrate_workspace(ws)
            _diff_path = difficulty_calibration.mount(ws, _diff)
        except Exception as exc:  # noqa: BLE001 — 不卡 init，但要显式可见
            print(f"kunglao-init: ERROR difficulty-calibration failed: {exc}",
                  file=sys.stderr)
            try:
                kunglao_log.emit(ws, actor="init", action="env_incident",
                                 detail=f"difficulty-calibration: {exc}")
            except Exception as exc:  # noqa: BLE001 — telemetry never deadlocks
                warn("run_2", f"{type(exc).__name__}: {exc}")
        else:
            print(f"kunglao-init: difficulty-calibration written: {_diff_path} "
                  f"tier={_diff['tier']}")

    # #362: template defect (unfilled {{placeholder}}) → hard error, not a
    # silent partial CLAUDE.md. Clean up THIS RUN's scaffold entries (the
    # created manifest) so a refused init leaves no half-initialized state
    # (verify-first symmetry); anything not created by this run is never
    # deleted (F2, #414).
    # #534: phase tracking — every key face emits a structured event before
    # the run exits. The init-report.json is written last (after the
    # dispatch/wire-up/cron-verify phases finish) so a crash mid-run still
    # leaves a partial report with the phases that DID land.
    phase_log: list[dict] = []
    overall = "PASS"
    final_rc: int

    # #727: channel resolution after the toolchain preflight, before
    # scaffold — init never dead-ends on the environment. The decision
    # (incl. the local fallback WARN, fail-open emit) lands in the report
    # on both the success and error paths below.
    channel_decision = init_channel_default.resolve_and_emit(ws)

    created = scaffold(ws)
    # #534: scaffold phase row
    phase_log.append({"name": "scaffold", "status": "PASS", "ts": utc_now()})
    kunglao_log.emit(ws, actor="init", action="dispatch",
                     detail="scaffold complete")
    try:
        final_rc = initialize(ws, hooks_json, project_type=project_type,
                              no_mcp=no_mcp, created=created,
                              target=target_name, target_object=target_object,
                              no_hooks=no_hooks, skills=skills,
                              plugin_mode=plugin_mode,
                              host_exec_protection=host_exec_protection,
                              lane=lane)
    except template_render.TemplateRenderError as exc:
        # #534: failure path — log FIRST, then write the report, then return.
        # A pre-exit exception must not skip the report write.
        phase_log.append({"name": "render", "status": "FAIL",
                          "ts": utc_now(), "detail": str(exc)})
        removed, preserved = cleanup_scaffold(ws, created=created)
        print(f"kunglao-init: TEMPLATE DEFECT — {exc}", file=sys.stderr)
        print("kunglao-init: NOT initialized (no [initialized] marker written)",
              file=sys.stderr)
        if removed:
            print(f"kunglao-init: removed this run's scaffold entries: "
                  f"{', '.join(removed)}", file=sys.stderr)
        if preserved:
            print(f"kunglao-init: kept pre-existing content (not created by this run, not deleted): "
                  f"{', '.join(preserved)}", file=sys.stderr)
        overall = "FAIL"
        write_init_report(ws, phase_log, overall, RC_ERROR,
                           channel=init_channel_default.report_block(
                               channel_decision))
        kunglao_log.emit(ws, actor="init", action="write_blocked",
                         exit=RC_ERROR, detail="template render defect")
        return RC_ERROR

    # #534: render phase row (post-initialize)
    phase_log.append({"name": "render", "status": "PASS" if final_rc == RC_OK else "FAIL",
                      "ts": utc_now()})
    # #534: wire-up phase row (initialize already called deploy_env which
    # wired hooks + agents + mcp record + skills)
    phase_log.append({"name": "wire-up", "status": "PASS" if final_rc == RC_OK else "FAIL",
                      "ts": utc_now()})
    kunglao_log.emit(ws, actor="init", action="dispatch",
                     exit=final_rc, detail="wire-up complete")
    # #534: cron-verify phase — heartbeat registration. Loop registration
    # itself is a human step (the /loop cron), but the init-time file write
    # is verifiable. Mark PASS on the file write; the orchestrator owns the
    # actual /loop cron creation.
    phase_log.append({"name": "cron-verify", "status": "PASS" if final_rc == RC_OK else "FAIL",
                      "ts": utc_now()})
    # #534: exit phase row — the final run() outcome. Written last so the
    # report's overall/exit mirror the actual run() return.
    overall = "PASS" if final_rc == RC_OK else "FAIL"
    phase_log.append({"name": "exit", "status": overall, "ts": utc_now(),
                      "exit": final_rc})
    write_init_report(ws, phase_log, overall, final_rc,
                       channel=init_channel_default.report_block(
                           channel_decision))
    kunglao_log.emit(ws, actor="init", action="write_blocked",
                     exit=final_rc, detail=f"init {overall}")
    # #739: the git snapshot is the LAST init step, after the init
    # report (runs/ telemetry is gitignored by design, so the report
    # never lands in the snapshot). Only a completed init gets a
    # baseline commit; the step is best-effort WARN — git missing or
    # failed never changes rc.
    if final_rc == RC_OK:
        init_workspace_git(ws)
    return final_rc


def cleanup_scaffold(ws: Path, created: "Collection[Path] | None" = None
                     ) -> tuple[list[str], list[str]]:
    """#304 amendment (F2): delete ONLY scaffold entries created by this run (created list).

    Anything not created by this run is never deleted — pre-existing
    files / non-empty directories are refused deletion and listed in
    preserved (real facts/ content must survive; symmetric with --force
    preserving facts on success).
    bins/, CLAUDE.md, claim-register.yaml, .claude/, .venv/ are not in
    the candidate set.

    Returns (removed, preserved) lists of path names.
    """
    created_set = {Path(p).resolve() for p in (created or ())}
    removed: list[str] = []
    preserved: list[str] = []
    for name in SCAFFOLD_FILES:
        p = (ws / name).resolve()
        if p not in created_set:
            if p.exists():
                preserved.append(name)  # pre-existing file, refuse deletion
            continue
        try:
            p.unlink()
            removed.append(name)
        except OSError:
            preserved.append(name)
    for name in SCAFFOLD_DIRS:
        d = (ws / name).resolve()
        if d not in created_set:
            if d.is_dir() and any(d.iterdir()):
                preserved.append(name + "/")  # non-empty directory, refuse deletion
            continue
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
            removed.append(name + "/")
    return removed, preserved


def apkid_summary_lines(report: "toolchain.ToolchainReport") -> list[str]:
    """Post-toolchain summary face for the apkid recommendation (issue 209).

    apkid is a TOOL, not source: the gate probes presence only and the agent
    decides at first claim (init never executes the scanner). An android
    workspace whose WARN-tier apkid probe is not PASS yields ONE
    recommendation line; every other project type or probe state yields
    none."""
    if getattr(report, "project_type", None) != "android":
        return []
    lines: list[str] = []
    for item in getattr(report, "items", []):
        if (getattr(item, "name", None) == "apkid"
                and item.tier == toolchain.Tier.WARN
                and item.status != toolchain.Status.PASS):
            lines.append(
                f"RECOMMENDATION apkid [{item.status.value}] — apkid "
                "recommended for apk fingerprinting (packer / obfuscator "
                "/ anti-*); agent to run on first claim")
    return lines


# 0.1.6 sweep (owner ruling, 51job live run): MCP supply items that REFUSE
# init when missing for their lane — camoufox-reverse on web ("web项目必须
# 要装"). The pre-existing desktop HARD items (ghidra/x64dbg/...) KEEP
# their historical record-not-refuse posture (#474) — this gate covers
# only the lane-required web supply.
REQUIRED_MCP_BY_TYPE = {"camoufox-reverse": {"web"}}


def refuse_missing_required_mcp(ws: Path, project_type: str) -> int | None:
    """0.1.6 sweep (owner ruling, 51job live run): REQUIRED MCP supply for
    the lane — a missing camoufox-reverse on web refuses init with the
    carriage remediation as the fix (enable the plugin / install the
    camoufox-reverse-mcp dep). Remediation tier AGENT-DO: the agent /
    init-worker can run the uv pip install itself; a genuine failure
    escalates to a blocker with the error attached.
    Returns RC_TOOLCHAIN_REFUSE on refusal, None when the supply is
    satisfied. Writes nothing."""
    mcp_hard_missing = [
        c for c in mcp_probe.check_mcp(ws, project_type)
        if c.name in REQUIRED_MCP_BY_TYPE
        and project_type in REQUIRED_MCP_BY_TYPE[c.name]
        and c.status == "FAIL" and c.fix
    ]
    if not mcp_hard_missing:
        return None
    print(
        "kunglao-init: REFUSE — required MCP supply missing "
        "(remediation tier AGENT-DO: the agent can run the "
        "command itself; a genuine failure escalates to a "
        "blocker):",
        file=sys.stderr,
    )
    for c in mcp_hard_missing:
        print(f"kunglao-init:   [FAIL] {c.name} — {c.detail}",
              file=sys.stderr)
        print(f"command: {c.fix}", file=sys.stderr)
    print("kunglao-init: NOT initialized (no scaffold written, "
          "no .claude/ created)", file=sys.stderr)
    return RC_TOOLCHAIN_REFUSE


def refuse_toolchain(ws: Path, report: "toolchain.ToolchainReport") -> int:
    """#304 amendment: HARD FAIL → per-item friendly install commands (human installs) + refuse + cleanup.

    - exit RC_TOOLCHAIN_REFUSE(4), no [initialized] marker written
    - print [FAIL] name + detail + fix (install command) per item
    - #451: the item-level dynamic fix wins over the FIXES static text,
      every FAIL carries machine-parseable `action:`/`command:`/`option N:`
      lines (the negotiation-consumable channel), and stdout is flushed
      first so buffered prompts never splice into the stderr block (交错)
    - clean up scaffold artifacts created by this run (if any); cleanup
      removes ONLY this run's artifacts — pre-existing content is never
      deleted and is reported as preserved (F2)
    """
    hard_fails = [
        i for i in report.items
        if i.status == toolchain.Status.FAIL and i.tier == toolchain.Tier.HARD
    ]
    removed, preserved = cleanup_scaffold(ws)
    sys.stdout.flush()  # #451 交错: stderr block never overtakes stdout prompts
    print(
        f"kunglao-init: REFUSE — toolchain HARD check failed "
        f"(type={report.project_type}); install the missing tools, then re-run "
        f"kunglao-init.py {ws} --type {report.project_type}.",
        file=sys.stderr,
    )
    for item in hard_fails:
        print(f"  [FAIL] {item.name}: {item.detail}", file=sys.stderr)
        fix = item.fix or toolchain.fix_text(item.name)
        if fix:
            print(f"      fix: {fix}", file=sys.stderr)
        # #680: the upstream URL on its own line (unknown -> line omitted)
        meta = toolchain.FIXES.get(item.name)
        if meta is not None and meta.url:
            print(f"      url: {meta.url}", file=sys.stderr)
        na = toolchain.next_action_for(item)
        if na is not None:
            print(f"      action: {na.action}", file=sys.stderr)
            if na.command:
                print(f"      command: {na.command}", file=sys.stderr)
            for i, opt in enumerate(na.options, 1):
                print(f"      option {i}: {opt}", file=sys.stderr)
    if removed:
        print(f"kunglao-init: removed artifacts created by this run: {', '.join(removed)}",
              file=sys.stderr)
    if preserved:
        print(f"kunglao-init: preserved pre-existing content (not created by this run, not deleted): {', '.join(preserved)}",
              file=sys.stderr)
    print("kunglao-init: NOT initialized (no [initialized] marker written)", file=sys.stderr)
    return RC_TOOLCHAIN_REFUSE


# ---------- uv env deployment + learning-plugin detection ----------

def uv_sync_workspace(root: Path | None = None, timeout: int = 600) -> dict:
    """Materialize the uv-managed .venv at the skill root (issue 202 scope).

    The repo standard is `uv sync --locked` + `uv run` — shipped hook
    commands already resolve through the documented uv-run form; this
    materializes the .venv that resolution expects so deployed faces never
    fall back to bare python3. Best-effort + honest: failures print and
    return ok=False (the toolchain check_uv face owns the HARD gate);
    tests substitute the uv binary via PATH."""
    project_root = Path(root) if root is not None else (
        Path(__file__).resolve().parent.parent)
    uv = shutil.which("uv")
    if uv is None:
        # local-fix: mirror toolchain._check_uv's recovery ladder instead of
        # silently degrading — probe the astral fallback paths, attempt the
        # AGENT-DO installer (KUNGLAO_AGENT_DO=1), then always return an
        # actionable next step. web/labs lanes downgrade uv to non-HARD, so
        # this branch is the only place the gap becomes visible; before this
        # fix it neither probed fallbacks nor installed nor said what to do.
        try:
            from toolchain import (UV_INSTALL_CMD as _uv_cmd,
                                   _UV_FALLBACK_PATHS as _uv_paths,
                                   _agent_do_enabled as _uv_agent_do)
        except Exception:  # noqa: BLE001 — partial-deploy lifeline
            _uv_cmd = "curl -LsSf https://astral.sh/uv/install.sh | sh"
            _uv_paths = ("~/.local/bin/uv", "~/bin/uv")
            _uv_agent_do = None
        for _cand in _uv_paths:
            _p = Path(os.path.expanduser(_cand))
            if _p.is_file():
                uv = str(_p)
                break
        if uv is None and callable(_uv_agent_do) and _uv_agent_do():
            try:
                subprocess.run(["sh", "-c", _uv_cmd], capture_output=True,
                               text=True, timeout=300)
            except (subprocess.TimeoutExpired, OSError) as exc:
                warn("uv_agent_install", f"{type(exc).__name__}: {exc}")
            uv = shutil.which("uv")
            if uv is None:
                for _cand in _uv_paths:
                    _p = Path(os.path.expanduser(_cand))
                    if _p.is_file():
                        uv = str(_p)
                        break
        if uv is None:
            return {"ok": False, "venv": "",
                    "detail": ("uv not on PATH (fallback paths probed; "
                               "AGENT-DO install not enabled or not "
                               f"effective). Fix: {_uv_cmd} — then re-run "
                               "init.")}
    try:
        proc = subprocess.run([uv, "sync", "--locked"], cwd=str(project_root),
                              capture_output=True, text=True, timeout=timeout,
                              encoding="utf-8", errors="replace")
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "venv": "", "detail": str(exc)}
    venv = str(project_root / ".venv")
    ok = proc.returncode == 0
    return {"ok": ok, "venv": venv if (project_root / ".venv").exists() else "",
            "detail": ((proc.stderr or proc.stdout or "").strip()[:200]
                       if not ok else (proc.stdout or "").strip()[:120])}


def record_venv_path(ws: Path, venv_path: str) -> bool:
    """Record venv_path=<path> in analysis_state.txt (idempotent, same
    append/update pattern as write_project_type)."""
    p = ws / "analysis_state.txt"
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    lines = [ln for ln in text.splitlines()
             if not ln.strip().startswith("venv_path=")]
    lines.append(f"venv_path={venv_path}")
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(p, "\n".join(lines) + "\n")
    return True


_LEARNING_STYLE_PLUGINS = ("learning-output-style", "explanatory-output-style")


def _learning_style_plugin_cache_dir() -> Path:
    """The official plugin-cache dir (seam — tests substitute tmp dirs)."""
    return (Path.home() / ".claude" / "plugins" / "cache"
            / "claude-plugins-official")


def detect_learning_style_plugins(cache_dir: Path | None = None) -> list[str]:
    """Installed learning/explanatory output-style plugins (issue 202 scope).

    Their SessionStart hooks inject "learning mode" context into every
    session on any project; inside kunglao workspaces the CLAUDE.md runtime
    contract countermands it (instruction layer beats injected context)."""
    root = (cache_dir if cache_dir is not None
            else _learning_style_plugin_cache_dir())
    try:
        if not root.is_dir():
            return []
        return [p for p in _LEARNING_STYLE_PLUGINS if (root / p).is_dir()]
    except OSError:
        return []


def warn_learning_style_plugins(cache_dir: Path | None = None) -> list[str]:
    """Print the one-line warning when the plugins are installed (issue 202)."""
    detected = detect_learning_style_plugins(cache_dir)
    if detected:
        print(f"kunglao-init: WARNING output-style plugin(s) "
              f"{', '.join(detected)} inject learning-mode session context "
              f"on every session — neutralized inside this workspace by the "
              f"CLAUDE.md runtime contract; uninstall them on runtime "
              f"machines ({_learning_style_plugin_cache_dir()})")
    return detected


def main(argv: list[str] | None = None) -> int:
    # #451 乱码 fix: stderr utf-8 alignment (stdout is reconfigured in
    # toolchain.py) — mixed GBK/utf-8 byte streams garble each other in one
    # terminal (2026-08-18 transcript: `REFUSE —` -> `REFUSE ??`).
    _ensure_utf8_stderr(sys.stderr)
    args = parse_args(argv)
    answers: dict[str, str] = {}
    if args.resolve is not None:
        # #455: fail-closed answers loading — a missing/corrupt answers
        # file is RC_ERROR, never an empty-answers silent proceed.
        try:
            answers = decision_pending.load_answers(Path(args.resolve))
        except ValueError as exc:
            print(f"kunglao-init: ERROR --resolve {args.resolve}: {exc}",
                  file=sys.stderr)
            return RC_ERROR
    skills = ([s.strip() for s in args.builtin_skills.split(",") if s.strip()]
              if args.builtin_skills else None)
    return run(Path(args.workspace) if args.workspace else None,
               force=args.force, hooks_json=args.hooks_json,
               profile_root=args.profile_root, project_type=args.type,
               skip_toolchain=args.skip_toolchain, no_mcp=args.no_mcp,
               install_git_hooks_flag=args.install_git_hooks,
               assume_yes=args.assume_yes,
               target=args.target, answers=answers,
               host_exec_protection_flag=args.host_exec_protection,
               no_hooks=args.no_hooks, skills=skills, lane=args.lane)


# #660 dispatcher import — ALIASED: a bare `from _entry import run` would
# shadow this module's business `run(ws, force=...)` (line ~1865), so
# main()'s `return run(..., force=args.force, ...)` would resolve to the
# dispatcher and raise TypeError (the CI regression fixed here).
from _entry import run as _entry_run

if __name__ == "__main__":
    _entry_run(globals())
