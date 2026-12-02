# memory

Facts that survive across sessions. An agent saves one when you ask, and the
next session in the same project starts with the list. A fact belongs to one
role, to the project, or to the whole crew.

Phase 2 of persistent memory: one machine, one user, explicit saves.

## Setup

Needs Docker, git, and a Python that can create environments (on Debian or
Ubuntu: `sudo apt install python3-venv`).

```
/memory:setup              # --port N to use another port than 27027
/memory:status
```

Setup installs the pinned MongoDB driver into
`~/.local/share/ai-agency/memory/venv`, starts the container
`ai-agency-memory` (`mongo:8.0.38`) on `127.0.0.1` with authentication on, keeps
the data in the volume `ai-agency-memory-data`, and writes the connection string
to `~/.config/ai-agency/memory.json`, readable by you only. It is safe to run
again and never deletes the volume. Run it again after updating the plugin: it
adds what the new version needs and keeps every memory. `AI_AGENCY_MEMORY_URI`,
when set, is used instead of the file, and Docker is then left alone.

`/memory:pause` and `/memory:resume` only touch a container setup created, not
a database given in `AI_AGENCY_MEMORY_URI`. While paused, sessions say so.
Setup also ends a pause. Resume and setup unfreeze a container frozen with
`docker pause`. They turn the container's automatic restart back on if it is
off, as after a pause that failed partway. They also reconnect a container left
without a network, which Docker 29.0 to 29.9 does after a start that finds the
port taken. If stopping the database takes too long, pause says so and memory
stays marked as paused. Only one of setup, pause and resume works on the
database at a time: another says so and stops.

## Search by meaning

By default `recall` matches words. With search by meaning on, it also returns
memories close in meaning to the query, after the word matches: "car" can find
"automobile upkeep". It is off until you turn it on, and then it needs
[Ollama](https://ollama.com) running on this machine with an embedding model:

```
ollama pull nomic-embed-text
python setup_db.py --meaning on      # --model NAME to use another model
python setup_db.py --meaning off
```

Turning it on saves the setting only if the local server makes a vector. **What
leaves the machine:** nothing. A memory's title and body, and your query, are
sent only to the Ollama server, and its address must be this machine
(`127.0.0.1`, `localhost` or `::1`, `--ollama-url` to change the port): any other
address is refused, and proxy settings are ignored. While it is off, nothing is
sent anywhere. Who may see what is unchanged: only memories word search could
return are looked at, and the vector of a deleted memory is deleted with it.
Vectors are made on the first search that needs them (up to 200 at a time) and
kept in the `memory_vectors` collection until the memory's text changes; the
collection is derived data and safe to drop. If Ollama does not answer, `recall`
gives the word matches and says why. `/memory:setup` keeps the setting.

## A hosted database (Atlas)

To share memory between machines, use a hosted MongoDB Atlas database (any plan,
the free tier included; creating the account and cluster is yours). Run this in
a terminal yourself, or as `! python <plugin>/skills/memory-keeping/scripts/setup_db.py --atlas`
in the session:

```
python setup_db.py --atlas
```

It asks for the `mongodb+srv://user:password@host/` string at a hidden prompt,
tests the login, creates the indexes and saves the string in
`~/.config/ai-agency/memory.json`, readable by you only. The string is never an
argument and is never printed, and nothing is saved if the test fails. From then
on `/memory:setup` only checks the login and the indexes, and `/memory:pause` and
`/memory:resume` say there is nothing to pause: Docker, and any local container
or volume, is left alone. `AI_AGENCY_MEMORY_URI`, when set, still wins, so
`--atlas` refuses while it is set.

To move your local memories: before switching, run `/memory:export <new-file>` in
each project (and with `--agent <role>` for a role's private memories); after
switching, run `/memory:import <file>` in each. To use a second machine, install
the plugin there and run the same `--atlas` step with the same string. The old
local credentials are kept under `local` in the config file.

## Starting over

There is no reset command. To delete every memory and start empty, run these
steps yourself:

1. Back up what you want to keep. If memory is paused, run `/memory:resume`
   first. In each project run `/memory:export <new-file>`, and for a role's
   private memories run it again with `--agent <role>` and another new file.
2. Remove the container: `docker rm -f ai-agency-memory`
3. Delete the data:
   `docker volume rm ai-agency-memory-data ai-agency-memory-config`
4. Run `/memory:setup`, then restart the session.
5. To bring memories back, run `/memory:import <file>` in each project, once for
   every file you wrote there.

**Step 3 cannot be undone** and deletes the memories and history of every
project. An import restores the memories you exported, never their history.
Setup keeps the config file, so the port and password stay the same.
These steps do not apply to a database set in `AI_AGENCY_MEMORY_URI`.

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
| Command | `/memory:setup` | Create, upgrade or repair the database |
| Command | `/memory:pause` | Stop the database setup made; every memory is kept, and it stays stopped until resumed |
| Command | `/memory:resume` | Start it again and wait until it answers |
| Command | `/memory:clean` | Lists old, repeated and out-of-date memories and likely secrets, and archives, merges or deletes only what you approve |
| Command | `/memory:status` | Does it answer, and how many project and crew memories there are |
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
- Nothing backs the volume up by itself: `/memory:export` writes a copy that
  `/memory:import` can load. It holds neither other projects' memories nor the
  log. Notes in markdown files come in through `/memory:import-notes`; other formats cannot be imported.
- Archived memories are kept until you delete them, with `forget` or a cleanup
  you approve.

## Tests

`python -m tools.apkit test` runs the tests that need no database. The database
tests run when `AI_AGENCY_MEMORY_TEST_URI` points at a **throwaway** MongoDB and
`pymongo` is installed; each run uses a new database and drops it. The setup tests
run against your Docker when `AI_AGENCY_MEMORY_TEST_DOCKER` is set, in a container
of their own that they remove. `AI_AGENCY_MEMORY_TEST_REQUIRED` makes either
kind fail instead of skip.
