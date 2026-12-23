# dispatch-attribution Specification

## Purpose
Group-scoped settlement attribution: when a verified conclusion belongs to a
group rather than one member, the outcome lands once at the group grain —
members keep their prior mass, member credits ride their own kind, and no
later callback can double-credit the same result.

## Requirements

### Requirement: Group results require group-scoped attribution

The settlement path SHALL accept a verified group-only conclusion with its own evidence without adding, deferring or amending credit on any individual member dispatch.

#### Scenario: Verified assigned group
- **GIVEN** a blinded input that assigns a group, its member dispatch IDs, and evidence references
- **WHEN** a signed group-scoped verdict cites a matching assigned group result and no independently verified individual effect
- **THEN** the existing rollout ledger records the group outcome and its evidence once, all member posteriors retain their prior mass and a later execution callback cannot credit a member for that group outcome

#### Scenario: Mismatched scope
- **WHEN** a verdict claims individual credit but identifies an unassigned action or cites only a group result
- **THEN** individual credit is refused and the reason is auditable

#### Scenario: Confirmed member result
- **WHEN** a later, independently measured member result identifies its original dispatch and evidence
- **THEN** the member's individual credit is accounted once without duplicating group credit

#### Scenario: Interrupted collection
- **WHEN** only a prefix of the group was measured
- **THEN** observed costs are retained, unknown costs remain unknown, and an unstarted proposal contributes no execution experience
