# -*- coding: utf-8 -*-
"""Tests for hooks/recall_inject.py — PreToolUse runtime knowledge recall (#268).

Acceptance (issue #268):
  - claim dispatch payload (kunglao workspace + `[T<N> tools=...] claim C-NN`
    description) -> additionalContext with recall guidance naming the reference
    files references_recall.py actually returns for the claim's features
  - claim features hit the right references: go -> languages-go.md; VM/dynamic
    -> dynamic-re-tool-priority.md + tools-dynamic.md (+ verify-static-vs-dynamic.md);
    disasm/static -> anti-analysis.md
  - recall failure (subprocess raises / rc != 0) -> exit 0, EMPTY context, no
    raise — recall must NEVER block dispatch
  - non-dispatch / non-kunglao payloads -> exit 0, empty context
  - rc is always 0: this hook injects knowledge, never rejects
  - failure_analysis_gate BLOCKED rows append the failure-modes recall (#268 item 3)
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from recall_inject import evaluate  # pytest.ini pythonpath = . hooks scripts

# ---- supply default ON: the ablation face is the exact "0" ----


@pytest.fixture(autouse=True)
def _opt_in_recall(monkeypatch):
    monkeypatch.setenv("KUNGLAO_RECALL", "1")

# ---- helpers (mirror test_env_check_gate fixture style) ----


def _kunglao_ws(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-001\n  status: OPEN\n", encoding="utf-8")
    return ws


def _payload(ws: Path, prompt: str) -> dict:
    return {
        "hookEventName": "PreToolUse",
        "tool_name": "Agent",
        "cwd": str(ws),
        "tool_input": {"prompt": prompt},
    }


# Claim descriptions (dispatch prompts) with distinct feature sets. The
# assertions below are pinned to the REAL references_recall.py outputs for the
# mapped queries (verified 2026-08-13): 'go' -> languages-go.md top;
# 'vm' -> dynamic-re-tool-priority.md top; 'dynamic' -> dynamic-re-tool-priority.md,
# verify-static-vs-dynamic.md, re-library/tools/dynamic/tools-dynamic.md; 'static analysis'
# -> re-library/anti-analysis/catalog/anti-analysis.md top.

VM_CLAIM = (
    '{"kunglao_dispatch": {"version": 1, "claim": "C-101", "tier": 3, "tools": ["mcp__x64dbg__*", "mcp__frida__*"]}}\nobserve the sample\'s dynamic behavior in the VM with x64dbg breakpoints and frida injection, then dump the runtime state'
)
GO_CLAIM = (
    '{"kunglao_dispatch": {"version": 1, "claim": "C-102", "tier": 2, "tools": ["ghidra"]}}\nreverse the go binary to recover its symbol table and go runtime structures'
)
DISASM_CLAIM = (
    '{"kunglao_dispatch": {"version": 1, "claim": "C-103", "tier": 2, "tools": ["ghidra"]}}\ndisassemble the unpacked sample and decode the import table to map its api calls'
)
DEFAULT_CLAIM = (
    '{"kunglao_dispatch": {"version": 1, "claim": "C-104", "tier": 1, "tools": ["grep"]}}\nstrings and metadata scan of the sample'
)


# ---- evaluate(): recall injection on claim dispatch ----


def test_vm_claim_injects_recall_guidance(tmp_path):
    """VM/dynamic claim -> additionalContext carries guidance + the top
    files the real index returns for the QUESTION-derived query (issue 771:
    "observe sample dynamic behavior x64dbg breakpoints frida injection"
    — pinned against the real ranking; adjust with the data source in the
    same commit, per the ranking-pin note)."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0, "recall_inject never rejects"
    assert stderr == ""
    assert ctx, "a VM claim dispatch must receive recall guidance"
    assert "Before dispatching, read:" in ctx
    assert "malware-dynamic-analysis.md" in ctx, "top hit for the question"
    assert "dynamic-re-tool-priority.md" in ctx
    assert "tools-dynamic.md" in ctx
    assert "recall" in ctx


