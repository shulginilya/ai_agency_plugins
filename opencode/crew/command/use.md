---
description: Switch this repository to a named crew — typescript (the TypeScript developer and code reviewer, the other roles as usual) or default — in one command.
model: claude-sonnet-5-5
---

Use the crew: $ARGUMENTS

Follow the `crew-workflow` skill's Roster section:

1. If no crew is named, run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` (the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed), and ask which crew
   to use: `default` or `typescript`.
2. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py use <crew>` and report what it printed: the crew, the single-role
   changes it dropped, and any plugin that is not installed with the command that installs it. Never
   install one yourself. When it says to check the plugins instead, check that each one's commands are
   available in this session, and name those that are not.
   Exit 1: there is no such crew; say which exist, in its words, and stop. Exit 2: say why and stop;
   never rewrite an unreadable `.claude/crew.json` yourself.
3. Run `python /home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/crew-workflow/scripts/roster.py show` and report the crew: the Captain does not see what a script prints, so show its output to them whole, in a code block, exactly as it printed. Unless nothing changed, say: The change applies now, here and in this repository's ticket worktrees; git does not list `.claude/crew.json`, so there is nothing to commit.
