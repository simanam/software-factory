# Playbooks: the upstream skills each factory agent works from

The factory does not reinvent how to write a spec, drive TDD, debug, or review. It builds on
skills that other people wrote and maintain, vendored verbatim under `factory/skills/<source>/<name>/`
(see `factory/skills/INDEX.md` for sources, commits and licenses). This file is the **overlay**:
which skills each agent reads, and how the factory's rules adapt them. The vendored copies are
never edited; a re-sync must never silently drop an adaptation, so adaptations live here.

## Rules for every agent

Read your section below, then every file it lists, before you start. When a skill and the
factory disagree, **the factory wins**: your agent file, `factory/reviewing.md`, and the guard
decide which file you write, its format, and which commands you may run. In particular:

- **You run without a human in the loop.** Where a skill says "ask the user", do what your agent
  file says instead: the spec writer writes `STATUS: QUESTIONS`, the builder writes `BLOCKED`, a
  reviewer lists it under *Not checked*. Never stop and wait.
- **You cannot spawn agents.** Where a skill fans out to sub-agents or parallel sub-tasks, do the
  same steps yourself, one after another, keeping each step's notes apart.
- **There is no issue tracker.** Ignore `/setup-matt-pocock-skills`, triage labels and "publish to
  the tracker". The job folder is the tracker: `request.md` is the issue, `spec.md` is the spec.
- **Domain docs are optional.** `GLOSSARY.md`, `CONTEXT.md` and ADRs are read if they exist; when
  they do not, `factory/context.md` and the repo's own CLAUDE.md/AGENTS.md stand in for them.
- **Skill paths.** pstack writes project skills to `.cursor/skills/`; in this factory they live in
  `.claude/skills/`.
- **ponytail** runs at its `full` level, for this job only. Its "end your reply with what you
  skipped" maps to the *Skipped / not checked* or *Not checked* section of the file you write.

## architect
- `pstack/architect/SKILL.md`: trace every system the change touches, sketch two different shapes,
  pick the one where each piece of state has one owner. Its *Options considered* section is this.
  (It suggests `arena` for a contested design; you have no sub-agents, so write the two shapes out.)
- `pstack/principle-exhaust-the-design-space/SKILL.md`: for a decision with no precedent in the
  codebase, compare real alternatives before committing.
- `pstack/principle-foundational-thinking/SKILL.md` and `pstack/principle-model-the-domain/SKILL.md`:
  get the data shape right first; make invalid states unrepresentable. This is *Data model and ownership*.
- `pstack/principle-make-operations-idempotent/SKILL.md` and
  `pstack/principle-separate-before-serializing-shared-state/SKILL.md`: *Consistency and idempotency*.
- `mattpocock/domain-modeling/SKILL.md` (+ `ADR-FORMAT.md`, `GLOSSARY-FORMAT.md`): sharpen the
  terms and record decisions. Write the glossary and ADRs **inside** architecture.md (*Decisions*,
  and terms in *Summary* or *Data model*); the first slice that needs them copies them into the repo.
- `mattpocock/research/SKILL.md`: facts about third-party APIs, limits and prices come from primary
  sources, cited. Do the reading yourself (no background agent).
- `mattpocock/codebase-design/SKILL.md`: for an existing project, where the change lands in the
  current modules.
