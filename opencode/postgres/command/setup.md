---
description: Set up the PostgreSQL layer - its own Postgres driver, your Neon connection string and the registry tables. Safe to run again.
model: sonnet
---

Set up the PostgreSQL layer: $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/postgres/skills/postgres-layer/scripts/pg_setup.py" $ARGUMENTS` with a timeout of 10
minutes: the first run installs the Postgres driver.

Follow the `postgres-layer` skill:

- Exit 0: report what it printed, then create the registry tables (the `registry` skill) with
  `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/postgres/skills/postgres-layer/scripts/pgmigrate.py" --schema registry --migrations "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/postgres/skills/registry/migrations"`
  and report what that printed: the files it applied, or that the registry is up to date. If it
  says "Not done", report its message as it is and stop.
- When it stops because it needs the connection string, do not run it again yourself. The string
  is asked for at a hidden prompt, which needs the user's own terminal. Tell the user to run
  `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/postgres/skills/postgres-layer/scripts/pg_setup.py" $ARGUMENTS` in a terminal outside
  Claude Code (or `! python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/postgres/skills/postgres-layer/scripts/pg_setup.py" $ARGUMENTS` in
  Claude Code, where that can prompt), adding `--plugins-dir "<folder>"` when the message names one,
  and that the string is the one the Neon console shows under Connect (`postgresql://...`). They can
  instead copy `.env.example` to `.env` in the ai_agency_plugins folder, make it readable by them
  only (`chmod 600 .env`), and set `AI_AGENCY_PG_URI` there themselves. Either way, tell them to run
  `/postgres:setup` again afterwards: that run finds the string and creates the registry tables.
- Any other exit 1: report the message as it is and stop.

The scripts read the connection string from `.env` themselves. Do not open, print or copy `.env` or
the config file yourself, and never ask the user to paste the string here: the password would end up in
the conversation. Those commands and their own `.env` are the only routes to give: never suggest creating
or editing a Claude settings file.
