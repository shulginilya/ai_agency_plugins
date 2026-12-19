---
description: Export the memories you can see to a new JSON file, as a copy to keep.
argument-hint: <file> [--agent A]
model: haiku
allowed-tools: Bash(python:*)
---

Memory export $ARGUMENTS

Without a file name, ask the user for one and stop. Otherwise run
`python "${CLAUDE_PLUGIN_ROOT}/skills/memory-keeping/scripts/memory.py" export <file>`
from the project directory, with the user's file name as one quoted argument and
`--agent A` only when the user named a role.

- Exit 0: report the line it printed, and any warning as it is: it says others
  may be able to read the file. The file holds memory text: say not to commit or
  share it without reading it.
- Any other exit: report the message as it is and stop. Never delete or move an
  existing file to get past it: ask for another name.

Never print the connection string or the file's contents.
