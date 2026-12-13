---
description: Set up or migrate the registry's tables (skills, agents, roles, crews) in the memory plugin's database. Safe to run again.
argument_hint: ""
model: sonnet
allowed_tools: Bash(python:*) Read
---

Set up the registry: {{ARGS}}

Run `python "{{PLUGIN_ROOT}}/skills/registry-keeping/scripts/setup_db.py"`.

Follow the `registry-keeping` skill:

- Exit 0: report the migrations it applied, or that the registry is up to date.
- Exit 1: report the message as it is and stop. When it says there is no database or no driver,
  tell the user to run `/memory:setup` first. Never ask for, print or copy the connection string,
  never edit a migration that was applied or drop a table to get past an error, and never suggest
  creating or editing a Claude settings file.
