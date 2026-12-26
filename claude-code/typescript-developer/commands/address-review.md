---
description: Work through a PR's latest review that asks for changes — fix each blocker and major test-first on the PR's branch, run the checks, push, and move the card back to In review.
argument-hint: "<PR number> [also: minors, when the Captain asks for them]"
model: claude-opus-5-5
effort: medium
allowed-tools: Bash(git:*) Bash(gh:*) Bash(python:*) Read Edit Write Grep Glob
---

Address the review of PR $ARGUMENTS

Follow the `ship-change` skill's Address a review section:

1. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/ship-change/scripts/review_findings.py --pr <N>`. Exit 1: say why, in its
   words, and stop: the PR is merged, closed or from a fork, its review stopped, or no review asks for
   changes. Exit 2: say why
   and stop.
2. The working tree must have no uncommitted changes to tracked files; otherwise stop and say so. Note the
   default branch: `base=$(gh repo view --json defaultBranchRef -q .defaultBranchRef.name)`. Check out the
   PR's branch it printed (`git checkout <branch> && git pull --ff-only`; when another worktree has it, git
   refuses: work in that worktree instead), and confirm `git rev-parse HEAD`
   is its `head`.
3. Fix each finding in `fix` (the blockers and majors of every review that asks for changes, the code
   reviewer's and the TypeScript Code Reviewer's alike), one at a time, with the `test-driven-development`
   skill: a test that fails for the reason the finding gives, then the smallest change that passes it. A
   person's review in `reviews` comes with its `text`: take each change it asks for the same way. Leave the `left`
   findings (minors and nits) alone unless the Captain asked for them. A finding you can't reproduce, or
   whose fix is a decision, is not fixed: say why.
4. Run the repository's checks (`/verify`). All must pass.
5. Commit, naming the review's findings, and push with `git push`. Never force-push.
6. Move each ticket the PR closes back to In review:
   `python ${CLAUDE_PLUGIN_ROOT}/skills/ticket-management/scripts/board.py move --project <B> --issue <I> --status "In review"`.
7. Leave the branch only in the main folder. A linked worktree (several sessions at once) stays on the
   PR's branch, clean, because the main folder has the default branch:
   `if [ "$(git rev-parse --path-format=absolute --git-dir)" = "$(git rev-parse --path-format=absolute --git-common-dir)" ]; then git checkout "$base" && git pull --ff-only; fi`.
8. Report the commit pushed, where each card is, and each finding as fixed (with its test) or not fixed (with
   why). The review runs again on the new head; this command never reviews its own fix.
