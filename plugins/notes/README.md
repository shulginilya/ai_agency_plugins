# notes

Running notes on many topics, kept organized in plain Markdown. Capture a
TODO, something you're working on, or a thought as it happens. Regroup a
messy topic into In progress, TODO, Done, Dropped and Notes without losing a
line. See what's open across every topic.

Turn TODO and in-progress items into GitHub tickets assigned to you on your
default board, and inline markers too: `"text"(todo)`, `"text"(optional)`,
`"text"(wip)`, and `"text"(done)` or `"text"(+)`. The bullet lines under a
marker become the ticket's checklist, and `"text"(outcome)` markers its
acceptance criteria. Once filed, an item is replaced in the
note by a link to its ticket, because it lives there now. A `.bak` keeps the
previous version, and nothing is filed twice.

It's a Captain plugin, for your own sessions. It isn't in the crew (the
`crew` list in `integrations/crew/team.json`), and the crew-workflow skill doesn't
route work to it.

## What it does

| Component | Name | Purpose |
| --- | --- | --- |
| Skill | `note-keeping` | Capture, organize (lossless, with a `.bak`), status, and the notes folder |
| Skill | `notes-to-tickets` | Export items and inline markers, show the list, file them assigned to you (done ones closed), link each note to its ticket |
| Skill (shared) | `ticket-management` | Creates and assigns the issues, places them on the board, closes the done ones. Source: `plugins/_shared/skills/` |
| Command | `/add` | Capture a TODO, an in-progress item or a dated note |
| Command | `/organize` | Regroup a topic, or all of them, into the standard sections |
| Command | `/status` | What's open per topic, inline markers included; `--set-root <path>` changes the notes folder |
| Command | `/db-setup` | Keep this project's notes in Postgres: the connection string in the project's `.env`, the driver, the tables |
| Command | `/to-tickets` | Turn open items and inline markers into tickets on a board, assigned to you; give a file path to file just that note |

No hooks, no agents, no MCP server. Everything runs when you ask.

## The notes folder

First match wins:

1. `--root <path>` on any command,
2. `$NOTES_DIR`,
3. the folder saved with `notes.py set-root <path>` (or `/notes:status --set-root <path>`),
   kept in `$XDG_CONFIG_HOME/ai-agency/notes.json`, by default `~/.config/ai-agency/notes.json`.

Windows paths such as `C:\Users\Ilya Shulgin\source\repos\tech_docs\notes`
work as given: under WSL they map to `/mnt/c/...`. Change the folder any time
by saving a new one.

### Notes in Postgres

Set `AI_AGENCY_DATABASE_URL` and notes keeps every topic in a Postgres database
instead of the folder: one row per note in `notes.topics`, with the version
before its last rewrite where a file would have its `.bak`.

The string is read from the environment first, then from the `.env` file at
the project's root (its git top level, else the working directory). With
neither, notes stays on files. `/notes:db-setup` (or `notes.py db-setup`)
does the rest, and running it again changes nothing:

- asks for the string at a hidden prompt, never in the chat;
- writes it to `.env`, creating the file readable by you only and keeping any other lines;
- adds `.env` (and the temporary copy it writes through) to `.gitignore` first, and refuses,
  changing nothing, when git tracks `.env`: set the variable in your environment instead;
- installs the driver (psycopg) into `~/.local/share/ai-agency/postgres/venv`;
- creates the tables;
- trusts this project's `.env` on this machine.

A project's `.env` is used only after `db-setup` ran for that project on your
machine with that same string, and never while git tracks it, so a repository
you clone (or a later pull) cannot send your notes to a database of its
choosing: until then notes stays on files, and `where` says which `.env` it
ignored. When a `.env` already names a database, setup shows every host it
would reach and needs `--trust` (or `--connect` to type your own). The
environment variable is always used.

A string that reaches another machine without an `sslmode` of its own gets
`sslmode=require` and `channel_binding=require`. No message ever shows the
password. If the database cannot be used, the command fails: it never
quietly writes to files instead. `--root`, and a `--file` that exists on
disk, still work on files.

### One file instead of the folder

To work on a single notes file, name it. It can be anywhere, inside the
notes folder or not:

