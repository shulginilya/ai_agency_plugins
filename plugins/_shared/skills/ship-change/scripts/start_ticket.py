#!/usr/bin/env python3
"""Start a ticket: its branch, from the up-to-date default branch, and its card in In progress.

    start_ticket.py --issue N [--worktree] [--take-over] [--project B] [--default BRANCH] [--remote origin]

Where the branch goes:

* in the main folder: it checks out the default branch, pulls it, and creates the branch
  `board.py branch` names from it (or checks out that branch when it already exists);
* in a linked worktree (one made by herdr or `git worktree add`): it fetches and creates the branch
  there from the remote's default branch, or checks it out, never checking out the default branch,
  which the main folder has;
* with --worktree: it makes the worktree ../<main folder>-<N> on the branch, or reuses it, and leaves
  the folder it runs in as it is, a linked worktree included. Several sessions then work several
  tickets at once.

It changes nothing, and says why on stderr, when:

* the folder it works in has uncommitted changes to tracked files (untracked ones stay as they are);
* the ticket is not open;
* another folder holds the ticket's claim (the ticket-claims skill): live, or stale without
  --take-over. A claim whose folder is gone is taken, and so is a stale one with --take-over;
* its card is on no board, on several and --project does not name one, or in a column other
  than Ready or In progress;
* the default branch cannot be fast-forwarded to the remote's;
* the ticket's branch already exists and is built on another ticket's unmerged branch, or is
  checked out in another folder;
* with --worktree, the folder ../<main folder>-<N> exists and is not a worktree on the ticket's branch,
  or git still lists a worktree there whose folder is gone (git worktree prune clears it);
* git cannot check out the ticket's branch, such as when an untracked file is in the way.

It takes the ticket's claim for the folder the ticket is worked in before it changes anything, and
gives it back when it then refuses. Then it moves a Ready card to In progress and prints what it did. The branch is never made from
another ticket's branch. Exit status: 0 started, 1 refused, 2 it could not run.

Standard library plus git, gh and the ticket-management skill's board.py.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ship_check  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "ticket-claims" / "scripts"))
import claims  # noqa: E402  (the ticket-claims skill, which ships beside this one)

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


EPIC_QUERY = ("query($owner:String!,$name:String!,$n:Int!){repository(owner:$owner,name:$name)"
              "{issue(number:$n){repository{nameWithOwner} parent{number repository{nameWithOwner}}}}}")
EPIC_FIELDS = '.data.repository.issue | "\\(.parent.number) \\(.parent.repository.nameWithOwner) \\(.repository.nameWithOwner)"'
BEFORE_IN_PROGRESS = ["In Definition", "Backlog", "Ready"]  # the crew's columns before In progress, in order


def epic_of(number: int) -> Optional[int]:
    """The epic the ticket is a sub-issue of, or None: also when GitHub can't say, which never stops a start,
    and when the epic is in another repository, since board.py reads every number in this one."""
    try:
        done = subprocess.run(["gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
                               "-F", "n=%d" % number, "-f", "query=" + EPIC_QUERY, "-q", EPIC_FIELDS],
                              capture_output=True, text=True, check=False)
    except OSError:
        return None
    parts = done.stdout.split()
    if done.returncode != 0 or len(parts) != 3 or not parts[0].isdigit():
        return None
    epic, its_repo, this_repo = parts
    return int(epic) if its_repo.lower() == this_repo.lower() else None


def move_epic(number: int, project: int) -> List[str]:
    """Move the ticket's epic on this board to In progress, one column at a time, when it is before it."""
    epic = epic_of(number)
    if epic is None:
        return []
    try:
        on = [b for b in board("where", "--issue", str(epic)).get("boards", []) if b.get("number") == project]
        column = on[0].get("status") if on else None
        if column not in BEFORE_IN_PROGRESS:
            return []  # not on this board, or already In progress or further
        for step in BEFORE_IN_PROGRESS[BEFORE_IN_PROGRESS.index(column) + 1:] + ["In progress"]:
            board("move", "--project", str(project), "--issue", str(epic), "--status", step)
    except (ship_check.CheckError, ValueError, KeyError) as exc:
        return ["Could not move epic #%d to In progress on board %d (%s): move it with the ticket-management "
                "skill, one column at a time." % (epic, project, exc)]
    return ["Moved epic #%d from %s to In progress on board %d, one column at a time." % (epic, column, project)]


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


def linked() -> bool:
    """Whether the current folder is a linked worktree rather than the repository's main folder."""
    dirs = git("rev-parse", "--git-dir", "--git-common-dir").stdout.split("\n")
    if len(dirs) < 2 or not dirs[0] or not dirs[1]:
        raise ship_check.CheckError("not in a git repository")
    return Path(dirs[0]).resolve() != Path(dirs[1]).resolve()


