#!/usr/bin/env python3
"""Set up memory: the Postgres driver in its own environment, the Neon connection string, the tables.

    setup_db.py [--connect] [--plugins-dir DIR] [--pause | --resume]

With no string set yet, it asks for one at a hidden prompt, tests the login,
makes the tables and saves the string as AI_AGENCY_MEMORY_URI in the .env at
the ai_agency_plugins root (created readable by you only; the repository ships
.env in .gitignore and the key, empty, in .env.example). With no such folder
known (a marketplace install) it saves the string in the config file instead.
With one set, in .env, in the environment or in the config file, it only checks
that the login works and that the tables are there. --connect asks for a new
string and saves it. --plugins-dir names the ai_agency_plugins folder (default:
AI_AGENCY_PLUGINS_DIR, else the folder `apkit install` recorded). It never
writes anything in the project you are working in.
--pause stops memory on this machine, and --resume starts it again: they only
set or clear a mark, and never touch the database or the saved string.

Safe to run again. It never prints the connection string or its password, and
it never deletes anything.

Exit status: 0 done, 1 stopped (the message says why).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import getpass
import os
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Callable, Iterator, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import memconfig  # noqa: E402
import store as store_module  # noqa: E402

REQUIREMENTS = SCRIPTS / "requirements.txt"
DRIVER = "psycopg[binary]"
LOCK_HELD = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)  # a lock someone else holds, on POSIX and Windows
TIMED_OUT = 124  # run_command's exit status for a command it gave up on
EXAMPLE = "postgresql://user:password@ep-....neon.tech/neondb"


class SetupError(Exception):
    pass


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


def check_database(uri: str) -> str:
    """'ok', 'auth' (it answers and refuses the login), or why it cannot be used, safe to show."""
    try:
        with contextlib.closing(store_module.PostgresStore(uri)) as database:
            database.ping()
    except store_module.AuthFailed:
        return "auth"
    except store_module.Unavailable as exc:
        return str(exc)
    return "ok"


def create_tables(uri: str) -> bool:
    with contextlib.closing(store_module.PostgresStore(uri)) as database:
        return database.ensure_indexes()


def _last(text: str) -> str:
    return text.strip().splitlines()[-1][:300] if text.strip() else "no output"


def _lock(handle: int, hold: bool) -> None:
    """Take or release the lock without waiting; OSError when another process holds it."""
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(handle, msvcrt.LK_NBLCK if hold else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB if hold else fcntl.LOCK_UN)


@contextlib.contextmanager
def exclusive(path: Path) -> Iterator[None]:
    """Hold the lock file, so that two setups never write the config at the same time."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise SetupError("could not open %s: %s" % (path, exc.strerror))
    try:
        try:
            _lock(handle, True)
        except OSError as exc:
            if exc.errno not in LOCK_HELD:
                raise SetupError("could not lock %s: %s" % (path, exc.strerror))
            raise SetupError("another memory setup is running: wait for it to finish, then try again")
        try:
            yield
        finally:
            _lock(handle, False)
    finally:
        os.close(handle)


def one_at_a_time(method: Callable) -> Callable:
    @functools.wraps(method)
    def locked(self: "Setup", *args, **kwargs):
        with exclusive(memconfig.lock_path(self.env)):
            return method(self, *args, **kwargs)
    return locked


def _connection(uri: str, env: Mapping[str, str]) -> str:
    try:
        return memconfig.connection(uri, env)
    except memconfig.ConfigError as exc:
        raise SetupError(str(exc))


