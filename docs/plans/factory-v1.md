# Plan: software factory v1

Goal: a portable Claude Code factory, built from the best of mattpocock/skills, pstack, super-board
and ponytail, installed into FreightPassport (Docket) and usable in any other repo.

- [x] Study the four reference repos; record what was taken (`docs/borrowed.md`)
- [x] Confirm Claude Code mechanics: agent frontmatter hooks, resuming by agent id, nesting limits
- [x] `factory.py`: board, worktrees, verify, reviewers + skip, round-status, decision, merge, intake dedupe, doctor
- [x] `guard.py`: per-agent write scopes, no push, no secrets, project deny patterns, fail open
- [x] Agents: spec-writer, builder, 4 reviewers (+ shared `reviewing.md`), approver, triager
- [x] Orchestrator skill with the loop, commands and pipeline; `setup.md`
- [x] Sources: paste, sentry, github-issues, railway-logs, template
- [x] Dashboard
- [x] `install.sh` (kit overwritten, project files seeded once)
- [x] End-to-end tests, each guard and merge rule shown to fail when broken
- [x] Install into FreightPassport, fitted to Docket (web + docket-api)
- [x] v1.1: vendor upstream skills verbatim (`vendor/`, pinned, licensed, lock-checked), playbook overlay wiring each agent to them, tests that every pointer resolves and every copy is untouched
- [x] v1.1: `/factory setup` step to generate a `verify-<app>` skill with pstack's create-verification-skill
- [x] v1.2: `factory.py stack <job> up|down` + `verify_stack` config. One shared running app per review round, recorded in `round-N/stack.md`. Teardown happens even after a failed start, and `{worktree:<repo>?}` falls back to the main repo. Reviewers drive the app (reviewing.md 3b), and the security reviewer runs the project's probes first
- [x] FreightPassport: `verify-docket` generated and proven end to end (up, doctor, a journey at 390 and 1440, probe, down, evidence kept), and the stack proven through a throwaway factory job
- [x] v1.3: deterministic security layer in `verify` (`secscan.py`). gitleaks over every commit in base..HEAD, osv-scanner new advisories when a lockfile changes (keyed without version, unknown severity fails), and semgrep `--baseline-commit`. A missing tool or tool error fails; added suppressions are listed for the security reviewer. 12 tests; 6 mutations each turn one red. Run against Docket's real history
- [ ] Property-based or formal checks where they pay off, money math first (cents, `computeProfit`)
- [ ] Prove agents follow the playbooks: first real job, read each agent's output for the skill's fingerprints (red-before-green, Spec/Standards axes, Confidence lines)
- [ ] First real job through the loop, with the dashboard open; fix what it finds
- [ ] Later modules: GitHub PR mode, scheduled intake via `/schedule`

## v1.4: planning (`/factory plan`, `/factory new`)

Why: a requirements doc today becomes one oversized spec, nothing designs the architecture, and an
empty repo has no checks, so verify proves nothing. Built on upstream first (checked 2026-12-19):
mattpocock `to-tickets` (vertical slices with blocking edges), `domain-modeling` (glossary, ADRs),
`research`; pstack `architect`, `blast-radius` and five design principles (model the domain,
foundational thinking, idempotent operations, separate shared state, exhaust the design space).
Nothing upstream covers reliability and scale (failure modes, capacity, backup and restore): that
section of the playbook is ours.

Shape: a plan is a board job of type `plan`. architect → `architecture.md` (STATUS line, required
sections checked by `F arch-status`) → planner → `slices.md` (checked by `F slices-status`:
numbered, blockers only point backwards, every slice has acceptance criteria, a greenfield slice 01
names its check command) → **always needs-human**: the architecture is a one-way door → `/factory
approve <plan>` runs `F publish`, which appends the slices to the backlog with their blocking
edges. `/factory next` skips a slice whose blockers are not merged, and `F init-job --plan-slice`
builds the job's request from the slice and points the spec-writer at the architecture.

- [x] Found while designing: `/factory next` rewrites the tracked backlog.md, and merge refused any
      dirty base, so every backlog job's merge stopped at exit 8. Merge now refuses only local edits
      to files the job changes. Two regression tests, both red on the old rule
- [x] Vendor the upstream skills above (manifest + sync + lock)
- [x] Agents `factory-architect` and `factory-planner`, guard roles `architect` and `planner`
- [x] factory.py: plan stages, `init-job --type plan [--greenfield]`, `arch-status`, `slices-status`,
      `publish`, blocker-aware `next`, `init-job --plan-slice`
- [x] Playbook sections, incl. our own reliability and scale section
- [x] SKILL.md: `/factory plan`, `/factory new`, approve/rework/answer for plans; spec-writer and
      code reviewer read the architecture; dashboard shows plans
