---
description: Review a TypeScript change (React, Node.js or both) — the current branch, a base ref or a pull request (PR link or number) — with the TypeScript Code Reviewer, and report findings with an approve or request-changes verdict; --post also posts it on the PR and keeps the crew's rules - no PR off the default branch, review rounds with a stop on the fourth, and the card moves (approve to In approval or QA with skip_approval, request changes to In progress, a stop to Ready).
argument_hint: "[PR link | PR number | base ref; nothing for the current branch] [--post] [--no-move] [--round R]"
model: claude-opus-5-5
effort: high
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/review-rounds/scripts/pr_scope.py *) Bash(python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/repo_guard.py *) Bash(python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/ts_scope.py *) Bash(python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/review_report.py *) Bash(git status --porcelain) Bash(git branch --show-current) Bash(git rev-parse *) Bash(git merge-base *) Bash(git ls-files *) Bash(gh pr view *) Bash(gh repo view *) Bash(gh api user --jq .login) Read Grep Glob Write
---

Review: {{ARGS}}

Follow the `typescript-review` skill:

1. Pick the target:
   - nothing: the current branch against the default branch, uncommitted and untracked changes included.
   - a base ref (`origin/develop`, a commit): the current branch against that ref.
   - a PR link (`https://github.com/<owner>/<repo>/pull/<N>`, a trailing `/files` or `#...` allowed) or a PR number.
     Take the number from the link. If its host or `<owner>/<repo>` differs from `gh repo view --json url` (compared ignoring case),
     say the PR is in another repository than this checkout and stop: nothing is checked out. Treat any other URL
     (an issue, a commit, a branch page) as not a base ref: say so and stop.
     With `--post`, first run `python {{PLUGIN_ROOT}}/skills/review-rounds/scripts/pr_scope.py --pr <N> --marker typescript-review`.
     Exit 3 ("base is not <default>": the PR does not target the default branch): say so, post no review,
     move no card, and stop. `closed` or `up-to-date` (this head already has your verdict): say so and stop.
     Note its `round R of 4; captain @LOGIN` line, a `--round R` you were given replacing its round, and
     each closing ticket's boards and the column its approve goes to.
     Then `gh pr view <N> --json number,url,state,headRefOid,baseRefName,isCrossRepository,author`.
     Closed or merged: say so and stop. The PR is **trusted** only when `isCrossRepository` is false and
     `author.login` is the current user (`gh api user --jq .login`), or the user said it is trusted. Note the branch you are on (`git branch --show-current`, else `git rev-parse HEAD`).
     If `git status --porcelain` shows changes, stop and say so: never check out over uncommitted
     work. Otherwise `git fetch origin <baseRefName>`, `gh pr checkout <N>`, confirm `git rev-parse HEAD`
     is `headRefOid`, and use `origin/<baseRefName>` as the base.
   `--post` only applies to a PR number or link; without one, say it was ignored.
2. First record the repository's state:
   `python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/repo_guard.py snapshot`.
   It prints `snapshot: <state.json>`, in a new temporary folder outside the repository.
   Then run `python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/ts_scope.py --base <base>`. "nothing to review":
   list all changed paths (`git merge-base <base> HEAD`, then `git diff --name-only <that commit>`,
   plus `git ls-files --others --exclude-standard`). If they include a `Dockerfile`, compose file or `.dockerignore`
   of a Node app, review those in the skill's *Node.js best practices only* mode, write that report to `<review.md>`, beside the snapshot, yourself
   (`review_report.py` needs the full passes), and continue at step 6. Otherwise say so and stop (after
   returning to your branch).
3. Run the checks it printed (install first if it says so). For a PR that is not trusted, ask before
   installing or running anything, naming the author and whether it comes from a fork: install and the
   repo's scripts run the PR's code on this machine. Without a yes, record each check as `not run`.
   A red check is a blocker finding.
   Then check advisories as the skill's section 2b says, when it applies: the audit is not pre-approved.
4. Read every changed file in full and the users of anything whose contract changed. Run the types,
   correctness and tests passes always, react and node when the scope lists them. Never read a file the
   scope tags `symlink`: report the link and its target instead. Give each pass to a
   `typescript-reviewer` subagent run, except on a small change (a few files, under about 200 changed lines):
   run the passes yourself, one after another, as the skill's section 4 says. A subagent run gets the pass name, the changed files and tags, the strictness
   and the escape hatches; give the node pass the base ref and all changed paths too
   (`git merge-base <base> HEAD`, then `git diff --name-only <that commit>`,
   plus `git ls-files --others --exclude-standard`), since
   `references/node-best-practices.md` reads lockfiles and Dockerfiles the scope leaves out.
   The react pass applies `references/accessibility.md` too. Never fix what you find.
5. Write `findings.json` beside the snapshot, outside the repository, and run
   `python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/review_report.py <findings.json> --commit <sha>`.
   With `--post`, add `--round <R> --captain <LOGIN>` from step 1, `--no-move` when you were given it, and
   `--skip-approval` when pr_scope shows every closing ticket's approve as `QA`. Round 4 or later with any
   blocker, major or minor left means stop (exit 3); otherwise any blocker or major means request changes,
   and anything else approve.
   Save what it prints as `<review.md>`, beside it, with the Write tool; no `>`, which asks for permission.
   On request changes or a stop the script also saves the verdict and findings to `~/Documents/code_reviews/` (its stderr names the file).
6. With a PR number or link and `--post`: `gh pr review <N> --comment --body-file <review.md>`. Otherwise post nothing
   and move no card. After posting, on the verdict `review_report.py` gave (a report you wrote yourself in step 2
   carries none: move no card), unless you were given `--no-move` (another reviewer reads the same commit, and
   the session that asked makes the one move on both verdicts), move each closing ticket's card on every board
   pr_scope listed:
   - stop: `python {{PLUGIN_ROOT}}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> --status "Ready" --create-column --after "Backlog"`
     (even with `skip_approval`). The report already @mentions the Captain with the summary. Also email the
     Captain that summary when an email connector (Gmail) is available: to `git config user.email`, subject
     `Review stopped: PR #<N> (#<I>) after <R> rounds`, with the PR link and the open findings. No further
     fix or review round on this PR; carry on with steps 7 and 8.
   - request changes: `python {{PLUGIN_ROOT}}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> --status "In progress"`.
   - approve, to the column pr_scope printed for that ticket: In approval, for the Captain's own code review,
     `python {{PLUGIN_ROOT}}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> --status "In approval" --create-column --after "In review"`;
     or, when it is labelled `skip_approval`, QA:
     `python {{PLUGIN_ROOT}}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> --status "QA" --create-column --after "In approval"`.
   Never edit, commit or push code, and never create, edit or close a ticket.
7. If you recorded the state in step 2, compare it:
   `python {{PLUGIN_ROOT}}/skills/typescript-review/scripts/repo_guard.py check <state.json>`.
   Exit 1 lists what changed: name every line in your report and never revert or delete any of it yourself.
   Exit 2: say it could not be compared.
   Then, after a PR checkout, return to the branch you started on (`git checkout <branch>`).
8. Report the verdict, the target and commit reviewed, the passes run, each check and its result, whether the repository is unchanged, the
   review's link if posted, and the findings, most severe first. With `--post`, also the round and where each
   card is now. On request changes, say what would turn it into an approve. On a stop, open with
   `STOPPED after <R> rounds`, say whether the email went out, and list what the Captain has to decide.
