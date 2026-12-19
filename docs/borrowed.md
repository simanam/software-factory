# What came from where

| Idea | Source | Where it lives here |
|---|---|---|
| Vocabulary: tasks, triggers, ticket sources; "a run never waits for a human"; brakes and throttles; dedupe question per source | mattpocock/skills `software-factory` | SKILL.md hard rules 8–9, `sources/README.md` |
| Spec with test seams agreed first; checkable acceptance criteria; vertical slices | mattpocock `to-spec`, `to-tickets`, `triage` | `factory-spec-writer` |
| Bug lane: one red-capable repro command before any fix; red before green; redact first | mattpocock `diagnosing-bugs`, `tdd` | spec-writer (Test seams), builder |
| Code review on two axes (spec, standards); standards read at review time, not build time | mattpocock `code-review`, `retro` | `factory-review-code` |
| Context pointers instead of pasted content; fresh context per agent | mattpocock `implement-spec`, `writing-for-agents` | SKILL.md hard rule 1 |
| Out-of-scope record so rejected ideas are not refiled | mattpocock `triage` | `out-of-scope.md`, triager |
| Builder ladder (skip, reuse, stdlib, installed dep, one line, minimum); "lazy about the solution, never about the change"; risk-tied test rule; `shortcut:` markers; skipped/risk line | ponytail | `factory-builder` |
| "No case, no finding"; prefer fixes that delete code; Lean line; Not checked | ponytail-review | `reviewing.md`, code reviewer |
| Findings rebutted with a concrete case stay closed across rounds | ponytail-task-to-pr | `reviewing.md` |
| Prove it on the real artifact; the verifier never wrote the code | pstack `prove-it-works`, autopilot | `factory.py verify`, approver |
| Attack the premise after repeated failed fixes | pstack | builder (Rounds) |
| Never block on the human: stop, write it down, end the run | pstack | SKILL.md hard rule 9 |
| A lesson repeated becomes a check, not more prose | pstack `encode-lessons-in-structure` | approver (Lessons), `learnings.md` |
| Decision log per run | pstack overnight guide | `jobs/<id>/log.tsv` |
| One writer for shared state | pstack `separate-before-serializing-shared-state` | `factory.py` is the only board writer |
| Intake contract: coverage read/empty/unavailable/truncated, unavailable is never empty, fingerprint per source, recurrence of closed items, unclear is not a drop | super-board `super-collect` | `sources/`, triager, `intake-record` |
| Merge gate pinned to the verified head; base must not have moved; distinct exit codes routed to different next steps | super-board merge gate | `factory.py merge` |
| Read the diff and form hypotheses before the builder's summary; grade earlier findings | super-board `super-review` | `reviewing.md` |
| Guard hooks: no push, no secret reads, no deletes outside the work area | super-board hooks | `guard.py`, scoped per agent |
| Unattended loop: preflight halts (run alive, orphan workers, checks not runnable), one job at a time, "no progress" halt, graceful stop, resume from the board | super-board `run` / `stop` | `autopilot.py` |
| Hard caps before trust: job count, dollars, a human-curated queue, drafts not deploys | Matt Pocock (AFK agents, "start slow"); pstack benny (budgets in config, draft PRs only, fail closed) | `autopilot` config, merges held |
| One fresh `claude -p` per unit of work, the board as memory between them | ponytail `task-to-pr`; ralph-loop's re-fed prompt | `autopilot.py run_session` |
| Approval brief with merge danger (one-way or two-way door, blast radius) | mattpocock `pr` | `factory-approver` |
| Tracer-bullet vertical slices with blocking edges; prefactor first; expand-migrate-contract for wide refactors | mattpocock `to-tickets` (vendored) | `factory-planner`, `slices.md`, blocker-aware `next` |
| Two shapes before code; one owner per piece of state; idempotent operations; separate before serializing shared state; model the domain | pstack `architect` + principles (vendored) | `factory-architect`, `architecture.md` |
| Glossary and decision records, written the moment they crystallise | mattpocock `domain-modeling` (vendored) | *Decisions* in `architecture.md` |
| Failure modes, capacity and its first limit, backup and restore, how a human finds out: no upstream skill covers it | the factory's own (playbook *architect*) | required sections checked by `arch-status` |
| Trust pyramid (deterministic, then runtime/formal verification, then prose); every correction becomes a check; most tokens go to verification; feature maps; a reusable driver CLI | Lauren Tan (pstack) talks, 2026 | `verify_stack`, `factory.py stack`, reviewing.md 3b, the project's `verify-<app>` skill |

## Vendored, not just borrowed (v1.1)

The rows above are ideas restated in the factory's own files. Since v1.1 the source skills also ship
**verbatim** in `kit/factory/skills/`, and each agent reads them (`kit/factory/playbooks.md`), so the
factory follows the upstream text and gets upstream fixes through `vendor.py sync`. Not vendored, and
why: pstack `interrogate` and `figure-it-out` (depend on pstack's `arena` and `poteto-mode`, which
assume Cursor's multi-model runner); ponytail `audit`/`gain`/`help`/`task-to-pr` (whole-repo or
interactive, not a pipeline stage); mattpocock `grilling` (needs a human in the loop, which the spec
writer's QUESTIONS status replaces).

Deliberately left out: GitHub Projects as the state store, multi-host adapters, model-tier ladders,
cross-vendor judging, automatic skill calibration. Each is a later module, not a starting need.
