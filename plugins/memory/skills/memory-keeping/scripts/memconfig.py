"""Where memory keeps its files, and the connection string.

The connection string lives in the .env at the ai_agency_plugins root (the
project-env skill), which always wins; a string only in the process environment
comes next, and the config file in the user's config directory last (where setup
saves it when no ai_agency_plugins folder is known, e.g. a marketplace install).
The driver is installed in an environment under the user's data directory.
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


def _project_env() -> Any:
    """The project-env skill's envfile.py: beside this skill once built, in _shared in the source."""
    here = Path(__file__).resolve().parent
    for scripts in (here.parent.parent / "project-env" / "scripts",
                    here.parents[3] / "_shared" / "skills" / "project-env" / "scripts"):
        if (scripts / "envfile.py").is_file():
            if str(scripts) not in sys.path:
                sys.path.insert(0, str(scripts))
            import envfile  # noqa: E402  (loaded by path: it ships in this plugin's project-env skill)
            return envfile
    raise ImportError("the project-env skill is missing from the memory plugin: reinstall it")


envfile = _project_env()

ENV_URI = "AI_AGENCY_MEMORY_URI"
SCHEMES = ("postgresql", "postgres")
SERVICE = "a service"  # stands for the host a pg_service.conf entry names, which may be anywhere
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # a database on this machine is not sent TLS it may not speak


class ConfigError(Exception):
    """The config file exists and cannot be used. The message never quotes it."""


def _base(env: Mapping[str, str], variable: str, *fallback: str) -> Path:
    value = env.get(variable)
    return Path(value) if value else Path.home().joinpath(*fallback)


def config_path(env: Mapping[str, str] = os.environ) -> Path:
    return _base(env, "XDG_CONFIG_HOME", ".config") / "ai-agency" / "memory.json"


def venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    return _base(env, "XDG_DATA_HOME", ".local", "share") / "ai-agency" / "memory" / "venv"


def paused_path(env: Mapping[str, str] = os.environ) -> Path:
    """The mark /memory:pause leaves beside the config file."""
    return config_path(env).with_name("memory.paused")


def paused(env: Mapping[str, str] = os.environ) -> bool:
    """Paused by command, on this machine: no memory is read or written, and the database is left as it is."""
    return paused_path(env).exists()


def lock_path(env: Mapping[str, str] = os.environ) -> Path:
    """The file setup locks while it works, so two setups never write the config at once."""
    return config_path(env).with_name("memory.lock")


def python_in(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def add_driver_path(env: Mapping[str, str] = os.environ) -> None:
    """Make the packages setup installed importable in this process."""
    venv = venv_dir(env)
    found = list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages"))
    for path in found:
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def load(env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    path = config_path(env)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        raise ConfigError("the config file %s cannot be read (%s)" % (path, type(exc).__name__))
    try:
        data = json.loads(text)
    except ValueError:
        raise ConfigError("the config file %s is not valid JSON" % path)
    if not isinstance(data, dict) or not isinstance(data.get("uri", ""), str):
        raise ConfigError("the config file %s does not have the expected shape" % path)
    return data


def save(data: Dict[str, Any], env: Mapping[str, str] = os.environ) -> None:
    """Replace the config file in one step; mkstemp creates it readable by the user only."""
    path = config_path(env)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".memory-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
        os.replace(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def uri(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """The ai_agency_plugins root's .env first, then the environment, then the saved config file."""
    return envfile.get(ENV_URI, env) or load(env).get("uri") or None


def source(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """Where uri() finds the string: the .env path, "environment" or the config file path. Never the string."""
    found = envfile.source(ENV_URI, env)
    if found:
        return found
    return str(config_path(env)) if load(env).get("uri") else None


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
    """The text with connection-string passwords removed."""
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