@pytest.mark.skip(reason="issue 771: the bare 'go' category query is retired; "
                          "the question-derived query no longer pins "
                          "languages-go.md in the top-3")
def test_go_claim_recalls_languages_go(tmp_path):
    """go-signal claim -> recall names languages-go.md (real 'go' query top hit)."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, GO_CLAIM))
    assert rc == 0 and stderr == ""
    assert ctx and "languages-go.md" in ctx


def test_disasm_claim_recalls_static_analysis_references(tmp_path):
    """disasm/decode claim -> recall names the need-driven top hit for the
    question-derived query (issue 771): "disassemble unpacked sample decode
    import table map api" surfaces patterns-decode.md."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, DISASM_CLAIM))
    assert rc == 0 and stderr == ""
    assert ctx and "patterns-decode.md" in ctx


def test_default_t1_claim_still_gets_recall(tmp_path):
    """Even a plain T1 strings claim gets the default static-analysis recall —
    the knowledge base must be recalled on EVERY dispatch, not just feature-rich
    ones (#268: hooks injected 0 knowledge before)."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, DEFAULT_CLAIM))
    assert rc == 0 and stderr == ""
    assert ctx and ".md" in ctx


# ---- FAIL_OPEN: recall must never block dispatch ----


def test_recall_failure_returns_empty_context_no_raise(tmp_path):
    """Subprocess failure (runner raises) -> (0, '', None), no raise."""
    ws = _kunglao_ws(tmp_path)

    def boom(query):
        raise RuntimeError(f"recall crashed on {query!r}")

    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM), recall_runner=boom)
    assert rc == 0 and stderr == "" and ctx is None


def test_recall_no_match_returns_empty_context(tmp_path):
    """rc != 0 (no match) -> (0, '', None) — nothing to inject."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM),
                               recall_runner=lambda q: (1, "# no match"))
    assert rc == 0 and stderr == "" and ctx is None


def test_recall_partial_match_keeps_matched_files(tmp_path):
    """One query only now (issue 771): the single question-derived query is
    asked once; a match injects, a miss injects nothing."""
    ws = _kunglao_ws(tmp_path)
    calls = []

    def runner(q):
        calls.append(q)
        return 0, ("# references recall: q — 1 file(s)\n"
                   "dynamic-re-tool-priority.md | x | y | z")

    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM), recall_runner=runner)
    assert rc == 0 and stderr == ""
    assert len(calls) == 1 and calls[0], "ONE question-derived query (issue 771)"
    assert ctx and "dynamic-re-tool-priority.md" in ctx


# ---- recall parses the index ONCE per process, in-process ----
#
# Issue 194, iteration 2. The first fix batched all queries of a dispatch
# into one child, but the child still re-parsed the whole layered index
# (~2.5 s CPU unloaded; measured 7-9 s under a local 4-worker storm and
# 10-30 s on CI-class 2-4 core runners), so any wall-clock window around
# the child stayed load-fragile. The mechanism fix is to parse the index
# IN-PROCESS and memoize it: the first recall in a process pays the parse
# once, every later query is milliseconds, and no recall child is spawned
# on the fast path at all (the batched child survives only as the
# fail-open fallback when the in-process path cannot run). The injected
# recall_runner contract (fake runners called once per query) is
# preserved for pure tests.

_RECALL_SCRIPT_MARK = "references_recall"


def _count_recall_children(recall_inject, monkeypatch):
    """Monkeypatch subprocess.run to record only references_recall.py
    child spawns (other incidental spawns, e.g. the git rev-parse the
    trace logger makes, must not pollute the count)."""
    import subprocess as sp

    spawns = []
    real_run = sp.run

    def counting_run(cmd, **kw):
        if any(_RECALL_SCRIPT_MARK in str(part) for part in cmd):
            spawns.append(list(cmd))
        return real_run(cmd, **kw)

    monkeypatch.setattr(recall_inject.subprocess, "run", counting_run)
    return spawns


