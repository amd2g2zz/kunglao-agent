# Tasks: wire-terminal-delivery

## 1. Production terminal delivery face

- [x] 1.1 `scripts/rlvr/terminal_delivery.py`: register read, `undelivered()`,
      `deliver()` (oracle cadence → score_workspace → verdict.json → judge →
      task rows → terminal record → unified log).
- [x] 1.2 Seed the package facade (`scripts/rlvr/__init__.py` module line +
      export).
- [x] 1.3 Run the delivery from the decide face's terminal judgment and from
      the listen loop's exit (`event_loop.terminal_deliver`).

## 2. Partial delivery and the loud terminal record

- [x] 2.1 Non-terminal claims produce `partial: true` in the verdict marker
      and `status: partial` in `runs/terminal-delivery.json`; per-PQ
      `answered`/`gap` entries and `analysis_verdict.unresolved` carry the
      answered/unresolved split.
- [x] 2.2 One unified-log row per claim names the partial state (claim id +
      unresolved list); one stderr line carries the block.

## 3. Completion interlock (TTL-independent for queued work)

- [x] 3.1 `ExitCode.UNDELIVERED = 8` in `scripts/hook_exit_codes.py` + the
      completion-gate semantics row.
- [x] 3.2 `hooks/completion_gate.py`: queued-work face; expired-or-active
      Stop with non-terminal claims runs the partial delivery and refuses
      loudly; explicit pause and delivered missions pass.
- [x] 3.3 #613 preserved: no auto-renew, no state write; the expiry warning
      remains `hook_activation`'s one-shot face.

## 4. Instruction surface and SDD artifacts

- [x] 4.1 rc=20 disclosure in `skills/kunglao-agent/SKILL.md` (under the
      40,960-byte cap).
- [x] 4.2 This OpenSpec change validates `--strict`.

## 5. Verification

- [x] 5.1 `tests/test_terminal_delivery_1199.py`: converging (verdict, judge,
      oracle_verdict=pass), stalled (partial + loud), expired+active Stop
      refusal, pause/no-workspace pass-through, exit code registry.
- [x] 5.2 Closure-bench mapping: A11 (production caller + verdict v11 +
      judge rc 0 + rollout oracle_verdict=pass) and A12 (partial verdict +
      loud terminal record) pass end-to-end; see the handoff note.
