---
name: acceptance-testing
description: Verifies a built change — a branch or a PR, checked out at its head commit and run locally (review links are paused), re-testing when a new commit lands — against the ticket's acceptance criteria, case by case with evidence, after the repository's own checks pass. Gives accept or reject by fixed rules, comments on the ticket, and moves it to Ready for Merge (adding that column if the board lacks it) or back to In progress; the third reject in a row stops into Ready for the Captain. Use when asked to QA, test, verify or sign off a change, check a PR against its ticket, or decide whether work is done.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.9.0"
---

# Acceptance testing

The question is not "does the code look right" but "does it do what the
ticket promised, for the user, including when things go wrong". The verdict
comes from the evidence, by rules, so it can't be talked into a pass.

```bash
python ../test-planning/scripts/criteria.py --issue 42       # what was promised
python scripts/review_link.py --issue 42 --pr 43 --local     # the card's column, and test / retest / up-to-date
python scripts/qa_report.py results.json --commit SHA > verdict.md   # exit 0 only on accept
gh issue comment 42 --body-file verdict.md
python ../ticket-management/scripts/board.py move --project N --issue 42 \
    --status "Ready for Merge" --create-column --after QA    # on accept; on reject: --status "In progress"
```

**Pick up only tickets in the QA column.** A card reaches QA when the code
review approves it, and QA verifies it straight away, without waiting for
anyone. `review_link.py` lists the card's column on every board. In In review
it is waiting for code review. Say where it is and stop: verifying it early
tests code nobody has approved yet.

**Accept only a PR into the default branch.** Run `pr_base.py --pr PR` first.
A PR whose base is another branch (a stacked PR) would merge into a dead
branch and never reach the default one. Exit 3 (`base is not <default>`)
means no accept and no reject: post no verdict, leave the card where it is,
say the PR must be retargeted to the default branch, and stop.

## 1. Know what you're testing

- **The ticket:** run `criteria.py`. If there's no test plan yet, write one
  first with the `test-planning` skill.
- **The change:** the branch or PR (`gh pr view N`, `gh pr diff N --stat`).
  Read the diff only to find what it touches, so you can add regression
  cases nearby. Don't let the code's intent tell you what the result should
  be. The criteria decide that.
- **The build:** the exact commit you test (`git rev-parse --short HEAD`).
  Record it, because a verdict on the wrong commit is worthless.
- **Review links are paused.** Test the PR's head commit locally. Never
  look for, wait on or test a review link or a preview deployment, even when
  the ticket or the PR has one: it is not part of the workflow for now.
- **What to do:** run `review_link.py --issue N --pr PR --local` (or
  `--commit SHA` instead of `--pr`). It ignores links and decides on the
  commit alone. Its `action` says what to do:
  - `test`: no QA verdict yet. Check out the PR (`gh pr checkout PR`; if another worktree has its
    branch, git refuses: say which, from `git worktree list`, and stop: QA runs there),
    confirm `git rev-parse HEAD` is its head commit, and test it.
  - `retest`: the last verdict tested another commit. Run every case again
    on the new one. A re-test is a full test; a fix can break what passed
    before.
  - `up-to-date`: you already gave a verdict on this commit. Say so, and
    stop. Nothing has changed to test.

