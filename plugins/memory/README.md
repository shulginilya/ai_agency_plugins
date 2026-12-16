# memory

Facts that survive across sessions. An agent saves one when you ask, or
proposes one it thinks is worth keeping and saves it only when you confirm. The
next session in the same project starts with the list. A fact belongs to one
role, to the project, or to the whole crew.

Phase 2 of persistent memory: one machine, one user, saves you ask for or confirm.

## Setup

Needs a [Neon](https://neon.tech) project (any plan, the free tier included;
creating the account and project is yours), git, and a Python that can create
environments (on Debian or Ubuntu: `sudo apt install python3-venv`).

```
/memory:setup              # --connect to give it a new connection string
/memory:status
```

Setup installs the pinned Postgres driver (`psycopg`) into
`~/.local/share/ai-agency/memory/venv`. The first time, it asks for the
connection string the Neon console shows under **Connect**
(`postgresql://user:password@ep-....neon.tech/neondb?sslmode=require`) at a
hidden prompt in your own terminal, so the session tells you to run
`python <plugin>/skills/memory-keeping/scripts/setup_db.py --connect` in a terminal
outside Claude Code (or as `! python ...` in Claude Code, where that can prompt). It tests the
login, creates the tables and saves the string as `AI_AGENCY_MEMORY_URI` in the
`.env` at the root of the ai_agency_plugins repository, which it creates readable
by you only. That repository already lists `.env` in `.gitignore` and
`AI_AGENCY_MEMORY_URI=`, with no value, in `.env.example`; the project you work in
gets no env files. With no ai_agency_plugins folder known (a marketplace install)
setup saves the string in `~/.config/ai-agency/memory.json` instead. The string is
never an argument and is never printed, and nothing is saved if the test fails.
From then on `/memory:setup` only checks the login and the tables; run it again
after updating the plugin. `--connect` replaces the string in `.env`, the same way.

A string that reaches a host off this machine and names no `sslmode` is used
with `sslmode=require&channel_binding=require`: the connection is encrypted and
the login is tied to the server's certificate, so a server in the middle cannot
take the password. A string that names its `sslmode` is used as given, and so is
one whose every host is local (a string with no host counts as remote when
`PGHOST`, `PGHOSTADDR`, `PGSERVICE` or `service=` sends it elsewhere). A `?`,
`#` or `@` in the password must be percent-encoded, as Neon's strings are. The pooled address (`-pooler` in the host) suits
memory's short connections; memory sends no startup options, which the pooler
would refuse. A Neon database that scaled to zero takes a moment to wake: memory
waits up to 7 seconds in all for it, however many addresses the host has.
### Where the string is read from

1. `AI_AGENCY_MEMORY_URI` in `<ai_agency_plugins root>/.env`. It always wins,
   whatever project you work in. The root is `AI_AGENCY_PLUGINS_DIR`, else the
   folder `python -m tools.apkit install` recorded. A `.env` committed to git is
   ignored. You may write the line yourself: copy `.env.example` to `.env` and fill
   in `AI_AGENCY_MEMORY_URI=postgresql://...`.
2. `AI_AGENCY_MEMORY_URI` in the process environment, when `.env` does not set it
   (CI sets it this way).
3. `~/.config/ai-agency/memory.json`, where earlier versions saved it, and where
   setup saves it when no ai_agency_plugins folder is known. `/memory:setup
   --connect` moves you to `.env` when one is.

`.env` is the one place to set it for Claude Code: do not put it in Claude's
`settings.json`. `/memory:status` says which of the three it used, never the string.

To use a second machine, install the plugin there and give setup the same
string.

## Starting over

There is no reset command. To delete every memory and start empty:

1. Back up what you want to keep. In each project run `/memory:export <new-file>`,
   and for a role's private memories run it again with `--agent <role>` and
   another new file.
2. In the Neon console, delete the database (or the branch) and create a new
   one, or drop the tables `memories` and `memory_events`.
3. Run `/memory:setup --connect` with the new string if it changed, else
   `/memory:setup`, then restart the session.
