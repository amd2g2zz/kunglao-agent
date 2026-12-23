#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cost_input_capture.py — PostToolUse 成本输入捕获 (#873)。

Input face for the cost-event rows: the tool_response carries
"COST WARNING: session total ~$<float>" (COST CRITICAL isomorphic) ->
one stamped cost-event/1 row {"ts","amount","source"} appended to the
consolidated settlement family ledger (<ws>/runs/settlement.jsonl —
the only cost face since the issue-1004 R3 schema cutover). No match /
unresolvable ws / IO trouble → silent no-write (FAIL_OPEN, never
interrupts the tool stream).

口径边界（proposal 声明）：Claude Code 不暴露 per-call 计费遥测——amount
是会话累计 session total（PostToolUse 文本解析口径），非增量。

Wiring (scripts/hook_activation.py 部署表): PostToolUse/Edit|Write|MultiEdit|Agent。
"""
from __future__ import annotations
# The canonical warn — ONE implementation (process-wide
# dedupe per (op, reason) + the ledger face). The stderr-only fallback is
# the partial-deploy lifeline (scripts/ not importable here); production
# imports kunglao_log.
try:
    from _path_hygiene import ensure_scripts_path as _esp406
    _esp406()
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
    from kunglao_log import warn
# The session read domain now lives in _common (see the note by
# WORKER_MEMO_REL). On the except branch it stays unbound and any fold
# NameErrors into cockpit_ratio's own except — the same degradation an
# unreachable kunglao_log already causes; never a blocked tool stream.
    from _common import (SUBAGENT_DIRNAME,  # noqa: F401 (re-export face)
                         SUBAGENT_GLOB, sidechain_transcripts)
except (ImportError, OSError, SyntaxError):  # fail-open lifeline, never block the hook
    def warn(op: str, reason: str) -> None:
        print(f"[kunglao-agent] WARN (fail-open): {op}: {reason}",
              file=sys.stderr)
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

COST_RE = re.compile(
    r"COST (?:WARNING|CRITICAL): session total ~\$([0-9]+(?:\.[0-9]+)?)")
COST_SCHEMA = "cost-event/1"

# #801 Face 3: the machine:analysis cockpit ratio — machine-overhead input
# tokens (orchestrator transcript rows) over analysis SPEND (sidechain /
# worker rows: input incl. cache reads + output). The rc1 death shape
# (harness out-competing the analysis) becomes observable HOURS early:
# alarm at ratio > 1.
COCKPIT_RATIO_REL = Path("runs") / ".cockpit-ratio.json"
COCKPIT_RATIO_ALARM = 1.0
RATIO_ALARM_ACTION = "cockpit_ratio_alarm"

# Control-plane circuit breaker: the dispatching session may not
# out-spend the analysis side beyond k x. The live corrected sample
# (cc-cleanner) measured machine 189.3M over worker spend 199.2M =
# ratio 0.95, so k=2.0 leaves ~2x headroom before refusing a dispatch.
# Conservative by construction: the breaker refuses work, so the default
# k stays low and the runtime switch is the recorded escape.
COST_BREAKER_K = 2.0
COST_BREAKER_SWITCH = "KUNGLAO_COST_BREAKER"
COST_BREAKER_K_SWITCH = "KUNGLAO_COST_BREAKER_K"
#: a cockpit sample older than this is not evidence for a refusal (one
#: hook-activation TTL, the same liveness line the session renews);
#: stale -> fail-open, never a silent trip.
COCKPIT_FACE_TTL_MIN = 30.0

#: the dispatch gate's repair guidance (one source with the verdict).
COST_BREAKER_FIX = (
    'control-plane cost breaker: orchestrator machine input exceeded '
    'analysis spend x k (runs/.cockpit-ratio.json names machine / '
    'analysis_total / ratio / k; analysis = worker input + cache + '
    'output). Fix the cost profile first. The recorded escape is the '
    'operator switch KUNGLAO_COST_BREAKER=0; KUNGLAO_COST_BREAKER_K '
    'overrides k.')

# #801 R2c: unactuated detector evaluations are BILLED CONSUMPTION. A
# detector_eval row with no detector_fired for the same detector is
# detection without action (the rc1 shapes: 62:1 and 142:1 eval:fire) —
# it counts into the same consumption account the cockpit ratio reads.
DETECTOR_EVAL_WORD = "detector_eval"
DETECTOR_FIRED_WORD = "detector_fired"
LEDGER_TAIL_BYTES = 65_536  # the #883 read budget (rank_face pattern)

# The session's worker rows do not live in the main transcript: Claude
# Code writes each subagent's rows to <session>/subagents/agent-*.jsonl
# beside <session>.jsonl, and the main file carries no isSidechain-truthy
# row at all. A fold over the main file alone therefore answers 0 for the
# analysis side of any session that dispatched workers, which degenerated
# the ratio to machine_input/1 and made the alarm unreadable. The memo
# beside it exists because this hook samples on every Edit/Write/Agent
# call: re-reading every closed worker transcript per sample (the largest
# real workspace carries 1.5 GB across 307 files, measured) would price
# the gauge above what it measures.
# The read-domain enumeration (SUBAGENT_DIRNAME / SUBAGENT_GLOB /
# sidechain_transcripts) moved verbatim to scripts/_common.py — the ONE
# shared source every reader of "which files make up one session" imports
# (the bench meter included); see the import in the fail-open prologue.
WORKER_MEMO_REL = Path("runs") / ".cockpit-worker-memo.json"
WORKER_MEMO_SCHEMA = "cockpit-worker-memo/1"


def _fold_rows(transcript_path: str | Path) -> tuple[int, int, int]:
    """(machine_input, analysis_input, analysis_output) over ONE
    transcript JSONL.

    machine_input  — orchestration-side rows' input incl. cache reads.
    analysis_input — worker-side rows' input incl. cache reads.
    analysis_output — worker-side rows' output.

    The analysis DENOMINATOR is worker SPEND (input + cache +
    output), not output alone. A real run measured worker input 198M vs
    worker output 0.88M; counting output only made the cockpit alarm
    report ``analysis=0`` / 1e7 ratios while the analysis side was
    working. The machine side keeps its exact scope (orchestrator input),
    so the ratio stays machine-overhead over analysis spend.
    """
    machine = 0
    analysis_in = 0
    analysis_out = 0
    with Path(transcript_path).open("r", encoding="utf-8",
                                    errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            msg = row.get("message")
            # A row whose message is not an object (or carries no usage) is
            # not a usage row: skipped, never an exception — this fold now
            # runs over every worker file of a session, and one odd row must
            # not cost the whole sample.
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict):
                continue
            inp = int(usage.get("input_tokens") or 0) + \
                int(usage.get("cache_read_input_tokens") or 0)
            outp = int(usage.get("output_tokens") or 0)
            if row.get("isSidechain"):
                analysis_in += inp
                analysis_out += outp
            else:
                machine += inp
    return machine, analysis_in, analysis_out


def _load_worker_memo(memo_path: Path | None) -> dict[str, dict]:
    """The (name -> size, mtime_ns, tokens) face; {} on absent/corrupt —
    a lost memo costs a recompute, never a wrong number."""
    if memo_path is None:
        return {}
    try:
        doc = json.loads(Path(memo_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict):
        return {}
    return {str(k): v for k, v in files.items() if isinstance(v, dict)}


def _memo_fingerprint(entry: object) -> tuple[int, int] | None:
    """The memo's (size, mtime_ns) pair, or None when the entry is not a
    usable pair — an unusable entry is a MISS (recompute), never a
    failure and never a borrowed number."""
    if not isinstance(entry, dict):
        return None
    try:
        return int(entry["size"]), int(entry["mtime_ns"])
    except (KeyError, TypeError, ValueError):
        return None


def _worker_tokens(path: Path, memo: dict[str, dict],
                   fingerprint: tuple[int, int]) -> tuple[int, int]:
    """Analysis-side spend (input incl. cache, output) of one worker
    transcript. A file whose size and mtime_ns match the memo is folded
    by the memo; anything else folds from disk and rewrites its entry.
    A memo entry without the corrected input field is a MISS (recompute)
    — the old shape never carried the input spend and must not serve a
    zero."""
    if _memo_fingerprint(memo.get(path.name)) == fingerprint:
        try:
            entry = memo[path.name]
            if "input_tokens" in entry:
                return (max(0, int(entry.get("input_tokens") or 0)),
                        max(0, int(entry.get("tokens") or 0)))
        except (TypeError, ValueError) as exc:
            warn("cockpit_worker_memo_entry",
                 f"{path.name}: {type(exc).__name__}: {exc} (recompute)")
    _machine, analysis_in, analysis_out = _fold_rows(path)
    memo[path.name] = {"size": fingerprint[0], "mtime_ns": fingerprint[1],
                       "input_tokens": analysis_in, "tokens": analysis_out}
    return analysis_in, analysis_out


def _fold_session(transcript_path: str | Path,
                  *, worker_memo: str | Path | None = None) -> dict:
    """The whole-session fold: the main transcript plus the worker
    transcripts beside it. The machine side stays orchestrator input only
    — widening it would move the ratio's numerator; the analysis side is
    every isSidechain-truthy row's SPEND (input incl. cache + output),
    wherever that row is written. An unreadable worker transcript loses
    its own contribution (one rate-limited warn) and never drops the
    sample; the counts keep the blind spot visible in the face."""
    machine, analysis_in, analysis_out = _fold_rows(transcript_path)
    memo = _load_worker_memo(Path(worker_memo) if worker_memo else None)
    seen: set[str] = set()
    unread = 0
    for path in sidechain_transcripts(transcript_path):
        seen.add(path.name)
        try:
            stat = path.stat()
            w_in, w_out = _worker_tokens(
                path, memo, (stat.st_size, stat.st_mtime_ns))
            analysis_in += w_in
            analysis_out += w_out
        except OSError as exc:
            unread += 1
            warn("cockpit_worker_fold",
                 f"{path.name}: {type(exc).__name__}: {exc}")
    if worker_memo:
        for name in [n for n in memo if n not in seen]:
            memo.pop(name)  # rotated-away transcripts are not re-kept
        try:
            Path(worker_memo).write_text(
                json.dumps({"schema": WORKER_MEMO_SCHEMA, "files": memo},
                           ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            warn("cockpit_worker_memo_write",
                 f"{type(exc).__name__}: {exc}")
    return {"machine_input": machine, "analysis_input": analysis_in,
            "analysis_output": analysis_out,
            "analysis_total": analysis_in + analysis_out,
            "worker_transcripts": len(seen), "worker_unread": unread}


def _fold_usage(transcript_path: str | Path,
                *, worker_memo: str | Path | None = None) -> tuple[int, int]:
    """(machine_input, analysis_spend) — the _fold_session pair, kept as
    the tuple face compute_ratio and the replay runners consume."""
    face = _fold_session(transcript_path, worker_memo=worker_memo)
    return face["machine_input"], face["analysis_total"]


def compute_ratio(transcript_path: str | Path,
                  *, worker_memo: str | Path | None = None) -> float:
    """machine_input / analysis_spend over a Claude Code session (the rc1
    arithmetic — see _fold_usage, now over the whole session). The
    analysis side is worker spend (input incl. cache + output); the
    denominator is floored at 1 only for the arithmetic, while the FACE
    marks an empty sample ``analysis_blind`` and does not alarm."""
    machine, analysis = _fold_usage(transcript_path,
                                    worker_memo=worker_memo)
    return machine / max(analysis, 1)


def detector_consumption(ws: Path) -> dict | None:
    """#801 R2c: the eval/fire consumption accounting over the workspace
    ledger. Reads the NEWEST runs/logs/kunglao-*.jsonl (64KB tail, the
    #883 read budget), counts detector_eval / detector_fired per detector
    (the detail JSON's `detector` field), and reports unactuated =
    sum(max(0, evals - fires)) — detection without action, billed to the
    same consumption account the cockpit ratio reads. Returns None when
    no readable ledger exists (fail-open: no block, no alarm)."""
    log_dir = Path(ws) / "runs" / "logs"
    files = sorted(log_dir.glob("kunglao-*.jsonl"))
    if not files:
        return None
    path = files[-1]
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - LEDGER_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError as exc:
        warn("detector_consumption", f"{type(exc).__name__}: {exc}")
        return None
    lines = tail.splitlines()
    if size > LEDGER_TAIL_BYTES and lines:
        lines = lines[1:]  # drop the possibly-truncated head line
    evals: dict[str, int] = {}
    fires: dict[str, int] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        action = row.get("action")
        if action not in (DETECTOR_EVAL_WORD, DETECTOR_FIRED_WORD):
            continue
        try:
            det_name = str((json.loads(row.get("detail") or "{}")
                            ).get("detector") or "unknown")
        except ValueError:
            det_name = "unknown"
        bucket = evals if action == DETECTOR_EVAL_WORD else fires
        bucket[det_name] = bucket.get(det_name, 0) + 1
    detectors = sorted(set(evals) | set(fires))
    per_detector = {
        d: {"detector_eval": evals.get(d, 0), "detector_fired":
            fires.get(d, 0),
            "unactuated": max(0, evals.get(d, 0) - fires.get(d, 0))}
        for d in detectors}
    total_evals = sum(evals.values())
    total_fires = sum(fires.values())
    return {
        "detectors": per_detector,
        "detector_eval": total_evals,
        "detector_fired": total_fires,
        "unactuated": sum(v["unactuated"] for v in per_detector.values()),
    }


def _face_doc(fold: dict) -> dict:
    """The persisted cockpit face from one session fold. The analysis
    denominator is worker spend; an empty sample is marked blind and
    never alarms."""
    machine = fold["machine_input"]
    analysis_in = fold["analysis_input"]
    analysis_out = fold["analysis_output"]
    total = fold["analysis_total"]
    blind = total <= 0
    ratio = machine / max(total, 1)
    return {
        "ts": datetime.now(timezone.utc).isoformat(
            timespec="seconds").replace("+00:00", "Z"),
        "machine_input_tokens": machine,
        "analysis_input_tokens": analysis_in,
        "analysis_output_tokens": analysis_out,
        "analysis_total_tokens": total,
        "analysis_blind": blind,
        "worker_transcripts": fold["worker_transcripts"],
        "worker_unread": fold["worker_unread"],
        "ratio": None if blind else ratio,
        "alarm": (not blind) and ratio > COCKPIT_RATIO_ALARM,
    }


def cockpit_ratio(ws: Path, transcript_path: str | Path) -> dict | None:
    """Persist the live ratio face + alarm when ratio > 1 (fail-open).

    Writes the _face_doc to ws/runs/.cockpit-ratio.json; on alarm also
    emits the registered `cockpit_ratio_alarm` ledger row. The analysis
    denominator is worker SPEND (input + cache + output); a sample with
    no analysis-side row is marked `analysis_blind` and does NOT alarm
    (the pre-worker window must not read as a 1e7 ratio over
    analysis=0). The `detector` block (#801 R2c: eval/fire/unactuated
    consumption) rides when a readable workspace ledger exists. Returns
    the face dict, or None on any read/parse trouble (nothing written,
    nothing alarmed).
    """
    try:
        fold = _fold_session(transcript_path,
                             worker_memo=Path(ws) / WORKER_MEMO_REL)
        face = _face_doc(fold)
        det = detector_consumption(Path(ws))
        if det is not None:
            face["detector"] = det
        # issue-760 pricing face: the information-gathering account rides
        # the same consumption face (probes are no longer free — zero-info
        # re-probes of decided targets are countable next to the
        # unactuated detector evals). Fail-open: an outage drops the
        # block, never the ratio.
        try:
            from rlvr import pricing as _pricing760
            face["pricing"] = _pricing760.probe_consumption(Path(ws))
        except (ImportError, SyntaxError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # telemetry fail-open
            warn("cockpit_ratio_pricing",
                 f"{type(exc).__name__}: {exc}")
        (Path(ws) / COCKPIT_RATIO_REL).write_text(
            json.dumps(face, ensure_ascii=False), encoding="utf-8")
        if face["alarm"]:
            ratio = face["ratio"]
            warn("cockpit_ratio",
                 f"machine:analysis ratio {ratio:.2f} > "
                 f"{COCKPIT_RATIO_ALARM} — harness out-competing analysis")
            try:
                from _path_hygiene import ensure_scripts_path as _esp801
                _esp801()
                from kunglao_log import emit
                emit(Path(ws), actor="hook:cost_input_capture",
                     action=RATIO_ALARM_ACTION,
                     detail=f"ratio={ratio:.4f}; "
                            f"machine={face['machine_input_tokens']}; "
                            f"analysis={face['analysis_total_tokens']}; "
                            f"analysis_input="
                            f"{face['analysis_input_tokens']}; "
                            f"analysis_output="
                            f"{face['analysis_output_tokens']}")
            except (ImportError, SyntaxError, OSError, ValueError,
                    KeyError, TypeError, AttributeError,
                    RuntimeError) as exc:  # telemetry fail-open
                warn("cockpit_ratio_emit",
                     f"{type(exc).__name__}: {exc}")
        return face
    except OSError as exc:
        warn("cockpit_ratio", f"{type(exc).__name__}: {exc}")
        return None
    except (ValueError, TypeError, KeyError, AttributeError,
            RuntimeError) as exc:  # the face never breaks the hook
        warn("cockpit_ratio", f"{type(exc).__name__}: {exc}")
        return None


def _cockpit_sample(ws: Path, moment: datetime
                    ) -> tuple[dict | None, float | None, str]:
    """(face, age_s, reason): the fresh cockpit face, or None with the
    fail-open reason (absent / malformed / unparseable / stale)."""
    try:
        face = json.loads((Path(ws) / COCKPIT_RATIO_REL).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return None, None, "no cockpit sample"
    if not isinstance(face, dict):
        return None, None, "malformed cockpit sample"
    try:
        face_ts = datetime.fromisoformat(
            str(face.get("ts") or "").replace("Z", "+00:00"))
        if face_ts.tzinfo is None:
            face_ts = face_ts.replace(tzinfo=timezone.utc)
    except ValueError:
        return None, None, "unparseable cockpit timestamp"
    age_s = max(0.0, (moment.astimezone(timezone.utc) - face_ts)
                .total_seconds())
    if age_s > COCKPIT_FACE_TTL_MIN * 60.0:
        return None, age_s, (f"stale sample ({age_s / 60.0:.1f} min > "
                             f"{COCKPIT_FACE_TTL_MIN:.0f} min)")
    return face, age_s, ""


def _cost_counts(face: dict) -> tuple[int, int] | None:
    """(machine, analysis_spend) from a face, or None when malformed.
    The older face shape is input + output (input absent -> output)."""
    try:
        machine = int(face.get("machine_input_tokens") or 0)
        if "analysis_total_tokens" in face:
            analysis = int(face.get("analysis_total_tokens") or 0)
        else:
            analysis = int(face.get("analysis_input_tokens") or 0) + \
                int(face.get("analysis_output_tokens") or 0)
    except (TypeError, ValueError):
        return None
    return machine, analysis


def breaker_verdict(ws: Path, *, k: float | None = None,
                    now: datetime | None = None) -> dict:
    """The control-plane circuit breaker: machine <= analysis x k.

    Runtime-switched policy: ``KUNGLAO_COST_BREAKER`` (protection default
    ON) is the escape, ``KUNGLAO_COST_BREAKER_K`` overrides the recorded
    constant ``COST_BREAKER_K``. A sample that is absent, stale beyond
    ``COCKPIT_FACE_TTL_MIN`` or analysis-blind FAILS OPEN with its reason
    named (never a fabricated trip). A tripped verdict is a refusal the
    caller must make loud; this function only judges.
    """
    moment = now or datetime.now(timezone.utc)
    verdict = {"tripped": False, "reason": "", "k": COST_BREAKER_K,
               "machine": None, "analysis": None, "ratio": None,
               "sample_age_s": None}
    try:
        from runtime_switches import get_bool, get_float
        if not get_bool(COST_BREAKER_SWITCH):
            verdict["reason"] = "disabled by switch"
            return verdict
        verdict["k"] = float(k if k is not None else get_float(COST_BREAKER_K_SWITCH))
    except (ImportError, SyntaxError, ValueError, TypeError, KeyError,
            AttributeError) as exc:  # partial deploy: no breaker
        warn("cost_breaker_switch", f"{type(exc).__name__}: {exc}")
        verdict["reason"] = "switch registry unavailable (fail-open)"
        return verdict
    if not (verdict["k"] > 0):
        verdict["reason"] = "non-positive k (fail-open)"
        return verdict
    face, age_s, reason = _cockpit_sample(Path(ws), moment)
    verdict["sample_age_s"] = None if age_s is None else round(age_s, 3)
    if face is None:
        verdict["reason"] = reason
        return verdict
    counts = _cost_counts(face)
    if counts is None:
        verdict["reason"] = "malformed cockpit counters"
        return verdict
    machine, analysis = counts
    if analysis <= 0:
        verdict["reason"] = "analysis-blind (no worker spend sample)"
        return verdict
    ratio = machine / max(analysis, 1)
    verdict.update({"machine": machine, "analysis": analysis,
                    "ratio": round(ratio, 6)})
    if ratio > verdict["k"]:
        verdict["tripped"] = True
        verdict["reason"] = (f"machine={machine} > analysis={analysis} "
                             f"x k={verdict['k']:.2f} (ratio "
                             f"{ratio:.2f})")
    return verdict


def check_cost_breaker(paths: dict) -> tuple[bool, str]:
    """The dispatch-admission tripwire for the control-plane cost breaker
    (``machine <= analysis x k``). The verdict lives in
    ``breaker_verdict``; this gate converts a tripped verdict into the
    named refusal and passes every fail-open face through.

    Absent/stale/analysis-blind samples, a missing workspace or an
    import failure never refuse a dispatch — the breaker must not become
    a cold-start deadlock (the analysis side grows only by dispatching).
    """
    ws = paths.get('workspace') if isinstance(paths, dict) else None
    if not ws:
        return True, ''
    try:
        verdict = breaker_verdict(Path(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:  # a guard, never a crash
        warn('cost_breaker_probe', f'{type(exc).__name__}: {exc}')
        return True, ''
    if not verdict.get('tripped'):
        return True, ''
    return (False,
            'control-plane cost breaker tripped: '
            f"{verdict.get('reason')} — the analysis side is worker spend "
            '(input + cache + output); fix the cost profile or set '
            'KUNGLAO_COST_BREAKER=0 as the recorded escape')


def resolve_ws(payload: dict) -> Path | None:
    cwd = Path(payload.get("cwd") or ".")
    for base in (cwd, cwd / "malware-analysis-workspace", cwd.parent):
        if (base / "runs").is_dir():
            return base
    return None


def extract_amount(text: str) -> float | None:
    m = COST_RE.search(text or "")
    return float(m.group(1)) if m else None


def process_event(payload: dict) -> int:
    """Testable core。恒返 0——recorder 是 FAIL_OPEN 面，永不阻塞工具流。"""
    text = str(payload.get("tool_response") or "")
    amount = extract_amount(text)
    # #801 Face 3: the cockpit-ratio face rides the same PostToolUse
    # stream — a live machine:analysis sample per tool call when the
    # payload carries the transcript. Refreshed on BOTH branches: a
    # COST-matched response is the high-spend moment the breaker reads
    # this face for; refreshing only the no-match branch went stale
    # exactly while spending happened (rc6 F4b). Fail-open, silent when
    # absent.
    tx = payload.get("transcript_path")
    ws = resolve_ws(payload)
    if tx and ws is not None:
        cockpit_ratio(ws, tx)
    if amount is None:
        return 0
    if ws is None:
        return 0
    try:
        row = {"schema": COST_SCHEMA,
               "ts": datetime.now(timezone.utc).isoformat(
                   timespec="seconds").replace("+00:00", "Z"),
               "amount": amount,
               "source": str(payload.get("tool_name") or "unknown")}
        try:
            from rlvr import consolidated_ledger as _cl
        except (ImportError, SyntaxError):  # a broken facade sibling must
            # never starve cost capture: load the ledger core DIRECTLY
            # from its file via the ONE delegated by-path loader (the
            # loader-delegation contract). The scripts dir joins sys.path first (the hygiene-route
            # helper — never a bare insert) so the core's own repo
            # import (kunglao_log) resolves even when the facade is
            # importable neither way. Both faces failing falls to the
            # ONE warn below — the record is dropped, the tool stream
            # never breaks.
            from _path_hygiene import (ensure_scripts_path,
                                       load_module_by_path)
            ensure_scripts_path()
            _cl = load_module_by_path(
                "kunglao_consolidated_ledger_core",
                Path(__file__).resolve().parent.parent / "scripts"
                / "rlvr" / "consolidated_ledger.py")
        _cl.append(ws, "settlement", row)
    except (ImportError, SyntaxError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # FAIL_OPEN at the record face
        warn("process_event", f"{type(exc).__name__}: {exc}")
    return 0


def main(stdin_stream=None) -> int:
    try:
        stream = stdin_stream if stdin_stream is not None else sys.stdin
        data = stream.read()
        payload = json.loads(data) if data else {}
    except (json.JSONDecodeError, OSError, ValueError):
        return 0
    try:
        return process_event(payload)
    except Exception:  # noqa: BLE001 — FAIL_OPEN at the body level
        return 0


if __name__ == "__main__":
    sys.exit(main())