class Setup:
    def __init__(self, env: Mapping[str, str], run: Callable = run_command, check: Callable = check_database,
                 ensure_tables: Callable = create_tables, log: Callable = print):
        self.env = env
        self.root = memconfig.envfile.repo_root(env)  # None: no ai_agency_plugins folder known, so no .env
        self._run = run
        self.check = check
        self.ensure_tables = ensure_tables
        self.log = log

    @one_at_a_time
    def run(self, ask: Callable[[], str], connect: bool = False) -> bool:
        """Make memory ready; True when anything had to change. ask() is called only when a string is needed."""
        given, where = memconfig.envfile.lookup(memconfig.ENV_URI, self.env)
        config = self._config()
        changed = self._environment()
        memconfig.add_driver_path(self.env)
        saved = config.get("uri") or ""
        if given and not connect:
            what = where if where != "environment" else "the %s environment variable" % memconfig.ENV_URI
            self.log("Using the database in %s." % what)
            changed = self._ready(_connection(given, self.env), "the database in %s" % what,
                                  saved=where != "environment") or changed
        elif saved and urlsplit(saved).scheme in memconfig.SCHEMES and not connect:
            self.log("Using the database saved in %s.%s" % (memconfig.config_path(self.env), (
                " Run setup with --connect to move it into %s." % (self.root / memconfig.envfile.FILE))
                if self.root is not None else ""))
            changed = self._ready(_connection(saved, self.env), "the saved database", saved=True) or changed
        else:
            changed = self._connect(ask()) or changed
        self.log("Memory is ready. Restart the session so the memory tools load it." if changed
                 else "Nothing changed. Memory is ready.")
        if memconfig.paused(self.env):
            self.log("Memory is paused on this machine: run /memory:resume to turn it on.")
        return changed

    def pause(self) -> bool:
        """Mark memory paused on this machine. True when it was not paused before."""
        mark = memconfig.paused_path(self.env)
        if mark.exists():
            self.log("Memory is already paused. Nothing changed.")
            return False
        try:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text("paused\n", encoding="utf-8")
        except OSError as exc:
            raise SetupError("could not write %s: %s" % (mark, exc.strerror))
        self.log("Memory is paused on this machine. Every memory is kept in the database; "
                 "/memory:resume turns it on again.")
        return True

    def resume(self) -> bool:
        """Clear the pause mark. True when memory was paused."""
        try:
            memconfig.paused_path(self.env).unlink()
        except FileNotFoundError:
            self.log("Memory is not paused. Nothing changed.")
            return False
        except OSError as exc:
            raise SetupError("could not remove %s: %s" % (memconfig.paused_path(self.env), exc.strerror))
        self.log("Memory is on again. Restart the session so the memory tools load it.")
        return True

    def _connect(self, typed: str) -> bool:
        """Test a new string, make the tables, save it. Nothing is saved on a failure."""
        typed = typed.strip()
        uri = _connection(typed, self.env)
        parts = urlsplit(uri)
        if not (parts.hostname and parts.username and parts.password):
            raise SetupError("that string has no host, user and password: copy the whole connection string from "
                             "the Neon console (%s)" % EXAMPLE)
        self._ready(uri, "that database")
        if self.root is None:
            memconfig.save({"uri": uri}, self.env)
            self.log("Saved the connection string in %s, readable by you only. No ai_agency_plugins folder is "
                     "known, so there is no .env to keep it in." % memconfig.config_path(self.env))
            return True
        try:
            path = memconfig.envfile.save(memconfig.ENV_URI, uri, self.env)
        except memconfig.envfile.EnvFileError as exc:
            raise SetupError(str(exc))
        self.log("Saved the connection string as %s in %s. Keep that file out of git: it is listed in "
                 ".gitignore, and .env.example lists the key with no value." % (memconfig.ENV_URI, path))
        return True

    def _ready(self, uri: str, what: str, saved: bool = False) -> bool:
        """Check the login and make the tables that are missing; True when one was."""
        state = self.check(uri)
        if state == "auth":
            raise SetupError("%s refused the login%s" % (what, ": run setup with --connect and give it the current "
                                                          "connection string" if saved else ""))
        if state != "ok":
            raise SetupError("%s cannot be used: %s" % (what, memconfig.redact(state, uri)))
        try:
            created = self.ensure_tables(uri)
        except store_module.Unavailable as exc:
            raise SetupError("could not create the tables: %s" % exc)
        if created:
            self.log("Created the tables.")
        return created

    def _config(self) -> dict:
        try:
            return memconfig.load(self.env)
        except memconfig.ConfigError as exc:
            raise SetupError("%s. Fix it or move it away. Nothing was deleted" % exc)

    def _environment(self) -> bool:
        """The private Python environment holding the pinned driver."""
        directory = memconfig.venv_dir(self.env)
        python = memconfig.python_in(directory)
        wanted = pinned_driver()
        probe = [str(python), "-c", "import psycopg; print(psycopg.__version__)"]
        if python.exists() and self._run(probe) == (0, wanted):
            return False
        self.log("Installing psycopg %s into %s" % (wanted, directory))
        code, out = self._run([sys.executable, "-m", "venv", "--clear", str(directory)], timeout=120)
        if code != 0:
            if "ensurepip" in out:
                raise SetupError("this Python cannot create environments. On Debian or Ubuntu run "
                                 "`sudo apt install python3-venv`, then run setup again")
            raise SetupError("could not create %s: %s" % (directory, _last(out)))
        code, out = self._run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                               "-r", str(REQUIREMENTS)], timeout=300)
        if code != 0 or self._run(probe) != (0, wanted):
            raise SetupError("could not install psycopg %s: %s" % (wanted, _last(memconfig.redact(out))))
        return True


def _hidden(prompt: str) -> str:
    """Ask without showing the answer; where the terminal cannot hide it, stop rather than echo it."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt).strip()
        except getpass.GetPassWarning:
            raise SetupError("this terminal cannot hide what you type, so nothing was asked. Run it in another terminal")


def _ask(root: Optional[Path], env: Mapping[str, str]) -> str:
    if not sys.stdin.isatty():
        command = 'python "%s" --connect' % Path(__file__).resolve()
        if root is not None:
            command += ' --plugins-dir "%s"' % root
        raise SetupError("memory needs your Neon connection string, which is asked for at a hidden prompt in your "
                         "own terminal. Run it yourself in a terminal outside Claude Code: `%s` (or `! %s` in "
                         "Claude Code, where that can prompt). It is saved in %s"
                         % (command, command, root / memconfig.envfile.FILE if root is not None
                            else memconfig.config_path(env)))
    return _hidden("Neon connection string (it is not shown): ")


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--connect", action="store_true",
                        help="ask for a new connection string even when one is saved")
    parser.add_argument("--plugins-dir", type=Path,
                        help="the ai_agency_plugins folder whose .env holds the string")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--pause", action="store_true", help="stop memory on this machine; keeps every memory")
    action.add_argument("--resume", action="store_true", help="turn memory on again after a pause")
    args = parser.parse_args(argv)
    try:
        env = dict(os.environ)
        if args.plugins_dir:
            if not args.plugins_dir.is_dir():
                raise SetupError("%s is not a folder: name the ai_agency_plugins folder with --plugins-dir"
                                 % args.plugins_dir)
            env[memconfig.envfile.ROOT_VARIABLE] = str(args.plugins_dir.resolve())
        tool = Setup(env)
        if args.pause:
            tool.pause()
        elif args.resume:
            tool.resume()
        else:
            tool.run(ask=lambda: _ask(tool.root, env), connect=args.connect)
    except SetupError as exc:
        print("memory setup stopped: %s." % str(exc).rstrip("."), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