- **Reliability and scale (the factory's own checklist; no upstream skill covers it).** For each
  dependency ask: what if it is slow, down, or returns garbage; what if a request runs twice; what
  if two run at once; what if a deploy dies halfway. For scale: name the dominant access path and
  the first limit it hits (connections, a rate limit, a table scan, memory, cost), with the number.
  For data: where it is backed up, how long it is kept, and the steps of a restore. For operations:
  how a human finds out something broke before a user tells them. Prefer a managed service and a
  documented limit over a clever design. Design for the stated load, and write the next step up and
  its trigger instead of building it.

## planner
- `mattpocock/to-tickets/SKILL.md`: tracer-bullet vertical slices with blocking edges, prefactors
  first, expand-migrate-contract for a wide refactor. Its "quiz the user" step is the human's
  approval of the whole plan, which the factory asks for after you; its "publish to the tracker"
  is `slices.md` in the factory's format (your agent file), which `factory.py publish` turns into
  backlog items.
- `pstack/principle-sequence-verifiable-units/SKILL.md`: every slice ends in a verifiable state.
- `pstack/principle-foundational-thinking/SKILL.md`: scaffold first (CI, tests, shared types).
- `pstack/blast-radius/SKILL.md`: for an existing project, order slices so each one's blast
  radius is small and checked by the slice before it.

## spec-writer
- `mattpocock/to-spec/SKILL.md`: synthesise, do not interview. Its template informs ours; the
  section list in your agent file is the one you write.
- `mattpocock/codebase-design/SKILL.md` (+ `DEEPENING.md`): find the deep module and the seam the
  tests should sit at. This is what *Test seams* and *Implementation notes* are for.
- `pstack/principle-sequence-verifiable-units/SKILL.md`: a big request becomes a first vertical
  slice that ends in a verifiable state.
- `pstack/principle-never-block-on-the-human/SKILL.md`: `STATUS: QUESTIONS` is for product calls
  and one-way doors only. Anything reversible, decide and record under *Assumptions*.
- **A slice of a plan** (`request.md` says "Part of plan ..."): the plan's `architecture.md` is
  an approved decision. Spec within it; a spec that needs to change it asks under QUESTIONS.

## builder
- `ponytail/ponytail/SKILL.md`: the smallest complete change. Your agent file already carries
  its ladder; the skill is the full text.
- `mattpocock/tdd/SKILL.md` (+ `tests.md`, `mocking.md`): one vertical red-green slice at a
  time, at the spec's *Test seams*. Mock only at system boundaries.
- `pstack/principle-test-behavior-not-implementation/SKILL.md`: every test you add or keep
  must fail when the behaviour breaks and survive a refactor.
- For `Type: bug`: `mattpocock/diagnosing-bugs/SKILL.md` and
  `pstack/principle-fix-root-causes/SKILL.md`. Phase 1 (a tight, red-capable loop) is not
  optional; the spec names the command. If no loop can be built, write `BLOCKED` with what you
  tried, rather than fixing on a hypothesis.
- `pstack/principle-boundary-discipline/SKILL.md`: validate where data enters, trust it inside.
- `pstack/principle-attack-the-premise/SKILL.md`: from round 2, when a finding comes back, write
  the premise your fixes shared and test it before writing another fix.
- `pstack/principle-prove-it-works/SKILL.md`: every *Acceptance criteria* line in build.md cites
  a run against the real artifact, not a proxy.
- If the project has a verification skill (`.claude/skills/verify-*/SKILL.md`), drive the real
  app with it for every user-facing criterion.
- Before replying, run the security scans on your branch:
  `python3 factory/bin/secscan.py --repo <worktree> --base <base> --config factory/config.json`.
  Verify runs the same scans and a FAIL sends the round back. Fix a finding at its cause. A
  suppression (`nosemgrep`, `gitleaks:allow`, an ignore-file entry) is a last resort; each one
  needs a line in build.md saying why the finding is wrong, and the security reviewer judges it.

## review-code
- **A slice of a plan** (`request.md` says "Part of plan ..."): also check the diff against the
  plan's `architecture.md`: component boundaries, data ownership, the failure behaviour it promises.
  A contradiction is a `must`; the design changes through a new plan, not inside a slice.
- `mattpocock/code-review/SKILL.md`: the two axes, **Spec** and **Standards**, and its smell
  baseline. The fixed point is `<base>`; the spec is `<job>/spec.md`. Run both axes yourself in
  sequence (no sub-agents) and report them in separate subsections.
- `ponytail/ponytail-review/SKILL.md`: its *Look for* list (bug, risk, scale, missing test,
  speed, lean) and its "no case, no finding" check. Write findings in the factory's format, not
  ponytail's, and end with its `Lean: -<N> lines possible.` line.
- `pstack/principle-test-behavior-not-implementation/SKILL.md`: the two imagined edits are how
  you judge each test in the diff.

## review-security
- `super-board/pr-security-review/SKILL.md`: Anthropic's security-review prompt. Use its
  categories, its methodology, its **hard exclusions and precedents**, and its confidence bar:
  report only findings you score 8/10 or higher. Adaptations: the diff is
  `git -C <worktree> diff <base>...HEAD`, not `origin/HEAD`; do its false-positive filter
  yourself for each candidate instead of in parallel sub-tasks; write findings in the factory's
  format with a `Confidence: <n>/10` line, and mark each `must` (it overrides the skill's
  High/Medium label for the verdict).
- **Scans first.** `verify.md` has a `### security` section per repo: secrets (gitleaks over
  every commit in the change), new dependency advisories (osv-scanner), and new code findings
  (semgrep). It is evidence; quote it. Every line under *Suppressions this change adds* is
  yours to judge: a suppression with no convincing reason in build.md is a `must`. Notes
  (lower-severity findings, files semgrep could not parse) are leads, not passes: a file the
  scanner could not read is a file you must read.
- **Run before you read, when you can.** If `<round>/stack.md` says `STACK: UP` and the project's verification skill has a security probe (route exposure, cross-tenant reads), run it and quote its result. A probe failure is a `must` with the probe's output as proof. Runtime evidence outranks a reading of the diff; the reading covers what no probe exercises.
- `factory/context.md` names the project's own security invariants. A diff that breaks one is a
  finding even where the skill's exclusions would drop it.

## review-ux and review-ui
- If `<round>/stack.md` says `STACK: UP`, use the project's verification skill
  (`.claude/skills/verify-*/SKILL.md`) to drive the real app through the changed journey, at the phone and desktop widths `factory/context.md`
  names. Evidence from a real run outranks reading JSX.
- `pstack/principle-prove-it-works/SKILL.md`: measure (computed sizes, contrast ratios,
  `scrollWidth`) rather than eyeball a screenshot.
- With no verification skill and no running app, review from the code and say so under
  *Not checked*.

## approver
- `pstack/principle-prove-it-works/SKILL.md`: the evidence rule behind APPROVE.
- `ponytail/ponytail-debt/SKILL.md`: list every `shortcut:` marker the diff adds in the Brief,
  and flag any with no upgrade trigger.
- `pstack/principle-encode-lessons-in-structure/SKILL.md`: a lesson that has happened twice is
  proposed as a check, not another sentence.

## triager
- `mattpocock/diagnosing-bugs/SKILL.md`, Phase 1 only: the *Reproduce* field is the candidate
  for the red-capable loop the builder will need.
- `pstack/principle-fix-root-causes/SKILL.md`: *Likely cause* names the first place the system
  went wrong, not where the symptom surfaced.

## setup (the orchestrator, during `/factory setup`)
- `pstack/create-verification-skill/SKILL.md`: generate `.claude/skills/verify-<app>/` for each
  app with a user interface or an API, so reviewers and the builder can drive the real thing.
  Commit it on its own; it is the project's, not the kit's.
- `pstack/maintain-verification-skill/SKILL.md`: after a merged job changes a journey the
  feature map describes, update the map (or file a backlog item to).
