#!/usr/bin/env python3
"""factory.py: the deterministic half of the software factory.

Agents write markdown. This script does everything that must be exact:
the board, worktrees, verification, counting verdicts, merging, intake dedupe.
The orchestrator (the session running /factory) is its only caller, which makes
it the only writer of board.json.

Standard library only, Python 3.9+. Run `factory.py --help`.
"""
import argparse
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

FACTORY = Path(os.environ.get("FACTORY_DIR") or Path(__file__).resolve().parent.parent)
PROJECT = FACTORY.parent
BOARD = FACTORY / "board.json"
CONFIG = FACTORY / "config.json"
JOBS = FACTORY / "jobs"
BACKLOG = FACTORY / "backlog.md"
INBOX = FACTORY / "inbox"
LEDGER = INBOX / "ledger.json"

STAGES = ["spec", "spec-questions", "build", "verify", "review", "approve",
          "needs-human", "merged", "dropped"]
VERDICT_RE = re.compile(r"^\s*VERDICT:\s*(PASS|CHANGES)\b", re.I)
DECISION_RE = re.compile(r"^\s*(APPROVE|ESCALATE)\b", re.I)
SPEC_RE = re.compile(r"^\s*STATUS:\s*(READY|QUESTIONS)\b", re.I)


# ---------------------------------------------------------------- utilities

def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def die(msg, code=1):
    print(f"factory: {msg}", file=sys.stderr)
    sys.exit(code)


def out(obj):
    print(json.dumps(obj, indent=2) if not isinstance(obj, str) else obj)


def write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def load_json(path, default):
    if not path.exists():
        return default
    with open(path) as f:
        return json.load(f)


def config():
    if not CONFIG.exists():
        die(f"no config at {CONFIG}. Run /factory setup.")
    cfg = load_json(CONFIG, {})
    cfg.setdefault("max_review_rounds", 2)
    cfg.setdefault("max_verify_retries", 2)
    cfg.setdefault("merge_on_approve", True)
    cfg.setdefault("reviewers", [])
    cfg.setdefault("repos", [{"name": PROJECT.name, "path": ".", "base": "main", "checks": []}])
    cfg.setdefault("worktree_root", f"~/.factory-worktrees/{PROJECT.name}")
    return cfg


def worktree_root(cfg):
    return Path(os.path.expanduser(cfg["worktree_root"])).resolve()


def repo_path(repo):
    p = Path(os.path.expanduser(repo["path"]))
    return (p if p.is_absolute() else PROJECT / p).resolve()


def repo_by_name(cfg, name):
    for r in cfg["repos"]:
        if r["name"] == name:
            return r
    die(f"unknown repo '{name}'. Known: {', '.join(r['name'] for r in cfg['repos'])}")


def git(cwd, *args, check=True):
    p = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        die(f"git {' '.join(args)} failed in {cwd}:\n{p.stderr.strip()}")
    return p.stdout.strip() if check else p


def matches(path, globs):
    return any(fnmatch.fnmatch(path, g) for g in globs)


def slug(text, n=40):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].rstrip("-") or "job"


# ---------------------------------------------------------------- board

def board():
    b = load_json(BOARD, {"version": 1, "jobs": []})
    b.setdefault("jobs", [])
    return b


def save(b):
    cfg = load_json(CONFIG, {})
    b["project"] = cfg.get("project", PROJECT.name)
    b["reviewers"] = [r["role"] for r in cfg.get("reviewers", [])]
    b["stages"] = STAGES
    b["updated"] = now()
    for j in b["jobs"]:
        d = JOBS / j["id"]
        j["files"] = sorted(str(p.relative_to(d)) for p in d.rglob("*")
                            if p.is_file() and not p.name.startswith(".")) if d.exists() else []
    write_atomic(BOARD, json.dumps(b, indent=2) + "\n")


def job(b, jid):
    for j in b["jobs"]:
        if j["id"] == jid or j["id"].startswith(jid + "-") or j["id"].split("-")[0] == jid:
            return j
    die(f"no job '{jid}'")


