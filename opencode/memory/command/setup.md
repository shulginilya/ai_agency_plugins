---
description: Set up persistent memory - the driver, your Neon (Postgres) connection string, the tables. Safe to run again.
model: sonnet
---

Set up memory: $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/setup_db.py"` with a timeout of 10
minutes: the first run installs the Postgres driver.

- With `--connect`, or when it stops because it needs the connection string: do not run it again
  yourself. The string is asked for at a hidden prompt, which needs the user's own terminal: tell
  the user to run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/setup_db.py" --connect`
  in a terminal outside Claude Code (or `! python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/memory-keeping/scripts/setup_db.py" --connect`
  in Claude Code, where that can prompt), adding `--plugins-dir "<folder>"` when its message names one, and that
  the string is the one the Neon console shows under Connect (`postgresql://...`). Setup saves it as
  `AI_AGENCY_MEMORY_URI` in the `.env` at the ai_agency_plugins root, which every plugin reads whatever
  project is open; that repository already lists `.env` in `.gitignore` and the key, with no value, in
  `.env.example`. The project you are working in gets no env files.
- Exit 0: report what it changed, or that nothing changed. When something
  changed, tell the user to restart the session (or run `/reload-plugins`).
- Exit 1: report the message as it is and stop. Never delete a table or the
  config file to get past it, and never run `sudo`: give the user the command
  to run.

Never ask the user to paste the connection string into the conversation, and never read, print or
copy `.env` or the config file: they hold the database password.

Those two commands are the only routes to give: never invent another. A user who would rather
write the line themselves copies `.env.example` to `.env` at the ai_agency_plugins root and fills in
`AI_AGENCY_MEMORY_URI=postgresql://...`,
which always wins, then runs `/memory:setup` again.

Never suggest creating,
replacing or overwriting a Claude settings file (`~/.claude/settings.json` or a project's), and
never edit a settings file yourself: it holds the user's hooks, permissions and plugins, and a file
that looks empty rarely is.
