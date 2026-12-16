#!/usr/bin/env python3
"""Connect this machine to the agency's Postgres (Neon): the driver, and the connection string.

    pg_setup.py [--connect] [--no-driver]

Installs the pinned Postgres driver once into ~/.local/share/ai-agency/postgres/venv. Then, with no
string found (see pgconfig), it asks for one at a hidden prompt, tests the login and saves it in
~/.config/ai-agency/postgres.json, readable by you only. With one found, it only tests the login.
--connect asks for a new string even when one is saved. It makes no plugin's tables: each plugin's
own setup does that.

Safe to run again. It never prints the connection string or its password.
Exit status: 0 done, 1 stopped (the message says why).
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import os
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pgconfig  # noqa: E402

REQUIREMENTS = SCRIPTS / "requirements.txt"
DRIVER = "psycopg[binary]"
TIMED_OUT = 124  # run_command's exit status for a command it gave up on
EXAMPLE = "postgresql://user:password@ep-....neon.tech/neondb"
AUTH_STATES = ("28P01", "28000")  # invalid_password, invalid_authorization_specification
AUTH_WORDS = ("password authentication failed", "authentication failed", "no pg_hba.conf entry")


class SetupError(Exception):
    """Setup stopped. The message is safe to show."""


def pinned_driver() -> str:
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        if line.startswith(DRIVER + "=="):
            return line.split("==", 1)[1].strip()
    raise SetupError("%s does not pin %s" % (REQUIREMENTS, DRIVER))


def run_command(cmd: List[str], input: Optional[str] = None, timeout: int = 60) -> Tuple[int, str]:
    try:
        done = subprocess.run(cmd, input=input, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return TIMED_OUT, "timed out after %d s" % timeout
    # only stdout is ever parsed: tools warn on stderr while succeeding
    out = done.stdout if done.returncode == 0 else done.stdout + done.stderr
    return done.returncode, out.strip()


def _last(text: str) -> str:
    return text.strip().splitlines()[-1][:300] if text.strip() else "no output"


def ensure_driver(env: Mapping[str, str], run: Callable = run_command, log: Callable = print) -> bool:
    """The shared Python environment holding the pinned driver; True when it had to be (re)made."""
    directory = pgconfig.venv_dir(env)
    python = pgconfig.python_in(directory)
    # the driver is imported into the Python that runs the scripts, so the environment must be that Python's:
    # psycopg[binary] is compiled for one version
    wanted = "%s %d.%d" % ((pinned_driver(),) + sys.version_info[:2])
    probe = [str(python), "-c", "import sys, psycopg; print(psycopg.__version__, '%d.%d' % sys.version_info[:2])"]
    if python.exists() and run(probe) == (0, wanted):
        return False
    log("Installing psycopg %s into %s" % (pinned_driver(), directory))
    code, out = run([sys.executable, "-m", "venv", "--clear", str(directory)], timeout=120)
    if code != 0:
        if "ensurepip" in out:
            raise SetupError("this Python cannot create environments. On Debian or Ubuntu run "
                             "`sudo apt install python3-venv`, then run setup again")
        raise SetupError("could not create %s: %s" % (directory, _last(out)))
    code, out = run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "-r", str(REQUIREMENTS)], timeout=300)
    if code != 0 or run(probe) != (0, wanted):
        raise SetupError("could not install psycopg %s: %s" % (pinned_driver(), _last(pgconfig.redact(out))))
    return True


def check_login(uri: str) -> str:
    """'ok', 'auth' (it answers and refuses the login), or why it cannot be used, safe to show."""
    pgconfig.add_driver_path(os.environ)
    try:
        import psycopg
    except ImportError:
        return "the Postgres driver is not installed: run setup without --no-driver"
    try:
        with contextlib.closing(psycopg.connect(uri, connect_timeout=10, autocommit=True)) as db:
            db.execute("SELECT 1")
    except psycopg.Error as exc:
        text = str(exc)
        if getattr(exc, "sqlstate", None) in AUTH_STATES or any(w in text.lower() for w in AUTH_WORDS):
            return "auth"
        return pgconfig.redact((text.strip().splitlines() or [type(exc).__name__])[0], uri)
    return "ok"


def _hidden(prompt: str) -> str:
    """Ask without showing the answer; where the terminal cannot hide it, stop rather than echo it."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt).strip()
        except getpass.GetPassWarning:
            raise SetupError("this terminal cannot hide what you type, so nothing was asked. Run it in another terminal")


def _console(stream) -> bool:
    """Windows only: whether stream is a real console, the one place a hidden prompt can be typed into."""
    import ctypes
    import msvcrt
    mode = ctypes.c_uint32()
    handle = msvcrt.get_osfhandle(stream.fileno())
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def interactive(stream=None) -> bool:
    """Whether stream (stdin by default) is a terminal someone can type into. On Windows the null device says
    isatty() too, and a prompt there waits on the console for ever, so there only a real console counts. Any
    failure to tell counts as no terminal: setup then stops with the route to run it, and never hangs."""
    stream = sys.stdin if stream is None else stream
    try:
        if stream is None or not stream.isatty():
            return False
        return True if os.name != "nt" else _console(stream)
    except Exception:  # a stream without a real handle, or no console API: not a terminal
        return False


