# Tasks

## 1. The instrument

- [x] 1.1 `scripts/mock_round_harness.py`: the loop driver over public
  faces (select -> dispatch -> act -> stop -> rule -> settle -> decide
  -> tick stub -> emit), the scenario script format
  (mock-round-scenario/1: produce | fail | die), the round-fixed clock
  (no wall clock in verdicts)
- [x] 1.2 The S1-S5 checklist emitter: `round-verdict/1` rows + one
  durable doc per round under `runs/round-verdict/`, machine-
  independent evidence only
- [x] 1.3 The F1-F4 fault hooks (real-environment faults) + the
  ringing/no-pollution receipts in the round summary
- [x] 1.4 The ablation runner (`--ablation`): two fixture workspaces,
  the shipped uniform switch on the off arm, the weight vectors + the
  total-variation delta, the in-place S3 annotation
- [x] 1.5 The #1117 tick-summary join stub (host="decide", explicit
  pending row while the face is unmerged)

## 2. The fixture unit

- [x] 2.1 `tests/fixtures/mock-unit-v1/`: the workspace template
  (task_spec with the intake anchors + pq-dispatch, the 2-claim
  register with the C-002 depends_on C-001 edge, evidence/blob.bin +
  die.json, oracle-authoring/case-doc.yaml + strict-era client.py)

## 3. Tests (RED first, then GREEN)

- [x] 3.1 `tests/test_mock_round_harness.py`: 11 tests — the success
  S1/S2/S4/S5 wiring, the refuted-polarity round, the byte-identical
  replay, the F1 ringing, the F2 loud + amend_settlement reconcile,
  the F3 infra-dead cadence, the F4 no-pollution + failing S1, the
  ablation reproducible delta + in-place S3 annotation, the verdictable
  fixture, the explicit tick join receipt
- [x] 3.2 Suite green: 11 passed in ~18 s (`-n 4`); ruff clean on both
  new files

## 4. Registration

- [x] 4.1 scripts/README.md row + tools/ext-scan.py index regen
- [x] 4.2 The `mock-round-checklist` liveness fingerprint
  (devkit/liveness_fingerprints.json + devkit/docs/
  liveness_fingerprints.md)
- [x] 4.3 openspec validate --strict
- [x] 4.4 deploy_manifest verify (the harness is not hook-referenced;
  the manifest closure is expected unchanged)

## 5. Handoff

- [x] 5.1 Evidence under `.claude/PRPs/relay/evidence/v016-rc4/
  mock-harness/` (run summary + annotated round docs); notes updated
  with the findings for the reviewer leg
