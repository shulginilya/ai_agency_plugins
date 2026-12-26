---
description: Load this repository's skills, agents, crew roles, members and crews into the registry. Safe to run again - only what changed is written.
model: haiku
---

Load the registry from the ai_agency_plugins repository: $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/registry/scripts/seed.py"` from the current project directory.
It takes no arguments: it always loads the whole repository.

- Exit 0: report what it printed: the counts, and any record that is in the registry but not in the
  repository. Those are kept. Never delete one unless the user asks for that.
- Exit 1: report its message as it is and stop. It names what to do: run it from the
  ai_agency_plugins repository, fix the files it lists, or run `/postgres:setup` first. Do not
  change the listed files unless the user asks for that.

The script reads the connection string from `.env` itself. Do not open, print or copy `.env` or the
config file yourself: the password would end up in the conversation.
