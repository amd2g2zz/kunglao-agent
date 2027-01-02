#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline_scheduler.py — the task-pipeline registry gauge (issue 1322).

Process gauge for the task-pipeline layer of the development standard
(devkit/docs/development-standard.md section 11): independent task
pipelines run in parallel — one pipeline = one issue = one branch = one
worktree = one PR — while the serial handoff chain runs unchanged inside
every pipeline. The registry itself (schema dev-pipelines/1, outside the
repository) is read/written by PipelineRegistry in
devkit/pipeline_registry.py.

Trigger discipline — like devkit/chain_acceptance.py, this tool only runs
at the moments the record is already read or written:
  - add: register a queued pipeline;
  - set-status: advance a pipeline's status;
  - slots: scheduling decision (active count vs cap, dependency-ready);
  - check: validate the registry and the live pipeline environments.
No always-on machinery, no idle polling.

Commands:
  add          register a queued pipeline (id/issue/branch/worktree/base,
               optional --depends-on parent pipeline ids, --slots, --mode)
  set-status   advance a pipeline's status (--stage/--agent optional;
               stamps stage_started_at / completed_at transitions)
  mode         show or set the registry trust dial (auto | supervised |
               manual; default supervised; release/tag stays manual)
  list         list registered pipelines
  slots        active count vs cap, plus queued pipelines ready now
               (depends_on satisfied by an existing parent branch head)
  check        shape + live environments: cap, duplicate live
               worktree/branch, stale active rows, base ancestry vs the
               origin tip (how far behind), worktree existence and
               cleanliness (active with agent excepted), stale index.lock

Exit codes mirror devkit/chain_acceptance.py:
  0 = clean; 1 = REFUSE (invalid record); 2 = unverifiable (the check did
  not run); 3 = STAGNANT (an active row crossed --stale-hours).

Clean-environment rule (spec section 11.3): a pipeline worktree is cut
from the remote-tracking ref origin/<branch> after `git fetch origin`
(never a local branch); the recorded base sha must be an ancestor of the
current origin tip; the worktree must exist and be clean unless active
with an agent; a stale index.lock with no lsof holder is refused; a
stacked pipeline (depends_on) is satisfied when the parent branch head
exists — not when the parent PR merges.

Decision disclosure: slots default 3 (spec section 11.2); stale
threshold default 12h (mirrors chain_acceptance); base branch default
dev (--base-branch overrides).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

_DEVKIT_DIR = Path(__file__).resolve().parent
if str(_DEVKIT_DIR) not in sys.path:
    sys.path.insert(0, str(_DEVKIT_DIR))
from pipeline_registry import (  # noqa: E402
    DEFAULT_MODE,
    DEFAULT_SLOTS,
    REGISTRY_ENV,
    STALE_DEFAULT_HOURS,
    Finding,
    Pipeline,
    PipelineRegistry,
    RecordRefusedError,
    UnverifiableError,
)

RC_PASS = 0
RC_REFUSE = 1
RC_UNVERIFIABLE = 2
RC_STAGNANT = 3

BASE_BRANCH_DEFAULT = "dev"
_GIT_TIMEOUT_S = 30
_LSOF_TIMEOUT_S = 15


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {text!r}")
    return value


