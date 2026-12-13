---
name: registry-keeping
description: Keeps the crew's own resources (skills, agents, roles and crews) in a PostgreSQL registry inside the memory plugin's Neon database, with versioned migrations and a JSON Schema per resource so the records can be shared between projects and read by other plugins. Use when the user asks to set up or migrate the registry, create its tables, check its schema version, or validate a skill, agent, role or crew record against its schema.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Registry keeping

The registry is a PostgreSQL layer for the crew's resources: skills (as `SKILL.md` describes
them), agents, roles and crews. It lives in the memory plugin's database, in a Postgres schema of
its own named `registry`, and never touches memory's tables.

It uses memory's connection and driver: `AI_AGENCY_MEMORY_URI` when that is set, else the string
`/memory:setup` saved. There is nothing new to configure, and no second secret.

## Set up or migrate

```bash
python scripts/setup_db.py
```

- It applies each numbered file in `migrations/` once, in order. Each file runs in one
  transaction, together with its row in `registry.schema_migrations`.
- Exit 0 means it applied what was missing, or that the registry is up to date. Running it again
  is always safe.
- Exit 1 means it reports why and stops:
  - **No database or no driver:** tell the user to run `/memory:setup` first. Never ask for the
    connection string, never print it, and never suggest editing a Claude settings file.
  - **A migration changed after it was applied:** never edit an applied file and never drop a
    table to get past this. The change belongs in a new numbered file.
  - **Anything else:** report the message as it is.

## Tables

| Table | Key | Holds |
| --- | --- | --- |
| `registry.skill` | plugin, name | version, description, license, body |
| `registry.agent` | plugin, name | description, model, tools, body |
| `registry.role` | name | title, description |
| `registry.crew` | name | title, description |
| `registry.crew_role` | crew, role | member: the plugin that fills the role |
| `registry.role_skill` | role, skill | the skills a role uses |
| `registry.role_agent` | role, agent | the agents a role uses |

A skill several plugins share is kept once, with plugin `_shared`.

## Schemas

`schemas/skill.json`, `agent.json`, `role.json` and `crew.json` are plain JSON Schema (draft
2020-12) documents, so any JSON Schema tool can check a registry record outside this plugin.
Validate a record before it is written:

```python
import schemas
schemas.errors("skill", record)   # [] when valid, else ["/name: required", ...]
schemas.validate("crew", record)  # raises schemas.Invalid naming each field path
```

## Changing the schema

Add `migrations/NNNN_<what>.sql`, using the next number, and qualify every name with `registry.`.
Change the matching JSON Schema in the same commit. The tests refuse a migration that reaches
outside the `registry` schema, drops anything, or sets `search_path`.

## Output

Report what setup printed: the files it applied, or "up to date", or the reason it stopped.
