#!/usr/bin/env python3
"""autopilot.py: run the factory unattended, one backlog item at a time, on this machine.

    autopilot.py check                          preflight only; changes nothing
    autopilot.py run [--jobs N] [--budget USD] [--job-budget USD] [--hours H | --until HH:MM]
                     [--merge] [--background]
    autopilot.py stop [--now]                   finish the current job and stop (--now: stop it too)
    autopilot.py status                         is a run alive, and the latest report

Each job is a fresh headless session, `claude -p "/factory next"`, so the pipeline is exactly
the one a person runs: nothing here builds, reviews or merges. This file only decides whether
to start the next job, and writes down what happened.

The brakes (modelled on super-board's `run` and Matt Pocock's "start slow"):
- preflight refuses to start: a run already alive, a worker left from a crashed run, a STOP
  file, no `claude`, an unhealthy `factory.py doctor`, an empty backlog, or a failing project
  preflight command (`autopilot.preflight` in config.json: the dev stack is up, and so on);
- one job at a time; caps on jobs, on dollars per job and in total, on minutes per job, and a
  stop time. A job only starts if the whole per-job cap still fits in the total;
- merges are HELD by default: factory.py merge sees FACTORY_HOLD_MERGES=1, runs every check,
  and leaves the job at needs-human for `/factory approve` in the morning;
- halts when the backlog is empty or only blocked items remain, after `max_consecutive_stops`
  jobs in a row that stop for a human or stall, and at once if a session creates no job;
- the session runs under its own settings: permission mode dontAsk with an allowlist (nothing
  outside it can run, since nobody is there to say yes), web tools denied (backlog items can
  carry text from logs and issues, so an unattended session gets no network tools to leak
  with), and guard.py's `autopilot` role as an outer hook;
- a morning report, rewritten after every job: factory/autopilot/latest.md.

Standard library only, Python 3.9+.
"""
import argparse
import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

FACTORY = Path(os.environ.get("FACTORY_DIR") or Path(__file__).resolve().parent.parent)
PROJECT = FACTORY.parent
STATE = FACTORY / "autopilot"
LOCK = STATE / "lock.json"
STOP = STATE / "STOP"
LATEST = STATE / "latest.md"
F = [sys.executable, str(FACTORY / "bin" / "factory.py")]

DEFAULTS = {
    "enabled": True,
    "max_jobs": 5,
    "budget_usd": 40.0,
    "job_budget_usd": 12.0,
    "job_timeout_min": 120,
    "hours": 8,
    "hold_merges": True,
    "max_consecutive_stops": 2,
    "claude": "claude",
    "model": None,
    "preflight": [],
    "allow": [],
    "deny": [],
}
# What the factory itself needs. A project adds its own toolchain in autopilot.allow
# (npm, node, docker ps, ...). Anything else is refused and listed in the morning report.
ALLOW = ["Read", "Glob", "Grep", "Write", "Edit", "MultiEdit", "Agent", "Task", "SendMessage",
         "TodoWrite", "Skill",
         "Bash(python3 factory/bin/factory.py:*)", "Bash(python3 factory/bin/secscan.py:*)",
         "Bash(git:*)", "Bash(ls:*)", "Bash(cat:*)", "Bash(head:*)", "Bash(tail:*)", "Bash(wc:*)",
         "Bash(grep:*)", "Bash(rg:*)", "Bash(find:*)", "Bash(sed:*)", "Bash(awk:*)", "Bash(sort:*)",
         "Bash(uniq:*)", "Bash(diff:*)", "Bash(mkdir:*)", "Bash(pwd)", "Bash(echo:*)", "Bash(test:*)",
         "Bash(jq:*)", "Bash(python3 -m unittest:*)", "Bash(cd:*)", "Bash(xxd:*)", "Bash(od:*)",
         "Bash(printf:*)", "Bash(stat:*)", "Bash(file:*)", "Bash(tr:*)", "Bash(cut:*)", "Bash(du:*)",
         "Bash(basename:*)", "Bash(dirname:*)", "Bash(realpath:*)", "Bash(true)"]
