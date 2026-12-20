#!/usr/bin/env python3
"""The findings a PR's latest review asks to fix, for the address-review command.

    review_findings.py --pr N

It refuses, on stderr with exit 1, a PR that is merged, closed or from a fork, and one whose
latest verdict is not a request for changes: an approve, a stop (the Captain decides), or no
review at all. A verdict is the code reviewer's marker (`<!-- code-review:verdict verdict=... -->`)
or, from a person, GitHub's own "changes requested" state.

Otherwise it prints JSON: the PR's number, branch, base and head commit, the review's link,
commit and verdict, `fix` (its blockers and majors, each with severity, file, line, claim, why,
failure and fix), `left` (its minors and nits) and, for a person's review, its whole `text`.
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

MARKER = re.compile(r"<!--\s*code-review:verdict\s+([^>]*?)\s*-->")
FINDING = re.compile(r"^\*\*(blocker|major|minor)\*\*\s+`([^`]+?)(?::(\d+))?`\s+[\u2014-]+\s+(.*)$")
FIELD = re.compile(r"^-\s+(Why|Failure|Fix):\s*(.*)$")
NITS = re.compile(r"^Nits \(optional, never blocking\):\s*(.*)$")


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


def verdict(review: Dict[str, Any]) -> Optional[str]:
    """request-changes, approve or stop from the code reviewer's marker; changes-requested or approved from a
    person; None for a comment that gives no verdict."""
    found = MARKER.findall(review.get("body") or "")
    if found:
        return dict(part.split("=", 1) for part in found[-1].split() if "=" in part).get("verdict")
    return {"CHANGES_REQUESTED": "changes-requested", "APPROVED": "approved"}.get(review.get("state"))


def findings(body: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for line in body.splitlines():
        line = line.strip()
        head, field, nits = FINDING.match(line), FIELD.match(line), NITS.match(line)
        if head:
            out.append({"severity": head.group(1), "file": head.group(2),
                        "line": int(head.group(3)) if head.group(3) else None, "claim": head.group(4).strip()})
        elif field and out:
            out[-1][field.group(1).lower()] = field.group(2).strip()
        elif nits:
            out += [{"severity": "nit", "claim": part.strip()} for part in nits.group(1).split(";") if part.strip()]
    return out


def latest(reviews: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    given = [r for r in reviews if verdict(r)]
    return max(given, key=lambda r: r.get("submitted_at") or "") if given else None


def scope(pr: Dict[str, Any], reviews: List[Dict[str, Any]]) -> Dict[str, Any]:
    if pr["state"] != "OPEN":
        raise Refused("PR #%d is %s" % (pr["number"], pr["state"].lower()))
    if pr.get("isCrossRepository"):
        raise Refused("PR #%d is from a fork: its branch can't be pushed to from here" % pr["number"])
    review = latest(reviews)
    if review is None:
        raise Refused("PR #%d has no review that asks for changes" % pr["number"])
    given = verdict(review)
    if given == "stop":
        raise Refused("PR #%d's review stopped after its fourth round: the Captain decides what happens next"
                      % pr["number"])
    if given not in ("request-changes", "changes-requested"):
        raise Refused("PR #%d's latest review is an approve: no review that asks for changes is open" % pr["number"])
    found = findings(review.get("body") or "") if given == "request-changes" else []
    out = {"pr": pr["number"], "url": pr.get("url"), "branch": pr["headRefName"], "base": pr["baseRefName"],
           "head": pr["headRefOid"],
           "review": {"url": review.get("html_url"), "commit": review.get("commit_id"), "verdict": given},
           "fix": [f for f in found if f["severity"] in ("blocker", "major")],
           "left": [f for f in found if f["severity"] in ("minor", "nit")]}
    if given == "changes-requested":
        out["text"] = review.get("body") or ""
    if review.get("commit_id") and review["commit_id"] != pr["headRefOid"]:
        out["note"] = ("the review is of an older commit (%s) than the head (%s): some findings may be fixed already"
                       % (review["commit_id"][:7], pr["headRefOid"][:7]))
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
