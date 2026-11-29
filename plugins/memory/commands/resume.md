---
description: Resume memory - start its database again and wait until it answers.
model: haiku
allowed_tools: Bash(python:*)
---

Resume memory {{ARGS}}

Run `python "{{PLUGIN_ROOT}}/skills/memory-keeping/scripts/setup_db.py" --resume` with a
timeout of 3 minutes and report its lines as they are. Exit 1: report the reason
and stop. Never remove a container, volume or config file, and never print the
connection string.
