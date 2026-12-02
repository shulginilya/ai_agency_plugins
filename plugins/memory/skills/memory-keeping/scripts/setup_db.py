#!/usr/bin/env python3
"""Set up memory: the driver in its own environment, MongoDB in Docker, the indexes, the connection string.
Also pause and resume the database it made.

    setup_db.py [--port N | --pause | --resume | --atlas]

Safe to run again: it repairs what is missing and otherwise changes nothing. It
never deletes the data volume, and it never prints the password. With
AI_AGENCY_MEMORY_URI set, Docker is left alone and that database is used. --atlas asks, at a
hidden prompt, for the connection string of a hosted database, tests it and saves it; from then on
setup only checks that database, and pause and resume refuse.

Exit status: 0 done, 1 stopped (the message says why).
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import functools
import getpass
import os
import secrets
import socket
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import Callable, Iterator, List, Mapping, NamedTuple, Optional, Tuple
from urllib.parse import urlsplit

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import meaning  # noqa: E402
import memconfig  # noqa: E402
import store as store_module  # noqa: E402

IMAGE = "mongo:8.0.38"
CONTAINER = "ai-agency-memory"
VOLUME = CONTAINER + "-data"
ENV_CONTAINER = "AI_AGENCY_MEMORY_CONTAINER"  # another name, to try setup beside a real one
LABEL = "ai-agency.memory"
DEFAULT_PORT = 27027
USER = "agent_memory"
REQUIREMENTS = SCRIPTS / "requirements.txt"
INSPECT = ('{{.State.Running}}|{{.State.Paused}}|{{.HostConfig.RestartPolicy.Name}}|{{len .NetworkSettings.Networks}}|'
           '{{range $p, $b := .HostConfig.PortBindings}}{{if eq $p "27017/tcp"}}'
           '{{(index $b 0).HostPort}}{{end}}{{end}}|{{index .Config.Labels "%s"}}' % LABEL)
SETUP_USER = "memory_setup"
# MongoDB lets the first user be created from inside the container only if it can manage users. So a
# temporary one is made, creates the memory user (read and write on one database) and removes itself.
# An interrupted run can leave the temporary one behind, with the same password: the next run finishes the
# memory user if it is missing, and REMOVE_SETUP_USER clears the temporary one.
# The password arrives on standard input, so it is in no argument list and no shell history.
CREATE_USER = (
    "const password = require('fs').readFileSync(0, 'utf8').trim(); "
    "const admin = db.getSiblingDB('admin'); "
    "try { admin.createUser({user: '%(setup)s', pwd: password, roles: ['userAdminAnyDatabase']}) } catch (e) {} "
    "admin.auth('%(setup)s', password); "
    "if (!admin.getUser('%(user)s')) { admin.createUser({user: '%(user)s', pwd: password, "
    "roles: [{role: 'readWrite', db: '%(db)s'}]}) } "
    "admin.dropUser('%(setup)s')"
) % {"setup": SETUP_USER, "user": USER, "db": store_module.DATABASE}
REMOVED = "memory-setup-user-removed"
REMOVE_SETUP_USER = (
    "const password = require('fs').readFileSync(0, 'utf8').trim(); "
    "const admin = db.getSiblingDB('admin'); "
    "let left = true; try { admin.auth('%(setup)s', password) } catch (e) { left = false } "
    "if (left) { admin.dropUser('%(setup)s'); print('%(removed)s') }"
) % {"setup": SETUP_USER, "removed": REMOVED}
RESTART_OFF = ("no", "")  # what a pause sets, and how Docker may report it
LOCK_HELD = (errno.EACCES, errno.EAGAIN, errno.EDEADLK)  # a lock someone else holds, on POSIX and Windows
PORT_TAKEN = ("port is already allocated", "address already in use", "ports are not available")
READY_ATTEMPTS = 60
TIMED_OUT = 124  # run_command's exit status for a command it gave up on


class SetupError(Exception):
    pass


class StopUnfinished(SetupError):
    """`docker stop` timed out: the daemon may stop the container yet."""


class Container(NamedTuple):
    running: bool
    frozen: bool  # by `docker pause`: Docker still counts it as running
    restart: str  # the restart policy
    networks: int  # how many it is connected to
    port: int  # the published one, 0 when there is none
    ours: bool


def pinned_driver() -> str:
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        if line.startswith("pymongo=="):
            return line.split("==", 1)[1].strip()
    raise SetupError("%s does not pin pymongo" % REQUIREMENTS)


def run_command(cmd: List[str], input: Optional[str] = None, timeout: int = 60) -> Tuple[int, str]:
    try:
        done = subprocess.run(cmd, input=input, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return TIMED_OUT, "timed out after %d s" % timeout
    # only stdout is ever parsed: the Docker CLI warns on stderr while succeeding
    out = done.stdout if done.returncode == 0 else done.stdout + done.stderr
    return done.returncode, out.strip()


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "posix":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # ignore connections still closing
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def driver_installed() -> bool:
    """Whether this process can use the driver, once memconfig.add_driver_path has run."""
    try:
        import pymongo  # noqa: F401
    except ImportError:
        return False
    return True


def check_database(uri: str) -> str:
    """'ok', 'auth' (it answers and refuses the login) or 'down'."""
    try:
        with contextlib.closing(store_module.MongoStore(uri)) as database:
            database.check()
    except store_module.AuthFailed:
        return "auth"
    except store_module.Unavailable:
        return "down"
    return "ok"


def count_memories(uri: str) -> int:
    with contextlib.closing(store_module.MongoStore(uri)) as database:
        return database.count([{}])  # one empty clause: every memory


def create_indexes(uri: str) -> bool:
    with contextlib.closing(store_module.MongoStore(uri)) as database:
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
    """Hold the lock file, so that pause, resume and setup never change the database at the same time."""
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
            raise SetupError("another memory setup, pause or resume is running: wait for it to finish, then try again")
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


class Setup:
    def __init__(self, env: Mapping[str, str], run: Callable = run_command, check: Callable = check_database,
                 ensure_indexes: Callable = create_indexes, port_free: Callable = port_is_free,
                 sleep: Callable = time.sleep, log: Callable = print, count: Callable = count_memories,
                 driver: Callable = driver_installed):
        self.env = env
        self._run = run
        self.check = check
        self.ensure_indexes = ensure_indexes
        self.port_free = port_free
        self.sleep = sleep
        self.log = log
        self.count = count
        self.driver = driver
        self.container = env.get(ENV_CONTAINER) or CONTAINER
        self.volume = self.container + "-data"

    def _ours(self) -> Tuple[Container, str]:
        """(container, connection string) of the database setup made; nothing else may be stopped or started."""
        if self.env.get(memconfig.ENV_URI):
            raise SetupError("%s is set: setup did not create that database, so it is left alone" % memconfig.ENV_URI)
        config = self._config()
        if config.get("hosted"):
            raise SetupError("memory uses a hosted database: there is nothing here to pause or resume")
        uri = config.get("uri")
        if not uri:
            raise SetupError("setup has not run: run /memory:setup")
        self._require_docker()
        found = self._inspect()
        if not found:
            raise SetupError("there is no container %s: run /memory:setup" % self.container)
        if not found.ours:
            raise SetupError("a container named %s exists that setup did not create; it is left alone" % self.container)
        return found, uri

    @one_at_a_time
    def pause(self) -> bool:
        """Stop the database, keeping its container and data; True when anything changed."""
        found = self._ours()[0]
        mark = memconfig.paused_path(self.env)
        if not found.running and mark.exists() and found.restart in RESTART_OFF:
            self.log("Memory is already paused. Nothing changed.")
            return False
        fresh = not mark.exists()
        try:  # first, so that no way out of here leaves a stopped database unmarked
            mark.write_text("paused\n", encoding="utf-8")
        except OSError as exc:
            raise SetupError("could not write %s: %s" % (mark, exc.strerror))
        try:
            self._stop(found)
        except StopUnfinished:
            raise  # the mark stays, so a database that stops later is still known to be paused
        except SetupError:
            if fresh:
                mark.unlink()
            raise
        self.log("Memory is paused%s. Every memory is kept; /memory:resume starts it again."
                 % ("" if found.running else " (the database was already stopped)"))
        return True

    def _stop(self, found: Container) -> None:
        """Turn automatic restart off and stop the container; a failed stop puts the policy back."""
        # "unless-stopped" stays down only after a manual stop, which an already stopped container cannot get
        self._restart_policy("no")
        if not found.running:
            return
        code, out = self._docker("stop", self.container, timeout=120)
        if code == 0 or self._has_stopped():  # stopped is stopped, whatever the command reported
            return
        problem = "could not stop the container: %s" % _last(out)
        try:
            self._restart_policy(found.restart or "no")
        except SetupError as again:
            problem += ". Automatic restart is still off (%s): /memory:resume turns it back on" % again
        if code == TIMED_OUT:
            raise StopUnfinished("%s. It may still stop, so memory stays marked as paused; /memory:resume clears that"
                                 % problem)
        raise SetupError(problem)

    def _has_stopped(self) -> bool:
        try:
            found = self._inspect()
        except SetupError:
            return False
        return found is not None and not found.running

    @one_at_a_time
    def resume(self) -> bool:
        """Start the database and wait until it answers; True when anything changed."""
        found, uri = self._ours()
        running = found.running
        memconfig.add_driver_path(self.env)
        if not self.driver():  # without it a healthy database reads as one that does not answer
            raise SetupError("the MongoDB driver is not installed: run /memory:setup")
        mark = memconfig.paused_path(self.env)
        settled = not mark.exists() and found.restart not in RESTART_OFF
        if running and not found.frozen and settled and self.check(uri) == "ok":
            self.log("Memory is already running. Nothing changed.")
            return False
        if found.frozen:
            self._unfreeze()
        if not found.networks:
            self._reconnect(running)
            running = False
        if not running:
            self._start(urlsplit(uri).port)
        self._wait()
        state = self._state(uri)
        if state != "ok":
            raise self._unusable(state, urlsplit(uri).port)
        try:
            total = self.count(uri)
        except store_module.Unavailable as exc:
            raise SetupError("the memories cannot be read: %s" % exc)
        self._end_pause(found.restart)
        self.log("Memory is ready: %d %s saved." % (total, "memory" if total == 1 else "memories"))
        return True

    def _unfreeze(self) -> None:
        code, out = self._docker("unpause", self.container)
        if code != 0:
            raise SetupError("the container %s is frozen and could not be unfrozen: %s. Run `docker unpause %s`, "
                             "then try again" % (self.container, _last(out), self.container))
        self.log("Unfroze the container %s, which `docker pause` had frozen." % self.container)

    def _reconnect(self, running: bool) -> None:
        """Connect a container without a network again, leaving it stopped.

        Docker 29.0 to 29.9 removes the network when a start fails on the port, and from then on starts the
        container with no published port and no error (moby/moby#53928).
        """
        if running:  # it publishes its port only when it starts with the network
            code, out = self._docker("stop", self.container, timeout=120)
            if code != 0:
                raise SetupError("could not stop the container: %s" % _last(out))
        code, out = self._docker("network", "connect", "bridge", self.container)
        if code != 0:
            raise SetupError("the container %s has no network and could not be reconnected: %s"
                             % (self.container, _last(out)))
        self.log("Reconnected the container %s to its network." % self.container)

    def _end_pause(self, restart: str) -> bool:
        """Remove the paused mark and turn on an automatic restart a pause left off; True when either was done."""
        mark = memconfig.paused_path(self.env)
        marked, off = mark.exists(), restart in RESTART_OFF
        if not marked and not off:
            return False
        self._restart_policy("unless-stopped")  # before the mark goes, which is what says it is still needed
        if marked:
            mark.unlink()
        else:
            self.log("Turned automatic restart back on.")
        return True

    def _restart_policy(self, policy: str) -> None:
        code, out = self._docker("update", "--restart", policy, self.container)
        if code != 0:
            raise SetupError("could not change the container's restart policy: %s" % _last(out))

    def _config(self) -> dict:
        try:
            return memconfig.load(self.env)
        except memconfig.ConfigError as exc:
            raise SetupError("%s. Fix it or move it away. Nothing was deleted" % exc)

    def _require_docker(self) -> None:
        code, out = self._docker("version", "--format", "{{.Server.Version}}")
        if code != 0:
            raise SetupError("Docker does not answer: is it running, and may you use it? (%s)" % _last(out))

    def _start(self, port: int) -> None:
        self.log("Starting the container %s." % self.container)
        code, out = self._docker("start", self.container)
        if code != 0:
            if any(phrase in out.lower() for phrase in PORT_TAKEN):
                raise self._taken(port)
            raise SetupError("could not start the container: %s" % _last(out))

    def _unusable(self, state: str, port: int) -> SetupError:
        return SetupError("MongoDB runs but cannot be used (%s). See `docker logs %s`"
                          % ("login refused" if state == "auth" else "no answer on port %d" % port, self.container))

    def run(self, port: Optional[int] = None) -> bool:
        """Make memory ready; True when anything had to change."""
        if port is not None and not 1 <= port <= 65535:
            raise SetupError("the port must be between 1 and 65535")
        changed = self._environment()
        memconfig.add_driver_path(self.env)
        uri = self.env.get(memconfig.ENV_URI)
        if uri:
            self.log("Using the database in %s; Docker is left alone." % memconfig.ENV_URI)
            state = self.check(uri)
            if state != "ok":
                raise SetupError("the database in %s %s" % (memconfig.ENV_URI, "refuses the login"
                                                            if state == "auth" else "does not answer"))
            changed = self._indexes(uri) or changed
        elif self._config().get("hosted"):
            self.log("Using the hosted database; Docker is left alone.")
            changed = self._hosted(self._config()["uri"]) or changed
        else:
            changed = self._database(port) or changed
        self.log("Memory is ready. Restart the session so the memory tools load it." if changed
                 else "Nothing changed. Memory is ready.")
        return changed

    @one_at_a_time
    def meaning(self, on: bool, url: str = meaning.DEFAULT_URL, model: str = meaning.DEFAULT_MODEL,
                embedder: Callable = meaning.embed) -> bool:
        """Turn search by meaning on or off. On is saved only when the local Ollama server makes a vector."""
        config = self._config()
        if not on:
            if "meaning" not in config:
                self.log("Search by meaning is already off. Nothing changed.")
                return False
            memconfig.save({k: v for k, v in config.items() if k != "meaning"}, self.env)
            self.log("Search by meaning is off. Nothing is sent to any server.")
            return True
        try:
            address = meaning.check_address(url)
        except ValueError as exc:
            raise SetupError(str(exc))
        try:
            embedder(meaning.Settings(address, model), ["test"])
        except meaning.Unavailable as exc:
            raise SetupError("%s. Start Ollama and run `ollama pull %s`; nothing was saved" % (exc, model))
        wanted = {"on": True, "url": address, "model": model}
        if config.get("meaning") == wanted:
            self.log("Search by meaning is already on. Nothing changed.")
            return False
        memconfig.save(dict(config, meaning=wanted), self.env)
        self.log("Search by meaning is on, using %s on %s. Only titles, bodies and queries go to that server."
                 % (model, address))
        return True

    def _hosted(self, uri: str) -> bool:
        """Check a hosted database's login and make its indexes; True when it had none."""
        state = self.check(uri)
        if state != "ok":
            raise SetupError("the hosted database %s" % ("refuses the login" if state == "auth"
                                                         else "does not answer"))
        return self._indexes(uri)

    @one_at_a_time
    def atlas(self, uri: str) -> bool:
        """Use a hosted database: test its string, make the indexes, save it. Nothing is saved on a failure."""
        if self.env.get(memconfig.ENV_URI):
            raise SetupError("%s is set and would win over the saved string: unset it first" % memconfig.ENV_URI)
        try:
            parts = urlsplit(uri)
            usable = parts.scheme in ("mongodb", "mongodb+srv") and bool(parts.hostname and parts.password)
        except ValueError:
            usable = False
        if not usable:
            raise SetupError("that is not a MongoDB connection string with a user and password "
                             "(mongodb+srv://user:password@host/)")
        config = self._config()
        memconfig.add_driver_path(self.env)
        self._environment()
        self._hosted(uri)
        local = config.get("local") or ({"uri": config["uri"], "port": config.get("port", DEFAULT_PORT)}
                                        if config.get("uri") and not config.get("hosted") else None)
        saved = {"uri": uri, "hosted": True}
        if local:
            saved["local"] = local  # the local container's password, so going back is not locked out
        memconfig.save(saved, self.env)
        with contextlib.suppress(FileNotFoundError):  # a pause of the local database does not carry over
            memconfig.paused_path(self.env).unlink()
        self.log("Memory now uses the hosted database. Docker was left alone. Restart the session so the "
                 "memory tools load it.")
        return True

    def _environment(self) -> bool:
        """The private Python environment holding the pinned driver."""
        directory = memconfig.venv_dir(self.env)
        python = memconfig.python_in(directory)
        wanted = pinned_driver()
        probe = [str(python), "-c", "import pymongo; print(pymongo.version)"]
        if python.exists() and self._run(probe) == (0, wanted):
            return False
        self.log("Installing pymongo %s into %s" % (wanted, directory))
        code, out = self._run([sys.executable, "-m", "venv", "--clear", str(directory)], timeout=120)
        if code != 0:
            if "ensurepip" in out:
                raise SetupError("this Python cannot create environments. On Debian or Ubuntu run "
                                 "`sudo apt install python3-venv`, then run setup again")
            raise SetupError("could not create %s: %s" % (directory, _last(out)))
        code, out = self._run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                               "-r", str(REQUIREMENTS)], timeout=300)
        if code != 0 or self._run(probe) != (0, wanted):
            raise SetupError("could not install pymongo %s: %s" % (wanted, _last(memconfig.redact(out))))
        return True

    def _docker(self, *args: str, **kwargs) -> Tuple[int, str]:
        try:
            return self._run(["docker", *args], **kwargs)
        except FileNotFoundError:
            raise SetupError("Docker is not installed. Install it, then run setup again")

    def _inspect(self) -> Optional[Container]:
        """The container, or None when there is none."""
        code, out = self._docker("container", "inspect", "--format", INSPECT, self.container)
        if code != 0:
            if "no such" in out.lower():
                return None
            raise SetupError("cannot inspect the container %s: %s" % (self.container, _last(out)))
        running, frozen, restart, networks, port, label = _last(out).split("|", 5)
        return Container(running == "true", frozen == "true", restart, int(networks),
                         int(port) if port.isdigit() else 0, label == "1")

    def _require_free(self, port: int) -> None:
        if not self.port_free(port):
            raise self._taken(port)

    def _taken(self, port: int) -> SetupError:
        return SetupError("port %d is taken; free it, or choose another with `/memory:setup --port N`" % port)

    @one_at_a_time
    def _database(self, port: Optional[int]) -> bool:
        self._require_docker()
        config = self._config()
        found = self._inspect()
        if found and not found.ours:
            raise SetupError("a container named %s exists that setup did not create; rename or remove it, "
                             "then run setup again" % self.container)
        password = urlsplit(config["uri"]).password if config.get("uri") else None
        if not password:
            if found or self._docker("volume", "inspect", self.volume)[0] == 0:
                raise SetupError(
                    "the data volume %s exists but its stored password is lost (%s has none). Restore that "
                    "file, or set %s. Removing the volume yourself starts over and destroys the memories. "
                    "Nothing was deleted" % (self.volume, memconfig.config_path(self.env), memconfig.ENV_URI))
            password = secrets.token_urlsafe(24)
        port = port or config.get("port") or DEFAULT_PORT
        uri = "mongodb://%s:%s@127.0.0.1:%d/%s?authSource=admin&directConnection=true" % (
            USER, password, port, store_module.DATABASE)
        changed = False

        if found and found.port != port:
            self._require_free(port)  # before the working container is touched
            self.log("Moving MongoDB to port %d; the data stays in %s." % (port, self.volume))
            code, out = self._docker("rm", "-f", self.container)  # no -v: the volume is kept
            if code != 0:
                raise SetupError("could not replace the container: %s" % _last(out))
            found = None
        if not found:
            self._require_free(port)
        wanted = dict(config, uri=uri, port=port)  # the other settings stay
        if config != wanted:
            memconfig.save(wanted, self.env)  # before the database exists, so a broken run can resume
            changed = True
        if found and found.frozen:  # nothing can be run inside it until then
            self._unfreeze()
            changed = True
        if not found:
            self._create(port)
            changed = True
        elif not found.running or not found.networks:
            if not found.networks:
                self._reconnect(found.running)
            self._start(port)
            changed = True

        self._wait()
        state = self._state(uri)
        if state == "auth":  # no user yet: MongoDB lets the first one be created from inside the container
            code, out = self._docker("exec", "-i", self.container, "mongosh", "--quiet", "--eval", CREATE_USER,
                                     input=password + "\n")
            if code != 0:
                raise SetupError(
                    "could not create the database user. Most likely the stored password does not match the data "
                    "in volume %s: restore the matching %s. Nothing was deleted. MongoDB said: %s"
                    % (self.volume, memconfig.config_path(self.env), _last(out.replace(password, "***"))))
            self.log("Created the database user.")
            changed = True
            state = self._state(uri)
        if state != "ok":
            raise self._unusable(state, port)
        changed = self._end_pause(found.restart if found else "unless-stopped") or changed
        changed = self._remove_setup_user(password) or changed
        return self._indexes(uri) or changed

    def _remove_setup_user(self, password: str) -> bool:
        """Clear the temporary user an interrupted run left; True when there was one."""
        code, out = self._docker("exec", "-i", self.container, "mongosh", "--quiet", "--eval", REMOVE_SETUP_USER,
                                 input=password + "\n")
        if code != 0:
            raise SetupError("could not check for the temporary setup user: %s"
                             % _last(out.replace(password, "***")))
        if REMOVED not in out:
            return False
        self.log("Removed the temporary setup user.")
        return True

    def _create(self, port: int) -> None:
        self.log("Starting MongoDB on 127.0.0.1:%d (the first run downloads %s)." % (port, IMAGE))
        code, out = self._docker(
            "run", "-d", "--name", self.container, "--label", LABEL + "=1", "--restart", "unless-stopped",
            "-p", "127.0.0.1:%d:27017" % port, "-v", self.volume + ":/data/db",
            "-v", self.container + "-config:/data/configdb", IMAGE, "--auth", timeout=600)
        if code != 0:
            if any(phrase in out.lower() for phrase in PORT_TAKEN):
                self._docker("rm", "-f", self.container)  # the half-made container; the volume stays
                raise self._taken(port)
            raise SetupError("could not start MongoDB: %s" % _last(out))

    def _wait(self) -> None:
        for _ in range(READY_ATTEMPTS):
            code, out = self._docker("exec", self.container, "mongosh", "--quiet", "--eval",
                                     "db.adminCommand('ping').ok")
            if code == 0 and out.strip().endswith("1"):
                return
            self.sleep(1)
        raise SetupError("MongoDB did not start. See `docker logs %s`" % self.container)

    def _state(self, uri: str) -> str:
        for _ in range(10):
            state = self.check(uri)
            if state != "down":
                return state
            self.sleep(1)
        return "down"

    def _indexes(self, uri: str) -> bool:
        try:
            created = self.ensure_indexes(uri)
        except store_module.Unavailable as exc:
            raise SetupError("could not create the indexes: %s" % exc)
        if created:
            self.log("Created the indexes.")
        return created


