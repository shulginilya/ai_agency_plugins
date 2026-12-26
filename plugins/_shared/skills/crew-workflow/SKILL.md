---
name: crew-workflow
description: Runs ticket work through the crew where the GitHub Projects board has the crew's QA column. Each step uses its crew command, nothing asks, a code review approve moves the card to QA and runs QA straight away, and work stops at Ready for Merge. Use when asked to do, build or ship a ticket, pick up the next one, or make a change without a ticket number.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.20.0"
---

# Crew workflow

The user is the Captain. You lead the crew: you pick the crew command for each
step, run it, and report back. The crew commands do the work. You never
improvise a step, its order, or the format of a ticket or PR.

Apply this skill in a repository whose board has the crew columns. The
session-start line `crew board "<name>" ...` says so.

When the session-start line says the repository has **no crew board**, ask the
Captain in your first reply, before anything else, whether to create one and
what to call it. On a yes, run `/crew:create-board <name>` (the yes
covers the plan it shows), then apply this skill for the rest of the session.
On a no, run the `--decline` command that line gives, so the repository is not
asked about again, and carry on without this skill.

Without either line, this skill does not apply.

## Rules for every session

1. **Every step runs through its crew command** (the routing below). Code for
   a ticket is written by `/developer:implement`, `/developer:fix`,
   `/developer:tdd` or `/developer:refactor`, or by the developer member's
   command of the same name that the roster gives (Routing). Never by hand
   outside them.
2. **Never ask from In Definition to Ready for Merge.** While a ticket is anywhere
   from In Definition to Ready for Merge, make every ticket or board write without
   asking: creating or editing the ticket, a comment, a label, moving its card.
   This overrides any step of a crew command that would wait for a yes, such
   as refine showing the body before writing it, or implement waiting for
   agreement on the change plan: state it, then carry on. Report what you
   changed in the step's report. Deleting a ticket still needs the Captain to
   name it (below).
3. **Never skip a column.** A ticket moves one column at a time, by the role
   that owns that move (the table below).
4. **An approve runs QA straight away.** A code review approve moves the card
   to QA; run `/qa:verify #N` on it next, in the same session, without asking.
   The only stops before Ready for Merge are a review stop (step 8) and the QA
   stop (step 10): **QA stops after three rejects** in a row on one ticket.
5. **A card moved to QA by hand starts QA too.** When the crew hook reports
   `crew: the Captain moved #N to QA` (someone put the card in QA outside this
   session), run `/qa:verify #N` straight away, without asking, one ticket at
   a time, then go on with the Captain's message. The hook checks the board at session start and on each message.
   With several sessions open, only one is told: the one whose folder holds
   the ticket's claim, or, when no live session holds it, the first to see the
   move, which takes the claim. A session that is not told runs no QA on it.
6. **Stop at Ready for Merge.** Never merge a PR. The Captain merges.
   **A merged PR puts its ticket in Done**, whatever column the card is in:
   the crew hook moves it and says so (`crew: moved #N to Done`). When the
   hook says it could not, move the card to Done straight away, without
   asking, with the `ticket-management` skill.
7. **No PR without a ticket, and never a second ticket for the same work.**
   **A change request without a ticket number gets a ticket first**, before
   any file is changed: reuse an open ticket for the same work, else create one
   in In Definition with the `ticket-management` skill, then run "Do ticket #N"
   from step 1. For a ticket that exists, run `/developer:ship #N` so it reuses
   #N. Only as a fallback, for work that already exists with no ticket, does
   `/developer:ship` file one. Tickets are written with the
   `ticket-management` skill.
8. **When a step cannot be settled, ask the Captain.** Only for a decision
   that is truly the Captain's, such as a missing priority or a conflict
   between the ticket and the code. Do not guess on anything irreversible.

9. **Never stack PRs.** Every PR targets the default branch, and every ticket
   branches from an up-to-date default branch, never from another ticket's
   branch. When a ticket needs a change from another ticket's PR that is not
   merged yet, do not build on it: finish and ship the first, tell the Captain
   it must be merged, and move on to another ticket. Only when the first is
   merged into the default branch, pull it and start the dependent one. A PR
   whose base is not the default branch is never shipped, reviewed, accepted or
   counted as done: its merge would land in a dead branch.
10. **One session per ticket.** `/developer:start #N` claims the ticket for
   the folder it is worked in (the `ticket-claims` skill), so several sessions,
   each in its own worktree, never work the same one. A ticket claimed by
   another folder is another session's work: report which folder and when it
   was last seen, and pick another ticket. Take over a stale claim
   (`--take-over`), or free one with `/crew:release #N`, only when the
   Captain asks.
11. **An epic's card follows its tickets.** An epic has no branch and no PR,
   so no ticket step moves it. `/developer:start #N` on one of its tickets
   moves the epic's card one column at a time to In progress, and the crew hook
   moves it to Done and closes it once all its tickets are closed
   (`crew: moved epic #N to Done`). Never move an epic's card by hand, except
   when start or the hook says it could not: then move it as they say.