def log(jid, phase, decision, why=""):
    p = JOBS / jid / "log.tsv"
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a") as f:
        if new:
            f.write("ts\tphase\tdecision\twhy\n")
        clean = lambda s: str(s).replace("\t", " ").replace("\n", " ")
        f.write(f"{now()}\t{clean(phase)}\t{clean(decision)}\t{clean(why)}\n")


def round_dir(j, n=None):
    return JOBS / j["id"] / f"round-{n or j['round']}"


# ---------------------------------------------------------------- commands

def cmd_init_job(a):
    b = board()
    nums = [int(j["id"].split("-")[0]) for j in b["jobs"] if j["id"].split("-")[0].isdigit()]
    jid = f"{(max(nums) + 1) if nums else 1:03d}-{slug(a.title)}"
    d = JOBS / jid
    d.mkdir(parents=True, exist_ok=True)
    request = a.request or a.title
    write_atomic(d / "request.md", f"# {a.title}\n\nType: {a.type}\nSource: {a.source}\n\n{request}\n")
    b["jobs"].append({
        "id": jid, "title": a.title, "type": a.type, "source": a.source,
        "stage": "spec", "round": 0, "branch": f"factory/{jid}", "repos": {},
        "rounds": [], "reviews": {}, "agents": {}, "note": "",
        "verify_attempts": 0, "rework_count": 0,
        "created": now(), "updated": now(),
    })
    save(b)
    log(jid, "intake", "created", f"type={a.type} source={a.source}")
    out(jid)


def cmd_set(a):
    b = board()
    j = job(b, a.job)
    for kv in a.pairs:
        if "=" not in kv:
            die(f"expected key=value, got '{kv}'")
        k, v = kv.split("=", 1)
        if k == "stage" and v not in STAGES:
            die(f"stage must be one of {STAGES}")
        if k.startswith("agent."):
            j["agents"][k[6:]] = v
        else:
            j[k] = int(v) if v.isdigit() else v
        if k == "stage":
            log(j["id"], "stage", v, j.get("note", ""))
    j["updated"] = now()
    save(b)
    out({k: j.get(k) for k in ("id", "stage", "round", "note", "agents")})


def cmd_spec_status(a):
    b = board()
    j = job(b, a.job)
    p = JOBS / j["id"] / "spec.md"
    if not p.exists():
        out({"status": "MISSING"})
        return
    first = next((l for l in p.read_text().splitlines() if l.strip()), "")
    m = SPEC_RE.match(first)
    out({"status": m.group(1).upper() if m else "INVALID", "first_line": first})


def cmd_worktrees(a):
    cfg = config()
    b = board()
    j = job(b, a.job)
    root = worktree_root(cfg)
    names = a.repos.split(",") if a.repos else [cfg["repos"][0]["name"]]
    for name in names:
        r = repo_by_name(cfg, name)
        rp = repo_path(r)
        wt = root / name / j["id"]
        if not wt.exists():
            wt.parent.mkdir(parents=True, exist_ok=True)
            exists = git(rp, "rev-parse", "--verify", "--quiet", j["branch"], check=False).returncode == 0
            if exists:
                git(rp, "worktree", "add", str(wt), j["branch"])
            else:
                git(rp, "worktree", "add", "-b", j["branch"], str(wt), r.get("base", "main"))
            for rel in r.get("link_files", []):
                src, dst = rp / rel, wt / rel
                if src.exists() and not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    os.symlink(src, dst)
        j["repos"].setdefault(name, {"worktree": str(wt), "base": r.get("base", "main"),
                                     "setup_done": [], "verified_sha": None})
    j["updated"] = now()
    save(b)
    log(j["id"], "worktrees", ",".join(names))
    out(j["repos"])


def changed_files(wt, base):
    files = set()
    mb = git(wt, "merge-base", base, "HEAD", check=False)
    if mb.returncode == 0:
        files |= set(filter(None, git(wt, "diff", "--name-only", mb.stdout.strip()).splitlines()))
    files |= set(filter(None, git(wt, "ls-files", "--others", "--exclude-standard").splitlines()))
    return sorted(files)


