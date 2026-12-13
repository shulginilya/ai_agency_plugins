---
name: postgres-connection
description: Connects this machine to the agency's Postgres (Neon) database for every plugin that keeps data there - finds the connection string, installs the Postgres driver once, asks for the string at a hidden prompt in the user's own terminal, tests the login and saves it readable by the user only, and keeps TLS required and passwords out of every message. Use when a plugin's setup needs the database connection, when setup says no connection string or no driver was found, or when the user asks which database or connection string the plugins use.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Postgres connection

One connection for every plugin that keeps data in the agency's Postgres database, such as memory
and the registry. Each plugin has its own copy of this skill, so none of them needs another plugin
installed. Each plugin still makes its own tables.

## Where the string comes from

The first match wins:

1. `AI_AGENCY_PG_URI`
2. `AI_AGENCY_MEMORY_URI`: the name memory used first, still honoured
3. `~/.config/ai-agency/postgres.json`: where setup saves it, readable by the user only
4. `~/.config/ai-agency/memory.json`: where memory saved it before; read only, never moved

The driver is installed once into `~/.local/share/ai-agency/postgres/venv`. Memory's older
`~/.local/share/ai-agency/memory/venv` is still found.

## Set up

```bash
python scripts/pg_setup.py            # the driver, then test or ask for the string
python scripts/pg_setup.py --connect  # ask for a new string even when one is saved
```

- Exit 0: report what it printed.
- Exit 1 because it needs the string: the string is asked for at a hidden prompt, which needs the
  user's own terminal. Give the user the command it printed, to run in a terminal outside Claude
  Code (or with `!` in Claude Code). Do not run it again yourself.

## Rules

- Never ask the user to paste the connection string into the conversation. Never read, print or
  copy `postgres.json` or `memory.json`: they hold the database password.
- Never suggest creating, replacing or editing a Claude settings file to set the string. The
  prompt above is the only route to give.
- Every message goes through `pgconfig.redact(text, connection)`. Every connection goes through
  `pgconfig.connection(uri)`, which keeps TLS required for any host off this machine. No plugin
  keeps its own copy of either: a test enforces it.

## For plugin authors

List `postgres-connection` in `shared_skills`. Your scripts find it beside your own skill once
built, and in `plugins/_shared/skills/` in the repository; memory's `memconfig._borrow()` shows
how. Then:

```python
pgconfig.uri()                 # the string, or None
pgconfig.connection(uri)       # hardened, or ConfigError
pgconfig.add_driver_path()     # then: import psycopg
pgconfig.redact(text, uri)     # before anything is shown
```

When the string or the driver is missing, point the user at your plugin's own setup command,
which runs `pg_setup.py` first.
