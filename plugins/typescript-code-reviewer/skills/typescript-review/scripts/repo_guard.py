#!/usr/bin/env python3
"""Say whether a review changed the repository it read.

    repo_guard.py snapshot [--repo DIR]              # before installing or running anything
    repo_guard.py check FILE [--repo DIR]            # before leaving the repository

The snapshot holds HEAD, the branch, the refs and stashes, the index, and the content of every file
`git status` lists (modified, staged or untracked). `snapshot` writes it to a new folder of its own
in the temporary directory and prints `snapshot: FILE`. The caller cannot choose the path: the review
runs this without a permission prompt, so it must not be able to overwrite a file.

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
import tempfile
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
        return nested(path)
    if not path.is_file():
        return "absent"
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return "%s:%o" % (digest.hexdigest(), path.stat().st_mode & 0o777)


def nested(path: Path) -> str:
    """A submodule or nested repository is one line in `git status`, so its own state is recorded."""
    if not (path / ".git").exists():
        return "dir"
    try:
        state = json.dumps(state_of(path), sort_keys=True)
    except GuardError:
        return "dir:unreadable"
    return "repo:" + hashlib.sha256(state.encode("ascii")).hexdigest()


def behind_link(repo: Path, path: str) -> bool:
    """Whether a folder on the way to the file is a symlink, so that opening it would follow the link."""
    folder = repo
    for part in Path(path).parts[:-1]:
        folder = folder / part
        if folder.is_symlink():
            return True
    return False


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
            held = "behind a link" if behind_link(repo, path) else fingerprint(repo / path)
            out[path] = "%s %s" % (record[:2], held)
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


def shown(text: str) -> str:
    """ASCII only, control characters escaped: a name can neither break the output nor forge a line of it."""
    return text.encode("unicode_escape").decode("ascii")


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


def record(top: Path) -> Path:
    """The state, in a new private folder outside the repository."""
    temp = Path(tempfile.gettempdir()).resolve()
    if inside(temp, top):
        raise GuardError("the temporary directory %s is inside the repository" % temp)
    state = json.dumps(state_of(top))
    out = Path(tempfile.mkdtemp(prefix="repo_guard-", dir=str(temp))) / "state.json"
    out.write_text(state, encoding="utf-8")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command")
    snapshot = commands.add_parser("snapshot")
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
            out = record(top)
            print("recorded %s" % shown(str(top)), flush=True)
            # As bytes and unescaped: the path is passed back, and a console codec may not hold it.
            sys.stdout.buffer.write(("snapshot: %s\n" % out).encode("utf-8", "replace"))
            return 0
        before = load(Path(args.snapshot))
        if before["top"] != str(top):
            raise GuardError("the snapshot is of %s, not %s" % (before["top"], top))
        found = differences(before, state_of(top))
    except (GuardError, OSError) as exc:
        print("repo_guard: %s" % shown(str(exc)), file=sys.stderr)
        return 2
    if not found:
        print("repository unchanged")
        return 0
    print("repository changed since the snapshot:")
    for line in found:
        print("  " + shown(line))
    return 1


if __name__ == "__main__":
    sys.exit(main())
