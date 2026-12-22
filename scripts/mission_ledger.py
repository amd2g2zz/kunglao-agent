#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mission_ledger.py — #823-P1 主线欠账表 + V_m。

欠账表 = primary_questions × 三态（answered/blocked/unattempted），V_m 锚定
欠账表而非活动量——防傻性质：边角料 claims 全 PROVEN 而与 PQ 零关联时，
V_m 增量严格为 0（测试锚定，蓝图 §7.2）。

Shadow/live 边界（#104 修正，旧文"全程不改任何决策路径"已不准确）；
#107 再修正：priority_ratio 重建为 Thompson 排序后，本账本的派生量
（v_norm/d_slope_norm 及旧排序键首位）不再是任何排序输入——V_m 数据面
（init/value_m/update + cockpit/tuition 消费）保留，独立于排序层。

PQ 解析复用 convergence_check._parse_primary_questions（单一解析合同，
canonical/legacy/string/mapping 四形状），文本取自原始条目。
"""
from __future__ import annotations

import json
from pathlib import Path

import yaml

BETA = 0.3
_LEDGER_REL = "runs/mission_ledger.yaml"
_TERMINAL_STAMPED = {"PROVEN"}


from harness_common import utc_now_z as _utc_now  # #863 Family F: single source (was a local def)
from harness_common import utc_now  # #14 IN_PROGRESS freshness clock (claim_expiry-aligned)
from status_defs import PARTIAL_STATUSES as _PARTIAL_STATUSES  # #14 single source (#34)
from status_defs import IN_PROGRESS_STATUSES as _IN_PROGRESS_STATUSES
from kunglao_log import warn  # canonical warn: ONE implementation


# ---- #14 sub-PQ progress granularity ---------------------------------------
# Per-claim credit weights — POLICY constants (values are tunable, not law);
# each carries its one-line rationale.
CREDIT_TERMINAL = 1.0    # PROVEN/VERIFIED settled with stamped evidence — full credit.
CREDIT_PARTIAL = 0.5     # PARTIALLY-VERIFIED: evidence, no independent verification — half.
CREDIT_ACTIVE = 0.25     # IN_PROGRESS with recent activity: work in flight — quarter.
CREDIT_OPEN = 0.0        # OPEN / untouched in-flight: no movement — credit nothing.
ACTIVE_FRESH_HOURS = 24  # "recent" = claim_expiry stale window; past it, in-flight work is dead.
DAMP_HARD = 0.75         # hard tier: damp 25% — an open PQ on hard hides real remaining work.
DAMP_MAX = 0.5           # max tier: strongest damping — max open PQs overstate the most.
DAMP_NONE = 1.0          # easy/medium/unknown/missing: no damping (absence ≠ difficulty, #15).
# settlement-family terminals; others stay 0.0 (PROVEN-only settlement, #69).
_CREDIT_FULL = frozenset({"PROVEN", "VERIFIED"})
_BAR_WIDTH = 10          # progress_report --progress bar cells per PQ row.


def _parse_pqs(task_spec: dict) -> list[dict]:
    """欠账表条目：[{id, question, ...}]，四形状 + 校验合同与 decide 一致。"""
    raw = task_spec.get("primary_questions")
    if raw is None or raw == [] or raw == {}:
        return []
    if not isinstance(raw, list) and not isinstance(raw, dict):
        raise ValueError(
            f"mission_ledger: primary_questions must be list/mapping, "
            f"got {type(raw).__name__}")
    (list(raw.items()) if isinstance(raw, dict)
             else list(enumerate(raw)))
    pqs = []
    if isinstance(raw, dict):
        for k, v in raw.items():
            if not isinstance(k, str) or not k:
                raise ValueError(f"mission_ledger: bad PQ key {k!r}")
            pqs.append({"id": k, "question": v if isinstance(v, str) else k})
        return pqs
    # 列表形状：校验合同复用 convergence_check（含 legacy one-key/canonical）
    from convergence_check import _parse_primary_questions as _ppq
    questions, err = _ppq({"primary_questions": raw})
    if err:
        raise ValueError("mission_check: " + err.replace(
            "primary_questions", "mission primary_questions"))
    for item, (qid, need) in zip(raw, questions):
        if isinstance(item, str):
            pqs.append({"id": qid, "question": item})
        elif isinstance(item, dict):
            text = (item.get("question") or item.get("q")
                    or need or qid)
            pqs.append({"id": qid, "question": text})
    return pqs


def init(ws, task_spec: dict | None = None) -> dict:
    """从 primary_questions 机械生成欠账表（幂等：已存在则拒绝重写）。"""
    ws = Path(ws)
    if task_spec is None:
        p = ws / "task_spec.yaml"
        task_spec = (yaml.safe_load(p.read_text(encoding="utf-8"))
                     if p.exists() else {})
    task_spec = task_spec or {}
    pqs = _parse_pqs(task_spec)
    led = {
        "mission": {
            "pqs": [dict(p, state="unattempted", coverage=0.0,
                         answered_by=[], blocker=None, wake=None,
                         weight=1.0) for p in pqs],
            "beta": BETA,
            "history": [],
            "feature_used": bool(pqs),
        }
    }
    dest = ws / _LEDGER_REL
    if dest.exists():
        raise FileExistsError(f"mission_ledger already initialized: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(yaml.safe_dump(led, allow_unicode=True, sort_keys=False),
                    encoding="utf-8")
    return led


def load(ws) -> dict:
    return yaml.safe_load(
        (Path(ws) / _LEDGER_REL).read_text(encoding="utf-8")) or {}


def _save(ws, led: dict) -> None:
    (Path(ws) / _LEDGER_REL).write_text(
        yaml.safe_dump(led, allow_unicode=True, sort_keys=False),
        encoding="utf-8")


def _pq(led: dict, pq_id: str) -> dict:
    for p in led.get("mission", {}).get("pqs", []):
        if str(p.get("id")) == str(pq_id):
            return p
    raise ValueError(f"mission_ledger: unknown PQ id {pq_id!r}")


def update(ws) -> dict:
    """PROVEN claim 的 answers_question 归属 → PQ answered/coverage 1.0。

    幂等：重复 update 不改状态（history 只由 value_m 追加）。
    """
    led = load(ws)
    reg_path = Path(ws) / "claim-register.yaml"
    reg = (yaml.safe_load(reg_path.read_text(encoding="utf-8"))
           if reg_path.exists() else {}) or {}
    for c in (reg.get("claims") or []):
        if (c.get("status") or "").upper() not in _TERMINAL_STAMPED:
            continue
        aq = c.get("answers_question")
        if not aq:
            continue
        try:
            pq = _pq(led, aq)
        except ValueError:
            continue  # 未知 PQ 引用：不计入（边角料归属不入账）
        pq["state"] = "answered"
        pq["coverage"] = 1.0
        pq["blocker"] = None
        pq["wake"] = None
        if c.get("id") not in (pq.get("answered_by") or []):
            pq.setdefault("answered_by", []).append(c.get("id"))
    _save(ws, led)
    return led


def mark_blocked(ws, pq_id: str, blocker: str, wake: str) -> dict:
    """blocked 必带 blocker + wake_condition（蓝图 §7.1），缺失即拒绝。"""
    if not (blocker and str(blocker).strip()):
        raise ValueError("mission_ledger.mark_blocked: blocker required")
    if not (wake and str(wake).strip()):
        raise ValueError("mission_ledger.mark_blocked: wake_condition required")
    led = load(ws)
    pq = _pq(led, pq_id)
    if pq.get("state") == "answered":
        raise ValueError(f"mission_ledger: PQ {pq_id!r} already answered; "
                         f"blocked mark refused")
    pq["state"] = "blocked"
    pq["blocker"] = str(blocker)
    pq["wake"] = str(wake)
    pq["coverage"] = 0.0
    _save(ws, led)
    return led


def _claim_last_activity(claim: dict):
    """Single source: claim_expiry.last_activity_for (same field order); lazy
    import keeps mission_ledger importable without the telemetry chain."""
    from claim_expiry import last_activity_for
    return last_activity_for(claim or {})


def claim_credit(claim: dict, now=None) -> float:
    """#14 per-claim credit ladder (pure; constants above carry the rationale).

    PROVEN/VERIFIED → 1.0; PARTIALLY-VERIFIED family → 0.5; IN_PROGRESS with
    recent (or unknown-age) worker activity → 0.25; everything else → 0.0.
    Unknown activity counts as fresh (claim_expiry precedent: unknown age is
    never staleness); other terminal statuses credit 0.0 because settlement
    authority is PROVEN-only (PR #69) — understates rather than overstates.
    """
    st = ((claim or {}).get("status") or "").upper()
    if st in _CREDIT_FULL:
        return CREDIT_TERMINAL
    if st in _PARTIAL_STATUSES:
        return CREDIT_PARTIAL
    if st in _IN_PROGRESS_STATUSES:
        last = _claim_last_activity(claim)
        if last is None:
            return CREDIT_ACTIVE
        ref = now or utc_now()
        age_h = (ref - last).total_seconds() / 3600.0
        if age_h <= ACTIVE_FRESH_HOURS:
            return CREDIT_ACTIVE
    return CREDIT_OPEN


def _damping_for(tier: str | None) -> float:
    """#14 difficulty damping: only hard/max damp; missing/unknown → none."""
    return {"hard": DAMP_HARD, "max": DAMP_MAX}.get(
        (tier or "").lower(), DAMP_NONE)


def pq_progress(pq: dict, claims: list, now=None,
                tier: str | None = None) -> dict:
    """#14 sub-PQ progress (pure, no IO).

    progress = max(1.0 if answered else 0.0, credit / max(1, claim_count)
    × damping). Settlement (state answered, PR #69) stays authoritative at
    exactly 1.0 and is never damped; unresolved PQs earn fractional credit
    from their linked claims (answers_question == pq id) — edge claims with
    no link stay out (the #823 anti-stupid rule, extended). Damping applies
    ONLY to the unresolved fraction on hard/max tiers so remaining work is
    understated, not overstated; missing difficulty → undamped.
    """
    answered = pq.get("state") == "answered"
    linked = [c for c in (claims or [])
              if str(c.get("answers_question") or "") == str(pq.get("id"))]
    credit = sum(claim_credit(c, now) for c in linked)
    frac = credit / max(1, len(linked))
    damping = DAMP_NONE if answered else _damping_for(tier)
    progress = min(max(1.0 if answered else 0.0, frac * damping), 1.0)
    return {"progress": round(progress, 6), "credit": round(credit, 6),
            "claim_count": len(linked), "damping": damping,
            "damped": damping != DAMP_NONE}


def read_difficulty_tier(ws) -> str | None:
    """Difficulty tier for #14 damping: evidence/difficulty.json first, then
    the ``difficulty:`` key difficulty_calibration.mount() copies into
    task_spec.yaml (#16 open-loop contract, both mounts canonical). Missing,
    unreadable, or non-mapping → None (no damping; absence is never scored
    as difficulty — #15 gap rule)."""
    ws = Path(ws)
    doc = None
    p = ws / "evidence" / "difficulty.json"
    if p.exists():
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = None
    if not isinstance(doc, dict):
        try:
            spec = (yaml.safe_load(
                (ws / "task_spec.yaml").read_text(encoding="utf-8")) or {})
        except (OSError, yaml.YAMLError):
            return None
        doc = spec.get("difficulty") if isinstance(spec, dict) else None
    tier = doc.get("tier") if isinstance(doc, dict) else None
    return str(tier) if tier else None


def progress_face(ws, now=None) -> dict:
    """#14 read-only progress face (no history append, no ledger write).

    {"progress_fraction": Σw·progress/Σw ∈ [0,1] (Σw<=0 → 0.0),
     "per_pq": [{id, state, progress, credit, claim_count, damping,
                 damped, weight}]}. Never raises on a missing claim register
    or difficulty evidence — those degrade to zero-credit / undamped.
    """
    led = load(ws)
    pqs = led.get("mission", {}).get("pqs", [])
    reg = Path(ws) / "claim-register.yaml"
    claims = []
    if reg.exists():
        try:
            claims = ((yaml.safe_load(reg.read_text(encoding="utf-8"))
                       or {}).get("claims")) or []
        except yaml.YAMLError:
            claims = []
    tier = read_difficulty_tier(ws)
    rows = []
    total_w = 0.0
    weighted = 0.0
    for p in pqs:
        w = float(p.get("weight", 1.0))
        row = pq_progress(p, claims, now=now, tier=tier)
        rows.append(dict(id=p.get("id"), state=p.get("state"),
                         weight=w, **row))
        total_w += w
        weighted += w * row["progress"]
    return {"progress_fraction":
            round(weighted / total_w, 6) if total_w > 0 else 0.0,
            "per_pq": rows}


def _oracle_case_links(ws) -> list[tuple[str, str]]:
    """#133: (case_id, target_pq) pairs over the workspace's ARMED oracle
    case set. Single source: priority_ratio._load_oracle_cases — the SAME
    reader the #107 Thompson case face consumes, so the value gate and the
    ranker can never disagree about which cases belong to a PQ. Fail-open
    contract inherited (no dir -> []; a broken case doc is skipped, not
    signal)."""
    from priority_ratio import _load_oracle_cases
    return _load_oracle_cases(Path(ws))


def _oracle_status_map(ws) -> dict[str, str] | None:
    """#133: case_id -> runner status (pass|fail|pending) off the
    oracle-status/1 verdict file, via the convergence DRAIN probe's own
    reader (one schema face — no drift with the acceptance gate). None =
    the file is PRESENT but unreadable: fail-closed, a corrupt verdict
    never grants green (the contradiction-gate posture — unreadable
    acceptance evidence cannot silently re-enable the value it checks)."""
    from convergence_check import _load_oracle_status
    face = _load_oracle_status(Path(ws))
    if face.get("error"):
        return None
    return {c["id"]: c["status"] for c in face["cases"]}


def oracle_credit_gate(pq_id, case_links: list[tuple[str, str]],
                       status_map: dict[str, str] | None) -> bool | None:
    """#133 coverage-credit gate (pure): may an answered PQ take full credit?

    True  = every armed case bound to this PQ is green (runner pass).
    False = armed but at least one case is NOT green — fail, pending (any
            instrumentation state; "unknown" is never "pass", #108 A), a
            case added after the last runner run, or an unreadable verdict
            file. The PQ is "claimed but unproven", priced at the
            blocked-tier credit.
    None  = no armed case bound to this PQ — nothing to reconcile against
            (Phase 0/1 tasks): keep current behavior.
    """
    armed = [cid for cid, tpq in case_links if tpq == str(pq_id)]
    if not armed:
        return None
    if status_map is None:
        return False
    return all(status_map.get(cid) == "pass" for cid in armed)


# ---------- per-round V factor vector (the 2026-09-04 operator ruling) ----------

def _round_index_safe(ws) -> int:
    """The vector's round axis: the convergence ledger's raw
    snapshot-row count (priority_ratio.round_index — THE tick axis; no
    second counter). Fail-open to 0: the vector is telemetry and never
    breaks settlement."""
    try:
        from priority_ratio import round_index
        return int(round_index(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("mission_ledger.round_index", f"{type(exc).__name__}: {exc}")
        return 0


def _cost_tokens_safe(ws) -> float:
    """Cumulative token spend (the settlement family's cost-event rows,
    tuition_curve single source). Fail-open to 0.0."""
    try:
        from tuition_curve import cost_state
        return float(cost_state(Path(ws))["spent"])
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("mission_ledger.cost_tokens", f"{type(exc).__name__}: {exc}")
        return 0.0


def factor_vector(ws, v_norm: float, pqs: list[dict]) -> dict:
    """The FULL per-round factor vector (the issue-comment YAML shape,
    2026-09-04 ruling):

        {round, v_norm, oracle_pass, checks_impl, pq_cov: {pq: coverage},
         events: {dispatch, verify, confirmed_with_diff, toss},
         cost_tokens, cost_rounds}

    Sources (all existing, all mechanical):
      round            — the convergence tick (round_index, no second axis);
      oracle_pass      — armed oracle cases green (the oracle-status face);
      checks_impl      — armed oracle cases DECLARED (implemented, not
                         necessarily passing — the D_t w_impl face);
      pq_cov           — per-PQ coverage off the ledger itself;
      events           — signal-stream penalty inputs (dispatch / verify /
                         confirmed_with_diff / toss) over the append-order
                         window since the previous vector's ``signals_rows``
                         cursor (machine-independent, no wall clock); toss
                         is DERIVED (a dispatch whose claim never sees a
                         later deliver row — delivery not yet reconciled);
      cost_tokens      — cumulative spend (cost-event rows);
      cost_rounds      — 1 (the unit semantic: one value_m call = one round);
      signals_rows     — the stream cursor at sample time (additive
                         bookkeeping for the next window).

    The penalty APPLICATION to V is the v0.2 controller's job — only the
    DATA lands here."""
    import signals_stream
    pqs = pqs or []
    hist_prev = 0
    try:
        led = load(ws)
        for h in reversed(led.get("mission", {}).get("history") or []):
            if isinstance(h, dict) and "signals_rows" in h:
                hist_prev = int(h["signals_rows"])
                break
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            yaml.YAMLError, RecursionError) as exc:
        warn("mission_ledger.signals_cursor",
             f"{type(exc).__name__}: {exc}")
        hist_prev = 0
    armed: list[tuple[str, str]] = []
    try:
        armed = _oracle_case_links(ws)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("mission_ledger.oracle_links", f"{type(exc).__name__}: {exc}")
        armed = []
    oracle_pass = 0
    if armed:
        status_map = _oracle_status_map(ws)
        if status_map:  # None = PRESENT but unreadable: fail-closed, no green
            oracle_pass = sum(1 for cid, _ in armed
                              if status_map.get(cid) == "pass")
    pq_cov = {}
    for p in pqs:
        try:
            pq_cov[str(p.get("id"))] = round(float(p.get("coverage", 0.0) or 0.0), 6)
        except (TypeError, ValueError):
            pq_cov[str(p.get("id"))] = 0.0
    return {
        "round": _round_index_safe(ws),
        "v_norm": round(float(v_norm), 6),
        "oracle_pass": int(oracle_pass),
        "checks_impl": len(armed),
        "pq_cov": pq_cov,
        "events": signals_stream.penalty_counts(ws, after_rows=hist_prev),
        "cost_tokens": round(_cost_tokens_safe(ws), 4),
        "cost_rounds": 1,
        "signals_rows": signals_stream.count_rows(ws),
    }


def value_m(ws, now=None) -> dict:
    """V_m + A_t。history 只由此函数追加（增量结算即时入账）。

    #10 归一化（additive，raw 字段原样保留）：
      - v_norm = v_m / Σweight ∈ [0,1]（欠账表条目自带 weight，缺省 1.0；
        未加权工作区 Σweight == len(pqs)；Σweight <= 0 → 0.0，不除零）。
      - a_t_norm = v_norm 的每轮增量（上一 history 点的 v_norm 为基线；
        legacy 点缺 v_norm 时按 prev_v_m/Σweight 推导）。
    单位语义：密度按结算轮计——一次 value_m() 调用 = 一条 history 点 =
    一轮；全程无 wall-clock 参与（墙钟 ETA 由 rho_checkpoint.eta_min /
    statusline tick 面单独承载，不与 V_m 混用）。
    #14 sub-PQ 进度（additive，raw 字段原样保留）：新增顶层
    progress_fraction（Σw·progress/Σw）与 per_pq_progress 列表
    （每行 id/state/weight/progress/credit/claim_count/damping/damped）。
    per_pq 行保持 #10 原样投影（byte-identical 守卫在
    test_vm_normalization_10）——进度绝不写进 raw 面；V_m/A_t 数学原样
    不动——欠账结算仍是唯一权威；``now`` 仅参与 IN_PROGRESS 新鲜度
    分类，不入 V_m 单位。
    #133 value-currency reconciliation（additive，raw 字段原样保留）：
    v_m 的 PLAN 货币与 oracle 红/绿的 ACCEPTANCE 事实对账——answered PQ
    的全额 coverage credit 需其 armed oracle cases 全绿（runner status
    face: runs/oracle-status.json, oracle-status/1）。全绿 → 全额
    w*coverage（原样）；任一 armed case 非绿（fail / pending / 未判 /
    verdict 文件不可读——fail-closed）→ 阻断档信贷 β*w（"claimed but
    unproven"）。无 armed case 的 PQ 保持原行为（Phase 0/1：无从对账）。
    PQ→case 归链复用 #107 Thompson case face 的同一 reader（cases/
    target_pq），价值闸门与排序层永不各自为政。新增对齐投影
    v_oracle/v_oracle_norm：只给 oracle-green PQ（answered 且全绿）计
    credit——v_norm 高 + v_oracle 低 = 叙事通胀的常设暴露面（#129 消费）。
    history 行 ADDITIVE 携带 v_oracle/v_oracle_norm；raw v_m 数学、raw
    返回键、raw history 字段全部原样。
    """
    led = load(ws)
    beta = float(led.get("mission", {}).get("beta", BETA))
    pqs = led.get("mission", {}).get("pqs", [])
    tier = read_difficulty_tier(ws)
    reg = Path(ws) / "claim-register.yaml"
    claims = []
    if reg.exists():
        try:
            claims = ((yaml.safe_load(reg.read_text(encoding="utf-8"))
                       or {}).get("claims")) or []
        except yaml.YAMLError:
            claims = []
    v_m = 0.0
    v_oracle = 0.0
    total_w = 0.0
    weighted_progress = 0.0
    pq_rows = []
    per_pq = {}
    answered_ids = [str(p.get("id")) for p in pqs
                    if p.get("state") == "answered"]
    # #133: the acceptance face is read only when there is something to
    # reconcile — no answered PQ (or no armed case set) touches oracle IO.
    case_links = _oracle_case_links(ws) if answered_ids else []
    status_map = (_oracle_status_map(ws)
                  if (case_links and answered_ids) else {})
    for p in pqs:
        w = float(p.get("weight", 1.0))
        total_w += w
        cov = float(p.get("coverage", 0.0))
        st = p.get("state")
        oracle_green = None
        if st == "answered":
            oracle_green = oracle_credit_gate(p.get("id"), case_links,
                                              status_map)
            # None (no armed case) keeps the full credit; False (armed,
            # not all green) damps to the blocked-tier credit.
            contrib = w * cov if oracle_green is not False else beta * w
        else:
            contrib = beta * w if st == "blocked" else 0.0
        v_m += contrib
        if oracle_green:
            v_oracle += w * cov
        row = pq_progress(p, claims, now=now, tier=tier)
        weighted_progress += w * row["progress"]
        pq_rows.append(dict(id=p.get("id"), state=st, weight=w, **row))
        per_pq[str(p.get("id"))] = {"state": st,
                                    "contrib": round(contrib, 6)}
    progress_fraction = (round(weighted_progress / total_w, 6)
                         if total_w > 0 else 0.0)
    v_norm = max(0.0, min(1.0, v_m / total_w)) if total_w > 0 else 0.0
    # #133 aligned projection: only oracle-green PQs carry acceptance value.
    v_oracle_norm = (max(0.0, min(1.0, v_oracle / total_w))
                     if total_w > 0 else 0.0)
    hist = led.get("mission", {}).get("history") or []
    prev = float(hist[-1].get("v_m", 0.0)) if hist else 0.0
    if hist and "v_norm" in hist[-1]:
        prev_norm = float(hist[-1]["v_norm"])
    else:
        prev_norm = (prev / total_w) if total_w > 0 else 0.0
    a_t = v_m - prev
    a_t_norm = v_norm - prev_norm
    # The history point carries the FULL factor vector — legacy keys
    # first and UNTOUCHED (byte-identical values, the additive discipline
    # of the normalization/reconciliation/progress precedents), the
    # vector keys appended after. The vector is fail-open by
    # construction: a telemetry gap degrades its fields, never the
    # settlement.
    vector = factor_vector(ws, v_norm, pqs)
    hist.append({"ts": _utc_now(), "v_m": round(v_m, 6),
                 "v_norm": round(v_norm, 6),
                 "v_oracle": round(v_oracle, 6),
                 "v_oracle_norm": round(v_oracle_norm, 6),
                 **vector})
    led["mission"]["history"] = hist
    _save(ws, led)
    n_answered = sum(1 for p in pqs if p.get("state") == "answered")
    n_blocked = sum(1 for p in pqs if p.get("state") == "blocked")
    n_unattempted = sum(1 for p in pqs if p.get("state") == "unattempted"
                        )
    return {"v_m": round(v_m, 6), "prev_v_m": prev, "a_t": round(a_t, 6),
            "v_norm": round(v_norm, 6), "a_t_norm": round(a_t_norm, 6),
            "total_weight": round(total_w, 6),
            # #133 additive: acceptance currency + its normalized face —
            # v_norm - v_oracle_norm is the standing inflation gap.
            "v_oracle": round(v_oracle, 6),
            "v_oracle_norm": round(v_oracle_norm, 6),
            "progress_fraction": progress_fraction,
            "per_pq_progress": pq_rows,
            "per_pq": per_pq, "answered": n_answered,
            "blocked": n_blocked, "unattempted": n_unattempted}


# ------------------------------------------------------ issue 380 P3: settle API
# The V_m cadence gate LIVES HERE now (was the retired tick face's
# value_m) so every host that samples the mission history —
# the heartbeat cockpit block AND the eval runner's session-end settle —
# shares ONE cadence semantic instead of growing a second un-gated
# sampler (the issue 380 P3-7 finding: settle_factor_sample called value_m()
# directly, distorting the d_slope windows the gate exists to protect).

MISSION_HISTORY_MIN_GAP_MIN = 30  # heartbeat cadence (liveness_policy's
# MISSION_SETTLE_MIN); duplicated as a module default ONLY for the
# fail-open path — the real constant is imported below when available.

try:
    from liveness_policy import MISSION_SETTLE_MIN as _MISSION_SETTLE_MIN
except ImportError:  # pragma: no cover — the policy module is repo-local
    _MISSION_SETTLE_MIN = MISSION_HISTORY_MIN_GAP_MIN


def history_due(ws) -> bool:
    """True when a new V_m history point is DUE under the shared cadence
    gate (issue 8 origin; issue 380 P3-7 made it the single source both hosts use).

    value_m appends history on EVERY call — un-gated, a 5-min tick cadence
    would spam runs/mission_ledger.yaml and flatten the d_slope that
    statusline computes over the last-5 window. The gate samples at most
    once per MISSION_SETTLE_MIN (liveness_policy), EXCEPT when the signal
    stream has new rows since the newest point's cursor: a settle that
    would drop pending dispatch accounting loses information, not just
    cadence, so it is always due (the issue 334 settle face's live-effect —
    late dispatches must be counted). The gate is therefore
    information-lossless: it suppresses only no-new-signal samples inside
    the window.

    Gate rule (reads the history schema this module owns: entries are
    {ts, v_m, ...} samples, {ts, action: repin, ...} repins):
      - no V_m entry yet                         -> due (first sample)
      - new signal rows since the newest cursor  -> due (pending accounting)
      - newest V_m entry older than the window   -> due
      - newest V_m entry undated                 -> not due (hand-seeded/
        repin-era ledger, cadence unknown — zero-noise: never spam an
        unknown ledger)
      - any read/parse failure                   -> not due (the gate
        never fails its host)
    """
    try:
        import signals_stream
        import datetime
        led = load(ws) or {}
        hist = [h for h in ((led.get("mission") or {}).get("history") or [])
                if isinstance(h, dict) and "v_m" in h]
        if not hist:
            return True
        newest = hist[-1]
        try:
            cursor = int(newest.get("signals_rows") or 0)
        except (TypeError, ValueError):
            cursor = 0
        if signals_stream.count_rows(ws) > cursor:
            return True
        ts = newest.get("ts")
        if not ts:
            return False
        last = datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        age = datetime.datetime.now(datetime.timezone.utc) - last
        return age >= datetime.timedelta(minutes=_MISSION_SETTLE_MIN)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, yaml.YAMLError, RecursionError) as exc:
        warn("mission_ledger.history_due", f"{type(exc).__name__}: {exc}")
        return False


def settle(ws) -> dict | None:
    """Explicit V_m settle face (issue 380 P3-7): ONE history point under the
    shared cadence gate (history_due). Hosts (heartbeat cockpit, eval
    runner session-end) call THIS, never value_m directly, so no second
    un-gated sampler can reappear. Returns the value_m result, or None
    when the gate says not due (no sample, no state change)."""
    if not history_due(ws):
        return None
    return value_m(ws)


# The epoch kwarg below is a pure passthrough to kunglao_log.emit — the
# column IS the tick axis (the convergence ledger's raw snapshot-row
# count; emit inherits it whenever the kwarg is omitted). This module is
# exempted from the single-axis producer audit ONLY as this passthrough
# shape: no second counter or mission-round number may be routed into the
# column — a value here must be a tick, or absent (then emit stamps the
# tick anyway). The audit test pins this exemption shape.
def emit_snapshot(ws, epoch: int | None = None, arm: str | None = None,
                  hypothesis_ref: str | None = None) -> None:
    """mission 覆盖快照走 #818 schema（version 自动 git SHA）。Never-raises
    语义继承 kunglao_log.emit（写失败降级 stderr）。"""
    try:
        import kunglao_log
        val = value_m(ws)
        detail = json.dumps({
            "v_m": val["v_m"], "prev_v_m": val["prev_v_m"],
            "a_t": val["a_t"], "answered": val["answered"],
            "blocked": val["blocked"], "unattempted": val["unattempted"],
            # #10 additive: normalized value + per-round normalized delta
            "v_norm": val["v_norm"], "a_t_norm": val["a_t_norm"],
            "total_weight": val["total_weight"],
            # #133 additive: acceptance currency + the inflation gap face
            "v_oracle": val["v_oracle"],
            "v_oracle_norm": val["v_oracle_norm"],
            # #14 additive: sub-PQ progress aggregate (see value_m)
            "progress_fraction": val["progress_fraction"],
        }, ensure_ascii=False)
        kunglao_log.emit(ws, "mission_ledger", "mission_snapshot",
                         detail=detail, arm=arm, epoch=epoch,
                         hypothesis_ref=hypothesis_ref)
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError, RuntimeError, yaml.YAMLError,
            RecursionError) as exc:
        warn("mission_ledger.snapshot", f"{type(exc).__name__}: {exc}")


def repin(ws, add=(), remove=(), note: str | None = None) -> dict:
    """#868 意愿类信号：欠账表 delta re-pin（最后者赢，历史留痕）。

    已答 PQ 不被重置；remove 连同其作答一并移除；add 幂等（已存在跳过）。
    """
    led = load(ws)
    mission = led.get("mission", {})
    pqs = mission.get("pqs", [])
    for rid in remove:
        pqs[:] = [p for p in pqs if str(p.get("id")) != str(rid)]
    existing = {str(p.get("id")) for p in pqs}
    for pid in add:
        if str(pid) in existing:
            continue
        pqs.append(dict(id=str(pid), question=str(pid), state="unattempted",
                        coverage=0.0, answered_by=[], blocker=None,
                        wake=None, weight=1.0))
        existing.add(str(pid))
    mission.setdefault("history", []).append({
        "ts": _utc_now(), "action": "repin",
        "add": [str(a) for a in add], "remove": [str(r) for r in remove],
        "note": note})
    _save(ws, led)
    return led
