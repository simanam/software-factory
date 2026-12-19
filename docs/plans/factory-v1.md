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