4. To bring memories back, run `/memory:import <file>` in each project, once for
   every file you wrote there.

**Step 2 cannot be undone** and deletes the memories and history of every
project. An import restores the memories you exported, never their history.

## What it does

| Component | Name | Purpose |
| --- | --- | --- |
| Skill | `memory-keeping` | When to save, change or share, what never to save, how to treat what is recalled |
| MCP | `remember`, `recall`, `get`, `forget` | Save, search, read and delete |
| MCP | `update`, `share` | Change a memory, or widen who sees it, both checked against its version |
| MCP | `confirm` | Say a memory is still true, checked against its version |
| MCP | `archive`, `restore` | Put a memory away, behind the one that replaces it when there is one, or bring it back as it was, checked against its version |
| MCP | `history` | Who saved, changed, confirmed (`reconfirm`), archived (`shelve`), restored, shared, forgot or imported memories, without their text |
| Hook | `SessionStart` | Lists project memories, then crew ones, newest first, in at most 8,000 characters; when both do not fit, each gets half (Claude Code only) |
| Command | `/memory:setup` | Take the Neon connection string, create or upgrade the tables, check the login |
| Command | `/memory:pause` | Stops memory on this machine: nothing is read or written until it is resumed, and every memory stays in the database |
| Command | `/memory:resume` | Turns memory on again after a pause |
| Command | `/memory:clean` | Lists old, repeated and out-of-date memories and likely secrets, and archives, merges or deletes only what you approve |
| Command | `/memory:status` | Does it answer, and how many project and crew memories there are |
| Command | `/memory:list` | Lists this project's memories as a table (id, type, scope, owner, date, title); `--archived` or `--all`; changes nothing |
| Command | `/memory:export <file>` | Writes the project and crew memories (and a named role's) to a new JSON file for you alone, and warns when others may be able to read it |
| Command | `/memory:import <file>` | Lists what an exported file would add and skip, and writes only after you approve |
| Command | `/memory:import-notes [folder]` | Lists what the notes in a folder of markdown files, by default Claude Code's memory folder for the project, would add and leave out, and writes only after you approve |

A project is its git `origin` remote (HTTPS and SSH forms are the same
project), or its root directory when it has no remote.

## Scopes

| Scope | Who reaches it | How it gets there |
| --- | --- | --- |
| `agent` | One role, in one project | `remember` with a role |
| `project` | Every agent on the repository | `remember` without a role, or `share` |
| `crew` | Every agent on every repository | `share`, approved by you |

Sharing only widens. Changing, confirming, archiving, restoring or forgetting a
crew memory needs your approval too. Two changes from one version never overwrite
each other: the second is refused. Every change adds one entry to the log, which
the plugin never edits or deletes. A change that cannot be logged still happens,
and the result says so.

## Unverified memories

A memory nobody has confirmed for a while is still returned, marked
`unverified` in the session list, `recall` and `get`, so it is checked before it
is trusted.

| Type | Marked |
| --- | --- |
| `status` | 30 days after it was saved, updated or confirmed |
| `fact`, `reference` | When it has been neither confirmed nor read with `get` for 90 days |
| `preference`, `feedback`, and pinned memories | Never |

A memory that cites a file that is gone is marked too, whatever its age, and the
mark names the file. A citation is a path in backticks, written from the project's
root: a file with a common extension (`src/app.py`, `README.md`) or a folder ending
in `/`. Only paths inside the project are looked at, judged by how they are written, and
a crew memory only in the project it came from. A path that cannot be checked,
such as an unreadable folder, is skipped, and a link inside the project is
followed like any file.

`confirm` or `update` removes the mark. Reading never changes the confirmation
date: it keeps a fact that is not yet marked in use, and leaves a marked one
marked. Search and the session list do not count as use. An export holds no mark,
and the limits cannot be changed.

## Cleaning up

`/memory:clean` first lists, changing nothing:

| Memory | What it says |
| --- | --- |
| Holds what looks like a secret, archived or not | To delete now; shown without any of its text |
| Archived 90 days ago or more | To delete |
| Two active memories of one scope, owner and type sharing 90% of their words | The older one proposed as a merge: archived, pointing to the newer |
| An older memory with the same title and type as a newer one, other text | The older one proposed as replaced, pointing to the newer |
| Another title, but 60% to under 90% of the words shared with a newer one | For your review, naming the other; nothing is proposed |
| Cites a file that is gone | For your review, naming the file |
| `status` not confirmed for 60 days | Proposed for archive |
| Stale `fact` or `reference` | For your review |
| Others, and pinned memories | Not listed |

Words are compared by their distinct words in title and body, ignoring case and
punctuation, among the 300 newest of each kind. A merge does not combine text.

Only what you approve is archived or deleted, a crew memory with its own
approval. A deletion cannot be undone; its history stays, without text. Restoring
takes a memory off the 90 day clock, and archiving it again starts it anew.
Replace any credential found: copies may remain in exports, earlier sessions and
the database's own files. The check knows only the shapes `remember` refuses.

An archived memory is left out of the session list, search and the count, and cannot
be read or changed. `recall` with `archived` lists them, `restore` brings one back
with its text, scope and dates, and `forget` deletes it. Nothing is archived or
deleted by itself. An export holds archived memories and an import keeps them
archived; versions before 0.7.0 refuse such a file.

## Importing

An import adds the memories whose ids are free, with their text, scope, role,
type, version and dates, and logs each one. It never changes a memory that
exists. It takes this project's memories and crew ones, which need your separate
approval; other projects' are skipped and counted. The whole file is checked
first: one damaged entry, likely secret or date in the future, or a file over
50 MB, and nothing is imported. The check knows only the shapes `remember`
refuses, and not project names it recognises as such, so read a file you did not
write. The list shows each memory's confirmation date and whether it is pinned,
and the write is refused if the file changed since it was listed.

## Importing notes

`/memory:import-notes` brings in the notes agents already keep as markdown files:
Claude Code's memory folder for the project (`~/.claude/projects/<project>/memory`,
or under `CLAUDE_CONFIG_DIR`), or a folder you name. Only the `.md` files directly
in it are read, never subfolders or links, and never changed. A file with a Claude
memory header is one memory titled by its description, and one without is split
at each heading. `user` notes become preferences, `feedback` and `reference` keep
their type, and the rest become facts in this project, tagged `imported`.
`MEMORY.md`, the index, is skipped. The list shows what would be added and what
is left out, and why, and the write is refused if a file changed since it was
listed. A section that looks like a secret is left out, never shown. A memory's id comes
from its file and heading, so a second run adds nothing, and an edited file is not
imported again: update that memory instead. Editing a section under a heading that is repeated in the file imports it again, and so may a heading used once and later repeated; `/memory:clean` lists near-identical memories to merge.