DENY = ["WebFetch", "WebSearch", "Bash(git push:*)", "Bash(curl:*)", "Bash(wget:*)",
        "Bash(ssh:*)", "Bash(scp:*)", "Bash(gh:*)"]
HOOK_MATCHER = "Bash|Read|Grep|Write|Edit|MultiEdit|NotebookEdit"


def now():
    return datetime.datetime.now().astimezone()


def stamp(t=None):
    return (t or now()).isoformat(timespec="seconds")


def die(msg, code=1):
    print(f"autopilot: {msg}", file=sys.stderr)
    sys.exit(code)


def config():
    try:
        cfg = json.loads((FACTORY / "config.json").read_text())
    except (OSError, ValueError) as e:
        die(f"cannot read factory/config.json: {e}")
    ap = {**DEFAULTS, **(cfg.get("autopilot") or {})}
    return cfg, ap


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def group_alive(pgid):
    if not pgid:
        return False
    try:
        os.killpg(int(pgid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_lock():
    try:
        return json.loads(LOCK.read_text())
    except (OSError, ValueError):
        return None


def write_lock(d):
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = LOCK.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    os.replace(tmp, LOCK)


def board():
    try:
        return json.loads((FACTORY / "board.json").read_text()).get("jobs", [])
    except (OSError, ValueError):
        return []


def factory(*args, timeout=600):
    return subprocess.run(F + list(args), cwd=str(PROJECT), capture_output=True, text=True, timeout=timeout)


def peek_next():
    p = factory("next")
    if p.returncode != 0:
        return None, f"factory.py next failed: {p.stderr.strip()[-300:]}"
    return json.loads(p.stdout), None


# ---------------------------------------------------------------- preflight

def preflight(cfg, ap):
    """Return [(level, message)]. Any FAIL refuses the run."""
    res = []
    add = lambda lvl, msg: res.append((lvl, msg))
    if not ap["enabled"]:
        add("FAIL", "autopilot is turned off for this project (autopilot.enabled is false in factory/config.json)")
    if os.environ.get("FACTORY_AUTOPILOT") == "1":
        add("FAIL", "already inside an autopilot session; an autopilot never starts another")
    lk = read_lock()
    if lk and alive(lk.get("pid")):
        add("FAIL", f"a run is alive: pid {lk['pid']}, started {lk.get('started')} (autopilot.py stop)")
    elif lk and group_alive(lk.get("child_pgid")):
        add("FAIL", f"a worker from a crashed run is still alive: process group {lk['child_pgid']}. "
                    f"Look at it, then stop it with: kill -TERM -{lk['child_pgid']}")
    elif lk:
        add("INFO", f"stale lock from pid {lk.get('pid')} (not running); it will be replaced")
    if STOP.exists():
        add("FAIL", f"{STOP.relative_to(PROJECT)} exists (left by `autopilot.py stop`); delete it to run")
    claude = shutil.which(ap["claude"])
    add("OK" if claude else "FAIL", f"claude: {claude or ap['claude'] + ' not found on PATH'}")
    p = factory("doctor")
    bad = [l for l in p.stdout.splitlines() if l.startswith("FAIL")]
    add("OK" if p.returncode == 0 else "FAIL",
        "factory.py doctor: healthy" if p.returncode == 0 else "factory.py doctor: " + "; ".join(bad or [p.stderr.strip()[-200:]]))
    nxt, err = peek_next()
    if err:
        add("FAIL", err)
    elif not nxt.get("item"):
        blocked = nxt.get("blocked", [])
        add("FAIL", "nothing to do: the backlog has no open item" +
            (f" ({len(blocked)} blocked, waiting on unmerged slices)" if blocked else ""))
    else:
        add("OK", f"next item: {nxt['item']}")
    for c in ap["preflight"]:
        c = c if isinstance(c, dict) else {"name": c, "run": c}
        try:
            q = subprocess.run(c["run"], shell=True, cwd=str(PROJECT), capture_output=True, text=True,
                               timeout=int(c.get("timeout_s", 120)))
            ok, tail = q.returncode == 0, (q.stdout + q.stderr).strip().splitlines()[-1:] or [""]
        except subprocess.TimeoutExpired:
            ok, tail = False, ["timed out"]
        add("OK" if ok else "FAIL", f"preflight {c.get('name', c['run'])}" + ("" if ok else f": {tail[0][:200]}"))
    if not ap["hold_merges"]:
        add("WARN", "merges are NOT held: an approved job merges into its base branch with nobody watching")
    for r in cfg.get("repos", []):
        rp = Path(os.path.expanduser(r.get("path", ".")))
        rp = rp if rp.is_absolute() else (PROJECT / rp).resolve()
        if (rp / ".git" / "MERGE_HEAD").exists():
            add("FAIL", f"repo {r.get('name')}: a merge is in progress in {rp}")
    return res


def show(res):
    for lvl, msg in res:
        print(f"{lvl:<5} {msg}")
    ok = not any(l == "FAIL" for l, _ in res)
    print("\nready" if ok else "\nNOT ready")
    return ok


# ---------------------------------------------------------------- one job

def settings_file(run_dir, ap):
    # Agents also call the factory's scripts by absolute path; allow that spelling too.
    own = [f"Bash(python3 {FACTORY / 'bin' / n}:*)" for n in ("factory.py", "secscan.py")]
    s = {
        "permissions": {"allow": ALLOW + own + list(ap["allow"]), "deny": DENY + list(ap["deny"])},
        "hooks": {"PreToolUse": [{"matcher": HOOK_MATCHER, "hooks": [{
            "type": "command",
            "command": 'python3 "$CLAUDE_PROJECT_DIR/factory/bin/guard.py" autopilot'}]}]},
    }
    path = run_dir / "settings.json"
    path.write_text(json.dumps(s, indent=2))
    return path


def worktree_root(cfg):
    return str(Path(os.path.expanduser(cfg.get("worktree_root", f"~/.factory-worktrees/{PROJECT.name}"))).resolve())


def run_session(run, n, ap, settings, state, wt_root):
    """One `claude -p "/factory next"`. Returns the parsed result (or a synthetic one)."""
    cmd = [shutil.which(ap["claude"]) or ap["claude"], "-p", "/factory next",
           "--permission-mode", "dontAsk", "--settings", str(settings),
           "--max-budget-usd", f"{ap['job_budget_usd']:.2f}", "--output-format", "json",
           # The worktrees live outside the project; without this every command in one is refused.
           "--add-dir", wt_root]
    if ap.get("model"):
        cmd += ["--model", ap["model"]]
    env = {**os.environ, "FACTORY_AUTOPILOT": "1", "FACTORY_AUTOPILOT_RUN": run.name}
    if ap["hold_merges"]:
        env["FACTORY_HOLD_MERGES"] = "1"
    else:
        env.pop("FACTORY_HOLD_MERGES", None)
    out_path, err_path = run / f"job-{n}.json", run / f"job-{n}.stderr"
    started = time.monotonic()
    with open(out_path, "w") as so, open(err_path, "w") as se:
        p = subprocess.Popen(cmd, cwd=str(PROJECT), stdout=so, stderr=se, stdin=subprocess.DEVNULL,
                             env=env, start_new_session=True)
        state["child_pgid"] = p.pid
        write_lock(state)
        timed_out = False
        deadline = started + ap["job_timeout_min"] * 60
        while p.poll() is None:
            if time.monotonic() > deadline:
                timed_out = True
                stop_group(p)
                break
            time.sleep(2)
    state["child_pgid"] = None
    write_lock(state)
    res = {}
    text = out_path.read_text().strip()
    for line in reversed(text.splitlines()):
        try:
            res = json.loads(line)
            break
        except ValueError:
            continue
    if not res and text.startswith("{"):
        try:
            res = json.loads(text)
        except ValueError:
            pass
    res["_exit"] = p.returncode
    res["_minutes"] = round((time.monotonic() - started) / 60, 1)
    res["_timed_out"] = timed_out
    if "total_cost_usd" not in res:
        # No result line (killed, crashed): assume the whole cap was spent, never zero.
        res["total_cost_usd"] = ap["job_budget_usd"]
        res["_cost_unknown"] = True
    return res


def stop_group(p):
    try:
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=30)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def classify(before, after, res):
    """What happened to the job this session created, from the board (never from prose)."""
    new = [j for j in after if j["id"] not in before]
    if not new:
        return None, "no-progress"
    j = new[-1]
    if j["stage"] == "merged":
        return j, "merged"
    if j["stage"] == "needs-human" and j.get("held"):
        return j, "held"
    if j["stage"] in ("needs-human", "dropped"):
        return j, "needs-human"
    return j, "stalled"


# ---------------------------------------------------------------- report

def report(run, meta, rows, denials):
    held = [r for r in rows if r["outcome"] == "held"]
    need = [r for r in rows if r["outcome"] in ("needs-human", "stalled")]
    spent = sum(r["cost"] for r in rows)
    L = [f"# Autopilot run {run.name}", "",
         f"- Started {meta['started']}" + (f", ended {meta['ended']}" if meta.get("ended") else ", still running"),
         f"- Halted: {meta.get('halt', 'not yet')}",
         f"- Jobs: {len(rows)} of at most {meta['max_jobs']} · spent ${spent:.2f} of ${meta['budget']:.2f}"
         f" (cap ${meta['job_budget']:.2f} a job)",
         f"- Merges: {'held for you' if meta['hold'] else 'merged unattended'} · nothing is ever pushed", ""]
    if held:
        L += ["## Ready to merge", "", "Every check and review passed. Read the brief, then merge:", ""]
        L += [f"- `{r['job']}` {r['title']}: `/factory approve {r['job']}` (brief: factory/jobs/{r['job']}/decision.md)" for r in held]
        L += [""]
    if need:
        L += ["## Needs you", ""]
        L += [f"- `{r['job'] or '-'}` {r['title']}: {r['note'] or r['outcome']}" for r in need]
        L += [""]
    L += ["## Jobs", "", "| # | item | job | outcome | cost | min | turns | session |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        cost = f"${r['cost']:.2f}" + ("?" if r.get("cost_unknown") else "")
        L.append(f"| {r['n']} | {r['item'][:60]} | {r['job'] or '-'} | {r['outcome']} | {cost} | {r['minutes']} | "
                 f"{r.get('turns', '')} | {r.get('session') or ''} |")
    L += ["", "A `?` cost means the session ended without a result, so the full per-job cap is counted.",
          "Open a session's transcript with `claude --resume <session>`."]
    if denials:
        L += ["", "## Refused by the allowlist", "",
              "Nobody was there to approve these, so they were refused. If one is safe and the job needed it,",
              "add it to `autopilot.allow` in factory/config.json (as `Bash(<command>:*)`).", ""]
        for k, c in sorted(denials.items(), key=lambda x: -x[1])[:30]:
            L.append(f"- {c}x `{k}`")
    L.append("")
    text = "\n".join(L)
    (run / "report.md").write_text(text)
    tmp = LATEST.with_suffix(".tmp")
    tmp.write_text(text)
    os.replace(tmp, LATEST)


def denial_key(d):
    tool = d.get("tool_name", "?")
    ti = d.get("tool_input") or {}
    if tool == "Bash":
        words = (ti.get("command") or "").split()
        return "Bash: " + " ".join(words[:2])
    return f"{tool}: {ti.get('file_path') or ti.get('url') or ''}".strip()


# ---------------------------------------------------------------- commands

def cmd_check(a):
    cfg, ap = config()
    sys.exit(0 if show(preflight(cfg, ap)) else 1)


def apply_args(ap, a):
    if a.jobs is not None:
        ap["max_jobs"] = a.jobs
    if a.budget is not None:
        ap["budget_usd"] = a.budget
    if a.job_budget is not None:
        ap["job_budget_usd"] = a.job_budget
    if a.hours is not None:
        ap["hours"] = a.hours
    if a.merge:
        ap["hold_merges"] = False
    start = now()
    if a.until:
        hh, mm = (int(x) for x in a.until.split(":"))
        end = start.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if end <= start:
            end += datetime.timedelta(days=1)
    else:
        end = start + datetime.timedelta(hours=float(ap["hours"]))
    if ap["job_budget_usd"] > ap["budget_usd"]:
        die(f"the per-job cap (${ap['job_budget_usd']}) is above the total (${ap['budget_usd']})")
    return start, end


def cmd_run(a):
    cfg, ap = config()
    start, end = apply_args(ap, a)
    res = preflight(cfg, ap)
    if not show(res):
        sys.exit(1)
    if a.background:
        STATE.mkdir(parents=True, exist_ok=True)
        args = [x for x in sys.argv[1:] if x != "--background"]
        log = open(STATE / "background.log", "a")
        p = subprocess.Popen([sys.executable, str(Path(__file__).resolve())] + args, cwd=str(PROJECT),
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        print(f"\nautopilot started in the background: pid {p.pid}, until {stamp(end)}")
        print(f"report: {LATEST.relative_to(PROJECT)} · stop: python3 factory/bin/autopilot.py stop")
        return

    run = STATE / start.strftime("%Y%m%d-%H%M%S")
    run.mkdir(parents=True, exist_ok=True)
    state = {"pid": os.getpid(), "started": stamp(start), "until": stamp(end), "run": run.name, "child_pgid": None}
    write_lock(state)
    caff = None
    if sys.platform == "darwin" and shutil.which("caffeinate"):
        # -i: no idle sleep, -s: no system sleep on AC power. A closed lid on battery still sleeps.
        caff = subprocess.Popen(["caffeinate", "-i", "-s", "-w", str(os.getpid())])
    settings = settings_file(run, ap)
    meta = {"started": stamp(start), "max_jobs": ap["max_jobs"], "budget": float(ap["budget_usd"]),
            "job_budget": float(ap["job_budget_usd"]), "hold": ap["hold_merges"]}
    rows, denials, streak = [], {}, 0

    def halt(why):
        meta["halt"] = why
        meta["ended"] = stamp()
        report(run, meta, rows, denials)
        print(f"autopilot: halted: {why}")

    # `kill <pid>` must still run the cleanup below, which stops the job's own process group.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for n in range(1, int(ap["max_jobs"]) + 2):
            if STOP.exists():
                return halt("stopped by `autopilot.py stop`")
            if n > ap["max_jobs"]:
                return halt(f"job limit reached ({ap['max_jobs']})")
            if now() >= end:
                return halt(f"stop time reached ({stamp(end)})")
            spent = sum(r["cost"] for r in rows)
            if spent + ap["job_budget_usd"] > ap["budget_usd"]:
                return halt(f"budget: ${spent:.2f} spent, another job could cost ${ap['job_budget_usd']:.2f}, "
                            f"and the total is ${ap['budget_usd']:.2f}")
            nxt, err = peek_next()
            if err:
                return halt(err)
            if not nxt.get("item"):
                b = nxt.get("blocked", [])
                return halt("backlog done" if not b else f"only blocked items left ({len(b)}): they wait on jobs not merged yet")
            before = {j["id"] for j in board()}
            print(f"autopilot: job {n}: {nxt['item']}", flush=True)
            res = run_session(run, n, ap, settings, state, worktree_root(cfg))
            j, outcome = classify(before, board(), res)
            for d in res.get("permission_denials") or []:
                k = denial_key(d)
                denials[k] = denials.get(k, 0) + 1
            note = ""
            if j:
                factory("stack", j["id"], "down")   # a stack left up holds ports and a database
                note = j.get("note", "")
                if outcome == "stalled":
                    why = ("timed out" if res["_timed_out"] else res.get("subtype") or f"exit {res['_exit']}")
                    note = f"autopilot: the session ended at stage {j['stage']} ({why}); resume with /factory status"
                    factory("set", j["id"], "stage=needs-human", f"note={note}")
                    factory("log", j["id"], "autopilot", "stalled", why)
            rows.append({"n": n, "item": nxt["item"], "job": j["id"] if j else None,
                         "title": j.get("title", nxt["item"]) if j else nxt["item"], "outcome": outcome,
                         "note": note, "cost": float(res.get("total_cost_usd") or 0),
                         "cost_unknown": res.get("_cost_unknown"), "minutes": res["_minutes"],
                         "turns": res.get("num_turns", ""), "session": res.get("session_id")})
            report(run, meta, rows, denials)
            if outcome == "no-progress":
                return halt("the session created no job (no progress); see " +
                            str((run / f"job-{n}.json").relative_to(PROJECT)))
            streak = streak + 1 if outcome in ("needs-human", "stalled") else 0
            if streak >= ap["max_consecutive_stops"]:
                return halt(f"{streak} jobs in a row stopped for a human or stalled")
    finally:
        if group_alive(state.get("child_pgid")):
            try:
                os.killpg(int(state["child_pgid"]), signal.SIGTERM)
            except ProcessLookupError:
                pass
        if "halt" not in meta:
            halt("interrupted")
        if caff:
            caff.terminate()
        lk = read_lock()
        if lk and lk.get("pid") == os.getpid():
            LOCK.unlink(missing_ok=True)
        STOP.unlink(missing_ok=True)


def cmd_stop(a):
    lk = read_lock()
    if not lk or not alive(lk.get("pid")):
        print("autopilot: nothing is running")
        return
    STATE.mkdir(parents=True, exist_ok=True)
    STOP.write_text(stamp() + "\n")
    if a.now and lk.get("child_pgid") and group_alive(lk["child_pgid"]):
        os.killpg(int(lk["child_pgid"]), signal.SIGTERM)
        print(f"autopilot: stopped the current job (process group {lk['child_pgid']}); the run halts next")
    else:
        print("autopilot: will stop after the current job (use --now to stop that too)")


def cmd_status(a):
    lk = read_lock()
    if lk and alive(lk.get("pid")):
        print(f"running: pid {lk['pid']}, run {lk.get('run')}, until {lk.get('until')}"
              + (" (stopping after this job)" if STOP.exists() else ""))
    else:
        print("not running")
    if LATEST.exists():
        print("\n" + "\n".join(LATEST.read_text().splitlines()[:14]))


def main():
    p = argparse.ArgumentParser(prog="autopilot.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("check", help="preflight only").set_defaults(fn=cmd_check)
    c = s.add_parser("run", help="run until a brake stops it")
    c.add_argument("--jobs", type=int)
    c.add_argument("--budget", type=float, help="total dollars for the run")
    c.add_argument("--job-budget", type=float, help="dollars per job (claude --max-budget-usd)")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--hours", type=float)
    g.add_argument("--until", metavar="HH:MM", help="local stop time, e.g. 07:00")
    c.add_argument("--merge", action="store_true", help="merge approved jobs unattended (default: hold them)")
    c.add_argument("--background", action="store_true", help="check, then detach and return")
    c.set_defaults(fn=cmd_run)
    c = s.add_parser("stop", help="stop after the current job")
    c.add_argument("--now", action="store_true", help="stop the current job too")
    c.set_defaults(fn=cmd_stop)
    s.add_parser("status", help="is a run alive; the latest report").set_defaults(fn=cmd_status)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
