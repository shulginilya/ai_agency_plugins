---
description: Resume memory on this machine after a pause.
model: haiku
allowed_tools: Bash(python:*)
---

Resume memory {{ARGS}}

Run `python "{{PLUGIN_ROOT}}/skills/memory-keeping/scripts/setup_db.py" --resume` and report its
lines as they are. When it changed something, tell the user to restart the session (or run
`/reload-plugins`). Exit 1: report the reason and stop. Never print the connection string.
