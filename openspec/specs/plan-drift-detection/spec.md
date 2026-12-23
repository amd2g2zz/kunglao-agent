# plan-drift-detection Specification

## Purpose
Defines the drift classes the plan-drift detector reports, and the exemption that keeps init's construction-verified scaffold claims out of the evidence-verification class.

## Requirements

### Requirement: Scaffold claims SHALL be exempt from UNVERIFIED_EVIDENCE

A claim carrying `claim_class: scaffold` SHALL NOT be reported as `UNVERIFIED_EVIDENCE`, regardless of status, because init verifies those claims by construction and no red-team dispatch exists for them by design. The comparison SHALL be case-insensitive. Every other drift class SHALL continue to evaluate scaffold claims normally.

#### Scenario: A fresh init workspace reports no drift

- **WHEN** a workspace contains only the init scaffold claims (`status: PROVEN`, `claim_class: scaffold`) and no verifier runs
- **THEN** `plan_drift_detector.check()` reports no `UNVERIFIED_EVIDENCE` drift and exits 0

#### Scenario: A non-scaffold PROVEN claim still requires its reality check

- **WHEN** a non-scaffold claim has `status: PROVEN` and no corroborated verifier dispatch
- **THEN** the detector reports `UNVERIFIED_EVIDENCE` for it

#### Scenario: Other drift classes keep their scaffold behavior

- **WHEN** a scaffold claim violates a structural rule (for example it is listed in a stale next-step section)
- **THEN** that drift class still reports the claim
