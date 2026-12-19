#!/usr/bin/env python3
"""Settings from the one .env at the ai_agency_plugins root. Standard library only, so any plugin can carry it.

    envfile.py where          the .env every plugin uses
    envfile.py keys           the keys it sets, never their values

The root is AI_AGENCY_PLUGINS_DIR, else the folder `python -m tools.apkit
install` recorded in <XDG_CONFIG_HOME or ~/.config>/ai-agency/plugins-repo.json;
with neither (a plugin installed from a marketplace) there is no .env. The
project Claude is working in never matters. A value in .env always wins over
the process environment; an empty value counts as unset.

save() writes one key: it creates .env readable by the user only, adds or
replaces only that key's line and keeps every other line byte for byte, lists
.env in .gitignore and the key, empty, in .env.example. Nothing here ever
prints a value: a line it cannot read is named by its number only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

FILE = ".env"
ROOT_VARIABLE = "AI_AGENCY_PLUGINS_DIR"
POINTER = "plugins-repo.json"
EXAMPLE = ".env.example"
GITIGNORE = ".gitignore"
STAGED = ".env.*.tmp"  # the name a value is staged under beside .env, listed in .gitignore before it is used
KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
LINE = re.compile(r"\s*(?:export\s+)?([^=\s]*)\s*=\s*(.*?)\s*\Z", re.S)
PLAIN = re.compile(r"[^\s'\"#\\]*\Z")
WINDOWS = os.name == "nt"
ESCAPES = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "$": "$"}

Warn = Callable[[str], None]


class EnvFileError(Exception):
    """.env cannot be read or written. The message never quotes a value."""


def _stderr(message: str) -> None:
    print("warning: %s" % message, file=sys.stderr)


def _git(directory: Path, *args: str) -> Optional[str]:
    """git's output, or None when git is missing, fails or this is no repository."""
    try:
        done = subprocess.run(["git", "-C", str(directory), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _tracked(root: Path) -> bool:
    """True when git already tracks root/.env in any case (.ENV is the same file on macOS and Windows), so
    .gitignore would not keep a value out of the next commit. In a repository git cannot answer for (missing,
    timed out, refusing a repository another account owns), it counts as tracked: never trusted, never written."""
    found = _git(root, "ls-files", "-z")  # no pathspec: its magic can be switched off (GIT_LITERAL_PATHSPECS)
    if found is None:
        return any((folder / ".git").exists() for folder in (root, *root.resolve().parents))
    return any(name.lower() == FILE for name in found.split("\0"))


def pointer_path(env: Mapping[str, str] = os.environ) -> Path:
    """Where install records the ai_agency_plugins root: <XDG_CONFIG_HOME or ~/.config>/ai-agency/plugins-repo.json."""
    base = env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "ai-agency" / POINTER


def record_root(root: Path, env: Mapping[str, str] = os.environ) -> Path:
    """Record root as the ai_agency_plugins root, so installed plugins find its .env; the record holds no secret."""
    pointer = pointer_path(env)
    pointer.parent.mkdir(parents=True, exist_ok=True)
    _write(pointer, json.dumps({"root": str(Path(root).resolve())}, indent=2) + "\n")
    return pointer


def recorded_root(env: Mapping[str, str] = os.environ) -> Optional[Path]:
    """The folder install recorded, when the record names one that exists."""
    try:
        named = json.loads(pointer_path(env).read_text(encoding="utf-8")).get("root")
    except (OSError, UnicodeError, ValueError, AttributeError):
        return None
    return Path(named) if isinstance(named, str) and named and Path(named).is_dir() else None


def repo_root(env: Mapping[str, str] = os.environ) -> Optional[Path]:
    """The folder .env sits in: AI_AGENCY_PLUGINS_DIR when it names a folder that exists, else the recorded root;
    None when neither does. A variable naming no folder never switches the recorded .env off."""
    named = env.get(ROOT_VARIABLE)
    if named and Path(named).is_dir():
        return Path(named)
    return recorded_root(env)


def path(env: Mapping[str, str] = os.environ) -> Optional[Path]:
    root = repo_root(env)
    return root / FILE if root is not None else None


def _value(raw: str) -> Optional[str]:
    """The value a line's right-hand side stands for; None when it cannot be read."""
    if raw[:1] == "'":
        end = raw.find("'", 1)
        if end < 0 or raw[end + 1:].strip()[:1] not in ("", "#"):
            return None
        return raw[1:end]
    if raw[:1] == '"':
        out, at = [], 1
        while at < len(raw):
            char = raw[at]
            if char == "\\" and at + 1 < len(raw):
                out.append(ESCAPES.get(raw[at + 1], "\\" + raw[at + 1]))
                at += 2
                continue
            if char == '"':
                return "".join(out) if raw[at + 1:].strip()[:1] in ("", "#") else None
            out.append(char)
            at += 1
        return None
    return re.split(r"\s#", raw, 1)[0].rstrip()  # a # starts a comment only after a space


def parse(text: str, warn: Warn = _stderr, name: str = FILE) -> Dict[str, str]:
    """The keys and values in a .env text; the last of a repeated key wins."""
    found: Dict[str, str] = {}
    for number, line in enumerate(text.lstrip("﻿").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = LINE.match(line)
        value = _value(match.group(2)) if match and KEY.match(match.group(1)) else None
        if value is None:
            warn("%s line %d is not KEY=value and was skipped" % (name, number))
            continue
        found[match.group(1)] = value
    return found


def read(env: Mapping[str, str] = os.environ, warn: Warn = _stderr) -> Dict[str, str]:
    """Every key the plugins repo's .env sets; empty when no root is known, there is no file, it cannot be read,
    or git tracks it (a .env that came with a clone was written by someone else, and must not choose where a
    plugin connects)."""
    root = repo_root(env)
    if root is None:
        return {}
    file = root / FILE
    if not file.exists():
        return {}
    if _tracked(root):
        warn("%s is committed to git, so it was ignored: untrack it with `git rm --cached .env` if it is yours"
             % file)
        return {}
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        warn("%s cannot be read (%s) and was skipped" % (file, type(exc).__name__))
        return {}
    return parse(text, warn, str(file))


def lookup(name: str, env: Mapping[str, str] = os.environ, warn: Warn = _stderr):
    """(value, where it came from): .env first, then the environment; (None, None) when neither sets it."""
    value = read(env, warn).get(name)
    if value:
        return value, str(path(env))
    if env.get(name):
        return env[name], "environment"
    return None, None


def get(name: str, env: Mapping[str, str] = os.environ, warn: Warn = _stderr) -> Optional[str]:
    return lookup(name, env, warn)[0]


def source(name: str, env: Mapping[str, str] = os.environ, warn: Warn = _stderr) -> Optional[str]:
    """The .env path or "environment", whichever gives the value; None when neither does."""
    return lookup(name, env, warn)[1]


def _line(name: str, value: str) -> str:
    if "\n" in value or "\r" in value:
        raise EnvFileError("a value for %s holds a line break and cannot be written to %s" % (name, FILE))
    if PLAIN.match(value):
        return "%s=%s" % (name, value)
    if "'" not in value:
        return "%s='%s'" % (name, value)
    return '%s="%s"' % (name, value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$"))


def _key_of(line: str) -> Optional[str]:
    match = LINE.match(line)
    return match.group(1) if match and not line.lstrip().startswith("#") else None


def _split(text: str) -> List[str]:
    return text.splitlines(True)


def _newline(lines: List[str]) -> str:
    return "\r\n" if lines and lines[0].endswith("\r\n") else "\n"


def _umask_mode() -> int:
    mask = os.umask(0o022)
    os.umask(mask)
    return 0o666 & ~mask


def _user_sid() -> Optional[str]:
    """The current Windows account's SID (S-1-5-...), which icacls takes with no name lookup; None when unknown."""
    try:
        done = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.findall(r'"(S-1-[0-9-]+)"', done.stdout) if done.returncode == 0 else []
    return found[-1] if found else None


def _icacls(args: List[str]) -> int:
    try:
        return subprocess.run(args, capture_output=True, timeout=30, check=False).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _git_dir(directory: Path) -> Optional[Path]:
    """The repository's own folder (.git, or .git/worktrees/<name> for a worktree); None outside git."""
    found = (_git(directory, "rev-parse", "--absolute-git-dir") or "").strip()
    return Path(found) if found else None


def _same_device(one: Path, other: Path) -> bool:
    try:
        return os.stat(str(one)).st_dev == os.stat(str(other)).st_dev
    except OSError:
        return False


def _staging(root: Path) -> Path:
    """Where .env's new contents are staged: the repository's own folder when it is on the same filesystem as root
    (os.replace cannot cross one), else root itself, under a name .gitignore lists (STAGED)."""
    folder = _git_dir(root)
    return folder if folder is not None and _same_device(folder, root) else root


def _write_private(file: Path, text: str, staging: Path) -> None:
    """Replace .env in one step with a file that is the user's own (mode 0600; on Windows its access list, granted
    to the account's SID) before the value goes in. Replacing, never writing through, means a .env that links
    elsewhere (.env -> .env.development) is swapped for a file of its own and the target is never touched, and a
    failed write leaves .env as it was. The new file is staged in the repository's own folder, so one a hard kill
    leaves behind is never one git would commit."""
    try:
        handle, temporary = tempfile.mkstemp(dir=str(staging), prefix=FILE + ".", suffix=".tmp")
    except OSError as exc:
        raise EnvFileError("could not write %s: %s" % (file, exc.strerror or type(exc).__name__))
    try:
        os.chmod(temporary, 0o600)
        if WINDOWS:
            sid = _user_sid()
            if not sid or _icacls(["icacls", temporary, "/inheritance:r", "/grant:r", "*%s:F" % sid]) != 0:
                raise EnvFileError("could not make %s readable by you only, so nothing was written to it" % file)
        data = memoryview(text.encode("utf-8"))
        while data:
            data = data[os.write(handle, data):]
        os.fsync(handle)
        os.close(handle)
        handle = -1
        os.replace(temporary, str(file))
    except OSError as exc:
        raise EnvFileError("could not write %s: %s" % (file, exc.strerror or type(exc).__name__))
    finally:
        if handle >= 0:
            os.close(handle)
        if os.path.exists(temporary):
            os.unlink(temporary)


def _write(file: Path, text: str) -> None:
    """Replace a public file (.gitignore, .env.example) in one step, keeping its mode, or the usual one when new."""
    try:
        mode = file.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = _umask_mode()
    handle, temporary = tempfile.mkstemp(dir=str(file.parent), prefix=file.name + ".")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(text)
        os.chmod(temporary, mode)
        os.replace(temporary, str(file))
    except OSError as exc:
        raise EnvFileError("could not write %s: %s" % (file, exc.strerror or type(exc).__name__))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read_text(file: Path) -> str:
    try:
        return file.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeError) as exc:
        raise EnvFileError("%s cannot be read (%s)" % (file, type(exc).__name__))


def _append(text: str, line: str) -> str:
    lines = _split(text)
    newline = _newline(lines)
    if text and not text.endswith(("\n", "\r")):
        text += newline
    return text + line + newline


def _with_key(text: str, name: str, line: str) -> str:
    """The text with name's first line replaced by line and any later one dropped; appended when absent."""
    out, done = [], False
    for each in _split(text):
        if _key_of(each.rstrip("\r\n").lstrip("﻿")) != name:
            out.append(each)
        elif not done:
            ending = each[len(each.rstrip("\r\n")):]
            out.append(("﻿" if each.startswith("﻿") else "") + line + ending)
            done = True
    return "".join(out) if done else _append(text, line)


def save(name: str, value: str, env: Mapping[str, str] = os.environ) -> Path:
    """Write name=value to the plugins repo's .env; make sure .gitignore lists .env and .env.example lists name=,
    empty (both ship that way, so this changes them only when someone took a line out)."""
    if not KEY.match(name):
        raise EnvFileError("%r is not a variable name" % name)
    line = _line(name, value)
    root = repo_root(env)
    if root is None:
        raise EnvFileError("no ai_agency_plugins folder is known, so there is no .env to write: run `python -m "
                           "tools.apkit install` from that folder, or set %s to it" % ROOT_VARIABLE)
    file = root / FILE
    if _tracked(root):
        raise EnvFileError("git already tracks %s, so a value written there would be committed: untrack it first "
                           "with `git rm --cached .env` (the file stays), then run setup again" % file)
    staging = _staging(root)
    ignore = root / GITIGNORE  # settled first: a value is never written to a file git does not ignore
    text = _read_text(ignore)
    if not any(each.strip() in (FILE, "/" + FILE) for each in text.splitlines()):
        text = _append(text, FILE)
        _write(ignore, text)
    if staging == root and _git_dir(root) is not None and STAGED not in [each.strip() for each in text.splitlines()]:
        _write(ignore, _append(text, STAGED))
    _write_private(file, _with_key(_read_text(file), name, line), staging)

    example = root / EXAMPLE
    text = _read_text(example)
    if not any(_key_of(each) == name for each in text.splitlines()):
        _write(example, _append(text, name + "="))
    return file


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("where", "keys"))
    args = parser.parse_args(argv)
    file = path(os.environ)
    if file is None:
        print("no ai_agency_plugins folder is known: run `python -m tools.apkit install` from it, or set %s"
              % ROOT_VARIABLE)
    elif args.action == "where":
        print("%s (%s)" % (file, "exists" if file.is_file() else "not there yet"))
    else:
        for key in sorted(read(os.environ)):
            print(key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
