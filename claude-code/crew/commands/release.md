---
description: Release a ticket's claim, so another session can start it — for a session that is gone or a claim left behind.
argument-hint: <#N>
model: claude-sonnet-5-5
effort: low
allowed-tools: Bash(python ${CLAUDE_PLUGIN_ROOT}/skills/ticket-claims/scripts/claims.py *) Read
---

Release the claim on $ARGUMENTS

Follow the `ticket-claims` skill:

1. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/ticket-claims/scripts/claims.py release --issue <N>` from the repository.
2. Exit 0: report what it printed: whose claim it was and its branch, or that the ticket was not claimed.
   Exit 2: say why, in its words, and stop.
3. Say that the session in that folder, if it is still open, no longer holds the ticket: another session can
   now start it with `/developer:start #N`.

Release only the ticket the Captain named. Never delete a claim file by hand.
