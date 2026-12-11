# skill-lifecycle — delta spec

## ADDED Requirements

### Requirement: Admitted skill use is recorded once through the sanctioned writer

The PreToolUse cue gate SHALL append exactly one `skill-outcome/1` row per
admitted in-scope workspace-skill invocation. The row SHALL name the
skill, the resolved claim, the workspace, and the dispatch/session
linkage when known. Recording SHALL be fail-open: a fault is one
canonical warn and never changes the gate verdict. No production path
outside the sanctioned writer SHALL record skill use.

#### Scenario: an in-scope skill passes the cue

- **WHEN** the cue gate admits an invocation of an active skill in
  `<workspace>/.claude/skills/`
- **THEN** one `skill-outcome/1` row is appended with that skill, claim
  and workspace (plus dispatch/session when the live context names them)

#### Scenario: the invocation is denied or out of scope

- **WHEN** the cue fails, the conflict/scope check denies, or the skill
  name is a built-in, plugin or staged candidate
- **THEN** no usage row is written and the gate's verdict is unchanged

### Requirement: The usage claim is resolved from the live chain context

The sanctioned writer SHALL resolve the claim from the workspace's live
chain context in tier order: the open rollout chain, then the live
pending chain decision, then the unsettled dispatch-launch stash. It
SHALL record only when exactly one distinct claim is present in the first
populated tier; an absent or ambiguous context SHALL record nothing
rather than guess.

#### Scenario: two live pending claims exist

- **WHEN** the first populated tier names more than one distinct claim
- **THEN** no usage row is written and the gate still allows the
  invocation

### Requirement: Skill authoring stages only through skill-create

A chain that needs a procedure skill SHALL author it through
`scripts/skill_create.py`, which validates the candidate SKILL.md
(parseable frontmatter, matching name, non-empty description, executable
cue) and stages it under
`<workspace>/.claude/skill-staging/<name>/` via
`skill_store.create_candidate`. The active tree
`<workspace>/.claude/skills/` SHALL never be written by an author, and
no policy action arm SHALL be added.

#### Scenario: a candidate has no executable cue

- **WHEN** the staged SKILL.md carries no valid `cue` block
- **THEN** skill-create refuses before creating any directory and the
  active tree is untouched

### Requirement: Promotion is workspace-scoped and evidence-gated

The settle pass SHALL attempt promotion for staged candidates whose
executable cue passes and at least two independent settled chains in the
SAME workspace support them; distinct claims are the independence unit
and each claim SHALL read as settled with positive credited content
through the settled-credit accessor. Cross-workspace outcome rows SHALL
NOT count as admission evidence. No rank, top-k or capacity gate SHALL
exist.

#### Scenario: two settled chains promote a candidate

- **WHEN** a staged candidate's cue passes and two distinct claims,
  recorded and positively settled in the promoting workspace, support it
- **THEN** the settle pass moves the candidate to the active tree

#### Scenario: evidence lives in another workspace

- **WHEN** both supporting outcomes were recorded or settled in a
  different workspace
- **THEN** promotion refuses with insufficient evidence

### Requirement: Sensitive candidates are held for owner approval

A candidate touching gates, tools, credentials or the harness SHALL be
held for owner approval: it declares `sensitive` (boolean or category
list) in its frontmatter, the category words in its name, description,
scope and tags are likewise treated as sensitive, and promotion SHALL
refuse before executing its cue unless an `owner_approval` reference
rides the same frontmatter.

#### Scenario: a sensitive candidate has enough evidence

- **WHEN** a sensitive candidate passes the evidence floor but carries no
  `owner_approval` reference
- **THEN** the settle pass reports `owner-approval-required` and leaves
  the candidate in staging

### Requirement: Retirement writes a tombstone and resets evidence

A failed or refuted settled use of an active skill SHALL demote the skill
back to staging, append one `skill-tombstone/1` row naming the evidence,
and append a `skill-demotion/1` barrier to the skill's outcome log.
Evidence readers SHALL count only rows after the last barrier, so
re-admission needs two fresh settled chains. Demotion SHALL accept only
settled evidence from the same workspace.

#### Scenario: a refuted chain used the skill

- **WHEN** a claim with a recorded skill use settles REFUTED
- **THEN** the settle pass demotes the skill, writes one tombstone and
  the candidate is not re-promoted on its pre-demotion evidence

### Requirement: The worker brief teaches use and authoring within the WS1 budget

The worker brief SHALL instruct the worker to invoke a matching active
workspace skill for a procedure-shaped step (with the cue gate as the
mechanical backstop) and to author a missing procedure through
skill-create into staging only. The instruction SHALL be net-zero against
the WS1 context-budget ratchet: fixed context bytes SHALL stay at or
below the recorded high-water mark, paid for by compressing equivalent
brief text.

#### Scenario: the brief grows past the ratchet

- **WHEN** the constitution plus template fixed bytes exceed the WS1
  standing total
- **THEN** the context-budget ratchet test fails and the addition must be
  paid for by a cut or an owner-cited ratchet change
