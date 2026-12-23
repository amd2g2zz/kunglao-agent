#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""route_capability.py — deterministic feature→capability router (issue #278 P4-b).

Same family as priority.py / feature_probe.py / tool-search.py: zero-LLM,
zero-network, stdlib-only (+ repo pyyaml). Reads the SAME state the rest of
the system owns (tools/_INDEX.yaml, claim-register.yaml, feature_probe JSON)
and creates NO new state files. The router is meta (like tool-search) and is
deliberately NOT registered in tools/_INDEX.yaml.

Inputs:
  features     feature_probe.py --json output, via --features-file <path>
               (canonical) or inline --features '<json>' (injectable)
  claim        --claim <claim-id> [--register <path>] reads the claim's
               statement from a claim-register.yaml; OR --claim-text
               "<description>" supplies intent text directly (mutually
               exclusive). --workspace <ws> locates the default register.
  --index      override the tool index (default tools/_INDEX.yaml)

Feature→capability rules (deterministic, fired in rule order):
  machine I386/AMD64 (0x14c/0x8664)    → static:disasm-check   (0.7 structural)
  overlay true                         → static:overlay        (0.7 structural)
  entropy >= 6.5                       → crypto:decode         (0.6 weak)
  import_hints crypt32/bcrypt/advapi   → crypto:decode         (0.9 exact)
  string_density >= 0.5 + packer mark  → anti-analysis         (0.6 weak)
  go markers (go.buildinfo/runtime.*)  → languages:go          (0.9 exact)

Claim-intent overlay keywords (word-boundary match; refine the recommendation):
  decrypt|decode → crypto:decode (0.9)   unpack → static:overlay (0.7)
  syscall → dynamic:syscall (0.8)        iat → static:disasm-check (0.8)
  go → languages:go (0.8)                vm|run|execute|detonate → dynamic:run (0.9)

CONFIDENCE FORMULA (documented contract):
  confidence = min(0.95, max(fired rule strengths)
                       + 0.05 * n_corroborations)
  where n_corroborations = |claim capabilities ∩ feature capabilities|.
  Rule-strength tiers: exact-signal 0.9 (crypto imports, go markers, dynamic
  intent, decrypt/decode intent), structural 0.7-0.8 (machine, overlay,
  syscall/iat/go intent), weak 0.6 (entropy alone, density+packer).
  Fallback (no rule fired): tools/tool-search.py --capability static:disasm
  subprocess (deterministic), confidence fixed at 0.4.

