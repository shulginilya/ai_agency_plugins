---
description: List this project's memories as a table - id, type, scope, owner, date, title. Changes nothing.
argument-hint: "[--archived | --all] [--agent A]"
model: haiku
allowed-tools: Bash(python:*)
---

List memories $ARGUMENTS

Run `python "${CLAUDE_PLUGIN_ROOT}/skills/memory-keeping/scripts/memory.py" list $ARGUMENTS` from the
project directory and show its output as it is. It lists the active memories; `--archived`
lists the archived ones with the day each is due for deletion, `--all` both. Add `--agent A`
only when the user named a role.

- Exit 0: show the table. To read one memory in full, run `get <id>`; to change one, use the
  other `/memory:*` commands.
- Any other exit: report the message as it is and stop.

Never print the connection string.