def cmd_changes(a):
    b = board()
    j = job(b, a.job)
    res = {}
    for name, r in j["repos"].items():
        wt = Path(r["worktree"])
        res[name] = {"files": changed_files(wt, r["base"]),
                     "dirty": bool(git(wt, "status", "--porcelain", "--untracked-files=no")),
                     "head": git(wt, "rev-parse", "HEAD")}
    out(res)


def cmd_plan_round(a):
    b = board()
    j = job(b, a.job)
    j["round"] += 1
    j["verify_attempts"] = 0
    round_dir(j).mkdir(parents=True, exist_ok=True)
    j["rounds"].append({"n": j["round"], "verify": "pending", "reviews": {}})
    j["reviews"] = {}
    j["stage"] = "verify"
    j["updated"] = now()
    save(b)
    log(j["id"], "round", f"round-{j['round']} opened")
    out({"round": j["round"], "dir": str(round_dir(j))})


def run_shell(cmd, cwd, timeout):
    try:
        p = subprocess.run(cmd, shell=True, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)
    except subprocess.TimeoutExpired as e:
        return 124, f"TIMEOUT after {timeout}s\n{(e.stdout or '')}{(e.stderr or '')}"


def cmd_verify(a):
    """Run the configured checks whose `when` globs match a changed file.

    The builder saying "tests pass" is not evidence; this run is. It pins the
    verified HEAD per repo so merge can refuse code nobody verified."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    if not j["round"]:
        die("no round open; run plan-round first")
    j["verify_attempts"] += 1
    timeout = int(cfg.get("check_timeout_s", 1800))
    lines, ok = [], True
    for name, r in j["repos"].items():
        repo = repo_by_name(cfg, name)
        wt = Path(r["worktree"])
        files = changed_files(wt, r["base"])
        if git(wt, "status", "--porcelain", "--untracked-files=all"):
            ok = False
            lines.append(f"## {name}\n\nFAIL: uncommitted changes in {wt}. The builder must commit its work.\n")
            continue
        head = git(wt, "rev-parse", "HEAD")
        lines.append(f"## {name}  (HEAD {head[:10]}, {len(files)} changed files)\n")
        if not files:
            lines.append("No changes in this repo.\n")
            r["verified_sha"] = head
            continue
        checks = [c for c in repo.get("checks", []) if not c.get("when") or any(matches(f, c["when"]) for f in files)]
        if not checks:
            lines.append("WARNING: no configured check covers these files. Nothing was verified here.\n")
        for c in checks:
            if c.get("setup") and c["name"] not in r["setup_done"]:
                code, text = run_shell(c["setup"], wt, timeout)
                lines.append(f"### setup `{c['name']}`: exit {code}\n")
                if code != 0:
                    ok = False
                    lines.append("```\n" + "\n".join(text.splitlines()[-40:]) + "\n```\n")
                    continue
                r["setup_done"].append(c["name"])
            code, text = run_shell(c["run"], wt, timeout)
            ok = ok and code == 0
            lines.append(f"### `{c['name']}`: {'PASS' if code == 0 else 'FAIL'} (exit {code})\n\n$ {c['run']}\n")
            lines.append("```\n" + "\n".join(text.splitlines()[-60:]) + "\n```\n")
        sec = cfg.get("security")
        if sec and repo.get("security", True) is not False:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import secscan
            try:
                sok, md, _ = secscan.scan_repo(wt, r["base"], sec, round_dir(j) / "security" / name)
            except Exception as e:   # a scan that crashed is not a scan that passed
                sok, md = False, f"### security: FAIL\n\nsecscan crashed: {e}\n"
            ok = ok and sok
            lines.append(md)
        r["verified_sha"] = head if ok else None
    verdict = "PASS" if ok else "FAIL"
    body = f"VERIFY: {verdict}\n\nRound {j['round']}, attempt {j['verify_attempts']}, {now()}\n\n" + "\n".join(lines)
    write_atomic(round_dir(j) / "verify.md", body)
    j["rounds"][-1]["verify"] = verdict
    j["updated"] = now()
    save(b)
    log(j["id"], "verify", verdict, f"attempt {j['verify_attempts']}")
    out({"verify": verdict, "attempt": j["verify_attempts"],
         "max_attempts": cfg["max_verify_retries"] + 1, "file": str(round_dir(j) / "verify.md")})


def cmd_reviewers(a):
    """Decide which reviewers run this round. A reviewer with `when` globs that
    match no changed file gets a PASS file written for it, so WAIT FOR ALL still
    counts every reviewer and the dashboard still shows every chip."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    files = []
    for name, r in j["repos"].items():
        files += [f"{name}:{f}" if len(j["repos"]) > 1 else f for f in changed_files(Path(r["worktree"]), r["base"])]
    plain = [f.split(":", 1)[-1] for f in files]
    run, skipped = [], []
    for rv in cfg["reviewers"]:
        p = round_dir(j) / f"review-{rv['role']}.md"
        if rv.get("when") and not any(matches(f, rv["when"]) for f in plain):
            write_atomic(p, f"VERDICT: PASS\n\nSkipped by the factory: no changed file matches this reviewer's paths ({', '.join(rv['when'])}).\n")
            skipped.append(rv["role"])
        elif not p.exists():
            run.append({"role": rv["role"], "agent": rv["agent"], "file": str(p)})
    j["stage"] = "review"
    j["updated"] = now()
    save(b)
    out({"round": j["round"], "run": run, "skipped": skipped, "changed_files": files})


