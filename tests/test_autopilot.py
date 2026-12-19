"""Autopilot: the brakes, the merge hold and the report, driven by a fake `claude`.

The fake reads a scripted outcome per call and moves the real board through the real
factory.py, as `/factory next` would. Nothing here calls a model.
"""
import json
import os
import sys
import time
from pathlib import Path

import test_factory as tf
from test_factory import sh

FAKE = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, time
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
calls = json.loads(state.read_text()) if state.exists() else []
script = json.loads(os.environ["FAKE_SCRIPT"])
step = script[len(calls)] if len(calls) < len(script) else "noop"
calls.append({"argv": sys.argv[1:], "hold": os.environ.get("FACTORY_HOLD_MERGES"),
              "autopilot": os.environ.get("FACTORY_AUTOPILOT"), "pid": os.getpid(), "step": step})
state.write_text(json.dumps(calls))
F = [sys.executable, "factory/bin/factory.py"]
def f(*a, check=True):
    p = subprocess.run(F + list(a), capture_output=True, text=True)
    if check and p.returncode != 0:
        sys.exit(f"fake: {a} -> {p.returncode} {p.stderr}")
    return p
cost = 1.5
if step != "noop":
    item = json.loads(f("next").stdout)["item"]
    jid = f("init-job", item.split("] ", 1)[-1], "--source", "backlog", "--request", item).stdout.strip()
    f("next", "--take", jid)
    if step in ("merge", "stall", "sleep"):
        f("worktrees", jid)
        b = json.loads(Path("factory/board.json").read_text())
        wt = next(j for j in b["jobs"] if j["id"] == jid)["repos"]["proj"]["worktree"]
        Path(wt, "ok.txt").write_text(jid)
        subprocess.run(f"git add -A && git commit -qm {jid}", shell=True, cwd=wt, check=True)
    if step == "merge":
        f("plan-round", jid); f("verify", jid)
        code = f("merge", jid, check=False).returncode
        assert code in (0, 9), code
    elif step == "needs-human":
        f("set", jid, "stage=needs-human", "note=which colour?")
    elif step == "stall":
        f("set", jid, "stage=build")
    elif step == "sleep":
        time.sleep(120)
    if step == "stop":
        Path("factory/autopilot/STOP").write_text("x")
        f("set", jid, "stage=needs-human", "note=q")
denials = [{"tool_name": "Bash", "tool_input": {"command": "npm run build"}}] if step == "merge" else []
print(json.dumps({"type": "result", "subtype": "error_max_budget_usd" if step == "stall" else "success",
                  "total_cost_usd": cost, "num_turns": 4, "session_id": f"sess-{len(calls)}",
                  "permission_denials": denials}))
