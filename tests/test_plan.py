"""Planning: architecture.md and slices.md validators, publish, blocker-aware next, and a
plan slice going all the way to a merge that unblocks the slice after it."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_factory as tf  # noqa: E402  (module import: its test classes are not re-collected here)
sh = tf.sh

SECTIONS = ["Summary", "Starting point", "Requirements and constraints", "Options considered",
            "Components and boundaries", "Data model and ownership", "Key flows", "Failure modes",
            "Capacity and scale", "Consistency and idempotency", "Security and trust boundaries",
            "Operations", "Decisions", "Questions for the human", "Out of scope"]
FAILURES = ("| Component | What fails | User sees | System does | We find out |\n"
            "|---|---|---|---|---|\n| Postgres | down | error page | retries 3x | Sentry alert |")


def architecture(status="READY", drop=None, empty=None, failures=FAILURES, questions="None."):
    parts = [f"STATUS: {status}", "# Orders"]
    for s in SECTIONS:
        if s == drop:
            continue
        body = "" if s == empty else failures if s == "Failure modes" else questions if s == "Questions for the human" else f"About {s.lower()}."
        parts += [f"## {s}", body]
    return "\n\n".join(parts) + "\n"


def slices(*specs, status="READY", check=None):
    out = [f"STATUS: {status}", "# Slices: Orders"]
    for num, title, typ, after, crit in specs:
        out += [f"## {num}: {title}", f"Type: {typ}", f"Blocked by: {after}"]
        if check and num == "01":
            out.append(f"Check: {check}")
        out += ["", f"Make {title.lower()} work end to end.", ""] + ["- [ ] it is observable"] * crit
    return "\n".join(out) + "\n"


GOOD = slices(("01", "Skeleton", "chore", "none", 1), ("02", "Place an order", "feature", "01", 2),
              ("03", "Health page", "feature", "none", 1))


class PlanTest(tf.FactoryCase):
    def plan(self, greenfield=False, arch=None, sl=GOOD):
        args = ["init-job", "Orders", "--type", "plan", "--request", "Build an order system"]
        pid = self.F(*args + (["--greenfield"] if greenfield else [])).stdout.strip()
        d = self.repo / "factory/jobs" / pid
        if arch is not None:
            (d / "architecture.md").write_text(arch)
        if sl is not None:
            (d / "slices.md").write_text(sl)
        return pid, d

    def test_plan_starts_at_architect(self):
        pid, _ = self.plan()
        self.assertEqual(self.board_job(pid)["stage"], "architect")
        self.assertEqual(self.J("arch-status", pid)["status"], "MISSING")

    def test_architecture_validator(self):
        pid, d = self.plan(arch=architecture())
        self.assertEqual(self.J("arch-status", pid)["status"], "READY")
        cases = {
            "missing section": (architecture(drop="Failure modes"), "missing", ["Failure modes"]),
            "empty section": (architecture(empty="Capacity and scale"), "empty", ["Capacity and scale"]),
        }
        for name, (text, key, want) in cases.items():
            (d / "architecture.md").write_text(text)
            r = self.J("arch-status", pid)
            self.assertEqual((r["status"], r[key]), ("INVALID", want), name)
        (d / "architecture.md").write_text(architecture(failures="We will retry."))
        self.assertIn("Failure modes needs a table", " ".join(self.J("arch-status", pid)["problems"]))
        (d / "architecture.md").write_text(architecture(status="QUESTIONS"))
        self.assertEqual(self.J("arch-status", pid)["status"], "INVALID")       # questions, but none listed
        (d / "architecture.md").write_text(architecture(status="QUESTIONS", questions="1. Postgres or SQLite? Recommend Postgres."))
        self.assertEqual(self.J("arch-status", pid)["status"], "QUESTIONS")

    def test_slices_validator(self):
        pid, d = self.plan()
        self.assertEqual(self.J("slices-status", pid)["status"], "READY")
        bad = {
            "out of order": slices(("02", "A", "feature", "none", 1)),
            "forward blocker": slices(("01", "A", "feature", "02", 1), ("02", "B", "feature", "none", 1)),
            "self blocker": slices(("01", "A", "feature", "01", 1)),
            "no criteria": slices(("01", "A", "feature", "none", 0)),
            "bad type": slices(("01", "A", "epic", "none", 1)),
            "not ready": slices(("01", "A", "feature", "none", 1), status="QUESTIONS"),
            "empty": "STATUS: READY\n# nothing\n",
        }
        for name, text in bad.items():
            (d / "slices.md").write_text(text)
            self.assertEqual(self.J("slices-status", pid)["status"], "INVALID", name)

    def test_greenfield_needs_a_check_and_publish_installs_it(self):
        cfg = json.loads((self.repo / "factory/config.json").read_text())
        cfg["repos"][0]["checks"] = []
        (self.repo / "factory/config.json").write_text(json.dumps(cfg))
        pid, d = self.plan(greenfield=True, arch=architecture())
        self.assertIn("Check:", " ".join(self.J("slices-status", pid)["problems"]))
        (d / "slices.md").write_text(slices(("01", "Skeleton", "chore", "none", 1), check="`npm run check`"))
        self.assertEqual(self.J("publish", pid)["check_added"], "npm run check")
        cfg = json.loads((self.repo / "factory/config.json").read_text())
        self.assertEqual(cfg["repos"][0]["checks"], [{"name": "check", "run": "npm run check"}])

    def test_publish_refuses_an_unready_plan_and_publishes_once(self):
        pid, d = self.plan(arch=architecture(drop="Operations"))
        self.assertNotEqual(self.F("publish", pid, check=False).returncode, 0)
        (d / "architecture.md").write_text(architecture())
        r = self.J("publish", pid)
        self.assertEqual((r["published"], r["check_added"]), (3, None))       # the repo already has a check
        bl = (self.repo / "factory/backlog.md").read_text()
        self.assertIn(f"- [ ] [feature] 02 Place an order (plan {pid} slice 02, after 01)", bl)
        self.assertIn(f"- [ ] [chore] 01 Skeleton (plan {pid} slice 01)", bl)
        self.assertEqual(self.board_job(pid)["stage"], "planned")
        self.assertNotEqual(self.F("publish", pid, check=False).returncode, 0)

    def test_next_respects_blockers_and_a_slice_merges_through_to_unblock_the_next(self):
        pid, _ = self.plan(arch=architecture())
        self.J("publish", pid)
        sh("git add -A && git commit -qm 'publish plan'", self.repo)
        nxt = self.J("next")
        self.assertEqual((nxt["plan"], nxt["slice"], nxt["type"]), (pid, "01", "chore"))
        jid = self.F("init-job", "Skeleton", "--type", "chore", "--source", "plan", "--plan-slice", f"{pid}:01").stdout.strip()
        self.F("next", "--take", jid)
        req = (self.repo / f"factory/jobs/{jid}/request.md").read_text()
        self.assertIn(f"factory/jobs/{pid}/architecture.md", req)
        self.assertIn("Make skeleton work end to end.", req)
        self.assertEqual((self.board_job(jid)["plan"], self.board_job(jid)["slice"]), (pid, "01"))
        after = self.J("next")                                    # 02 waits on 01; 03 does not
        self.assertEqual(after["slice"], "03")
        # build slice 01 for real and merge it
        self.F("worktrees", jid)
        wt = Path(self.board_job(jid)["repos"]["proj"]["worktree"])
        (wt / "ok.txt").write_text("ok")
        sh("git add -A && git commit -qm ok", wt)
        self.J("plan-round", jid)
        self.assertEqual(self.J("verify", jid)["verify"], "PASS")
        self.assertTrue(self.J("merge", jid)["merged"])
        self.assertEqual(self.J("next")["slice"], "02")             # unblocked by the merge
        self.assertNotEqual(self.F("init-job", "x", "--plan-slice", f"{pid}:09", check=False).returncode, 0)

    def test_next_reports_what_is_blocked(self):
        bl = self.repo / "factory/backlog.md"
        bl.write_text(bl.read_text() + "- [ ] [feature] 02 B (plan 009-x slice 02, after 01)\n")
        r = self.J("next")
        self.assertIsNone(r["item"])
        self.assertEqual(r["blocked"][0]["waiting_on"], ["01"])

    def test_guard_architect_and_planner_write_one_file(self):
        pid, d = self.plan()
        self.assertEqual(self.guard("architect", "Write", {"file_path": str(d / "architecture.md")}), 0)
        self.assertEqual(self.guard("architect", "Write", {"file_path": str(d / "slices.md")}), 2)
        self.assertEqual(self.guard("architect", "Write", {"file_path": str(self.repo / "factory/backlog.md")}), 2)
        self.assertEqual(self.guard("architect", "Bash", {"command": "git commit -am x"}), 2)
        self.assertEqual(self.guard("planner", "Write", {"file_path": str(d / "slices.md")}), 0)
        self.assertEqual(self.guard("planner", "Write", {"file_path": str(d / "architecture.md")}), 2)


if __name__ == "__main__":
    unittest.main()
