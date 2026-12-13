"""Where the registry finds its database and driver: the memory plugin's, so there is one connection
string and one driver to set up.

The connection string is AI_AGENCY_MEMORY_URI when it is set, else the one /memory:setup saved in
memory's config file. Nothing here prints or writes it: every message goes through redact().
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import List, Mapping, Optional

ENV_URI = "AI_AGENCY_MEMORY_URI"


def _base(env: Mapping[str, str], variable: str, *fallback: str) -> Path:
    value = env.get(variable)
    if value:
        return Path(value)
    home = env.get("HOME") or env.get("USERPROFILE")
    return (Path(home) if home else Path.home()).joinpath(*fallback)


def memory_config(env: Mapping[str, str] = os.environ) -> Path:
    """The file /memory:setup keeps the connection string in."""
    return _base(env, "XDG_CONFIG_HOME", ".config") / "ai-agency" / "memory.json"


def memory_venv(env: Mapping[str, str] = os.environ) -> Path:
    """The environment /memory:setup installs the Postgres driver into."""
    return _base(env, "XDG_DATA_HOME", ".local", "share") / "ai-agency" / "memory" / "venv"


def uri(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """The connection string, or None. A config file that cannot be read counts as none; it is never quoted."""
    if env.get(ENV_URI):
        return env[ENV_URI]
    try:
        data = json.loads(memory_config(env).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    value = data.get("uri") if isinstance(data, dict) else None
    return value if isinstance(value, str) and value else None


def add_driver_path(env: Mapping[str, str] = os.environ) -> None:
    """Make the driver memory's setup installed importable here."""
    venv = memory_venv(env)
    for path in list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages")):
        if str(path) not in sys.path:
            sys.path.append(str(path))


def redact(text: str) -> str:
    """The text with any connection-string password, and any password= setting, removed."""
    text = re.sub(r"(://[^\s/:@]*:)[^\s/@]*@", r"\1***@", text)
    return re.sub(r"(?i)(password=)[^\s&]*", r"\1***", text)


def statements(text: str) -> List[str]:
    """A migration file's statements: each ends with a semicolon at the end of a line. Comment lines are
    dropped, so a semicolon inside one never splits a statement."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("--")]
    out, current = [], []
    for line in lines:
        current.append(line)
        if line.rstrip().endswith(";"):
            statement = "\n".join(current).strip()[:-1].strip()
            if statement:
                out.append(statement)
            current = []
    rest = "\n".join(current).strip()
    if rest:
        out.append(rest)
    return out
