---
name: project-env
description: Reads and writes a plugin's settings, such as a database connection string, in the one .env file at the root of the ai_agency_plugins repository, which every installed plugin reads whatever project is open and which wins over the process environment; keeps .env out of git and the key listed in .env.example. Use when a plugin's setting has to be set, changed or found, when asked where a connection string or other variable lives, or when asked to set an environment variable for a plugin.
license: MIT
metadata:
  author: ilya-shulgin
  version: "0.1.0"
---

# Project env

Every plugin's settings live in one file, `.env`, at the root of the
ai_agency_plugins repository. Every plugin that lists this skill reads it the
same way, from its own copy, so no plugin depends on another. The project the
user is working in never gets a `.env` of its own.

```bash
python scripts/envfile.py where   # the .env every plugin uses, and whether it exists
python scripts/envfile.py keys    # the keys it sets, never their values
```

## Where and in what order

- **The file:** `<ai_agency_plugins root>/.env`. The root is
  `AI_AGENCY_PLUGINS_DIR` when it names a folder that exists, else the folder
  `python -m tools.apkit install` recorded in
  `<XDG_CONFIG_HOME or ~/.config>/ai-agency/plugins-repo.json`. Install keeps a
  recorded folder that still exists, so installing from a worktree does not move
  it; `install --record-root` does. With neither, as after a marketplace
  install, there is no `.env`: values come from the environment, then the
  plugin's own config.
- **Predefined:** the repository ships `.env.example`, listing every key a plugin
  reads with no value, and `.env` in `.gitignore`. Copy `.env.example` to `.env`
  and fill in what you use. A test fails when a plugin reads a key
  `.env.example` does not list.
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
when no ai_agency_plugins folder is known (the plugin then keeps the value in its
own config) and when git already tracks `.env` (untrack it with `git rm --cached
.env` first). Otherwise it:

1. makes sure `.gitignore` lists `.env` before any value is written (it ships
   that way, and `.env.*.tmp` too, so a value staged beside `.env` is never
   committed);
2. makes `.env` readable by the user only (mode 0600; on Windows, its access
   list), before the value is in place;
3. adds or replaces only that key's line, keeping every other line byte for byte;
4. makes sure `.env.example` lists `KEY=`, with an empty value, so the
   repository shows which keys a clone needs without holding any of them.

## Rules

- Never read, print or copy a value out of `.env`: it holds passwords. To check
  a setting, run the plugin's own status command, which names where the value
  came from and never the value.
- Never ask the user to paste a secret into the conversation. Their plugin's
  setup asks for it at a hidden prompt and saves it here.
- Never commit `.env`. Commit `.env.example`.
- Never set a plugin's variable in Claude's `settings.json`: `.env` is the place.
