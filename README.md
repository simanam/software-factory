# Software factory

A small, visual software factory for Claude Code. Drop it into any git repo, and `/factory <feature>`
takes the feature through a spec, a build in an isolated worktree, four parallel reviews and an
approval gate, then merges it locally or stops and asks you. Pushing stays your call.

```
feature ─► spec-writer ─► builder ─► verify ─► security · ux · ui · code ─► approver ─► merge (local)
              │              ▲          │                 │                    │
              ▼              └──────────┴─── CHANGES ─────┘ (max 2 rounds)      ▼
         questions ─► you                                               ESCALATE ─► you
```

Bigger work starts with a plan: `/factory plan <requirements doc>` designs the architecture
(including how it fails, how far it scales and how it is run), splits it into small slices with
their dependencies, and waits for your approval before anything is built.

```
requirements doc ─► architect ─► planner ─► you approve ─► backlog slices ─► /factory next (one job each)
                    architecture.md  slices.md
```

## How to use it

**A new project.**
```bash
mkdir myapp && cd myapp && git init && git commit --allow-empty -m start
~/Documents/software-factory/install.sh .
```
Restart Claude Code in `myapp`, then `/factory new requirements.md` (a file, or the idea in a
sentence or two). The architect proposes the stack and the design and asks you what only you can
decide (paid services, a cost ceiling, data you must keep). Answer with `/factory answer <plan> ...`.
You then see the design and the slices; `/factory approve <plan>` puts them in the backlog. Slice 01
is always a walking skeleton (the app starts, one test passes, one check command), so every later
slice is verified for real. After it merges, run `/factory setup` once, then `/factory next` takes
the slices in order, never one whose blockers have not merged.

**An existing project.** `install.sh`, then `/factory setup` once. After that:
- A feature: `/factory add CSV export to the loads page`
- A bug: `/factory bug clicking Send twice mails the broker twice`
- Something bigger than one job (an epic, a requirements doc): `/factory plan docs/epic.md`. The
  architect designs it against the code that is really there, then it goes through the same
  approve-then-backlog path as a new project.
- Errors and reports: `/factory intake sentry` or a pasted log turns them into backlog items.
- Queue work by hand: add `- [ ] [feature] ...` lines to `factory/backlog.md`, then `/factory next`.

**Overnight.** Queue the work (approved plan slices, or `- [ ]` lines in `factory/backlog.md`),
then `/factory autopilot` before bed. It runs a preflight, then takes one backlog item at a time,
each in a fresh headless `claude -p "/factory next"`, until a brake stops it: a job or dollar cap,
a stop time, an empty backlog, two jobs in a row that need you, or a session that made no progress.
Approved jobs are **held, not merged**. In the morning, `factory/autopilot/latest.md` lists what is
ready (`/factory approve <job>` merges it), what needs a decision, what each job cost, and every
command the allowlist refused. `/factory autopilot stop` stops it after the current job. The laptop
has to stay on power with the lid open; `caffeinate` keeps it awake.

**What a plan's architecture covers** (`factory.py arch-status` refuses one that skips a section):
summary, starting point, requirements with sourced or labelled-assumed numbers, at least two
options and why one won, components, data model and who owns each piece of state, key flows,
a failure-mode table, capacity now and at 10x with the first thing that breaks, retries and
duplicates, security boundaries, operations (deploy, migrations, backup and restore, monitoring,
cost), decisions marked one-way or two-way door, and questions for you.

**On GitHub.** Not built yet. Copilot's own coding agent cannot run the factory (it is not
Claude Code); GitHub Actions with Anthropic's Claude Code action can. What a CI mode needs is in
`docs/plans/factory-v1.md` §v1.6.

## Install into a project

```bash
~/Documents/software-factory/install.sh /path/to/project
```
Then restart Claude Code in that project and run `/factory setup`. Running `install.sh` again later
updates the kit's own files and never touches the project's config, policy, context, learnings or backlog.

## Commands

| Command | What it does |
|---|---|
| `/factory <feature>` | Run a new job through the loop |
| `/factory bug <report>` | Same, as a bug: the spec must name a command that reproduces it, and the builder shows red before green |
| `/factory plan <doc or text>` | Design the architecture, split it into slices, wait for your approval, then fill the backlog |
| `/factory new <doc or idea>` | The same for an empty repo: the architect picks the stack, and slice 01 is a walking skeleton |
| `/factory next` | Run the first backlog item whose blockers have merged |
| `/factory intake <source> [args]` | Pull reports from a source (paste, sentry, github-issues, railway-logs…), triage and dedupe them into the backlog. Never starts a job |
| `/factory approve <job or plan>` | Merge a job that is waiting for you, or publish an approved plan to the backlog |
| `/factory rework <job> <note>` | Send a job back to its builder with your note (also saved as a learning) |
| `/factory answer <job or plan> <text>` | Answer the spec-writer's or the architect's questions |
| `/factory autopilot [args]` · `autopilot stop` | Run the backlog unattended on this machine, one job at a time, until a brake stops it; merges are held for you |
| `/factory status` · `serve` · `setup` · `doctor` | Board summary · dashboard on :8787 · fit to the repo · health check |

