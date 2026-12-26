---
description: Pause memory on this machine - nothing is read or written, and every memory stays in the database.
model: haiku
---

Pause memory $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/setup_db.py" --pause` and report its
lines as they are. Exit 1: report the reason and stop. Never delete a table, the saved
connection string or the config file, and never print the connection string.
