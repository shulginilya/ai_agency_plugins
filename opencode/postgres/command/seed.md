---
description: Load this repository's skills, agents, crew roles, members and crews into the registry, and publish every plugin's built files as releases. Safe to run again - only what changed is written.
model: haiku
---

Load the registry from the ai_agency_plugins repository: $ARGUMENTS

Run `python "/home/runner/work/ai_agency_plugins/ai_agency_plugins/plugins/_shared/skills/registry/scripts/seed.py"` from the current project directory.
It takes no arguments: it always loads the whole repository.

- Exit 0: report what it printed: the counts, any record that is in the registry but not in the
  repository (those are kept; never delete one unless the user asks for that), and the `Releases:`
  line with the plugins it published. `Releases: none published, because ...` is not a failure: the
  records loaded, and releases come only from the default branch in sync with origin. Say what it
  names to fix (switch to the default branch, commit, pull or push) and run it again.
- Exit 1: report its message as it is and stop. It names what to do: run it from the
  ai_agency_plugins repository, fix the files it lists, or run `/postgres:setup` first. Do not
  change the listed files unless the user asks for that. A build that fails names its cause.

The script reads the connection string from `.env` itself. Do not open, print or copy `.env` or the
config file yourself: the password would end up in the conversation.
