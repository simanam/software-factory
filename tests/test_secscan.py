"""Tests for kit/factory/bin/secscan.py: the deterministic security layer.

Pure parsers run everywhere. Scanner tests run the real tools and are skipped when
a tool is not installed. Semgrep runs against a local rule, so no test needs the network.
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
sys.path.insert(0, str(KIT / "kit/factory/bin"))
import secscan  # noqa: E402

FAKE_AWS = "AKIAZ7XQ3MPLK4RTWVBN"
RULE = """rules:
  - id: no-eval
    pattern: eval(...)
    message: eval of a value
    languages: [javascript]
    severity: ERROR
  - id: note-console
    pattern: console.log(...)
    message: console output
    languages: [javascript]
    severity: INFO
"""


def sh(cmd, cwd, env=None):
    return subprocess.run(cmd, cwd=str(cwd), shell=True, capture_output=True, text=True, check=True,
                          env={**os.environ, **(env or {})}).stdout


class Parsers(unittest.TestCase):
    def test_gitleaks_findings_carry_no_secret(self):
        rep = [{"RuleID": "aws-access-token", "File": "a.js", "StartLine": 3, "Commit": "abcdef1234567",
                "Secret": "REAL", "Match": "REAL", "Fingerprint": "x"}]
        f = secscan.parse_gitleaks(rep)
        self.assertEqual(f[0]["rule"], "aws-access-token")
        self.assertNotIn("REAL", json.dumps(f))

    def osv(self, pkgs):
        return {"results": [{"packages": [
            {"package": {"name": n, "version": v, "ecosystem": "npm"},
             "groups": [{"ids": [a], "max_severity": s} for a, s in advs]} for n, v, advs in pkgs]}]}

    def test_only_new_advisories_count_and_unknown_severity_fails(self):
        base = secscan.osv_advisories(self.osv([("fast-uri", "3.1.3", [("GHSA-old", "7.5")])]))
        head = secscan.osv_advisories(self.osv([
            ("fast-uri", "3.1.4", [("GHSA-old", "7.5")]),          # bumped, still vulnerable: not new
            ("evil", "1.0.0", [("GHSA-high", "9.8")]),              # new, high: fails
            ("meh", "2.0.0", [("GHSA-low", "3.1")]),                # new, low: a note
            ("odd", "1.0.0", [("GHSA-unk", "")]),                   # new, unknown: fails
        ]))
        fails, notes = secscan.new_advisories(base, head, 7.0)
        self.assertEqual(sorted(f["advisory"] for f in fails), ["GHSA-high", "GHSA-unk"])
        self.assertEqual([n["advisory"] for n in notes], ["GHSA-low"])

    def test_semgrep_severity_split_and_errors_surface(self):
        rep = {"results": [
            {"check_id": "a.b.detect-child-process", "path": "x.js", "start": {"line": 4}, "extra": {"severity": "ERROR", "message": "m"}},
            {"check_id": "a.b.csurf", "path": "x.js", "start": {"line": 3}, "extra": {"severity": "INFO", "message": "m"}}],
            "errors": [{"path": "y.ts", "message": "Syntax error"}]}
        fails, notes, errors = secscan.parse_semgrep(rep, ["ERROR", "WARNING"])
        self.assertEqual([f["rule"] for f in fails], ["detect-child-process"])
        self.assertEqual([n["rule"] for n in notes], ["csurf"])
        self.assertIn("y.ts", errors[0])

    def test_added_suppressions_found_and_removed_ones_ignored(self):
        diff = "\n".join([
            "+++ b/src/a.js", "@@ -1,0 +10,2 @@",
            "+exec(cmd) // nosemgrep",
            "+fine()",
            "-old() // nosemgrep",
            "+++ b/.gitleaksignore", "@@ -0,0 +1 @@", "+abc:file:rule:1",
        ])
        s = secscan.added_suppressions(diff)
        self.assertEqual(s[0], "src/a.js:10: exec(cmd) // nosemgrep")
        self.assertIn(".gitleaksignore: scanner ignore file changed", s)
        self.assertEqual(len(s), 2)


class Scanners(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="secscan-test-")).resolve()
        self.repo = self.tmp / "r"
        self.repo.mkdir()
        sh("git init -q -b main && git config user.email t@t && git config user.name t", self.repo)
        (self.repo / "a.txt").write_text("a\n")
        sh("git add -A && git commit -qm init", self.repo)
        (self.tmp / "rule.yml").write_text(RULE)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def commit(self, path, text, msg="c"):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        sh("git add -A && git commit -qm " + msg, self.repo)

    def scan(self, **cfg):
        return secscan.scan_repo(self.repo, self.base, cfg, self.tmp / "out")

    def branch(self):
        sh("git checkout -qb work", self.repo)
        self.base = "main"

    @unittest.skipUnless(shutil.which("gitleaks"), "gitleaks not installed")
    def test_secret_added_then_deleted_still_fails_and_is_redacted(self):
        self.branch()
        self.commit("leak.js", f'const k = "{FAKE_AWS}";\n', "leak")
        sh("git rm -q leak.js && git commit -qm removed", self.repo)
        ok, md, res = self.scan(scanners=["secrets"])
        self.assertFalse(ok)
        self.assertEqual(res[0]["status"], "FAIL")
        self.assertIn("aws-access-token", md)
        self.assertNotIn(FAKE_AWS, md)
        self.assertNotIn(FAKE_AWS, (self.tmp / "out/gitleaks.json").read_text())

    @unittest.skipUnless(shutil.which("gitleaks"), "gitleaks not installed")
    def test_secret_already_on_base_is_not_this_change(self):
        self.commit("old.js", f'const k = "{FAKE_AWS}";\n', "old")
        self.branch()
        self.commit("b.txt", "clean\n")
        ok, _, res = self.scan(scanners=["secrets"])
        self.assertTrue(ok, res)

    @unittest.skipUnless(shutil.which("semgrep"), "semgrep not installed")
    def test_code_scan_fails_on_new_error_finding_only(self):
        self.commit("old.js", "eval(x);\n", "old")      # existing debt on base
        self.branch()
        self.commit("new.js", "eval(y);\nconsole.log(1);\n")
        ok, md, res = self.scan(scanners=["code"], semgrep_config=[str(self.tmp / "rule.yml")])
        self.assertFalse(ok)
        self.assertEqual([(f["file"], f["rule"]) for f in res[0]["findings"]], [("new.js", "no-eval")])
        self.assertIn("note: INFO note-console new.js:2", md)

    @unittest.skipUnless(shutil.which("semgrep"), "semgrep not installed")
    def test_clean_change_passes_and_suppression_is_listed(self):
        self.branch()
        self.commit("new.js", "eval(y); // nosemgrep\n")
        ok, md, _ = self.scan(scanners=["code"], semgrep_config=[str(self.tmp / "rule.yml")])
        self.assertTrue(ok, md)
        self.assertIn("Suppressions this change adds", md)
        self.assertIn("new.js:1: eval(y); // nosemgrep", md)

    def test_deps_skipped_without_lockfile_change(self):
        self.branch()
        self.commit("b.txt", "x\n")
        ok, _, res = self.scan(scanners=["deps"])
        if res[0]["status"] == "MISSING":
            self.skipTest("osv-scanner not installed")
        self.assertTrue(ok)
        self.assertEqual(res[0]["status"], "SKIPPED")

    def test_missing_tool_fails_unless_configured_to_warn(self):
        self.branch()
        self.commit("b.txt", "x\n")
        old = os.environ["PATH"]
        onlygit = self.tmp / "bin"
        onlygit.mkdir()
        (onlygit / "git").symlink_to(shutil.which("git"))
        os.environ["PATH"] = str(onlygit)
        try:
            ok, md, res = self.scan(scanners=["secrets"])
            self.assertFalse(ok)
            self.assertEqual(res[0]["status"], "MISSING")
            self.assertIn("brew install gitleaks", md)
            ok, _, _ = self.scan(scanners=["secrets"], missing="warn")
            self.assertTrue(ok)
        finally:
            os.environ["PATH"] = old

    def test_unknown_scanner_is_an_error_not_a_pass(self):
        self.branch()
        self.commit("b.txt", "x\n")
        ok, _, res = self.scan(scanners=["sast"])
        self.assertFalse(ok)
        self.assertEqual(res[0]["status"], "ERROR")


if __name__ == "__main__":
    unittest.main()
