# Vendored skills

The factory builds on skills other people wrote and maintain, instead of rewriting them. They are
copied **verbatim** into `kit/factory/skills/<source>/<skill>/` (so they ship to every project with
`install.sh`), pinned to a commit, with each source's LICENSE and a SOURCE.md beside them.

| Source | License | Skills |
|---|---|---|
| [mattpocock/skills](https://github.com/mattpocock/skills) | MIT | tdd, diagnosing-bugs, code-review, to-spec, codebase-design |
| [cursor/plugins › pstack](https://github.com/cursor/plugins/tree/main/pstack) | MIT | create/maintain-verification-skill, 8 principles |
| [EricTechPro/super-board](https://github.com/EricTechPro/super-board) | MIT (the skill: MIT, Anthropic) | pr-security-review |
| [dietrichgebert/ponytail](https://github.com/dietrichgebert/ponytail) | MIT | ponytail, ponytail-review, ponytail-debt |

## Why they are reference files, not registered skills

They live under `factory/skills/`, not `.claude/skills/`, and each agent Reads them by path
through `factory/playbooks.md`. Measured against the Claude Code docs: a subagent can preload a
skill only if Claude may also invoke it, and pstack's principles are `disable-model-invocation`,
so they can be neither preloaded nor invoked by an agent. Registering the rest would also put
fifteen extra skills in every project's listing, some colliding with built-ins (`code-review`).

## Never edit the copies

How the factory adapts a skill (no human in the loop, no sub-agents, no issue tracker, its own
output format) is written once in `kit/factory/playbooks.md`, the overlay. Edits to a copy would
be lost on the next sync, so `vendor.py check` (run by the test suite) fails on one.

## Commands

```bash
python3 vendor/vendor.py outdated            # pinned commit vs upstream HEAD (network)
python3 vendor/vendor.py sync [--src DIR]    # re-copy from the pinned commits, rewrite lock.json
python3 vendor/vendor.py check               # copies match lock.json
```

To take an upstream update: bump `commit` in `manifest.json`, `sync`, read the diff of
`kit/factory/skills/` like any third-party change, fix `playbooks.md` if a path moved, run the tests.
To add a skill: add its path to `manifest.json`, `sync`, and give it a line in `playbooks.md`
(a test fails on a vendored skill that no playbook uses).
