---
description: Take a crew role off this repository's crew (designer, qa, code-reviewer, any role); its steps are skipped, the plugin stays installed.
model: claude-sonnet-5-5
---

Remove from the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. If no role is named, run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/crew/skills/crew-workflow/scripts/roster.py show` and ask which role to take off.
2. Say what changes, from the Roster section's table for that role: which steps are skipped and who
   makes its card moves. Then run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/crew/skills/crew-workflow/scripts/roster.py remove <role>`.
   Exit 1: say why, in its words, and stop. Exit 2: say why and stop; never rewrite an unreadable
   `.claude/crew.json` yourself.
3. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/crew/skills/crew-workflow/scripts/roster.py show` and report the crew. The plugin stays installed and keeps working in other
   repositories. Say that `.claude/crew.json` changed and is not committed: commit it with the
   repository's next change, or on its own. Never push it yourself. `/crew:add-member <plugin>`
   puts the role back.