```bash
/notes:to-tickets C:\Users\Ilya Shulgin\Desktop\meeting.md
/notes:status meeting.md                       # a bare name is looked up in the notes folder
python skills/note-keeping/scripts/notes.py export --file "C:\Users\Ilya Shulgin\Desktop\meeting.md" --out /tmp/plans
```

`status`, `scan` and `export` all take `--file`. Filed items are replaced by
links to their tickets in that same file, which keeps a `.bak`.

## The format

One `.md` file per topic. Front matter can name the topic's `repo`, `board`
and `assignee`, so its tickets go to the right place. Items are `- [ ]` TODO,
`- [/]` in progress, `- [x]` done and `- [-]` dropped. Loose `TODO:` and `WIP:`
lines count too. Lines indented under an item belong to it. A filed item ends
with `→ #N`.

### Inline markers

A quoted phrase followed by a status in brackets is a task, anywhere in a
line, mid-sentence included. The quoted text becomes the ticket title.

| Marker | Ticket goes to |
| --- | --- |
| `"add an error filter"(todo)` | Backlog |
| `"maybe a dark mode"(optional)` | In Definition, with "Marked optional" in its body |
| `"wiring the board"(wip)` | In progress |
| `"shipped it"(done)` or `"shipped it"(+)` | Done, and the ticket is closed as completed |

Any case works, so `(TODO)`, `(OPTIONAL)`, `(WIP)` and `(DONE)` are the same.
Markers inside code fences are ignored. Unlike these markers, `- [x]` items
are never filed.

### Board per item

Put a board right after a marker, with no space, to send that one item to a
different board: `"add an error filter"(todo)(AI common tasks)`, or the
board's number, `(5)`. It changes only the board, not the repo, and it wins
over the note's front matter, `--board` and your saved default. The board
for a whole run can be named too: `/notes:to-tickets --board "AI common tasks"`.
An unknown name stops before anything is filed, with the boards that exist.

### Outcomes

`"text"(outcome)` says how you'll know an item is done. It's never a ticket:
it goes into its item's ticket as an **Acceptance criteria** checklist. It
belongs to the marker on its own line, else to the item whose scope holds it,
else to the closest item above it before a blank line.

```markdown
"build the importer"(todo)
- parse the CSV
- "a 10k-row file imports in under 5 seconds"(outcome)

"add an error filter"(todo) "only errors are shown"(outcome)
```

`/notes:to-tickets` shows `build the importer (1 scope item, 1 outcome)`, and
warns about any outcome that belongs to no item or whose item is already filed.

### Titles and checklists

- **Long text:** when a marker's text is longer than a title can be (80
  characters), `/notes:to-tickets` writes a short title for it. You see it
  next to the full text before anything is filed. The full text goes in the
  ticket's description and its checklist.
- **No scope:** a ticket without scope lines still gets a one-line checklist,
  its own text. No ticket has an empty description or checklist.

### Scope

The lines straight after a marked line that start with a bullet or a dash
(`-`, `–`, `—`, `•`, `·`, `*`) are its scope: the things to do within it.
They become the ticket's checklist, keeping any `[x]`, and are never filed as
tickets of their own. A blank line, or any line that doesn't start with a
bullet or dash, ends the scope.

```markdown
We need "build the importer"(todo) soon
- parse the CSV
– map the columns
• [x] pick a library

This line is not part of it.
```

### A full sample

A note, `observatory.md`:

```markdown
# Observatory

Planning call today. We agreed to "add an error filter to the timeline"(todo)
- filter by status code
- filter by agent name
– keep the filter in the URL

Nice to have: "dark mode for the dashboard"(optional)
- follow the OS setting

I'm currently "wiring the Neon branch per PR"(WIP), and yesterday I "shipped the session list"(+).
This line has no bullet, so it is not part of anything.

"write the README"(TODO)
```

`/notes:to-tickets` turns it into five tickets, all assigned to you:

| Ticket | Column | Checklist and extras |
| --- | --- | --- |
| add an error filter to the timeline | Backlog | Checklist: filter by status code, filter by agent name, keep the filter in the URL |
| write the README | Backlog | Checklist: write the README |
| dark mode for the dashboard | In Definition | "Marked optional", checklist: follow the OS setting |
| wiring the Neon branch per PR | In progress | Checklist: wiring the Neon branch per PR |
| shipped the session list | Done, closed as completed | Checklist: shipped the session list, ticked |

