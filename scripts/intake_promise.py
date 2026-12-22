#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""intake_promise.py — Phase 0 预扫描 promise 块 (#813)。

init 在 toolchain 门通过后、scaffold 前，把预扫描状态显式落盘：
  - prescan.apkid / prescan.die：探测状态（missing = WARN 显式记录 + fix
    提示——消灭"跳过且不记录"；#813 豆包现场病理）。#669 retirement
    (#460 Part B)：per-project_type probe-set 会员门已删——两条探针在
    每条 lane/type 上都记录 DIRECT capability fact（报告项 > host
    presence > evidence presence > missing），无 per-type 规则。
  - obfuscation_prior：evidence/apkid.json 存在时提取 summary.obfuscator
    （与 route_capability #692 WP6 同源同键）
  - java_reachability：jadx/baksmali/apktool × constraints.dynamic_re →
    reachable / degraded / unreachable；static-only + 非 reachable →
    显式 #807 死胡同警示
  - prescan_obligation：首 claim 必须是 T1 预扫描（#669）的机械备忘

落盘面：task_spec.yaml 的 `promise:` 键（合并不覆盖用户键）；task_spec
缺失 → 降级写 runs/intake-promise.yaml（同一 schema）；task_spec 存在但
不可解析 → PromiseError（fail-closed，不静默丢弃）。

本模块只落盘，不接值函数——promise 块是 #823 V_m 的 t=0 输入供应者。
分级铁律（memory）：apkid/DIE 缺失是 WARN 不卡 init；显式记录不等于阻断。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import warn

PRESCAN_TOOLS = ("apkid", "die")
JAVA_FRONTENDS = ("jadx", "baksmali", "apktool")
OBLIGATION = ["evidence/apkid.json", "evidence/die.json"]


class PromiseError(Exception):
    """task_spec 存在但不可解析——fail-closed，不静默降级。"""


def _now_z() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _status_name(item) -> str:
    """duck-type：enum（.name）与字符串 'PASS' 一致处理。"""
    st = getattr(item, "status", None)
    return getattr(st, "name", None) or str(st or "").upper()


def _item_note(item) -> str:
    fix = (getattr(item, "fix", None) or "").strip()
    return fix if fix else "probe failed - install the tool before prescan"


def _item_state(status_name: str) -> str:
    if status_name == "PASS":
        return "available"
    if status_name == "WARN":
        return "degraded"
    return "missing"


def _which_tool(tool: str) -> str | None:
    """Host tool presence (the direct-fact fallback — injectable for
    host-independent tests)."""
    import shutil
    return shutil.which(tool)


_EVIDENCE_FILES = {"die": "evidence/die.json", "apkid": "evidence/apkid.json"}


def _probe_evidence_usable(tool: str, doc: object) -> bool:
    """#460 intake battery fold (F1): a probe artifact is a capability
    fact only when it is USABLE — the difficulty-calibration rules (the
    single usability source feature_mining already trusts): die needs a
    surviving data block, apkid needs status ok. A fail-open
    unavailable/error artifact (the battery writes those when a probe
    tool is missing) records the capability as ABSENT, not available."""
    from difficulty_calibration import _apkid_usable, _die_usable
    return _apkid_usable(doc) if tool == "apkid" else _die_usable(doc)


def _probe_evidence_present(ws: Path, tool: str) -> bool:
    """The tool's probe artifact exists and is USABLE (a produced artifact
    is a capability fact, independent of the current install — a
    fail-open artifact is not)."""
    p = ws / _EVIDENCE_FILES.get(tool, f"evidence/{tool}.json")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return _probe_evidence_usable(tool, doc)


def _prescan(report, ws: Path, lane: str | None = None) -> dict:
    """The pre-scan retirement (the earlier flat-must-run ruling),
    re-scoped per lane: the
    probe battery is the LANE PROFILE's registry slice — in-lane probes
    get one uniform DIRECT capability-fact chain (toolchain item when
    present: PASS→available / WARN→degraded / FAIL→missing, else host
    tool presence, else probe-evidence presence, else missing); probes
    OUTSIDE the lane's battery are DROPPED at init, never emitted as
    WARN stubs (the 51job defect: a web workspace carrying apkid/die
    entries it can never satisfy). Facts, not rules; tier stays WARN."""
    items = {i.name: i for i in (getattr(report, "items", None) or [])}
    prescan: dict = {}
    try:
        import lane_profile
        battery = lane_profile.prescan_probes(lane)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # registry unreadable: fail-open wide
        warn("prescan_registry", f"{type(exc).__name__}: {exc}")
        battery = PRESCAN_TOOLS
    for tool in PRESCAN_TOOLS:
        if tool not in battery:
            continue  # out-of-lane probe: dropped, not a WARN stub
        item = items.get(tool)
        if item is not None:
            st = _status_name(item)
            prescan[tool] = {
                "state": _item_state(st),
                "tier": "WARN",
                "note": _item_note(item) if st == "FAIL" else
                        f"probe {st.lower()}",
            }
            continue
        path = _which_tool(tool)
        if path:
            prescan[tool] = {
                "state": "available",
                "tier": "WARN",
                "note": f"present at {path} (probed directly)",
            }
        elif _probe_evidence_present(Path(ws), tool):
            prescan[tool] = {
                "state": "available",
                "tier": "WARN",
                "note": f"{_EVIDENCE_FILES.get(tool, tool)} present "
                        f"(probe artifact exists)",
            }
        else:
            prescan[tool] = {
                "state": "missing",
                "tier": "WARN",
                "note": "not found and no probe evidence — install the "
                        "tool or dispatch the probe arm "
                        "(predict-before-try, #460)",
            }
    return prescan


def _obfuscation_prior(ws: Path) -> dict:
    """evidence/apkid.json → summary.obfuscator（#692 WP6 同键）。"""
    p = ws / "evidence" / "apkid.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        summary = data.get("summary") if isinstance(data, dict) else None
        rules = (summary or {}).get("obfuscator") if isinstance(
            summary, dict) else None
        return {"source": "evidence/apkid.json",
                "obfuscators": [str(r) for r in (rules or [])]}
    except (OSError, ValueError):
        return {"source": None, "obfuscators": []}


def _java_reachability(report, task_spec) -> dict:
    items = {i.name: i for i in (getattr(report, "items", None) or [])}
    fronts = {}
    for tool in JAVA_FRONTENDS:
        item = items.get(tool)
        fronts[tool] = _status_name(item) == "PASS" if item else False
    constraints = (task_spec or {}).get("constraints") or {}
    static_only = (constraints.get("dynamic_re") == "forbidden")

    if fronts["jadx"]:
        verdict = "reachable"
    elif fronts["baksmali"] or fronts["apktool"]:
        verdict = "degraded"
    else:
        verdict = "unreachable"

    note = (f"jadx={'yes' if fronts['jadx'] else 'no'} "
            f"baksmali={'yes' if fronts['baksmali'] else 'no'} "
            f"apktool={'yes' if fronts['apktool'] else 'no'}")
    if static_only and verdict != "reachable":
        note += ("; static-only workspace without a reachable java "
                 "frontend is a known dead end (#807) - degradate the "
                 "route or fix constraints")
    if task_spec is None:
        note += "; task_spec absent - constraints unknown at promise time"
    return {"verdict": verdict, "static_only": static_only,
            "note": note.strip()}


def build(report, task_spec, ws) -> dict:
    """纯函数：toolchain 报告 + task_spec + ws → promise dict。

    report duck-types toolchain.ToolchainReport（.items[].name/.status/.fix）。
    """
    ws = Path(ws)
    lane = _obligation_lane(task_spec, ws)
    promise: dict = {
        "generated_at": _now_z(),
        "lane": lane,
        "prescan": _prescan(report, ws, lane),
    }
    try:
        import lane_profile
        binary_face = lane_profile.has_binary_face(lane)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # registry unreadable: fail-open wide
        warn("binary_face_registry", f"{type(exc).__name__}: {exc}")
        binary_face = True
    if binary_face:
        promise["obfuscation_prior"] = _obfuscation_prior(ws)
        promise["java_reachability"] = _java_reachability(report, task_spec)
    promise["prescan_obligation"] = _prescan_obligation(task_spec, ws)
    return promise


# The T1 pre-scan artifacts (die.json / apkid.json) exist only on lanes
# whose analysis subject is a native binary — the obligation table is the
# LANE PROFILE registry's slice (lane_profile.obligation_artifacts —
# the single source). Owner ruling from the 51job live run (web lane): a web
# target NEVER produces die.json / apkid.json, so gating deep-analysis
# claims on them locks the workspace forever — the obligation must be
# lane-aware AND explicit either way (即使 web 车道用不上，也需显式落盘说明).
# NATIVE_OBLIGATION_LANES keeps its name as the legacy no-registry
# fallback (the legacy floor): lanes whose analysis subject is a native
# binary keep the full obligation when the registry itself is unreadable.
NATIVE_OBLIGATION_LANES = frozenset({"malware"})


def _obligation_lane(task_spec, ws: Path) -> str:
    """The workspace's declared lane; undeclared keeps the malware default
    (the pre-lane contract — lane_spec.DEFAULT_LEGACY)."""
    lane = (task_spec or {}).get("lane")
    if isinstance(lane, str) and lane.strip():
        resolved = lane.strip()
    else:
        try:
            import lane_spec
            declared = lane_spec.declared(ws)
            resolved = (declared.strip()
                        if isinstance(declared, str) and declared.strip()
                        else "malware")
        except (ImportError, yaml.YAMLError, OSError, ValueError, KeyError,
                TypeError, AttributeError, RecursionError) as exc:
            # yaml parse via lane_spec: deeply-nested YAML raises RecursionError
            print(f"intake-promise: WARN (fail-open) lane probe failed "
                  f"({type(exc).__name__}: {exc}) — defaulting to the "
                  f"malware lane obligation", file=sys.stderr)
            resolved = "malware"
    # the fail-open fallback must be LOUD — an out-of-registry lane
    # silently receiving the binary battery is how the lane-blindness
    # came back through the registry's back door.
    try:
        import lane_profile
        _prof, exact = lane_profile.profile_for(resolved)
        if not exact:
            print(f"intake-promise: WARN lane_profile fallback — lane "
                  f"{resolved!r} is not in the lane registry; the binary "
                  f"battery applies (fail-open to the legacy yaml)",
                  file=sys.stderr)
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # the WARN never blocks the promise
        print(f"intake-promise: WARN (fail-open) lane_profile probe failed "
              f"({type(exc).__name__}: {exc})", file=sys.stderr)
    return resolved


def _predict_before_try_on() -> bool:
    """The feature-prior activation switch (learning face, default OFF;
    the EX-5 replay A/B is the gate)."""
    import runtime_switches  # noqa: PLC0415 — lazy leaf import
    return runtime_switches.get_bool("KUNGLAO_PREDICT_BEFORE_TRY")


def _prescan_obligation(task_spec, ws: Path) -> dict:
    lane = _obligation_lane(task_spec, ws)
    if _predict_before_try_on():
        # probes are cost_tier=probe ARMS ranked by the feature prior's
        # expected-information-gain ordering — no fixed first-claim rule.
        # Fail-open: a broken feature_prior import uses the obligation
        # memo below.
        try:
            from rlvr import feature_prior as _fp
            features = _fp.features_from_workspace(ws)
            return {
                "lane": lane,
                "required": [],
                "ranked": _fp.rank_arms(features, {}),
                "note": "probes are cost_tier=probe arms ranked by the "
                        "feature prior (predict-before-try, #460 / #669 "
                        "retirement) - no fixed first-claim rule",
            }
        except (ImportError, OSError, ValueError, KeyError,
                TypeError, AttributeError) as exc:  # fail-open to the memo
            print(f"intake-promise: WARN (fail-open) probe-arm ranking "
                  f"unavailable ({type(exc).__name__}: {exc}) - "
                  f"obligation memo", file=sys.stderr)
    try:
        import lane_profile
        artifacts = list(lane_profile.obligation_artifacts(lane))
    except (ImportError, OSError, ValueError, KeyError,
            TypeError, AttributeError) as exc:  # registry unreadable: fixed floor
        warn("obligation_registry", f"{type(exc).__name__}: {exc}")
        artifacts = list(OBLIGATION) if lane in NATIVE_OBLIGATION_LANES else []
    if artifacts:
        return {
            "lane": lane,
            "required": artifacts,
            "note": "first claim must be the T1 pre-scan (#669) - "
                    "these artifacts gate deep-analysis claims",
        }
    return {
        "lane": lane,
        "required": [],
        "note": f"lane={lane}: native binary-identification artifacts "
                f"({', '.join(OBLIGATION)}) are NOT producible on this "
                f"lane and do NOT gate deep-analysis claims here - the "
                f"T1 pre-scan obligation is satisfied by lane-appropriate "
                f"evidence instead (explicit no-op per the 0.1.6 sweep; "
                f"#669)",
    }


def apply(ws, promise: dict) -> Path:
    """把 promise 合并进 task_spec.yaml `promise:` 键（不覆盖用户键）。

    task_spec 缺失 → runs/intake-promise.yaml（同一 schema）。
    task_spec 存在但不可解析 → PromiseError（fail-closed）。
    """
    ws = Path(ws)
    spec_path = ws / "task_spec.yaml"
    if spec_path.exists():
        try:
            spec = yaml.safe_load(
                spec_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise PromiseError(
                f"task_spec.yaml unparseable: {exc}") from exc
        if not isinstance(spec, dict):
            raise PromiseError(
                f"task_spec.yaml must be a YAML mapping, got "
                f"{type(spec).__name__}")
        spec["promise"] = promise
        spec_path.write_text(
            yaml.safe_dump(spec, allow_unicode=True, sort_keys=False),
            encoding="utf-8")
        return spec_path
    out = ws / "runs" / "intake-promise.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        yaml.safe_dump(promise, allow_unicode=True, sort_keys=False),
        encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI face: python intake_promise.py <ws> — which(1) 级探测落 promise。"""
    import argparse
    import shutil
    from types import SimpleNamespace

    ap = argparse.ArgumentParser(
        description="#813: write the intake promise block")
    ap.add_argument("workspace", type=Path)
    args = ap.parse_args(argv)
    ws = args.workspace

    probe_items = []
    for tool in JAVA_FRONTENDS + PRESCAN_TOOLS:
        ok = shutil.which(tool) is not None
        probe_items.append(SimpleNamespace(
            name=tool, status="PASS" if ok else "FAIL",
            fix=f"install {tool}"))
    promise = build(SimpleNamespace(items=probe_items), None, ws)
    path = apply(ws, promise)
    print(f"intake-promise: wrote {path}")
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
