#!/usr/bin/env python3
"""Ticket claims: a lock file per ticket, so two sessions never work the same ticket.

    claims.py release --issue N    # free the ticket, whoever holds it; says whose it was
    claims.py list                 # every claim, as JSON

A claim is `<git common dir>/crew-claims/<N>.json`. Every worktree of a repository shares the git
common dir, so all of them see the same claims. Every change to a ticket's claim (take, take over,
refresh, release) happens under that ticket's lock, a folder `.<N>.lock` that only one session can make
at a time: of several sessions taking a ticket at the same moment, exactly one gets it.

The holder is a folder: the worktree the ticket is worked in. A claim not seen for STALE seconds is
stale and can be taken over on request; one whose folder is gone is free. Exit status: 0 done,
1 refused, 2 it could not run.

Standard library plus git.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

STALE = 30 * 60  # seconds without a sign of life before a claim may be taken over
FOLDER = "crew-claims"
LOCK_STALE = 30  # seconds: a ticket's lock older than this was left by a session that died
DENIED_WAIT = 2  # seconds of access denied, with no lock there, before giving up: the folder isn't writable

PathLike = Union[str, Path]


class Held(Exception):
    """The ticket is claimed by another folder."""

    def __init__(self, claim: Dict[str, Any], stale: bool, now: float):
        self.claim, self.stale = claim, stale
        ago = int(max(0, now - float(claim.get("seen") or 0)) // 60)
        what = "#%s is claimed by %s, last seen %d minute%s ago" % (
            claim.get("ticket"), claim.get("holder") or "an unknown folder", ago, "" if ago == 1 else "s")
        if stale:
            what += ": that is stale, so it can be taken over with --take-over"
        else:
            what += ": another session is working on it"
        super().__init__(what)


def claims_dir(cwd: Optional[PathLike] = None) -> Path:
    """The repository's claims folder, in the git common dir every worktree shares."""
    done = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=None if cwd is None else str(cwd),
                          capture_output=True, text=True, check=False)
    if done.returncode != 0 or not done.stdout.strip():
        raise RuntimeError("not in a git repository")
    common = Path(done.stdout.strip())
    if not common.is_absolute():
        common = Path(cwd or os.getcwd()) / common
    return (common / FOLDER).resolve()


def _file(where: Path, number: int) -> Path:
    return Path(where) / ("%d.json" % number)


def read(where: PathLike, number: int) -> Optional[Dict[str, Any]]:
    """The ticket's claim, or None. One that can't be read counts as held by an unknown folder, seen when the
    file last changed, so it goes stale in time rather than blocking the ticket for ever."""
    return read_file(_file(Path(where), number), number)


def read_file(path: Path, number: int) -> Optional[Dict[str, Any]]:
    """The claim in this file, as read() gives it. Its ticket is the file's, whatever a hand-edited file says, so
    every reader and writer (the lock, the file written) agrees on it."""
    try:
        text = path.read_text(encoding="utf-8")
        stamp = path.stat().st_mtime
    except OSError:
        return None
    try:
        claim = json.loads(text)
        if isinstance(claim, dict):
            return dict(claim, ticket=number)
    except ValueError:
        pass
    return {"ticket": number, "holder": "", "branch": "", "taken": stamp, "seen": stamp}


def _write(where: Path, claim: Dict[str, Any]) -> None:
    """Put the claim in place in one step (a finished file renamed over the old one): a reader sees either."""
    where.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=str(where), prefix=".claim-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(claim, out, sort_keys=True)
        for attempt in range(100):
            try:
                os.replace(temp, str(_file(where, int(claim["ticket"]))))
                break
            except PermissionError:  # Windows refuses while a reader has the file open: a moment later works
                if attempt == 99:
                    raise
                time.sleep(0.01)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def _remove_lock(lock: Path) -> None:
    """Remove a lock folder and the token in it."""
    try:
        names = os.listdir(str(lock))
    except FileNotFoundError:
        return
    for name in names:
        try:
            os.remove(str(lock / name))
        except FileNotFoundError:
            pass
    os.rmdir(str(lock))


