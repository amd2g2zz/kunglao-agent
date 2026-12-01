# Tasks

- [x] RED-first test suite `tests/test_rl_subskill_card_c.py` (store schema, culling, injection face, observation ledger, admission funnel, dual-target distill, wiring, audit row) — captured failing first (ImportError on subskill_store)
- [x] `scripts/rlvr/subskill_store.py` — store, observation ledger, admission funnel, injection + version faces
- [x] `scripts/rlvr/playbook_distill.py` — the additive dual-target contract (split-before-gate, per-share addressing, observation record, additive `subskill` result key)
- [x] `scripts/eval_loop_runner.py` — additive injection section, `subskill=True` arming, admitted-write telemetry row
- [x] `scripts/runtime_switches.py` — declare `KUNGLAO_SUBSKILL_ROOT`
- [x] `scripts/rlvr/consolidated_ledger.py` — pre-seed `rollout-subskill-distill/1`
- [x] `devkit/liveness_fingerprints.json` — `subskill-bank-admitted` entry
- [x] `tests/test_devkit_feedback_loop_772.py` — the live-workspace contract grew the fingerprint's fired row
- [x] deploy manifest regenerated (`--write`) and verified (`--verify`: 670 entries OK)
- [x] openspec change valid under `--strict`
- [ ] Review gate + PR to dev (integrator leg)