def _count_index_parses(recall_inject, monkeypatch):
    """Monkeypatch build_index on the loaded recall module and clear the
    memoization cache so a test observes fresh parses. Returns the parse
    count list."""
    mod = recall_inject._recall_module()
    recall_inject._INDEX_CACHE.clear()
    parses = []
    real_build = mod.build_index

    def counting_build(path):
        parses.append(str(path))
        return real_build(path)

    monkeypatch.setattr(mod, "build_index", counting_build)
    return parses


def test_batch_timeout_is_a_single_bounded_hostage_window():
    """The fallback batched child keeps ONE bounded window per dispatch
    (>= 15 s of real headroom); no per-query 5 s window may remain, since
    that tight window was the guillotine the flake tripped."""
    import recall_inject

    assert recall_inject.RECALL_BATCH_TIMEOUT >= 15, (
        "the fallback child needs one window with real headroom, not 4-5 "
        "tight per-query windows")
    assert not hasattr(recall_inject, "RECALL_TIMEOUT"), (
        "the per-query 5 s guillotine must stay retired")


def test_recall_fast_path_spawns_no_child_and_parses_once(tmp_path, monkeypatch):
    """Core pin: a dispatch's recall is answered IN-PROCESS — zero
    references_recall children spawned, the layered index parsed exactly
    once, and the pinned doc set still injected."""
    import recall_inject

    ws = _kunglao_ws(tmp_path)
    spawns = _count_recall_children(recall_inject, monkeypatch)
    parses = _count_index_parses(recall_inject, monkeypatch)

    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and stderr == "" and ctx
    assert spawns == [], (
        f"fast path must spawn no recall children; got {spawns}")
    assert len(parses) == 1, (
        f"index must be parsed exactly once per dispatch; got {parses}")
    for expected in ("malware-dynamic-analysis.md",
                     "dynamic-re-tool-priority.md", "tools-dynamic.md"):
        assert expected in ctx, f"{expected} missing from in-process recall"


def test_index_parse_memoized_across_dispatches(tmp_path, monkeypatch):
    """Second dispatch in the SAME process must not re-parse the index —
    the memoization is the whole point: one parse per process, not one
    per dispatch (and historically, not one per query)."""
    import recall_inject

    spawns = _count_recall_children(recall_inject, monkeypatch)
    parses = _count_index_parses(recall_inject, monkeypatch)

    rc1, _, ctx1 = evaluate(_payload(_kunglao_ws(tmp_path / "a"), VM_CLAIM))
    rc2, _, ctx2 = evaluate(_payload(_kunglao_ws(tmp_path / "b"), VM_CLAIM))
    assert rc1 == 0 and rc2 == 0 and ctx1 and ctx2
    assert len(parses) == 1, (
        f"one parse per process expected; got {len(parses)}: {parses}")
    assert spawns == [], "memoized dispatches must spawn no children"


def test_index_cache_invalidates_when_index_file_changes(tmp_path, monkeypatch):
    """The memo key carries the index file's stat; when the file changes
    (mtime/size), the next recall re-parses instead of serving stale
    entries. Unchanged file -> served from cache with zero re-parse.
    Runs against a TMP copy of the index — bumping the shared repo file's
    mtime would race other xdist workers' memo keys mid-run."""
    import os
    import shutil

    import recall_inject

    mod = recall_inject._recall_module()
    tmp_index = tmp_path / "references" / "_INDEX.md"
    tmp_index.parent.mkdir(parents=True)
    shutil.copyfile(mod.default_index_path(), tmp_index)
    monkeypatch.setattr(mod, "default_index_path", lambda: tmp_index)

    recall_inject._INDEX_CACHE.clear()
    parses = []
    real_build = mod.build_index

    def counting_build(path):
        parses.append(str(path))
        return real_build(path)

    monkeypatch.setattr(mod, "build_index", counting_build)

    recall_inject._memoized_index(mod)
    recall_inject._memoized_index(mod)
    assert len(parses) == 1, "unchanged index must be served from cache"

    os.utime(tmp_index, None)  # content unchanged, mtime bumped
    recall_inject._memoized_index(mod)
    assert len(parses) == 2, "changed index stat must invalidate the cache"


