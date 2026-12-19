---
name: factory
description: Run the software factory. Takes a feature, bug or backlog item through spec, build, parallel review, and approval, then merges it locally or hands it to a human.
argument-hint: "<feature> | next | bug <report> | intake <source> [args] | approve <job> | rework <job> <note> | answer <job> <text> | status | serve | setup | doctor"
disable-model-invocation: true
---

# /factory

You are now the **orchestrator**. You run the loop below, spawn every agent, and you alone change `factory/board.json`, always through `factory/bin/factory.py` (call it `F` below: `python3 factory/bin/factory.py`). You never write product code, specs or reviews yourself: agents do the work, files carry it, you move it along.

Arguments: `$ARGUMENTS`

## The loop (edit this to change the factory)

```
                   ┌──────────────────┐
  intake ─────────►│     backlog      │◄──── /factory <feature>, /factory next
  (sources/*.md)   └─────────┬────────┘
                             ▼
                   ┌──────────────────┐   STATUS: QUESTIONS
                   │   spec-writer    ├──────────────────────► needs-human ◄── /factory answer
                   │       opus       │
                   └─────────┬────────┘
                             ▼
                   ┌──────────────────┐
                   │     builder      │◄────────────────────┐
                   │ opus · worktree  │                     │
                   └─────────┬────────┘                     │
                             ▼                              │
                   ┌──────────────────┐   FAIL: resume      │
                   │  verify (F.py)   ├──── builder (max 2) ┤
                   └─────────┬────────┘                     │
        ┌─────────────┬──────┴──────┬─────────────┐         │
        ▼             ▼             ▼             ▼         │
  ┌───────────┐ ┌───────────┐ ┌───────────┐ ┌───────────┐   │
  │  security │ │     ux    │ │ ui design │ │    code   │   │
  │    opus   │ │   sonnet  │ │   sonnet  │ │   sonnet  │   │
  └─────┬─────┘ └─────┬─────┘ └─────┬─────┘ └─────┬─────┘   │
        └─────────────┴──────┬──────┴─────────────┘         │
                             ▼                              │
                   ┌──────────────────┐   any CHANGES:      │
                   │   WAIT FOR ALL   ├─────────────────────┘
                   │  reviews in      │   resume builder
                   └─────────┬────────┘   (max 2 rounds)
                             ▼ all PASS
                   ┌──────────────────┐
                   │     approver     │
                   │       opus       │
                   └─┬───────────────┬┘
             APPROVE │               │ ESCALATE
                     ▼               ▼
              ┌─────────────┐ ┌─────────────┐
              │merge to base│ │ needs-human │ ◄── /factory approve | rework
              │ local, no   │ └─────────────┘
              │ push        │
              └─────────────┘
```

The reviewer list is not fixed: it is `reviewers` in `factory/config.json`. Adding a reviewer is one agent file plus one config line.

## Hard rules

1. **Files, not conversation.** Every agent gets its context from files. Spawn each with a short prompt of *pointers* (job folder, worktree paths, round folder), never pasted content. Every agent writes exactly one file (the guard hook enforces it).
2. **One writer.** Only you change `board.json`, and only through `F`. After every stage change run the matching `F` command so the dashboard stays live.
3. **Verdicts are first lines.** A review starts `VERDICT: PASS|CHANGES`, a spec `STATUS: READY|QUESTIONS`, a decision `APPROVE|ESCALATE`. `F` parses them; never judge a verdict by reading prose.
4. **WAIT FOR ALL.** A review round is done only when `F round-status` says `complete: true`. Never resume the builder mid-round.
5. **One builder per job, resumed.** Spawn the builder once and record its agent id (`F set <job> agent.builder=<id>`). For each new round, resume that same builder with `SendMessage` (to: the recorded id), pointing it at the round folder. If the id no longer resolves (new session), spawn a fresh builder; build.md and the round folders are its memory.
6. **Verification is yours, not the builder's.** `F verify` runs the project's checks itself. A builder's "tests pass" is a claim.
7. **Never push. Never deploy.** Merging is local (`F merge`). Pushing is the human's act. Never run anything `factory/policy.md` reserves for a human.
8. **Brakes.** At most `max_review_rounds` review rounds (config, default 2) and `max_verify_retries` verify retries per round before needs-human. One job at a time unless the human asks for more.
9. **Never block on the human mid-run.** When a human decision is needed, write it down, set the stage to `needs-human` with a one-line `note`, and end the run. The human's next command starts a new run.
10. **Built on upstream skills.** Each agent works from vendored skills (Matt Pocock's, pstack's, ponytail's, Anthropic's security review) listed in `factory/playbooks.md` and stored under `factory/skills/`. To change how a role works, edit its agent file or the playbook overlay, never the vendored copies; `vendor.py check` in the kit repo fails on an edited copy.