'''


class AutopilotTest(tf.FactoryCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "claude"
        fake.write_text(FAKE)
        fake.chmod(0o755)
        self.state = self.tmp / "fake-state.json"
        self.set_ap(claude=str(fake), job_budget_usd=2.0, budget_usd=20.0)

    def set_ap(self, **kw):
        p = self.repo / "factory/config.json"
        cfg = json.loads(p.read_text())
        cfg.setdefault("autopilot", {}).update(kw)
        p.write_text(json.dumps(cfg))

    def backlog(self, n):
        bl = self.repo / "factory/backlog.md"
        bl.write_text(bl.read_text() + "".join(f"- [ ] [feature] Item {i}\n" for i in range(1, n + 1)))

    def AP(self, *args, script=(), check=True):
        return sh([sys.executable, "factory/bin/autopilot.py", *args], self.repo, check=check,
                  env={"FAKE_STATE": str(self.state), "FAKE_SCRIPT": json.dumps(list(script))})

    def calls(self):
        return json.loads(self.state.read_text()) if self.state.exists() else []

    def report(self):
        return (self.repo / "factory/autopilot/latest.md").read_text()

    def jobs(self):
        return json.loads((self.repo / "factory/board.json").read_text())["jobs"]

    # ------------------------------------------------------------ preflight

    def test_preflight_refuses_to_start(self):
        p = self.AP("check", check=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("nothing to do", p.stdout)
        self.backlog(1)
        self.assertEqual(self.AP("check").returncode, 0)
        # a STOP file left behind
        (self.repo / "factory/autopilot").mkdir(exist_ok=True)
        (self.repo / "factory/autopilot/STOP").write_text("x")
        self.assertIn("STOP", self.AP("check", check=False).stdout)
        (self.repo / "factory/autopilot/STOP").unlink()
        # a run that is alive (this test process stands in for it)
        (self.repo / "factory/autopilot/lock.json").write_text(json.dumps({"pid": os.getpid()}))
        self.assertIn("a run is alive", self.AP("check", check=False).stdout)
        # a worker left by a crashed run: the lock's pid is dead but its child group lives on
        (self.repo / "factory/autopilot/lock.json").write_text(json.dumps({"pid": 999999, "child_pgid": os.getpgid(0)}))
        self.assertIn("crashed run", self.AP("check", check=False).stdout)
        (self.repo / "factory/autopilot/lock.json").unlink()
        # a project preflight command that fails (the dev stack is down)
        self.set_ap(preflight=[{"name": "stack up", "run": "exit 3"}])
        out = self.AP("check", check=False)
        self.assertEqual(out.returncode, 1)
        self.assertIn("FAIL  preflight stack up", out.stdout)
        # a project that turned it off
        self.set_ap(preflight=[], enabled=False)
        self.assertIn("turned off for this project", self.AP("check", check=False).stdout)
        self.set_ap(enabled=True)
        # never from inside an autopilot session
        self.set_ap(preflight=[])
        p = sh([sys.executable, "factory/bin/autopilot.py", "check"], self.repo, check=False, env={"FACTORY_AUTOPILOT": "1"})
        self.assertIn("never starts another", p.stdout)
        # and a refused run starts nothing
        p = sh([sys.executable, "factory/bin/autopilot.py", "run"], self.repo, check=False, env={"FACTORY_AUTOPILOT": "1"})
        self.assertEqual(p.returncode, 1)
        self.assertEqual(self.calls(), [])

    # ------------------------------------------------------------ the run

    def test_run_holds_merges_then_a_human_merges(self):
        self.backlog(2)
        head = sh("git rev-parse main", self.repo).stdout.strip()
        self.AP("run", script=["merge", "merge"])
        calls = self.calls()
        self.assertEqual(len(calls), 2)
        argv = calls[0]["argv"]
        self.assertEqual(argv[:2], ["-p", "/factory next"])
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(argv[argv.index("--max-budget-usd") + 1], "2.00")
        self.assertEqual((calls[0]["hold"], calls[0]["autopilot"]), ("1", "1"))
        self.assertEqual(argv[argv.index("--add-dir") + 1], str((self.tmp / "wt").resolve()))
        settings = json.loads(Path(argv[argv.index("--settings") + 1]).read_text())
        for d in ["WebFetch", "Bash(git push:*)"]:
            self.assertIn(d, settings["permissions"]["deny"])
        self.assertIn(f"Bash(python3 {self.repo.resolve()}/factory/bin/factory.py:*)", settings["permissions"]["allow"])
        self.assertIn("guard.py\" autopilot", settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        # nothing reached main: both jobs wait, approved and held
        self.assertEqual(sh("git rev-parse main", self.repo).stdout.strip(), head)
        jobs = self.jobs()
        self.assertEqual([(j["stage"], j.get("held")) for j in jobs], [("needs-human", True)] * 2)
        rep = self.report()
        self.assertIn("Halted: backlog done", rep)
        self.assertIn(f"/factory approve {jobs[0]['id']}", rep)
        self.assertIn("spent $3.00", rep)
        self.assertIn("2x `Bash: npm run`", rep)       # allowlist gaps are reported
        self.assertIn("sess-1", rep)
        self.assertFalse((self.repo / "factory/autopilot/lock.json").exists())
        # morning: the human's own session merges it (no hold in its environment)
        self.assertTrue(self.J("merge", jobs[0]["id"])["merged"])
        self.assertNotEqual(sh("git rev-parse main", self.repo).stdout.strip(), head)
        self.assertNotIn("held", self.board_job(jobs[0]["id"]))

    def test_merge_flag_merges_unattended(self):
        self.backlog(1)
        out = self.AP("run", "--merge", script=["merge"])
        self.assertIn("NOT held", out.stdout)
        self.assertIsNone(self.calls()[0]["hold"])
        self.assertEqual(self.jobs()[0]["stage"], "merged")

    def test_halts_after_two_stops_in_a_row(self):
        self.backlog(3)
        self.AP("run", script=["needs-human", "stall", "merge"])
        self.assertEqual(len(self.calls()), 2)
        rep = self.report()
        self.assertIn("2 jobs in a row", rep)
        stalled = self.jobs()[1]
        self.assertEqual(stalled["stage"], "needs-human")   # the board tells the truth by morning
        self.assertIn("ended at stage build (error_max_budget_usd)", stalled["note"])
        self.assertIn("which colour?", rep)

    def test_a_held_merge_resets_the_streak(self):
        self.backlog(4)
        self.AP("run", script=["needs-human", "merge", "needs-human", "merge"])
        self.assertEqual(len(self.calls()), 4)
        self.assertIn("backlog done", self.report())

    def test_no_progress_halts_at_once(self):
        self.backlog(2)
        self.AP("run", script=["noop", "merge"])
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("created no job", self.report())

    def test_budget_and_job_caps(self):
        self.backlog(3)
        self.AP("run", "--budget", "3", "--job-budget", "2", script=["merge", "merge"])
        self.assertEqual(len(self.calls()), 1)              # $1.50 spent + a $2 job > $3
        self.assertIn("budget:", self.report())
        self.state.unlink()
        self.AP("run", "--jobs", "1", script=["merge"])
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("job limit reached (1)", self.report())
        p = self.AP("run", "--budget", "1", "--job-budget", "2", check=False)
        self.assertIn("above the total", p.stderr)

    def test_only_blocked_items_left(self):
        bl = self.repo / "factory/backlog.md"
        bl.write_text(bl.read_text() + "- [ ] [feature] A (plan p slice 01)\n- [ ] [feature] B (plan p slice 02, after 01)\n")
        self.AP("run", script=["merge", "merge"])
        self.assertEqual(len(self.calls()), 1)              # 02 waits for 01, which is held, not merged
        self.assertIn("only blocked items left (1)", self.report())

    def test_timeout_kills_the_job_and_counts_the_cap(self):
        self.backlog(1)
        self.set_ap(job_timeout_min=0.05)
        t = time.monotonic()
        self.AP("run", script=["sleep"])
        self.assertLess(time.monotonic() - t, 60)
        pid = self.calls()[0]["pid"]
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        rep = self.report()
        self.assertIn("$2.00?", rep)                         # unknown cost counts as the whole cap
        self.assertIn("timed out", self.jobs()[0]["note"])

    def test_stop_file_halts_after_the_current_job(self):
        self.backlog(3)
        self.AP("run", script=["stop", "merge"])
        self.assertEqual(len(self.calls()), 1)
        self.assertIn("stopped by", self.report())
        self.assertFalse((self.repo / "factory/autopilot/STOP").exists())
        self.assertIn("nothing is running", self.AP("stop").stdout)

    # ------------------------------------------------------------ the outer guard

    def test_guard_autopilot_role(self):
        jid, wt = self.start_job()
        g = lambda tool, ti, cwd=None: self.guard("autopilot", tool, ti, cwd)
        self.assertEqual(g("Bash", {"command": "git push origin main"}), 2)
        self.assertEqual(g("Bash", {"command": "railway up"}), 2)
        self.assertEqual(g("Read", {"file_path": str(self.repo / ".env")}), 2)
        # the human's checkout never commits, resets or changes branch unattended
        self.assertEqual(g("Bash", {"command": "git commit -am x"}), 2)
        self.assertEqual(g("Bash", {"command": "git checkout -b other"}), 2)
        self.assertEqual(g("Bash", {"command": "git reset --hard HEAD~1"}), 2)
        self.assertEqual(g("Bash", {"command": f"git -C {wt} commit -am x"}), 0)
        self.assertEqual(g("Bash", {"command": "git commit -am x"}, cwd=wt), 0)
        self.assertEqual(g("Bash", {"command": "git log --oneline"}), 0)
        self.assertEqual(g("Bash", {"command": "python3 factory/bin/factory.py merge 001"}), 0)
        # deletes: worktree and temp only
        self.assertEqual(g("Bash", {"command": "rm -rf docs"}), 2)
        self.assertEqual(g("Bash", {"command": f"rm -rf {wt}/build"}), 0)
        self.assertEqual(g("Bash", {"command": "rm -f /tmp/x.json"}), 0)
        # writes: project, worktrees, temp
        self.assertEqual(g("Write", {"file_path": str(self.repo / f"factory/jobs/{jid}/rework-1.md")}), 0)
        self.assertEqual(g("Write", {"file_path": str(wt / "a.txt")}), 0)
        self.assertEqual(g("Write", {"file_path": "/tmp/scratch/a.txt"}), 0)
        self.assertEqual(g("Write", {"file_path": str(Path.home() / ".zshrc")}), 2)
        self.assertEqual(g("Edit", {"file_path": str(Path.home() / "Documents/elsewhere.txt")}), 2)


if __name__ == "__main__":
    import unittest
    unittest.main()
