# Tasks — issue-1108-judge-capped-bonus

- [x] Merge origin/dev into the pipeline branch (only the reject seam had
      landed; recorded in the pipeline notes)
- [x] GitNexus impact on the touched settlement faces (q_cells
      `banked_mass` / `step_credit_totals` — LOW; the graph's caller blind
      spot hand-verified by grep, recorded in the notes)
- [x] RED: the validator face — uncitable citation refuses WHOLE; missing
      citations refuse; all-known evidence forces 0; novel refs keep the
      clamped bonus; above-cap clamps; negative floors to 0; anchors never
      move the grade; missing anchor echo is a shape fault
- [x] RED: the grading face — executor fault banks nothing + one loud
      warn; the arm_key bank; budget spends across gradings; repeat
      citation forces zero and goes unbanked; a grading without citations
      is loud + no bank (the mock fault pin)
- [x] RED: the saturation face — the trigger streak emits ONE signal row;
      a paying grading resets the episode; the signal never mints a claim
- [x] RED: the banking faces — banked_mass skips bonus rows; the residual
      operand includes them; the folded terminal endpoint lands on the
      ladder value with a bonus in play; an unmatched bonus is the honest
      gap
- [x] GREEN: `scripts/rlvr/judge_bonus.py` (validator + executor seam +
      banking + detector) + `q_cells.observe_judge_bonus` +
      `banked_mass`/`step_credit_totals` joins + facade/telemetry
      registration
- [x] Ruff clean on all touched files; full type annotations; English
      comments; no tracker tokens or dates in added comments/docstrings
- [x] Liveness fingerprint `judge-bonus-banked` registered + doc row
- [x] Manifest regenerated + verified (deploy_manifest --write/--verify)
- [x] openspec change validates --strict