def test_inprocess_results_match_subprocess_cli(tmp_path, monkeypatch):
    """Parity guard: the in-process answer for a query set must equal what
    the references_recall CLI subprocess answers for the same set (the
    pinned ranking contract may not drift between the two faces)."""
    import subprocess as sp

    import recall_inject

    ws = _kunglao_ws(tmp_path)
    queries = ["vm", "dynamic"]

    spawns = _count_recall_children(recall_inject, monkeypatch)
    inproc = recall_inject.recall_files_batch(list(queries), cwd=ws)
    assert spawns == [], "parity baseline must come from the in-process face"

    cmd = [sp.sys.executable if hasattr(sp, "sys") else "python3",
           str(recall_inject.RECALL_SCRIPT), "--queries", *queries,
           "--ws", str(ws)]
    r = sp.run(cmd, capture_output=True, text=True, encoding="utf-8",
               errors="replace", cwd=str(ws), timeout=120)
    assert r.returncode == 0, r.stderr
    sections = recall_inject._split_batch_stdout(r.stdout, queries)
    from_cli = tuple(recall_inject._parse_files(sections[q])
                     for q in queries)
    assert inproc == list(from_cli), (
        f"in-process {inproc} != CLI {list(from_cli)}")


def test_batched_stdout_splits_per_query(tmp_path, monkeypatch):
    """Fallback face: when the in-process path cannot run, the batched
    child answers each query in its own `# ==== query:` section and
    evaluate() splits and merges them (dedup, order). issue 771: the query is
    the distilled question; a section for an UNASKED query is ignored."""
    import recall_inject

    ws = _kunglao_ws(tmp_path)
    (query,) = recall_inject.queries_for_question(VM_CLAIM)

    canned = (
        f"# ==== query: {query}\n"
        "# references recall: q — 1 file(s)\n"
        "orchestration/dynamic-re-tool-priority.md | a | b | c\n"
        "# ==== query: never-asked-category\n"
        "# references recall: never-asked-category — 1 file(s)\n"
        "re-library/tools/dynamic/tools-dynamic.md | a | b | c\n"
    )

    class Done:
        returncode = 0
        stdout = canned
        stderr = ""

    def fake_run(cmd, **kw):
        assert "--queries" in cmd, f"batch face expected: {cmd}"
        return Done()

    def broken_inprocess(queries, cwd):
        raise RuntimeError("in-process recall unavailable")

    monkeypatch.setattr(recall_inject, "_inprocess_batch", broken_inprocess)
    monkeypatch.setattr(recall_inject.subprocess, "run", fake_run)
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and stderr == ""
    assert ctx, "batched stdout must still inject"
    assert "dynamic-re-tool-priority.md" in ctx, (
        "the asked query's section must inject")
    assert "tools-dynamic.md" not in ctx, (
        "a section for an unasked query must NOT inject")


def test_batch_child_failure_fails_open_all_queries(tmp_path, monkeypatch):
    """When BOTH faces fail (in-process unavailable AND the fallback child
    times out), recall fails open for the whole dispatch — (0, '', None),
    never a raise."""
    import subprocess as sp

    import recall_inject

    ws = _kunglao_ws(tmp_path)

    def timeout_run(cmd, **kw):
        raise sp.TimeoutExpired(cmd, 20.0)

    def broken_inprocess(queries, cwd):
        raise RuntimeError("in-process recall unavailable")

    monkeypatch.setattr(recall_inject, "_inprocess_batch", broken_inprocess)
    monkeypatch.setattr(recall_inject.subprocess, "run", timeout_run)
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and stderr == "" and ctx is None


# ---- silent on non-dispatch / non-kunglao payloads ----


def test_non_dispatch_payload_silent(tmp_path):
    """No `[T<N> tools=...] claim C-NN` description -> no recall, no context."""
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate(_payload(ws, "run the report writer agent"))
    assert rc == 0 and stderr == "" and ctx is None


def test_non_kunglao_workspace_silent(tmp_path):
    """no claim-register.yaml -> silent even with a dispatch-shaped prompt
    (the globally-wired hook must not recall in unrelated projects)."""
    other = tmp_path / "other"
    other.mkdir()
    rc, stderr, ctx = evaluate(_payload(other, VM_CLAIM))
    assert rc == 0 and stderr == "" and ctx is None


