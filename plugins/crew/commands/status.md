---
description: Show who works on which ticket — every claim with its title, column, folder, branch and last seen, stale ones marked, and ticket worktrees no claim holds. Changes nothing.
argument_hint: ""
model: claude-sonnet-5-5
effort: low
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/ticket-claims/scripts/claims.py *) Read
---

Show who works on which ticket: {{ARGS}}

Follow the `ticket-claims` skill:

1. Run `python {{PLUGIN_ROOT}}/skills/ticket-claims/scripts/claims.py status` from the repository.
2. Exit 0: give the table as it printed it: each claimed ticket with its title, column, the folder that holds
   it (that session's worktree), its branch and when it was last seen, with stale claims and claims whose folder is gone marked, then the
   ticket worktrees no claim holds. A `?` means GitHub could not say. Exit 2: say why, in its words, and stop.
3. Only when a claim is stale or its folder gone (no session works there), or a worktree is unclaimed, say in one line what the Captain can do: free a
   ticket with `/crew:release #N`, or remove a worktree with `git worktree remove <folder>`.

It changes nothing: never release a claim, move a card or remove a worktree from this command.