Before any checkout, keep the working copy's own changes safe: they are
someone's work, not QA's. Note where you start: the branch, or the commit
on a detached HEAD, where `git branch --show-current` prints nothing
(`start=$(git branch --show-current); [ -n "$start" ] || start=$(git rev-parse HEAD)`).
If
`git status --porcelain --untracked-files=no` prints anything,
`git stash push -m "qa #N: from $start"` and say so; step 5 deals with it. If
you stop at any point after stashing (the checkout fails, the head commit
doesn't match), go back with `git checkout "$start" && git stash pop` before
you stop, and if that fails, report the stash and its branch.

## 2. Gate on the repository's own checks

Run `/developer:verify`, or the checks the repo declares. If they fail, the
verdict is **reject**, with the failing check as the reason. Don't test
features on top of a red build.

## 3. Execute every case

Run the app locally from the commit under test, the way the README says, and work through the plan. For each
case record `status` (pass, fail, unchecked or skipped) and `evidence`: the
command and output, a screenshot path, a response, a log line.

- **unchecked** means you couldn't make the check: the environment is missing,
  the app won't start locally, the data can't be created. Say why in `note`.
- Don't fix anything you find, even a one-liner. Record it as a failure and
  write it up with the `bug-reporting` skill. QA that patches what it tests
  is no longer testing.
- Spend about 15 minutes exploring beyond the plan: what a hurried or
  confused user would do. Record anything real as an `exploratory` case
  under the closest criterion.

For the most important flow, hand the criteria and the running build to the
`acceptance-checker` subagent. It judges each criterion without having seen
the implementation, so it catches what the plan's author and the developer
both assumed.

## 4. Record results and get the verdict

Write `results.json` in the shape `qa_report.py` documents: the criteria, and
every case with its `ac`, `kind`, `status`, `evidence`, `steps` and `note`.
Then run `qa_report.py --commit <sha> --rejects K --captain LOGIN`, with `K` the
earlier rejects `review_link.py` printed (since the last accept or stop) and
`LOGIN` the PR's first assignee, else the repository's owner. There are two
verdicts, and a stop:

| Verdict | When | The ticket moves to |
| --- | --- | --- |
| **accept** | every criterion has a passing case with evidence, on the commit under test, and nothing failed | **Ready for Merge** |
| **reject** | anything else: a failure, a criterion with no case, or one that couldn't be checked | **In progress** |
| **stop** | a reject that is the third in a row on this ticket | **Ready**; the comment opens with `@<captain>` |

Nobody approves between code review and QA, so a fix and a reject could loop
for ever. The stop ends the loop the way review round 4 does: the crew stops
working on the ticket until the Captain picks it up again.

A pass with no evidence is counted as not run. QA never blocks a ticket. When
a criterion couldn't be checked, the verdict is reject and the comment lists
it under "Suggest blocking", with why. Blocking is the Captain's call.

## 5. Comment, then move the ticket

`qa_report.py` prints the ticket comment: the verdict, the commit
tested, what fails and how to see it, any blocking suggestion, and a
`<!-- qa:verdict ... -->` marker that `review_link.py` reads next time to know
what was already tested. Post it on the ticket with `gh issue comment N
--body-file`, then move the card on every board `review_link.py` listed:

- **accept**: `board.py move --project N --issue N --status "Ready for Merge"
  --create-column --after QA`. If the board has no Ready for Merge column, this
  adds it after QA and proves no other card changed column. Do it without
  asking, and say in the report that you added it.
- **reject**: `board.py move --project N --issue N --status "In progress"`.
  The comment has to say exactly what fails, so the developer can start from
  it without asking.
- **stop**: `board.py move --project N --issue N --status "Ready"
  --create-column --after "Backlog"`. No further fix, review or QA round
  until the Captain picks the ticket up again.

Never move a ticket to Ready for Merge on anything less than an accept.

Then, on accept, reject and stop alike, leave the PR branch: check out the
repository's default branch and bring it up to date, so the next step never
starts on the branch QA tested. Look the branch up, never assume `main`:

In a linked worktree (several sessions at once, each ticket in its own), stay on the PR's branch
instead: the main folder has the default branch, and git lets only one folder have it.

```bash
base=$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)
git restore .                     # only what the test run changed: the tree was clean, or stashed, before
if [ "$(git rev-parse --path-format=absolute --git-dir)" = "$(git rev-parse --path-format=absolute --git-common-dir)" ]; then git checkout "$base" && git pull --ff-only; fi
git branch --show-current         # in the main folder, must print $base
```

If step 1 stashed, the changes belong to the branch you started on:

- started on `$base`: `git stash pop`, so they are back where they were;
- started on another branch: leave the stash where it is, never pop it onto
  `$base`, and report it: its name (`qa #N: from <start>`), the branch it
  came from, and the line that restores it,
  `git checkout <start> && git stash pop`.

Write `results.json` and `verdict.md` outside the working tree (or delete
them) so they don't follow you onto it. If the switch, the pull or the stash
pop fails (an untracked file in the way, a diverged local branch, a
conflict), don't force it and never drop the stash: say in the report which
branch you are on, what is still stashed, and why.

## 6. Report

Give the report `qa_report.py` prints, plus:

- the commit tested, and how (local run, test data used),
- the comment's link, and the column each board's card is now in,
- the branch the working copy is back on (the default branch, or the PR's in a linked worktree), and any
  stash QA left, with the branch it came from and how to restore it,
- one bug ticket per failure, filed by QA with the `bug-reporting` skill and
  labelled **QA testing**, with each ticket's link,
- anything the criteria never covered but a user will hit, as proposed new
  criteria.

On **accept**, say so plainly. On **reject**, the change isn't done: name
exactly what would turn it into an accept.
