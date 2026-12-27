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
connection string, run `/postgres:setup` again once the string is saved): tables for skills, agents, roles, members and crews,
and the links between them, all with foreign keys. A **member** is a plugin that fills a role, with its
specialty and its own skills and agents; a role on a crew has one.
After an update that brings a new migration, run `/postgres:setup` again: what is stored is kept.
Each kind has a draft 2020-12 JSON Schema in `skills/registry/schemas/`, and
`python skills/registry/scripts/registry.py check <kind> <file.json>` names every field a record
gets wrong. See the `registry` skill. These paths are inside the installed plugin; in this repository the
skill is shared, in `plugins/_shared/skills/registry/`.

Fill it from the ai_agency_plugins repository, in a session opened there:

```
/postgres:seed
```

It loads every skill, agent, crew role, member and crew (`default` and `typescript`), each checked first. If any file is invalid it
names the file and field and writes nothing. Run it again after a change: only what changed is
written, and a record the repository no longer has is reported, never deleted.

It also publishes **releases**: every plugin's Claude Code build, each file stored whole with its
SHA-256, so a skill, command or agent can be read or searched as it was published, at any earlier
release too. Each is built from the commit's own files, so nothing ignored or uncommitted is stored.
They come only from the default branch with nothing uncommitted, neither ahead of nor behind origin,
so the registry never holds unmerged work; from any other checkout the records still load and it says
why no release was published. Only a plugin whose files changed gets a new release.

## Read it

In a session, ask which skills, agents, roles, members or crews the registry holds: the plugin's MCP tools
`list` (`type`) and `get` (`type`, `name`) answer. A script or another project runs:

```bash
python skills/registry/scripts/registry.py list skill
python skills/registry/scripts/registry.py get crew default
```

Both give the same JSON. `<type>` is `skill`, `agent`, `role`, `member` or `crew`.

```json
{"api_version": 1, "type": "agent", "items": [{"name": "reviewer", "description": "Reviews a change."}]}
```

```json
{
  "api_version": 1,
  "type": "crew",
  "item": {"name": "default", "roles": [{"role": "developer", "member": "developer"}]},
  "roles": [{"name": "developer", "title": "Developer", "skills": ["shipping"], "agents": ["implementer"]}],
  "members": [{"name": "developer", "role": "developer", "specialty": "general", "skills": ["shipping"], "agents": ["implementer"]}],
  "skills": [{"name": "shipping", "description": "Ships a change."}],
  "agents": [{"name": "implementer", "description": "Builds one slice."}]
}
```

- `list` gives `items`, by name; `[]` when there are none. `get` gives one `item`.
- `get crew` adds the full records of the `roles` and `members` on it and of their `skills` and `agents`.
  No other type has these four.
- A crew's own `roles` has one entry per member. A crew role has one member, so the seed writes each
  role once; version 1 allows a role more than once, so a reader should not rely on that.
- Every record matches its schema in `skills/registry/schemas/`. A field with no value is left out.
- **Failures:** the script exits 1 with the reason on stderr and nothing on stdout; the tool returns
  an error. An unknown type or name is always a failure, never an empty answer.
- **Read-only:** each read is one read-only transaction, in which Postgres refuses any write.
- `api_version` goes up only when a field is removed or changes its meaning. New fields may appear
  without that, so ignore the ones you don't know.

### Releases

The MCP tools `releases` (`plugin`), `files` (`plugin`, `release`), `file` (`plugin`, `path`, `release`)
`search` (`phrase`, `plugin`), `skill-files` (`skill`, `plugin`) and `skill-file` (`skill`, `path`, `plugin`)
read them, and so does the script:

```bash
python skills/registry/scripts/registry.py releases developer
python skills/registry/scripts/registry.py files developer                     # its newest release
python skills/registry/scripts/registry.py file developer commands/ship.md --release 12
python skills/registry/scripts/registry.py search "Ready for Merge" --plugin qa
python skills/registry/scripts/registry.py skill-files ticket-management
python skills/registry/scripts/registry.py skill-file pr-review references/security.md
```

- `releases` gives `items` of `type` `release`, newest first: `id`, `plugin`, `version`, `target`,
  `source_commit`, `content_hash` (over every path, SHA-256 and executable bit), `placements` (where an
  install puts the build), `file_count` and `published_at`.
- `files` gives one `item`: that release with its `files`, each `path`, `sha256`, `bytes` and `executable`.
- `file` gives an `item` of `type` `file` with its `text`; a file that is not UTF-8 text is refused.
- `search` gives `items` of `type` `match` from each plugin's newest release: the `path` and up to three
  `lines` (`line`, `text`) per file, any case, at most 50 files, with `truncated` when there were more.
- `skill-files` gives an `item` of `type` `skill-files`: the `skill`, the `plugins` that ship it (`plugin`,
  `release`, `version`) and `identical`; its `files` (`path` inside the skill's folder, `sha256`, `bytes`,
  `executable`) when every copy is the same, else `copies`, each plugin with its own `files`.
- `skill-file` gives an `item` of `type` `skill-file`: `skill`, `path` (`SKILL.md` by default), `sha256`,
  `text` and the `plugins` that ship that copy. When the copies differ it is refused until `plugin` names one.
- Without `release`, each reads the plugin's newest. A plugin, release or path that is not there is a failure;
  so is a skill the registry does not hold, or one no published release ships.

## Share it

```
/postgres:export crew default            # writes crew-default.json; or: role, member, skill, agent
/postgres:import crew-default.json       # lists what would change, then asks
```

The file is JSON and complete on its own: a crew brings its roles and members and their skills and
agents, a member its role, skills and agents, and a role its skills and agents. `skills/registry/schemas/export.json` describes it, and each
record in it matches its own kind's schema.

```json
{"format_version": 2, "type": "skill", "name": "shipping",
 "skills": [{"name": "shipping", "description": "Ships a change."}], "agents": [], "roles": [], "members": [], "crews": []}
```

A file of `format_version` 1, from before members, still imports: a member it names that the registry
does not hold gets its role's skills and agents, and the preview lists it.

- **Export** never replaces a file. It is refused when a record's text looks like it holds a
  connection string, a password, a token or a private key; the record is named, the secret is not shown.
  It is a check for known forms, so still read a file before you share it.
- **Import** checks the whole file first: an invalid one, or one of another `format_version`, names
  each problem and writes nothing. It then lists each record it would insert, update or skip, with
  the whole text it would write, counts the unchanged ones, and writes nothing until you approve.
  You can skip any record a written one does not need.
- An approval is for exactly what was listed. When the file or those records in the registry have
  changed since, it asks for a new preview.
- The write is one transaction. A record the file does not hold is left alone.

A script or another project runs the same thing:

```bash
python skills/registry/scripts/transfer.py export crew default crew.json
python skills/registry/scripts/transfer.py import crew.json                      # prints the code
python skills/registry/scripts/transfer.py import crew.json --approved <code>
```

## Use it from another plugin

List the layer in your `plugin.json`:

```json
"shared_skills": ["postgres-layer", "project-env"]
```

Your plugin then ships its own copy of `skills/postgres-layer/` and of `skills/project-env/`, which
reads `.env`. See that skill's `SKILL.md` for the
calls: `pgconfig`, `pgmigrate` and `jsonschema_lite`.
