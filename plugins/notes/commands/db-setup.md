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
- Exit 0: report what changed: the `.env` file (created or updated, readable by the user only),
  `.gitignore`, the driver, the tables. Or report that nothing changed. Report every warning as it is,
  especially a `.env` that git already tracks.
- Exit 1 or 2: report the message as it is and stop. Never delete a table, a row or the `.env` file
  to get past it, and never run `sudo`: give the user the command to run.

Never ask the user to paste the connection string into the conversation, and never read, print or
copy the `.env` file: it holds the database password.
