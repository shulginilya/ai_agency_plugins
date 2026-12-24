---
name: review-rounds
description: Scopes a pull request for a crew code review - refuses a PR whose base is not the default branch, says whether this reviewer already gave a verdict on its head (review, re-review or up-to-date), counts the review round from the reviewer's own verdict markers so the fourth round with issues left can stop, and lists the tickets it closes with their boards and the column an approve moves each to. Use when a code reviewer reviews or re-reviews a PR in the crew.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Review rounds

One script, shared by the crew's code reviewers so each keeps the same rules:

```bash
python scripts/pr_scope.py --pr 43                                # code-reviewer's verdicts
python scripts/pr_scope.py --pr 43 --marker typescript-review     # typescript-code-reviewer's
python scripts/pr_scope.py --pr 43 --json
```

- **No stacked PRs.** A PR whose base is not the default branch exits 3 with
  `base is not <default>`: post no review and move no card.
- **One verdict per head.** `up-to-date` means this reviewer already reviewed the
  head commit; `re-review` means a new head, reviewed in full; `closed` means
  there is nothing to review.
- **Rounds.** `round R of 4; captain @LOGIN`: 1 plus the reviewer's
  request-changes verdicts since its last approve or stop. Give both to the
  reviewer's `review_report.py` (`--round`, `--captain`); on round 4 with any
  blocker, major or minor left it stops and hands the ticket to the Captain.
- **Moves.** Each closing ticket, its boards and the column an approve moves
  it to: In approval, or QA when it is labelled `skip_approval`.

A verdict is the marker the reviewer's `review_report.py` ends its body with:
`<!-- code-review:verdict ... -->` or `<!-- typescript-review:verdict ... -->`.
`--marker` picks whose verdicts count, so two reviewers on one PR each keep
their own rounds. Exit status: 0 done, 1 gh failed, 2 bad input, 3 the base is
not the default branch.
