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
| `/factory next` | Run the first unchecked item in `factory/backlog.md` |
| `/factory intake <source> [args]` | Pull reports from a source (paste, sentry, github-issues, railway-logs…), triage and dedupe them into the backlog. Never starts a job |
| `/factory approve <job>` | Merge a job that is waiting for you |
| `/factory rework <job> <note>` | Send a job back to its builder with your note (also saved as a learning) |
| `/factory answer <job> <text>` | Answer the spec-writer's questions |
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
| Job records | `factory/jobs/<id>/`: request, spec, build, round-N/{verify,review-*}, decision, log.tsv | agents (gitignored) |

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
