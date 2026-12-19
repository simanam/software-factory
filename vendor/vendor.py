#!/usr/bin/env python3
"""Vendor upstream skills into the kit, verbatim, pinned to a commit.

  vendor.py sync [--src DIR]   copy every skill in manifest.json into kit/factory/skills/ and
                               rewrite vendor/lock.json. --src holds existing clones named by
                               source id; without it each repo is cloned into a temp dir.
  vendor.py check              fail if kit/factory/skills/ differs from lock.json (edited,
                               missing or extra files). Runs in the test suite.
  vendor.py outdated           compare each pinned commit with upstream HEAD (network).

The copies are never edited by hand. Changes to how the factory uses a skill go in the
agent prompts (the overlay), so a re-sync can never silently drop them.
"""
import argparse
import fnmatch
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def excluded(rel, patterns):
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(Path(rel).name, p) for p in patterns)


def checkout(source, src_dir, tmp):
    """Return a working tree of the source at its pinned commit."""
    if src_dir and (Path(src_dir) / source["id"]).is_dir():
        repo = Path(src_dir) / source["id"]
    else:
        repo = Path(tmp) / source["id"]
        git("clone", "--quiet", source["repo"], str(repo))
    head = git("rev-parse", "HEAD", cwd=repo)
    if head != source["commit"]:
        try:
            git("checkout", "--quiet", source["commit"], cwd=repo)
        except subprocess.CalledProcessError:
            sys.exit(f"{source['id']}: pinned commit {source['commit']} not found in {repo}")
    return repo


def sync(manifest_path, out, lock_path, src_dir=None):
    manifest = json.loads(Path(manifest_path).read_text())
    patterns = manifest.get("exclude", [])
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    lock = {"sources": {}, "files": {}}
    index = ["# Vendored skills", "",
             "Copied verbatim by `vendor/vendor.py sync`. Do not edit: overlays live in the agent prompts.", "",
             "| Skill | Source | Upstream path |", "|---|---|---|"]
    with tempfile.TemporaryDirectory() as tmp:
        for source in manifest["sources"]:
            repo = checkout(source, src_dir, tmp)
            dest_root = out / source["id"]
            dest_root.mkdir()
            lic = repo / source["license"]
            if not lic.is_file():
                sys.exit(f"{source['id']}: no license at {source['license']}; refusing to vendor unlicensed code")
            shutil.copyfile(lic, dest_root / "LICENSE")
            (dest_root / "SOURCE.md").write_text(
                f"# {source['id']}\n\nRepo: {source['repo']}\nCommit: {source['commit']}\n"
                f"License: {source['license']} (copied to ./LICENSE)\n\n"
                + "".join(f"- `{s}` -> `./{Path(s).name}/`\n" for s in source["skills"]))
            for skill in source["skills"]:
                src = repo / skill
                if not (src / "SKILL.md").is_file():
                    sys.exit(f"{source['id']}: {skill} has no SKILL.md")
                name = Path(skill).name
                for f in sorted(p for p in src.rglob("*") if p.is_file()):
                    rel = f.relative_to(src).as_posix()
                    if excluded(rel, patterns):
                        continue
                    dst = dest_root / name / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(f, dst)
                index.append(f"| `{source['id']}/{name}` | {source['repo']} @ `{source['commit'][:7]}` | `{skill}` |")
            lock["sources"][source["id"]] = source["commit"]
    (out / "INDEX.md").write_text("\n".join(index) + "\n")
    for f in sorted(p for p in out.rglob("*") if p.is_file()):
        lock["files"][f.relative_to(out).as_posix()] = sha256(f)
    Path(lock_path).write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    return lock


def check(out, lock_path):
    lock = json.loads(Path(lock_path).read_text())
    want = lock["files"]
    have = {p.relative_to(out).as_posix(): sha256(p) for p in out.rglob("*") if p.is_file()} if out.exists() else {}
    problems = []
    for rel in sorted(set(want) | set(have)):
        if rel not in have:
            problems.append(f"missing  {rel}")
        elif rel not in want:
            problems.append(f"extra    {rel}")
        elif have[rel] != want[rel]:
            problems.append(f"edited   {rel}")
    return problems


def outdated(manifest_path):
    rows = []
    for source in json.loads(Path(manifest_path).read_text())["sources"]:
        try:
            head = git("ls-remote", source["repo"], "HEAD").split()[0]
        except (subprocess.CalledProcessError, IndexError):
            rows.append((source["id"], source["commit"][:7], "unreachable"))
            continue
        rows.append((source["id"], source["commit"][:7], "current" if head == source["commit"] else f"upstream at {head[:7]}"))
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["sync", "check", "outdated"])
    ap.add_argument("--src", help="directory of existing clones, one per source id")
    ap.add_argument("--manifest", default=str(ROOT / "vendor" / "manifest.json"))
    ap.add_argument("--out", default=str(ROOT / "kit" / "factory" / "skills"))
    ap.add_argument("--lock", default=str(ROOT / "vendor" / "lock.json"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    if a.command == "sync":
        lock = sync(a.manifest, out, a.lock, a.src)
        print(f"vendored {len(lock['files'])} files from {len(lock['sources'])} sources into {out}")
    elif a.command == "check":
        problems = check(out, a.lock)
        for p in problems:
            print(p)
        if problems:
            print("vendored skills differ from vendor/lock.json: run `vendor.py sync`, never edit them by hand")
            return 1
        print("vendored skills match the lock")
    else:
        for row in outdated(a.manifest):
            print("  ".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
