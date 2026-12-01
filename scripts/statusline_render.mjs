#!/usr/bin/env node
// statusline_render.mjs — kunglao statusline v2 renderer (issue #142).
//
// DUAL-USE MAP (owner principle: every displayed metric is consumed by agent
// decisions AND informative to humans — display-only = decoration = cut).
// Every chip names its agent-side consumer; the computation is single-sourced
// in the producer / shared modules, never in this view layer:
//
//   chip                  human meaning                agent-side consumer
//   --------------------  ---------------------------  --------------------------------------
//   state glyph+label     loop phase at a glance       #634 noop-breaker stall fingerprint +
//   (cyan/amber/red)                                   #597/#754 liveness gates (dispatch +
//                                                      budget gates read the same inputs)
//   sparkline + %         a_t momentum as shape        a_t momentum + budget pacing (v_norm
//   (v_hist, v_norm)                                   series drives eta/budget extrapolation;
//                                                       producer-owned, tick-sampled)
//   H bits + trend        learning honesty (v rising   strategy-arbiter gear-shift signal —
//   (entropy_face)        while H flat = luck/fake)    the SAME h_bits/h_trend ride the tick
//                                                      report face (scripts/entropy_face.py);
//                                                      also gates exploration budget
//   rank chip (R:)        which action the sampler     #107 Thompson sample IS the dispatch
//   (rank_face)           puts first right now, and    order — kunglao-decide + the dispatch
//                         how old that ranking is     gate (worker_budget.check_priority) rank
//                                                      through the same seed; the rank_log ✖
//                                                      face is the fail-open emit crash made
//                                                      visible (issue 218)
//   health dots x3        oracle / retro / dormant     #473 completion-gate power (oracle),
//                         one-glance liveness          #38 backtrack gate (retro lag < 8),
//                                                      #127 detector liveness (no DORMANT)
//   task chip             who is working on what NOW   lib_kunglao worker-status protocol —
//   (now{claim,op})       (idle · last C-<id> parked)  the same scan feeds dispatch gate +
//                                                      capacity checks (check_workers_lt_3)
//   loop chips            the rl-v2 loop's live state  the #913 DecisionLoop's belief seam
//   (snap.loop: L/rid,    (lap·rollout, P(s) trend,    materializes the feed each lap —
//   P+arrow, [phase],     phase, pool, trust band)     the same ledger faces the selector/
//   pool, T:band)                                      terminator/settlement seams consume
//                                                      read (single source: the feed file)
//   flash (⚡, 5s)        milestone/state-change ping  producer-detected triggers the tick's
//                                                      action loop already acts on
//   eta (snapshot-level;  time remaining via flash    budget pacing (eta_ticks extrapolation,
//   not a v2 chip)        text "剩 ~Nt"                tuition_curve._slope)
//
// Designed, v0.2-gated — slots stay unimplemented until their decision
// consumers land: policy-belief chip (favored operator composition,
// #12/#13) and Class-2 event light (self-anchor/vacuous attempts, #130).
//
// The repo-side renderer: a PURE VIEW over the producer snapshot
// (<ws>/runs/.kunglao-statusline.json, written by scripts/statusline_snapshot.py).
// All kunglao data is producer-owned — this script reads the ONE snapshot
// JSON and nothing else on the kunglao side (zero spawn, zero raw-log reads;
// the external combined-statusline's direct rl-signals.jsonl read was the
// contract violation #142 removes, and its undefined `blocked` reference on
// the coarse path — a strict-mode ReferenceError that killed the whole
// statusline — is the crash class this renderer structurally cannot have:
// every field is read off the parsed snapshot with ?? fallbacks).
//
// Contract: read stdin JSON once, pass through to claude-hud verbatim (when
// present), then append the kunglao line to the LAST line (Claude Code
// renders only the last statusline line). Watchdog (three-valued, see the
// event-driven contract below the imports): fresh -> snapshot's own state
// face; stale within liveness policy -> IDLE face (dim, truthful — alive,
// no events); beyond policy or snapshot state "down" -> frozen red DOWN.
// Writes are event-driven only: heartbeat_touch refreshes the snapshot per
// tool use and the tick writes only after hosting a settlement; there is
// no fixed tick-cadence refresh (idle staleness is truthful).
//
// Line shape (owner-approved, issue #142):
//   ◈ analyzing ▂▄▆█ 42% H1.3b ●●● │ C-409 sign-algo probe ⚡CASE-GREEN
// Four-meaning palette ONLY (color IS data, no rainbow):
//   cyan = working (state)          green = learning/healthy (uptrend, H falling, solid dots)
//   amber = stall-suspect (H flat, retro-lag >= 8, DORMANT present)
//   red = broken (down, empty dot)
// Deleted as noise vs the external renderer: `CONVERGENCE HEALTH:` duplicate
// text, tick number, slope chip.

