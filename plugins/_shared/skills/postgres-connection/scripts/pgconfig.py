"""Where the agency's Postgres connection lives, for every plugin that borrows the postgres-connection skill.

Nothing here lives in a repository. The connection string is the first of:

1. AI_AGENCY_PG_URI
2. AI_AGENCY_MEMORY_URI (the name memory used before this layer; still honoured)
3. ~/.config/ai-agency/postgres.json, which pg_setup.py saves, readable by the user only
4. ~/.config/ai-agency/memory.json, where memory saved it before this layer; read, never moved

The driver is installed in ~/.local/share/ai-agency/postgres/venv; memory's old environment
(~/.local/share/ai-agency/memory/venv) is still found. No message here ever quotes the string.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

ENV_URIS = ("AI_AGENCY_PG_URI", "AI_AGENCY_MEMORY_URI")  # in the order they win
SCHEMES = ("postgresql", "postgres")
SERVICE = "a service"  # stands for the host a pg_service.conf entry names, which may be anywhere
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # a database on this machine is not sent TLS it may not speak


class ConfigError(Exception):
    """The config file or the connection string cannot be used. The message never quotes either."""


def _base(env: Mapping[str, str], variable: str, *fallback: str) -> Path:
    value = env.get(variable)
    return Path(value) if value else Path.home().joinpath(*fallback)


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _base(env, "XDG_CONFIG_HOME", ".config") / "ai-agency"


def data_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _base(env, "XDG_DATA_HOME", ".local", "share") / "ai-agency"


def config_path(env: Mapping[str, str] = os.environ) -> Path:
    return config_dir(env) / "postgres.json"


def legacy_config_path(env: Mapping[str, str] = os.environ) -> Path:
    """Where memory saved the string before this layer: read when postgres.json is missing, never written."""
    return config_dir(env) / "memory.json"


def venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    return data_dir(env) / "postgres" / "venv"


def legacy_venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    return data_dir(env) / "memory" / "venv"


def python_in(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def add_driver_path(env: Mapping[str, str] = os.environ) -> None:
    """Make the driver setup installed importable in this process: the shared environment first."""
    for venv in (venv_dir(env), legacy_venv_dir(env)):
        for path in list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages")):
            if str(path) not in sys.path:
                sys.path.append(str(path))


def _read(path: Path) -> Optional[Dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise ConfigError("the config file %s cannot be read (%s)" % (path, type(exc).__name__))
    try:
        data = json.loads(text)
    except ValueError:
        raise ConfigError("the config file %s is not valid JSON" % path)
    if not isinstance(data, dict) or not isinstance(data.get("uri", ""), str):
        raise ConfigError("the config file %s does not have the expected shape" % path)
    return data


def _saved(env: Mapping[str, str]) -> Tuple[Optional[Path], Dict[str, Any]]:
    for path in (config_path(env), legacy_config_path(env)):
        data = _read(path)
        if data is not None:
            return path, data
    return None, {}


def load(env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """The saved config: postgres.json, else memory's old memory.json, else {}."""
    return _saved(env)[1]


def save(data: Dict[str, Any], env: Mapping[str, str] = os.environ) -> None:
    """Replace postgres.json in one step; mkstemp creates it readable by the user only."""
    path = config_path(env)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".postgres-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
        os.replace(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def given(env: Mapping[str, str] = os.environ) -> Optional[Tuple[str, str]]:
    """(variable, string) for the first connection variable that is set and not empty."""
    for name in ENV_URIS:
        if env.get(name):
            return name, env[name]
    return None


def uri(env: Mapping[str, str] = os.environ) -> Optional[str]:
    found = given(env)
    if found:
        return found[1]
    return load(env).get("uri") or None


def source(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """Where uri() found the string: a variable's name or a file's path; None when there is none."""
    found = given(env)
    if found:
        return found[0]
    path, data = _saved(env)
    return str(path) if path and data.get("uri") else None


def _hosts(parts: Any, query: List[Tuple[str, str]], env: Mapping[str, str]) -> List[str]:
    """Every host libpq may connect to: each of the netloc's comma-separated hosts, and host/hostaddr settings,
    which win over the netloc; with none, PGHOST and PGHOSTADDR. A service file can name any host, so a service
    counts as one off this machine. An empty list means the default, a local socket."""
    hosts = []
    for entry in parts.netloc.rsplit("@", 1)[-1].split(","):
        entry = entry.strip()
        if entry.startswith("["):
            hosts.append(entry[1:].split("]", 1)[0])
        elif entry:
            hosts.append(entry.split(":", 1)[0])
    given_hosts = [host for key, value in query if key in ("host", "hostaddr") for host in value.split(",") if host]
    hosts = [unquote(host) for host in (given_hosts or hosts)]
    if not hosts:
        hosts = [host for name in ("PGHOST", "PGHOSTADDR") for host in env.get(name, "").split(",") if host]
    if any(key == "service" and value for key, value in query) or env.get("PGSERVICE"):
        hosts.append(SERVICE)
    return hosts


def _local(host: str) -> bool:
    return host in LOCAL_HOSTS or host.startswith("/")  # a Unix socket directory


def connection(uri: str, env: Mapping[str, str] = os.environ) -> str:
    """The Postgres string to connect with: one that reaches any host off this machine, and names no TLS
    settings of its own, gets sslmode=require and channel_binding=require (which ties the login to the server's
    certificate, so a server in the middle cannot take the password). A string that names its sslmode is kept.

    The message of a refusal never quotes the string, which holds the password."""
    try:
        parts = urlsplit(uri)
        scheme = parts.scheme
    except ValueError:
        raise ConfigError("the connection string cannot be read")
    if scheme not in SCHEMES:
        raise ConfigError("that is not a Postgres connection string (postgresql://user:password@host/database)")
    if parts.fragment or "@" in parts.query or "#" in uri:
        # Python ends the user part at a ? or #, libpq at the last @: the two would read different strings
        raise ConfigError("a ?, # or @ in the user name or password must be percent-encoded (%3F, %23, %40): "
                          "copy the string from the Neon console as it is")
    query = parse_qsl(parts.query, keep_blank_values=True)
    hosts = _hosts(parts, query, env)
    if not hosts or all(_local(host) for host in hosts):
        return uri
    named = {key for key, value in query if value}
    if "sslmode" in named:  # the user chose their TLS settings: they are kept whole
        return uri
    added = [key for key in ("sslmode", "channel_binding") if key not in named]
    # the settings as written, never decoded and encoded again: libpq reads a + as a plus, not a space
    kept = [item for item in parts.query.split("&") if item and item.split("=", 1)[0] not in added]
    return urlunsplit(parts._replace(query="&".join(kept + ["%s=require" % key for key in added])))


def redact(text: str, connection: Optional[str] = None) -> str:
    """The text with connection-string passwords removed: the connection's own password wherever it is quoted,
    as written and decoded, and any user:password@ in the text."""
    if connection:
        try:
            parts = urlsplit(connection)
            # the user:password@ form, and a password= setting both as written and decoded
            passwords = [parts.password] + re.findall(r"(?:^|&)password=([^&]*)", parts.query)
        except ValueError:
            passwords = []
        for password in filter(None, passwords):
            for form in sorted({password, unquote(password)}, key=len, reverse=True):
                text = text.replace(form, "***")
    return re.sub(r"(://[^\s/:@]*:)[^\s/]*@", r"\1***@", text)
