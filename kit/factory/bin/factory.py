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

STAGES = ["architect", "plan-questions", "slice", "spec", "spec-questions", "build", "verify",
          "review", "approve", "needs-human", "planned", "merged", "dropped"]
# A plan's architecture.md must carry every one of these sections, each non-empty. The
# reliability ones are the point: a design that never says how it fails is not a design.
ARCH_SECTIONS = ["Summary", "Starting point", "Requirements and constraints", "Options considered",
                 "Components and boundaries", "Data model and ownership", "Key flows", "Failure modes",
                 "Capacity and scale", "Consistency and idempotency", "Security and trust boundaries",
                 "Operations", "Decisions", "Questions for the human", "Out of scope"]
SLICE_RE = re.compile(r"^##\s+(\d{2})\s*[:.-]\s*(.+?)\s*$")
PLAN_REF_RE = re.compile(r"\(plan (\S+) slice (\d{2})(?:, after ([\d, ]+))?\)")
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
    extra, request = {}, a.request or a.title
    if a.request_file:
        request = Path(a.request_file).expanduser().read_text()
    if a.plan_slice:
        pid, _, num = a.plan_slice.partition(":")
        pj = job(b, pid)
        sl = next((x for x in parse_slices(JOBS / pj["id"] / "slices.md")[0] if x["num"] == num.zfill(2)), None)
        if not sl:
            die(f"plan {pj['id']} has no slice {num}")
        request = (f"{sl['body']}\n\nPart of plan {pj['id']} (slice {sl['num']} of its slices.md). Before writing the "
                   f"spec, read factory/jobs/{pj['id']}/architecture.md; the spec must not contradict it, and "
                   f"anything it would change is a QUESTION, not an assumption.\n")
        extra = {"plan": pj["id"], "slice": sl["num"]}
    nums = [int(j["id"].split("-")[0]) for j in b["jobs"] if j["id"].split("-")[0].isdigit()]
    jid = f"{(max(nums) + 1) if nums else 1:03d}-{slug(a.title)}"
    d = JOBS / jid
    d.mkdir(parents=True, exist_ok=True)
    kind = "plan" if a.type == "plan" else a.type
    head = f"# {a.title}\n\nType: {kind}{' (new project)' if a.greenfield else ''}\nSource: {a.source}\n\n"
    write_atomic(d / "request.md", head + request.rstrip() + "\n")
    b["jobs"].append({
        "id": jid, "title": a.title, "type": a.type, "source": a.source,
        "stage": "architect" if a.type == "plan" else "spec", "round": 0, "branch": f"factory/{jid}", "repos": {},
        "rounds": [], "reviews": {}, "agents": {}, "note": "",
        "verify_attempts": 0, "rework_count": 0, "greenfield": bool(a.greenfield), **extra,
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


def sections(text):
    """'## Heading' -> body text, for every second-level heading."""
    out_, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m and not line.startswith("###"):
            cur = m.group(1).strip()
            out_[cur] = []
        elif cur:
            out_[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in out_.items()}


def check_architecture(path):
    if not path.exists():
        return {"status": "MISSING"}
    text = path.read_text()
    first = next((l for l in text.splitlines() if l.strip()), "")
    m = SPEC_RE.match(first)
    sec = {k.lower(): v for k, v in sections(text).items()}
    find = lambda name: next((v for k, v in sec.items() if k.startswith(name.lower())), None)
    missing = [s for s in ARCH_SECTIONS if find(s) is None]
    empty = [s for s in ARCH_SECTIONS if find(s) is not None and not find(s)]
    problems = []
    fm = find("Failure modes") or ""
    if fm and len([l for l in fm.splitlines() if l.strip().startswith("|") and not re.match(r"^\|[\s:|-]+\|$", l.strip())]) < 2:
        problems.append("Failure modes needs a table: a header row and at least one failure")
    status = m.group(1).upper() if m else "INVALID"
    if status == "QUESTIONS" and not re.search(r"^\s*(\d+\.|[-*])\s+\S", find("Questions for the human") or "", re.M):
        problems.append("STATUS: QUESTIONS but 'Questions for the human' lists none")
    if missing or empty or problems:
        status = "INVALID"
    return {"status": status, "first_line": first, "missing": missing, "empty": empty, "problems": problems}


def parse_slices(path, greenfield=False):
    """slices.md -> (slices, problems). A slice: '## NN: title', then Type:, Blocked by:,
    optional Repos: and Check:, a body, and '- [ ]' acceptance criteria."""
    if not path.exists():
        return [], ["slices.md is missing"]
    lines = path.read_text().splitlines()
    first = next((l for l in lines if l.strip()), "")
    problems = [] if re.match(r"^\s*STATUS:\s*READY\b", first, re.I) else ["first line must be STATUS: READY"]
    slices, cur = [], None
    for line in lines:
        m = SLICE_RE.match(line)
        if m:
            cur = {"num": m.group(1), "title": m.group(2), "type": None, "after": None, "check": None,
                   "criteria": 0, "lines": [line]}
            slices.append(cur)
            continue
        if line.startswith("## "):
            cur = None
        if cur is None:
            continue
        cur["lines"].append(line)
        f = re.match(r"^\s*(Type|Blocked by|Check)\s*:\s*(.*?)\s*$", line, re.I)
        if f:
            k, v = f.group(1).lower(), f.group(2)
            if k == "type":
                cur["type"] = v.lower()
            elif k == "check":
                cur["check"] = v.strip("` ") or None
            else:
                cur["after"] = [] if re.match(r"^(none|-|—)", v, re.I) else re.findall(r"\d{2}", v)
        if re.match(r"^\s*- \[ \]\s+\S", line):
            cur["criteria"] += 1
    if not slices:
        problems.append("no slices: each starts with '## NN: title'")
    for i, s in enumerate(slices, 1):
        n = f"slice {s['num']}"
        if int(s["num"]) != i:
            problems.append(f"{n}: slices are numbered 01, 02, ... in order; expected {i:02d}")
        if s["type"] not in ("feature", "chore", "bug"):
            problems.append(f"{n}: Type must be feature, chore or bug")
        if s["after"] is None:
            problems.append(f"{n}: needs a 'Blocked by:' line (none, or earlier slice numbers)")
        elif any(int(x) >= int(s["num"]) for x in s["after"]):
            problems.append(f"{n}: may only be blocked by earlier slices")
        if not s["criteria"]:
            problems.append(f"{n}: needs at least one '- [ ]' acceptance criterion")
        s["body"] = "\n".join(s.pop("lines")).strip()
    if greenfield and slices and not slices[0]["check"]:
        problems.append("slice 01 of a new project is the walking skeleton and must name its 'Check:' command")
    return slices, problems


def cmd_arch_status(a):
    j = job(board(), a.job)
    out(check_architecture(JOBS / j["id"] / "architecture.md"))


def cmd_slices_status(a):
    j = job(board(), a.job)
    slices, problems = parse_slices(JOBS / j["id"] / "slices.md", j.get("greenfield"))
    out({"status": "INVALID" if problems else "READY", "problems": problems,
         "slices": [{k: s[k] for k in ("num", "title", "type", "after", "check")} for s in slices]})


def cmd_publish(a):
    """Approve a plan: append its slices to the backlog with their blocking edges.
    For a new project with no checks yet, slice 01's Check becomes the repo's check."""
    cfg = config()
    b = board()
    j = job(b, a.job)
    if j.get("type") != "plan":
        die(f"{j['id']} is not a plan")
    if j["stage"] == "planned":
        die(f"{j['id']} is already published")
    arch = check_architecture(JOBS / j["id"] / "architecture.md")
    if arch["status"] != "READY":
        die(f"architecture.md is {arch['status']}: {arch.get('missing') or arch.get('problems') or arch.get('first_line')}")
    slices, problems = parse_slices(JOBS / j["id"] / "slices.md", j.get("greenfield"))
    if problems:
        die("slices.md: " + "; ".join(problems))
    rows = [f"\n## Plan {j['id']}: {j['title']}\n", f"Architecture: factory/jobs/{j['id']}/architecture.md\n"]
    for s in slices:
        after = f", after {', '.join(s['after'])}" if s["after"] else ""
        rows.append(f"- [ ] [{s['type']}] {s['num']} {s['title']} (plan {j['id']} slice {s['num']}{after})")
    text = BACKLOG.read_text() if BACKLOG.exists() else "# Backlog\n"
    write_atomic(BACKLOG, text.rstrip() + "\n" + "\n".join(rows) + "\n")
    added = None
    if j.get("greenfield") and slices[0]["check"] and not cfg["repos"][0].get("checks"):
        raw = load_json(CONFIG, {})
        raw["repos"][0]["checks"] = [{"name": "check", "run": slices[0]["check"]}]
        write_atomic(CONFIG, json.dumps(raw, indent=2) + "\n")
        added = slices[0]["check"]
    j["stage"] = "planned"
    j["note"] = f"{len(slices)} slices in the backlog"
    j["updated"] = now()
    save(b)
    log(j["id"], "publish", "planned", f"{len(slices)} slices")
    out({"published": len(slices), "backlog": str(BACKLOG), "check_added": added})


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


def dirty_paths(wt):
    """Paths with uncommitted changes, tracked or untracked (both sides of a rename)."""
    out_ = []
    for line in git(wt, "status", "--porcelain", "--untracked-files=all").splitlines():
        out_ += [p.strip().strip('"') for p in line[3:].split(" -> ")]
    return out_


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
    (the base checkout has uncommitted changes to files this job changes) · 9 held: every
    check passed, but FACTORY_HOLD_MERGES=1 (autopilot) leaves the merge to a human · 1 other."""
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
        # Only local edits the merge would touch block it. Unrelated ones (the factory's own
        # backlog.md and learnings.md, a human's work in progress) survive a merge untouched,
        # and git refuses to overwrite the rest; this turns that refusal into a clear exit 8.
        clash = sorted(set(dirty_paths(base_wt)) & set(changed_files(wt, r["base"]))) if base_wt else []
        if clash:
            out({"merged": False, "repo": name,
                 "reason": f"{base_wt} has uncommitted changes to files this job changes: {', '.join(clash[:5])}; merge by hand"})
            sys.exit(8)
        plan.append((name, rp, r, head, base_wt))
    if not plan:
        die("nothing to merge: no repo has changes")
    if os.environ.get("FACTORY_HOLD_MERGES") == "1":
        # Autopilot: every check above passed, so this would merge now. A person merges it instead,
        # with `/factory approve <job>` in the morning; nothing lands on a base branch unwatched.
        j["stage"] = "needs-human"
        j["held"] = True
        j["note"] = "approved; held for a human merge (autopilot): /factory approve " + j["id"]
        j["updated"] = now()
        save(b)
        log(j["id"], "merge", "held", "FACTORY_HOLD_MERGES=1")
        out({"merged": False, "held": True, "repos": [n for n, *_ in plan],
             "reason": "autopilot holds merges; the human merges with /factory approve"})
        sys.exit(9)
    j.pop("held", None)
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
    """Print the first unchecked backlog item whose blockers are merged, and mark it
    taken (`[~]`). A plan slice names its blockers as `(plan <id> slice NN, after A, B)`."""
    lines = backlog_lines()
    done = set()
    for l in lines:
        m = PLAN_REF_RE.search(l)
        if m and l.startswith("- [x]"):
            done.add((m.group(1), m.group(2)))
    blocked = []
    for i, l in enumerate(lines):
        m = re.match(r"^- \[ \] (.+)$", l)
        if not m:
            continue
        ref = PLAN_REF_RE.search(l)
        waiting = [x for x in re.findall(r"\d{2}", ref.group(3) or "") if (ref.group(1), x) not in done] if ref else []
        if waiting:
            blocked.append({"item": m.group(1), "waiting_on": waiting})
            continue
        if a.take:
            lines[i] = f"- [~] {m.group(1)} (job {a.take})"
            write_atomic(BACKLOG, "\n".join(lines) + "\n")
        res = {"item": m.group(1), "line": i + 1}
        if ref:
            res.update({"plan": ref.group(1), "slice": ref.group(2),
                        "type": (re.search(r"\[(feature|bug|chore)\]", l) or [None, "feature"])[1]})
        out(res)
        return
    out({"item": None, "blocked": blocked})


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
    c.add_argument("--type", default="feature", choices=["feature", "bug", "chore", "plan"])
    c.add_argument("--source", default="human")
    c.add_argument("--request", help="full request text (defaults to the title)")
    c.add_argument("--request-file", help="read the request from this file (a requirements doc)")
    c.add_argument("--greenfield", action="store_true", help="a plan for a new project")
    c.add_argument("--plan-slice", metavar="PLAN:NN", help="build the request from a published plan's slice")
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
                        ("decision", cmd_decision, "APPROVE | ESCALATE from decision.md"),
                        ("arch-status", cmd_arch_status, "READY | QUESTIONS | INVALID from a plan's architecture.md"),
                        ("slices-status", cmd_slices_status, "READY | INVALID from a plan's slices.md"),
                        ("publish", cmd_publish, "append an approved plan's slices to the backlog")]:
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
