#!/usr/bin/env python3
"""secscan.py: deterministic security scans of what ONE change introduces.

The bottom of the trust pyramid for security: code that runs before any reviewer
reads the diff, and that a reviewer cannot argue with. Three scanners, each scoped
to the change (base..HEAD), so a repo's existing debt never blocks unrelated work:

  secrets  gitleaks over every commit in base..HEAD. A secret added and then
           deleted in a later commit still counts: the merge carries the history.
  deps     osv-scanner, only when a lockfile changed. An advisory is new when
           (ecosystem, package, advisory) is in the head lockfile and not the base
           one, so bumping a package that stays vulnerable is not "new".
  code     semgrep --baseline-commit: findings in changed files that the base
           did not have.

Rules that keep it honest:
  - A missing tool FAILS (unless config says missing: "warn"). A scan that did not
    run must never read as a scan that found nothing.
  - A tool error FAILS. Unparseable output is not a clean result.
  - Suppressions the change ADDS (nosemgrep, gitleaks:allow, nosec, edits to
    .gitleaksignore / osv-scanner.toml / .semgrepignore) never fail the scan, but
    are listed for the security reviewer, who must justify each one.
  - Secrets are never printed: gitleaks runs with --redact, and only rule, file,
    line and commit are reported.

Config (factory/config.json, top level; a repo can opt out with "security": false):

  "security": {
    "scanners": ["secrets", "deps", "code"],
    "missing": "fail",
    "semgrep_config": ["p/default"],
    "semgrep_fail_on": ["ERROR", "WARNING"],
    "deps_fail_cvss": 7.0,
    "timeout_s": 600
  }

Network: osv-scanner sends package names and versions (never code) to osv.dev;
semgrep downloads its registry rules (code stays local, metrics are off).

Run by hand:  secscan.py --repo <dir> --base <ref> [--out <dir>]   (exit 1 on FAIL)
Standard library only, Python 3.9+.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULTS = {
    "scanners": ["secrets", "deps", "code"],
    "missing": "fail",
    "semgrep_config": ["p/default"],
    "semgrep_fail_on": ["ERROR", "WARNING"],
    "deps_fail_cvss": 7.0,
    "timeout_s": 600,
}
TOOLS = {"secrets": "gitleaks", "deps": "osv-scanner", "code": "semgrep"}
INSTALL = {"gitleaks": "brew install gitleaks", "osv-scanner": "brew install osv-scanner",
           "semgrep": "brew install semgrep (or pipx install semgrep)"}
LOCKFILES = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock",
             "requirements.txt", "poetry.lock", "uv.lock", "Pipfile.lock", "pdm.lock",
             "go.mod", "Cargo.lock", "Gemfile.lock", "composer.lock", "pubspec.lock",
             "mix.lock", "gradle.lockfile", "pom.xml", "packages.lock.json"}
SUPPRESS_RE = re.compile(r"nosemgrep|gitleaks:allow|#\s*nosec\b|//\s*nosec\b|NOSONAR", re.I)
IGNORE_FILES = {".gitleaksignore", ".gitleaks.toml", "gitleaks.toml", ".semgrepignore",
                "osv-scanner.toml", ".semgrep.yml", ".semgrep.yaml"}


def settings(cfg):
    return {**DEFAULTS, **(cfg or {})}


def run(cmd, cwd, timeout):
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT after {timeout}s"
    except FileNotFoundError as e:
        return 127, str(e)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, check=True).stdout


def result(name, status, findings=(), notes=(), failing=None):
    """status: PASS | FAIL | SKIPPED | MISSING | ERROR. `failing` counts findings that fail."""
    return {"scanner": name, "status": status, "findings": list(findings), "notes": list(notes),
            "failing": len(findings) if failing is None else failing}


# ---------------------------------------------------------------- pure parsers

def parse_gitleaks(report):
    """gitleaks JSON report -> findings with no secret material in them."""
    return [{"rule": f.get("RuleID", "?"), "file": f.get("File", "?"), "line": f.get("StartLine", 0),
             "commit": (f.get("Commit") or "")[:10], "fingerprint": f.get("Fingerprint", "")}
            for f in report or []]


def osv_advisories(report):
    """osv-scanner JSON -> {(ecosystem, package, advisory_id): {"cvss": float|None, "version": str}}.
    Keyed without the version, so an upgrade that stays vulnerable is not a new advisory."""
    out = {}
    for res in (report or {}).get("results") or []:
        for pkg in res.get("packages") or []:
            p = pkg.get("package", {})
            for g in pkg.get("groups") or [{"ids": [v.get("id")], "max_severity": ""}
                                           for v in pkg.get("vulnerabilities") or []]:
                gid = sorted(i for i in g.get("ids") or [] if i)[0] if g.get("ids") else "?"
                try:
                    cvss = float(g.get("max_severity")) if g.get("max_severity") else None
                except ValueError:
                    cvss = None
                out[(p.get("ecosystem", "?"), p.get("name", "?"), gid)] = {"cvss": cvss, "version": p.get("version", "?")}
    return out


def new_advisories(base, head, fail_cvss):
    """Advisories in head and not base. Unknown severity fails: unknown is not low."""
    fails, notes = [], []
    for key in sorted(set(head) - set(base)):
        eco, name, adv = key
        h = head[key]
        row = {"package": f"{name}@{h['version']}", "ecosystem": eco, "advisory": adv,
               "cvss": h["cvss"]}
        (fails if h["cvss"] is None or h["cvss"] >= fail_cvss else notes).append(row)
    return fails, notes


def parse_semgrep(report, fail_on):
    fail_on = {s.upper() for s in fail_on}
    fails, notes = [], []
    for r in (report or {}).get("results") or []:
        sev = (r.get("extra", {}).get("severity") or "").upper()
        row = {"rule": r.get("check_id", "?").split(".")[-1], "file": r.get("path", "?"),
               "line": r.get("start", {}).get("line", 0), "severity": sev,
               "message": " ".join((r.get("extra", {}).get("message") or "").split())[:200]}
        (fails if sev in fail_on else notes).append(row)
    errors = [f"not scanned: {e.get('path') or ''} {(e.get('message') or e.get('type') or '')}".strip()[:200]
              for e in (report or {}).get("errors") or []]
    return fails, notes, errors


def added_suppressions(diff_text):
    """Unified diff (-U0) -> lines the change ADDS that silence a scanner, plus ignore-file edits."""
    out, cur, line = [], None, 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ "):
            cur = raw[6:] if raw.startswith("+++ b/") else None
            if cur and Path(cur).name in IGNORE_FILES:
                out.append(f"{cur}: scanner ignore file changed")
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            line = int(m.group(1)) if m else 0
        elif raw.startswith("+") and cur:
            if SUPPRESS_RE.search(raw) and Path(cur).name not in IGNORE_FILES:
                out.append(f"{cur}:{line}: {raw[1:].strip()[:160]}")
            line += 1
    return out


# ---------------------------------------------------------------- scanners

def scan_secrets(wt, base, head, tmp, s):
    report = tmp / "gitleaks.json"
    code, text = run(["gitleaks", "git", f"--log-opts={base}..{head}", "--report-format", "json",
                      "--report-path", str(report), "--redact", "--no-banner", "--exit-code", "0",
                      "--log-level", "error", "."], wt, s["timeout_s"])
    if code != 0:
        return result("secrets", "ERROR", notes=[f"gitleaks exit {code}: {text.strip()[-300:]}"])
    try:
        findings = parse_gitleaks(json.loads(report.read_text() or "[]"))
    except (OSError, ValueError) as e:
        return result("secrets", "ERROR", notes=[f"gitleaks report unreadable: {e}"])
    return result("secrets", "FAIL" if findings else "PASS", findings)


def scan_deps(wt, base, changed, tmp, s):
    locks = [f for f in changed if Path(f).name in LOCKFILES and (wt / f).exists()]
    if not locks:
        return result("deps", "SKIPPED", notes=["no lockfile changed"])

    def scan(path):
        try:
            p = subprocess.run(["osv-scanner", "scan", "source", "-L", str(path), "--format", "json",
                                "--verbosity", "error"], cwd=str(wt), capture_output=True, text=True,
                               timeout=s["timeout_s"])
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"osv-scanner timed out on {path.name}")
        if p.returncode not in (0, 1):   # 0 clean, 1 vulnerabilities found; anything else is an error
            raise RuntimeError(f"osv-scanner exit {p.returncode} on {path.name}: {p.stderr.strip()[-300:]}")
        return osv_advisories(json.loads(p.stdout))

    fails, notes = [], []
    try:
        for lf in locks:
            head_adv = scan(wt / lf)
            base_dir = tmp / "base" / str(locks.index(lf))
            base_dir.mkdir(parents=True, exist_ok=True)
            try:
                (base_dir / Path(lf).name).write_text(git(wt, "show", f"{base}:{lf}"))
                base_adv = scan(base_dir / Path(lf).name)
            except subprocess.CalledProcessError:
                base_adv = {}     # the lockfile is new in this change
            f, n = new_advisories(base_adv, head_adv, s["deps_fail_cvss"])
            fails += [{**x, "lockfile": lf} for x in f]
            notes += [f"{lf}: {x['package']} {x['advisory']} (cvss {x['cvss']}, under the "
                      f"{s['deps_fail_cvss']} bar)" for x in n]
            already = len(set(head_adv) & set(base_adv))
            if already:
                notes.append(f"{lf}: {already} advisories already present at base (not this change's)")
    except (RuntimeError, ValueError) as e:
        return result("deps", "ERROR", notes=[str(e)])
    return result("deps", "FAIL" if fails else "PASS", fails, notes)


def scan_code(wt, base, tmp, s):
    report = tmp / "semgrep.json"
    cmd = ["semgrep", "scan", "--baseline-commit", base, "--json", "--metrics", "off", "--quiet",
           "-o", str(report)]
    for c in s["semgrep_config"]:
        cmd += ["--config", c]
    code, text = run(cmd + ["."], wt, s["timeout_s"])
    if code != 0:
        return result("code", "ERROR", notes=[f"semgrep exit {code}: {text.strip()[-300:]}"])
    try:
        fails, notes, errors = parse_semgrep(json.loads(report.read_text()), s["semgrep_fail_on"])
    except (OSError, ValueError) as e:
        return result("code", "ERROR", notes=[f"semgrep report unreadable: {e}"])
    notes = [f"{n['severity']} {n['rule']} {n['file']}:{n['line']}" for n in notes] + errors
    return result("code", "FAIL" if fails else "PASS", fails, notes)


def scan_repo(wt, base, cfg=None, out_dir=None):
    """Run every enabled scanner over base..HEAD of the worktree `wt`.
    Returns (ok, markdown, results). Writes raw (redacted) reports to out_dir if given."""
    s = settings(cfg)
    wt = Path(wt)
    head = git(wt, "rev-parse", "HEAD").strip()
    base = git(wt, "merge-base", base, head).strip()
    changed = [f for f in git(wt, "diff", "--name-only", f"{base}..{head}").splitlines() if f]
    tmp = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="secscan-"))
    tmp.mkdir(parents=True, exist_ok=True)
    results = []
    for name in s["scanners"]:
        tool = TOOLS.get(name)
        if not tool:
            results.append(result(name, "ERROR", notes=[f"unknown scanner '{name}'"]))
        elif not shutil.which(tool):
            results.append(result(name, "MISSING", notes=[f"{tool} is not installed: {INSTALL[tool]}"]))
        elif name == "secrets":
            results.append(scan_secrets(wt, base, head, tmp, s))
        elif name == "deps":
            results.append(scan_deps(wt, base, changed, tmp, s))
        else:
            results.append(scan_code(wt, base, tmp, s))
    supp = added_suppressions(git(wt, "diff", "-U0", f"{base}..{head}"))
    bad = {"FAIL", "ERROR"} | ({"MISSING"} if s["missing"] != "warn" else set())
    ok = not any(r["status"] in bad for r in results)
    (tmp / "secscan.json").write_text(json.dumps({"ok": ok, "base": base, "head": head,
                                                  "results": results, "suppressions": supp}, indent=1))
    return ok, render(ok, results, supp), results


def render(ok, results, supp):
    lines = [f"### security: {'PASS' if ok else 'FAIL'}\n"]
    for r in results:
        lines.append(f"- **{r['scanner']}**: {r['status']}" +
                     (f" ({r['failing']} failing)" if r["status"] == "FAIL" else ""))
        for f in r["findings"]:
            lines.append("  - " + ", ".join(f"{k} {v}" for k, v in f.items() if k != "fingerprint"))
        for n in r["notes"][:20]:
            lines.append(f"  - note: {n}")
        if len(r["notes"]) > 20:
            lines.append(f"  - note: ... {len(r['notes']) - 20} more")
    if supp:
        lines.append("\n**Suppressions this change adds** (the security reviewer must justify each, "
                     "or raise it as a must):")
        lines += [f"- {x}" for x in supp]
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo", default=".")
    p.add_argument("--base", required=True, help="branch or commit the change is measured from")
    p.add_argument("--config", help="factory config.json to read the `security` block from")
    p.add_argument("--out", help="directory for the raw (redacted) reports")
    a = p.parse_args()
    cfg = json.loads(Path(a.config).read_text()).get("security") if a.config else None
    ok, md, _ = scan_repo(a.repo, a.base, cfg, a.out)
    print(md)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
