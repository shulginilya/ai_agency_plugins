---
description: Pause memory - stop its database and keep every memory.
model: haiku
allowed-tools: Bash(python:*)
---

Pause memory $ARGUMENTS

Run `python "${CLAUDE_PLUGIN_ROOT}/skills/memory-keeping/scripts/setup_db.py" --pause` and
report its lines as they are. Exit 1: report the reason and stop. Never remove a
container, volume or config file, and never print the connection string.
