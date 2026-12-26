#!/usr/bin/env python3
"""The findings a PR's latest review asks to fix, for the address-review command.

    review_findings.py --pr N

A verdict is a code reviewer's marker (`<!-- code-review:verdict verdict=... -->`, or the
TypeScript Code Reviewer's `typescript-review:verdict`) or, from a person, GitHub's own "changes
requested" or "approved" state. The round is the commit the latest verdict was given on; each
reviewer's latest verdict on it counts. It refuses, on stderr with exit 1, a PR that is merged,
closed or from a fork, and one whose round has a stop (the Captain decides), no request for
changes, or no verdict at all.

Otherwise it prints JSON: the PR's number, branch, base and head commit, `reviews` (each review
that asks for changes: by, link, commit, verdict and, for a person's, its whole `text`), `fix`
(their blockers and majors, each with severity, file, line, claim, why, failure, fix and by) and
`left` (their minors and nits).
`note` says when the review is of an older commit than the head. Exit 2: it could not run.

Standard library plus gh.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional

MARKER = re.compile(r"<!--\s*(code-review|typescript-review):verdict\s+([^>]*?)\s*-->")
FINDING = re.compile(r"^\*\*(blocker|major|minor)\*\*(?:\s+\(([\w-]+)\))?\s+`([^`]+?)(?::(\d+))?`\s+[\u2014-]+\s+(.*)$")
FIELD = re.compile(r"^-\s+(Why|Failure|Fix):\s*(.*)$")
FIELDS = ("why", "failure", "fix")
NITS = re.compile(r"^Nits \(optional, never blocking\):\s*(.*)$")
ASKING = ("request-changes", "changes-requested")


class Refused(Exception):
    pass


def gh(*args: str) -> Any:
    try:
        done = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise RuntimeError("gh is not installed")
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout).strip())
    return json.loads(done.stdout)


def pull(number: int) -> Dict[str, Any]:
    return gh("pr", "view", str(number), "--json",
              "number,state,isCrossRepository,headRefName,headRefOid,baseRefName,url")


def reviews_of(number: int) -> List[Dict[str, Any]]:
    pages = gh("api", "--paginate", "--slurp", "repos/{owner}/{repo}/pulls/%d/reviews" % number)
    return [review for page in pages for review in page]


def reviewer(review: Dict[str, Any]) -> str:
    """Who gave the review: code-review or typescript-review for a reviewer's marker, else the person's login."""
    found = MARKER.findall(review.get("body") or "")
    return found[-1][0] if found else (review.get("user") or {}).get("login") or "someone"


def verdict(review: Dict[str, Any]) -> Optional[str]:
    """request-changes, approve or stop from a code reviewer's marker; changes-requested or approved from a
    person; None for a comment that gives no verdict."""
    found = MARKER.findall(review.get("body") or "")
    if found:
        return dict(part.split("=", 1) for part in found[-1][1].split() if "=" in part).get("verdict")
    return {"CHANGES_REQUESTED": "changes-requested", "APPROVED": "approved"}.get(review.get("state"))


def findings(body: str) -> List[Dict[str, Any]]:
    """The findings of a reviewer's body. A claim or field runs on, blank lines included, until the next header,
    field label, nit line or marker. A field label counts only in its order (Why, Failure, Fix): an earlier label
    inside a value is text."""
    out: List[Dict[str, Any]] = []
    field, blanks = None, 0
    for raw in body.splitlines():
        line = raw.strip()
        head, named, nits = FINDING.match(line), FIELD.match(line), NITS.match(line)
        if head:
            out.append({"severity": head.group(1), "file": head.group(3),
                        "line": int(head.group(4)) if head.group(4) else None, "claim": head.group(5).strip()})
            field = "claim"
        elif nits:
            out += [{"severity": "nit", "claim": part.strip()}
                    for part in re.split(r";\s+(?=`)", nits.group(1)) if part.strip()]
            field = None
        elif line.startswith("<!--"):
            field = None
        elif named and field and (field == "claim" or FIELDS.index(named.group(1).lower()) > FIELDS.index(field)):
            field = named.group(1).lower()
            out[-1][field] = named.group(2).strip()
        elif not line:
            blanks += 1
            continue
        elif field:
            out[-1][field] += "\n" * (blanks + 1) + line
        blanks = 0
    return out


def current(reviews: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Each reviewer's latest verdict on the commit the latest verdict was given on: one round of review."""
    given = sorted((r for r in reviews if verdict(r)), key=lambda r: r.get("submitted_at") or "")
    if not given:
        return []
    commit = given[-1].get("commit_id")
    last: Dict[str, Dict[str, Any]] = {}
    for review in given:
        if review.get("commit_id") == commit:
            last[reviewer(review)] = review
    return sorted(last.values(), key=lambda r: r.get("submitted_at") or "")


def scope(pr: Dict[str, Any], reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    if pr["state"] != "OPEN":
        raise Refused("PR #%d is %s" % (pr["number"], pr["state"].lower()))
    if pr.get("isCrossRepository"):
        raise Refused("PR #%d is from a fork: its branch can't be pushed to from here" % pr["number"])
    latest = current(reviews)
    if not latest:
        raise Refused("PR #%d has no review that asks for changes" % pr["number"])
    if any(verdict(r) == "stop" for r in latest):
        raise Refused("PR #%d's review stopped after its fourth round: the Captain decides what happens next"
                      % pr["number"])
    asking = [r for r in latest if verdict(r) in ASKING]
    if not asking:
        raise Refused("PR #%d's latest review is an approve: no review that asks for changes is open" % pr["number"])
    out: Dict[str, Any] = {"pr": pr["number"], "url": pr.get("url"), "branch": pr["headRefName"],
                           "base": pr["baseRefName"], "head": pr["headRefOid"], "reviews": [], "fix": [], "left": []}
    for review in asking:
        by, given = reviewer(review), verdict(review)
        entry = {"by": by, "url": review.get("html_url"), "commit": review.get("commit_id"), "verdict": given}
        if given == "changes-requested":
            entry["text"] = review.get("body") or ""
        out["reviews"].append(entry)
        for found in (findings(review.get("body") or "") if given == "request-changes" else []):
            found["by"] = by
            out["fix" if found["severity"] in ("blocker", "major") else "left"].append(found)
    commit = asking[-1].get("commit_id")
    if commit and commit != pr["headRefOid"]:
        out["note"] = ("the review is of an older commit (%s) than the head (%s): some findings may be fixed already"
                       % (commit[:7], pr["headRefOid"][:7]))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pr", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        data = scope(pull(args.pr), reviews_of(args.pr))
    except Refused as exc:
        print("address-review: %s. Nothing to do." % exc, file=sys.stderr)
        return 1
    except (RuntimeError, ValueError, KeyError) as exc:
        print("address-review: could not read PR #%d: %s" % (args.pr, exc), file=sys.stderr)
        return 2
    print(json.dumps(data, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
