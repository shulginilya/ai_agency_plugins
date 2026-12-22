#!/usr/bin/env python3
"""Ticket claims: a lock file per ticket, so two sessions never work the same ticket.

    claims.py release --issue N    # free the ticket, whoever holds it; says whose it was
    claims.py list                 # every claim, as JSON

A claim is `<git common dir>/crew-claims/<N>.json`. Every worktree of a repository shares the git
common dir, so all of them see the same claims. A claim is made by hard-linking a finished file into
place, which fails when the file exists: of several sessions taking a ticket at the same moment,
exactly one gets it.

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
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

STALE = 30 * 60  # seconds without a sign of life before a claim may be taken over
FOLDER = "crew-claims"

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
    path = _file(Path(where), number)
    try:
        text = path.read_text(encoding="utf-8")
        stamp = path.stat().st_mtime
    except OSError:
        return None
    try:
        claim = json.loads(text)
        if isinstance(claim, dict):
            return claim
    except ValueError:
        pass
    return {"ticket": number, "holder": "", "branch": "", "taken": stamp, "seen": stamp}


def _write(where: Path, claim: Dict[str, Any], replace: bool) -> bool:
    """Put the claim in place. A new one only if no claim is there (False when one is); a replacement always."""
    where.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=str(where), prefix=".claim-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(claim, out, sort_keys=True)
        target = _file(where, int(claim["ticket"]))
        if replace:
            os.replace(temp, str(target))
            return True
        try:
            os.link(temp, str(target))  # fails when the file exists: the atomic part
        except FileExistsError:
            return False
        return True
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def take(where: PathLike, number: int, holder: PathLike, branch: str, now: Optional[float] = None,
         take_over: bool = False) -> Optional[Dict[str, Any]]:
    """Claim the ticket for `holder`. Returns the claim it replaced (a stale or abandoned one), else None.
    Raises Held when another folder holds it."""
    where, now = Path(where), time.time() if now is None else now
    me = str(Path(holder).resolve())
    claim = {"ticket": number, "holder": me, "branch": branch, "taken": now, "seen": now}
    for _ in range(3):
        if _write(where, claim, replace=False):
            return None
        old = read(where, number)
        if old is None:
            continue  # released in between: try again
        if old.get("holder") == me:
            old.update(seen=now, branch=branch or old.get("branch", ""))
            _write(where, old, replace=True)
            return None
        gone = bool(old.get("holder")) and not Path(str(old["holder"])).exists()
        stale = now - float(old.get("seen") or 0) >= STALE
        if not (gone or (stale and take_over)):
            raise Held(old, stale, now)
        _write(where, claim, replace=True)
        if (read(where, number) or {}).get("holder") != me:  # another session took it over at the same moment
            raise Held(read(where, number) or old, False, now)
        return old
    raise Held(read(where, number) or {"ticket": number}, False, now)


def release(where: PathLike, number: int, holder: Optional[PathLike] = None) -> Optional[Dict[str, Any]]:
    """Free the ticket; the claim it removed, or None. With `holder`, only a claim that folder holds."""
    old = read(where, number)
    if old is None or (holder is not None and old.get("holder") != str(Path(holder).resolve())):
        return None
    try:
        os.remove(str(_file(Path(where), number)))
    except OSError:
        return None
    return old


def all_claims(where: PathLike) -> List[Dict[str, Any]]:
    """Every claim, in ticket order."""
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
                found.append(claim)
    return sorted(found, key=lambda c: int(c.get("ticket") or 0))


def seen(where: PathLike, holder: PathLike, now: Optional[float] = None) -> List[int]:
    """Mark the claims `holder` holds as seen now; their ticket numbers."""
    now, me = time.time() if now is None else now, str(Path(holder).resolve())
    done = []
    for claim in all_claims(where):
        if claim.get("holder") == me:
            claim["seen"] = now
            try:
                _write(Path(where), claim, replace=True)
                done.append(int(claim["ticket"]))
            except OSError:
                pass
    return done


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    free = sub.add_parser("release", help="free a ticket, whoever holds it")
    free.add_argument("--issue", type=int, required=True)
    sub.add_parser("list", help="every claim, as JSON")
    args = parser.parse_args(argv)
    try:
        where = claims_dir()
    except RuntimeError as exc:
        print("claims: %s" % exc, file=sys.stderr)
        return 2
    if args.action == "list":
        print(json.dumps({"claims": all_claims(where)}, indent=2, sort_keys=True))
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