def cmd_round_status(a):
    """WAIT FOR ALL: the round is complete only when every reviewer's file exists."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    verdicts, missing, invalid = {}, [], []
    for rv in cfg["reviewers"]:
        p = round_dir(j) / f"review-{rv['role']}.md"
        if not p.exists():
            missing.append(rv["role"])
            verdicts[rv["role"]] = "pending"
            continue
        first = next((l for l in p.read_text().splitlines() if l.strip()), "")
        m = VERDICT_RE.match(first)
        if not m:
            invalid.append(rv["role"])
            verdicts[rv["role"]] = "invalid"
        else:
            verdicts[rv["role"]] = m.group(1).upper()
    complete = not missing and not invalid
    result = "WAITING" if not complete else ("PASS" if all(v == "PASS" for v in verdicts.values()) else "CHANGES")
    j["reviews"] = verdicts
    if j["rounds"]:
        j["rounds"][-1]["reviews"] = verdicts
        j["rounds"][-1]["result"] = result
    j["updated"] = now()
    save(b)
    if complete:
        log(j["id"], "review", result, json.dumps(verdicts))
    out({"round": j["round"], "complete": complete, "result": result, "verdicts": verdicts,
         "missing": missing, "invalid": invalid,
         "rounds_left": max(0, cfg["max_review_rounds"] + 2 * j.get("rework_count", 0) - j["round"])})


def cmd_decision(a):
    b = board()
    j = job(b, a.job)
    p = JOBS / j["id"] / "decision.md"
    if not p.exists():
        out({"decision": "MISSING"})
        return
    first = next((l for l in p.read_text().splitlines() if l.strip()), "")
    m = DECISION_RE.match(first)
    d = m.group(1).upper() if m else "INVALID"
    j["decision"] = d
    save(b)
    log(j["id"], "approve", d)
    out({"decision": d})


def worktree_for_branch(rp, branch):
    cur = None
    for line in git(rp, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            cur = line[9:]
        elif line == f"branch refs/heads/{branch}":
            return Path(cur)
    return None


def cmd_merge(a):
    """Merge every changed repo's job branch into its base, locally. Never pushes.

    Exit codes: 0 merged · 2 base moved (builder must merge base in, then
    re-verify) · 5 conflict · 6 head moved since verify · 8 needs a human
    (the base checkout has uncommitted changes) · 1 other."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    plan = []
    for name, r in j["repos"].items():
        rp = repo_path(repo_by_name(cfg, name))
        wt = Path(r["worktree"])
        if not changed_files(wt, r["base"]):
            continue
        head = git(wt, "rev-parse", "HEAD")
        if head != r.get("verified_sha"):
            out({"merged": False, "repo": name, "reason": "head moved since the last PASSing verify; re-verify"})
            sys.exit(6)
        if git(rp, "merge-base", "--is-ancestor", r["base"], head, check=False).returncode != 0:
            out({"merged": False, "repo": name,
                 "reason": f"{r['base']} moved; the builder must merge {r['base']} into {j['branch']}, then re-verify"})
            sys.exit(2)
        base_wt = worktree_for_branch(rp, r["base"])
        if base_wt and git(base_wt, "status", "--porcelain", "--untracked-files=no"):
            out({"merged": False, "repo": name,
                 "reason": f"{base_wt} has {r['base']} checked out with uncommitted changes; merge by hand"})
            sys.exit(8)
        plan.append((name, rp, r, head, base_wt))
    if not plan:
        die("nothing to merge: no repo has changes")
    msg = f"factory: {j['id']} {j['title']}\n\nMerged by the software factory. Records: factory/jobs/{j['id']}/"
    done = []
    for name, rp, r, head, base_wt in plan:
        if base_wt:
            p = subprocess.run(["git", "-C", str(base_wt), "merge", "--no-ff", "-m", msg, j["branch"]],
                               capture_output=True, text=True)
            if p.returncode != 0:
                subprocess.run(["git", "-C", str(base_wt), "merge", "--abort"], capture_output=True)
                out({"merged": False, "repo": name, "already_merged": done, "reason": p.stderr.strip() or p.stdout.strip()})
                sys.exit(5)
        else:
            scratch = worktree_root(cfg) / "_merge" / f"{name}-{j['id']}"
            old = git(rp, "rev-parse", r["base"])
            git(rp, "worktree", "add", "--detach", str(scratch), r["base"])
            p = subprocess.run(["git", "-C", str(scratch), "merge", "--no-ff", "-m", msg, j["branch"]],
                               capture_output=True, text=True)
            if p.returncode == 0:
                new = git(scratch, "rev-parse", "HEAD")
                git(rp, "update-ref", f"refs/heads/{r['base']}", new, old)
            git(rp, "worktree", "remove", "--force", str(scratch), check=False)
            if p.returncode != 0:
                out({"merged": False, "repo": name, "already_merged": done, "reason": p.stderr.strip()})
                sys.exit(5)
        r["merged_sha"] = git(rp, "rev-parse", r["base"])
        done.append(name)
    if not a.keep_worktrees:
        for name, rp, r, head, base_wt in plan:
            git(rp, "worktree", "remove", "--force", r["worktree"], check=False)
    j["stage"] = "merged"
    j["updated"] = now()
    save(b)
    log(j["id"], "merge", "merged", ",".join(done))
    backlog_mark(j["id"], "x")
    out({"merged": True, "repos": done, "pushed": False})


