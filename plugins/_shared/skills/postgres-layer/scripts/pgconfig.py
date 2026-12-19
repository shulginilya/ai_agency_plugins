"""Where the agency's Postgres connection lives, for every plugin that borrows the postgres-layer skill.

Nothing belonging to another plugin is ever read. The connection string is AI_AGENCY_PG_URI from the one
.env at the ai_agency_plugins root (read through the project-env skill this plugin also carries), else the
AI_AGENCY_PG_URI environment variable, else the one pg_setup.py saved in ~/.config/ai-agency/postgres.json
(used only where no ai_agency_plugins folder is known), readable by the user only. The driver is installed in
~/.local/share/ai-agency/postgres/venv. No message here ever quotes the string.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit

ENV_URI = "AI_AGENCY_PG_URI"
SCHEMES = ("postgresql", "postgres")
SERVICE = "a service"  # stands for the host a pg_service.conf entry names, which may be anywhere
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")  # a database on this machine is not sent TLS it may not speak


def _project_env() -> Any:
    """The project-env skill's envfile.py, beside this skill: in a built plugin and in _shared alike."""
    scripts = Path(__file__).resolve().parent.parent.parent / "project-env" / "scripts"
    if (scripts / "envfile.py").is_file():
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import envfile  # noqa: E402  (loaded by path: it ships beside this skill)
        return envfile
    raise ImportError("the project-env skill is missing beside postgres-layer: list both in the plugin's "
                      "shared_skills and reinstall it")


envfile = _project_env()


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



def venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    return data_dir(env) / "postgres" / "venv"



