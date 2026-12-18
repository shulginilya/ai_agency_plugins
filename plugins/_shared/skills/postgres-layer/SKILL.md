---
name: postgres-layer
description: A PostgreSQL layer any plugin can use to keep data in the agency's Neon database - finds the connection string, installs its own Postgres driver, asks for the string at a hidden prompt in the user's own terminal, keeps TLS required and passwords out of every message, applies each plugin's numbered SQL migrations to that plugin's own schema, and validates records against JSON Schemas. Use when setting up or connecting the Postgres layer, when a plugin needs database tables or migrations, when setup says no connection string or no driver was found, or when validating a record against a schema.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# PostgreSQL layer

One layer for every plugin that keeps data in the agency's Postgres (Neon) database. A plugin
borrows it by listing `postgres-layer` in its `shared_skills`. Each plugin then gets its own
copy at build time, so no plugin needs another installed. The layer never reads another plugin's
files.

## Connection

- The connection string is `AI_AGENCY_PG_URI` in the one `.env` at the ai_agency_plugins root, the
  file every plugin reads whatever project is open. The layer reads it through the `project-env`
  skill, so list `project-env` beside `postgres-layer` in `shared_skills`.
- When `.env` does not set it, the `AI_AGENCY_PG_URI` environment variable is used. Only where no
  ai_agency_plugins folder is known (a marketplace install), setup saves the string in
  `~/.config/ai-agency/postgres.json` instead, readable by the user only.
- Setup saves a new string into that `.env`, readable by the user only. The user can also copy
  `.env.example` to `.env`, run `chmod 600 .env` so only they can read it, and fill in
  `AI_AGENCY_PG_URI` themselves.
- The driver is psycopg, pinned in `scripts/requirements.txt`. It is installed once into
  `~/.local/share/ai-agency/postgres/venv`.

```bash
python scripts/pg_setup.py            # the driver, then test the string, or ask for one
python scripts/pg_setup.py --connect  # ask for a new string even when one is saved
python scripts/pg_setup.py --connect --plugins-dir <ai_agency_plugins folder>  # the .env to save it in
```

- **Exit 0:** report what it printed.
- **It stopped because it needs the string:** the hidden prompt needs the user's own terminal.
  Give the user the command it printed, to run outside Claude Code (or with `!` in Claude Code),
  or tell them to put the string in the `.env` it names themselves.
  Do not run it again yourself.

## Migrations

Each plugin owns one Postgres schema and a folder of `NNNN_<what>.sql` files:

```bash
python scripts/pgmigrate.py --schema registry --migrations <plugin>/migrations
```

- Each file is applied once, in order, whole, and in a transaction with its row in
  `<schema>.schema_migrations`.
- A file that fails leaves nothing behind.
- A file that was edited after it was applied is refused: put the change in a new file.
- Running it again applies nothing.

In the plugin's tests, `pgmigrate.outside(text, schema)` should be `[]` for every file. It lists
every statement that reaches outside the plugin's schema, or that drops or deletes anything.

## Schemas

`scripts/jsonschema_lite.py` validates a record against a draft 2020-12 JSON Schema with no
package. It names every failing field, e.g. `/roles/0/member: required`. Keep each schema a
plain JSON file with a stable `$id`, so any JSON Schema tool can use it.

## Rules

- The scripts read the connection string from `.env` themselves. Do not open, print or copy `.env` or
  `postgres.json` yourself, and never ask the user to paste the string into the conversation: the
  password would end up there.
- Never suggest creating, replacing or editing a Claude settings file to set the string.
- Connect only through `pgconfig.connection(uri)`, which keeps TLS required for any host off this
  machine. Show nothing that has not gone through `pgconfig.redact(text, uri)`.

## For plugin authors

Find the scripts beside your own skill once built, and in `plugins/_shared/skills/` in the
repository:

```python
skills = Path(__file__).resolve().parent.parent.parent
for scripts in (skills / "postgres-layer" / "scripts",
                skills.parent.parent / "_shared" / "skills" / "postgres-layer" / "scripts"):
    if (scripts / "pgconfig.py").is_file():
        sys.path.insert(0, str(scripts))
        break
import pgconfig, pgmigrate, jsonschema_lite
```
