---
description: Set up persistent memory - the driver, your Neon (Postgres) connection string, the tables. Safe to run again.
model: sonnet
---

Set up memory: $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/memory/skills/memory-keeping/scripts/setup_db.py"` with a timeout of 10
minutes: the first run installs the Postgres driver.

- With `--connect`, or when it stops because it needs the connection string: do not run it again
  yourself. The string is asked for at a hidden prompt, which needs the user's own terminal: tell
  the user to run `! python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/memory/skills/memory-keeping/scripts/setup_db.py" $ARGUMENTS`,
  and that the string is the one the Neon console shows under Connect (`postgresql://...`).
- Exit 0: report what it changed, or that nothing changed. When something
  changed, tell the user to restart the session (or run `/reload-plugins`).
- Exit 1: report the message as it is and stop. Never delete a table or the
  config file to get past it, and never run `sudo`: give the user the command
  to run.

Never ask the user to paste the connection string into the conversation, and never read, print or
copy the config file: it holds the database password.
