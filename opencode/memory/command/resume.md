---
description: Resume memory - start its database again and wait until it answers.
model: haiku
---

Resume memory $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/memory/skills/memory-keeping/scripts/setup_db.py" --resume` with a
timeout of 3 minutes and report its lines as they are. Exit 1: report the reason
and stop. Never remove a container, volume or config file, and never print the
connection string.
