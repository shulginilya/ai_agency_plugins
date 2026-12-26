---
description: Start a ticket — check it is open and in Ready or In progress, create its branch from the up-to-date default branch, and move its card to In progress.
argument-hint: <#N> [board number, when the ticket is on several]
model: claude-sonnet-5-5
effort: low
allowed-tools: Bash(git:*) Bash(gh:*) Bash(python:*) Read
---

Start ticket $ARGUMENTS

Follow the `ship-change` skill's Start section:

1. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/ship-change/scripts/start_ticket.py --issue <N>`, adding `--project <B>` when a
   board was named, and `--worktree` when the Captain asks for the ticket in its own worktree (several sessions
   at once). In a linked worktree, such as one herdr made, it works there without `--worktree`.
2. Exit 0: report what it printed: the branch, the claim, where the card is now, the epic's card when the
   ticket is part of an epic (moved to In progress one column at a time, or why it could not be) and, with `--worktree`, the worktree's
   folder and its `herdr worktree open` line. Work on the ticket continues in that folder.
3. Exit 1: it changed nothing. Say why, in its words, and stop. A ticket claimed by another folder is
   another session's work: say which folder and when it was last seen. Add `--take-over` only when the
   Captain asks for it, and only for a claim start called stale. Uncommitted changes are someone's work:
   never stash, reset or discard them to get past it; ask the Captain. A ticket that is not ready goes
   through refinement first.
4. Exit 2: say why and stop.

Never create the branch by hand, never from another ticket's branch, and never move a card past In progress.