import { execFileSync } from 'node:child_process';
import { readFileSync, statSync, existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

// Event-driven contract (#142 refinement): snapshot WRITES happen on
// semantic events only — tool use via hooks/heartbeat_touch, plus
// event-driven settlement/rollup (the cockpit faces write right after their
// settlement block); RENDERS are free pulls. Beyond that the 5-min tick
// keeps its monitoring/breaker duties but is NO display dependency. An
// idle workspace writes nothing — stale is TRUTHFUL. Staleness is
// therefore THREE-VALUED, not binary — raw mtime
// age alone conflates "idle" (alive, no events — stale is TRUTHFUL) with
// "dead" (broken):
//   fresh                    -> render the snapshot's own state face
//   stale <= policy (idle)   -> alive+no-events: render the state machine's
//                               IDLE face (its own dim-blue-gray idle hue,
//                               never red)
//   stale > policy, or the   -> the liveness face says dead: DOWN, red,
//   snapshot itself is down     frozen (empty dots)
// Horizons mirror scripts/liveness_policy.py (renderer cannot import it):
const T_IDLE_MS = 5 * 60 * 1000;   // TICK_INTERVAL_DEFAULT_MIN — a full tick with zero tool events = idle
const T_DEAD_MS = 35 * 60 * 1000;  // HEARTBEAT_STALE_MINUTES — beyond liveness policy = dead
// Test seam: KUNGLAO_STATUSLINE_HUD='' disables the HUD passthrough so
// renderer tests are deterministic on machines that do have the plugin.
const HUD = process.env.KUNGLAO_STATUSLINE_HUD !== undefined
  ? process.env.KUNGLAO_STATUSLINE_HUD
  : `${process.env.HOME}/.claude/plugins/cache/claude-hud/claude-hud/0.1.0/dist/index.js`;

// Test seam: KUNGLAO_STATUSLINE_NOW_MS pins "now" (epoch ms) so staleness
// horizons can be sampled deterministically regardless of machine load —
// same test-only seam pattern as the HUD variable above. Unset = real clock.
const NOW_MS = process.env.KUNGLAO_STATUSLINE_NOW_MS !== undefined
  ? Number(process.env.KUNGLAO_STATUSLINE_NOW_MS)
  : Date.now();

const FLASH_WINDOW_MS = 5000; // 5s fade window (render-clock side, kept)

// Four-meaning palette (ANSI SGR; color IS data — no decorative hues).
// #212 terminal degradation (owner reference pattern): NO_COLOR or
// TERM=dumb selects the ASCII tier — the same readable line, zero escape
// sequences. (kunglao ships no truecolor tier: the four-meaning palette is
// ANSI 256 by design, so the degradation chain is color -> ASCII.)
const COLOR_OFF = process.env.NO_COLOR !== undefined
  || process.env.TERM === 'dumb';
const _plain = (s) => s;
const PALETTE = COLOR_OFF ? {
  cyan: _plain, green: _plain, amber: _plain, red: _plain, dim: _plain,
} : {
  cyan: (s) => `\x1b[36m${s}\x1b[0m`,
  green: (s) => `\x1b[32m${s}\x1b[0m`,
  amber: (s) => `\x1b[33m${s}\x1b[0m`,
  red: (s) => `\x1b[31m${s}\x1b[0m`,
  dim: (s) => `\x1b[2m${s}\x1b[0m`,
};
// State hue system (kept): glyph + label ride the snapshot's state color.
const STATE_HUE_FALLBACK = { analyzing: 140, toss: 190, idle: 220, stall: 45, down: 0, flawless: 48 };
const GLYPHS = { analyzing: '◈', toss: '◇', idle: '○', stall: '◌', down: '✖', flawless: '◉' };
const STATE_LABELS = {
  analyzing: 'analyzing', toss: 'tossing', idle: 'idle',
  stall: 'stall', down: 'DOWN', flawless: 'flawless',
};
const SPARK_CHARS = ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█'];

function readStdin() {
  try {
    return readFileSync(0, 'utf8');
  } catch {
    return '';
  }
}

function findSnapshot(startDir) {
  const start = resolve(startDir);
  // Probe DOWN one level first: session cwd is often the project root with
  // the workspace a child (known kunglao workspace dir names), then walk UP
  // from the dir (cwd may be inside the ws). Bounded, no globbing.
  const childDirs = ['analysis_workspace', 'malware-analysis-workspace'];
  for (const name of childDirs) {
    const p = join(start, name, 'runs', '.kunglao-statusline.json');
    if (existsSync(p)) return p;
  }
  let dir = start;
  for (let i = 0; i < 4; i++) {
    const p = join(dir, 'runs', '.kunglao-statusline.json');
    if (existsSync(p)) return p;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

// The chain HUD's data seam: the HUD reads ONLY the policy-state
// projection (extended with the chain/workers/budget/health/activity
// fields) — never a raw ledger. Same bounded walk as the snapshot.
function findPolicyState(startDir) {
  const start = resolve(startDir);
  const childDirs = ['analysis_workspace', 'malware-analysis-workspace'];
  for (const name of childDirs) {
    const p = join(start, name, 'runs', 'policy-state.json');
    if (existsSync(p)) return p;
  }
  let dir = start;
  for (let i = 0; i < 4; i++) {
    const p = join(dir, 'runs', 'policy-state.json');
    if (existsSync(p)) return p;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

// Sparkline of the last ~8 v_norm points (issue #142: momentum as shape).
// Normalized within the window — the shape is the signal, not the level.
function sparkline(vHist) {
  if (!Array.isArray(vHist)) return '';
  const vals = vHist.map((v) => Number(v)).filter((v) => Number.isFinite(v));
  if (vals.length === 0) return '';
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const span = hi - lo;
  return vals
    .map((v) => SPARK_CHARS[Math.min(7, Math.floor((((v - lo) / (span || 1)) * 7.99)))])
    .join('');
}

// Uptrend within the sparkline window: last point strictly above the first
// is learning (green); flat/declining is stall-suspect (amber).
function isUptrend(vHist) {
  if (!Array.isArray(vHist)) return false;
  const vals = vHist.map((v) => Number(v)).filter((v) => Number.isFinite(v));
  if (vals.length < 2) return false;
  return vals[vals.length - 1] > vals[0];
}

// Health dots: the snapshot's health_specs (computed Python-side — kunglao
// logic stays out of Node; #412 adds hooks/mcp/scheduler to the trio).
// ok -> green solid; suspect (dormant/unknown — #412 dormant is yellow at
// best) -> amber; broken (incl. STALE component source) -> red; down ->
// all red empty (broken face). Legacy snapshots (no health_specs) fall
// back to the #883 trio.
function healthDots(health, specs, down) {
  if (!health || typeof health !== 'object') return '';
  const h = health;
  const legacy = [
    { ok: h.oracle, suspect: false },
    { ok: h.retro, suspect: true },
    { ok: h.dormant, suspect: true },
  ];
  const rows = (Array.isArray(specs) && specs.length)
    ? specs.map((s) => ({ ok: !!s.ok, suspect: !!s.suspect }))
    : legacy;
  return rows
    .map(({ ok, suspect }) => {
      if (down) return PALETTE.red('○');
      if (ok) return PALETTE.green('●');
      return suspect ? PALETTE.amber('●') : PALETTE.red('●');
    })
    .join('');
}

// Current-task chip: `C-<id> <op short>` from the active worker; `idle ·
// last C-<id>` when parked. Producer truncates op to 24 chars; defensive
// re-trim here so the chip budget holds even on hand-built snapshots.
function taskChip(now) {
  if (!now || typeof now !== 'object') return '';
  const claim = typeof now.claim === 'string' ? now.claim.trim() : '';
  const op = typeof now.op === 'string' ? now.op.trim().slice(0, 24) : '';
  if (claim && op) return PALETTE.cyan(`${claim} ${op}`);
  if (claim) return PALETTE.cyan(`idle · last ${claim}`);
  return '';
}

function entropyBadge(snap) {
  if (typeof snap.h_bits !== 'number' || !Number.isFinite(snap.h_bits)) return '';
  const text = `H${snap.h_bits.toFixed(1)}b`;
  const trend = snap.h_trend;
  if (trend === 'falling') return PALETTE.green(text); // learning
  if (trend === 'rising') return PALETTE.red(text);    // luck/fake-progress alert
  return PALETTE.amber(text);                          // flat/unknown = suspect
}

// Issue 218 Thompson rank chip: the top action of the latest rank_feeds run
// (claim id + its sampled score), pure view over the producer's rank face.
// Fresh ranking = cyan (working face), aged past the producer's staleness
// budget = amber (stall-suspect: no recent ranking), and a failed emit =
// red marker INSTEAD of the chip — the fail-open crash is visible, never
// silent (the rank result itself was never disturbed). Absent = hidden.
function rankBadge(snap) {
  const log = snap.rank_log && typeof snap.rank_log === 'object' ? snap.rank_log : null;
  if (log && log.ok === false) return PALETTE.red('R✖');
  const rank = snap.rank && typeof snap.rank === 'object' ? snap.rank : null;
  if (!rank || typeof rank.claim !== 'string' || !rank.claim) return '';
  // A missing/unusable score hides the chip entirely — Number(null) === 0
  // once rendered a fabricated `R:C-2 0.00`, which is a value the producer
  // never computed (the absent face, never a placeholder).
  const score = typeof rank.score === 'number' && Number.isFinite(rank.score)
    ? rank.score
    : null;
  if (score === null) return '';
  const text = `R:${rank.claim} ${score.toFixed(2)}`;
  return rank.stale ? PALETTE.amber(text) : PALETTE.cyan(text);
}

// Issue 134 rho/Platt calibration chip: how well the dense progress proxy
// (rho) predicts the mechanical terminal anchor (z_self) — pure view over
// the producer's calibration face. ACTIVE = cyan `ρ-z e=<ece> n=<pairs>`
// (the data face is alive), DORMANT = amber `ρ-z DORMANT` (the sampler
// fires but pairs never settle — the loud #127 finding), NO_DATA/absent =
// hidden (the renderer hides absent segments, never a placeholder).
function calibrationBadge(snap) {
  const cal = snap.calibration && typeof snap.calibration === 'object'
    ? snap.calibration
    : null;
  if (!cal) return '';
  if (cal.status === 'DORMANT') return PALETTE.amber('ρ-z DORMANT');
  if (cal.status !== 'ACTIVE') return '';
  const ece = Number(cal.ece);
  const n = Number(cal.n_pairs);
  const text = `ρ-z e=${Number.isFinite(ece) ? ece.toFixed(2) : '?'}`
    + ` n=${Number.isFinite(n) ? n : '?'}`;
  return PALETTE.cyan(text);
}

// Verification-debt chip: the unverified-but-depended-on debt total the
// producer computes (leaf module) and ships as snap.vd. Positive debt =
// amber; above the producer's gate constant (the hot bit, computed
// Python-side — kunglao logic stays out of Node) = red. Zero or absent =
// hidden (the absent face, never a placeholder).
function vdBadge(snap) {
  const vd = snap.vd && typeof snap.vd === 'object' ? snap.vd : null;
  if (!vd) return '';
  const d = Number(vd.D);
  if (!Number.isFinite(d) || d <= 0) return '';
  const text = `vd:D=${d.toFixed(1)}`;
  return vd.hot ? PALETTE.red(text) : PALETTE.amber(text);
}

// #212 difficulty badge: calibrated tier preferred (the mounted calibration
// output), the raw-signals calibration score as fallback, the legacy string
// key last. Absent data = hidden segment, never a placeholder.
function difficultyBadge(snap) {
  const d = snap.difficulty_src && typeof snap.difficulty_src === 'object'
    ? snap.difficulty_src
    : null;
  if (d && d.tier) return PALETTE.amber(`D:${d.tier}`);
  if (d && Number.isFinite(Number(d.score))) {
    return PALETTE.amber(`D:${Number(d.score).toFixed(2)}`);
  }
  if (typeof snap.difficulty === 'string' && snap.difficulty) {
    return PALETTE.amber(`D:${snap.difficulty}`);
  }
  return '';
}

// #914 loop segments: the rl-v2 loop's live state — which lap, the
// current rollout, P(s) level + trend arrow, the phase tag, the pool
// size, the trust band. Data rides `snap.loop` (the loop-side feed
// face's materialized file, embedded by the producer verbatim — the
// renderer stays a dumb view over ONE snapshot). Closed color table,
// the entropy badge's precedent: rising = learning (green), falling =
// regress (red), flat = stall-suspect (amber). Every field is read
// with the Number(null) trap guarded (the rank chip's precedent): a
// null/absent lap never renders `L0`, a null p_level never renders
// `P0.00` — the absent face, never a fabricated value. Absent
// segments are hidden; a garbage section never kills the line.
const LOOP_TREND_ARROWS = { rising: '↑', falling: '↓', flat: '→' };

function loopSegments(loop) {
  if (!loop || typeof loop !== 'object' || Array.isArray(loop)) return [];
  const segs = [];
  const hasLap = Number.isFinite(Number(loop.lap)) && loop.lap !== null;
  const rid = typeof loop.rollout_id === 'string' ? loop.rollout_id.trim() : '';
  if (hasLap || rid) {
    const ridText = rid ? `·${rid.slice(0, 18)}` : '';
    segs.push(PALETTE.cyan(hasLap ? `L${Number(loop.lap)}${ridText}` : rid.slice(0, 18)));
  }
  const hasP = loop.p_level !== null && loop.p_level !== undefined
    && Number.isFinite(Number(loop.p_level));
  if (hasP) {
    const trend = typeof loop.p_trend === 'string' ? loop.p_trend : '';
    const arrow = LOOP_TREND_ARROWS[trend] ?? '';
    const text = `P${Number(loop.p_level).toFixed(2)}${arrow}`;
    segs.push(trend === 'rising' ? PALETTE.green(text)
      : (trend === 'falling' ? PALETTE.red(text) : PALETTE.amber(text)));
  }
  if (typeof loop.phase === 'string' && loop.phase.trim()) {
    segs.push(PALETTE.dim(`[${loop.phase.trim()}]`));
  }
  if (typeof loop.method_family === 'string' && loop.method_family.trim()) {
    segs.push(PALETTE.dim(loop.method_family.trim()));
  }
  const pool = loop.pool && typeof loop.pool === 'object' && !Array.isArray(loop.pool)
    ? loop.pool
    : null;
  const eps = pool ? Number(pool.episodes) : NaN;
  if (Number.isFinite(eps) && eps > 0) segs.push(PALETTE.dim(`pool${eps}`));
  if (typeof loop.trust_band === 'string' && loop.trust_band.trim()) {
    segs.push(PALETTE.dim(`T:${loop.trust_band.trim()}`));
  }
  return segs;
}

// #212 perf segments: claims progress (closed/total, LIVE ledger — the
// denominator grows as discovery registers claims), rolling win-rate
// (#156 settlement stream), worker liveness. Absent = hidden.
function perfSegments(perf) {
  if (!perf || typeof perf !== 'object') return [];
  const segs = [];
  const claims = perf.claims && typeof perf.claims === 'object' ? perf.claims : null;
  if (claims && Number(claims.total) > 0 && Number.isFinite(Number(claims.closed))) {
    segs.push(PALETTE.dim(`C${Number(claims.closed)}/${Number(claims.total)}`));
  }
  const wr = Number(perf.win_rate);
  if (Number.isFinite(wr) && wr > 0) {
    const text = `W${Math.round(wr * 100)}%`;
    segs.push(wr >= 0.5 ? PALETTE.green(text) : PALETTE.amber(text));
  }
  // #135 prediction hit-rate (cockpit display only — PRODUCE-only face).
  // Absent (null/undefined) hides; an explicit 0 is the alarm state and
  // MUST render (Number(null) is 0, so null is filtered by identity).
  const hr = perf.hit_rate;
  if (hr !== null && hr !== undefined && Number.isFinite(Number(hr))) {
    const pct = Math.round(Number(hr) * 100);
    const text = `HR${pct}%`;
    segs.push(pct >= 50 ? PALETTE.green(text)
                        : (pct > 0 ? PALETTE.amber(text)
                                   : PALETTE.red(text)));
  }
  const workers = perf.workers && typeof perf.workers === 'object' ? perf.workers : null;
  if (workers && Number(workers.total) > 0) {
    const active = Number.isFinite(Number(workers.active)) ? Number(workers.active) : 0;
    segs.push(active > 0
      ? PALETTE.cyan(`w${active}/${Number(workers.total)}`)
      : PALETTE.dim(`w0/${Number(workers.total)}`));
    // #244 floor: heartbeat-quiet waiting workers (傻等 face) — amber when
    // a wait went quiet past its claim's settlement window.
    const sw = Number(workers.stale_waiting);
    if (Number.isFinite(sw) && sw > 0) segs.push(PALETTE.amber(`sw${sw}`));
  }
  return segs;
}

function renderKunglao(snapPath, nowMs) {
  let snap;
  try {
    snap = JSON.parse(readFileSync(snapPath, 'utf8'));
  } catch {
    return '';
  }
  if (!snap || typeof snap !== 'object') return '';
  let mtime = 0;
  try {
    mtime = statSync(snapPath).mtimeMs;
  } catch {
    return '';
  }
  const ageMs = Math.max(0, nowMs - mtime);

  // Three-valued staleness (see the event-driven contract above): the
  // snapshot's own state field is the liveness face's verdict (producer
  // computes "down" from the heartbeat/ledger probes); mtime age only
  // separates fresh from idle-stale from beyond-policy dead.
  const snapState = typeof snap.state === 'string' ? snap.state : 'idle';
  const down = snapState === 'down' || ageMs > T_DEAD_MS;
  const idleStale = !down && ageMs > T_IDLE_MS;
  const state = down ? 'down' : (idleStale ? 'idle' : snapState);
  const stateLabel = STATE_LABELS[state] || 'idle';
  const glyph = GLYPHS[state] || '○';
  const hue = down ? 0
    : (idleStale ? STATE_HUE_FALLBACK.idle
                 : (snap.color?.hue ?? STATE_HUE_FALLBACK[state] ?? 220));
  const stateColor = COLOR_OFF
    ? _plain
    : (s) =>
      `\x1b[38;5;${Math.max(1, Math.min(230, Math.round((hue / 360) * 230) + 16))}m${s}\x1b[0m`;

  // Value: sparkline of v_hist + percent (fine v_norm preferred, coarse PQ
  // fraction as fallback). The coarse path is a FIRST-CLASS render, not an
  // afterthought: `blocked` and friends are always declared via ?? fallbacks
  // (the external renderer's undefined `blocked` on exactly this path was
  // the line-137 strict-mode crash).
  const vHist = Array.isArray(snap.v_hist) ? snap.v_hist : [];
  const sparks = sparkline(vHist);
  const trendUp = isUptrend(vHist);
  const pq = snap.pq && typeof snap.pq === 'object' ? snap.pq : {};
  const answered = Number.isFinite(Number(pq.answered)) ? Number(pq.answered) : 0;
  const total = Number.isFinite(Number(pq.total)) ? Number(pq.total) : 0;
  const blocked = Number.isFinite(Number(pq.blocked)) ? Number(pq.blocked) : 0; // always declared
  let pct = null;
  if (Number.isFinite(Number(snap.v_norm)) && Number(snap.v_norm) > 0) {
    pct = Number(snap.v_norm);
  } else if (total > 0) {
    pct = answered / total;
  }
  const valueColor = down ? PALETTE.red : (trendUp ? PALETTE.green : PALETTE.amber);
  let valueSeg = '';
  if (pct !== null) {
    const bar = '█'.repeat(Math.round(pct * 10)) + '░'.repeat(10 - Math.round(pct * 10));
    const barText = sparks ? `${sparks} ${(pct * 100).toFixed(0)}%` : `${bar} ${(pct * 100).toFixed(0)}%`;
    valueSeg = valueColor(barText);
  } else if (total > 0) {
    valueSeg = valueColor(`PQ ${answered}/${total}` + (blocked ? ` (blocked ${blocked})` : ''));
  }

  const badge = entropyBadge(snap);
  const rankSeg = rankBadge(snap);
  const calSeg = calibrationBadge(snap);
  const vdSeg = vdBadge(snap);
  const dots = healthDots(snap.health, snap.health_specs, down);
  const chip = taskChip(snap.now);
  const diff = difficultyBadge(snap);
  const perfSegs = perfSegments(snap.perf);
  const loopSegs = loopSegments(snap.loop);

  // Flash (5s window, kept): producer-detected triggers ship {seq, ts, text}.
  let flash = '';
  if (snap.flash?.text && snap.flash?.ts) {
    try {
      const t = Date.parse(snap.flash.ts);
      if (Number.isFinite(t) && nowMs - t < FLASH_WINDOW_MS) {
        flash = ` ${PALETTE.amber(`⚡${snap.flash.text}`)}`;
      }
    } catch { /* ignore */ }
  }

  const parts = [stateColor(`${glyph} ${stateLabel}`)];
  if (valueSeg) parts.push(valueSeg);
  if (badge) parts.push(badge);
  if (rankSeg) parts.push(rankSeg);
  if (calSeg) parts.push(calSeg);
  if (vdSeg) parts.push(vdSeg);
  if (diff) parts.push(diff);
  if (dots) parts.push(dots);
  if (perfSegs.length) parts.push(...perfSegs);
  if (loopSegs.length) parts.push(...loopSegs);
  if (chip) parts.push(PALETTE.dim('│'), chip);
  if (flash) parts.push(flash.trim());
  return parts.join(' ');
}

// The chain HUD: the FIXED one-line template over the
// policy-state projection's B2 fields (the single data seam):
//   ▶<claim> <w#> <age> │ R<n> s<k>/<total> │ BUD ▓▓▓░░ <p>% │ <flags>
// Honest-rendering law: a projection aged past the snapshot liveness
// policy renders DOWN; stale within policy renders the idle face (no
// live bar, no fabricated progress); resolved health flags vanish; a
// missing projection renders no segment at all. Density cap: this face
// is ONE line segment group on the statusline's last line (pinned by
// test); state rides the glyphs (▶ ✕ idle/down words), never color.
function compactAge(ageS) {
  const v = Math.max(0, Number(ageS) || 0);
  if (v < 60) return `${Math.floor(v)}s`;
  if (v < 3600) return `${Math.floor(v / 60)}m`;
  if (v < 86400) return `${Math.floor(v / 3600)}h`;
  return `${Math.floor(v / 86400)}d`;
}

function hudBudgetBar(pct) {
  const p = Math.max(0, Math.min(100, Math.round(Number(pct) || 0)));
  const filled = Math.round((p / 100) * 5);
  const bar = '▓'.repeat(filled) + '░'.repeat(5 - filled);
  return `BUD ${bar} ${p}%`;
}

function hudHealthFlags(health) {
  if (!health || typeof health !== 'object') return [];
  const flags = [];
  const rej = health.reject;
  if (rej && typeof rej === 'object' && Number(rej.n) > 0) {
    const max = Number.isFinite(Number(rej.max)) && rej.max !== null
      ? Number(rej.max)
      : '?';
    flags.push(`reject ${Number(rej.n)}/${max}`);
  }
  if (health.frozen) flags.push('FROZEN');
  const censored = Array.isArray(health.censored) ? health.censored : [];
  for (const cid of censored.slice(0, 3)) {
    if (typeof cid === 'string' && cid) flags.push(`censor ${cid}`);
  }
  return flags;
}

function chainHud(projPath, nowMs) {
  let proj;
  try {
    proj = JSON.parse(readFileSync(projPath, 'utf8'));
  } catch {
    return '';
  }
  if (!proj || typeof proj !== 'object') return '';
  let mtime = 0;
  try {
    mtime = statSync(projPath).mtimeMs;
  } catch {
    return '';
  }
  const ageMs = Math.max(0, nowMs - mtime);
  const claim = typeof proj.claim === 'string' && proj.claim
    ? proj.claim : '?';
  if (ageMs > T_DEAD_MS) return PALETTE.red(`▶${claim} chain DOWN`);
  if (ageMs > T_IDLE_MS) return PALETTE.dim(`▶${claim} chain idle`);

  const workers = proj.workers && typeof proj.workers === 'object'
    ? proj.workers : null;
  const chain = proj.chain && typeof proj.chain === 'object'
    ? proj.chain : null;
  const claimParts = [PALETTE.cyan(`▶${claim}`)];
  if (workers && Number.isFinite(Number(workers.active))) {
    claimParts.push(`w${Number(workers.active)}`);
  }
  if (chain && Number.isFinite(Number(chain.age_s))) {
    claimParts.push(compactAge(chain.age_s));
  }
  let out = claimParts.join(' ');
  const seg2 = [];
  if (Number.isFinite(Number(proj.round)) && proj.round !== null) {
    seg2.push(`R${Number(proj.round)}`);
  }
  if (chain && Number.isFinite(Number(chain.steps_done))) {
    const plan = Array.isArray(chain.plan) ? chain.plan : [];
    seg2.push(`s${Number(chain.steps_done)}${plan.length ? `/${plan.length}` : ''}`);
  }
  if (seg2.length) out += ` ${PALETTE.dim('│')} ${seg2.join(' ')}`;
  const budget = proj.budget && typeof proj.budget === 'object'
    ? proj.budget : null;
  if (budget && Number.isFinite(Number(budget.pct)) && budget.pct !== null) {
    out += ` ${PALETTE.dim('│')} ${PALETTE.amber(hudBudgetBar(budget.pct))}`;
  }
  const flags = hudHealthFlags(proj.health);
  if (flags.length) out += ` ${PALETTE.dim('│')} ${PALETTE.red(flags.join(' '))}`;
  return out;
}

function main() {
  const stdinText = readStdin();
  let hudOut = '';
  if (HUD) {
    try {
      if (existsSync(HUD)) {
        hudOut = execFileSync('node', [HUD], { input: stdinText, encoding: 'utf8', timeout: 8000 });
      }
    } catch {
      hudOut = '';
    }
  }

  const cwd = (() => {
    try {
      const j = JSON.parse(stdinText);
      return j?.workspace?.current_dir || process.cwd();
    } catch {
      return process.cwd();
    }
  })();

  const snapPath = findSnapshot(cwd);
  const projPath = findPolicyState(cwd);
  const kunglaoSeg = snapPath ? renderKunglao(snapPath, NOW_MS) : '';
  const chainSeg = projPath ? chainHud(projPath, NOW_MS) : '';
  // one physical line: the snapshot chips + the chain HUD share the
  // last line (the HUD density cap; Claude Code renders only it)
  const tail = [kunglaoSeg, chainSeg].filter(Boolean).join(' ');

  const lines = hudOut.replace(/\n+$/, '').split('\n').filter((l) => l !== '');
  if (!tail) {
    process.stdout.write(hudOut);
    return;
  }
  // kunglao metrics on their OWN last line (Claude Code renders only the
  // last statusline line); HUD lines stay above untouched.
  lines.push(tail);
  process.stdout.write(lines.join('\n') + '\n');
}

main();