BARE = "(bare)"


def worktrees() -> Dict[Path, str]:
    """{folder: its branch, "" when detached, BARE for a bare repository} of every worktree of the repository,
    in git's order: the main one first."""
    found: Dict[Path, str] = {}
    path: Optional[Path] = None
    for line in git("worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):]).resolve()
            found[path] = ""
        elif line.startswith("branch refs/heads/") and path is not None:
            found[path] = line[len("branch refs/heads/"):]
        elif line == "bare" and path is not None:
            found[path] = BARE
    return found


def checked_out_elsewhere(name: str, here: Path) -> Optional[Path]:
    """The other folder that has `name` checked out, if any: git lets only one have it."""
    return next((path for path, branch in worktrees().items() if branch == name and path != here), None)


def refuse_stacked(name: str, default: str, remote: str) -> None:
    under = stacked_on(name, default, remote)
    if under:
        raise Refused("its branch %s already exists and is built on the unmerged branch %s: start it again "
                      "from %s once that one is merged, or delete %s" % (name, under[0], default, name))


def fetch(default: str, remote: str) -> None:
    done = git("fetch", "-q", remote, default)
    if done.returncode != 0:
        raise Refused("could not fetch %s/%s: %s" % (remote, default, done.stderr.strip()))


def exists(name: str) -> bool:
    return git("rev-parse", "--verify", "-q", "refs/heads/" + name).returncode == 0


def in_main_folder(name: str, default: str, remote: str) -> List[str]:
    """Today's way: the default branch brought up to date here, then the ticket's branch from it."""
    before = git("branch", "--show-current").stdout.strip() or git("rev-parse", "HEAD").stdout.strip()
    for step in (("fetch", "-q", remote, default), ("checkout", "-q", default),
                 ("merge", "-q", "--ff-only", "%s/%s" % (remote, default))):
        done = git(*step)
        if done.returncode != 0:
            git("checkout", "-q", before)
            raise Refused("could not bring %s up to date (git %s): %s. It must fast-forward to %s/%s"
                          % (default, step[0], done.stderr.strip(), remote, default))
    if exists(name):
        try:
            refuse_stacked(name, default, remote)
            other = checked_out_elsewhere(name, Path.cwd().resolve())
            if other:
                raise Refused("its branch %s is checked out in %s: work on it there" % (name, other))
        except Refused:
            git("checkout", "-q", before)
            raise
        done = git("checkout", "-q", name)
        if done.returncode != 0:
            git("checkout", "-q", before)
            raise Refused("could not check out %s: %s" % (name, done.stderr.strip()))
        return ["Checked out %s, which already exists." % name]
    done = git("checkout", "-q", "-b", name, "%s/%s" % (remote, default))
    if done.returncode != 0:
        raise ship_check.CheckError("could not create %s: %s" % (name, done.stderr.strip()))
    return ["Created %s from %s/%s and checked it out." % (name, remote, default)]


def in_linked_worktree(name: str, default: str, remote: str) -> List[str]:
    """The ticket's branch in this worktree, from the remote's default branch; the default branch stays where
    it is checked out, in the main folder."""
    here = Path(git("rev-parse", "--show-toplevel").stdout.strip()).resolve()
    fetch(default, remote)
    if exists(name):
        refuse_stacked(name, default, remote)
        other = checked_out_elsewhere(name, here)
        if other:
            raise Refused("its branch %s is checked out in %s: work on it there" % (name, other))
        done = git("checkout", "-q", name)
        if done.returncode != 0:
            raise Refused("could not check out %s: %s" % (name, done.stderr.strip()))
        return ["Checked out %s, which already exists, in this worktree %s." % (name, here)]
    done = git("checkout", "-q", "-b", name, "%s/%s" % (remote, default))
    if done.returncode != 0:
        raise ship_check.CheckError("could not create %s: %s" % (name, done.stderr.strip()))
    return ["Created %s from %s/%s in this worktree %s." % (name, remote, default, here)]


def worktree_path(number: int) -> Path:
    """The ticket's own worktree, ../<main folder>-<N>: from a linked worktree too, which keeps its own ticket."""
    known = worktrees()
    if not known:
        raise ship_check.CheckError("git lists no worktree")
    top = next(iter(known))  # git lists the main folder first
    if known[top] == BARE:
        raise Refused("this repository is bare (%s), so there is no main folder to put ../<folder>-<N> beside: "
                      "make the ticket's worktree with git worktree add or herdr, and run start there without "
                      "--worktree" % top)
    return top.parent / ("%s-%d" % (top.name, number))


def new_worktree(number: int, name: str, default: str, remote: str) -> List[str]:
    """The ticket's own worktree beside the main folder, made or reused."""
    known = worktrees()
    path = worktree_path(number)
    opened = 'Open it in herdr with: herdr worktree open --path "%s"' % path
    if not path.exists() and path.resolve() in known:
        raise Refused("%s is a worktree git still knows, but its folder is gone: run git worktree prune, then "
                      "start it again" % path)
    if path.exists():
        branch = known.get(path.resolve())
        if branch != name:
            raise Refused("%s already exists and is not a worktree on %s: remove it or move it away" % (path, name))
        return ["Its worktree %s is already on %s." % (path, name), opened]
    fetch(default, remote)
    if exists(name):
        refuse_stacked(name, default, remote)
        other = checked_out_elsewhere(name, path)
        if other:
            raise Refused("its branch %s is checked out in %s: work on it there" % (name, other))
        done = git("worktree", "add", "-q", str(path), name)
    else:
        # The branch first, on its own: it fails when another session has just made it, and then that
        # session's branch is left alone. Only the branch made here is taken away if the folder fails.
        made = git("branch", "-q", "--no-track", name, "%s/%s" % (remote, default))
        if made.returncode != 0:
            raise Refused("could not create %s (%s): another session may have just started this ticket; start "
                          "it again" % (name, made.stderr.strip()))
        done = git("worktree", "add", "-q", str(path), name)
        if done.returncode != 0:
            git("branch", "-q", "-D", name)
    if done.returncode != 0:
        raise ship_check.CheckError("could not make the worktree %s: %s" % (path, done.stderr.strip()))
    return ["Made the worktree %s on %s, from %s/%s." % (path, name, remote, default), opened]


def start(number: int, project: Optional[int], default: str, remote: str, worktree: bool = False,
          take_over: bool = False) -> List[str]:
    """Start the ticket; the lines that say what was done."""
    own = linked()
    if not worktree:  # --worktree leaves this folder as it is, changes included
        changed = git("status", "--porcelain", "--untracked-files=no").stdout.strip()
        if changed:
            raise Refused("the working tree has uncommitted changes: commit or stash them first")
    state = issue_state(number)
    if state != "OPEN":
        raise Refused("#%d is %s" % (number, state.lower() or "not found"))
    found = card(number, project)
    name = board("branch", "--issue", str(number))["branch"]
    holder = worktree_path(number) if worktree else Path(git("rev-parse", "--show-toplevel").stdout.strip())
    holder = holder.resolve()
    try:
        where = claims.claims_dir()
    except RuntimeError as exc:
        raise ship_check.CheckError(str(exc))
    run = uuid.uuid4().hex  # this attempt: a give-back frees only the claim this run made
    try:  # the claim before anything changes: of two sessions starting #N, one gets it
        replaced = claims.take(where, number, holder, name, now=time.time(), take_over=take_over, run=run,
                               pending=worktree)
    except claims.Held as exc:
        raise Refused(str(exc))
    except OSError as exc:
        raise ship_check.CheckError("could not claim #%d in %s: %s" % (number, where, exc))
    try:
        if worktree:
            lines = new_worktree(number, name, default, remote)
        elif own:
            lines = in_linked_worktree(name, default, remote)
        else:
            lines = in_main_folder(name, default, remote)
    except (Refused, ship_check.CheckError):
        claims.give_back(where, number, run, replaced)  # this run's take undone; one held before stays
        raise
    if worktree:
        claims.settle(where, number, run)  # its folder exists now
    if replaced:
        lines.insert(0, "Took over the claim on #%d from %s, last seen %s." % (
            number, replaced.get("holder") or "an unknown folder",
            time.strftime("%Y-%m-%d %H:%M", time.localtime(float(replaced.get("seen") or 0)))))
    lines.append("#%d is claimed for %s: no other session can start it." % (number, holder))
    if found["status"] == "Ready":
        board("move", "--project", str(found["number"]), "--issue", str(number), "--status", "In progress")
        lines.append("Moved #%d from Ready to In progress on board %d." % (number, found["number"]))
    else:
        lines.append("#%d is already In progress on board %d." % (number, found["number"]))
    lines += move_epic(number, found["number"])  # the epic's card follows its tickets (#297)
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--worktree", action="store_true",
                        help="work the ticket in its own worktree, ../<main folder>-<N>")
    parser.add_argument("--take-over", action="store_true",
                        help="take a claim no session has touched for 30 minutes; only when the Captain asks")
    parser.add_argument("--project", type=int, help="the board, when the ticket is on several")
    parser.add_argument("--default", help="the default branch; default: asked of gh")
    parser.add_argument("--remote", default="origin")
    args = parser.parse_args(argv)
    try:
        default = args.default or ship_check.default_branch()
        lines = start(args.issue, args.project, default, args.remote, args.worktree, args.take_over)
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
