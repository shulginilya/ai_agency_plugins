#!/usr/bin/env python3
"""Settings from a .env file in the project root. Standard library only, so any plugin can carry it.

    envfile.py where [--dir DIR]          the .env this project uses
    envfile.py keys  [--dir DIR]          the keys it sets, never their values

The project root is the directory the caller names, else CLAUDE_PROJECT_DIR, else
the git top-level of the working directory, else the working directory. A value
in .env always wins over the process environment; an empty value counts as unset.

save() writes one key: it creates .env readable by the user only, adds or
replaces only that key's line and keeps every other line byte for byte, lists
.env in .gitignore and the key, empty, in .env.example. Nothing here ever
prints a value: a line it cannot read is named by its number only.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

FILE = ".env"
EXAMPLE = ".env.example"
GITIGNORE = ".gitignore"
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


def _git_top(directory: Path) -> Optional[Path]:
    top = (_git(directory, "rev-parse", "--show-toplevel") or "").strip()
    return Path(top) if top else None


def _tracked(root: Path) -> bool:
    """True when git already tracks root/.env in any case (.ENV is the same file on macOS and Windows), so
    .gitignore would not keep a value out of the next commit. In a repository git cannot answer for (missing,
    timed out, refusing a repository another account owns), it counts as tracked: never trusted, never written."""
    found = _git(root, "ls-files", "--", ":(icase)" + FILE)
    if found is None:
        return (root / ".git").exists()
    return bool(found.strip())


def project_root(env: Mapping[str, str] = os.environ, directory: Optional[Path] = None) -> Path:
    """The folder .env sits in: the git top-level of the given directory, else of CLAUDE_PROJECT_DIR, else of
    the working directory; outside git, that directory itself. Every caller gets the same answer for one session."""
    if directory is not None:
        start = Path(directory)
    elif env.get("CLAUDE_PROJECT_DIR"):
        start = Path(env["CLAUDE_PROJECT_DIR"])
    else:
        start = Path.cwd()
    return _git_top(start) or start


def path(env: Mapping[str, str] = os.environ, directory: Optional[Path] = None) -> Path:
    return project_root(env, directory) / FILE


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


def read(env: Mapping[str, str] = os.environ, directory: Optional[Path] = None,
         warn: Warn = _stderr) -> Dict[str, str]:
    """Every key the project's .env sets; empty when there is none, it cannot be read, or git tracks it (a .env
    that came with a clone was written by someone else, and must not choose where a plugin connects)."""
    root = project_root(env, directory)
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


def lookup(name: str, env: Mapping[str, str] = os.environ, directory: Optional[Path] = None,
           warn: Warn = _stderr):
    """(value, where it came from): .env first, then the environment; (None, None) when neither sets it."""
    value = read(env, directory, warn).get(name)
    if value:
        return value, str(project_root(env, directory) / FILE)
    if env.get(name):
        return env[name], "environment"
    return None, None


def get(name: str, env: Mapping[str, str] = os.environ, directory: Optional[Path] = None,
        warn: Warn = _stderr) -> Optional[str]:
    return lookup(name, env, directory, warn)[0]


def source(name: str, env: Mapping[str, str] = os.environ, directory: Optional[Path] = None,
           warn: Warn = _stderr) -> Optional[str]:
    """The .env path or "environment", whichever gives the value; None when neither does."""
    return lookup(name, env, directory, warn)[1]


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


def _write(file: Path, text: str, private: bool = False) -> None:
    """Replace the file in one step. A private file (.env) is always readable by the user only, on Windows by
    its access list, set before it takes the file's place; a public one (.gitignore, .env.example) keeps its mode,
    or gets the usual one when new."""
    if private:
        mode = 0o600
    else:
        try:
            mode = file.stat().st_mode & 0o777
        except FileNotFoundError:
            mode = _umask_mode()
    # staged inside .git when there is one: a file a hard kill leaves there is never committed
    staging = file.parent / ".git" if (file.parent / ".git").is_dir() else file.parent
    handle, temporary = tempfile.mkstemp(dir=str(staging), prefix=file.name + ".")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write("" if private and WINDOWS else text)
        os.chmod(temporary, mode)
        if private and WINDOWS:
            sid = _user_sid()
            if not sid or _icacls(["icacls", temporary, "/inheritance:r", "/grant:r", "*%s:F" % sid]) != 0:
                raise EnvFileError("could not make %s readable by you only, so nothing was written to it" % file)
            with open(temporary, "w", encoding="utf-8", newline="") as out:
                out.write(text)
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


def save(name: str, value: str, env: Mapping[str, str] = os.environ, directory: Optional[Path] = None) -> Path:
    """Write name=value to the project's .env, list .env in .gitignore and name=, empty, in .env.example."""
    if not KEY.match(name):
        raise EnvFileError("%r is not a variable name" % name)
    line = _line(name, value)
    root = project_root(env, directory)
    file = root / FILE
    if _tracked(root):
        raise EnvFileError("git already tracks %s, so a value written there would be committed: untrack it first "
                           "with `git rm --cached .env` (the file stays), then run setup again" % file)
    ignore = root / GITIGNORE  # settled first: a value is never written to a .env git does not ignore
    text = _read_text(ignore)
    if not any(each.strip() in (FILE, "/" + FILE) for each in text.splitlines()):
        _write(ignore, _append(text, FILE))
    _write(file, _with_key(_read_text(file), name, line), private=True)

    example = root / EXAMPLE
    text = _read_text(example)
    if not any(_key_of(each) == name for each in text.splitlines()):
        _write(example, _append(text, name + "="))
    return file


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", choices=("where", "keys"))
    parser.add_argument("--dir", type=Path, help="the project directory (default: CLAUDE_PROJECT_DIR, else here)")
    args = parser.parse_args(argv)
    file = path(os.environ, args.dir)
    if args.action == "where":
        print("%s (%s)" % (file, "exists" if file.is_file() else "not there yet"))
    else:
        for key in sorted(read(os.environ, args.dir)):
            print(key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
