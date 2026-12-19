---
description: Put a plugin on this repository's crew — a role's default member back, or a replacement for a role (typescript-code-reviewer as the code reviewer).
argument-hint: <plugin> [role]
model: claude-sonnet-5-5
effort: low
allowed-tools: Bash(python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py *) Read
---

Add to the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. If no plugin is named, run `python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py show` and ask which plugin to add.
2. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py add <plugin>`, with `--role <role>` when a role was named.
   Exit 1: say why, in its words (the plugin declares no crew role, or fills another one), and stop.
   Exit 2: say why and stop; never rewrite an unreadable `.claude/crew.json` yourself.
3. Check the plugin's commands it printed are available in this session. If they are not, tell the
   Captain it is not installed: from the plugins repository,
   `python -m tools.apkit install <plugin> --target claude-code`, then `/reload-plugins`.
4. Run `python ${CLAUDE_PLUGIN_ROOT}/skills/crew-workflow/scripts/roster.py show` and report the crew. Say that `.claude/crew.json` changed and is not
   committed: commit it with the repository's next change, or on its own. Never push it yourself.
