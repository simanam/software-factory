# /factory setup: fit the factory to this repo

Run once after install, and again whenever the repo's tooling changes. Facts come from the repo, not from the human. Ask the human only what the repo cannot tell you, at the end, with a recommended answer for each.

An empty repo has nothing to inspect: run `/factory new <requirements>` first. Its slice 01 (the
walking skeleton) gives this setup real code, checks and a running app to fit to; run setup after
that slice merges. If setup runs again on a repo that already has `factory/` files, keep what the
project wrote and fill only what is missing or wrong.

## 1. Inspect
- Languages, frameworks and package managers: `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, lockfiles, `Dockerfile`, CI files under `.github/workflows/`.
- The commands that prove a change: typecheck, lint, unit tests, build. Prefer the repo's own aggregate (`npm run check`, `make check`). Note anything that needs secrets or a live service; it does not belong in `checks`.
- Sub-projects in one repo (for example `web/` and `api/`): each gets its own check with `when` globs, so a change to one does not run the other's suite.
- Sibling repos the project depends on (a separate API repo, a shared contract). Each becomes an entry in `repos`.
- The repo's own rules: CLAUDE.md, AGENTS.md, CONTRIBUTING.md, design system docs, ADRs. Do not copy them; point at them.
- What deploys, and how: a push to `main` that deploys is a reason to keep pushing a human act (it always is).

## 2. Write `factory/config.json`
```json
{
  "project": "<name>",
  "worktree_root": "~/.factory-worktrees/<name>",
  "max_review_rounds": 2,
  "max_verify_retries": 2,
  "merge_on_approve": true,
  "check_timeout_s": 1800,
  "repos": [
    {
      "name": "<short name>",
      "path": ".",
      "base": "main",
      "link_files": [],
      "checks": [
        { "name": "<sub-project>", "when": ["<sub-project>/**"], "setup": "cd <sub> && npm ci", "run": "cd <sub> && npm run check" }
      ]
    }
  ],
  "reviewers": [
    { "role": "security", "agent": "factory-review-security" },
    { "role": "ux",   "agent": "factory-review-ux",   "when": ["<ui globs>"] },
    { "role": "ui",   "agent": "factory-review-ui",   "when": ["<ui globs>"] },
    { "role": "code", "agent": "factory-review-code" }
  ],
  "guard": { "deny_patterns": ["<regexes for commands no agent may run, e.g. production deploy or prod database commands>"] }
}
```
- `checks[].when`: globs over changed paths; omit to always run. `setup` runs once per worktree.
- `link_files`: files to symlink from the main checkout into each worktree (for example a dev-only `.env` the tests read). The guard still stops agents from reading them.
- `reviewers[].when`: a reviewer whose globs match no changed file is skipped with an automatic PASS.
- `security`: the deterministic scans verify runs on every repo with changes, scoped to what the change introduces: `{"scanners": ["secrets", "deps", "code"], "missing": "fail", "semgrep_config": ["p/default"], "semgrep_fail_on": ["ERROR", "WARNING"], "deps_fail_cvss": 7.0}`. Install the tools (`brew install gitleaks osv-scanner semgrep`) and confirm with `factory.py doctor`. A missing tool fails verify, so a scan that did not run never reads as a clean one. A repo opts out with `"security": false`. Network: osv-scanner sends package names and versions to osv.dev; semgrep fetches registry rules, and code never leaves the machine.
- `verify_stack` (optional, add it after step 5): `{"up": "<start the app from {worktree:<repo>}, evidence to {evidence}>", "down": "<stop it>", "when": ["<globs that need a running app>"], "timeout_s": 600}`. The orchestrator runs `up` once per review round and `down` after it, so parallel reviewers share one running app. `up` must exit 0 only when the app is usable, and must not leave processes attached to its stdout.
- `autopilot` (for `/factory autopilot`, unattended runs): `enabled` (`false` refuses every run, for a project that must not run unattended), caps (`max_jobs`, `budget_usd`, `job_budget_usd`, `job_timeout_min`, `hours`), `hold_merges` (keep `true`: approved jobs wait for a human merge), `max_consecutive_stops`, and three project lists. `preflight`: commands that must exit 0 before a run starts, as `{"name", "run", "timeout_s"}` (the dev services the checks and the verify stack need are up, for example). `allow`: the project's toolchain as permission rules, `Bash(npm:*)`, `Bash(npx:*)`, `Bash(node:*)`, plus whatever the checks and the verification skill run; an unattended session is refused anything else, and the morning report lists what was refused. `deny`: more rules to refuse. Each headless job pays for loading CLAUDE.md and the skill before any work (measure one: `claude -p "/factory status" --output-format json` prints `total_cost_usd`), so `job_budget_usd` must sit well above that.

## 3. Write `factory/context.md`
One page an agent reads cold: what the product is, the stack, how to run each check, where the design system and standards live, conventions that are easy to break, and pointers to the repo's own docs. Pointers over copies.

## 4. Write `factory/policy.md`
What the approver must ESCALATE instead of approving. Name categories with the paths and keywords that identify them: schema and migrations, auth and permissions, money and billing, deleting data, sending messages to people, public claims in copy, deploy and CI config, dependency additions. Add a size limit ("more than 400 changed lines, excluding lockfiles and generated files").

## 5. Generate a verification skill
Reviewers and the builder prove user-facing behaviour by driving the real app, not by reading JSX. For each app with a UI or an API, follow `factory/skills/pstack/create-verification-skill/SKILL.md` (with the adaptations in `factory/playbooks.md` → *Rules for every agent*: write to `.claude/skills/verify-<app>/`, and record what only the human can answer instead of stopping). Ground it in the repo's real launch, seed and sign-in paths; a journey that cannot run yet says why in its feature file's *Gotchas*. Skip an app that has no way to run locally, and say so.

## 6. Check
`python3 factory/bin/factory.py doctor` must print `healthy`. Then tell the human the three commands to start with: `/factory serve`, `/factory <feature>`, `/factory intake paste`.
