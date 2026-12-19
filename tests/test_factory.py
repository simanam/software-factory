"""End-to-end tests for the factory kit: install into a throwaway repo, drive a job
through every factory.py stage, and prove each guard rule blocks and allows what it should.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent


def sh(cmd, cwd, check=True, env=None, input=None):
    p = subprocess.run(cmd, cwd=str(cwd), shell=isinstance(cmd, str), capture_output=True, text=True,
                       env={**os.environ, **(env or {})}, input=input)
    if check and p.returncode != 0:
        raise AssertionError(f"{cmd} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
    return p


class FactoryCase(unittest.TestCase):
    """A throwaway repo with the factory installed, and helpers. No tests of its own, so
    other test modules can build on it without re-running these."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="factory-test-")).resolve()
        self.repo = self.tmp / "proj"
        self.repo.mkdir()
        sh("git init -q -b main && git config user.email t@t && git config user.name t", self.repo)
        (self.repo / "app.txt").write_text("v1\n")
        sh("git add -A && git commit -qm init", self.repo)
        sh([str(KIT / "install.sh"), str(self.repo)], KIT)
        cfg = json.loads((self.repo / "factory/config.json").read_text())
        cfg["worktree_root"] = str(self.tmp / "wt")
        cfg["repos"][0]["checks"] = [{"name": "has-ok", "when": ["**"], "run": "test -f ok.txt"}]
        cfg["reviewers"][1]["when"] = ["ui/**"]   # ux only reviews ui/ changes
        cfg["guard"]["deny_patterns"] = ["railway up"]
        cfg.pop("security", None)   # scans have their own tests (test_secscan.py)
        (self.repo / "factory/config.json").write_text(json.dumps(cfg))
        sh("git add -A && git commit -qm 'install factory'", self.repo)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def F(self, *args, check=True):
        return sh([sys.executable, "factory/bin/factory.py", *args], self.repo, check=check)

    def J(self, *args):
        return json.loads(self.F(*args).stdout)

    def guard(self, role, tool, tool_input, cwd=None):
        payload = json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd or self.repo)})
        return sh([sys.executable, "factory/bin/guard.py", role], self.repo, check=False,
                  env={"CLAUDE_PROJECT_DIR": str(self.repo)}, input=payload).returncode

    def board_job(self, jid):
        return next(j for j in json.loads((self.repo / "factory/board.json").read_text())["jobs"] if j["id"] == jid)

    def start_job(self):
        jid = self.F("init-job", "Add ok file", "--request", "Create ok.txt").stdout.strip()
        self.F("worktrees", jid)
        wt = Path(self.board_job(jid)["repos"]["proj"]["worktree"])
        return jid, wt


