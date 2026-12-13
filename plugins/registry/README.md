# Registry

A PostgreSQL layer for the crew's own resources: **skills, agents, roles and crews**. Each one has
a versioned table and a JSON Schema, so it can be shared between projects and read by other
plugins.

- **Database:** the memory plugin's Neon database, in its own Postgres schema named `registry`.
  Memory's tables are never touched.
- **Connection:** `AI_AGENCY_MEMORY_URI`, or the string `/memory:setup` saved. Set up memory
  first; the registry adds no second secret.
- **Driver:** the one `/memory:setup` installed.

## Set up

```
/registry:setup
```

This applies the numbered SQL files in `skills/registry-keeping/migrations/`, each once, in order,
and records them in `registry.schema_migrations`. Running it again changes nothing. If a migration
fails, it is rolled back whole.

## Schemas

The schemas live in `skills/registry-keeping/schemas/`: `skill.json`, `agent.json`, `role.json`
and `crew.json`. They're standard JSON Schema (draft 2020-12), each with a stable `$id`, so a
registry record can be checked with any JSON Schema tool, in any language. The plugin's own
validator needs no package, and names every field that fails (`/roles/0/member: required`).

## Coming next

The epic is #244:

- seeding from this repo (#246)
- a read API and MCP tools for other plugins (#247)
- export and import as portable JSON (#248)

## Tests

`python -m tools.apkit test` runs the tests that need no database. The database tests
(`tests/test_postgres.py`) run in CI's Postgres job. To run them locally, point them at a throwaway
server whose login may create databases:

```bash
AI_AGENCY_REGISTRY_TEST_URI=postgresql://user:pass@127.0.0.1:5432/postgres python plugins/registry/tests/test_postgres.py
```