- [x] Tests for each validator and the plan → backlog → next → job path; mutation checks
- [x] README: how to start a new project, add a feature to an existing one, and hand in a requirements doc
- [x] Proved on a throwaway new project (a fleet-maintenance requirements doc): the architect wrote
      QUESTIONS (5: stack, sign-in, cost ceiling, retention, alert rules), answers took it to READY;
      the planner wrote 22 slices, READY first time; publish filled the backlog and set
      `npm run check`; next gave slice 01 with the architecture pointer and held the other 21.
      Found: a criterion said "shown in the PR description" (there are no PRs); planner rule added
- [ ] First real plan in a real project (Docket's A4, one user / many companies, is a candidate)

## v1.5: autopilot (overnight, on the laptop)

Why: `/factory next` does one job and stops. Modelled on super-board's run loop (preflight halts,
one builder at a time, "no progress" halt, graceful stop, resume from the board) and Matt Pocock's
"start slow": a human-curated queue, hard caps, drafts not deploys. Measured 2026-12-19:
`claude -p "/factory status"` works headless with `--permission-mode dontAsk` and a `--settings`
allowlist (0 denials), and cost $2.50, about 240k tokens of cache creation, mostly FreightPassport's
211 KB CLAUDE.md. Every job pays that again, so the caps are in dollars.

- [x] `factory/bin/autopilot.py run|check|stop|status`: preflight (no live autopilot, doctor
      healthy, `claude` present, no merge in progress, the project's own preflight commands), then
      one `claude -p "/factory next"` at a time under its own process group, with per-job and total
      dollar caps, a job timeout, a stop time, a max job count, a STOP file, `caffeinate` on macOS
- [x] Halts: backlog drained or only blocked items left, two jobs in a row that need the human or
      stalled, a run that created no job (no progress), any cap reached, a STOP file
- [x] After every job: `F stack <job> down`, whatever happened
- [x] Merges held by default: `F merge` with `FACTORY_HOLD_MERGES=1` records the job as approved
      and held (exit 9) instead of merging; `/factory approve` in the morning merges it
- [x] The run's own settings file: dontAsk + an allowlist (config `autopilot.allow`), a deny list
      (git push, deploys), and guard.py's `autopilot` role as an outer hook (git that changes state and deletes only in worktrees, writes only in the project, worktrees or temp)
- [x] Morning report, rewritten after every job: outcome, cost, duration, what to run next, and every
      permission denial (the allowlist gaps)
- [x] Tests with a fake `claude` that drives the real factory.py; mutation checks
- [x] Docket: preflight for the dev containers, allowlist for verify-docket
- [x] One real unattended job in a throwaway repo (2026-12-19: held after spec, build, verify, 2 reviews, APPROVE; $3.62, 6.5 min). It found the worktrees outside the project refused every command there, which `--add-dir` fixed (re-checked live, 0 denials)
- [ ] One real unattended job in FreightPassport, watched, before trusting a night (measure the real per-job cost; the $25 cap is an estimate)

## v1.6 (idea, not started): running on GitHub (Copilot, Actions)

Asked 2026-12-19, for a possible work install. Checked against current docs, not memory.

- **Copilot's own coding agent: does not run the factory.** It is not Claude Code, so it loads
  none of `.claude/skills`, the agents or the guard hooks. It would read the instructions and lose
  every brake.
- **The Claude agent on GitHub (Agent HQ): unverified.** Built on the Claude Agent SDK, public
  preview, runs on a Copilot subscription. Whether it loads `.claude/skills` and `.claude/agents`
  is not documented; one test run settles it.
- **GitHub Actions + `anthropics/claude-code-action`: the fit.** Documented: a `schedule` trigger,
  and a repo skill runs as `/skill-name` after `actions/checkout`.
- **Claude Code scheduled cloud tasks (`/schedule`)**: likely the same, with the same trade-offs.

What a CI mode needs that the laptop version does not:
- [ ] State that survives the runner: `board.json` and `jobs/` are gitignored and the runner is
      wiped. Upload them as artifacts, or keep them on a `factory-state` branch.
- [ ] Hold = a draft PR: push the `factory/<job>` branch only (never a base branch), open a draft
      PR with the decision brief as its body. A deliberate, narrow change to "never pushes".
- [ ] No local dev stack: checks and scans run; driving the real app needs the project to start in
      CI (service containers), or reviewers review from the code and say so.
- [ ] `ANTHROPIC_API_KEY` as a repo secret; the same per-job dollar cap; one job per run.
- [ ] Start slow (Matt Pocock): a daily cron, one job, a human reviews every PR.

Sources: code.claude.com/docs/en/github-actions · code.claude.com/docs/en/routines.md ·
docs.github.com/en/copilot/concepts/agents/about-third-party-coding-agents ·
github.blog "Pick your agent: Use Claude and Codex on Agent HQ".
