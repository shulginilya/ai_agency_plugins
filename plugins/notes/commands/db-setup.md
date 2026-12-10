---
description: Keep this project's notes in Postgres - the connection string in the project's .env, the driver, the tables. Safe to run again.
argument_hint: "[--connect]"
model: sonnet
allowed_tools: Bash(python:*) Read
---

Set up notes in Postgres: {{ARGS}}

Run `python "{{PLUGIN_ROOT}}/skills/note-keeping/scripts/notes.py" db-setup {{ARGS}}` from the
project's directory, with a timeout of 10 minutes: the first run installs the Postgres driver.

- When it stops because it needs the connection string, or with `--connect`: do not run it again
  yourself. The string is asked for at a hidden prompt, which needs the user's own terminal: tell
  the user to run `! python "{{PLUGIN_ROOT}}/skills/note-keeping/scripts/notes.py" db-setup {{ARGS}}`,
  and that the string looks like `postgresql://user:password@host/database` (on Neon, the one the
  console shows under Connect).
- When it stops because the project's `.env` already names a database that was never set up on this
  machine: tell the user the host it names and ask whether that is their database. Only on a yes run it
  again with `--trust`; otherwise offer `--connect`. Never add `--trust` on your own.
- When it stops because git tracks `.env`: report it as it is. Nothing was written.
- Exit 0: report what changed: the `.env` file (created or updated, readable by the user only),
  `.gitignore`, the driver, the tables, and the project now trusted on this machine. Or report that
  nothing changed. Report every warning as it is.
- Exit 1 or 2: report the message as it is and stop. Never delete a table, a row or the `.env` file
  to get past it, and never run `sudo`: give the user the command to run.

Never ask the user to paste the connection string into the conversation, and never read, print or
copy the `.env` file: it holds the database password.