## Limits

- Projects, roles and scopes keep memories organised. They are not a security
  boundary: a role is whatever the caller says it is, the approval is the agent's
  word, and whoever has the connection string reads and changes everything,
  the log included.
- `remember` refuses common shapes of keys, tokens and passwords. It cannot
  recognise every secret.
- `forget` deletes permanently.
- An export is readable by you only where the file system keeps Unix
  permissions, as on Linux and macOS disks. Some do not, and on Windows, or on
  a Windows drive in WSL such as `/mnt/c`, the folder decides who can read it,
  however the drive is mounted. The command warns then.
- Nothing backs the database up but Neon's own history: `/memory:export` writes a copy that
  `/memory:import` can load. It holds neither other projects' memories nor the
  log. Notes in markdown files come in through `/memory:import-notes`; other formats cannot be imported.
- Archived memories are kept until you delete them, with `forget` or a cleanup
  you approve.

## Tests

`python -m tools.apkit test` runs the tests that need no database. The database
tests (`tests/test_postgres.py`) run when `AI_AGENCY_MEMORY_TEST_URI` points at a
**throwaway** Postgres server with a login that may create databases, and
`psycopg` is installed; each test makes a database of its own and drops it.
`AI_AGENCY_MEMORY_TEST_REQUIRED` makes them fail instead of skip.