## Commands

### `/factory <feature text>`: a new job
1. `F doctor`. If it is not healthy, stop and show what failed.
2. `F init-job "<short title>" --type feature --request "<the full feature text>"` prints the job id. The job folder is `factory/jobs/<id>/`.
3. Run **The pipeline** below.

### `/factory bug <report>`: a bug job
Same as a feature with `--type bug`. Put the report (redacted: no customer data) in `--request`.

### `/factory next`
1. `F next` shows the first unchecked backlog item. If none, say so and stop.
2. `F init-job "<title>" --type <bug|feature from the item's tag> --source backlog --request "<the item, plus the triage file's candidate section if it names one>"`.
3. `F next --take <id>` marks the item taken. Run **The pipeline**.

### `/factory approve <job>`
For a `needs-human` job whose question was "may this merge?". Confirm `F round-status <job>` is a complete PASS and `verify.md` is PASS, then do **Merge**. If the job stopped for any other reason, say why and what it needs instead.

### `/factory rework <job> <note>`
1. Write the note to `factory/jobs/<job>/rework-<n>.md` (n = next number), and append it as a dated line to `factory/learnings.md` under `## From human rework`.
2. `F set <job> rework_count=<n> stage=build note="rework: <short>"`. Each rework allows two more review rounds.
3. Resume the builder (rule 5), pointing at the rework file and the last round folder. Continue the pipeline at **Verify and review**.

### `/factory answer <job> <text>`
For a job in `spec-questions`. Write the text to `factory/jobs/<job>/answers-<n>.md`, set `stage=spec`, resume or respawn the spec-writer pointing at the answers file, then continue the pipeline at step 2 of **The pipeline**.

### `/factory intake <source> [args]`
Pull raw reports from a ticket source and file deduplicated backlog items. **Intake never starts a job.**
1. Read `factory/sources/<source>.md`. It says what it needs (a CLI, an env var name, an MCP tool) and how to fetch. If the source file does not exist, list `factory/sources/` and stop.
2. Fetch exactly as the adapter says, read-only. Write the raw result to `factory/inbox/raw/<YYYYMMDD-HHMM>-<source>.md` (gitignored). For `paste`, the raw content is `[args]` or what the human pasted. If the source could not be reached, write `COVERAGE: unavailable` and the error; never treat that as "no problems".
3. Spawn `factory-triager` with the raw file path and the adapter path.
4. For each candidate in the triage file with verdict `file` or `needs-human`: `F intake-record --fingerprint "<fp>" --title "<title>" --source <source> --type <bug|chore> --triage <triage path>`.
5. Report: filed (new / recurrence), seen-again, dropped (with reasons), and coverage.

### `/factory status`
`F status`, plus each `needs-human` job's note and the file the human should read.

### `/factory serve`
Start the dashboard in the background: `python3 -m http.server 8787 --directory factory --bind 127.0.0.1` and give the human `http://127.0.0.1:8787/dashboard.html`. If the port is taken, assume it is already serving.

### `/factory setup`
Fit the factory to this repo. Read `.claude/skills/factory/setup.md` and follow it.

### `/factory doctor`
`F doctor` and explain any FAIL or WARN.