Output: JSON {recommendation: {chain, confidence, alternatives}, rationale,
agent_type, agent_rationale} or text. chain = concrete index tool names
resolved per capability (same prefix semantics as tool-search); capabilities
with no registered tool stay as capability queries. agent_type = recommended
specialist agent (issue #310) from the mechanical trigger table parsed out of
the `triggers:` frontmatter of agents/*.md — claim task domain x sample
features; None when no specialist fits (kunglao-worker allowed).
`capability_suggestions` (#692 WP6 deobf prior; #54 android toolchain
lighting) is a NON-BINDING prior list — it never alters the route.

Exit codes: 0 ok / 2 usage / 3 missing inputs.

Usage:
  python scripts/route_capability.py --features-file probe.json --json
  python scripts/route_capability.py --features '{"machine":"AMD64"}' \
      --claim-text "decrypt" --json
  python scripts/route_capability.py --claim C-1 --workspace ws --json
"""
from __future__ import annotations
# issue 275 batch-3: fail-open handlers leave ONE rate-limited trace —
# the canonical kunglao_log.warn.
from kunglao_log import emit
# canonical warn: ONE implementation (process-wide dedupe + ledger face)
from kunglao_log import debug, warn  # noqa: F401 — debug: the #944 demotion face
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

# #863 Family C: workspace resolution is single-sourced in ws_layout.
from ws_layout import resolve_quiet as _resolve_ws

# the web lane token route() branches on (the lane vocabulary itself is
# lane_spec's; this module only needs the one member)
_WEB_LANE = "web"

CONFIDENCE_CAP = 0.95
CORROBORATION_BONUS = 0.05
FALLBACK_CONFIDENCE = 0.4
FALLBACK_GUESS = "static:disasm"

ENTROPY_CRYPTO = 6.5
DENSITY_PACKER = 0.5
MACHINE_STATIC = {"i386", "amd64", "0x14c", "0x8664"}
CRYPTO_IMPORT_HINTS = ("crypt32", "bcrypt", "advapi")
PACKER_MARKERS = ("upx", "aspack", "pecompact", "mpress", "themida",
                  "vmprotect")
GO_MARKER_SUBSTR = "go.buildinfo"
GO_RUNTIME_PREFIX = "runtime."

# claim-intent keyword → (capability, strength). Dict order = firing order.
CLAIM_KEYWORDS = {
    "decrypt": ("crypto:decode", 0.9),
    "decode": ("crypto:decode", 0.9),
    "unpack": ("static:overlay", 0.7),
    "syscall": ("dynamic:syscall", 0.8),
    "iat": ("static:disasm-check", 0.8),
    "go": ("languages:go", 0.8),
}
DYNAMIC_INTENT = ("vm", "run", "execute", "detonate")

# ---- issue #54: android toolchain lighting (suggestion rows, non-binding) ----
# Owner ruling (#54): 不能强制 — we cannot force tool choice. These aliases
# NEVER fire a capability rule (CLAIM_KEYWORDS / feature rules above own the
# route): they only attach prior-shaped {capability, rationale} entries (the
# #692 WP6 deobf-prior shape) to the route output, naming the registered
# android tool a dispatch likely means and WHY. The chain, confidence and
# fired-rule rationale are never altered — the agent may ignore every
# suggestion (ZERO new REJECT paths).
#
# Matching: ASCII aliases are word-bounded on the lowered text (same
# discipline as the tool-first gate's ASCII boundary), CJK aliases substring-
# match (no word-boundary concept). Rationale = one plain line: the concrete
# tools/_INDEX.yaml tool + why it applies.
#
# Strong aliases light on their own. Weak aliases need a strong android
# anchor in the same text — "tls"/"签名" alone are PE TLS-table/Authenticode
# prose, but "tls" next to "apk" is android certificate pinning. Generic
# single words ("app", "java", "加密") are deliberately absent.
_ANDROID_SUGGESTION_ROWS: tuple[tuple[str, bool, str, str], ...] = (
    # (alias, strong, capability, one-line WHY)
    ("apk", True, "android:packer-fingerprint",
     "APK 样本 → apkid-prescan 先识别加固器/编译器，可省去盲扫"),
    ("apk安装包", True, "android:packer-fingerprint",
     "APK 安装包样本 → apkid-prescan 先识别加固器/编译器，可省去盲扫"),
    ("android app", True, "android:packer-fingerprint",
     "APK 样本 → apkid-prescan 先识别加固器/编译器，可省去盲扫"),
    ("加固", True, "android:packer-fingerprint",
     "加固/壳特征 → apkid-prescan 指纹在先，先认壳再定反编译路线"),
    ("加壳", True, "android:packer-fingerprint",
     "加壳特征 → apkid-prescan 指纹在先，先认壳再定反编译路线"),
    ("脱壳", True, "android:packer-fingerprint",
     "脱壳前 → apkid-prescan 先认壳，避免盲脱"),
    ("packer", True, "android:packer-fingerprint",
     "packer marker → apkid-prescan 先识别加固器/编译器"),
    ("so库", False, "android:packer-fingerprint",
     "native/so 路线前 → apkid-prescan 先看整体加固/混淆指纹"),
    ("native层", False, "android:packer-fingerprint",
     "native/so 路线前 → apkid-prescan 先看整体加固/混淆指纹"),
    (".so", False, "android:packer-fingerprint",
     "native/so 路线前 → apkid-prescan 先看整体加固/混淆指纹"),
    ("unpack", False, "android:packer-fingerprint",
     "apk 解包目标 → apkid-prescan 先识别加固器，再定脱壳/反编译路线"),
    ("jadx", True, "android:java-source",
     "DEX 目标 → jadx-decompile 出 Java 源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("反编译", True, "android:java-source",
     "DEX 目标 → jadx-decompile 出 Java 源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("dex", True, "android:java-source",
     "DEX 目标 → jadx-decompile 出 Java 源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("java-source", True, "android:java-source",
     "DEX 目标 → jadx-decompile 出 Java 源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("java源码", True, "android:java-source",
     "java 源码恢复 → jadx-decompile 出源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("java 源码", True, "android:java-source",
     "java 源码恢复 → jadx-decompile 出源码树（apk_mem_gate 过闸）；"
     "内存超限时 dexdc-decompile 兜底"),
    ("smali", True, "android:bytecode-truth",
     "字节码 1:1 truth → baksmali-xref 产 smali_index.json（类/方法/xref）"),
    ("baksmali", True, "android:bytecode-truth",
     "字节码 1:1 truth → baksmali-xref 产 smali_index.json（类/方法/xref）"),
    ("字节码", True, "android:bytecode-truth",
     "字节码 1:1 truth → baksmali-xref 产 smali_index.json（类/方法/xref）"),
    ("登录加密", False, "android:java-source",
     "APK + 加密目标 → apkid-prescan 先识别加固器（可省去盲扫），再 "
     "jadx-decompile 源码 + gitnexus-query 溯加密调用链"),
    ("加密逻辑", False, "android:java-source",
     "APK + 加密目标 → apkid-prescan 先识别加固器（可省去盲扫），再 "
     "jadx-decompile 源码 + gitnexus-query 溯加密调用链"),
    ("java加密", False, "android:java-source",
     "java 层加密目标 → jadx-decompile 源码 + gitnexus-query 溯加密调用链"),
    ("通信加密", False, "android:java-source",
     "通信加密目标 → jadx-decompile 源码 + gitnexus-query 溯请求封装/加密点"),
    ("login encryption", False, "android:java-source",
     "APK + login-encryption target → apkid-prescan first (skip blind "
     "sweeps), then jadx-decompile + gitnexus-query for the crypto chain"),
    ("okhttp", False, "android:java-source",
     "网络库特征 → jadx-decompile 后 gitnexus-query 定位请求封装与证书校验"),
    ("network library", False, "android:java-source",
     "网络库特征 → jadx-decompile 后 gitnexus-query 定位请求封装与证书校验"),
    ("抓包", False, "android:java-source",
     "抓包目标 → jadx-decompile 后 gitnexus-query 定位请求封装与证书校验"),
    ("签名", False, "android:java-source",
     "签名校验逻辑 → jadx-decompile 源码树里直接搜签名判断，避免盲扫"),
    ("签名校验", False, "android:java-source",
     "签名校验逻辑 → jadx-decompile 源码树里直接搜签名判断，避免盲扫"),
    ("certificate", False, "android:java-source",
     "certificate/pinning target on an android sample → jadx-decompile "
     "source + gitnexus-query for the check chain"),
    ("tls", False, "android:java-source",
     "TLS/证书校验目标 → jadx-decompile 源码树里搜 pinning/TrustManager"),
    ("ssl pinning", False, "android:java-source",
     "TLS/证书校验目标 → jadx-decompile 源码树里搜 pinning/TrustManager"),
    ("证书校验", False, "android:java-source",
     "TLS/证书校验目标 → jadx-decompile 源码树里搜 pinning/TrustManager"),
    ("frida", False, "android:java-source",
     "hook 点定位 → jadx-decompile 的类名/方法名是 frida/xposed 脚本的直接来源"),
    ("xposed", False, "android:java-source",
     "hook 点定位 → jadx-decompile 的类名/方法名是 frida/xposed 脚本的直接来源"),
    ("调用链", False, "android:semantic-query",
     "调用链/数据流问题 → 源码树 lazy-index 后用 gitnexus-query（Graph RAG）"),
    ("call chain", False, "android:semantic-query",
     "调用链/数据流问题 → 源码树 lazy-index 后用 gitnexus-query（Graph RAG）"),
    ("数据流", False, "android:semantic-query",
     "调用链/数据流问题 → 源码树 lazy-index 后用 gitnexus-query（Graph RAG）"),
)

DEFAULT_INDEX = Path(__file__).resolve().parent.parent / "tools" / "_INDEX.yaml"
DEFAULT_TOOL_SEARCH = Path(__file__).resolve().parent.parent / "tools" / \
    "tool-search.py"
DEFAULT_AGENTS_DIR = Path(__file__).resolve().parent.parent / "agents"

#: rollout-worker-topology: role agents are dispatched by protocol
#: position (verify / settle / init / verdict), never by claim routing. They
#: are excluded from the specialist table BY NAME even when their frontmatter
#: still carries a `triggers:` block.
ROLE_AGENTS = frozenset({"kunglao-redteam", "kunglao-settler",
                         "kunglao-init-worker", "verdict-scorer"})

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---", re.DOTALL)


def load_index(index_path: Path) -> list[dict]:
    """Load tools/_INDEX.yaml → list of raw entries (order preserved)."""
    data = yaml.safe_load(index_path.read_text(encoding="utf-8"))
    tools = data.get("tools") if isinstance(data, dict) else None
    return tools if isinstance(tools, list) else []


# ---------- issue #310: specialist trigger table (parsed from agents/*.md) ----------
# The mechanical table lives in the `triggers:` frontmatter of each
# agents/*.md definition — the agent LIST is the agents/ directory listing
# itself, so the table can never drift from the installed agents.
# Entry shape:
#   triggers:
#     pipeline_order: 4          # lower wins when several specialists fit
#     intent:                    # matched against the claim statement text
#       must_any: [regex, ...]   # any match (re.IGNORECASE) ...
#       exclude: [regex, ...]    # ... AND no exclude match
#     features:                  # matched against feature_probe output
#       language: {any_of: [Go]}
#       import_hints: {any_contains: [go.buildinfo]}


def _parse_frontmatter(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


def load_specialist_table(agents_dir: Path | None = None) -> list[dict]:
    """Mechanical specialist trigger table from agents/*.md `triggers:` blocks."""
    agents_dir = Path(agents_dir) if agents_dir else DEFAULT_AGENTS_DIR
    out: list[dict] = []
    if not agents_dir.is_dir():
        return out
    for p in sorted(agents_dir.glob("*.md")):
        fm = _parse_frontmatter(p)
        name = fm.get("name")
        triggers = fm.get("triggers")
        if not name or not isinstance(triggers, dict):
            continue
        # rollout-worker-topology: role agents are gate-only — never
        # claim-routing candidates, whatever their frontmatter says.
        if name in ROLE_AGENTS:
            continue
        order = triggers.get("pipeline_order")
        out.append({
            "name": name,
            "pipeline_order": order if isinstance(order, int) else 99,
            "intent": triggers.get("intent") or {},
            "features": triggers.get("features") or {},
        })
    return out


def _re_any(patterns, text: str) -> bool:
    if not patterns or not text:
        return False
    return any(re.search(p, text, re.IGNORECASE) for p in patterns)


def intent_matches(entry: dict, claim_text: str) -> bool:
    """True iff a must_any intent regex matches and no exclude regex matches."""
    intent = entry.get("intent") or {}
    if not _re_any(intent.get("must_any"), claim_text):
        return False
    return not _re_any(intent.get("exclude"), claim_text)


def _feature_value_matches(features: dict, key: str, cond: dict) -> bool:
    if key not in features:
        return False
    val = features[key]
    vals = val if isinstance(val, list) else [val]
    any_of = cond.get("any_of") or []
    if any_of:
        wanted = {str(a).strip().lower() for a in any_of}
        if any(str(v).strip().lower() in wanted for v in vals):
            return True
    any_contains = cond.get("any_contains") or []
    if any_contains:
        subs = [str(s).lower() for s in any_contains]
        for v in vals:
            sv = str(v).lower()
            if any(s in sv for s in subs):
                return True
    return False


def feature_matches(entry: dict, features: dict) -> bool:
    """True iff ANY feature condition key matches (alternatives, not conjunction)."""
    conds = entry.get("features") or {}
    if not conds or not features:
        return False
    for key, cond in conds.items():
        if isinstance(cond, dict) and _feature_value_matches(features, key, cond):
            return True
    return False


def recommend_agent_type(features: dict, claim_text: str,
                         specialists: list[dict]) -> tuple[str | None, list[str]]:
    """Deterministic specialist recommendation: the first specialist in
    pipeline_order whose intent matches the claim text (no exclude) OR whose
    feature conditions match. Returns (name | None, rationale lines);
    None means no specialist fits — kunglao-worker is allowed."""
    ordered = sorted(specialists, key=lambda s: s.get("pipeline_order", 99))
    for s in ordered:
        im = intent_matches(s, claim_text or "")
        fm = feature_matches(s, features or {})
        if im or fm:
            reasons = []
            if im:
                reasons.append(f"claim-intent matches {s['name']} trigger "
                               "(must_any hit, no exclude)")
            if fm:
                reasons.append(f"sample features match {s['name']} trigger")
            reasons.append(f"pipeline_order={s['pipeline_order']}")
            return s["name"], reasons
    return None, ["no specialist trigger matched — kunglao-worker allowed"]


def capability_matches(capability: str, query: str) -> bool:
    """Exact or prefix match on the capability tag (tool-search semantics)."""
    return capability == query or capability.startswith(query)


def resolve_capability(query: str, tools: list[dict]) -> list[str]:
    """Concrete tool names for a capability; the query itself when unregistered."""
    names = [t.get("name") for t in tools
             if t.get("name")
             and capability_matches(str(t.get("capability", "")), query)]
    return names or [query]


# ---------- issue #692 WP3: provider selection (design D3/D4) ----------

QUALITY_ORDER = {"high": 0, "mid": 1, "floor": 2}
MEM_GATE_JADX_OK = ("jadx-ok", "targeted-jadx")   # #670 verdicts that satisfy jadx
DEX_EXTS = (".apk", ".dex")


def _provider_health_mod():
    """Sibling import (tests load this module by file path)."""
    try:
        import provider_health  # noqa: PLC0415
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import provider_health  # noqa: PLC0415
    return provider_health


def _has_java_tree(ev: Path) -> bool:
    """Bounded walk (<=60 dirs, depth 3): any *.java under evidence/."""
    if not ev.is_dir():
        return False
    scanned = 0
    stack = [(ev, 0)]
    while stack and scanned < 60:
        d, depth = stack.pop()
        scanned += 1
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        if any(f.suffix == ".java" for f in entries if f.is_file()):
            return True
        if depth < 3:
            stack.extend((f, depth + 1) for f in entries if f.is_dir())
    return False


def _valid_gitnexus_marker(path: Path) -> bool:
    """#692 WP7: the lazy-index marker is SCHEMA-VALIDATED, not
    existence-checked - {source_root, indexed_at, tools} all present.
    A garbage or key-less file must not fake an index (stale markers
    stay blocked)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    return all(k in data for k in ("source_root", "indexed_at", "tools"))


def load_workspace_state(ws) -> dict:
    """Files-only workspace state for provider selection (design D2).

    NEVER runs environment probes (import/which) - a token without a
    workspace-state answer stays `unverified` downstream, never blocked.
    """
    ev = Path(ws) / "evidence"
    state: dict = {
        "mem_gate_verdict": None,
        "tool_probes": {},
        "source_tree": False,
        "gitnexus_index": False,
        "target_ext": None,
    }
    try:
        mg = json.loads((ev / "apk_mem_gate.json").read_text(
            encoding="utf-8"))
        state["mem_gate_verdict"] = (mg.get("verdict")
                                     if isinstance(mg, dict) else None)
    except FileNotFoundError as exc:
        # #944: the optional evidence file's absence is the normal
        # pre-signal state — stderr-only DEBUG, never a ledger row. A
        # file that exists but is corrupt stays WARN below.
        debug("load_workspace_state", f"evidence file absent: {exc}")
    except (OSError, ValueError) as exc:
        warn("load_workspace_state", f"{type(exc).__name__}: {exc}")
    try:
        probes = json.loads((ev / "tool-probes.json").read_text(
            encoding="utf-8"))
        if isinstance(probes, dict):
            state["tool_probes"] = probes
    except FileNotFoundError as exc:
        debug("load_workspace_state_2", f"evidence file absent: {exc}")
    except (OSError, ValueError) as exc:
        warn("load_workspace_state_2", f"{type(exc).__name__}: {exc}")
    state["gitnexus_index"] = _valid_gitnexus_marker(
        ev / "gitnexus_index.json")
    # #692 WP6: apkid obfuscator rules (the deobf COMPOSITION prior)
    try:
        apkid = json.loads((ev / "apkid.json").read_text(encoding="utf-8"))
        summary = apkid.get("summary") if isinstance(apkid, dict) else None
        rules = (summary or {}).get("obfuscator") if isinstance(
            summary, dict) else None
        state["apkid_obfuscators"] = [str(r) for r in (rules or [])]
    except (OSError, ValueError):
        state["apkid_obfuscators"] = []
    state["source_tree"] = (state["gitnexus_index"]
                            or _has_java_tree(ev))
    try:
        state["provider_failures"] = _provider_health_mod() \
            .recent_failures(Path(ws))
    except (ImportError, OSError, ValueError, KeyError, TypeError,
            AttributeError) as exc:
        warn("load_workspace_state_3", f"{type(exc).__name__}: {exc}")
        state["provider_failures"] = {}
    return state


def _eval_token(token: str, state: dict) -> tuple[str, str | None]:
    """("ok", None) | ("blocked", reason) | ("unverified", reason).

    The evaluator is TOLERANT (any registry data must resolve); the closed
    vocabulary is enforced at LINT time by tools/validate_index.py.
    """
    if token == "dex":
        ext = state.get("target_ext")
        if ext is None:
            return "ok", None  # target shape unknown: do not block
        if str(ext).lower() in DEX_EXTS:
            return "ok", None
        return "blocked", "target %s is not dex" % ext
    if token == "mem_budget_ok":
        verdict = state.get("mem_gate_verdict")
        if verdict is None:
            return ("unverified",
                    "mem_budget_ok: no apk_mem_gate verdict yet")
        if verdict in MEM_GATE_JADX_OK:
            return "ok", None
        return ("blocked",
                "mem budget verdict %s (#670 - jadx provider precondition, "
                "not a pipeline stage)" % verdict)
    if token in ("jadx_bin", "dexdc_wheel", "smali_toolchain", "jvm"):
        # `jvm` is a first-class precondition of the jadx provider (issue
        # 215): jadx is a Java program, and "no JVM" was answered from a
        # tool description in the field instead of probing the host — the
        # token reads the same workspace probe channel as jadx_bin, so a
        # probed-false JVM BLOCKS the provider rather than being assumed.
        probes = state.get("tool_probes") or {}
        if token not in probes:
            return ("unverified",
                    "%s: no tool-probes evidence" % token)
        if probes[token]:
            return "ok", None
        return "blocked", "%s: probe failed" % token
    if token == "source_tree":
        if state.get("source_tree"):
            return "ok", None
        return ("blocked",
                "no decompiled source tree under evidence/")
    if token == "gitnexus_index":
        if state.get("gitnexus_index"):
            return "ok", None
        return ("blocked",
                "needs lazy index build (marker "
                "evidence/gitnexus_index.json absent)")
    return "unverified", "%s: unknown token (tolerant evaluator)" % token


def select_providers(capability: str, tools: list[dict],
                     state: dict) -> dict:
    """Rank providers for one capability from workspace state (D3).

    quality desc -> cost_hint.mem_gb asc -> registry order; a recent
    provider-health failure (24h window) demotes below non-failed.
    Statuses: available | blocked(reason) | unverified(reason).
    Recommendation: first available, else first unverified, else None.
    """
    rows: list[tuple[dict, int]] = []
    for pos, t in enumerate(tools):
        if not t.get("provider") or capability not in (t.get("produces")
                                                       or []):
            continue
        quality = (t.get("quality") or {}).get(capability)
        entry = {
            "name": t.get("name"),
            "provider": t.get("provider"),
            "quality": quality,
            "cost": (t.get("cost_hint") or {}).get("mem_gb"),
            "status": "available",
            "recent_failure": False,
        }
        blocked = []
        unverified = []
        for token in t.get("requires") or []:
            verdict, reason = _eval_token(token, state)
            if verdict == "blocked":
                blocked.append("%s: %s" % (token, reason))
            elif verdict == "unverified":
                unverified.append("%s: %s" % (token, reason))
        blocked = "; ".join(blocked) or None
        unverified = "; ".join(unverified) or None
        if blocked is not None:
            entry["status"] = "blocked"
            entry["blocked_reason"] = blocked
        elif unverified is not None:
            entry["status"] = "unverified"
            entry["unverified_reason"] = unverified
        failure = (state.get("provider_failures") or {}).get(
            t.get("provider"))
        if failure:
            entry["recent_failure"] = True
            entry["failure_reason"] = failure.get("reason", "")
        rows.append((entry, pos))

    def _sort_key(item):
        e, pos = item
        mem = e["cost"] if isinstance(e["cost"], (int, float)) else 0.0
        return (1 if e["recent_failure"] else 0,
                QUALITY_ORDER.get(e["quality"], 9), mem, pos)

    rows.sort(key=_sort_key)
    ordered = [e for e, _ in rows]
    recommendation = next(
        (e["name"] for e in ordered if e["status"] == "available"), None)
    if recommendation is None:
        recommendation = next(
            (e["name"] for e in ordered if e["status"] == "unverified"),
            None)

    rationale = ["ranked %d provider(s) for %s: quality desc, cost asc, "
                 "registry order; recent failures demoted (24h window)"
                 % (len(ordered), capability)]
    for e in ordered:
        if e["status"] == "blocked":
            rationale.append("%s: blocked (%s)"
                             % (e["name"], e["blocked_reason"]))
        elif e["recent_failure"]:
            rationale.append("%s: recent failure demoted (%s)"
                             % (e["name"], e.get("failure_reason", "")))
        elif e["status"] == "unverified":
            rationale.append("%s: unverified (%s)"
                             % (e["name"], e["unverified_reason"]))
    return {"capability": capability, "providers": ordered,
            "recommendation": recommendation, "rationale": rationale}


def format_providers_text(result: dict) -> str:
    lines = ["capability: %s" % result["capability"],
             "recommendation: %s" % result["recommendation"]]
    for e in result["providers"]:
        mark = {"available": "OK", "blocked": "BLK",
                "unverified": "UNV"}[e["status"]]
        note = e.get("blocked_reason") or e.get("unverified_reason") or (
            "recent failure: %s" % e.get("failure_reason", "")
            if e["recent_failure"] else "")
        lines.append("  [%s] %s (quality=%s, cost=%sgb) %s"
                     % (mark, e["name"], e["quality"], e["cost"], note))
    lines.append("rationale:")
    lines.extend("  - %s" % r for r in result["rationale"])
    return "\n".join(lines)


def _dedupe(hits: list[tuple[str, float, str]]) -> list[tuple[str, float, str]]:
    """One entry per capability: max strength, first rule's reason."""
    best: dict[str, list] = {}
    order: list[str] = []
    for cap, strength, reason in hits:
        if cap not in best:
            best[cap] = [strength, reason]
            order.append(cap)
        elif strength > best[cap][0]:
            best[cap][0] = strength
    return [(cap, best[cap][0], best[cap][1]) for cap in order]


def feature_hits(features: dict) -> list[tuple[str, float, str]]:
    """Fire deterministic feature→capability rules over feature_probe output."""
    hits: list[tuple[str, float, str]] = []
    machine = str(features.get("machine", "") or "").lower()
    if machine in MACHINE_STATIC:
        hits.append(("static:disasm-check", 0.7,
                     f"machine {features.get('machine')} → "
                     "x86/x64 static disasm family"))
    if features.get("overlay"):
        hits.append(("static:overlay", 0.7,
                     "overlay bytes detected → static:overlay"))
    entropy = float(features.get("entropy") or 0.0)
    if entropy >= ENTROPY_CRYPTO:
        hits.append(("crypto:decode", 0.6,
                     f"high entropy {entropy:.2f} >= {ENTROPY_CRYPTO} → "
                     "crypto:decode (weak)"))
    hints = [str(h).lower() for h in (features.get("import_hints") or [])]
    crypto_marks = [h for h in hints if any(m in h for m in CRYPTO_IMPORT_HINTS)]
    if crypto_marks:
        hits.append(("crypto:decode", 0.9,
                     f"crypto import hints {crypto_marks[:3]} → crypto:decode"))
    density = float(features.get("string_density") or 0.0)
    packer_marks = [h for h in hints if any(m in h for m in PACKER_MARKERS)]
    if density >= DENSITY_PACKER and packer_marks:
        hits.append(("anti-analysis", 0.6,
                     f"string_density {density:.2f} + packer markers "
                     f"{packer_marks[:3]} → anti-analysis"))
    go_marks = [h for h in hints
                if GO_MARKER_SUBSTR in h or h.startswith(GO_RUNTIME_PREFIX)]
    if go_marks:
        hits.append(("languages:go", 0.9,
                     f"go markers {go_marks[:3]} → languages:go"))
    return hits


def _kw_hits(text: str, keywords: tuple[str, ...]) -> list[str]:
    lowered = (text or "").lower()
    return [k for k in keywords if re.search(rf"\b{re.escape(k)}\b", lowered)]


def claim_hits(text: str) -> list[tuple[str, float, str]]:
    """Claim-intent overlay: keyword → capability refinement hits."""
    hits: list[tuple[str, float, str]] = []
    for kw, (cap, strength) in CLAIM_KEYWORDS.items():
        if _kw_hits(text, (kw,)):
            hits.append((cap, strength, f"claim-intent: '{kw}' → {cap}"))
    for kw in _kw_hits(text, DYNAMIC_INTENT):
        hits.append(("dynamic:run", 0.9,
                     f"claim-intent: dynamic keyword '{kw}' → dynamic:run"))
        break
    return _dedupe(hits)


def _alias_in_text(alias: str, lowered_text: str) -> bool:
    """ASCII aliases word-bound on the lowered text; CJK aliases substring-
    match (Python \\b treats CJK as word chars, so \\b is meaningless there —
    same reason the tool-first gate uses an ASCII-only boundary)."""
    if alias.isascii():
        return re.search(
            rf"(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])",
            lowered_text) is not None
    return alias in lowered_text


def android_suggestions(claim_text: str, tools: list[dict]) -> list[dict]:
    """issue #54: non-binding android toolchain lighting for the route output.

    Owner ruling (#54): 不能强制 — suggestion ONLY, zero enforcement. The
    returned entries are the #692 WP6 deobf-prior shape (exactly
    {capability, rationale}; the rationale names the concrete registered
    android tool + why). They never fire a capability rule and never touch
    chain/confidence; [] for non-android dispatches (zero noise).
    """
    text = (claim_text or "").lower()
    if not text:
        return []
    anchor = False
    fired: list[tuple[str, str]] = []
    for alias, strong, cap, why in _ANDROID_SUGGESTION_ROWS:
        if _alias_in_text(alias, text):
            anchor = anchor or strong
            fired.append((cap, why))
    if not anchor:
        return []  # only weak/ambiguous aliases: not confidently android
    out: list[dict] = []
    seen: set[str] = set()
    for cap, why in fired:
        if cap in seen:  # first fired alias's rationale wins per capability
            continue
        seen.add(cap)
        out.append({"capability": cap, "rationale": why})
    return out


def _fallback() -> dict:
    """No rule fired: deterministic tool-search subprocess, confidence 0.4."""
    rationale = ["no feature/claim rule fired",
                 f"tool-search fallback: --capability {FALLBACK_GUESS}"]
    try:
        proc = subprocess.run(
            [sys.executable, str(DEFAULT_TOOL_SEARCH), "--capability",
             FALLBACK_GUESS, "--json"],
            capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace",
        )
        names = ([t.get("name") for t in
                  json.loads(proc.stdout).get("tools", [])]
                 if proc.returncode == 0 and proc.stdout else [])
        chain = [n for n in names if n] or [FALLBACK_GUESS]
        rationale.append(f"tool-search → {len(chain)} tool(s)")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        chain = [FALLBACK_GUESS]
        rationale.append(f"tool-search unavailable: {exc}")
    return {"recommendation": {"chain": chain,
                               "confidence": FALLBACK_CONFIDENCE,
                               "alternatives": []},
            "rationale": rationale,
            "agent_type": None,
            "agent_rationale": ["no specialist trigger matched — "
                                "kunglao-worker allowed"]}


def _deobf_prior(state: dict) -> list[dict]:
    """#692 WP6 (design D8): apkid's obfuscator tag raises the PRIOR that
    the deobf capabilities will be wanted — a prior ONLY: no chain
    reordering, no stage sequence. The agent COMPOSES string_decrypt
    (emulator) + dex_rewrite (dexlib2 rename) + re-decompile + re-index per
    claim in whatever order the claim needs."""
    rules = state.get("apkid_obfuscators") or []
    if not rules:
        return []
    named = ", ".join(rules[:3])
    return [
        {"capability": "android:string-decrypt",
         "rationale": "apkid obfuscator rules [%s] raise the "
                      "string-decrypt prior (#692 WP6 - compose dexdc "
                      "emulator per claim, no fixed stage order)" % named},
        {"capability": "android:dex-rewrite",
         "rationale": "apkid obfuscator rules [%s] raise the dex-rewrite "
                      "prior (#692 WP6 - dexlib2 rename is the only "
                      "persistent form; compose per claim)" % named},
    ]


def _attach_lighting(result: dict, claim_text: str, tools: list[dict],
                     ws) -> None:
    """Attach `capability_suggestions` — non-binding lighting only (#54
    android aliases + #692 WP6 deobf prior, android first). Additive: never
    touches chain/confidence/fired-rule rationale, and adds NO key when
    nothing fires (pre-#54 output shape preserved)."""
    suggestions = android_suggestions(claim_text, tools)
    if ws is not None:
        have = {s["capability"] for s in suggestions}
        for s in _deobf_prior(load_workspace_state(ws)):
            if s["capability"] not in have:
                suggestions.append(s)
    if suggestions:
        result["capability_suggestions"] = suggestions


def _web_route(features: dict, claim_text: str, tools: list[dict],
               agents_dir: Path | None, ws) -> dict:
    """The web lane's chain face: census rules -> chain recommendation,
    ABSTENTION when no rule fired (never the binary fallback face).

    No-rule-fired returns {recommendation: null, hand_to: "agent"} — a
    fabricated low-confidence chain pollutes telemetry and misleads the
    consumers that trust the confidence field. Every abstention with a
    known workspace emits `route_abstained` (lane + reason) — the
    agent's self-disposal IS the learning corpus for the future
    learnable router."""
    import web_chain  # sibling registry (lazy: web-only cost)

    agent_type, agent_rationale = recommend_agent_type(
        features, claim_text, load_specialist_table(agents_dir))
    hits = web_chain.route_web(features or {})
    if not hits:
        reason = ("no web rule fired for the census/features — the agent "
                  "self-disposes")
        result = {**web_chain.abstention(web_chain.WEB_LANE, reason),
                  "rationale": ["no web feature rule fired"],
                  "agent_type": agent_type,
                  "agent_rationale": agent_rationale}
        if ws is not None:
            try:
                emit(ws, "orchestrator", web_chain.ROUTE_ABSTAINED,
                     detail=f"lane=web reason={reason}")
            except RuntimeError as exc:
                # emit is never-raise by contract (its write face guards
                # OSError internally); RuntimeError is the injected
                # contract-violation face — telemetry never gates
                warn("route_web_emit", f"{type(exc).__name__}: {exc}")
        return result

    ordered = sorted(hits, key=lambda h: -h[1])
    top = max(s for _, s, _ in hits)
    confidence = round(min(CONFIDENCE_CAP, top), 2)
    chain: list[str] = []
    alternatives: list[str] = []
    for cap, strength, _ in ordered:
        target = chain if strength >= top else alternatives
        for entry in resolve_capability(cap, tools):
            if entry not in chain and entry not in alternatives:
                target.append(entry)
    rationale = [reason for _, _, reason in ordered]
    exact = sum(1 for _c, s, _ in ordered if s >= 0.9)
    if exact > 1:
        rationale.append(f"{exact} exact-band rule(s) fired")
    return {"recommendation": {"chain": chain, "confidence": confidence,
                               "alternatives": alternatives},
            "rationale": rationale,
            "agent_type": agent_type,
            "agent_rationale": agent_rationale}


def route(features: dict, claim_text: str, index_path: Path,
          agents_dir: Path | None = None,
          ws: Path | None = None, lane: str | None = None) -> dict:
    """Deterministic routing: feature rules + claim overlay → recommendation,
    plus the specialist agent_type recommendation (#310).

    #692 WP6: `ws` (optional — all pre-#692 callers omit it) adds the
    deobf composition prior (capability_suggestions) from apkid evidence.
    #54: android toolchain lighting joins the same suggestion list for
    android-flavored dispatches (no workspace needed). A prior only:
    chain/confidence are never altered by suggestions.

    lane="web" switches to the web chain face: census rules resolve to
    the registered web chains, no rule fired -> the abstention shape
    (never the binary fallback face — zero static:disasm output on the
    web lane). lane=None keeps the pre-lane behavior byte-identical
    (the general any-lane abstention face is a separate card's surface)."""
    if str(lane or "").strip().lower() == _WEB_LANE:
        return _web_route(features, claim_text, load_index(index_path),
                          agents_dir, ws)
    tools = load_index(index_path)
    fhits = feature_hits(features or {})
    chits = claim_hits(claim_text)
    all_hits = fhits + chits
    agent_type, agent_rationale = recommend_agent_type(
        features, claim_text, load_specialist_table(agents_dir))
    if not all_hits:
        result = _fallback()
        result["agent_type"] = agent_type
        result["agent_rationale"] = agent_rationale
        _attach_lighting(result, claim_text, tools, ws)
        return result

    corroborations = len({c for c, _, _ in fhits} & {c for c, _, _ in chits})
    top = max(s for _, s, _ in all_hits)
    confidence = round(min(CONFIDENCE_CAP,
                           top + CORROBORATION_BONUS * corroborations), 2)

    chain: list[str] = []
    seen: set[str] = set()
    for cap, _, _ in all_hits:
        for entry in resolve_capability(cap, tools):
            if entry not in seen:
                seen.add(entry)
                chain.append(entry)
    alternatives: list[str] = []
    for cap, strength, _ in all_hits:
        if strength >= top:
            continue
        for entry in resolve_capability(cap, tools):
            if entry not in seen and entry not in alternatives:
                alternatives.append(entry)

    rationale = [reason for _, _, reason in all_hits]
    if corroborations:
        rationale.append(f"claim-intent corroborates feature rules "
                         f"x{corroborations} "
                         f"(+{CORROBORATION_BONUS * corroborations:.2f})")
    result = {"recommendation": {"chain": chain, "confidence": confidence,
                                 "alternatives": alternatives},
              "rationale": rationale,
              "agent_type": agent_type,
              "agent_rationale": agent_rationale}
    _attach_lighting(result, claim_text, tools, ws)
    return result


def format_text(result: dict) -> str:
    rec = result.get("recommendation")
    if rec is None:
        lines = [f"router: ABSTAINED — hand to agent "
                 f"(lane={result.get('lane', 'unknown')}): "
                 f"{result.get('reason', '')}"]
    else:
        lines = [f"recommendation: chain=[{', '.join(rec['chain'])}] "
                 f"confidence={rec['confidence']:.2f}"]
        if rec["alternatives"]:
            lines.append(f"alternatives: [{', '.join(rec['alternatives'])}]")
    if result.get("agent_type"):
        lines.append(f"agent_type: {result['agent_type']}")
    lines.append("rationale:")
    lines.extend(f"  - {r}" for r in result["rationale"])
    if result.get("agent_rationale"):
        lines.append("agent_rationale:")
        lines.extend(f"  - {r}" for r in result["agent_rationale"])
    if result.get("capability_suggestions"):
        lines.append("capability_suggestions (non-binding lighting):")
        lines.extend(f"  - [{s['capability']}] {s['rationale']}"
                     for s in result["capability_suggestions"])
    return "\n".join(lines)


def _register_path(args: argparse.Namespace) -> Path:
    if args.register:
        return Path(args.register)
    return _resolve_ws(args.workspace) / "claim-register.yaml"


def _load_claim_text(args: argparse.Namespace) -> str:
    if not args.claim:
        return args.claim_text or ""
    reg_path = _register_path(args)
    if not reg_path.is_file():
        print(f"error: claim register not found: {reg_path}", file=sys.stderr)
        return None  # type: ignore[return-value]
    try:
        reg = yaml.safe_load(reg_path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        print(f"error: cannot read register {reg_path}: {exc}", file=sys.stderr)
        return None  # type: ignore[return-value]
    claims = reg.get("claims") if isinstance(reg, dict) else None
    claims = claims if isinstance(claims, list) else []
    for c in claims:
        if c.get("id") == args.claim:
            return c.get("statement", "") or ""
    print(f"error: claim {args.claim!r} not found in {reg_path}",
          file=sys.stderr)
    return None  # type: ignore[return-value]


def _load_features(args: argparse.Namespace):
    if args.features_file:
        p = Path(args.features_file)
        if not p.is_file():
            print(f"error: features file not found: {p}", file=sys.stderr)
            return None, 3
        try:
            features = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"error: cannot parse {p}: {exc}", file=sys.stderr)
            return None, 2
    else:
        try:
            features = json.loads(args.features)
        except ValueError as exc:
            print(f"error: invalid --features JSON: {exc}", file=sys.stderr)
            return None, 2
    if not isinstance(features, dict):
        print("error: --features must be a JSON object", file=sys.stderr)
        return None, 2
    return features, 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="deterministic feature→capability router "
                    "(issue P4-b)")
    ap.add_argument("--features-file", default=None,
                    help="feature_probe.py --json output file (canonical)")
    ap.add_argument("--features", default=None,
                    help="inline feature_probe JSON (injectable)")
    claim_group = ap.add_mutually_exclusive_group()
    claim_group.add_argument("--claim", default=None,
                             help="claim id; statement read from the register")
    claim_group.add_argument("--claim-text", default=None,
                             help="freeform claim intent text")
    ap.add_argument("--register", default=None,
                    help="claim-register.yaml path (default: "
                         "--workspace/claim-register.yaml)")
    ap.add_argument("--workspace", default=None,
                    help="workspace for state reads (default: "
                         "$PWD/malware-analysis-workspace or $PWD)")
    ap.add_argument("--index", default=None,
                    help="tool index yaml (default: tools/_INDEX.yaml)")
    ap.add_argument("--agents-dir", default=None,
                    help="agents dir with specialist trigger frontmatter "
                         "(default: agents/)")
    ap.add_argument("--capability", default=None,
                    help="direct provider-selection query: rank "
                         "providers for this capability tag from "
                         "--workspace state")
    ap.add_argument("--json", action="store_true",
                    help="emit JSON instead of text lines")
    args = ap.parse_args(argv)

    if args.capability:
        index_path = Path(args.index) if args.index else DEFAULT_INDEX
        if not index_path.is_file():
            print("error: index file not found: %s" % index_path,
                  file=sys.stderr)
            return 3
        tools = load_index(index_path)
        state = load_workspace_state(_resolve_ws(args.workspace))
        result = select_providers(args.capability, tools, state)
        if args.json:
            print(json.dumps({"providers": result}, ensure_ascii=False,
                             indent=2))
        else:
            print(format_providers_text(result))
        return 0

    if not args.features_file and not args.features:
        print("error: --features-file or --features required", file=sys.stderr)
        return 2

    features, code = _load_features(args)
    if features is None:
        return code
    claim_text = _load_claim_text(args)
    if claim_text is None:
        return 3

    index_path = Path(args.index) if args.index else DEFAULT_INDEX
    if not index_path.is_file():
        print(f"error: index file not found: {index_path}", file=sys.stderr)
        return 3
    try:
        lane = None
        ws_path = _resolve_ws(args.workspace)
        try:
            import lane_spec  # sibling vocabulary (lazy: declared only)
            lane = lane_spec.declared(ws_path)
        # RecursionError escapes lane_spec._read_spec's own yaml guard
        # (deeply-nested task_spec.yaml); the module-level yaml import
        # keeps the tuple evaluable even when the lazy lane_spec import
        # itself fails
        except (ImportError, OSError, ValueError, KeyError, TypeError,
                AttributeError, RecursionError, yaml.YAMLError) as exc:
            warn("route_lane_read", f"{type(exc).__name__}: {exc}")
        result = route(features, claim_text, index_path,
                       Path(args.agents_dir) if args.agents_dir else None,
                       ws=ws_path, lane=lane)
    except (OSError, yaml.YAMLError) as exc:
        print(f"error: cannot read index {index_path}: {exc}", file=sys.stderr)
        return 3

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    from _boot import force_utf8  # entry UTF-8 boot (_boot)
    force_utf8()
    sys.exit(main())
