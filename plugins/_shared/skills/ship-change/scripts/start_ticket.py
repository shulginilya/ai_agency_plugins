#!/usr/bin/env python3
"""Start a ticket: its branch, from the up-to-date default branch, and its card in In progress.

    start_ticket.py --issue N [--project B] [--default BRANCH] [--remote origin]

It changes nothing, and says why on stderr, when:

* the working tree has uncommitted changes to tracked files (untracked ones stay as they are);
* the ticket is not open;
* its card is on no board, on several and --project does not name one, or in a column other
  than Ready or In progress;
* the default branch cannot be fast-forwarded to the remote's;
* the ticket's branch already exists and is built on another ticket's unmerged branch.

Otherwise it checks out the default branch, pulls it, creates the branch `board.py branch` names
from it (or checks out that branch when it already exists), moves a Ready card to In progress,
and prints what it did. The branch is never made from another ticket's branch. Exit status:
0 started, 1 refused, 2 it could not run.

Standard library plus git, gh and the ticket-management skill's board.py.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ship_check  # noqa: E402

BOARD = HERE.parent.parent / "ticket-management" / "scripts" / "board.py"
STARTABLE = ("Ready", "In progress")


class Refused(Exception):
    pass


def board(*args: str) -> Dict[str, Any]:
    """What board.py prints for these arguments, as JSON."""
    done = subprocess.run([sys.executable, str(BOARD), *args], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise ship_check.CheckError("board.py %s failed: %s" % (args[0], (done.stderr or done.stdout).strip()))
    return json.loads(done.stdout)


def issue_state(number: int) -> str:
    try:
        done = subprocess.run(["gh", "issue", "view", str(number), "--json", "state", "-q", ".state"],
                              capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise ship_check.CheckError("gh is not installed")
    if done.returncode != 0:
        raise Refused("#%d cannot be read: %s" % (number, (done.stderr or done.stdout).strip()))
    return done.stdout.strip()


def git(*args: str) -> subprocess.CompletedProcess:
    return ship_check.git(*args)


def card(number: int, project: Optional[int]) -> Dict[str, Any]:
    """The board and column of the ticket's card; Refused when it can't be started from there."""
    boards = board("where", "--issue", str(number)).get("boards", [])
    if project is not None:
        boards = [b for b in boards if b["number"] == project]
        if not boards:
            raise Refused("#%d is not on board %d" % (number, project))
    if not boards:
        raise Refused("#%d is on no board: put it on one first (board.py add)" % number)
    if len(boards) > 1:
        raise Refused("#%d is on boards %s: name one with --project" % (
            number, ", ".join(str(b["number"]) for b in boards)))
    found = boards[0]
    if found.get("status") not in STARTABLE:
        raise Refused("#%d is in %s on board %d: only a ticket in Ready or In progress is started"
                      % (number, found.get("status") or "no column", found["number"]))
    return found


def copy_of(ref: str, name: str, remote: str) -> bool:
    """A ref named after the branch, such as 7-feat-x-backup or origin/7-feat-x-old, at any commit of it: a copy,
    not a base."""
    prefix = remote + "/"
    return (ref[len(prefix):] if ref.startswith(prefix) else ref).startswith(name)


def made_from(ref: str, name: str, remote: str) -> bool:
    """Whether the local branch `ref` was created from `name`, as its reflog and HEAD's tell: then it is built on
    the ticket's branch, not the other way round. A remote branch, or one with no reflog, is not."""
    if ref.startswith(remote + "/"):
        return False
    log = [line.split("\t", 2) for line in git("reflog", "show", "--date=unix", "--format=%gd%x09%H%x09%gs",
                                                "refs/heads/" + ref).stdout.strip().splitlines()]
    if not log or len(log[-1]) < 3:
        return False
    when, born, created = _seconds(log[-1][0]), log[-1][1], log[-1][2]
    if created in ("branch: Created from %s" % name, "branch: Created from refs/heads/%s" % name):
        return True
    if created != "branch: Created from HEAD":
        return False
    # HEAD's reflog is newest first. The move that created `ref` is the oldest move to it at the commit and no
    # earlier than the time it was created: a later switch is newer, and a move to a deleted branch of the same
    # name was earlier or at another commit.
    arrivals = [subject for at, commit, subject in (line.split("\t", 2) for line in git(
        "reflog", "show", "--date=unix", "--format=%gd%x09%H%x09%gs", "HEAD").stdout.splitlines()
        if line.count("\t") >= 2)
        if commit == born and _seconds(at) >= when
        and subject.startswith("checkout: moving from ") and subject.endswith(" to " + ref)]
    return bool(arrivals) and arrivals[-1] == "checkout: moving from %s to %s" % (name, ref)