def test_missing_tool_input_silent(tmp_path):
    ws = _kunglao_ws(tmp_path)
    rc, stderr, ctx = evaluate({"cwd": str(ws)})
    assert rc == 0 and stderr == "" and ctx is None


# ---- end-to-end: the wired main() shape ----


def test_main_stdin_injects_recall_end_to_end(tmp_path):
    """The wired shape: JSON payload on stdin -> exit 0, stdout carries the
    hookSpecificOutput.additionalContext JSON with recall guidance."""
    ws = _kunglao_ws(tmp_path)
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "hooks" / "recall_inject.py")],
        input=json.dumps(_payload(ws, VM_CLAIM)), capture_output=True,
        encoding="utf-8", errors="replace",
        env={"PYTHONIOENCODING": "utf-8", "KUNGLAO_RECALL": "1",
             **os.environ},
        cwd=str(ws), timeout=60,
    )
    assert r.returncode == 0
    out = json.loads(r.stdout)
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "Before dispatching, read:" in ctx
    assert re.search(r"\S+\.md:L\d+~L\d+", ctx), (
        "issue 771: each item carries a fresh path:L<start>~L<end> anchor")


def test_main_stdin_non_dispatch_silent_end_to_end(tmp_path):
    """The wired shape, non-dispatch payload -> exit 0, EMPTY stdout."""
    ws = _kunglao_ws(tmp_path)
    r = subprocess.run(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "hooks" / "recall_inject.py")],
        input=json.dumps(_payload(ws, "run the report writer agent")),
        capture_output=True, encoding="utf-8", errors="replace",
        env={"PYTHONIOENCODING": "utf-8", **os.environ},
        cwd=str(ws), timeout=60,
    )
    assert r.returncode == 0
    assert r.stdout == ""
    assert r.stderr == ""


# ---- issue #268 item 3: failure_analysis_gate BLOCKED -> failure-modes recall ----