def cmd_cleanup(a):
    cfg = config()
    b = board()
    j = job(b, a.job)
    for name, r in j["repos"].items():
        rp = repo_path(repo_by_name(cfg, name))
        git(rp, "worktree", "remove", "--force", r["worktree"], check=False)
        if a.delete_branch:
            git(rp, "branch", "-D", j["branch"], check=False)
    out("cleaned")


def cmd_log(a):
    j = job(board(), a.job)
    log(j["id"], a.phase, a.decision, a.why)
    save(board())
    out("logged")


def cmd_status(a):
    b = board()
    if not b["jobs"]:
        out("No jobs yet.")
        return
    for j in b["jobs"]:
        rv = " ".join(f"{k}:{v}" for k, v in j.get("reviews", {}).items())
        print(f"{j['id']:<40} {j['stage']:<15} round {j['round']}  {rv}  {j.get('note', '')}")


# ---------------------------------------------------------------- backlog + intake

def backlog_lines():
    return BACKLOG.read_text().splitlines() if BACKLOG.exists() else []


def backlog_mark(jid, mark):
    lines = backlog_lines()
    for i, l in enumerate(lines):
        if f"(job {jid})" in l:
            lines[i] = re.sub(r"^- \[.\]", f"- [{mark}]", l)
    if lines:
        write_atomic(BACKLOG, "\n".join(lines) + "\n")


