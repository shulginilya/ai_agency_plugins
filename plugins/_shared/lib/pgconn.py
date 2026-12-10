"""A Postgres connection for any plugin: the string, where it comes from, and opening it safely.

The string is AI_AGENCY_DATABASE_URL: the process environment first, then the .env file at the
root of the project being worked in (its git top level, else the working directory). With
neither, a plugin keeps to its files.

Safety: a string that reaches any host off this machine and names no TLS settings of its own
gets sslmode=require and channel_binding=require; every message that could carry the string
has its password removed; the .env file is written readable by the user only and kept out of
git. The driver (psycopg) is installed into an environment under the user's data directory,
never into the project or the system Python.

Shared from plugins/_shared/lib, built beside each skill's scripts by apkit ("shared_libs").
Standard library only.
"""

from __future__ import annotations

import contextlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

ENV_VAR = "AI_AGENCY_DATABASE_URL"
ENV_FILE = ".env"
ENV_TEMP_PREFIX, ENV_TEMP_SUFFIX = ".env.", ".tmp"
ENV_TEMP_PATTERN = ENV_TEMP_PREFIX + "*" + ENV_TEMP_SUFFIX  # set_dotenv's temporary copy, kept out of git too
FROM_ENVIRONMENT = "environment"
SCHEMES = ("postgresql", "postgres")
SERVICE = "a service"  # stands for the host a pg_service.conf entry names, which may be anywhere
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
DRIVER = "psycopg[binary]==3.2.13"
DRIVER_VERSION = DRIVER.split("==", 1)[1]
CONNECT_TIMEOUT = 7  # seconds: a Neon database that scaled to zero takes a moment to wake
AUTH_STATES = ("28P01", "28000")
AUTH_WORDS = ("password authentication failed", "authentication failed", "no pg_hba.conf entry")
LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class DatabaseError(Exception):
    """The database cannot be used. The message never holds the password."""


# --- where the string comes from --------------------------------------------------------------


def project_root(cwd: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> Path:
    """The git top level of `cwd`, or `cwd` itself outside a repository."""
    here = Path(cwd or os.getcwd()).resolve()
    try:
        run = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=str(here), capture_output=True,
                             text=True, check=False, env=dict(os.environ, **(env or {})))
    except OSError:
        return here
    top = run.stdout.strip()
    return Path(top).resolve() if run.returncode == 0 and top else here


def _value(raw: str) -> str:
    if raw[:1] in ("'", '"'):
        end = raw.find(raw[0], 1)
        if end > 0 and re.fullmatch(r"\s*(#.*)?", raw[end + 1:]):  # "value", or "value" # comment
            return raw[1:end]
    return re.split(r"\s+#", raw, 1)[0].strip()


