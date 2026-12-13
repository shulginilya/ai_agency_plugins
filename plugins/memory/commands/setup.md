---
description: Set up persistent memory - the driver, your Neon (Postgres) connection string, the tables. Safe to run again.
argument_hint: "[--connect]"
model: sonnet
allowed_tools: Bash(python:*) Read
---

Set up memory: {{ARGS}}

Run `python "{{PLUGIN_ROOT}}/skills/memory-keeping/scripts/setup_db.py"` with a timeout of 10
minutes: the first run installs the Postgres driver.

- With `--connect`, or when it stops because it needs the connection string: do not run it again
  yourself. The string is asked for at a hidden prompt, which needs the user's own terminal: tell
  the user to run `python "{{PLUGIN_ROOT}}/skills/memory-keeping/scripts/setup_db.py" {{ARGS}}` in
  a terminal outside Claude Code (or `! python "{{PLUGIN_ROOT}}/skills/memory-keeping/scripts/setup_db.py" {{ARGS}}`
  in Claude Code, where that can prompt), and that the string is the one the Neon console shows
  under Connect (`postgresql://...`).
- Exit 0: report what it changed, or that nothing changed. When something
  changed, tell the user to restart the session (or run `/reload-plugins`).
- Exit 1: report the message as it is and stop. Never delete a table or the
  config file to get past it, and never run `sudo`: give the user the command
  to run.

Never ask the user to paste the connection string into the conversation, and never read, print or
copy the config file: it holds the database password.

Those two commands are the only routes to give: never invent another. Never suggest creating,
replacing or overwriting a Claude settings file (`~/.claude/settings.json` or a project's), and
never edit a settings file yourself: it holds the user's hooks, permissions and plugins, and a file
that looks empty rarely is.

If the user would rather set `AI_AGENCY_MEMORY_URI` in `settings.json` in their Claude config
directory (`$CLAUDE_CONFIG_DIR`, or `~/.claude` by default), give them these steps to do themselves:
back the file up (`cp ~/.claude/settings.json ~/.claude/settings.json.bak`), add the one key to its
existing `env` block (creating only that block if there is none) and keep everything else as it is,
make the file private (`chmod 600 ~/.claude/settings.json` on macOS and Linux;
`icacls "$HOME\.claude\settings.json" /inheritance:r /grant:r "${env:USERNAME}:F"` in Windows
PowerShell), then restart Claude Code and run `/memory:setup` again.
