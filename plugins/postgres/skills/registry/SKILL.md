---
name: registry
description: The agency's registry of skills, agents, roles and crews in the Postgres schema registry - its tables (skill, agent, role, crew and the crew_role, role_skill and role_agent links, all with foreign keys), the draft 2020-12 JSON Schemas each record must match, and a check that names every invalid field, and a seed that loads them all from the ai_agency_plugins repository. Use when asked where the crew's skills, agents, roles or crews are kept, to load or refresh the registry from the repository, to check a skill, agent, role or crew record against its schema, or when the registry tables need to be created.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.2.0"
---

# Registry

The crew's resources in one validated home, in the Postgres schema `registry`.

## Tables

`/postgres:setup` creates them, through the postgres-layer migrations runner:

```bash
python ../postgres-layer/scripts/pgmigrate.py --schema registry --migrations migrations
```

- `skill`, `agent`, `role`, `crew`: one row per record, keyed by its name.
- `crew_role`: which member (a plugin) fills each role on a crew.
- `role_skill`, `role_agent`: the skills and agents a role works with.

Every link is a foreign key: a link to a record that does not exist is refused, and removing a
record removes its links. Every name follows the Agent Skills rule: lowercase letters, digits
and single hyphens, 1 to 64 characters. A second run applies nothing. A change to the tables goes
in a new numbered file, never an edit to one already applied.

## Schemas

`schemas/skill.json`, `agent.json`, `role.json` and `crew.json` are plain draft 2020-12 JSON
Schemas with stable `$id`s, so any JSON Schema tool can use them.

```bash
python scripts/registry.py check skill record.json   # exit 0 valid; exit 1 names each bad field
```

From Python, `registry.validate(kind, record)` raises `registry.Invalid` naming each field path,
e.g. `/roles/0/member: required`. Beyond the schema, it also refuses what a table would: a NUL
character or a lone UTF-16 surrogate in any text, and a role, skill or agent listed twice (`/roles/1/role: duplicate`).

## Seed

```bash
python scripts/seed.py   # from any folder inside the ai_agency_plugins repository
```

It loads what the repository holds, which is what `/postgres:seed` runs:

- **Skills and agents:** every `SKILL.md` and agent file under `plugins/`, shared skills included.
- **Roles:** the crew's roles, each with the skills and agents of the plugin that fills it.
- **The crew,** stored as `default`: who fills each role, as `.claude/crew.json` changes it. A role
  that is off there stays a role but is not on the crew.

Every file is checked first. If any is invalid, each problem is listed with its file and field and
nothing is written. The write is one transaction: only new and changed records are touched, so a
second run reports 0 inserted and 0 updated. A record the repository no longer has is reported and
kept. Never delete one unless the user asks for that.

## Rules

- The migrations touch only the `registry` schema. The plugin's tests assert
  `pgmigrate.outside(text, "registry") == []` for every file.
- Reading it back, and export and import, are later slices (#256, #257).