def read_dotenv(path: Path) -> Dict[str, str]:
    """KEY=value lines; `export`, quotes, comments and CRLF are understood. A missing file is empty."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    values = {}
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = LINE_RE.match(line)
        if match:
            values[match.group(1)] = _value(match.group(2))
    return values


def resolve(env: Mapping[str, str] = os.environ, cwd: Optional[Path] = None) -> Tuple[Optional[str], Optional[str]]:
    """(the string, where it came from): "environment", or the path of the .env file. (None, None) when unset."""
    if env.get(ENV_VAR):
        return env[ENV_VAR], FROM_ENVIRONMENT
    path = project_root(cwd) / ENV_FILE
    found = read_dotenv(path).get(ENV_VAR)
    return (found, str(path)) if found else (None, None)


# --- writing the .env file ---------------------------------------------------------------------


def _quoted(value: str) -> str:
    if re.search(r"[\s#'\"]", value):
        return '"%s"' % value if "'" in value else "'%s'" % value
    return value


def set_dotenv(path: Path, key: str, value: str) -> bool:
    """Set one KEY in a .env file, adding or replacing its line and keeping every other byte. The file is
    made readable by the user only, since it holds a password. Returns whether the file changed."""
    line = "%s=%s" % (key, _quoted(value))
    if path.is_symlink():  # the password would land in the link's target, outside the git checks
        raise DatabaseError("%s is a link; make it a plain file (or remove it) and run setup again" % path)
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        text = None
    if text is None:
        new = line + "\n"
    else:
        lines = text.splitlines(keepends=True)
        hits = [i for i, old in enumerate(lines) if (LINE_RE.match(old.rstrip("\r\n")) or [None, None])[1] == key
                and not old.lstrip().startswith("#")]
        if hits:
            ending = lines[hits[0]][len(lines[hits[0]].rstrip("\r\n")):] or "\n"
            lines[hits[0]] = line + ending
            for extra in reversed(hits[1:]):  # a later duplicate would win in most readers
                del lines[extra]
            new = "".join(lines)
        else:
            new = text + ("" if not text or text.endswith("\n") else "\n") + line + "\n"
    if new == text:
        make_private(path)
        return False
    # A new file, private from the start, put in place in one step: whoever had the old one open keeps
    # reading the old text, never the password.
    temporary = None
    try:
        descriptor, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=ENV_TEMP_PREFIX, suffix=ENV_TEMP_SUFFIX)
        if os.name != "nt":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as out:
            out.write(new.encode("utf-8"))
        os.replace(temporary, str(path))
    except OSError as exc:
        raise DatabaseError("%s could not be written (%s)" % (path, exc.strerror or type(exc).__name__))
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    make_private(path)
    return True


def make_private(path: Path) -> bool:
    """Readable and writable by the user only (POSIX). Returns whether the mode changed."""
    if os.name == "nt" or not path.exists():
        return False
    if stat.S_IMODE(path.stat().st_mode) == 0o600:
        return False
    os.chmod(str(path), 0o600)
    return True


def ensure_ignored(root: Path, name: str = ENV_FILE) -> bool:
    """Make git ignore `name` at the project root: nothing when a rule already does, else a line in
    .gitignore (created if needed). Returns whether .gitignore changed."""
    try:
        check = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=str(root),
                               capture_output=True, check=False)
        if check.returncode == 0:
            return False
    except OSError:  # no git here: the .gitignore line is still what keeps it out once git is used
        pass
    path = root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if any(line.strip() in (name, "/" + name) for line in text.splitlines()):
        return False
    path.write_text(text + ("" if not text or text.endswith("\n") else "\n") + name + "\n", encoding="utf-8")
    return True


# --- the string itself -------------------------------------------------------------------------


def _hosts(parts: Any, query: List[Tuple[str, str]], env: Mapping[str, str]) -> List[str]:
    """Every host libpq may connect to; a service file can name any host, so it counts as remote."""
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


def hosts(uri: str, env: Mapping[str, str] = os.environ) -> List[str]:
    """Every host a connection string reaches, as libpq reads it ("a service" for a pg_service entry)."""
    parts = urlsplit(uri)
    return _hosts(parts, parse_qsl(parts.query, keep_blank_values=True), env)


def _local(host: str) -> bool:
    return host in LOCAL_HOSTS or host.startswith("/")


def connection(uri: str, env: Mapping[str, str] = os.environ) -> str:
    """The string to connect with: TLS and channel binding required for a remote host unless it names its
    own sslmode. Refusals never quote the string."""
    try:
        parts = urlsplit(uri)
    except ValueError:
        raise DatabaseError("the connection string cannot be read")
    if parts.scheme not in SCHEMES:
        raise DatabaseError("%s is not a Postgres connection string (postgresql://user:password@host/database)"
                            % ENV_VAR)
    if parts.fragment or "@" in parts.query or "#" in uri:
        raise DatabaseError("a ?, # or @ in the user name or password must be percent-encoded (%3F, %23, %40)")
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


def redact(text: str, uri: Optional[str] = None) -> str:
    """The text with the password of `uri` (as written and decoded) and of any user:password@ removed."""
    if uri:
        try:
            parts = urlsplit(uri)
            passwords = [parts.password] + re.findall(r"(?:^|&)(?:ssl)?password=([^&]*)", parts.query)
        except ValueError:
            passwords = []
        for password in filter(None, passwords):
            for form in sorted({password, unquote(password)}, key=len, reverse=True):
                text = text.replace(form, "***")
    return re.sub(r"(://[^\s/:@]*:)[^\s/]*@", r"\1***@", text)


# --- the driver ---------------------------------------------------------------------------------


def venv_dir(env: Mapping[str, str] = os.environ) -> Path:
    base = env.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "ai-agency" / "postgres" / "venv"


def python_in(venv: Path) -> Path:
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def add_driver_path(env: Mapping[str, str] = os.environ) -> None:
    """Make the driver installed by install_driver importable in this process."""
    venv = venv_dir(env)
    for path in list(venv.glob("lib/python*/site-packages")) + list(venv.glob("Lib/site-packages")):
        if str(path) not in sys.path:
            sys.path.append(str(path))


def _run(cmd: List[str], timeout: int) -> Tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return done.returncode, (done.stdout + done.stderr).strip()


def install_driver(env: Mapping[str, str] = os.environ, run: Callable[[List[str], int], Tuple[int, str]] = _run,
                   log: Callable[[str], None] = lambda message: None) -> bool:
    """The pinned driver in its own environment. Returns whether anything was installed."""
    directory = venv_dir(env)
    python = python_in(directory)
    probe = [str(python), "-c", "import psycopg; print(psycopg.__version__)"]
    if python.exists() and run(probe, 60) == (0, DRIVER_VERSION):
        return False
    log("Installing %s into %s" % (DRIVER, directory))
    code, out = run([sys.executable, "-m", "venv", "--clear", str(directory)], 120)
    if code != 0:
        if "ensurepip" in out:
            raise DatabaseError("this Python cannot create environments. On Debian or Ubuntu run "
                                "`sudo apt install python3-venv`, then run setup again")
        raise DatabaseError("could not create %s: %s" % (directory, out.splitlines()[-1:] or ""))
    code, out = run([str(python), "-m", "pip", "install", "--disable-pip-version-check", DRIVER], 300)
    if code != 0 or run(probe, 60) != (0, DRIVER_VERSION):
        raise DatabaseError("could not install %s: %s" % (DRIVER, redact((out.splitlines() or [""])[-1])))
    return True


# --- opening it ---------------------------------------------------------------------------------


def driver() -> Any:
    add_driver_path()
    try:
        import psycopg
    except ImportError:
        raise DatabaseError("the Postgres driver is not installed: run the plugin's db-setup")
    return psycopg


@contextlib.contextmanager
def errors(uri: str) -> Iterator[None]:
    """Turn the driver's errors into DatabaseError messages that never hold the password."""
    psycopg = driver()
    try:
        yield
    except psycopg.OperationalError as exc:
        state = getattr(exc, "sqlstate", None)
        text = str(exc).lower()
        if state in AUTH_STATES or any(words in text for words in AUTH_WORDS):
            raise DatabaseError("the database refused the login: check the user and password in %s" % ENV_VAR)
        if "channel binding" in text:
            raise DatabaseError("the server cannot bind the login to a TLS certificate (channel binding): name an "
                                "sslmode in the connection string, e.g. sslmode=require, to connect without it")
        if "does not exist" in text:
            raise DatabaseError("the database or user named in %s does not exist" % ENV_VAR)
        if state and not state.startswith("08"):
            raise DatabaseError("the database returned error %s" % state)
        raise DatabaseError("the database does not answer")
    except psycopg.Error as exc:
        state = getattr(exc, "sqlstate", None)
        raise DatabaseError("the database returned error %s" % state if state
                            else "the database cannot be used: %s" % redact(str(exc), uri)[:200])
    except ValueError as exc:
        raise DatabaseError("the database cannot be used: %s" % redact(str(exc), uri)[:200])


def connect(uri: str, env: Mapping[str, str] = os.environ) -> Any:
    """An autocommit connection, or DatabaseError."""
    target = connection(uri, env)
    psycopg = driver()
    with errors(uri):
        return psycopg.connect(target, autocommit=True, connect_timeout=CONNECT_TIMEOUT)
