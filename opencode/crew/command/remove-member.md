---
description: Take a crew role, or one member of a role, off this repository's crew (designer, qa, typescript-developer); the plugin stays installed.
model: claude-sonnet-5-5
---

Remove from the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. If no role or member is named, run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which to take off.
2. Say what changes. A role: from the Roster section's table for it, which steps are skipped and who
   makes its card moves. A member: it is its role's one member, so its role is off the same way. Then run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py remove <role | plugin>`.
   Exit 1: say why, in its words, and stop. Exit 2: say why and stop; never rewrite an unreadable
   `.claude/crew.json` yourself.
3. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. The plugin stays installed and keeps working in other
   repositories. Say: The change applies now, here and in this repository's ticket worktrees; git does
   not list `.claude/crew.json`, so there is nothing to commit. `/crew:add-member <plugin>` puts it back.