def asker(script: Path, who: str = "this plugin", args: str = "", saved_in: Optional[Path] = None
          ) -> Callable[[], str]:
    """The prompt for a string: hidden, in the user's own terminal. Without a terminal it stops with the
    commands to run there; it never asks for the string any other way."""
    def ask() -> str:
        if not interactive():
            command = ('python "%s"%s' % (script, " " + args if args else ""))
            raise SetupError("%s needs your Neon connection string, which is asked for at a hidden prompt in your "
                             "own terminal. Run it yourself in a terminal outside Claude Code: `%s` (or `! %s` in "
                             "Claude Code, where that can prompt)%s" % (who, command, command, (
                                 ". It is saved in %s" % saved_in) if saved_in else ""))
        return _hidden("Neon connection string (it is not shown): ")
    return ask


def hardened(uri: str, env: Mapping[str, str]) -> str:
    try:
        return pgconfig.connection(uri, env)
    except pgconfig.ConfigError as exc:
        raise SetupError(str(exc))


class PgSetup:
    def __init__(self, env: Mapping[str, str], run: Callable = run_command, check: Callable = check_login,
                 log: Callable = print):
        self.env = env
        self._run = run
        self.check = check
        self.log = log
        self.root = pgconfig.envfile.repo_root(env)  # None: no ai_agency_plugins folder known, so no .env

    def run(self, ask: Callable[[], str], connect: bool = False, driver: bool = True) -> bool:
        """The driver, and a working string; True when anything changed."""
        if connect and self.root is None and pgconfig.given(self.env):
            raise SetupError("%s is set and would win over a saved string: unset it first" % pgconfig.ENV_URI)
        try:
            saved = pgconfig.uri(self.env)
        except pgconfig.ConfigError as exc:
            raise SetupError("%s. Fix it or move it away. Nothing was deleted" % exc)
        # ask before installing anything: without a terminal setup stops at once, not after a download
        typed = ask() if connect or not saved else None
        changed = ensure_driver(self.env, self._run, self.log) if driver else False
        if typed is None:
            self.login(hardened(saved, self.env), "the database in %s" % pgconfig.source(self.env))
            return changed
        return self.connect(typed) or changed

    def login(self, uri: str, what: str) -> None:
        state = self.check(uri)
        if state == "auth":
            raise SetupError("%s refused the login: run setup with --connect and give it the current connection "
                             "string" % what)
        if state != "ok":
            raise SetupError("%s cannot be used: %s" % (what, pgconfig.redact(state, uri)))

    def connect(self, typed: str) -> bool:
        """Test a new string and save it. Nothing is saved on a failure."""
        uri = hardened(typed.strip(), self.env)
        parts = urlsplit(uri)
        if not (parts.hostname and parts.username and parts.password):
            raise SetupError("that string has no host, user and password: copy the whole connection string from "
                             "the Neon console (%s)" % EXAMPLE)
        self.login(uri, "that database")
        if self.root is None:
            pgconfig.save({"uri": uri}, self.env)
            self.log("Saved the connection string in %s, readable by you only. No ai_agency_plugins folder is "
                     "known, so there is no .env to keep it in." % pgconfig.config_path(self.env))
            return True
        try:
            path = pgconfig.envfile.save(pgconfig.ENV_URI, uri, self.env)
        except pgconfig.envfile.EnvFileError as exc:
            raise SetupError(str(exc))
        self.log("Saved the connection string as %s in %s, readable by you only. It is listed in .gitignore, "
                 "never commit it." % (pgconfig.ENV_URI, path))
        return True


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--connect", action="store_true", help="ask for a new string even when one is saved")
    parser.add_argument("--no-driver", action="store_true", help="skip installing the driver")
    parser.add_argument("--plugins-dir", type=Path,
                        help="the ai_agency_plugins folder whose .env holds the string")
    args = parser.parse_args(argv)
    try:
        env = dict(os.environ)
        if args.plugins_dir:
            if not args.plugins_dir.is_dir():
                raise SetupError("%s is not a folder: name the ai_agency_plugins folder with --plugins-dir"
                                 % args.plugins_dir)
            env[pgconfig.envfile.ROOT_VARIABLE] = str(args.plugins_dir.resolve())
        tool = PgSetup(env)
        again = ["--connect"] if args.connect else []
        if tool.root is not None:
            again.append('--plugins-dir "%s"' % tool.root)
        saved_in = tool.root / pgconfig.envfile.FILE if tool.root is not None else pgconfig.config_path(env)
        changed = tool.run(ask=asker(Path(__file__).resolve(), "Postgres setup", " ".join(again), saved_in),
                           connect=args.connect, driver=not args.no_driver)
    except SetupError as exc:
        print("postgres setup stopped: %s." % str(exc).rstrip("."), file=sys.stderr)
        return 1
    print("The Postgres connection is ready." if changed else "Nothing changed. The Postgres connection is ready.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
