---
description: Resume memory on this machine after a pause.
model: haiku
---

Resume memory $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/setup_db.py" --resume` and report its
lines as they are. When it changed something, tell the user to restart the session (or run
`/reload-plugins`). Exit 1: report the reason and stop. Never print the connection string.
