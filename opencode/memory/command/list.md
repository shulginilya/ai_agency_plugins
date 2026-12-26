---
description: List this project's memories as a table - id, type, scope, owner, date, title. Changes nothing.
model: haiku
---

List memories $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/memory.py" list $ARGUMENTS` from the
project directory and show its output as it is. It lists the active memories; `--archived`
lists the archived ones with the day each is due for deletion, `--all` both. Add `--agent A`
only when the user named a role.

- Exit 0: show the table. To read one memory in full, run `get <id>`; to change one, use the
  other `/memory:*` commands.
- Any other exit: report the message as it is and stop.

Never print the connection string.
