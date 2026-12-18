# PostgreSQL layer

A PostgreSQL layer for the agency's Neon database that **any plugin can use**, and that **needs no
other plugin**.

- **One safe connection:**
  - TLS is required for any host off this machine.
  - Passwords never appear in any message.
  - The connection string is asked for at a hidden prompt and saved readable by you only.
- **Its own driver:** psycopg, pinned and installed once into
  `~/.local/share/ai-agency/postgres/venv`.
- **Migrations per plugin:** each plugin owns its own Postgres schema and a folder of numbered SQL
  files. Each file is applied once, whole, in a transaction.
- **JSON Schemas:** records are checked against plain draft 2020-12 schemas, with no package.

## Set up

```
/postgres:setup             # --connect to give it a new connection string
```

The connection string is `AI_AGENCY_PG_URI` in `<ai_agency_plugins root>/.env`, the one file every
plugin reads its settings from. Setup saves it there. You can also copy `.env.example` to `.env`,
run `chmod 600 .env` so only you can read it, and fill it in yourself. When `.env` does not set it, the `AI_AGENCY_PG_URI` environment variable is used,
and where no ai_agency_plugins folder is known, the string setup saved in
`~/.config/ai-agency/postgres.json`.

## Registry

Setup also creates the Postgres schema `registry` (on a first run that stops to ask for the
connection string, run `/postgres:setup` again once the string is saved): tables for skills, agents, roles and crews,
and the links between them (`crew_role`, `role_skill`, `role_agent`), all with foreign keys.
Each kind has a draft 2020-12 JSON Schema in `skills/registry/schemas/`, and
`python skills/registry/scripts/registry.py check <kind> <file.json>` names every field a record
gets wrong. See the `registry` skill.

Fill it from the ai_agency_plugins repository, in a session opened there:

```
/postgres:seed
```

It loads every skill, agent, crew role and the crew, each checked first. If any file is invalid it
names the file and field and writes nothing. Run it again after a change: only what changed is
written, and a record the repository no longer has is reported, never deleted.

## Use it from another plugin

List the layer in your `plugin.json`:

```json
"shared_skills": ["postgres-layer", "project-env"]
```

Your plugin then ships its own copy of `skills/postgres-layer/` and of `skills/project-env/`, which
reads `.env`. See that skill's `SKILL.md` for the
calls: `pgconfig`, `pgmigrate` and `jsonschema_lite`.

## Coming next

The epic is #252:

- a read API (#256)
- export and import (#257)