def _hidden(prompt: str) -> str:
    """Ask without showing the answer; where the terminal cannot hide it, stop rather than echo it."""
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt).strip()
        except getpass.GetPassWarning:
            raise SetupError("this terminal cannot hide what you type, so nothing was asked. Run it in another terminal")


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--port", type=int, help="the port on 127.0.0.1 (default %d)" % DEFAULT_PORT)
    action.add_argument("--pause", action="store_true", help="stop the database setup made; keeps every memory")
    action.add_argument("--resume", action="store_true", help="start it again")
    action.add_argument("--meaning", choices=("on", "off"),
                        help="search by meaning, with vectors from an Ollama server on this machine")
    parser.add_argument("--model", default=meaning.DEFAULT_MODEL, help="the Ollama model for --meaning on")
    parser.add_argument("--ollama-url", default=meaning.DEFAULT_URL, help="its address; it must be on this machine")
    action.add_argument("--atlas", action="store_true",
                        help="use a hosted MongoDB; the connection string is asked for at a hidden prompt")
    args = parser.parse_args(argv)
    name = ("pause" if args.pause else "resume" if args.resume else "atlas" if args.atlas
            else "meaning" if args.meaning else "setup")
    try:
        tool = Setup(os.environ)
        if name == "atlas":
            if not sys.stdin.isatty():
                raise SetupError("it asks for the connection string at a hidden prompt, so it needs a terminal: "
                                 "run it yourself, with `! python <path>/setup_db.py --atlas` in the session")
            tool.atlas(_hidden("Connection string (it is not shown): "))
        elif name == "meaning":
            tool.meaning(args.meaning == "on", args.ollama_url, args.model)
        elif name == "setup":
            tool.run(port=args.port)
        else:
            getattr(tool, name)()
    except SetupError as exc:
        print("memory %s stopped: %s." % (name, str(exc).rstrip(".")), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