def python_in(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def add_driver_path(env: Mapping[str, str] = os.environ) -> None:
    """Make the driver setup installed importable in this process."""
    venv = venv_dir(env)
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


def load(env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """The saved config, or {}."""
    return _read(config_path(env)) or {}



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


def given(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """AI_AGENCY_PG_URI from the plugins' .env, else from the environment; None when neither sets it."""
    return envfile.get(ENV_URI, env) or None


def uri(env: Mapping[str, str] = os.environ) -> Optional[str]:
    return given(env) or load(env).get("uri") or None


def source(env: Mapping[str, str] = os.environ) -> Optional[str]:
    """Where uri() found the string: a variable's name or a file's path; None when there is none."""
    where = envfile.source(ENV_URI, env)
    if where:
        return ENV_URI if where == "environment" else where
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
    given_hosts = [host for key, value in query if key in ("host", "hostaddr") for host in value.split(",") if host]
    hosts = [unquote(host) for host in (given_hosts or hosts)]
    if not hosts:
        hosts = [host for name in ("PGHOST", "PGHOSTADDR") for host in env.get(name, "").split(",") if host]
    if any(key == "service" and value for key, value in query) or env.get("PGSERVICE"):
        hosts.append(SERVICE)
    return hosts


def _local(host: str) -> bool:
    return host.lower() in LOCAL_HOSTS or host.startswith("/")  # a Unix socket directory


def connection(uri: str, env: Mapping[str, str] = os.environ) -> str:
    """The Postgres string to connect with: one that reaches any host off this machine, and names no TLS
    settings of its own, gets sslmode=require and channel_binding=require (which ties the login to the server's
    certificate, so a server in the middle cannot take the password). A string that names its sslmode is kept.

    The message of a refusal never quotes the string, which holds the password."""
    uri = uri.strip()
    if re.search(r"[\x00-\x1f\x7f]", uri):  # urlsplit drops a tab, so redact() would not know the password
        raise ConfigError("a tab, line break or other control character in the connection string must be "
                          "percent-encoded (%09, %0A): copy the string from the Neon console as it is")
    try:
        parts = urlsplit(uri)
        scheme = parts.scheme
    except ValueError:
        raise ConfigError("the connection string cannot be read")
    uri = scheme + uri[len(scheme):]
    if re.search(r"%(?![0-9A-Fa-f]{2})|%00", uri):  # libpq quotes such a word back, which may be the password
        raise ConfigError("a % in the connection string must be percent-encoded (%25): copy the string from the "
                          "Neon console as it is")
    if scheme not in SCHEMES or not uri.startswith(scheme + "://"):
        # libpq knows a URI by these exact letters; any other string it reads as "key=value" settings, and quotes
        # its first word back, with part of the password
        raise ConfigError("that is not a Postgres connection string (postgresql://user:password@host/database)")
    authority = uri.split("://", 1)[1].split("?", 1)[0] if "://" in uri else ""
    userinfo = authority.rsplit("@", 1)[0] if "@" in authority else ""
    if parts.fragment or "@" in parts.query or "#" in uri or "@" in userinfo or "/" in userinfo:
        # Python splits the user part at the last @ and ends the host at the first /; libpq stops at the first
        # @ or /: a raw one in the password would let the two read different strings, and libpq would then
        # quote part of the password back as a host
        raise ConfigError("a ?, #, @ or / in the user name or password must be percent-encoded (%3F, %23, %40, %2F): "
                          "copy the string from the Neon console as it is")
    for entry in parts.netloc.rsplit("@", 1)[-1].split(","):
        found = re.match(r"(?:\[[^\]]*\]|[^:\[\]]*)(?::([0-9]*))?\Z", entry)
        if not found or (found.group(1) and not 1 <= int(found.group(1)[:9]) <= 65535):
            # a string cut off before its @host has the password here, and libpq quotes a bad port back
            raise ConfigError("the host in the connection string cannot be read, or its port is not one: copy "
                              "the string from the Neon console as it is")
    if any(item and item.count("=") != 1 for item in parts.query.split("&")):  # libpq quotes such an item back
        raise ConfigError("each setting after the ? in the connection string must be name=value, and a ?, & or = in "
                          "a password must be percent-encoded (%3F, %26, %3D): copy the string from the Neon console "
                          "as it is")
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
    # added to the string itself: urlunsplit would drop the // of one that names no host before its ?
    return uri.split("?", 1)[0] + "?" + "&".join(kept + ["%s=require" % key for key in added])


def passwords(connection: str) -> List[str]:
    """Every form of the connection's own password: its user:password@ and any password= setting, each as
    written and decoded. [] when there is none, or the string cannot be read."""
    try:
        parts = urlsplit(connection)
        found = [parts.password] + re.findall(r"(?:^|&)password=([^&]*)", parts.query)
    except ValueError:
        return []
    return [form for password in found if password
            for form in sorted({password, unquote(password)}, key=len, reverse=True)]


def _settings(connection: str) -> List[str]:
    """Every value after the connection's ?, and each item, word and line of one (an error is cut at its first line
    break), longest first: as written, as decoded, as Python quotes one, and as the server spells an option."""
    values = [item.partition("=")[2] for item in connection.partition("?")[2].split("&")]
    forms = {form for value in values for whole in (value, unquote(value)) for form in [whole] + whole.split(",")}
    forms |= {part for form in forms for part in form.splitlines() + re.split(r"[\s=]+", form)}
    forms |= {form.lstrip("!") for form in forms}  # require_auth=!method is quoted without its !
    forms |= {repr(form)[1:-1] for form in forms} | {form.replace("-", "_") for form in forms}
    return sorted(forms - {""}, key=len, reverse=True)


def redact(text: str, connection: Optional[str] = None) -> str:
    """The text with connection-string passwords removed: the connection's own password wherever it is quoted,
    as written and decoded, any user:password@ in the text, and any of the connection's settings the text quotes,
    whole or a part, or holds unquoted when it is 8 characters or more: a raw & in a password makes the rest of it
    a setting, which libpq repeats when it refuses it."""
    if connection:
        values, own = _settings(connection), passwords(connection)
        for value in sorted(values + own, key=len, reverse=True):  # longest first: one may be a part of another
            for quote in "\"'":  # at the end of a line the closing quote may be cut off
                text = re.sub("%s%s(?:%s|$)" % (quote, re.escape(value), quote), quote + "***" + quote, text,
                              flags=re.MULTILINE)
            if len(value) >= 8 or value in own:  # a shorter setting may be an ordinary word of the message
                text = text.replace(value, "***")
        def part(found):  # quoted, all of it from a setting but for what is hidden already
            known = all(any(piece in value for value in values) for piece in found.group(2).split("***"))
            return "%s***%s" % (found.group(1), found.group(1)) if known else found.group()
        text = re.sub(r"""(["'])([^"'\n]+)(?:\1|$)""", part, text, flags=re.MULTILINE)
    text = re.sub(r"((?:URI query parameter|for server process): ).*", r"\1***", text)
    # what the server repeats of options=, to the end of the line when the value holds a line break
    text = re.sub(r"(?m)(: +(?:-c |--)).*?( requires a value)?$", r"\1***\2", text)
    return re.sub(r"(://[^\s/:@]*:)[^\s/]*@", r"\1***@", text)
