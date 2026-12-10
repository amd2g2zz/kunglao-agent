# Design

## Decision: exempt by `claim_class`, not by claim id

The detector must key on the declared class, not on `C-001..C-003`: any future
scaffold claim (init's non-malware lane seeds three different scaffolds, see
`kunglao-init.py:851-882`) inherits the exemption. Case-insensitive comparison
matches `convergence_check.py:556`.

## Decision: the exemption is narrow

The #241 guarantee is "PROVEN requires a reality check". Scaffold claims are
PROVEN *by construction at init time* and carry no analysis; requiring a
red-team dispatch for them is a category error. Non-scaffold PROVEN claims keep
the exact existing rule (corroborated verifier dispatch + fact confidence).

## Decision: sweep, do not only patch

`UNVERIFIED_CHECK_STATUSES` has more consumers than this loop; the task list
includes a grep sweep so the same defect class is closed once, not rediscovered
per site.

## Risk

Low. One predicate added before two checks; the negative case pins that a
non-scaffold PROVEN claim still drifts.