class GitProbe:
    """Git queries against one clone/worktree; missing refs return None."""

    def __init__(self, repo: Path):
        self.repo = repo

    @classmethod
    def open(cls, repo_arg: str | None, purpose: str) -> "GitProbe":
        if repo_arg is None:
            raise UnverifiableError(
                f"{purpose} needs --repo (a clone/worktree holding the origin "
                "refs)")
        repo = Path(repo_arg)
        if not repo.is_dir():
            raise UnverifiableError(f"--repo {repo_arg} is not a directory")
        probe = cls(repo)
        if not probe.is_git_repo():
            raise UnverifiableError(
                f"--repo {repo_arg} is not a git repository")
        return probe

    def is_git_repo(self) -> bool:
        return self._git("rev-parse", "--git-dir") is not None

    @staticmethod
    def _run(cwd: Path, *args: str,
             env: dict | None = None) -> "subprocess.CompletedProcess":
        try:
            return subprocess.run(
                ["git", "-C", str(cwd), *args],
                capture_output=True, text=True, timeout=_GIT_TIMEOUT_S,
                env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            raise UnverifiableError(
                f"git failed in {cwd}: {exc}") from exc

    def _git(self, *args: str, env: dict | None = None) -> str | None:
        result = self._run(self.repo, *args, env=env)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def commit_of(self, rev: str) -> str | None:
        out = self._git("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
        return out or None

    def branch_head(self, branch: str) -> str | None:
        for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
            sha = self.commit_of(ref)
            if sha:
                return sha
        return None

    def origin_tip(self, base_branch: str) -> str | None:
        return self.commit_of(f"refs/remotes/origin/{base_branch}")

    def is_ancestor(self, sha: str, tip: str) -> bool:
        result = self._run(
            self.repo, "merge-base", "--is-ancestor", sha, tip)
        return result.returncode == 0

    def commits_between(self, older: str, newer: str) -> int:
        out = self._git("rev-list", "--count", f"{older}..{newer}")
        if out is None or not out.isdigit():
            raise UnverifiableError(
                f"git rev-list failed in {self.repo} between {older} and "
                f"{newer}")
        return int(out)


class WorktreeProbe:
    """Read-only inspection of one live pipeline worktree (status, lock)."""

    def __init__(self, worktree: str):
        self.path = Path(worktree)

    def exists(self) -> bool:
        return self.path.is_dir()

    def toplevel(self) -> Path | None:
        raw = self._git("rev-parse", "--show-toplevel")
        return Path(raw.strip()).resolve() if raw and raw.strip() else None

    def index_lock(self) -> Path | None:
        raw = self._git("rev-parse", "--git-path", "index.lock")
        if raw is None:
            return None
        lock = Path(raw.strip())
        return lock if lock.is_absolute() else self.path / lock

    def status_porcelain(self) -> str | None:
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
        return self._git("status", "--porcelain", env=env)

    def _git(self, *args: str, env: dict | None = None) -> str | None:
        result = GitProbe._run(self.path, *args, env=env)
        if result.returncode != 0:
            return None
        return result.stdout

    @staticmethod
    def lock_holders(path: Path) -> list[str] | None:
        """PIDs holding `path` open; None when lsof cannot answer."""
        lsof = shutil.which("lsof")
        if lsof is None:
            return None
        try:
            result = subprocess.run(
                [lsof, "-t", "--", str(path)],
                capture_output=True, text=True, timeout=_LSOF_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return None
        if result.returncode not in (0, 1):
            return None
        return [line.strip() for line in result.stdout.splitlines()
                if line.strip()]


class PipelineChecker:
    """Repo-aware cleanliness and dependency-readiness checks."""

    def __init__(self, registry: PipelineRegistry, probe: GitProbe, *,
                 base_branch: str = BASE_BRANCH_DEFAULT):
        self.registry = registry
        self.probe = probe
        self.base_branch = base_branch

    def findings(self) -> list[Finding]:
        live = self.registry.live()
        out: list[Finding] = []
        origin_tip = None
        if any(not p.depends_on for p in live):
            origin_tip = self.probe.origin_tip(self.base_branch)
            if origin_tip is None:
                raise UnverifiableError(
                    f"origin/{self.base_branch} not found in {self.probe.repo} "
                    "— fetch it first (git -C "
                    f"{self.probe.repo} fetch origin {self.base_branch})")
        out.extend(self._readiness_findings())
        for pipeline in live:
            self._check_worktree(pipeline, out)
            self._check_base(pipeline, origin_tip, out)
        return out

    def _missing_dependencies(self, pipeline: Pipeline) -> list[str]:
        missing: list[str] = []
        for dep_id in pipeline.depends_on:
            parent = self.registry.find(dep_id)
            branch = parent.branch if parent is not None else "?"
            if self.probe.branch_head(branch) is None:
                missing.append(f"{dep_id} (branch {branch} head missing)")
        return missing

    def _readiness_findings(self) -> list[Finding]:
        out: list[Finding] = []
        for pipeline in self.registry.queued():
            missing = self._missing_dependencies(pipeline)
            if missing:
                out.append(Finding(
                    "INFO",
                    f"{pipeline.id}: WAITING — depends_on "
                    + "; ".join(missing)))
            elif pipeline.depends_on:
                out.append(Finding(
                    "INFO",
                    f"{pipeline.id}: READY — dependency branch head(s) "
                    "exist, queued"))
            else:
                out.append(Finding(
                    "INFO", f"{pipeline.id}: READY — queued, no dependencies"))
        return out

    def _check_worktree(self, pipeline: Pipeline, out: list[Finding]) -> None:
        probe = WorktreeProbe(pipeline.worktree)
        if not probe.exists():
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: worktree path missing: {pipeline.worktree}"))
            return
        toplevel = probe.toplevel()
        if toplevel is None or toplevel != probe.path.resolve():
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: worktree is not a git worktree root: "
                f"{pipeline.worktree}"))
            return
        lock = probe.index_lock()
        if lock is not None and lock.exists():
            self._check_lock(pipeline, lock, out)
        status = probe.status_porcelain()
        if status is None:
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: worktree status unreadable: "
                f"{pipeline.worktree}"))
            return
        changed = len(status.splitlines())
        if not changed:
            return
        if pipeline.status == "active" and pipeline.agent:
            out.append(Finding(
                "INFO",
                f"{pipeline.id}: worktree has {changed} uncommitted change(s) "
                f"(active with agent {pipeline.agent})"))
        else:
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: worktree has {changed} uncommitted change(s) "
                f"— {pipeline.status} pipeline worktree must start clean"))

    def _check_lock(self, pipeline: Pipeline, lock: Path,
                    out: list[Finding]) -> None:
        holders = WorktreeProbe.lock_holders(lock)
        if holders is None:
            out.append(Finding(
                "INFO",
                f"{pipeline.id}: index.lock present at {lock}; lsof "
                "unavailable — holder unverified"))
            return
        if holders:
            out.append(Finding(
                "INFO",
                f"{pipeline.id}: index.lock held by pid(s) "
                f"{', '.join(holders)}"))
            return
        out.append(Finding(
            "REFUSE",
            f"{pipeline.id}: stale {lock.stat().st_size}-byte index.lock at "
            f"{lock} (lsof confirms no holder) — delete before retry"))

    def _check_base(self, pipeline: Pipeline, origin_tip: str | None,
                    out: list[Finding]) -> None:
        base = pipeline.base
        if self.probe.commit_of(base) is None:
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: base {base} is not a commit in "
                f"{self.probe.repo}"))
            return
        if pipeline.depends_on:
            self._check_stacked_base(pipeline, out)
            return
        if origin_tip is None:
            return
        if not self.probe.is_ancestor(base, origin_tip):
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: base {base} is not an ancestor of "
                f"origin/{self.base_branch} ({origin_tip})"))
            return
        behind = self.probe.commits_between(base, origin_tip)
        out.append(Finding(
            "INFO",
            f"{pipeline.id}: base {base[:12]} is {behind} commit(s) behind "
            f"origin/{self.base_branch} ({origin_tip[:12]})"))

    def _parent_tips(self, pipeline: Pipeline) -> list[tuple[Pipeline, str]]:
        candidates: list[tuple[Pipeline, str]] = []
        for dep_id in pipeline.depends_on:
            parent = self.registry.find(dep_id)
            if parent is None:
                continue
            tip = self.probe.branch_head(parent.branch)
            if tip is not None:
                candidates.append((parent, tip))
        return candidates

    def _check_stacked_base(self, pipeline: Pipeline,
                            out: list[Finding]) -> None:
        candidates = self._parent_tips(pipeline)
        if not candidates:
            if pipeline.status != "queued":
                out.append(Finding(
                    "INFO",
                    f"{pipeline.id}: base ancestry unverified — no parent "
                    "branch head exists for depends_on"))
            return
        ancestors = [pair for pair in candidates
                     if self.probe.is_ancestor(pipeline.base, pair[1])]
        if not ancestors:
            described = ", ".join(
                f"{parent.id} ({parent.branch})" for parent, _ in candidates)
            out.append(Finding(
                "REFUSE",
                f"{pipeline.id}: base {pipeline.base} is not an ancestor of "
                f"the parent branch head(s) {described}"))
            return
        parent, tip = min(
            ancestors,
            key=lambda pair: self.probe.commits_between(pipeline.base,
                                                        pair[1]))
        behind = self.probe.commits_between(pipeline.base, tip)
        out.append(Finding(
            "INFO",
            f"{pipeline.id}: base {pipeline.base[:12]} is {behind} commit(s) "
            f"behind parent {parent.id} branch {parent.branch} "
            f"({tip[:12]})"))


