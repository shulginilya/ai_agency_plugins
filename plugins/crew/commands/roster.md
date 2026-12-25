---
description: Show this repository's crew — which plugins fill each crew role, their specialties, which roles are off, and the commands each step runs.
argument_hint: ""
model: claude-sonnet-5-5
effort: low
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show*) Read
---

Show the crew: {{ARGS}}

Follow the `crew-workflow` skill's Roster section:

1. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` from the repository (`show --steps` when
   the Captain asks for the commands). The Captain does not see what a script prints: show all of it to them
   in a code block, exactly as it printed: the crew in use with the roles changed on top of it, the table,
   and the note under it. Never summarize, shorten or cut it, and add at most one line after it.
2. Exit 2: say why, in its words. A `.claude/crew.json` that can't be read means the default
   crew applies until it is fixed or deleted; never rewrite it yourself.
3. Change nothing. To change the crew: `/crew:use <crew>` for a whole one, `/crew:add-member <plugin>` or `/crew:remove-member <role | plugin>`.
