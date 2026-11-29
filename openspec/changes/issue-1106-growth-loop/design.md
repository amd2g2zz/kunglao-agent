# Design — issue-1106-growth-loop

## D1: mechanical triggers, model-authored content

The oracle_cadence precedent governs: reward-relevant channels are
MECHANICALLY triggered, never LLM-discretionary — but the CONTENT of a
mint is authored by the model and validated by the machine. The split:

- the machine computes the TRIGGER (pending surfaces: un-minted
  unknowns; judgeable sub-goals without instruments) and renders it
  where the loop reads;
- the model AUTHORS (the unknown's question/candidates; the case YAML
  with the quantified verification contract);
- the machine VALIDATES and executes (mint into the register with
  entropy bookkeeping; admission + structural law, then arm).

Nothing auto-mints from a trigger alone: recomputing
`pending_mint`/`pending` writes nothing (pinned by tests).

## D2: the trigger surfaces ride existing seams, no new bus rows

Two render points, both precedented:

1. the compose consumer seam (`_seam_sections` -> strategy_sections ->
   the session-start injection) gains two conditional nodes
   (`mint-claim`, `mint-oracle`) carrying the action's own authoring
   template — the open-predictions section shape; a quiet surface
   renders NOTHING and the seam is a projection, so the strategy
   content hash is untouched;
2. the convergence decision gains a conditional `mint_pending` key,
   gated on the BLOCKED verdict (the byte-frozen conditional-key rule —
   absent key on every other decision and on a clean pending set).

The constitution keeps its static half: the BLOCKED decision semantics
line names the mint action (heartbeat prompt, session-injected once).

## D3: the client producer is the arming gate

The producer stages the scaffold, loads it through the runner's own
`load_client` + `probe_quality_gate`, and only a validated source lands
(tmp+rename atomic); `produce_and_arm` runs the case compiler only
behind a validated client, so a dead instrument never arms cases it
cannot run. Existing client.py bytes are never clobbered — hand
extensions ARE the analysis's instrumentation, and the cadence's client
fingerprint needs distinct bytes to mean distinct candidates.

The scaffold is a real instrument: mechanical artifact checks
(presence / sha256 / substring) over the params-named workspace
artifact, strict liveness era declared. What init cannot know stays
honest: richer checks are the loop's own extensions, and
`client_not_registered` / `client_broken` starvations are structurally
impossible behind an armed set.

## D4: the negative emit lives in the transition layer

The claims-store transition layer is where decisive failures are
decided, so it is where the class-level dead end is recorded — a
sibling cage next to the terminal settlement-event emission, called
AFTER the applied transition, never around it. The leaf
(`crystallize_claim_terminal`) reuses the existing method resolution
and the replay dedupe; the step_ref token `claim-terminal` distinguishes
claim-level dead ends from step-level ones. An honest gap writes
nothing: a claim that never dispatched has no method family to condemn.

## D5: the curation floor is a constant, not a parameter

Both promotion gates use the SAME fixed constant 2 the multi-signal
doctrine already uses (two consecutive ticks; the injection evidence
threshold). Held-back candidates are NAMED (the card summary lists
them; single-observation lessons queue for the reflect loop with
reason `single-observation`) so the held-back state is observable, and
promotion stays a pure re-aggregation away. The graded funnel (tiered
thresholds, frontier maintenance) is explicitly a later wave: with a
near-empty cold-start library there is no data to set thresholds, and
inventing them would be free parameters.

## D6: blast radius control

`convergence_check.decide`, `claims_store.apply` and
`rlvr/compose.py` are high-connectivity: every addition is a
conditional key / a fail-open cage / a projection-only section — no
verdict, transition or section-set semantics change. The GitNexus
index is degraded (binder exception; all queries 0-impacted /
UNKNOWN, lower bound), so the caller faces were confirmed by text
search and are recorded in the pipeline notes.