def _break_stale(lock: Path) -> None:
    """Remove a dead session's lock. Only one session breaks a ticket's lock at a time (it holds the breaker,
    a second folder), and it checks again under the breaker that the lock is still the stale one: so a lock
    another session has just made is never broken."""
    breaker = Path(str(lock) + ".break")
    try:
        os.mkdir(str(breaker))
    except FileExistsError:
        try:
            if time.time() - breaker.stat().st_mtime > LOCK_STALE:
                os.rmdir(str(breaker))  # a breaker left by a session that died breaking
        except FileNotFoundError:
            pass
        return
    try:
        if time.time() - lock.stat().st_mtime > LOCK_STALE:
            _remove_lock(lock)
    except FileNotFoundError:
        pass
    finally:
        try:
            os.rmdir(str(breaker))
        except OSError:
            pass


@contextmanager
def _locked(where: Path, number: int) -> Iterator[None]:
    """Hold the ticket's lock, a folder only one session can make, while its claim is read and changed: of
    several sessions taking, taking over, refreshing or releasing one ticket at once, each goes in turn.
    A lock left by a session that died is broken after LOCK_STALE seconds. The lock holds this session's
    token, and is removed at the end only while the token is still there."""
    where.mkdir(parents=True, exist_ok=True)
    lock = where / (".%d.lock" % number)
    token = lock / uuid.uuid4().hex
    denied, problem = None, None  # since when a write has been refused, and the last refusal
    while True:
        try:
            os.mkdir(str(lock))
        except (FileExistsError, PermissionError) as exc:  # Windows: access denied while another removes it
            refused = exc if isinstance(exc, PermissionError) else None
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE:
                    _break_stale(lock)  # a dead session's lock
                elif refused is None:
                    denied = None  # a live lock another session holds: an ordinary wait
            except FileNotFoundError:
                pass  # released in between
            except OSError as err:
                refused = err  # the dead session's lock can't be removed: no write here works
            if refused is not None:
                problem = refused
                denied = time.monotonic() if denied is None else denied
            if denied is not None and time.monotonic() - denied > DENIED_WAIT:
                raise problem  # given up after DENIED_WAIT, wherever the refusal came from
            time.sleep(0.005)
            continue
        try:
            token.touch()
        except OSError:
            _remove_lock(lock)
            raise
        break
    try:
        yield
    finally:
        try:
            os.remove(str(token))  # gone only if the lock was broken: then it is not this session's to remove
            os.rmdir(str(lock))
        except OSError:
            pass


def take(where: PathLike, number: int, holder: PathLike, branch: str, now: Optional[float] = None,
         take_over: bool = False, run: str = "", pending: bool = False) -> Optional[Dict[str, Any]]:
    """Claim the ticket for `holder`. Returns the claim it replaced (a stale or abandoned one), else None.
    Raises Held when another folder holds it.

    `run` names this attempt, so a give-back (release with run=) frees only the claim this run made.
    `pending` marks a holder folder that is about to be made (start --worktree): while the claim is
    live, its missing folder does not make it abandoned; settle() clears the mark once the folder exists."""
    where, now = Path(where), time.time() if now is None else now
    me = str(Path(holder).resolve())
    claim = {"ticket": number, "holder": me, "branch": branch, "taken": now, "seen": now, "run": run}
    if pending:
        claim["pending"] = True
    with _locked(where, number):
        old = read(where, number)
        if old is None:
            _write(where, claim)
            return None
        stale = now - float(old.get("seen") or 0) >= STALE
        busy = bool(old.get("pending")) and not stale and (not run or old.get("run") != run)
        if busy:  # another run is making this holder's folder right now
            raise Held(old, stale, now)
        if old.get("holder") == me and old.get("pending") and old.get("run") != run:
            _write(where, claim)  # a run that died making this folder: this run's claim in its place
            return None
        if old.get("holder") == me:
            old.update(seen=now, branch=branch or old.get("branch", ""))
            _write(where, old)
            return None
        gone = bool(old.get("holder")) and not Path(str(old["holder"])).exists()  # a busy one was refused above
        if not (gone or (stale and take_over)):
            raise Held(old, stale, now)
        _write(where, claim)
        return old


def settle(where: PathLike, number: int, run: str) -> bool:
    """The pending holder folder now exists: clear the mark on this run's claim. False when it isn't this run's."""
    with _locked(Path(where), number):
        claim = read(where, number)
        if not claim or claim.get("run") != run:
            return False
        claim.pop("pending", None)
        _write(Path(where), claim)
        return True