class FactoryTest(FactoryCase):
    def test_doctor_after_install(self):
        self.assertIn("healthy", self.F("doctor").stdout)

    def test_full_loop_merges_into_checked_out_base(self):
        jid, wt = self.start_job()
        self.assertEqual(sh("git branch --show-current", wt).stdout.strip(), f"factory/{jid}")

        # spec gate
        (self.repo / f"factory/jobs/{jid}/spec.md").write_text("STATUS: READY\n# spec\n")
        self.assertEqual(self.J("spec-status", jid)["status"], "READY")

        # round 1: verify fails on uncommitted work, then on a failing check
        self.assertEqual(self.J("plan-round", jid)["round"], 1)
        (wt / "notes.txt").write_text("x")
        self.assertEqual(self.J("verify", jid)["verify"], "FAIL")
        sh("git add -A && git commit -qm notes", wt)
        self.assertEqual(self.J("verify", jid)["verify"], "FAIL")
        (wt / "ok.txt").write_text("ok")
        sh("git add -A && git commit -qm ok", wt)
        self.assertEqual(self.J("verify", jid)["verify"], "PASS")

        # reviewers: ux is skipped (no ui/ change) with an automatic PASS
        plan = self.J("reviewers", jid)
        self.assertEqual(plan["skipped"], ["ux"])
        self.assertEqual(sorted(r["role"] for r in plan["run"]), ["code", "security", "ui"])

        # WAIT FOR ALL: incomplete until every reviewer file exists
        rd = self.repo / f"factory/jobs/{jid}/round-1"
        (rd / "review-security.md").write_text("VERDICT: PASS\n")
        st = self.J("round-status", jid)
        self.assertFalse(st["complete"])
        self.assertEqual(sorted(st["missing"]), ["code", "ui"])
        (rd / "review-ui.md").write_text("Looks fine\n")            # no verdict line -> invalid
        (rd / "review-code.md").write_text("VERDICT: CHANGES\n### code-R1-1 [must]\n")
        st = self.J("round-status", jid)
        self.assertEqual(st["invalid"], ["ui"])
        self.assertEqual(st["result"], "WAITING")
        (rd / "review-ui.md").write_text("VERDICT: PASS\n")
        st = self.J("round-status", jid)
        self.assertEqual((st["complete"], st["result"], st["rounds_left"]), (True, "CHANGES", 1))

        # round 2: all pass
        self.J("plan-round", jid)
        self.assertEqual(self.J("verify", jid)["verify"], "PASS")
        self.J("reviewers", jid)
        rd2 = self.repo / f"factory/jobs/{jid}/round-2"
        for role in ["security", "ui", "code"]:
            (rd2 / f"review-{role}.md").write_text("VERDICT: PASS\n")
        st = self.J("round-status", jid)
        self.assertEqual((st["result"], st["rounds_left"]), ("PASS", 0))

        (self.repo / f"factory/jobs/{jid}/decision.md").write_text("APPROVE\n## Brief\nok\n")
        self.assertEqual(self.J("decision", jid)["decision"], "APPROVE")

        res = self.J("merge", jid)
        self.assertTrue(res["merged"])
        self.assertFalse(res["pushed"])
        self.assertTrue((self.repo / "ok.txt").exists(), "merge updates the checked-out base")
        self.assertIn(f"factory: {jid}", sh("git log -1 --format=%s", self.repo).stdout)
        self.assertEqual(self.board_job(jid)["stage"], "merged")
        self.assertFalse(wt.exists(), "worktree removed after merge")
        files = self.board_job(jid)["files"]
        self.assertIn("round-2/review-code.md", files)
        self.assertIn("log.tsv", files)

    def _passing_job(self):
        jid, wt = self.start_job()
        (wt / "ok.txt").write_text("ok")
        sh("git add -A && git commit -qm ok", wt)
        self.J("plan-round", jid)
        self.assertEqual(self.J("verify", jid)["verify"], "PASS")
        return jid, wt

    def test_verify_stack_up_down_skip_and_failure(self):
        jid, wt = self.start_job()
        self.F("plan-round", jid)
        rd = self.repo / f"factory/jobs/{jid}/round-1"
        self.assertEqual(self.J("stack", jid, "up")["stack"], "NONE")        # nothing configured
        cfg_path = self.repo / "factory/config.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["verify_stack"] = {"up": "echo up {job} {worktree:proj} > {evidence}/up.txt",
                               "down": "echo down > {evidence}/down.txt", "when": ["ui/**"]}
        cfg_path.write_text(json.dumps(cfg))
        (wt / "ok.txt").write_text("ok")
        sh("git add -A && git commit -qm ok", wt)
        self.assertEqual(self.J("stack", jid, "up")["stack"], "SKIPPED")     # nothing under ui/ changed
        (wt / "ui").mkdir()
        (wt / "ui/page.txt").write_text("p")
        sh("git add -A && git commit -qm ui", wt)
        self.assertEqual(self.J("stack", jid, "up")["stack"], "UP")
        self.assertEqual((rd / "evidence/up.txt").read_text().split(), ["up", jid, str(wt)])
        self.assertTrue((rd / "stack.md").read_text().startswith("STACK: UP"))
        self.assertEqual(self.J("stack", jid, "down")["stack"], "DOWN")
        self.assertTrue((rd / "evidence/down.txt").exists())
        # a failing up is FAILED, and the half-started stack is still torn down
        (rd / "evidence/down.txt").unlink()
        cfg["verify_stack"]["up"] = "exit 3"
        cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(self.J("stack", jid, "up")["stack"], "FAILED")
        self.assertTrue((rd / "evidence/down.txt").exists())
        # a placeholder naming a repo the job lacks is refused, not run with a hole in it
        cfg["verify_stack"]["up"] = "echo {worktree:api}"
        cfg_path.write_text(json.dumps(cfg))
        self.assertNotEqual(self.F("stack", jid, "up", check=False).returncode, 0)
        # ...unless it asks for the fallback, which resolves to the repo's main checkout
        cfg["verify_stack"]["up"] = "echo {worktree:proj?} > {evidence}/fb.txt"
        cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(self.J("stack", jid, "up")["stack"], "UP")
        self.assertEqual((rd / "evidence/fb.txt").read_text().strip(), str(wt))
        cfg["repos"].append({"name": "other", "path": ".", "base": "main"})
        cfg["verify_stack"]["up"] = "echo {worktree:other?} > {evidence}/fb2.txt"
        cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(self.J("stack", jid, "up")["stack"], "UP")
        self.assertEqual((rd / "evidence/fb2.txt").read_text().strip(), str(self.repo))

    @unittest.skipUnless(shutil.which("gitleaks"), "gitleaks not installed")
    def test_verify_runs_security_scans_and_a_leak_blocks_the_pin(self):
        cfg = json.loads((self.repo / "factory/config.json").read_text())
        cfg["security"] = {"scanners": ["secrets"]}
        (self.repo / "factory/config.json").write_text(json.dumps(cfg))
        self.assertIn("security scanner secrets: gitleaks", self.F("doctor").stdout)
        jid, wt = self.start_job()
        self.J("plan-round", jid)
        (wt / "ok.txt").write_text('const k = "AKIAZ7XQ3MPLK4RTWVBN";\n')
        sh("git add -A && git commit -qm leak", wt)
        self.assertEqual(self.J("verify", jid)["verify"], "FAIL")      # the check passes; the scan does not
        body = (self.repo / f"factory/jobs/{jid}/round-1/verify.md").read_text()
        self.assertIn("### security: FAIL", body)
        self.assertIn("aws-access-token", body)
        self.assertNotIn("AKIAZ7XQ3MPLK4RTWVBN", body)
        self.assertIsNone(self.board_job(jid)["repos"]["proj"]["verified_sha"])
        cfg["repos"][0]["security"] = False                             # a repo can opt out
        (self.repo / "factory/config.json").write_text(json.dumps(cfg))
        self.assertEqual(self.J("verify", jid)["verify"], "PASS")

    def test_merge_when_base_not_checked_out(self):
        jid, wt = self._passing_job()
        sh("git checkout -qb elsewhere", self.repo)
        self.assertTrue(self.J("merge", jid)["merged"])
        self.assertIn("ok.txt", sh("git ls-tree --name-only main", self.repo).stdout)
        self.assertEqual(sh("git branch --show-current", self.repo).stdout.strip(), "elsewhere")

    def test_merge_refuses_when_base_moved(self):
        jid, wt = self._passing_job()
        (self.repo / "other.txt").write_text("x")
        sh("git add -A && git commit -qm moved", self.repo)
        self.assertEqual(self.F("merge", jid, check=False).returncode, 2)

    def test_merge_refuses_unverified_head(self):
        jid, wt = self._passing_job()
        (wt / "late.txt").write_text("x")
        sh("git add -A && git commit -qm late", wt)
        self.assertEqual(self.F("merge", jid, check=False).returncode, 6)

    def test_merge_refuses_only_local_edits_it_would_touch(self):
        jid, wt = self._passing_job()                       # the job adds ok.txt
        (self.repo / "ok.txt").write_text("a human's own ok.txt\n")
        self.assertEqual(self.F("merge", jid, check=False).returncode, 8)
        self.assertEqual((self.repo / "ok.txt").read_text(), "a human's own ok.txt\n")
        (self.repo / "ok.txt").unlink()
        (self.repo / "app.txt").write_text("edited by a human\n")   # unrelated: merges, edit kept
        self.assertTrue(self.J("merge", jid)["merged"])
        self.assertEqual((self.repo / "app.txt").read_text(), "edited by a human\n")

    def test_merge_after_next_take_is_not_blocked_by_the_backlog(self):
        bl = self.repo / "factory/backlog.md"
        bl.write_text(bl.read_text() + "- [ ] [feature] Add ok file\n")
        sh("git add -A && git commit -qm backlog", self.repo)
        jid, wt = self._passing_job()
        self.F("next", "--take", jid)                       # rewrites the tracked backlog.md
        self.assertTrue(self.J("merge", jid)["merged"])
        self.assertIn(f"- [x] [feature] Add ok file (job {jid})", bl.read_text())

    def test_backlog_next_and_intake_dedupe(self):
        bl = self.repo / "factory/backlog.md"
        bl.write_text(bl.read_text() + "- [ ] [feature] First thing\n")
        self.assertEqual(self.J("next")["item"], "[feature] First thing")
        self.J("next", "--take", "001-x")
        self.assertIn("- [~] [feature] First thing (job 001-x)", bl.read_text())
        self.assertIsNone(self.J("next")["item"])

        args = ["intake-record", "--fingerprint", "sentry|42", "--title", "Fix 500", "--source", "sentry"]
        self.assertEqual(self.J(*args)["result"], "new")
        self.assertEqual(self.J(*args)["result"], "seen-again")
        self.assertEqual(bl.read_text().count("sentry|42"), 1)
        bl.write_text(bl.read_text().replace("- [ ] [bug] Fix 500", "- [x] [bug] Fix 500"))
        self.assertEqual(self.J(*args)["result"], "recurrence")

    def test_guard_rules(self):
        jid, wt = self.start_job()
        jobs = self.repo / "factory/jobs" / jid
        # everyone: no push, no secrets, project deny patterns
        for role in ["builder", "review:code", "approver"]:
            self.assertEqual(self.guard(role, "Bash", {"command": "git push origin main"}), 2)
            self.assertEqual(self.guard(role, "Read", {"file_path": str(self.repo / ".env")}), 2)
            self.assertEqual(self.guard(role, "Bash", {"command": "cat .env.local"}), 2)
            self.assertEqual(self.guard(role, "Bash", {"command": "railway up"}), 2)
        self.assertEqual(self.guard("builder", "Read", {"file_path": str(self.repo / ".env.example")}), 0)
        # builder: writes in its worktree and build.md only
        self.assertEqual(self.guard("builder", "Write", {"file_path": str(wt / "a.txt")}), 0)
        self.assertEqual(self.guard("builder", "Edit", {"file_path": str(self.repo / "app.txt")}), 2)
        self.assertEqual(self.guard("builder", "Write", {"file_path": str(jobs / "build.md")}), 0)
        self.assertEqual(self.guard("builder", "Write", {"file_path": str(jobs / "decision.md")}), 2)
        self.assertEqual(self.guard("builder", "Bash", {"command": "git checkout main"}), 2)
        self.assertEqual(self.guard("builder", "Bash", {"command": f"git -C {wt} merge main"}), 0)
        self.assertEqual(self.guard("builder", "Bash", {"command": f"cd {wt} && git commit -m x"}), 0)
        # reviewers: only their own review file, read-only git
        self.assertEqual(self.guard("review:code", "Write", {"file_path": str(jobs / "round-1/review-code.md")}), 0)
        self.assertEqual(self.guard("review:code", "Write", {"file_path": str(jobs / "round-1/review-ui.md")}), 2)
        self.assertEqual(self.guard("review:code", "Edit", {"file_path": str(jobs / "round-1/review-code.md")}), 2)
        self.assertEqual(self.guard("review:code", "Write", {"file_path": str(wt / "a.txt")}), 2)
        self.assertEqual(self.guard("review:code", "Bash", {"command": f"git -C {wt} diff main...HEAD"}), 0)
        self.assertEqual(self.guard("review:code", "Bash", {"command": f"git -C {wt} commit -am x"}), 2)
        self.assertEqual(self.guard("review:code", "Bash", {"command": "rm -rf src"}), 2)
        # spec, approver, triager: one file each
        self.assertEqual(self.guard("spec", "Write", {"file_path": str(jobs / "spec.md")}), 0)
        self.assertEqual(self.guard("spec", "Write", {"file_path": str(jobs / "build.md")}), 2)
        self.assertEqual(self.guard("approver", "Write", {"file_path": str(jobs / "decision.md")}), 0)
        self.assertEqual(self.guard("triager", "Write", {"file_path": str(self.repo / "factory/inbox/x-triage.md")}), 0)
        self.assertEqual(self.guard("triager", "Write", {"file_path": str(self.repo / "factory/backlog.md")}), 2)
        # broken input fails open
        p = sh([sys.executable, "factory/bin/guard.py", "builder"], self.repo, check=False, input="not json")
        self.assertEqual(p.returncode, 0)

    def test_update_keeps_project_files(self):
        (self.repo / "factory/policy.md").write_text("mine\n")
        sh([str(KIT / "install.sh"), str(self.repo)], KIT)
        self.assertEqual((self.repo / "factory/policy.md").read_text(), "mine\n")
        self.assertIn("worktree_root", (self.repo / "factory/config.json").read_text())


if __name__ == "__main__":
    unittest.main()
