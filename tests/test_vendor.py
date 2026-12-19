"""Tests for the vendored-skills pipeline: vendor.py sync/check, and that the overlay
(factory/playbooks.md) and every agent point at skills that really ship in the kit.

    python3 -m unittest discover -s tests -v
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "vendor"))
import vendor  # noqa: E402


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class VendorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vendor-test-")).resolve()
        up = self.tmp / "src" / "up"
        (up / "skills/alpha/agents").mkdir(parents=True)
        (up / "skills/alpha/SKILL.md").write_text("---\nname: alpha\n---\nv1\n")
        (up / "skills/alpha/ref.md").write_text("ref\n")
        (up / "skills/alpha/agents/openai.yaml").write_text("x: 1\n")
        (up / "LICENSE").write_text("MIT\n")
        git(up, "init", "-q", "-b", "main")
        git(up, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
        git(up, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "one")
        self.c1 = git(up, "rev-parse", "HEAD")
        (up / "skills/alpha/SKILL.md").write_text("---\nname: alpha\n---\nv2\n")
        git(up, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "two")
        self.up = up
        self.manifest = self.tmp / "manifest.json"
        self.out = self.tmp / "out"
        self.lock = self.tmp / "lock.json"
        self.write_manifest()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_manifest(self, **over):
        src = {"id": "up", "repo": str(self.up), "commit": self.c1, "license": "LICENSE", "skills": ["skills/alpha"]}
        src.update(over)
        self.manifest.write_text(json.dumps({"exclude": ["agents/*", "*.yaml"], "sources": [src]}))

    def sync(self):
        return vendor.sync(self.manifest, self.out, self.lock, str(self.tmp / "src"))

    def test_sync_copies_pinned_commit_with_license_and_excludes(self):
        lock = self.sync()
        self.assertEqual((self.out / "up/alpha/SKILL.md").read_text().splitlines()[-1], "v1")  # pinned, not HEAD
        self.assertTrue((self.out / "up/LICENSE").is_file())
        self.assertIn(self.c1, (self.out / "up/SOURCE.md").read_text())
        self.assertTrue((self.out / "up/alpha/ref.md").is_file())
        self.assertFalse((self.out / "up/alpha/agents").exists())
        self.assertEqual(lock["sources"], {"up": self.c1})
        self.assertEqual(vendor.check(self.out, self.lock), [])

    def test_check_catches_edit_extra_and_missing(self):
        self.sync()
        (self.out / "up/alpha/SKILL.md").write_text("tampered\n")
        (self.out / "up/alpha/new.md").write_text("x\n")
        (self.out / "up/alpha/ref.md").unlink()
        self.assertEqual(sorted(p.split()[0] for p in vendor.check(self.out, self.lock)), ["edited", "extra", "missing"])

    def test_sync_refuses_unlicensed_source(self):
        self.write_manifest(license="NOPE")
        with self.assertRaises(SystemExit):
            self.sync()

    def test_sync_refuses_unknown_commit(self):
        self.write_manifest(commit="0" * 40)
        with self.assertRaises(SystemExit):
            self.sync()


class KitSkillsTest(unittest.TestCase):
    """The shipped kit: vendored copies untouched, and every pointer resolves."""

    def test_vendored_skills_match_lock(self):
        self.assertEqual(vendor.check(KIT / "kit/factory/skills", KIT / "vendor/lock.json"), [])

    def test_playbook_paths_exist(self):
        text = (KIT / "kit/factory/playbooks.md").read_text()
        paths = set(re.findall(r"`((?:mattpocock|pstack|ponytail|super-board)/[\w./-]+\.(?:md|sh))`", text))
        self.assertGreater(len(paths), 15)
        missing = [p for p in paths if not (KIT / "kit/factory/skills" / p).is_file()]
        self.assertEqual(missing, [])

    def test_every_vendored_skill_is_used(self):
        text = (KIT / "kit/factory/playbooks.md").read_text()
        skills = [p.parent.relative_to(KIT / "kit/factory/skills").as_posix()
                  for p in (KIT / "kit/factory/skills").glob("*/*/SKILL.md")]
        unused = [s for s in skills if f"{s}/" not in text]
        self.assertEqual(unused, [], "vendored but no playbook uses it: drop it from the manifest or use it")

    def test_every_agent_points_at_its_playbook_section(self):
        headings = set(re.findall(r"^## (.+)$", (KIT / "kit/factory/playbooks.md").read_text(), re.M))
        for agent in (KIT / "kit/.claude/agents").glob("factory-*.md"):
            m = re.search(r"read `## ([^`]+)` and `## Rules for every agent`", agent.read_text())
            self.assertIsNotNone(m, f"{agent.name} has no playbook pointer")
            self.assertIn(m.group(1), headings, f"{agent.name} points at a missing section")


if __name__ == "__main__":
    unittest.main()
