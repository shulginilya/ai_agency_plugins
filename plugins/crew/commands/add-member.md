---
description: Put a plugin on this repository's crew — a member with its own specialty beside a role's others (typescript-code-reviewer as a second code reviewer), or with --only as the role's one member.
argument_hint: "<plugin> [role] [--only]"
model: claude-sonnet-5-5
effort: low
allowed_tools: Bash(python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py *) Read
---

Add to the crew: {{ARGS}}

Follow the `crew-workflow` skill's Roster section:

1. If no plugin is named, run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which plugin to add.
2. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py add <plugin>`, with `--role <role>` when a role was named,
   and `--only` only when the Captain asked to replace the role's members.
   Exit 1: say why, in its words (the plugin declares no crew role, fills another one, or the role already
   has a member with its specialty), and stop.
   Exit 2: say why and stop; never rewrite an unreadable `.claude/crew.json` yourself.
3. Check the plugin's commands are available in this session. If they are not, tell the
   Captain it is not installed: from the plugins repository,
   `python -m tools.apkit install <plugin> --target claude-code`, then `/reload-plugins`.
4. Run `python {{PLUGIN_ROOT}}/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. Say that `.claude/crew.json` changed and is not
   committed: commit it with the repository's next change, or on its own. Never push it yourself.