The bullets aren't tickets of their own: each scope becomes its ticket's task
list. The blank line ends the first scope, so "Nice to have…" starts afresh.
The line without a bullet is ignored. Each ticket's body opens with where it
came from, then quotes the sentence. Here is the first one:

```markdown
From my notes: **Observatory** (`observatory.md`, line 3, TODO).

add an error filter to the timeline

> Planning call today. We agreed to add an error filter to the timeline

**Checklist**

- [ ] filter by status code
- [ ] filter by agent name
- [ ] keep the filter in the URL
```

After filing, each of the five is replaced by a link to its ticket, with its
scope folded into the ticket:

```markdown
# Observatory

→ [#11 add an error filter to the timeline](https://github.com/shulginilya/ai-common-tasks/issues/11)

→ [#10 dark mode for the dashboard](https://github.com/shulginilya/ai-common-tasks/issues/10)

→ [#13 wiring the Neon branch per PR](https://github.com/shulginilya/ai-common-tasks/issues/13)
→ [#9 shipped the session list](https://github.com/shulginilya/ai-common-tasks/issues/9)
This line has no bullet, so it is not part of anything.

→ [#12 write the README](https://github.com/shulginilya/ai-common-tasks/issues/12)
```

The previous version is kept as `observatory.md.bak`. "Planning call today."
and "Nice to have:" were on marked lines, so they went too; their tickets
quote them. The line with two markers became two links. To keep items in the note, marked with their ticket
(`"write the README"(TODO) → shulginilya/ai-common-tasks#5`), set
`notes.py defaults --after-filing link`, or pass `export --keep` for one run.

The full description is in `skills/note-keeping/references/format.md`.

## Where tickets go

For each topic, first match wins: its front matter, then the command line,
then the saved defaults. The defaults are kept in the same `notes.json` as the
notes folder, and `set-root` leaves them alone.

```bash
python skills/note-keeping/scripts/notes.py defaults --repo shulginilya/ai-common-tasks --board "AI common tasks" --assignee @me
python skills/note-keeping/scripts/notes.py defaults     # show them
```

`--board` takes a number or the board's exact name. The assignee defaults to
`@me`, meaning you. `--assignee none` files tickets unassigned.
`--after-filing remove` (the default) replaces filed items with links to
their tickets. `--after-filing link` keeps them in place, marked with their
ticket.

## Guarantees

- **Nothing lost:** `organize` only regroups and refuses to write if a line
  would be lost or duplicated. `check before.md after.md` proves the same for
  any other edit.
  - A filed item is replaced only after its ticket exists, and always by a
    link to that ticket. The ticket holds its title, the quoted line, its
    details and its scope, and the note's previous version is kept as
    `<file>.bak`.
  - A line that still holds an unfiled marker is never replaced.
- **Nothing filed twice:** filed items become links, or in link mode are
  marked `→ #N`. Either way they're never exported again, and the batch skips
  titles that already exist. Scope lines are part of their marker's ticket,
  never tickets of their own.
- **Nothing filed unseen:** `file` refuses without `--yes`, which the skill
  passes only after you've seen the list. A topic with no repo in its front
  matter, on the command line or in the defaults is refused, never guessed.

## Try it

```bash
N=plugins/notes/skills/note-keeping/scripts/notes.py
python $N set-root "C:\Users\Ilya Shulgin\source\repos\tech_docs\notes"
python $N add --topic "Observatory" --todo "add a timeline filter for errors"
python $N status
python $N organize --file observatory.md            # preview; add --write to apply
python $N defaults --repo me/tasks --board "AI common tasks"
python $N export --out /tmp/plans                     # todo, wip and done, assigned to @me
python $N export --file ~/Desktop/meeting.md --out /tmp/plans   # just one file, anywhere
python -m tools.apkit test --plugin notes
```

## What degrades where

- **Claude Code** takes everything.
- **Codex CLI, Cursor, Gemini CLI and OpenCode** take the skills and commands.
- **Generic `.agents/skills`** takes the skills only. Both skills carry their
  scripts.
- Filing uses the shared `ticket-management` skill, which the build copies into
  this plugin. It needs an authenticated `gh` with the `project` scope.
