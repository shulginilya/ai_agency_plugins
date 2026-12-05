#!/usr/bin/env python3
"""Say whether a review changed the repository it read.

    repo_guard.py snapshot --out FILE [--repo DIR]   # before installing or running anything
    repo_guard.py check FILE [--repo DIR]            # before leaving the repository

The snapshot holds HEAD, the branch, the refs and stashes, the index, and the content of every file
`git status` lists (modified, staged or untracked). FILE must be outside the repository.

It detects, it does not block or revert, and it does not see ignored files, `.git` settings and hooks,
anything outside the repository, or actions on GitHub. Code that sets out to hide its edits can.

Standard library only. Exit status: 0 unchanged or recorded, 1 changed, 2 could not tell.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

VERSION = 1


class GuardError(Exception):
    pass


def run_git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        # --no-optional-locks: looking must not rewrite the index
        return subprocess.run(["git", "--no-optional-locks", *args], cwd=str(repo), capture_output=True, check=False)
    except OSError as exc:
        raise GuardError("git is not available: %s" % exc)


def git(repo: Path, *args: str) -> str:
    out = run_git(repo, *args)
    if out.returncode != 0:
        raise GuardError("git %s: %s" % (" ".join(args), out.stderr.decode("utf-8", "replace").strip()))
    return out.stdout.decode("utf-8", "surrogateescape")


def optional(repo: Path, *args: str) -> Optional[str]:
    """The output, or None where there is nothing to name (no commit yet, a detached HEAD)."""
    out = run_git(repo, *args)
    return out.stdout.decode("utf-8", "surrogateescape").strip() if out.returncode == 0 else None


def fingerprint(path: Path) -> str:
    """What a file holds. A symlink is its target: reading through it could leave the repository."""
    if path.is_symlink():
        return "link:" + os.readlink(str(path))
    if path.is_dir():
        return "dir"
    if not path.is_file():
        return "absent"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return "%s:%o" % (digest.hexdigest(), path.stat().st_mode & 0o777)


def index_of(repo: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for record in git(repo, "ls-files", "--stage", "-z").split("\0"):
        if record:
            entry, path = record.split("\t", 1)
            out[path] = out.get(path, "") + entry + ";"
    return out


def files_of(repo: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    status = git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    for record in status.split("\0"):
        if record:
            path = record[3:]
            out[path] = "%s %s" % (record[:2], fingerprint(repo / path))
    return out


def top_of(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--show-toplevel").strip()).resolve()


def state_of(repo: Path) -> Dict[str, Any]:
    refs = git(repo, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
    return {
        "version": VERSION,
        "top": str(repo),
        "head": optional(repo, "rev-parse", "--verify", "--quiet", "HEAD"),
        "branch": optional(repo, "symbolic-ref", "--quiet", "--short", "HEAD"),
        "refs": dict(line.split(" ", 1) for line in refs),
        "stash": git(repo, "stash", "list", "--format=%H").split(),
        "index": index_of(repo),
        "files": files_of(repo),
    }


def keys_that_differ(before: Dict[str, str], after: Dict[str, str]) -> List[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def differences(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    out = []
    if before["branch"] != after["branch"]:
        out.append("branch: %s -> %s" % (before["branch"] or "(detached)", after["branch"] or "(detached)"))
    if before["head"] != after["head"]:
        out.append("HEAD: %s -> %s" % (before["head"], after["head"]))
    if before["stash"] != after["stash"]:
        out.append("stash: %d entries -> %d" % (len(before["stash"]), len(after["stash"])))
    out += ["ref changed: %s" % name for name in keys_that_differ(before["refs"], after["refs"])]
    out += ["staged (index) changed: %s" % path for path in keys_that_differ(before["index"], after["index"])]
    out += ["file changed: %s" % path for path in keys_that_differ(before["files"], after["files"])]
    return out


def load(path: Path) -> Dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GuardError("cannot read the snapshot %s: %s" % (path, exc))
    wanted = {"version", "top", "head", "branch", "refs", "stash", "index", "files"}
    if not isinstance(data, dict) or not wanted <= set(data) or data["version"] != VERSION:
        raise GuardError("%s is not a snapshot this script wrote" % path)
    return data


def inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command")
    snapshot = commands.add_parser("snapshot")
    snapshot.add_argument("--out", required=True)
    check = commands.add_parser("check")
    check.add_argument("snapshot")
    for sub in (snapshot, check):
        sub.add_argument("--repo", default=".")
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_usage(sys.stderr)
        return 2
    try:
        top = top_of(Path(args.repo))
        if args.command == "snapshot":
            out = Path(args.out).resolve()
            if inside(out, top):
                raise GuardError("the snapshot must be outside the repository, not %s" % out)
            out.write_text(json.dumps(state_of(top)), encoding="utf-8")
            print("recorded %s" % top)
            return 0
        before = load(Path(args.snapshot))
        if before["top"] != str(top):
            raise GuardError("the snapshot is of %s, not %s" % (before["top"], top))
        found = differences(before, state_of(top))
    except (GuardError, OSError) as exc:
        print("repo_guard: %s" % exc, file=sys.stderr)
        return 2
    if not found:
        print("repository unchanged")
        return 0
    # backslashreplace: a file name that is not valid UTF-8 must still be printable
    text = "repository changed since the snapshot:\n" + "\n".join("  " + line for line in found)
    print(text.encode("utf-8", "backslashreplace").decode("utf-8"))
    return 1


if __name__ == "__main__":
    sys.exit(main())
