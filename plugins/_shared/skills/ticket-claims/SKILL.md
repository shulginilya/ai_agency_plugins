---
name: ticket-claims
description: Keeps two sessions off the same ticket - each ticket a session works on is claimed by the folder it is worked in, with a lock file in the repository's shared git folder that every worktree sees; start takes the claim, the crew hook keeps it fresh and frees it once the ticket's PR is merged, and a claim left for 30 minutes can be taken over on request. Use when a ticket is started, when start says a ticket is claimed by another folder, or when asked to release a ticket's claim.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.3.0"
---

# Ticket claims

Several sessions can work several tickets at once, each in its own worktree. A claim makes sure
they never work the same one.

```bash
python scripts/claims.py release --issue N   # free a ticket, whoever holds it; says whose it was
python scripts/claims.py list                # every claim, as JSON
python scripts/claims.py status              # who works on what: a table, stale claims and gone folders marked, then the
                                             # ticket worktrees no claim holds; changes nothing
```

## How a claim works

- **One file per ticket:** `<git common dir>/crew-claims/<N>.json`. Every worktree of the
  repository shares the git common dir, so every session sees the same claims. Every change to a
  claim happens under the ticket's lock, a folder only one session can make at a time: of several
  sessions taking a ticket at the same moment, exactly one gets it.
- **The holder is a folder:** the worktree the ticket is worked in, one session per folder. A
  folder's own claim never stops it, and a folder can hold several.
- **It records** the ticket, the holder folder, the branch, when it was taken and when it was last
  seen.

## Who does what

- **`start #N` takes it** after its checks and before it changes anything, and gives it back when
  it then refuses. When another folder holds it, start changes nothing and names that folder and
  when it was last seen.
- **The crew hook keeps it fresh:** on every prompt it marks the claims of the session's folder as
  seen.
- **Stale after 30 minutes without a sign of life.** `start #N --take-over` takes a stale claim and
  says whose it was. Pass it only when the Captain asks: the other session may still be there.
- **A claim whose folder is gone is free:** start takes it and says whose it was.
- **Decides who runs QA:** when the Captain moves a card to QA, the crew hook tells only the
  session whose folder holds the ticket's claim, once per move. With no live claim, the first
  session to see the move takes it and is told.
- **Released** by the crew hook once the ticket's PR is merged, whoever moved its card to Done, and
  by hand with `/crew:release #N`.

Never delete a claim file by hand, and never take over a claim the Captain didn't ask you to.
