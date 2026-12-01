## ADDED Requirements

### Requirement: The blind settlement ruling is loud

The blind settlement scorer SHALL leave exactly one `settlement_ruled`
emit row per `settle_blind` ruling on a workspace — settled or refused —
carrying the verdict tier, the deterministic rail states, the settler
identity and the refusal reason in its detail, and a refusal SHALL name
its stopping rail in `matched_rule`. A missing workspace leaves no row
and refuses as before. A logging failure SHALL NOT change any ruling.

#### Scenario: A scored settlement carries its rail class

- **WHEN** a verdict settles through the blind entry with an oracle pass
  and full credit
- **THEN** one row lands with action `settlement_ruled`, the claim of
  the ruling, and a detail whose tier reads GOLD with
  `citation_wall: pass` and the named settler identity

#### Scenario: A refusal names the rail that stopped it

- **WHEN** the blind gate refuses an excluded producer face, or the
  citation wall rejects an unresolvable citation
- **THEN** the row carries `matched_rule` blind_gate or citation_wall
  respectively, with the named exclusion in the detail's reason

### Requirement: The rollout budget is loud

The rollout timer SHALL emit on each budget lifecycle face —
`rollout_budget_armed` on a new arm, `rollout_budget_expired` on a
deadline fire, `rollout_budget_canceled` on an early retire — each row
carrying the claim and the remaining budget (0.0 at the deadline,
budget-minus-elapsed at a cancel). Idempotent repeats leave no
additional row. A logging failure SHALL NOT change a timer state.

#### Scenario: The expiry carries the remaining budget

- **WHEN** a timer armed with a 30-minute budget fires at its deadline
- **THEN** one `rollout_budget_expired` row lands with the killed
  claim, `remaining_min: 0.0` and `stop_reason: deadline`

### Requirement: The slot decision is loud

`select_batch` SHALL accept an optional workspace and, when given,
leave exactly one `slot_decision` row per call carrying the granted
task ids, the occupied and queued counts, and each refusal's task id
and reason (deps_unmet / tool_in_flight / serial_tier_blocked). The
selection SHALL be identical with or without the workspace, and
without a workspace no row is written.

#### Scenario: A tool refusal names its reason

- **WHEN** a task's only tool is already in-flight and a clean task
  follows it in the ranked order
- **THEN** the batch grants the clean task alone and the row's
  refusals record the blocked task under `tool_in_flight`

### Requirement: The triples regen is loud

The triples extraction SHALL leave exactly one `triples_regenerated`
row per regenerate call carrying the extracted row count and the drop
counts per drop reason (the a_arm-empty join-miss class). The CSV
bytes SHALL be unchanged by the emit, and a logging failure SHALL NOT
change the derived view.

#### Scenario: The join-miss class is counted

- **WHEN** a regenerate runs over a ledger with one attributed episode
  and one settled episode carrying no arm anywhere
- **THEN** the row reports two rows extracted and one drop under
  `a_arm_empty`, and the CSV keeps both rows