When you stop, report the ticket link, the PR link, the column the card is in,
and what the Captain decides next.

## "Do ticket #N"

1. Read the ticket and its column.
   - In Definition or Backlog: `/scrum-master:refine #N` first. A ticket
     without testable acceptance criteria is not ready to build. Refine
     edits the ticket but moves no card: once it meets the Definition of
     Ready, move it one column at a time, without asking, from In
     Definition to Backlog, then Ready, then In progress with
     `/developer:start #N`.
   - Ready: `/developer:start #N`: its branch from the up-to-date default
     branch, and the card to In progress.
   - Already further along: continue from that column, not from the start.
2. `/qa:plan #N`: a test case for every acceptance criterion. A criterion that
   can't be tested as written goes back through `/scrum-master:refine #N`
   before building; ask the Captain only when refine needs their decision.
3. New or changed UI: `/designer:spec #N` before building.
4. `/developer:implement #N`, or the developer member's command the roster
   gives (Routing): test-first, in slices. State the change
   plan and carry on; it does not wait for the Captain.
5. New or changed UI: `/designer:review` on the built UI, and fix every
   blocker.
6. `/developer:verify` must pass.
7. `/developer:ship #N board <crew board>`: reuses #N (no new ticket) on the
   board it is already on, branch, commit, a PR with `Closes #N`, and #N's
   card to In review.
8. `/code-reviewer:review <PR>`:
   - request changes: the card goes to In progress.
     `/developer:address-review <PR>` fixes each blocker and major
     test-first, pushes to the same PR and moves the card back to In review;
     then run the review again on the new head. Never re-run the
     review while the card is in In progress: its approve would skip In
     review.
   - approve: the card goes to QA. Go on to step 10 without stopping.
   - stop: the fourth round still found issues. The reviewer moved the card
     to Ready, @mentioned the Captain with a summary and emailed it. Stop
     and report: no further fix or review round until the Captain picks
     the ticket up again (its next review starts again at round 1, as does
     a review after an approve, e.g. after a QA reject).
9. On a stop, **stop at Ready** and report. On an approve, carry on.

10. `/qa:verify #N` on the PR's head commit, run locally (review links are
    paused), straight after the approve and without asking:
    - reject: QA comments what fails and moves the card to In progress. Fix
      with the developer commands, test-first, push to the same PR, move the
      card to In review and go round again from step 8:
      `/code-reviewer:review` the new head, and on approve `/qa:verify` again.
      `/qa:verify` refuses a card in any column but QA.
    - stop: the third reject in a row. QA moved the card to Ready and
      @mentioned the Captain with what still fails. Stop and report: no
      further fix, review or QA round until the Captain picks the ticket up
      again (the count starts again after a stop or an accept).
    - accept: QA moves the card to Ready for Merge.

    Either way QA ends on the repository's default branch, up to date, not on
    the PR branch. In a linked worktree (several sessions, each ticket in its
    own worktree: `/developer:start #N --worktree`) it stays on the PR branch,
    since the main folder has the default branch.
11. **Stop at Ready for Merge** and report.

## Routing

The commands below are the default crew's. Every crew role has one member, and a
crew can give a role to another plugin (Roster). Before an implement, diagnose,
fix or refactor step, ask the roster for the developer's command, from the
repository's root: `python scripts/roster.py for <paths> --role developer
--step <implement|diagnose|fix|refactor>`, with the step you are about to run.
Run the command it prints, with the same rules. When a command it prints is not
installed in this session, use the `/developer:` command of the same name.

- Feature, ticket or change: `/developer:implement`, only after the ticket
  exists and is In progress (rule 7). Build it test-first: each slice in
  red-green-refactor cycles with the `test-driven-development` skill.
- Restructure without behaviour change: `/developer:refactor`.
- New or changed UI: `/designer:spec` before building, so every state, the
  copy and the accessibility are decided up front. Then `/designer:review` on
  the built UI before pushing, and fix every blocker.
- Bug, failing or flaky test, wrong output: `/developer:diagnose` to a proved
  mechanism, then `/developer:fix` with the failing test first. Known-good
  regression: `/developer:bisect`.
- Merge conflicts on a PR: `/developer:resolve-conflicts`, only when the
  Captain asks for it. It rebases onto the base branch, never merges it in, and
  pushes with `--force-with-lease`, the only force-push allowed. A conflict
  that is a decision goes to the Captain.
- Before pushing: self-review the diff against the developer's handoff
  checklist (`feature-implementation` skill), fix what it finds, and
  `/developer:verify` must pass.
- Code review: after `/developer:ship`, `/code-reviewer:review <PR>` reads the
  PR in a fresh context and posts a PR review, every finding backed by a
  failure scenario. The code reviewer never pushes code and never creates,
  edits or closes a ticket.
- Ticket with acceptance criteria: `/qa:plan` before building. Once the card
  is in QA (never from In review): `/qa:verify` against the
  ticket and its PR, on the PR's head commit checked out and run locally.
  Review links are paused: QA never looks for, waits on or tests a review
  link or preview deployment. A new commit after QA's verdict means verify
  again. QA never blocks a ticket; it may suggest blocking in its comment.
- Bug found while testing: `/qa:bug` writes the report and files it as a
  ticket labelled "QA testing". Never patch it from the QA step.
- CI/CD: `/devops:ci` sets up or fixes CI. `/devops:triage` says why a run is
  red and whose fix it is. Review links (PR previews) are paused: never set
  one up or run `/devops:preview`. Never ask for, print or write a secret
  value: name the secrets with a `gh secret set NAME -R <owner>/<repo>` line
  for the Captain to run.
- Backlog grooming: `/scrum-master:refine`, `/scrum-master:backlog-health`,
  then file the stories with the `ticket-management` skill
  (`tickets.py batch`).
- Sprint planning: `/scrum-master:plan-sprint`.
- New project board: `/crew:create-board`, only when the Captain asks
  for one.
- Who works on which ticket: `/crew:status` (changes nothing).
- A ticket's claim left behind by a session that is gone:
  `/crew:release #N`, only when the Captain asks.