class PipelineSchedulerCli:
    """argparse front end for the pipeline registry operations."""

    def build_parser(self) -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="pipeline_scheduler.py",
            description=(
                "Task-pipeline registry gauge (issue 1322): validates the "
                "repo-external registry dev-pipelines/1 at the moments the "
                "record is read or written. Exit: 0 clean / 1 REFUSE / "
                "2 unverifiable / 3 STAGNANT."))
        registry_help = (
            "path to the pipeline registry (default "
            "~/.claude/kunglao-chains/pipelines.json; env "
            f"{REGISTRY_ENV} overrides)")
        sub = parser.add_subparsers(dest="action", required=True)
        self._add_subcommands(sub, registry_help)
        parser.add_argument("--registry", default=None, help=registry_help)
        return parser

    @staticmethod
    def _add_subcommands(sub, registry_help: str) -> None:
        shared = argparse.ArgumentParser(add_help=False)
        shared.add_argument("--registry", default=argparse.SUPPRESS,
                            help=registry_help)
        PipelineSchedulerCli._add_manage_parsers(sub, shared)
        PipelineSchedulerCli._add_query_parsers(sub, shared)

    @staticmethod
    def _add_manage_parsers(sub, shared) -> None:
        add = sub.add_parser("add", parents=[shared],
                             help="register a queued pipeline")
        add.add_argument("--id", required=True)
        add.add_argument("--issue", type=int, required=True)
        add.add_argument("--branch", required=True)
        add.add_argument("--worktree", required=True)
        add.add_argument("--base", required=True)
        add.add_argument("--depends-on", action="append", default=[],
                         metavar="PIPELINE_ID",
                         help="parent pipeline id (repeatable)")
        add.add_argument("--slots", type=int, default=None,
                         help="slots cap when creating the registry "
                              f"(default {DEFAULT_SLOTS})")
        add.add_argument("--mode", default=None,
                         help="trust dial when creating the registry "
                              f"(auto|supervised|manual, default "
                              f"{DEFAULT_MODE}; release/tag stays manual "
                              "regardless)")
        set_status = sub.add_parser(
            "set-status", parents=[shared],
            help="advance a pipeline's status")
        set_status.add_argument("id")
        set_status.add_argument("status")
        set_status.add_argument("--stage", default=None)
        set_status.add_argument("--agent", default=None)
        mode = sub.add_parser(
            "mode", parents=[shared],
            help="show or set the registry trust dial (auto|supervised|manual)")
        mode.add_argument("value", nargs="?", default=None,
                          help="new mode; omit to print the current mode")
        sub.add_parser("list", parents=[shared],
                       help="list registered pipelines")

    @staticmethod
    def _add_query_parsers(sub, shared) -> None:
        slots = sub.add_parser(
            "slots", parents=[shared],
            help="active count vs cap and dependency-ready queued rows")
        slots.add_argument(
            "--repo", default=None,
            help="git clone/worktree holding branch refs (needed when queued "
                 "rows have depends_on)")
        check = sub.add_parser(
            "check", parents=[shared],
            help="validate the registry and live pipeline environments")
        check.add_argument(
            "--repo", default=None,
            help="git clone/worktree holding origin refs (required while any "
                 "pipeline is live)")
        check.add_argument(
            "--base-branch", default=BASE_BRANCH_DEFAULT,
            help="remote-tracking base branch the recorded bases track "
                 f"(default {BASE_BRANCH_DEFAULT})")
        check.add_argument(
            "--stale-hours", type=_positive_int, default=STALE_DEFAULT_HOURS,
            help="active rows older than this many hours are reported "
                 f"STAGNANT (default {STALE_DEFAULT_HOURS})")

    def run(self, argv: list[str] | None = None) -> int:
        args = self.build_parser().parse_args(argv)
        handler = getattr(self, "_cmd_" + args.action.replace("-", "_"))
        try:
            return handler(args)
        except UnverifiableError as exc:
            print(f"pipeline_scheduler: {exc}", file=sys.stderr)
            return RC_UNVERIFIABLE
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            return RC_REFUSE

    @staticmethod
    def _new_pipeline(args: argparse.Namespace) -> Pipeline:
        return Pipeline.queued(
            id=args.id,
            issue=args.issue,
            branch=args.branch,
            worktree=args.worktree,
            base=args.base,
            depends_on=tuple(args.depends_on or ()),
        )

    def _cmd_add(self, args: argparse.Namespace) -> int:
        path = PipelineRegistry.resolve_path(args.registry)
        pipeline = self._new_pipeline(args)
        if path.exists():
            registry = PipelineRegistry.load(path)
            if args.slots is not None and args.slots != registry.slots:
                raise RecordRefusedError(
                    f"registry already declares slots={registry.slots}; "
                    f"--slots {args.slots} conflicts")
            if args.mode is not None and args.mode != registry.mode:
                raise RecordRefusedError(
                    f"registry already declares mode={registry.mode}; "
                    f"--mode {args.mode} conflicts")
        else:
            slots = args.slots if args.slots is not None else DEFAULT_SLOTS
            mode = args.mode if args.mode is not None else DEFAULT_MODE
            registry = PipelineRegistry.new(path, slots=slots, mode=mode)
        registry.validate_addition(pipeline)
        registry.with_pipeline(pipeline).save()
        print(f"ADDED {pipeline.id} (issue {pipeline.issue}, branch "
              f"{pipeline.branch}, base {pipeline.base[:12]})")
        return RC_PASS

    def _cmd_mode(self, args: argparse.Namespace) -> int:
        registry = PipelineRegistry.load(
            PipelineRegistry.resolve_path(args.registry))
        if args.value is None:
            print(f"MODE {registry.mode}")
            return RC_PASS
        new_mode = PipelineRegistry.validate_mode(args.value)
        if new_mode == registry.mode:
            print(f"MODE {new_mode}")
            return RC_PASS
        registry.with_mode(new_mode).save()
        print(f"MODE {registry.mode} -> {new_mode}")
        return RC_PASS

    def _cmd_set_status(self, args: argparse.Namespace) -> int:
        registry = PipelineRegistry.load(
            PipelineRegistry.resolve_path(args.registry))
        current = registry.find(args.id)
        if current is None:
            raise RecordRefusedError(f"unknown pipeline id {args.id!r}")
        updated = registry.advance_status(
            current, args.status, stage=args.stage, agent=args.agent)
        registry.replacing(updated).save()
        print(f"{updated.id}: {current.status} -> {updated.status} "
              f"(stage {updated.stage or '-'}, agent {updated.agent or '-'}, "
              f"updated {updated.updated_at})")
        return RC_PASS

    def _cmd_list(self, args: argparse.Namespace) -> int:
        registry = PipelineRegistry.load(
            PipelineRegistry.resolve_path(args.registry))
        if not registry.pipelines:
            print("no pipelines registered")
            return RC_PASS
        for pipeline in registry.pipelines:
            deps = ",".join(pipeline.depends_on) or "-"
            print(f"{pipeline.id}  {pipeline.status:9s} "
                  f"issue={pipeline.issue} branch={pipeline.branch} "
                  f"stage={pipeline.stage or '-'} "
                  f"agent={pipeline.agent or '-'} base={pipeline.base[:12]} "
                  f"deps={deps} worktree={pipeline.worktree} "
                  f"updated={pipeline.updated_at}")
        return RC_PASS

    def _cmd_slots(self, args: argparse.Namespace) -> int:
        path = PipelineRegistry.resolve_path(args.registry)
        try:
            registry = PipelineRegistry.load(path)
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            print(f"VERDICT {path.name}: REFUSE (invalid record)")
            return RC_REFUSE
        findings = registry.check_findings()
        if any(f.severity == "REFUSE" for f in findings):
            return self._emit_verdict(path, findings)
        active = registry.active()
        free = registry.slots - len(active)
        capacity = "at cap" if free == 0 else f"{free} free"
        print(f"SLOTS {len(active)}/{registry.slots} active ({capacity})")
        queued = registry.queued()
        if queued:
            probe = None
            if any(p.depends_on for p in queued):
                probe = GitProbe.open(args.repo, "pipeline_scheduler slots")
            self._emit_slots_readiness(registry, probe, queued)
        return RC_PASS

    @staticmethod
    def _emit_slots_readiness(registry: PipelineRegistry,
                              probe: GitProbe | None,
                              queued: tuple[Pipeline, ...]) -> None:
        for pipeline in queued:
            missing: list[str] = []
            if probe is not None:
                for dep_id in pipeline.depends_on:
                    parent = registry.find(dep_id)
                    branch = parent.branch if parent is not None else "?"
                    if probe.branch_head(branch) is None:
                        missing.append(
                            f"{dep_id}: branch {branch} head missing")
            if missing:
                print(f"WAITING {pipeline.id} (depends_on "
                      + "; ".join(missing) + ")")
            else:
                print(f"READY {pipeline.id} (issue {pipeline.issue}, "
                      f"branch {pipeline.branch})")

    def _cmd_check(self, args: argparse.Namespace) -> int:
        path = PipelineRegistry.resolve_path(args.registry)
        try:
            registry = PipelineRegistry.load(path)
        except RecordRefusedError as exc:
            print(f"REFUSE   {exc}")
            print(f"VERDICT {path.name}: REFUSE (invalid record)")
            return RC_REFUSE
        findings = registry.check_findings(stale_hours=args.stale_hours)
        if any(f.severity == "REFUSE" for f in findings):
            return self._emit_verdict(path, findings)
        if registry.live():
            probe = GitProbe.open(args.repo, "pipeline_scheduler check")
            checker = PipelineChecker(
                registry, probe, base_branch=args.base_branch)
            findings.extend(checker.findings())
        return self._emit_verdict(path, findings)

    @staticmethod
    def _emit_verdict(path: Path, findings: list[Finding]) -> int:
        for finding in findings:
            print(finding)
        refuses = [f for f in findings if f.severity == "REFUSE"]
        stagnants = [f for f in findings if f.severity == "STAGNANT"]
        if refuses:
            print(f"VERDICT {path.name}: REFUSE ({len(refuses)} violation(s)) "
                  "— record invalid")
            return RC_REFUSE
        if stagnants:
            print(f"VERDICT {path.name}: STAGNANT ({len(stagnants)} row(s)) — "
                  "record consistent but an active row crossed the stale "
                  "threshold")
            return RC_STAGNANT
        print(f"VERDICT {path.name}: PASS — record consistent")
        return RC_PASS


def main(argv: list[str] | None = None) -> int:
    return PipelineSchedulerCli().run(argv)


if __name__ == "__main__":
    sys.exit(main())
