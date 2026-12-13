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

- The connection string is `AI_AGENCY_PG_URI` when that is set. Otherwise it is the string setup
  saved in `~/.config/ai-agency/postgres.json`, readable by the user only.
- The driver is psycopg, pinned in `scripts/requirements.txt`. It is installed once into
  `~/.local/share/ai-agency/postgres/venv`.

```bash
python scripts/pg_setup.py            # the driver, then test the string, or ask for one
python scripts/pg_setup.py --connect  # ask for a new string even when one is saved
```

- **Exit 0:** report what it printed.
- **It stopped because it needs the string:** the hidden prompt needs the user's own terminal.
  Give the user the command it printed, to run outside Claude Code (or with `!` in Claude Code).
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

- Never ask the user to paste the connection string into the conversation. Never read, print or
  copy `postgres.json`.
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