def cmd_next(a):
    """Print the first unchecked backlog item and mark it taken (`[~]`)."""
    lines = backlog_lines()
    for i, l in enumerate(lines):
        m = re.match(r"^- \[ \] (.+)$", l)
        if m:
            if a.take:
                lines[i] = f"- [~] {m.group(1)} (job {a.take})"
                write_atomic(BACKLOG, "\n".join(lines) + "\n")
            out({"item": m.group(1), "line": i + 1})
            return
    out({"item": None})


def cmd_intake_record(a):
    """Dedupe a triaged candidate by fingerprint, then file it in the backlog.

    new: appended · seen-again: count bumped, nothing filed ·
    recurrence: the earlier item was done, so it is filed again naming it."""
    ledger = load_json(LEDGER, {})
    lines = backlog_lines()
    e = ledger.get(a.fingerprint)
    if e:
        e["count"] += 1
        e["last_seen"] = now()
        still_open = any(a.fingerprint in l and re.match(r"^- \[[ ~]\]", l) for l in lines)
        if still_open:
            write_atomic(LEDGER, json.dumps(ledger, indent=2))
            out({"result": "seen-again", "count": e["count"]})
            return
        result = "recurrence"
    else:
        e = ledger[a.fingerprint] = {"count": 1, "first_seen": now(), "last_seen": now(), "source": a.source}
        result = "new"
    e["title"] = a.title
    tag = f"[{a.type}]"
    extra = " recurrence" if result == "recurrence" else ""
    item = f"- [ ] {tag} {a.title} (src: {a.source}; fp: {a.fingerprint}{extra}; triage: {a.triage})"
    if "## Inbox" not in "\n".join(lines):
        lines += ["", "## Inbox", "", "Filed by /factory intake. Move an item up to prioritise it; delete it to drop it.", ""]
    lines.append(item)
    write_atomic(BACKLOG, "\n".join(lines) + "\n")
    write_atomic(LEDGER, json.dumps(ledger, indent=2))
    out({"result": result, "item": item})


# ---------------------------------------------------------------- doctor

