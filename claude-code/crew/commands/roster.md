---
description: Show this repository's crew — which plugin fills each crew role, which roles are off, and the commands each step runs.
model: claude-sonnet-5-5
effort: low
allowed-tools: Bash(python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py show*) Read
---

Show the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py show` from the repository and show its table as it printed it,
   with the note under it.
2. Exit 2: say why, in its words. A `.claude/crew.json` that can't be read means the default
   crew applies until it is fixed or deleted; never rewrite it yourself.
3. Change nothing. To change the crew: `/crew:add-member <plugin>` or `/crew:remove-member <role>`.
