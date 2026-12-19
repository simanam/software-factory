#!/usr/bin/env python3
"""guard.py <role>: PreToolUse hook for factory subagents.

Wired in each agent's frontmatter, so it guards that agent only, never the
human's own session. Exit 2 blocks the tool call and shows stderr to the agent.
Any error inside the guard fails OPEN (exit 0): a broken guard must not wedge
the factory, and the merge gate is the backstop.

Roles: builder | spec | architect | planner | review:<role> | approver | triager | autopilot

`autopilot` is the outer layer for an unattended run (factory/bin/autopilot.py wires it into
the run's settings, so it sees the orchestrator and every agent): beyond the rules every role
gets, git that changes state and deleting happen only under the worktree root, and files are
written only in the project, the worktree root, or a temp directory. The human's own checkout
never changes branch, commits or resets while nobody is watching.
"""
import json
import os
import re
import sys
from pathlib import Path

GIT_MUTATE = re.compile(
    r"\bgit\b[^|;&]*\b(commit|push|checkout|switch|reset|merge|rebase|cherry-pick|revert|stash|"
    r"tag|worktree|branch\s+-[dDmM]|clean|restore|am|apply|update-ref|filter-branch)\b")
PUSH = re.compile(r"\bgit\b[^|;&]*\bpush\b")
DELETE = re.compile(r"(^|[\s;&|(])(rm|rmdir|unlink|shred)\s|\bfind\b[^|;&]*-delete\b")
SECRET_FILE = re.compile(r"(^|/)(\.env(\.[\w-]+)?|\.npmrc|\.netrc|id_(rsa|ed25519)[^/]*|[^/]*\.pem|credentials(\.json)?)$")
SECRET_READ = re.compile(
    r"\b(cat|less|more|head|tail|bat|grep|rg|sed|awk|source|xxd|strings|cp|scp|base64)\b[^|;&]*"
    r"(\.env(?!\.example)(\.[\w-]+)?\b|\.npmrc|id_rsa|id_ed25519|\.pem\b)")
TEMP = re.compile(r"(^|[\s'\"=])(/private)?(/tmp|/var/folders)/")
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def block(msg):
    print(f"factory guard: {msg}", file=sys.stderr)
    sys.exit(2)


def main():
    role = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    data = json.load(sys.stdin)
    tool = data.get("tool_name", "")
    ti = data.get("tool_input") or {}
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".").resolve()
    factory = project / "factory"
    cfg = {}
    try:
        cfg = json.loads((factory / "config.json").read_text())
    except Exception:
        pass
    wt_root = Path(os.path.expanduser(cfg.get("worktree_root", f"~/.factory-worktrees/{project.name}"))).resolve()
    deny = [re.compile(p) for p in cfg.get("guard", {}).get("deny_patterns", [])]

    # ---- reading secrets, any role
    path = ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or ""
    if path and SECRET_FILE.search(path) and not path.endswith(".example"):
        block(f"{path} looks like a secrets file. Agents never read secrets; ask the human for what you need.")

    if tool == "Bash":
        cmd = ti.get("command", "")
        if PUSH.search(cmd):
            block("the factory never pushes. Commit on your branch; the human pushes.")
        if SECRET_READ.search(cmd):
            block("that command reads a secrets file. Agents never read secrets.")
        for d in deny:
            if d.search(cmd):
                block(f"command matches a project deny pattern ({d.pattern}). See factory/config.json guard.deny_patterns.")
        if role == "autopilot":
            in_wt = str(wt_root) in cmd or Path(data.get("cwd") or "/").resolve().is_relative_to(wt_root)
            if GIT_MUTATE.search(cmd) and not in_wt:
                block(f"unattended, git that changes state runs only inside a worktree under {wt_root}. "
                      "The factory merges with factory.py merge; it never commits in the main checkout.")
            if DELETE.search(cmd) and not in_wt and not TEMP.search(cmd):
                block(f"unattended, deleting files is allowed only under {wt_root} or a temp directory.")
        elif role == "builder":
            in_wt = str(wt_root) in cmd or Path(data.get("cwd") or "/").resolve().is_relative_to(wt_root)
            if re.search(r"\bgit\b[^|;&]*\b(checkout|switch|reset\s+--hard|clean|worktree|branch\s+-[dD])\b", cmd) and not in_wt:
                block(f"run branch-changing git commands only inside your worktree under {wt_root} "
                      f"(use `git -C <worktree> ...`). Never touch the main checkout.")
            if DELETE.search(cmd) and not in_wt and "/tmp" not in cmd:
                block(f"deleting files is allowed only inside your worktree under {wt_root}.")
        else:
            if GIT_MUTATE.search(cmd):
                block(f"the {role} agent is read-only on git. Read with git log/diff/show only.")
            if DELETE.search(cmd) and "/tmp" not in cmd:
                block(f"the {role} agent does not delete files.")

    if tool in WRITE_TOOLS:
        p = Path(path).expanduser()
        p = p.resolve() if p.is_absolute() else (project / p).resolve()
        s = str(p)
        jobs = str(factory / "jobs") + os.sep
        if role == "autopilot":
            roots = [project, wt_root] + [Path(t).resolve() for t in ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")]
            if not any(p == r or p.is_relative_to(r) for r in roots):
                block(f"unattended, files are written only in {project}, under {wt_root}, or in a temp directory. Not {s}.")
        elif role == "builder":
            ok = s.startswith(str(wt_root) + os.sep) or (s.startswith(jobs) and p.name == "build.md")
            if not ok:
                block(f"the builder writes code only inside its worktree under {wt_root}, "
                      f"and notes only to factory/jobs/<id>/build.md. Not {s}.")
        elif role == "spec":
            if not (s.startswith(jobs) and p.name == "spec.md"):
                block(f"the spec-writer writes only factory/jobs/<id>/spec.md. Not {s}.")
        elif role in ("architect", "planner"):
            want = "architecture.md" if role == "architect" else "slices.md"
            if not (s.startswith(jobs) and p.name == want):
                block(f"the {role} writes only factory/jobs/<id>/{want}. Not {s}.")
        elif role.startswith("review:"):
            want = f"review-{role.split(':', 1)[1]}.md"
            if tool != "Write" or not (s.startswith(jobs) and p.name == want and p.parent.name.startswith("round-")):
                block(f"this reviewer writes only factory/jobs/<id>/round-<n>/{want}, with Write. Not {s}.")
        elif role == "approver":
            if not (s.startswith(jobs) and p.name == "decision.md"):
                block(f"the approver writes only factory/jobs/<id>/decision.md. Not {s}.")
        elif role == "triager":
            if not (s.startswith(str(factory / "inbox") + os.sep) and p.name.endswith("-triage.md")):
                block(f"the triager writes only factory/inbox/<name>-triage.md. Not {s}.")
        else:
            block(f"unknown role '{role}' may not write files.")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # fail open, loudly
        print(f"factory guard: internal error, allowing ({e})", file=sys.stderr)
        sys.exit(0)