def cmd_stack(a):
    """Bring the project's verification stack up (or down) once per review round.

    Reviewers that drive the real app share ONE running stack started here, by the
    orchestrator, so parallel reviewers never race to start their own. Configured as
    `verify_stack: {up, down, when?, timeout_s?}`; placeholders: {worktree:<repo>} (refused if the job lacks it),
    {worktree:<repo>?} (falls back to the repo's main checkout),
    {evidence} (round-N/evidence), {job}, {round}. Writes round-N/stack.md, whose first
    line is STACK: UP | FAILED | SKIPPED | NONE | DOWN."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    if not j["round"]:
        die("no round open; run plan-round first")
    st = cfg.get("verify_stack")
    rd = round_dir(j)
    rd.mkdir(parents=True, exist_ok=True)
    evidence = rd / "evidence"

    def render(cmd):
        cmd = cmd.replace("{evidence}", str(evidence)).replace("{job}", j["id"]).replace("{round}", str(j["round"]))
        for name, r in j["repos"].items():
            cmd = cmd.replace("{worktree:" + name + "}", r["worktree"]).replace("{worktree:" + name + "?}", r["worktree"])
        # {worktree:<repo>?} falls back to the repo's main checkout when this job did not touch it.
        for name in re.findall(r"\{worktree:([\w-]+)\?\}", cmd):
            cmd = cmd.replace("{worktree:" + name + "?}", str(repo_path(repo_by_name(cfg, name))))
        missing = re.findall(r"\{worktree:([\w-]+)\}", cmd)
        if missing:
            die(f"verify_stack names worktree(s) {missing} that this job does not have")
        return cmd

    def record(status, detail=""):
        write_atomic(rd / "stack.md", f"STACK: {status}\n\n{detail}\n")
        j["rounds"][-1]["stack"] = status
        j["updated"] = now()
        save(b)
        log(j["id"], f"stack {a.action}", status)
        out({"stack": status, "file": str(rd / "stack.md"), "evidence": str(evidence)})

    if not st:
        return record("NONE", "No verify_stack configured: reviewers review from the code.")
    if a.action == "down":
        if j["rounds"][-1].get("stack") != "UP":
            return out({"stack": j["rounds"][-1].get("stack", "NONE"), "note": "not up; nothing to stop"})
        code, text = run_shell(render(st["down"]), PROJECT, 300)
        return record("DOWN" if code == 0 else "FAILED", f"$ {st['down']}\nexit {code}\n```\n" + "\n".join(text.splitlines()[-20:]) + "\n```")
    if st.get("when"):
        files = [f for r in j["repos"].values() for f in changed_files(Path(r["worktree"]), r["base"])]
        if not any(matches(f, st["when"]) for f in files):
            return record("SKIPPED", "No changed file matches verify_stack.when: nothing user-facing to drive.")
    evidence.mkdir(parents=True, exist_ok=True)
    cmd = render(st["up"])
    code, text = run_shell(cmd, PROJECT, int(st.get("timeout_s", 600)))
    tail = "\n".join(text.splitlines()[-30:])
    if code != 0:
        # A half-started stack is still ours to stop.
        if st.get("down"):
            run_shell(render(st["down"]), PROJECT, 300)
        return record("FAILED", f"$ {st['up']}\nexit {code}\n```\n{tail}\n```\nReviewers must say the stack failed, not that the app works.")
    record("UP", f"$ {st['up']}\nevidence: {evidence}\n```\n{tail}\n```")


def cmd_doctor(a):
    ok = True

    def say(level, msg):
        nonlocal ok
        ok = ok and level != "FAIL"
        print(f"{level:<5} {msg}")

    if sys.version_info < (3, 9):
        say("FAIL", "python 3.9+ required")
    try:
        cfg = config()
        say("OK", f"config: {CONFIG}")
    except SystemExit:
        return
    agents = PROJECT / ".claude" / "agents"
    for name in ["factory-spec-writer", "factory-builder", "factory-approver", "factory-triager"] + \
            [r["agent"] for r in cfg["reviewers"]]:
        say("OK" if (agents / f"{name}.md").exists() else "FAIL", f"agent {name}")
    if not cfg["reviewers"]:
        say("FAIL", "no reviewers configured")
    for r in cfg["repos"]:
        rp = repo_path(r)
        if not (rp / ".git").exists() and git(rp, "rev-parse", "--git-dir", check=False).returncode != 0:
            say("FAIL", f"repo {r['name']}: {rp} is not a git repo")
            continue
        base = r.get("base", "main")
        has = git(rp, "rev-parse", "--verify", "--quiet", base, check=False).returncode == 0
        say("OK" if has else "FAIL", f"repo {r['name']}: {rp} base={base}")
        if not r.get("checks"):
            say("WARN", f"repo {r['name']}: no checks; verify will prove nothing")
        cur = git(rp, "branch", "--show-current", check=False)
        if cur.returncode == 0 and cur.stdout.strip() != base:
            say("INFO", f"repo {r['name']}: checked out on '{cur.stdout.strip()}', not {base}; merges go through a scratch worktree")
    root = worktree_root(cfg)
    try:
        root.mkdir(parents=True, exist_ok=True)
        say("OK", f"worktree root {root}")
    except OSError as e:
        say("FAIL", f"worktree root {root}: {e}")
    vs = cfg.get("verify_stack")
    if vs:
        say("OK" if vs.get("up") and vs.get("down") else "FAIL", "verify_stack has up and down" if vs.get("up") and vs.get("down") else "verify_stack needs both up and down")
    else:
        say("INFO", "no verify_stack: reviewers review from the code, never the running app")
    sec = cfg.get("security")
    if sec:
        import shutil
        tools = {"secrets": "gitleaks", "deps": "osv-scanner", "code": "semgrep"}
        level = "WARN" if sec.get("missing") == "warn" else "FAIL"
        for s in sec.get("scanners", list(tools)):
            t = tools.get(s)
            say("OK" if t and shutil.which(t) else level, f"security scanner {s}: {t or 'unknown scanner'}"
                + ("" if t and shutil.which(t) else " (not installed; verify will fail)"))
    else:
        say("INFO", "no security block: verify runs no secret, dependency or code scans")
    for f in ["context.md", "policy.md", "learnings.md", "backlog.md"]:
        say("OK" if (FACTORY / f).exists() else "WARN", f"factory/{f}")
    print("\nhealthy" if ok else "\nNOT healthy")
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------- cli

def main():
    p = argparse.ArgumentParser(prog="factory.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)

    c = s.add_parser("init-job", help="create a job folder and board entry; prints the id")
    c.add_argument("title")
    c.add_argument("--type", default="feature", choices=["feature", "bug", "chore"])
    c.add_argument("--source", default="human")
    c.add_argument("--request", help="full request text (defaults to the title)")
    c.set_defaults(fn=cmd_init_job)

    c = s.add_parser("set", help="set fields: stage=build note=... agent.builder=<id>")
    c.add_argument("job")
    c.add_argument("pairs", nargs="+")
    c.set_defaults(fn=cmd_set)

    for name, fn, h in [("spec-status", cmd_spec_status, "READY | QUESTIONS from spec.md"),
                        ("changes", cmd_changes, "changed files per repo"),
                        ("plan-round", cmd_plan_round, "open the next review round"),
                        ("verify", cmd_verify, "run configured checks; writes round-N/verify.md"),
                        ("reviewers", cmd_reviewers, "which reviewers run this round (writes skip files)"),
                        ("round-status", cmd_round_status, "WAIT FOR ALL: verdicts of the current round"),
                        ("decision", cmd_decision, "APPROVE | ESCALATE from decision.md")]:
        c = s.add_parser(name, help=h)
        c.add_argument("job")
        c.set_defaults(fn=fn)

    c = s.add_parser("worktrees", help="create worktree + branch per repo")
    c.add_argument("job")
    c.add_argument("--repos", help="comma-separated repo names (default: first repo)")
    c.set_defaults(fn=cmd_worktrees)

    c = s.add_parser("stack", help="bring the verify stack up/down for the current round (writes round-N/stack.md)")
    c.add_argument("job")
    c.add_argument("action", choices=["up", "down"])
    c.set_defaults(fn=cmd_stack)

    c = s.add_parser("merge", help="merge job branches into base, locally; never pushes")
    c.add_argument("job")
    c.add_argument("--keep-worktrees", action="store_true")
    c.set_defaults(fn=cmd_merge)

    c = s.add_parser("cleanup", help="remove a job's worktrees")
    c.add_argument("job")
    c.add_argument("--delete-branch", action="store_true")
    c.set_defaults(fn=cmd_cleanup)

    c = s.add_parser("log", help="append a decision row to jobs/<id>/log.tsv")
    c.add_argument("job")
    c.add_argument("phase")
    c.add_argument("decision")
    c.add_argument("why", nargs="?", default="")
    c.set_defaults(fn=cmd_log)

    c = s.add_parser("next", help="first unchecked backlog item")
    c.add_argument("--take", metavar="JOB_ID", help="mark it taken by this job")
    c.set_defaults(fn=cmd_next)

    c = s.add_parser("intake-record", help="dedupe + file a triaged candidate")
    c.add_argument("--fingerprint", required=True)
    c.add_argument("--title", required=True)
    c.add_argument("--source", required=True)
    c.add_argument("--type", default="bug")
    c.add_argument("--triage", default="", help="path to the triage file")
    c.set_defaults(fn=cmd_intake_record)

    s.add_parser("status", help="one line per job").set_defaults(fn=cmd_status)
    s.add_parser("doctor", help="check the install").set_defaults(fn=cmd_doctor)
    s.add_parser("sync", help="refresh board.json file lists").set_defaults(fn=lambda a: (save(board()), out("synced")))

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
