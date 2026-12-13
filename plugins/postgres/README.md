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

The connection string is `AI_AGENCY_PG_URI` when set. Otherwise it is the one setup saved in
`~/.config/ai-agency/postgres.json`.

## Use it from another plugin

List the layer in your `plugin.json`:

```json
"shared_skills": ["postgres-layer"]
```

Your plugin then ships its own copy of `skills/postgres-layer/`. See that skill's `SKILL.md` for the
calls: `pgconfig`, `pgmigrate` and `jsonschema_lite`.

## Coming next

The epic is #252:

- the registry tables and schemas for skills, crews, agents and roles (#254)
- seeding (#255)
- a read API (#256)
- export and import (#257)