## How it fits together

| Piece | Where | Who changes it |
|---|---|---|
| Orchestrator (the loop) | `.claude/skills/factory/SKILL.md` | the kit; edit the loop there |
| Agents | `.claude/agents/factory-*.md` | the kit |
| Deterministic tool | `factory/bin/factory.py`: board, worktrees, verify, verdicts, merge, intake dedupe | the kit |
| Guard hook | `factory/bin/guard.py`: each agent writes only its own file; no push, no secrets | the kit |
| Review protocol | `factory/reviewing.md`: shared by every reviewer | the kit |
| Upstream skills | `factory/skills/`: Matt Pocock's, pstack's, ponytail's and Anthropic's skills, vendored verbatim and pinned (`vendor/`) | upstream, via `vendor.py sync` |
| Playbooks | `factory/playbooks.md`: which upstream skills each agent works from, and how the factory adapts them | the kit |
| Sources | `factory/sources/*.md`: one file per intake source | the kit, plus your own |
| Dashboard | `factory/dashboard.html`: polls `board.json` | the kit |
| Config | `factory/config.json`: repos, checks, reviewers, limits, deny patterns | the project |
| Context, policy | `factory/context.md`, `factory/policy.md` | the project |
| Memory | `factory/learnings.md`, `factory/out-of-scope.md`, `factory/backlog.md` | the factory and you |
| Job records | `factory/jobs/<id>/`: request, spec, build, round-N/{verify,review-*}, decision, log.tsv; a plan holds architecture.md and slices.md | agents (gitignored) |

## Extending it (the modular parts)

- **A new intake source** (Datadog, Vercel logs, a support inbox, Linear): copy `factory/sources/_template.md`. No code.
- **A new reviewer** (performance, accessibility, copy): add `.claude/agents/factory-review-<role>.md` following an existing reviewer, plus one line in `config.json` `reviewers`. Give it `when` globs to run only on matching changes. The dashboard picks it up.
- **Drive the real app in reviews**: give the project a `verify-<app>` skill (`/factory setup` step 5 generates one with pstack's create-verification-skill), then a `verify_stack` in `config.json`. The orchestrator starts one stack per review round (`factory.py stack <job> up|down`), reviewers drive it and run its security probes, and evidence lands in `round-N/evidence/`.
- **Security scans**: the `security` block in `config.json` makes verify run gitleaks, osv-scanner and semgrep over just what the change introduces (`factory/bin/secscan.py`, also runnable by hand). A finding fails verify like a red test; a missing tool fails too; suppressions the change adds are listed for the security reviewer.
- **More checks**: add to a repo's `checks` in `config.json`, with `when` globs so they run only when their files change.
- **Several repos in one job** (a web app and its API): list both in `repos`; the spec names which it touches, and each gets its own worktree and branch.
- **A new upstream skill**: add it to `vendor/manifest.json`, `python3 vendor/vendor.py sync`, and give it a line in `factory/playbooks.md`.
- **Change the loop**: edit the diagram and **The pipeline** in `SKILL.md`. Every stage writes a file and every verdict is a first line, so stages can be added without touching the tool.

## Safety rails

- The factory **never pushes or deploys**. Merges are local, `--no-ff`, and only of the exact commit that passed verification, on top of the current base.
- Agents run in their own **git worktrees**; the guard blocks writes to the main checkout.
- The orchestrator **runs the checks itself**; the builder's "tests pass" is not evidence.
- **Verification before prose.** This follows Lauren Tan's trust pyramid: deterministic checks first, then runtime verification, then prose. With a `verify_stack`, reviewers run the real app and attack it (route exposure, cross-tenant reads) instead of reasoning about it.
- **Brakes**: two review rounds and two verify retries, then a human. Intake files tickets but never starts work.
- **Raw intake and job records are gitignored**: they can hold customer data.
- **Unattended runs** (`autopilot.py`) refuse to start on a failing preflight. They run under `dontAsk` with an allowlist, so anything not on it is refused rather than prompted. Web tools are denied, because backlog items can carry text from logs and issues. guard.py's `autopilot` role keeps the human's checkout from committing, resetting or switching branch. Merges are held for a human.

## Built on upstream skills

The agents do not reinvent TDD, debugging, spec writing or review. Each one reads the upstream
skills its role is built on (`factory/playbooks.md`), vendored verbatim with their licenses:
Matt Pocock's `tdd`, `diagnosing-bugs`, `code-review`, `to-spec` and `codebase-design`; pstack's
verification skills and principles; ponytail and `ponytail-review`; and Anthropic's security-review
prompt (via super-board). `/factory setup` uses pstack's `create-verification-skill` to give the
project a `verify-<app>` skill, so reviewers drive the real app. How to update or add one:
`vendor/README.md`. Which idea came from where: `docs/borrowed.md`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
