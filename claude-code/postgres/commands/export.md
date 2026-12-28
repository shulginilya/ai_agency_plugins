---
description: Export a crew, with every role, member, skill and agent it uses, or one member, role, skill or agent, to a JSON file you can share.
argument-hint: <crew|member|role|skill|agent> <name> [file]
model: sonnet
allowed-tools: Bash(python:*)
---

Registry export: $ARGUMENTS

Without a type and a name, ask the user for them and stop (the agency's own crews are `crew default` and
`crew typescript`).
Otherwise run `python "${CLAUDE_PLUGIN_ROOT}/skills/registry/scripts/transfer.py" export <type> <name> [file]`
from the current project directory, each as one quoted argument. Without a file name it writes
`<type>-<name>.json` there.

- Exit 0: report the line it printed: the file, and how many records it holds.
- Exit 1: report its message as it is and stop. Never delete, move or overwrite a file that already
  exists: ask for another name. When it says a record looks like it holds a secret, do not open the
  record to show it, and do not change it unless the user asks.

The script reads the connection string from `.env` itself. Do not open, print or copy `.env` or the
config file yourself: the password would end up in the conversation.
