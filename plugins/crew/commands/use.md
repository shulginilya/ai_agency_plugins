---
description: Switch this repository to a named crew — typescript (the TypeScript developer and code reviewer, the other roles as usual) or default — in one command.
argument_hint: "<crew>"
model: claude-sonnet-5-5
effort: low
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py *) Read
---

Use the crew: {{ARGS}}

Follow the `crew-workflow` skill's Roster section:

1. If no crew is named, run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which crew
   to use: `default` or `typescript`.
2. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py use <crew>` and report what it printed: the crew, the single-role
   changes it dropped, and any plugin that is not installed with the command that installs it. Never
   install one yourself. When it says to check the plugins instead, check that each one's commands are
   available in this session, and name those that are not.
   Exit 1: there is no such crew; say which exist, in its words, and stop. Exit 2: say why and stop;
   never rewrite an unreadable `.claude/crew.json` yourself.
3. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. Unless nothing changed, say that
   `.claude/crew.json` changed and is not committed: commit it with the repository's next change, or on
   its own. Never push it yourself.
