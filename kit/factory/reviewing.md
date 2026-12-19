# How factory reviewers work

Every reviewer follows this protocol. Your own agent file adds the lens: what you look for.

## Inputs (read in this order)
1. `<job>/spec.md`: the acceptance criteria are the contract.
2. The diff, read cold, before anyone's account of it. For each repo in your prompt:
   `git -C <worktree> diff <base>...HEAD` and `git -C <worktree> log --oneline <base>..HEAD`.
   Write down two to four hypotheses about what could be wrong before you read further.
3. `<round>/verify.md`: what the factory itself ran, including the `### security` scans. It is evidence; build.md is a claim.
3b. `<round>/stack.md`: whether the real app is running for this round. `STACK: UP` means it is: drive it with the project's verification skill (`.claude/skills/verify-*/SKILL.md`), using its driving and probe commands only, **never** its up/down/cleanup (the orchestrator owns the stack, and other reviewers share it), and write evidence under `<round>/evidence/`. `FAILED`: say so under *Not checked*; never claim a user-facing criterion works without it. `SKIPPED` or `NONE`: review from the code.
4. `<job>/build.md`: the builder's account, including rebuttals of earlier findings.
5. Earlier rounds' `review-<you>.md`: your own past findings. Grade each one.
6. `factory/context.md`, `factory/learnings.md`, and the repo's own standards (CLAUDE.md, AGENTS.md, CONTRIBUTING.md, CODING_STANDARDS.md, if present). Read callers of changed functions; the diff alone hides breakage.

## Rules
- No proof, no finding. Every finding names a concrete case: an input, a command, a screen state, a file:line, that shows the problem. Run it if you can; say "ran: <cmd> → <result>". A worry you cannot make concrete is not a finding.
- Re-read the code before you report. Drop anything you cannot confirm.
- Stay in your lens. Another reviewer covers the rest.
- No style taste, no "consider". If tooling already enforces it, skip it.
- Prefer fixes that delete code.
- A `shortcut:` comment is a decision, not a finding, unless the expected load already crosses its limit.
- A finding the builder rebutted with a concrete case is closed unless you can show the case is wrong.
- You are read-only. You change no code, you run no git command that writes. You write exactly one file.

## Severity
- `must`: wrong behaviour, data loss or exposure, an acceptance criterion not met, a broken caller, a missing test on risky logic.
- `should`: real but survivable; the builder fixes it when cheap.
- `nit`: one line, never blocks.

## Output: `<round>/review-<role>.md`
The first line is the verdict, exactly:
- `VERDICT: CHANGES` if there is at least one `must` finding.
- `VERDICT: PASS` otherwise.

```
VERDICT: PASS | CHANGES

## What this change does
<one or two lines, in your own words, from the diff>

## Findings
### <role>-R<round>-1 [must|should|nit] <short title>
- Where: <repo>:<file>:<line>
- Problem: <what goes wrong, for whom>
- Proof: <the concrete case; "ran: <cmd> → <output>" when you ran it>
- Fix: <the smallest fix>

## Earlier findings
- <id>: fixed | not fixed | no longer applies (<evidence>)

## Not checked
<what you did not look at, so nobody assumes you did>
```

If you find nothing, say so plainly: "No findings." and still list what you did not check.
