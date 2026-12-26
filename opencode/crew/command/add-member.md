---
description: Put a plugin on this repository's crew as its role's one member, in place of the one there (typescript-code-reviewer for code-reviewer).
model: claude-sonnet-5-5
---

Add to the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. If no plugin is named, run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which plugin to add.
2. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py add <plugin>`, with `--role <role>` when a role was named.
   Every crew role has one member, so it replaces the role's member; say which one, as it printed.
   Exit 1: say why, in its words (the plugin declares no crew role, or fills another one), and stop.
   Exit 2: say why and stop; never rewrite an unreadable `.claude/crew.json` yourself.
3. Check the plugin's commands are available in this session. If they are not, tell the
   Captain it is not installed: from the plugins repository,
   `python -m tools.apkit install <plugin> --target claude-code`, then `/reload-plugins`.
4. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. Say: The change applies now, here and in this repository's ticket worktrees; git does not list `.claude/crew.json`, so there is nothing to commit.
