---
name: ship-change
description: Ships a finished, verified change for review — files a GitHub issue on the board the user picks (or reuses the existing ticket the work is for), creates and checks out a branch named after it, commits, pushes, opens a pull request that closes the issue, and moves the card to the review column, confirming it stays there. Also starts a ticket (its branch from the up-to-date default branch, its card to In progress) and works through a review that asks for changes. Use when asked to ship, open a PR, raise a ticket and a PR, push this for review, put the work up for review, move a ticket to In review, start a ticket, or address a review's findings.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.8.0"
---

# Ship a change

The change is done. This skill is the paperwork that gets it reviewed: a ticket
that says why, a branch and a PR that say what, and a board card that says
where it stands. Every step writes to GitHub, so each one is checked before the
next.

The ticket and board steps use the `ticket-management` skill, which ships in
this plugin too. Its scripts are in `../ticket-management/scripts/`:

```bash
python ../ticket-management/scripts/board.py boards                       # open boards, most used first
python ../ticket-management/scripts/tickets.py create --title T --body-file F --project N
python ../ticket-management/scripts/board.py where  --issue I             # existing ticket: the boards it is on, and its column
python ../ticket-management/scripts/board.py add    --project N --issue I # existing ticket on no board: put it on the chosen one
python ../ticket-management/scripts/board.py branch --issue I             # <number>-<type>-<slug>
python ../ticket-management/scripts/board.py move   --project N --issue I # to "In review", and confirm it held
python scripts/ship_check.py --expected-branch NAME                          # refuse a stacked or misnamed branch before the PR
python scripts/start_ticket.py --issue N [--worktree] [--take-over] [--project B]  # start a ticket: its branch and its card
python scripts/review_findings.py --pr N                                    # what the latest review asks to fix
```

Below, `board.py` and `tickets.py` mean those two scripts.

## 0. Before anything is written

- **The change must be finished.** Its checks pass (`/verify`) and the diff was
  self-reviewed. If not, say what is missing and stop. Shipping unverified work
  only moves the failure to the reviewer.
- **Know exactly what is in it.** Read `git status` and `git diff`. List the
  files that belong to this change. Anything unrelated stays out of the commit
  and gets mentioned in the report.
- **No secrets.** No `.env`, keys, tokens or credentials in the diff. If one
  is there, stop and say so.
- **A delivery contract wins.** If a brief or project mode decides how work
  reaches the remote (for example a crew brief), follow it. Do only
  the steps it allows and report the rest as not done.

## 1. Pick the board — ask

**For an existing ticket (§2), its board comes first.** Run
`board.py where --issue I`:

- on one board: use that board, and don't ask;
- on several: use the one the request names, else ask among those boards only;
- on none: ask, as below.

Never move or add an existing ticket on a board it isn't on while it sits on
another: its card there would be left behind in its old column.

Otherwise run `board.py boards` and ask the user which board, recommending the one recent
issues use most. Skip the question only when the user already named the board,
in this request or earlier in the conversation, or a delivery contract names it.
Say which board you are using and why. Never guess: a ticket on the wrong board
is invisible to the people who should see it.

## 2. File the ticket — or reuse the one the work is for

**An existing ticket.** When the request or the notes name the issue the work
is for (`#42`, "ship ticket 42", or a branch already named `42-...` by
`board.py branch`), reuse it. Never file a second ticket for the same work:
the PR would close the duplicate and leave the real ticket behind.

- `gh issue view 42 --json number,title,state,url`: it must exist and be open.
  If it is closed or missing, say so and stop.
- On no board (§1): `board.py add --project N --issue 42` puts it on the
  chosen one.
- Skip the rest of this section. Steps 3 to 5 use #42 as `I`.

**A new ticket**, when no existing one is named:


The issue is written for someone who has not seen this conversation:

```
Title:  <type>(<scope>): <outcome>        conventional-commit style, as the repo uses
Body:   ## Problem   — what is wrong or missing today, concretely
        ## Proposal  — the approach, in a few bullets
        ## Acceptance criteria — checkboxes, each one testable
```

Write the body to a file and run
`tickets.py create --title ... --body-file ... --project N`, which creates the
issue and puts it on the board in one step.

## 3. Branch, commit, push

- **Branch:** `board.py branch --issue I`. If you are on the default branch, run
  `git checkout -b <name>`. Uncommitted work comes along. If you are already on
  a feature branch for this work, keep it and say so.
- **Check the branch:** `python scripts/ship_check.py --expected-branch <the
  name board.py branch gave>`. It refuses (exit 1, reasons on stderr) a branch
  that is the default branch, is not named as `board.py branch` names it for the
  ticket, or descends from another branch not merged into the default branch.
  Then open no PR: say why, in its words, and stop. A ticket that needs a
  change from another ticket's unmerged PR is not stacked: ship the first,
  let the Captain merge it, then branch from the up-to-date default branch.
