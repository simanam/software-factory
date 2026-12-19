# Software factory kit

A portable Claude Code software factory: `/factory` skill (orchestrator) + subagents + a stdlib Python tool + a static dashboard, installed into other repos with `install.sh`.

- **Stack:** Markdown (skill, agents, sources), Python 3.9+ stdlib only (`kit/factory/bin/`), one self-contained HTML file, bash installer.
- **Layout:** `kit/` is copied verbatim into a project and overwritten on update; `templates/factory/` is seeded once and then owned by the project. Never put project-specific content in `kit/`.
- **Tests:** `python3 -m unittest discover -s tests -v`, end to end against throwaway git repos. Run before every commit; a change to a guard rule or a merge path needs a test that fails without it.
- **Conventions:** agents get context from files and write exactly one file each; only `factory.py` writes `board.json`; verdicts are first lines; the factory never pushes.
- **Plans:** `docs/plans/` (task progress tracked with checkboxes).