def test_failure_gate_blocked_output_recalls_failure_modes(tmp_path, capsys):
    """A BLOCKED row appends the failure-modes reference recall to the gate's
    question output (real recall over the real index)."""
    import yaml

    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        yaml.safe_dump({"claims": [{
            "id": "C-50", "status": "OPEN", "boundary_type": "observation",
            "evidence_tier_attempted": 1, "promotion_attempts": 1,
            "answers_question": "q1",
            "depends_on": [], "statement": "sample does X",
        }]}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # #146: arm the gate the live way — a linked case carrying a red
    # settlement in the #106 ledger (the counter no longer arms).
    import posteriors_case as po
    cdir = ws / "oracle" / "cases"
    cdir.mkdir(parents=True)
    (cdir / "case-c-50.yaml").write_text(
        "id: case-c-50\ntarget_pq: q1\n", encoding="utf-8")
    led = po.PosteriorLedger.load(ws)
    led.cases["case-c-50"] = po.CasePosterior("case-c-50", alpha=1.0,
                                              beta=2.0)
    led.save(ws)

    import failure_analysis_gate as fag
    r = fag.check_claim(ws, "C-50")
    assert r["state"] == "BLOCKED"
    fag._print_blocked(r)
    out = capsys.readouterr().out
    assert "failure-modes" in out, "BLOCKED output must recall the failure-modes references"
    assert "failure-modes-lifecycle.md" in out, "lifecycle domain file must be named"
    assert "failure-modes-state.md" in out, "state domain file must be named"


# ---- H1a (autoresearch thin-base): dispatch-scoped recall + content dedup --

def test_first_dispatch_injects_fresh_workspace(tmp_path):
    """H1a: dispatch-scoped, not event-gated — a fresh workspace with no
    ledger events still injects (the dispatch itself is the trigger)."""
    ws = tmp_path / "ws"
    ws.mkdir(parents=True)
    (ws / "claim-register.yaml").write_text(
        "claims:\n- id: C-001\n  status: OPEN\n", encoding="utf-8")
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and stderr == "" and ctx is not None


def test_repeat_dispatch_same_content_is_deduped(tmp_path):
    """H1a: the same worker (claim) with an unchanged recall file set is
    silent on re-dispatch — re-injecting unchanged content was the tax."""
    ws = _kunglao_ws(tmp_path)
    rc1, _, ctx1 = evaluate(_payload(ws, VM_CLAIM))
    assert ctx1 is not None  # first dispatch for C-101 injects
    rc2, _, ctx2 = evaluate(_payload(ws, VM_CLAIM))
    assert rc2 == 0 and ctx2 is None  # same worker, same content -> deduped


def test_changed_content_reinjects(tmp_path):
    """H1a: the dedup key is the injected FILE SET — when recall returns a
    changed set for the same worker, the dispatch is re-injected."""
    ws = _kunglao_ws(tmp_path)
    rc1, _, ctx1 = evaluate(_payload(ws, VM_CLAIM),
                            recall_runner=lambda q: (
                                0, "dynamic-re-tool-priority.md | a | b | c"))
    assert ctx1 is not None
    rc2, _, ctx2 = evaluate(_payload(ws, VM_CLAIM),
                            recall_runner=lambda q: (
                                0, "tools-dynamic.md | x | y | z"))
    assert rc2 == 0 and ctx2 is not None, "changed content must re-inject"


def test_redteam_dispatch_injects_like_any_role(tmp_path):
    """H1a owner ruling: recall is dispatch-scoped for EVERY role — no
    exemptions. A redteam dispatch on a fresh workspace (no events) gets
    its adversarial recall like everyone else; the J4 injection pin passes
    unchanged under this design."""
    ws = _kunglao_ws(tmp_path)
    redteam_prompt = ("[T2 tools=ghidra] verify-redteam claim C-201 plan "
                      "attacks against the static analysis conclusion")
    rc, _, ctx = evaluate(_payload(ws, redteam_prompt))
    assert rc == 0 and ctx is not None


# ---- issue 380 Package 4 F1/F2: dedup key + content hash -------------------

def _v1_prompt(claim: str, agent: str = "w-p4",
               tail: str = "facts-snapshot: 3 facts") -> str:
    """A v1 JSON-envelope dispatch — the shape the retired local prose regex
    (`claim[ \\t]+C-NN`) could not see (the issue 861 bug class)."""
    return ('{"kunglao_dispatch": {"version": 1, "claim": "%s", "tier": 3, '
            '"tools": ["mcp__x64dbg__*"], "agent": "%s"}}\n'
            '%s observe the sample dynamic behavior in the VM'
            % (claim, agent, tail))


def test_v1_envelope_dispatch_keys_by_claim_id(tmp_path):
    """F1 misfire fixture: v1 JSON-envelope dispatches were keyed by TEXT
    HASH — the local prose regex only saw v0 dispatches, so a same-claim
    re-dispatch whose tail moved (facts-snapshot count) re-injected
    unchanged content. The dedup key must be the claim id via
    lib_kunglao.parse_dispatch (the issue 861 single source), text-hash
    only when the text parses as no dispatch at all."""
    ws = _kunglao_ws(tmp_path)
    same_files = lambda q: (0, "dynamic-re-tool-priority.md | a | b | c")
    p1 = _v1_prompt("C-301", tail="facts-snapshot: 3 facts")
    p2 = _v1_prompt("C-301", tail="facts-snapshot: 9 facts")
    rc1, _, ctx1 = evaluate(_payload(ws, p1), recall_runner=same_files)
    assert rc1 == 0 and ctx1 is not None, "first dispatch injects"
    rc2, _, ctx2 = evaluate(_payload(ws, p2), recall_runner=same_files)
    assert rc2 == 0 and ctx2 is None, (
        "same claim (v1 envelope, different text tail) + unchanged set "
        "must dedup by claim id, not text hash")
    rc3, _, ctx3 = evaluate(
        _payload(ws, p2),
        recall_runner=lambda q: (0, "tools-dynamic.md | x | y | z"))
    assert rc3 == 0 and ctx3 is not None, "changed file set re-injects"


def test_reference_revised_in_place_reinjects(tmp_path, monkeypatch):
    """F2: dedup hashed the file-NAME set only — a reference file revised
    in place (same name, new content) was never re-injected to the same
    worker. The set hash must carry (path, content-digest) pairs."""
    import recall_inject

    ws = _kunglao_ws(tmp_path)
    refs = tmp_path / "refs" / "re-library"
    refs.mkdir(parents=True)
    fixture = refs / "probe-fixture.md"
    fixture.write_text("revision 1", encoding="utf-8")
    monkeypatch.setattr(recall_inject, "REFERENCES_DIR", tmp_path / "refs",
                        raising=False)
    runner = lambda q: (0, "re-library/probe-fixture.md | a | b | c")
    p = VM_CLAIM
    rc1, _, ctx1 = evaluate(_payload(ws, p), recall_runner=runner)
    assert rc1 == 0 and ctx1 is not None
    rc2, _, ctx2 = evaluate(_payload(ws, p), recall_runner=runner)
    assert rc2 == 0 and ctx2 is None, "unchanged content stays deduped"
    fixture.write_text("revision 2 — new doctrine", encoding="utf-8")
    rc3, _, ctx3 = evaluate(_payload(ws, p), recall_runner=runner)
    assert rc3 == 0 and ctx3 is not None, (
        "same name, revised content must re-inject")


def test_recall_set_hash_carries_content_digest(tmp_path, monkeypatch):
    """F2 unit pin: the set hash is over (path, content-digest) pairs —
    identical content at two paths never collapses; unreadable paths hash
    to a stable sentinel so dedup still works (fail-open) and a file that
    becomes readable later shifts the hash (re-inject direction)."""
    import recall_inject

    refs = tmp_path / "r"
    refs.mkdir()
    (refs / "a.md").write_text("same bytes", encoding="utf-8")
    (refs / "c.md").write_text("same bytes", encoding="utf-8")
    monkeypatch.setattr(recall_inject, "REFERENCES_DIR", refs, raising=False)
    assert (recall_inject._recall_set_hash(["a.md"])
            != recall_inject._recall_set_hash(["c.md"])), (
        "path is part of the pair: same content at two paths never collapses")
    assert (recall_inject._recall_set_hash(["a.md"])
            != recall_inject._recall_set_hash(["a.md", "c.md"])), (
        "set membership moves the hash")
    assert (recall_inject._recall_set_hash(["missing.md"])
            == recall_inject._recall_set_hash(["missing.md"])), (
        "unreadable paths hash to a stable sentinel")


# ---- the recall ablation switch (five-arm capability matrix, no-L1 arm) ----

def test_recall_disable_env_zero_short_circuits(tmp_path, monkeypatch):
    """KUNGLAO_RECALL=0 (exact) disables the recall-history dispatch face:
    every evaluate() call passes through with NO injected context — before
    any workspace or dispatch parsing. The no-L1 arm's declared state, not
    a failure; rc stays 0 (the hook never rejects)."""
    import recall_inject
    ws = _kunglao_ws(tmp_path)
    monkeypatch.setenv(recall_inject.RECALL_DISABLE_ENV, "0")
    rc, stderr, ctx = evaluate(_payload(ws, VM_CLAIM),
                               recall_runner=lambda q: (
                                   0, "tools-dynamic.md | x | y | z"))
    assert rc == 0 and stderr == "" and ctx is None


def test_recall_switch_declared_values(tmp_path, monkeypatch):
    """Supply default: unset/empty leaves recall ON; the declared falsy
    values ("0"/"false"/"off") ablate it; "1" keeps it armed. A fresh
    workspace per value — the dispatch-scoped dedup would silence a
    repeat inject of unchanged content for the same worker."""
    import recall_inject
    for idx, (value, expect_on) in enumerate((
            (None, True), ("", True), ("1", True),
            ("0", False), ("false", False), ("off", False))):
        ws = _kunglao_ws(tmp_path / f"ws-{idx}")
        if value is None:
            monkeypatch.delenv(recall_inject.RECALL_DISABLE_ENV,
                               raising=False)
        else:
            monkeypatch.setenv(recall_inject.RECALL_DISABLE_ENV, value)
        rc, _, ctx = evaluate(_payload(ws, VM_CLAIM),
                              recall_runner=lambda q: (
                                  0, "re-library/a.md | x | y | z"))
        assert (ctx is not None) is expect_on, (
            f"KUNGLAO_RECALL={value!r} must be "
            f"{'ON' if expect_on else 'OFF'}")


def test_recall_disable_env_is_the_matrix_declared_name():
    """The switch name is the registry contract: the five-arm config's
    no-L1 arm declares exactly this env face."""
    import recall_inject
    assert recall_inject.RECALL_DISABLE_ENV == "KUNGLAO_RECALL"


# ---- rc7 s0a: recall-ledger bookkeeping (plan Task 0.3/0.4①) ----

def test_injection_persists_files_for_ledger_attribution(tmp_path):
    """The injection record keeps the injected FILE LIST alongside the
    set hash (runs/.recall-inject.json `files`) — the hash alone cannot
    name the cards a later recall_useful verdict refers to (rc7 s0a
    Task 0.4① card attribution)."""
    ws = _kunglao_ws(tmp_path)
    rc, _, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and ctx
    state = json.loads(
        (ws / "runs" / ".recall-inject.json").read_text(encoding="utf-8"))
    files = (state.get("files") or {}).get("claim:C-101") or []
    assert files, "the injected card list must persist under the claim key"
    assert all(f.endswith(".md") for f in files)


def test_recall_useful_verdict_books_ledger_rows(tmp_path):
    """A declared `recall_useful: misleading` DONE line -> one ledger row
    per injected card (verdict mapped yes->useful / no->unused /
    misleading->misleading). rc7 s0b: each row carries the injection-time
    rank (1-based position in the injected list — the ranking face's
    final order) in BOTH hybrid_rank and rerank_rank. Re-harvest of the
    same status file books nothing (idempotent per (dispatch_id, card))."""
    from references_recall import harvest_feedback
    from rlvr import recall_ledger

    ws = _kunglao_ws(tmp_path)
    rc, _, ctx = evaluate(_payload(ws, VM_CLAIM))
    assert rc == 0 and ctx
    state = json.loads(
        (ws / "runs" / ".recall-inject.json").read_text(encoding="utf-8"))
    injected = (state.get("files") or {}).get("claim:C-101")
    assert injected

    status = ws / "runs" / "worker-status-C-101.md"
    status.write_text(
        "| 11:00 done | status: done | recall_useful: "
        "misleading(risk control)\n", encoding="utf-8")
    harvest_feedback(ws)
    rows = recall_ledger.read(ws)
    assert rows, "a declared verdict must leave ledger rows"
    assert {r["verdict"] for r in rows} == {"misleading"}
    assert {r["card"] for r in rows} == set(injected)
    # s0b backfill: the injection-time position is a real rank now
    assert sorted(r["rerank_rank"] for r in rows) == \
        list(range(1, len(injected) + 1)), injected
    assert all(r["hybrid_rank"] == r["rerank_rank"] for r in rows), \
        "the hook path books one ordering; both rank fields record it"
    assert all(r["dispatch_id"].startswith("worker-status:")
               for r in rows)

    n_first = len(rows)
    harvest_feedback(ws)
    assert len(recall_ledger.read(ws)) == n_first, "idempotent re-harvest"


def test_recall_useful_without_injection_books_nothing(tmp_path):
    """No injected set persisted for the claim -> the verdict books no
    rows (an unattributable verdict is not fabricated into a card)."""
    from references_recall import harvest_feedback
    from rlvr import recall_ledger

    ws = _kunglao_ws(tmp_path)
    (ws / "runs").mkdir(parents=True, exist_ok=True)
    (ws / "runs" / "worker-status-C-101.md").write_text(
        "| 11:00 done | status: done | recall_useful: yes\n",
        encoding="utf-8")
    harvest_feedback(ws)
    assert recall_ledger.read(ws) == []