- **Commit** only the files listed in step 0: `git add <paths>`, never
  `git add -A`. The message follows the repo's convention, explains why in the
  body, and ends with `Closes #I`.
- **Push:** `git push -u origin HEAD`. Never force-push, and never push to the
  default branch. The one exception is the `merge-conflict-resolution` skill's
  leased push after a rebase the user asked for.

## 4. Open the PR

Read the default branch with `gh repo view --json defaultBranchRef -q .defaultBranchRef.name`
and pass it as `--base`. Never a feature branch, whatever branch you are on.

`gh pr create --base <default branch> --title <issue title> --body-file ... --assignee @me`,
with this body:

```
Closes #I

## What changed     — per file or area, the change and its reason
## Why              — anything a reviewer would otherwise ask
## Checks           — what was run and its result; what was NOT run, and why
```

**The assignee is the user, always.** `@me` is the GitHub account `gh` is
logged in as, which is the user's. Assign no one else, not a reviewer, a
crewmate or someone the ticket mentions, unless the user explicitly asks for
that person on this PR. If `--assignee` fails, the PR still exists: add the
user with `echo '{"assignees":["<login>"]}' | gh api -X POST repos/<owner>/<repo>/issues/<PR>/assignees --input -`
(`-f 'assignees[]=…'` is silently ignored by older `gh`)
and report it if that fails too.

Do not merge it and do not approve it. Review is the point. If the PR
conflicts with its base, report that and offer to resolve it, but don't
start: resolving conflicts (the `merge-conflict-resolution` skill) needs the
user's go-ahead.

## 5. Move the card — after the PR exists

`board.py move --project N --issue I` (the default column is `In review`; pass
`--status` for another name).

Order matters. Linking a PR to an issue triggers the board's
"Pull request linked to issue" workflow. It moves the card to In progress
asynchronously, seconds later, and undoes any earlier move to review. So
`move` sets the column only after the PR exists, re-reads it several times, and
sets it again if an automation moved it. It exits 1 if the column will not
hold. Report that failure; do not claim the card is in review.

## Start a ticket

`/start #N` runs `scripts/start_ticket.py --issue N`. It changes nothing when the tree has
uncommitted changes to tracked files, the ticket is not open, or its card is not in Ready or In
progress (or is on several boards and `--project` names none). Otherwise it brings the default
branch up to date, creates the ticket's branch from it (or checks out that branch when it exists and
is built on no other ticket's unmerged branch), and moves a Ready card to In progress. Never stash or
discard someone's changes to get past it.

**Epics.** When the ticket is a sub-issue of an epic whose card on the same board is before In
progress, start moves the epic's card there too, one column at a time. When that move fails, start
still succeeds and says so: move the epic with the `ticket-management` skill.

**Claims.** start takes the ticket's claim for the folder it is worked in (the `ticket-claims`
skill), so no other session can start it, and refuses a ticket another folder holds. `--take-over`
takes a claim no session has touched for 30 minutes, only when the Captain asks.

**Several tickets at once.** Git lets a branch be checked out in one folder only, so each session
works its ticket in its own git worktree, and the main folder keeps the default branch:

- `start_ticket.py --issue N --worktree` makes `../<main folder>-<N>` on the ticket's branch (or
  reuses it) and prints the `herdr worktree open --path` line that opens it. The folder it runs in is
  left as it is, a linked worktree included.
- In a linked worktree (one herdr or `git worktree add` made), `start_ticket.py --issue N` creates
  the branch there from the remote's default branch, without checking out the default branch.
- A step that ends back on the default branch does so only in the main folder:
  `if [ "$(git rev-parse --path-format=absolute --git-dir)" = "$(git rev-parse --path-format=absolute --git-common-dir)" ]; then git checkout "$base" && git pull --ff-only; fi`. In a linked worktree it stays on
  the ticket's branch, clean.
- Once the PR is merged, the crew hook names the ticket's worktree and the `git worktree remove`
  line for it; close the session working in it first.

## Address a review

`/address-review <PR>` runs `scripts/review_findings.py --pr N`. It refuses a merged, closed or
forked PR, and one whose latest verdict is not a request for changes: an approve, a stop (the Captain
decides) or none. Otherwise it gives the review's blockers and majors to fix and its minors and nits,
left alone unless the Captain asks. Each fix is test-first, on the PR's branch, then the checks run,
the commit is pushed (never force-pushed), each closing ticket's card goes back to In review, and the
session ends on the up-to-date default branch in the main folder, or on the PR's branch in a linked
worktree. The review then runs again; this never reviews itself.

## Reporting

```
Ticket:  <issue URL> (filed now, or existing) — on <board>, column <column as last read>
Branch:  <name>, checked out locally, pushed
PR:      <PR URL>
Assignee: <login>
Checks:  <what ran before shipping>; Not run: <...>
Left out: <uncommitted files not part of this change, or "nothing">
```

The PR link goes on its own line. It is what the user asked for.
