# crew

The crew's workflow, owned by no role. The role plugins (developer, scrum-master,
designer, qa, devops, code-reviewer) each do their own step; this plugin holds
what connects them: the order of the steps, the Captain's gates, and the board
the tickets move on. Removing a role plugin removes only that role's commands,
never the workflow, and each repository can take a role off its crew or give it
to other plugins without uninstalling anything (see
[This repository's crew](#this-repositorys-crew)).

## What it does

| Component | Name | Purpose |
| --- | --- | --- |
| Skill (shared) | `crew-workflow` | Runs ticket work through the crew: each step through its crew command, no asking from In Definition to In approval, never a skipped column, stops at In approval, starts QA when the Captain moves a card to QA, stops at Ready for Merge. Only crew lists it. Source: `plugins/_shared/skills/` |
| Skill (shared) | `board-setup` | Create a GitHub Projects board with the crew's columns and the `skip_approval` label, linked to the repo. Only crew lists it. Source: `plugins/_shared/skills/` |
| Skill (shared) | `ticket-management` | The board scripts `board-setup` relies on (`board.py boards`). Source: `plugins/_shared/skills/` |
| Skill (shared) | `ticket-claims` | A lock file per ticket, so two sessions never work the same one: the hook keeps the session's claims fresh and frees each once its PR is merged. Source: `plugins/_shared/skills/` |
| Command | `/create-board` | Create the board a new project's tickets go on |
| Command | `/use` | Switch this repository to a named crew: `typescript` or `default` |
| Command | `/roster` | Show this repository's crew: its name, what is changed on top of it, each role's members and their specialties, or off, and the commands their steps run |
| Command | `/add-member` | Put a plugin on a role of this repository's crew, beside its other members or (`--only`) in their place |
| Command | `/remove-member` | Take a role, or one of its members, off this repository's crew |
| Command | `/release` | Free a ticket's claim left behind by a session that is gone |
| Command | `/status` | Who works on which ticket: each claim's title, column, folder, branch and last seen, stale ones marked, and ticket worktrees no claim holds. Changes nothing |
| Hook | `SessionStart`, `UserPromptSubmit` | See below |

## The session-start hook

`scripts/crew_context.py` runs at every session start and is cached per
repository (a found board for 12 hours, "no board" for 10 minutes).

| Where the session starts | What the session is told |
| --- | --- |
| A GitHub repository whose board has the In approval and QA columns, and is linked to it or owned by its owner and holding its recent issues | One line: follow the `crew-workflow` skill for ticket work |
| A GitHub repository with no crew board | Ask the Captain in the first reply whether to create one and what to call it. Yes: `/crew:create-board <name>`, then `crew-workflow`. No: run the `--decline` command the line gives, and that repository is never asked again (`--forget` undoes it) |
| A repository the Captain declined | Nothing, until a crew board appears there |
| An unattended session (`CREW_UNATTENDED=1` set) | Never the question; still the crew-board line |
| Not a GitHub repository, offline, or without `gh` | Nothing |

A board found through the repository's issues counts only when the
repository's owner owns it, and every board title is cleaned before it is
printed, so nobody else's board can put text into a session.

## Starting QA when the Captain moves a card to QA

GitHub sends no event when a card moves on a user-owned board, so the same
script also runs on every prompt (`UserPromptSubmit`). It reads the crew
board's own cards in QA, by the board's ID (another board with the same title
is never read), filtered to QA and to this repository's open issues.

| When | What the session is told |
| --- | --- |
| Session start (also after compaction, `/clear` or resume) | Cards moved to QA that no earlier check reported: run `/qa:verify` on each, without asking |
| A prompt, at most once a minute | The same, for cards moved to QA since the last check |
| A card moved out of QA and back, even within one turn | Reported again: each card is keyed on when its Status was last set |
| Several sessions open (each in its own worktree) | Only the session whose folder holds the ticket's claim is told, once per move; with no live claim, the first session to see the move takes the claim and is told. The others say nothing. Without a usable claims folder, as for one session |
| No cached crew board, offline, without `gh`, or checked under a minute ago | Nothing. A prompt never looks the board up (a cached board ID is used whatever its age, so a long session keeps checking), and a check, failed or not, claims the minute before calling `gh`, so a prompt waits on at most one 5 s `gh` call a minute across sessions |

Only issue numbers are printed. QA starts on your next message after the move,
not while the session is idle. A card is reported once per move: if a session
ends before its QA finishes, ask for `/qa:verify #N` yourself. The QA state is
kept in `crew_qa.json`, apart from the board cache, and every cache file is
replaced atomically; a file another session is halfway through writing is left
alone rather than overwritten. After a check, cards are compared with the state
as it is then, so a card another session reported meanwhile is not reported
twice.

## Moving a merged ticket to Done

A merged PR puts its ticket in **Done**, whatever column its card is in. GitHub's
board automation only does that when the board's "Item closed" workflow is on and
the PR targeted the default branch, so the same check-ins also read the crew
board's cards that are not in Done (filtered on GitHub's side) and move to Done:

- an issue of this repository that a merged PR closes, whatever branch the PR targeted;
- a merged PR's own card.

Only a merge newer than the card's last Status change counts: a ticket the
Captain reopens and moves on after its merge stays where they put it.

**Epics** have no PR of their own, so the same check moves an epic's card to
Done, and closes the epic as completed, once every one of its sub-issues is
closed (up to 50 read per epic) and the last closed after the card's last Status
change; the session is told `crew: moved epic #N to Done`. Starting one of its
tickets moves the epic to In progress (the developer's `/start`).

| When | What happens |
| --- | --- |
| Session start, and a prompt at most once a minute | Up to 3 pages of 100 cards are read, and up to 5 cards moved within 8 s (the rest on the next check); the session is told `crew: moved #N to Done` |
| A move fails, or the board has no Done column | The session is told once to move the card to Done itself, without asking; the hook doesn't try that card again until it changes, and tries no more moves that run |
| A card already in Done, with no merged PR, or moved after its merge | Nothing |
| Offline, without `gh`, or a failed check | Nothing (a failed check still waits a minute before the next) |

The last check time and the cards handed to the session are kept in
`crew_done.json`. Moving is idempotent, so two sessions checking at once do no
harm.

## This repository's crew

Every role (developer, designer, scrum-master, qa, devops, code-reviewer) can be
taken off a repository's crew, given to another plugin, or given several members
with different specialties. The roster is the repository's checked-in
`.claude/crew.json`; a role it doesn't name keeps its default members, so
without the file the whole default crew applies.

```json
{"roles": {"designer": "off", "code-reviewer": ["code-reviewer", "typescript-code-reviewer"]}}
```

**A whole crew at once:** `/crew:use typescript` gives the repository the TypeScript developer and code
reviewer, with the other roles as usual; `/crew:use default` goes back. The file then names the crew,
`{"crew": "typescript", "roles": {}}`, and `roles` changes single roles on top of it. Switching drops
those changes and names them. The crews are in the `crew-workflow` skill's `scripts/crews.json`.

A role takes `"off"`, one member, or a list. `"developer": "developer"` means the
role's default members, `typescript-developer` included; `["developer"]` means
only that one.

| Command | What it does |
| --- | --- |
| `/crew:use typescript` | Switches to the TypeScript crew, and names any of its plugins that is not installed |
| `/crew:roster` | Shows the crew's name, the roles changed on top of it, and the crew with each member's specialty and commands, in a code block exactly as `roster.py show` prints it then every member's commands (`--brief` leaves those out) |
| `/crew:remove-member designer` | Takes the role off: `"designer": "off"` |
| `/crew:remove-member typescript-developer` | Takes one member off; the role's others take its work |
| `/crew:add-member typescript-code-reviewer` | Adds it beside code-reviewer |
| `/crew:add-member typescript-code-reviewer --only` | Makes it the role's only member |
| `/crew:add-member developer` | Puts the role's general member back; a role back at what the crew gives it leaves the file |

A role holds one member per specialty: a second one with the same specialty is
refused.

### Who takes a change

`roster.py for <paths> --role developer --step <step>` names the command that runs
the step for each path:

| The path | Goes to |
| --- | --- |
| Its nearest project file is a `package.json` | the `typescript` member |
| A folder with both a `package.json` and another project file, and any file in it that is not code | the one most of the folder's code is for |
| Its nearest project file is another one (`pyproject.toml`, `go.mod`, ...), or there is none | the general member |
| Code in another language (`.py`, `.go`, ...), or a folder mostly of it, even inside a project with a `package.json` | the general member |
| Any, for a step that covers the whole change (`tdd`, `verify`, `bisect`, `ship`, `resolve-conflicts`) | the general member |
| Any, when the role has one member | that member |

`typescript-developer` is on the default crew and is used where it is installed;
`typescript-code-reviewer` joins only where a repository adds it. With both
reviewers on the crew, a pull request that touches both kinds of code is
reviewed by both, and the stricter verdict counts.

The commands change only `.claude/crew.json` and leave it uncommitted; no plugin
is installed or uninstalled. On a crew board, the session-start line names every
role that differs from the default crew, with its members' commands, and the
`crew-workflow` skill's Roster section says what happens to each step. With QA
off the hook starts no `/qa:verify`. A file that can't be read is reported, and
the default crew applies until it is fixed.

Which plugins can fill which role is `members.json` in the `crew-workflow`
skill, compiled from each plugin's `crew` declaration (see
`integrations/crew/README.md`).

## Harnesses

- **Claude Code** takes everything, including the hook.
- Other harnesses take the skills and the command; there is no hook, so a
  session there starts `crew-workflow` only when asked for ticket work.
