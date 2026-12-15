---
name: project-env
description: Reads and writes a plugin's settings, such as a database connection string, in the .env file at the root of the project's repository, which wins over the process environment; keeps .env out of git and the key listed in .env.example. Use when a plugin's setting has to be set, changed or found, when asked where a connection string or other variable lives, or when asked to set an environment variable for a plugin.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Project env

A plugin's settings live in one file, `.env`, at the root of the repository the
user works in. Every plugin that lists this skill reads it the same way, from
its own copy, so no plugin depends on another.

```bash
python scripts/envfile.py where [--dir DIR]   # the .env this project uses, and whether it exists
python scripts/envfile.py keys  [--dir DIR]   # the keys it sets, never their values
```

## Where and in what order

- **The file:** `<project root>/.env`. The root is the git top-level of the
  directory a script is given, else of `CLAUDE_PROJECT_DIR`, else of the working
  directory; outside git, that directory itself. Every script of a session finds
  the same file.
- **Committed files are ignored:** a `.env` that git tracks (in any case, so
  `.ENV` too) came with the repository, so it is skipped with a warning and never
  chooses where a plugin connects. In a repository git cannot answer for, it
  counts as committed.
- **The order:** `.env` always wins. A key it lacks, or leaves empty, comes from
  the process environment, then from the plugin's own saved config file when it
  has one.
- **The format:** `KEY=value`, `export KEY=value`, `'single'` or `"double"`
  quotes, `#` comments and blank lines, CRLF endings and a BOM. A line that is
  not `KEY=value` is skipped with a warning naming its line number, never its
  contents.

## Writing a value

A plugin's setup command saves a value with `envfile.save(KEY, value)`. It refuses
when git already tracks `.env` (untrack it with `git rm --cached .env` first). Otherwise it:

1. lists `.env` in `.gitignore`, once, before any value is written (and
   `.env.*.tmp` too when git's folder is on another drive, so a value staged
   beside `.env` is never committed);
2. makes `.env` readable by the user only (mode 0600; on Windows, its access
   list), before the value is in place;
3. adds or replaces only that key's line, keeping every other line byte for byte;
4. lists `KEY=`, with an empty value, in `.env.example`, once, so the repository
   shows which keys a clone needs without holding any of them.

## Rules

- Never read, print or copy a value out of `.env`: it holds passwords. To check
  a setting, run the plugin's own status command, which names where the value
  came from and never the value.
- Never ask the user to paste a secret into the conversation. Their plugin's
  setup asks for it at a hidden prompt and saves it here.
- Never commit `.env`. Commit `.env.example`.
- Never set a plugin's variable in Claude's `settings.json`: `.env` is the place.
