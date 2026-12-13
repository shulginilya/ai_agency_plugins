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
from typing import Any, List, Mapping, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

ENV_URI = "AI_AGENCY_MEMORY_URI"
SCHEMES = ("postgresql", "postgres")
SERVICE = "a service"  # stands for the host a pg_service.conf entry names, which may be anywhere
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # a database on this machine is not sent TLS it may not speak


class ConfigError(Exception):
    """The connection string cannot be used. The message never quotes it."""


def _base(env: Mapping[str, str], variable: str, *fallback: str) -> Path:
    """As memory's memconfig._base, so both look in the same place on every platform."""
    value = env.get(variable)
    return Path(value) if value else Path.home().joinpath(*fallback)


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


def _hosts(parts: Any, query: List[Tuple[str, str]], env: Mapping[str, str]) -> List[str]:
    """Every host libpq may connect to, as memconfig._hosts reads them. An empty list means a local socket."""
    hosts = []
    for entry in parts.netloc.rsplit("@", 1)[-1].split(","):
        entry = entry.strip()
        if entry.startswith("["):
            hosts.append(entry[1:].split("]", 1)[0])
        elif entry:
            hosts.append(entry.split(":", 1)[0])
    given = [host for key, value in query if key in ("host", "hostaddr") for host in value.split(",") if host]
    hosts = [unquote(host) for host in (given or hosts)]
    if not hosts:
        hosts = [host for name in ("PGHOST", "PGHOSTADDR") for host in env.get(name, "").split(",") if host]
    if any(key == "service" and value for key, value in query) or env.get("PGSERVICE"):
        hosts.append(SERVICE)
    return hosts


def _local(host: str) -> bool:
    return host in LOCAL_HOSTS or host.startswith("/")  # a Unix socket directory


def connection(uri: str, env: Mapping[str, str] = os.environ) -> str:
    """The string to connect with, hardened exactly as memory's memconfig.connection hardens it: a host off this
    machine, with no TLS settings named, gets sslmode=require and channel_binding=require. A string that names its
    sslmode is kept. One that Python and libpq would read differently is refused, without quoting it."""
    try:
        parts = urlsplit(uri)
        scheme = parts.scheme
    except ValueError:
        raise ConfigError("the connection string cannot be read")
    if scheme not in SCHEMES:
        raise ConfigError("that is not a Postgres connection string (postgresql://user:password@host/database)")
    if parts.fragment or "@" in parts.query or "#" in uri:
        raise ConfigError("a ?, # or @ in the user name or password must be percent-encoded (%3F, %23, %40): "
                          "copy the string from the Neon console as it is")
    query = parse_qsl(parts.query, keep_blank_values=True)
    hosts = _hosts(parts, query, env)
    if not hosts or all(_local(host) for host in hosts):
        return uri
    named = {key for key, value in query if value}
    if "sslmode" in named:
        return uri
    added = [key for key in ("sslmode", "channel_binding") if key not in named]
    kept = [item for item in parts.query.split("&") if item and item.split("=", 1)[0] not in added]
    return urlunsplit(parts._replace(query="&".join(kept + ["%s=require" % key for key in added])))


def redact(text: str, connection: Optional[str] = None) -> str:
    """The text with connection-string passwords removed: the connection's own password wherever it is quoted,
    as written and decoded, and any user:password@ or password= in the text."""
    if connection:
        try:
            parts = urlsplit(connection)
            passwords = [parts.password] + re.findall(r"(?:^|&)password=([^&]*)", parts.query)
        except ValueError:
            passwords = []
        for password in filter(None, passwords):
            for form in sorted({password, unquote(password)}, key=len, reverse=True):
                text = text.replace(form, "***")
    text = re.sub(r"(://[^\s/:@]*:)[^\s/@]*@", r"\1***@", text)
    return re.sub(r"(?i)(password=)[^\s&]*", r"\1***", text)


def statements(text: str) -> List[str]:
    """A migration file's statements, for the tests' static check of what a migration touches: each ends with a
    semicolon at the end of a line, and comment lines are dropped. Setup runs each file whole, not these."""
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