def release(where: PathLike, number: int, holder: Optional[PathLike] = None,
            run: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Free the ticket; the claim it removed, or None. With `holder`, only a claim that folder holds; with
    `run`, only the claim that run made."""
    if not Path(where).is_dir():
        return None
    with _locked(Path(where), number):
        old = read(where, number)
        if old is None or (holder is not None and old.get("holder") != str(Path(holder).resolve())):
            return None
        if run is not None and old.get("run") != run:
            return None
        try:
            os.remove(str(_file(Path(where), number)))
        except OSError:
            return None
        return old


def qa_turn(where: PathLike, number: int, holder: PathLike, moved: str, now: Optional[float] = None,
            branch: str = "") -> bool:
    """Whether this session runs QA on a card the Captain moved to QA at `moved` (#292): True once per move,
    in the session whose folder holds the claim. With no live claim (none, its folder gone, or stale), the
    session takes it first, keeping its branch. Another folder's live claim leaves the card to that session,
    and so does a live pending one (start --worktree is making its folder). `branch`, the open PR's, is
    recorded when the claim has none, so the merge releases it."""
    where, now = Path(where), time.time() if now is None else now
    me = str(Path(holder).resolve())
    with _locked(where, number):
        claim = read(where, number)
        if claim and claim.get("holder") != me:
            stale = now - float(claim.get("seen") or 0) >= STALE
            gone = (bool(claim.get("holder")) and not Path(str(claim["holder"])).exists()
                    and not claim.get("pending"))  # a pending folder is still being made
            if not (stale or gone):
                return False  # the holder's session reports it
            claim = {"ticket": number, "holder": me, "branch": claim.get("branch", ""), "taken": now, "run": ""}
        claim = claim or {"ticket": number, "holder": me, "branch": "", "taken": now, "run": ""}
        if claim.get("qa") == moved:
            return False  # this move was reported already
        claim.update(seen=now, qa=moved, branch=claim.get("branch") or branch)
        _write(where, claim)
        return True


def give_back(where: PathLike, number: int, run: str, replaced: Optional[Dict[str, Any]] = None) -> bool:
    """Undo this run's take: the claim it replaced goes back, or, when it replaced none, the ticket is freed.
    Nothing changes when the claim is no longer this run's. True when it changed something."""
    if not Path(where).is_dir():
        return False
    with _locked(Path(where), number):
        claim = read(where, number)
        if not claim or claim.get("run") != run:
            return False
        if replaced:
            _write(Path(where), replaced)
        else:
            os.remove(str(_file(Path(where), number)))
        return True


def all_claims(where: PathLike) -> List[Dict[str, Any]]:
    """Every claim, in ticket order; its ticket is the file's, whatever a hand-edited file says."""
    found = []
    try:
        names = os.listdir(str(where))
    except OSError:
        return []
    for name in names:
        stem = name[:-len(".json")] if name.endswith(".json") else ""
        if stem.isdigit():
            claim = read(where, int(stem))
            if claim:
                found.append(dict(claim, ticket=int(stem)))
    return sorted(found, key=lambda c: c["ticket"])


def seen(where: PathLike, holder: PathLike, now: Optional[float] = None) -> List[int]:
    """Mark the claims `holder` holds as seen now; their ticket numbers."""
    now, me = time.time() if now is None else now, str(Path(holder).resolve())
    done = []
    for found in all_claims(where):
        if found.get("holder") != me:
            continue
        number = int(found["ticket"])
        with _locked(Path(where), number):  # an error writing here is raised: no other claim can be written
            claim = read(where, number)  # again, under the lock: it may have been released or taken over
            if claim and claim.get("holder") == me:
                claim["seen"] = now
                _write(Path(where), claim)
                done.append(number)
    return done


# Who works on what (#294): read-only.
INFO_QUERY = ("query($owner:String!,$name:String!){repository(owner:$owner,name:$name){%s}}")
INFO_ISSUE = ("i%d: issue(number:%d){title projectItems(first:10){nodes{fieldValueByName(name:\"Status\")"
              "{... on ProjectV2ItemFieldSingleSelectValue{name}}}}}")


def issue_info(numbers: List[int]) -> Dict[int, Tuple[str, str]]:
    """{ticket: (title, its column on each board)} from one GitHub query; {} when GitHub can't answer. A reply
    with errors still counts for the tickets it carries: gh exits 1 on any error, even with data."""
    if not numbers:
        return {}
    query = INFO_QUERY % " ".join(INFO_ISSUE % (n, n) for n in numbers)
    try:
        done = subprocess.run(["gh", "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}", "-f",
                               "query=" + query], capture_output=True, text=True, timeout=20, check=False)
        data = json.loads(done.stdout or "null")
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    found: Dict[int, Tuple[str, str]] = {}
    repo = ((data or {}).get("data") or {}).get("repository") if isinstance(data, dict) else None
    for number in numbers:
        issue = (repo or {}).get("i%d" % number) if isinstance(repo, dict) else None
        if not isinstance(issue, dict):
            continue
        columns = []
        for item in ((issue.get("projectItems") or {}).get("nodes") or []):
            name = ((item or {}).get("fieldValueByName") or {}).get("name") if isinstance(item, dict) else None
            if isinstance(name, str) and name not in columns:
                columns.append(name)
        found[number] = (str(issue.get("title") or "?"), ", ".join(columns) or "no board")
    return found


def ticket_worktrees(cwd: Optional[PathLike] = None) -> List[Tuple[int, str, str]]:
    """[(ticket, folder, branch)] of the linked worktrees on a ticket's branch, <N>-...; never the main folder."""
    done = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=None if cwd is None else str(cwd),
                          capture_output=True, text=True, check=False)
    found = []
    for block in done.stdout.strip().split("\n\n")[1:] if done.returncode == 0 else []:
        lines = block.splitlines()
        path = next((line[len("worktree "):] for line in lines if line.startswith("worktree ")), "")
        branch = next((line[len("branch refs/heads/"):] for line in lines if line.startswith("branch refs/heads/")), "")
        number = branch.split("-", 1)[0]
        if path and number.isdigit() and "-" in branch:
            found.append((int(number), str(Path(path).resolve()), branch))
    return found


def _ago(seconds: float) -> str:
    seconds = max(0.0, seconds)
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return "%d min ago" % (seconds // 60)
    if seconds < 86400:
        return "%d h ago" % (seconds // 3600)
    return "%d days ago" % (seconds // 86400)


def _cell(text: Any) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def status_text(found: List[Dict[str, Any]], worktrees: List[Tuple[int, str, str]],
                info: Dict[int, Tuple[str, str]], now: float) -> str:
    """The claims as a table, then the ticket worktrees no claim holds."""
    if not found:
        lines = ["No ticket is claimed."]
    else:
        lines = ["| Ticket | Title | Column | Folder | Branch | Last seen |", "| --- | --- | --- | --- | --- | --- |"]
        for claim in found:
            number = int(claim.get("ticket") or 0)
            title, column = info.get(number, ("?", "?"))
            try:
                age = now - float(claim.get("seen") or 0)
            except (TypeError, ValueError):
                age = now  # a "last seen" that is no time: never seen
            holder = str(claim.get("holder") or "")
            gone = bool(holder) and not claim.get("pending") and not Path(holder).exists()
            seen = _ago(age) + (" (stale)" if age >= STALE else "") + (" (folder gone)" if gone else "")
            lines.append("| #%d | %s | %s | %s | %s | %s |" % (
                number, _cell(title), _cell(column), _cell(claim.get("holder") or "?"),
                _cell(claim.get("branch") or "none"), seen))
    held = {str(c.get("holder") or "") for c in found}
    loose = [w for w in worktrees if w[1] not in held]
    if loose:
        lines += ["", "Unclaimed ticket worktrees:"]
        lines += ["- #%d: %s (%s)" % (number, path, branch) for number, path, branch in loose]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    free = sub.add_parser("release", help="free a ticket, whoever holds it")
    free.add_argument("--issue", type=int, required=True)
    sub.add_parser("list", help="every claim, as JSON")
    sub.add_parser("status", help="who works on which ticket, as a table; changes nothing")
    args = parser.parse_args(argv)
    try:
        where = claims_dir()
    except RuntimeError as exc:
        print("claims: %s" % exc, file=sys.stderr)
        return 2
    if args.action == "list":
        print(json.dumps({"claims": all_claims(where)}, indent=2, sort_keys=True))
        return 0
    if args.action == "status":
        found = all_claims(where)
        worktrees = ticket_worktrees()
        numbers = sorted({int(c["ticket"]) for c in found if str(c.get("ticket", "")).isdigit()})
        print(status_text(found, worktrees, issue_info(numbers), time.time()))
        return 0
    old = release(where, args.issue)
    if old is None:
        print("#%d is not claimed: nothing to release." % args.issue)
    else:
        print("Released #%d, which %s held (branch %s)." % (
            args.issue, old.get("holder") or "an unknown folder", old.get("branch") or "unknown"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
