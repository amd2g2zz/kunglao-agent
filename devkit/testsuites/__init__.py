# -*- coding: utf-8 -*-
"""devkit/testsuites — the rc7 QA suite package (dst harness + invariants
+ liveness audit + scenario library).

Why this package exists (owner 12-25 ruling): the tr-air/cc-cleanner
real run exposed settlement bypass, blind-settler pricing, DTS replay,
untyped chain steps, oracle starvation, and session-conflict settlement
— ALL under a fully green CI. Five root causes: component tests never
test the process; time/state dimensions are untested; wiring is
untested; inputs are all happy-path; and "green = working" is a false
equivalence. This package pins every known failure form as a permanent
regression scenario: deterministic simulation (stub-judged, real
hook/ledger faces, controllable clock), Jepsen-style ledger invariants,
and a post-run liveness audit. Scenarios run RED against the current
flow (the giant TDD baseline); the R1a/R1b/R1c/R2 segments turn them
green one by one.
"""
