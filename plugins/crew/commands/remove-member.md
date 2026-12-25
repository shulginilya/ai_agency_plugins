---
description: Take a crew role, or one member of a role, off this repository's crew (designer, qa, typescript-developer); the plugin stays installed.
argument_hint: "<role | plugin>"
model: claude-sonnet-5-5
effort: low
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py *) Read
---

Remove from the crew: {{ARGS}}

Follow the `crew-workflow` skill's Roster section:

1. If no role or member is named, run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which to take off.
2. Say what changes. A role: from the Roster section's table for it, which steps are skipped and who
   makes its card moves. One member of a role: the others take its work. `developer` names the role, so
   it takes every developer off. Then run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py remove <role | plugin>`.
   Exit 1: say why, in its words, and stop. Exit 2: say why and stop; never rewrite an unreadable
   `.claude/crew.json` yourself.
3. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. The plugin stays installed and keeps working in other
   repositories. Say that `.claude/crew.json` changed and is not committed: commit it with the
   repository's next change, or on its own. Never push it yourself. `/crew:add-member <plugin>`
   puts it back.