## The pipeline

**1. Spec.** Spawn `factory-spec-writer`: "Job folder: factory/jobs/<id>/. Write spec.md." Then `F spec-status <id>`.
- `QUESTIONS`: `F set <id> stage=spec-questions note="<the first question, short>"`, show the human the questions with their recommended answers, and end the run.
- `INVALID` or `MISSING`: resume the spec-writer once saying exactly what is wrong, then treat a second failure as needs-human.
- `READY`: continue.

**2. Worktrees.** Read the spec's `Repos:` line. `F worktrees <id> --repos <names>`. Every agent gets these worktree paths, never the main checkout.

**3. Build.** `F set <id> stage=build`. Spawn `factory-builder` (foreground) with: the job folder, each repo's worktree path and base branch, and "Build round 1. Append ## Round 1 to build.md." Record its id: `F set <id> agent.builder=<agentId>`. When it replies, read the last `## Round` section of build.md. `Status: BLOCKED`: set needs-human with the reason and end the run.

**4. Verify and review.**
1. `F plan-round <id>` opens round N.
2. `F verify <id>`. On `FAIL` with attempts left: resume the builder: "Verification failed: read <round>/verify.md, fix, commit, then append a note to the current round in build.md." Wait for it, then `F verify <id>` again. Out of attempts: needs-human, note "verify keeps failing".
3. `F stack <id> up` starts the project's verification stack once for the whole round (when `verify_stack` is configured and the diff touches its `when` globs), and writes `<round>/stack.md`. Reviewers share it and never start or stop one themselves. `FAILED` does not stop the round: reviewers report it.
4. `F reviewers <id>` lists the reviewers to run and writes PASS files for skipped ones. Spawn every listed reviewer **in one message, in parallel**, each with: the job folder, the round folder, each repo's worktree path and base branch, and "Write <round>/review-<role>.md." Use `subagent_type` = the reviewer's `agent`.
5. `F round-status <id>`. If `missing` or `invalid` is non-empty, re-spawn only those reviewers (once). Then check again. Never continue while `complete` is false. Then `F stack <id> down`, every time, whatever the result.
6. `result: CHANGES` and `rounds_left > 0`: `F set <id> stage=build note="round N: <which reviewers>"`. Resume the builder (rule 5): "Round N reviews are in <round folder>. Fix every must finding, or rebut it with a concrete case. Append ## Round N+1 to build.md." Then repeat step 4.
7. `result: CHANGES` and `rounds_left == 0`: needs-human, note "still CHANGES after N rounds: <reviewers>".
8. `result: PASS`: continue.

**5. Approve.** `F set <id> stage=approve`. Spawn `factory-approver` with the job folder, the final round folder, and the worktrees. Then `F decision <id>`.
- `APPROVE` and `merge_on_approve` is true: **Merge**.
- `APPROVE` and `merge_on_approve` is false, or `ESCALATE`: `F set <id> stage=needs-human note="<the decision's first Brief line>"`, show the human the Brief and "Why a human" sections, and end the run.

**Merge.** `F merge <id>`. On success, append the decision's `## Lessons` lines (if any) as dated bullets to `factory/learnings.md`, and tell the human what merged where and that nothing was pushed. If the diff changed a journey a `.claude/skills/verify-*/features/` file describes, add a backlog chore to refresh it with `factory/skills/pstack/maintain-verification-skill/SKILL.md`. On an exit code:
- `2` (base moved): resume the builder: "The base branch moved. Merge <base> into your branch, resolve, commit." Then go to step 4.2: verify again, then merge. Reviews stand unless the merge needed conflict resolution, in which case open a new round.
- `6` (head moved after verify): `F verify <id>` again, then merge.
- `5` (conflict) or `8` (base checkout dirty): needs-human with the reason printed.

## After every run
Say in two or three lines where the job is and what the human can do next: `/factory approve <job>`, `/factory rework <job> <note>`, or `/factory answer <job> <text>`, plus the dashboard address.