def _seconds(selector: str) -> int:
    """The time of a reflog entry from its selector, such as HEAD@{1766400000}; 0 when it has none."""
    found = re.search(r"@\{(\d+)\}$", selector)
    return int(found.group(1)) if found else 0


def stacked_on(name: str, default: str, remote: str) -> List[str]:
    """The other branches, local or on the remote, that `name` is built on and that are not in the default branch."""
    base = "%s/%s" % (remote, default)
    own = {name, default, base, "%s/%s" % (remote, name), "%s/HEAD" % remote, remote}
    refs = git("for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes/%s" % remote).stdout.split()
    return [ref for ref in refs
            if ref not in own and not copy_of(ref, name, remote) and not ship_check.is_ancestor(ref, base)
            and ship_check.is_ancestor(ref, name) and not made_from(ref, name, remote)]


def start(number: int, project: Optional[int], default: str, remote: str) -> List[str]:
    """Start the ticket; the lines that say what was done."""
    changed = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
    if changed:
        raise Refused("the working tree has uncommitted changes: commit or stash them first")
    state = issue_state(number)
    if state != "OPEN":
        raise Refused("#%d is %s" % (number, state.lower() or "not found"))
    found = card(number, project)
    name = board("branch", "--issue", str(number))["branch"]
    before = git("branch", "--show-current").stdout.strip() or git("rev-parse", "HEAD").stdout.strip()
    for step in (("fetch", "-q", remote, default), ("checkout", "-q", default),
                 ("merge", "-q", "--ff-only", "%s/%s" % (remote, default))):
        done = git(*step)
        if done.returncode != 0:
            git("checkout", "-q", before)
            raise Refused("could not bring %s up to date (git %s): %s. It must fast-forward to %s/%s"
                          % (default, step[0], done.stderr.strip(), remote, default))
    lines = []
    if git("rev-parse", "--verify", "-q", "refs/heads/" + name).returncode == 0:
        under = stacked_on(name, default, remote)
        if under:
            git("checkout", "-q", before)
            raise Refused("its branch %s already exists and is built on the unmerged branch %s: start it again "
                          "from %s once that one is merged, or delete %s" % (name, under[0], default, name))
        git("checkout", "-q", name)
        lines.append("Checked out %s, which already exists." % name)
    else:
        done = git("checkout", "-q", "-b", name, "%s/%s" % (remote, default))
        if done.returncode != 0:
            raise ship_check.CheckError("could not create %s: %s" % (name, done.stderr.strip()))
        lines.append("Created %s from %s/%s and checked it out." % (name, remote, default))
    if found["status"] == "Ready":
        board("move", "--project", str(found["number"]), "--issue", str(number), "--status", "In progress")
        lines.append("Moved #%d from Ready to In progress on board %d." % (number, found["number"]))
    else:
        lines.append("#%d is already In progress on board %d." % (number, found["number"]))
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--project", type=int, help="the board, when the ticket is on several")
    parser.add_argument("--default", help="the default branch; default: asked of gh")
    parser.add_argument("--remote", default="origin")
    args = parser.parse_args(argv)
    try:
        default = args.default or ship_check.default_branch()
        lines = start(args.issue, args.project, default, args.remote)
    except Refused as exc:
        print("start: %s. Nothing was changed." % exc, file=sys.stderr)
        return 1
    except (ship_check.CheckError, ValueError, KeyError) as exc:
        print("start: %s" % exc, file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