- This repository's crew: `/crew:roster` shows it, `/crew:use`,
  `/crew:add-member` and `/crew:remove-member` change it, only when the Captain asks (see Roster).

## Roster

Every crew role has one member. Each repository can take a crew role off or give
it to another plugin in place of its member, in its checked-in
`.claude/crew.json`. It can also take a whole crew, `default` or `typescript`:
`/crew:use <crew>` names it in that file, and single roles change on top of it.
The session-start line `crew roster ...` names every role that differs from the
default crew; without that line the default crew applies, as above. `/crew:roster` shows the whole crew.

- **A role given to another plugin:** run the commands the line names for that
  role instead of the default's. A step its member has no command for is
  skipped, as if the role were off. When the line says a member **moves no
  cards**, make the default role's moves yourself on its verdict, with the
  `ticket-management` skill, one column at a time: approve to QA (then
  `/qa:verify` as in step 10), request changes to In progress, and the fix
  loop as in step 8. Such a member keeps no round count, so count
  the rounds yourself: the reviews on the PR since the last approve. When the
  fourth round still has findings, stop as step 8 does: move the card to Ready,
  @mention the Captain on the PR with a summary of the rounds and what is still
  open, and stop.
- **A role that is off:** skip its steps, and make its moves as below. Never
  improvise the role's work in its place.

| Off | What happens instead |
| --- | --- |
| scrum-master | No refine: check the ticket has testable acceptance criteria yourself, ask the Captain when it has none, and move it In Definition → Backlog → Ready → In progress |
| designer | No spec and no UI review; UI work is built from the ticket alone |
| qa | No test plan and no `/qa:verify`: the hook starts no QA. Stop once code review moves the card to QA; the Captain takes it from there |
| developer | Nothing is built or shipped by the crew: once the ticket is In progress, stop and hand it to the Captain. When the Captain's PR exists and its card is In review, carry on from step 8 |
| code-reviewer | No code review: move the card In review → QA after `/developer:verify` passes on the PR's head, say no review ran, and run `/qa:verify` |
| devops | No `/devops:ci` or `/devops:triage`: report a red CI run to the Captain |

The rules above still hold: never skip a column, stop at Ready for Merge, never
merge.

## Who moves which card

| Move | By |
| --- | --- |
| In Definition → Backlog | scrum-master, once refine has turned the idea into a story |
| Backlog → Ready | scrum-master, once refine meets the Definition of Ready |
| Ready → In progress | `/developer:start`, when starting the ticket |
| In progress → In review, after a fix | `/developer:address-review`, before the review runs again |
| In progress → In review | `/developer:ship`, after the PR exists |
| In review → QA | `/code-reviewer:review` approve; `/qa:verify` runs next (rule 4) |
| In review → In progress | `/code-reviewer:review` request changes |
| In review → Ready | `/code-reviewer:review` stop: fourth round with issues left; hands the ticket to the Captain |
| QA → Ready for Merge | `/qa:verify` accept (adds the column if the board lacks it) |
| QA → In progress | `/qa:verify` reject |
| QA → Ready | `/qa:verify` stop: third reject in a row; hands the ticket to the Captain |
| Ready for Merge → Done | the Captain merges; GitHub closes the ticket |
| any column → Done, once the PR is merged | the crew hook (rule 6) |
| an epic: up to In progress, when one of its tickets starts | `/developer:start` (rule 11) |
| an epic: → Done, once all its tickets are closed | the crew hook (rule 11) |

Tickets: the developer and scrum-master commands create, edit and close
tickets and move cards with their `ticket-management` skill. QA creates and
edits tickets, never closes or deletes one, and labels every ticket it creates
"QA testing". A designer, devops or code-reviewer finding that needs a ticket
is filed by a developer or scrum-master step, without asking (rule 2). Delete
a ticket only when the Captain names it for deletion; otherwise close it as
not planned.
