#!/usr/bin/env python3
"""Running notes in plain Markdown: capture, organize, see what is open, turn items into tickets.

    notes.py where                                   the notes folder in use, and why
    notes.py set-root PATH                           remember the notes folder (Windows paths are fine)
    notes.py add --topic T (--todo|--wip|--note) TEXT  capture into topics/<t>.md
    notes.py status [--topic T | --file F]           open items per topic
    notes.py scan [--topic T | --file F] [--json]    every item: status, section, file:line, ticket
    notes.py organize --file F [--write]             regroup one file into the standard sections
    notes.py check BEFORE AFTER | --topic T          prove an edit lost or duplicated no line
    notes.py db-setup [--connect]                    keep this project's notes in Postgres
    notes.py defaults [--repo O/R] [--board N|NAME] [--assignee LOGIN|@me|none]
                                                     where tickets go when a topic names nothing
    notes.py export [--status todo,wip,done] [--topic T | --file F] [--repo O/R] [--board N|NAME] [--assignee A] --out DIR
    notes.py retitle --plans DIR --key K --title T   give an exported item whose text is too long a short title
    notes.py file --plans DIR [--yes]                create the tickets, then remove the filed items
                                                     from the note (or, with after-filing "link", mark them)

`--file F` works on one notes file anywhere, inside the notes folder or not
(a Windows path is fine); a bare name is looked up in the notes folder.

Where the notes are, first match wins: --root, then $NOTES_DIR, then the folder
saved by `set-root` (in $XDG_CONFIG_HOME/ai-agency/notes.json, by default
~/.config/ai-agency/notes.json).

With AI_AGENCY_DATABASE_URL set (the environment, then the .env at the project's root), the notes
are rows in Postgres instead (notes.topics); --root and a --file on disk still mean files.

File format: one Markdown file per topic, optional front matter (topic, repo,
board), and the sections `## In progress`, `## TODO`, `## Done`, `## Dropped`
and `## Notes`. Items: `- [ ]` todo, `- [/]` in progress, `- [x]` done,
`- [-]` dropped. Loose `TODO:` / `WIP:` lines count as items. Indented lines
under an item belong to it. A filed item ends with `→ #N` or `→ owner/repo#N`.

Inline markers count anywhere in a line, mid-sentence too: `"text"(todo)`,
`"text"(optional)`, `"text"(wip)` and `"text"(done)` or `"text"(+)`, in any
case. Their columns: todo Backlog, optional In Definition, wip In progress,
done Done. The bullet or dash lines straight after a marked
line are its scope, up to a blank line or any other line. They become a task
list in the ticket body and are never filed on their own. The quoted text is
the ticket title. A filed marker is followed by `→ #N`. A board marker straight
after the status, `"text"(todo)(Board name)` or `(5)`, files that item to that
board (in the topic's repo), ahead of the front matter, --board and the default. Inline done markers are
filed into the Done column and closed; checkbox `- [x]` items never are.

`"text"(outcome)` is an acceptance criterion, never a ticket: it belongs to the
marker on its line, else to the item whose scope or details hold it, else to
the closest item above it before a blank line. Its item's ticket lists it under
"Acceptance criteria"; `export` warns about one no ticket will get.

Defaults for topics whose front matter names no repo, board or assignee are
saved in the same config file by `defaults`. The assignee defaults to @me.

After filing, each filed item is replaced in its note by a link to its ticket,
`→ [#N title](url)`: a checkbox item with its indented details, an inline marker
with its whole line and its scope (the ticket keeps the title, the quoted line
and the scope); a line with several filed markers becomes one link per ticket. The note is first saved
as <file>.bak. A line that also holds a marker that was not filed stays, and
its filed marker gets `→ #N`. `defaults --after-filing link` keeps every item
and marks it `→ #N` instead; `export --keep` does that for one run.

Standard library only (Postgres through pgconn.py and the driver db-setup installs).
Exit status: 0 done, 1 GitHub, a check or the database failed, 2 bad input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

STATUSES = ("wip", "todo", "done", "dropped")
SECTION = {"wip": "In progress", "todo": "TODO", "done": "Done", "dropped": "Dropped"}
SECTION_ALIASES = {
    "in progress": "wip", "wip": "wip", "doing": "wip", "work in progress": "wip",
    "todo": "todo", "to do": "todo", "todos": "todo", "next": "todo",
    "done": "done", "completed": "done", "dropped": "dropped", "won't do": "dropped",
    "notes": "notes", "log": "notes",
}
MARK = {" ": "todo", "/": "wip", "~": "wip", "x": "done", "X": "done", "-": "dropped"}
CANON = {"todo": " ", "wip": "/", "done": "x", "dropped": "-"}
ITEM_RE = re.compile(r"^(\s*)[-*+] \[([ /~xX-])\]\s+(.*)$")
LOOSE_RE = re.compile(r"^(\s*)(TODO|FIXME|WIP|DOING)\s*:\s*(.+)$", re.I)
LOOSE_STATUS = {"todo": "todo", "fixme": "todo", "wip": "wip", "doing": "wip"}
TICKET_RE = re.compile(r"\s*(?:→|->)\s*((?:[\w.-]+/[\w.-]+)?#\d+)\s*$")
TITLE_MAX = 80
DEFAULT_COLUMNS = {"todo": "Backlog", "optional": "In Definition", "wip": "In progress", "done": "Done"}
# Groups: text, status, board, ticket. `"text"(todo)(Board)` -- a board marker straight after the
# status, no space -- files the item to that board.
INLINE_RE = re.compile(r'["\u201c]([^"\u201c\u201d\n]+)["\u201d]\s*\((todo|optional|wip|done|\+)\)(?:\(([^()\n]+)\))?'
                       r'(?:\s*(?:→|->)\s*((?:[\w.-]+/[\w.-]+)?#\d+))?', re.I)
INLINE_STATUS = {"todo": "todo", "optional": "todo", "wip": "wip", "done": "done", "+": "done"}
DEFAULT_ASSIGNEE = "@me"
AFTER_FILING = ("remove", "link")
# A marked line's scope: the bullet or dash lines straight after it, up to a blank or any other line.
SCOPE_RE = re.compile(r"^\s*[-\u2013\u2014\u2022\u00b7\u25cf\u25e6\u25aa*+]\s+(?:\[([ xX/~-])\]\s+)?(\S.*)$")
# An outcome is an acceptance criterion of the item it belongs to; it never files a ticket of its own.
# Groups: text, board (meaningless on an outcome: export warns), ticket.
OUTCOME_RE = re.compile(r'["\u201c]([^"\u201c\u201d\n]+)["\u201d]\s*\(outcome\)(?:\(([^()\n]+)\))?'
                        r'(?:\s*(?:\u2192|->)\s*((?:[\w.-]+/[\w.-]+)?#\d+))?', re.I)
BARE_RE = re.compile(r"(?:[-\u2013\u2014\u2022\u00b7\u25cf\u25e6\u25aa*+]\s*)?(?:\[[ xX/~-]\]\s*)?[.,;:]*")


def scope_end(lines: List[str], start: int) -> int:
    """Index just past the scope lines that begin at `start`; a line holding its own marker ends the scope."""
    end = start
    while end < len(lines) and SCOPE_RE.match(lines[end]) and not INLINE_RE.search(lines[end]):
        end += 1
    return end


def strip_outcomes(text: str) -> str:
    """Text with its outcome markers taken out; empty when only a bullet or a checkbox is left."""
    if not OUTCOME_RE.search(text):
        return text.strip()
    rest = re.sub(r"\s+", " ", OUTCOME_RE.sub("", text)).strip()
    return "" if BARE_RE.fullmatch(rest) else rest


def outcome_line(line: str) -> bool:
    """A line that holds outcomes and nothing to file: never an item, never a task."""
    if not OUTCOME_RE.search(line) or INLINE_RE.search(line):
        return False
    m = ITEM_RE.match(line) or LOOSE_RE.match(line)
    return not strip_outcomes(TICKET_RE.sub("", m.group(3)) if m else line)


def outcome_end(lines: List[str], start: int) -> int:
    """Index past the lines holding outcomes straight after an item, prose like `Done when "x"(outcome)`
    too, but no line that is an item of its own. They move and are removed with the item."""
    end = start
    while end < len(lines) and OUTCOME_RE.search(lines[end]) and not INLINE_RE.search(lines[end]) \
            and (outcome_line(lines[end]) or not (ITEM_RE.match(lines[end]) or LOOSE_RE.match(lines[end]))):
        end += 1
    return end


class NotesError(Exception):
    exit_code = 2


class CheckFailed(NotesError):
    exit_code = 1


class DatabaseUnavailable(NotesError):
    """The database named by AI_AGENCY_DATABASE_URL cannot be used. Notes never falls back to files then."""
    exit_code = 1


# --- where the notes are kept: files, or Postgres -----------------------------
#
# A store holds notes by their path relative to the notes folder ("topics/crew.md"). Every command
# reads and writes through one, so the same code serves a folder and a database.


def _pgconn():
    """The shared connection module: beside this script in a built bundle, or in plugins/_shared/lib
    when running from the repository."""
    here = Path(__file__).resolve().parent
    for candidate in (here, here.parent.parent.parent.parent / "_shared" / "lib"):
        if (candidate / "pgconn.py").is_file():
            if str(candidate) not in sys.path:
                sys.path.append(str(candidate))
            import pgconn  # type: ignore
            return pgconn
    raise NotesError("pgconn.py is missing beside notes.py; reinstall the notes plugin")


class FileStore:
    """Markdown files under a folder: the default, and what --file and --root always use."""

    kind = "files"

    def __init__(self, root: Path):
        self.root = root

    def files(self) -> List[str]:
        return [path.relative_to(self.root).as_posix() for path in note_files(self.root)]

    def notes(self) -> List[Tuple[str, str]]:
        """Every note with its text."""
        return [(rel, self.read(rel)) for rel in self.files()]

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def write(self, rel: str, text: str, keep_previous: bool = False) -> None:
        """Write a note; with keep_previous, its current text is kept first in <file>.bak."""
        path = self.root / rel
        if keep_previous and path.is_file():
            path.with_name(path.name + ".bak").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def previous(self, rel: str) -> Optional[str]:
        bak = self.root / (rel + ".bak")
        return bak.read_text(encoding="utf-8") if bak.is_file() else None

    def previous_label(self, rel: str) -> str:
        return "%s.bak" % Path(rel).name

    def label(self, rel: str) -> str:
        return str(self.root / rel)

    def plan_source(self) -> Dict[str, Any]:
        return {"store": self.kind, "root": str(self.root.resolve())}


class PgStore(FileStore):
    """Notes in the notes.topics table: one row per note, its markdown body and the body before the last
    rewrite (what <file>.bak is for files)."""

    kind = "postgres"
    SCHEMA = ("CREATE SCHEMA IF NOT EXISTS notes",
              "CREATE TABLE IF NOT EXISTS notes.topics (path text PRIMARY KEY, body text NOT NULL, "
              "previous_body text, updated_at timestamptz NOT NULL DEFAULT now())")

    def __init__(self, uri: str, source: str, connection: Any = None):
        self.root = Path(".")
        self.uri = uri
        self.source = source
        self._connection = connection
        self._seen: Dict[str, Optional[str]] = {}  # what this command read: a write lands only if it still holds
        self._all = False  # every note is in _seen: read() and exists() need no query

    @classmethod
    def open(cls, uri: str, source: str) -> "PgStore":
        pgconn = _pgconn()
        try:
            store = cls(uri, source, pgconn.connect(uri))
        except pgconn.DatabaseError as exc:
            raise DatabaseUnavailable("%s (connection string from %s)" % (exc, source))
        OPENED.append(store)
        return store

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _sql(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Tuple[Any, ...]]:
        return self._run(sql, params)[0]

    def _run(self, sql: str, params: Tuple[Any, ...] = ()) -> Tuple[List[Tuple[Any, ...]], int]:
        """(rows, rows affected)"""
        pgconn = _pgconn()
        try:
            with pgconn.errors(self.uri):
                with self._connection.cursor() as cursor:
                    cursor.execute(sql, params)
                    return (cursor.fetchall() if cursor.description else []), cursor.rowcount
        except pgconn.DatabaseError as exc:
            if "42P01" in str(exc) or "3F000" in str(exc):  # undefined table or schema
                raise DatabaseUnavailable("the notes tables do not exist yet: run `notes.py db-setup`")
            raise DatabaseUnavailable(str(exc))

    def create_schema(self) -> bool:
        """Create the notes schema and table; False when they were already there."""
        had = self._sql("SELECT to_regclass('notes.topics') IS NOT NULL")[0][0]
        for statement in self.SCHEMA:
            self._sql(statement)
        return not had

    def files(self) -> List[str]:
        if self._all:
            return sorted(rel for rel, body in self._seen.items() if body is not None)
        return [row[0] for row in self._sql("SELECT path FROM notes.topics ORDER BY path")]

    def notes(self) -> List[Tuple[str, str]]:
        """Every note with its text, in one query; later reads and writes of this command use it."""
        if not self._all:
            for rel, body in self._sql("SELECT path, body FROM notes.topics ORDER BY path"):
                self._seen[rel] = body
            self._all = True
        return [(rel, self._seen[rel]) for rel in self.files()]

    def read(self, rel: str) -> str:
        if self._all and self._seen.get(rel) is not None:  # one command's snapshot; otherwise read it fresh
            return self._seen[rel]
        if self._all:
            raise NotesError("no note %s in the database" % rel)
        rows = self._sql("SELECT body FROM notes.topics WHERE path = %s", (rel,))
        if not rows:
            raise NotesError("no note %s in the database" % rel)
        self._seen[rel] = rows[0][0]
        return rows[0][0]

    def exists(self, rel: str) -> bool:
        if self._all or self._seen.get(rel) is not None:
            if rel not in self._seen:
                self._seen[rel] = None
            return self._seen[rel] is not None
        rows = self._sql("SELECT body FROM notes.topics WHERE path = %s", (rel,))
        if not rows:
            self._seen[rel] = None
        return bool(rows)

    def write(self, rel: str, text: str, keep_previous: bool = False) -> None:
        """Write a note. One this command read, or found missing, is written only if it is still as it was:
        two machines editing the same note never silently lose one's change."""
        previous = "CASE WHEN %s THEN t.body ELSE t.previous_body END"
        if rel in self._seen and self._seen[rel] is None:
            _, count = self._run("INSERT INTO notes.topics (path, body) VALUES (%s, %s) ON CONFLICT (path) DO NOTHING",
                                 (rel, text))
        elif rel in self._seen:
            _, count = self._run("UPDATE notes.topics AS t SET previous_body = " + previous + ", body = %s, "
                                 "updated_at = now() WHERE path = %s AND body = %s",
                                 (keep_previous, text, rel, self._seen[rel]))
        else:
            _, count = self._run("INSERT INTO notes.topics AS t (path, body) VALUES (%s, %s) ON CONFLICT (path) "
                                 "DO UPDATE SET previous_body = " + previous + ", body = EXCLUDED.body, "
                                 "updated_at = now()", (rel, text, keep_previous))
        if count != 1:
            raise CheckFailed("%s changed in the database while this command ran, so nothing was written to it: "
                              "run the command again" % rel)
        self._seen[rel] = text

    def previous(self, rel: str) -> Optional[str]:
        rows = self._sql("SELECT previous_body FROM notes.topics WHERE path = %s", (rel,))
        return rows[0][0] if rows else None

    def previous_label(self, rel: str) -> str:
        return "the database (check --topic shows the change)"

    def label(self, rel: str) -> str:
        return "postgres:%s" % rel

    def plan_source(self) -> Dict[str, Any]:
        return {"store": self.kind, "root": None}

    def describe(self) -> Dict[str, Any]:
        return {"store": self.kind, "from": self.source, "database": _pgconn().redact(self.uri, self.uri)}


OPENED: List[PgStore] = []  # closed when the command ends


def _fingerprint(uri: str) -> str:
    """The database a string names, without its password: trust follows the database, and the record
    gives nothing to guess a password against. Built from the parsed fields (user, every host and port,
    database, settings), dropping only the password ones, so no two databases ever share it."""
    import hashlib as _hashlib
    from urllib.parse import unquote_to_bytes, urlsplit

    def exact(text: str) -> str:  # percent-decoded to the very bytes libpq passes on; latin-1 maps them 1:1
        return unquote_to_bytes(text).decode("latin-1")

    parts = urlsplit(uri)
    # as libpq reads a query: percent-decoded only (a "+" stays a "+"), and a repeated key keeps its last value
    last = {exact(key): exact(value) for key, _, value in
            (item.partition("=") for item in parts.query.split("&") if item)}
    settings = sorted(item for item in last.items() if item[0] not in ("password", "sslpassword"))
    # hosts as written: a socket directory is case-sensitive, and a case-only change just asks again
    identity = [exact(parts.username or ""), parts.netloc.rsplit("@", 1)[-1], exact(parts.path), settings]
    return _hashlib.sha256(json.dumps(identity).encode("utf-8")).hexdigest()


def trusted(root: Path, uri: str) -> bool:
    """Whether db-setup was run on this machine for this project with this very connection string."""
    projects = load_config().get("db_projects")
    if not isinstance(projects, dict):
        return False
    try:
        return projects.get(str(root)) == _fingerprint(uri)
    except ValueError:  # a string that cannot be read names no database anyone set up
        return False


def trust_project(root: Path, uri: str) -> None:
    """Remember that this project's .env names the user's own database: the root and a hash of the string,
    so a .env that later names another database is not trusted."""
    projects = load_config().get("db_projects")
    projects = dict(projects) if isinstance(projects, dict) else {}
    projects[str(root)] = _fingerprint(uri)
    save_config(db_projects=projects)


def _env_ignored(uri: Optional[str], source: Optional[str]) -> bool:
    pgconn = _pgconn()
    if not uri or source == pgconn.FROM_ENVIRONMENT:
        return False
    root = Path(source).parent
    return not trusted(root, uri) or _tracked(root, pgconn.ENV_FILE)


def ignored_env() -> Optional[str]:
    """The project's .env when notes ignores the database it names: never set up here with that string,
    or tracked by git (so anyone who can commit could change it)."""
    uri, source = _pgconn().resolve()
    return source if _env_ignored(uri, source) else None


def open_db() -> Optional[PgStore]:
    """The database AI_AGENCY_DATABASE_URL names, or None. The environment is the user's own; a project's
    .env is used only where db-setup was run for that project with that string, so a repository cannot
    point notes at a database of its choosing by committing or changing one."""
    uri, source = _pgconn().resolve()
    if not uri or _env_ignored(uri, source):
        return None
    return PgStore.open(uri, source)


def ask_uri() -> str:
    """The connection string, typed at a hidden prompt in the user's own terminal; never through the chat."""
    if not sys.stdin.isatty():
        raise NotesError("the connection string is asked for at a hidden prompt, which needs your own terminal. "
                         "Run it yourself: `! python \"%s\" db-setup`" % Path(__file__).resolve())
    import getpass
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass("Postgres connection string (it is not shown): ").strip()
        except getpass.GetPassWarning:
            raise NotesError("this terminal cannot hide what you type, so nothing was asked. Run it in another terminal")


def _tracked(root: Path, name: str) -> bool:
    try:
        return subprocess.run(["git", "ls-files", "--error-unmatch", name], cwd=str(root), capture_output=True,
                              check=False).returncode == 0
    except OSError:  # no git: nothing tracks it
        return False


def _host(uri: str) -> str:
    """Every host libpq would connect to, as the user must judge them: ?host=, ?hostaddr= and a service count."""
    try:
        found = _pgconn().hosts(uri)
    except ValueError:
        return "an unreadable host"
    return ", ".join(found) if found else "a local socket"


def db_setup(ask: Any = None, install: Any = None, cwd: Optional[Path] = None, connect: bool = False,
             log: Any = None, trust: bool = False) -> Dict[str, Any]:
    """Point notes at a Postgres database: the string in the project's .env (created readable by the user
    only, and kept out of git), the driver, the tables; then trust that project's .env on this machine.
    Safe to run again; it then changes nothing."""
    pgconn = _pgconn()
    ask = ask or ask_uri
    install = install or pgconn.install_driver
    root = pgconn.project_root(cwd)
    env_file = root / pgconn.ENV_FILE
    uri, source = pgconn.resolve(cwd=root)
    from_env_file = connect or not uri or source != pgconn.FROM_ENVIRONMENT
    if from_env_file and _tracked(root, pgconn.ENV_FILE):  # notes never uses a tracked .env: refuse, write nothing
        raise NotesError("%s is tracked by git, so notes will not use a connection string in it (anyone who can "
                         "commit could change it, and a password in it would be committed). Untrack it "
                         "(`git rm --cached .env`, commit), then run setup again, or set %s in your "
                         "environment instead. Nothing was changed" % (env_file, pgconn.ENV_VAR))
    if uri and not connect and not trust and source != pgconn.FROM_ENVIRONMENT and not trusted(root, uri):
        raise NotesError("%s already names a database on %s, and notes was never set up for this project here. "
                         "If that is your database, run setup again with --trust; otherwise use --connect to "
                         "type your own. Nothing was changed" % (env_file, _host(uri)))
    result: Dict[str, Any] = {"env_file": str(env_file), "env_file_changed": False, "gitignore_changed": False,
                              "warnings": []}
    if connect or not uri:
        typed = ask()
        if not typed:
            raise NotesError("no connection string was typed; nothing was changed")
        try:
            pgconn.connection(typed)  # refuse what is not a Postgres string before writing it anywhere
        except pgconn.DatabaseError as exc:
            raise NotesError("%s; nothing was changed" % exc)
        # ignored before it is written: the file and a temporary copy a killed setup could leave behind
        result["gitignore_changed"] = any([pgconn.ensure_ignored(root, pgconn.ENV_FILE),
                                           pgconn.ensure_ignored(root, pgconn.ENV_TEMP_PATTERN)])
        try:
            result["env_file_changed"] = pgconn.set_dotenv(env_file, pgconn.ENV_VAR, typed)
        except pgconn.DatabaseError as exc:
            raise NotesError("%s. Nothing was changed" % exc)
        uri, source = typed, str(env_file)
        if os.environ.get(pgconn.ENV_VAR) and os.environ[pgconn.ENV_VAR] != typed:
            result["warnings"].append("%s is also set in the environment, which wins over %s"
                                      % (pgconn.ENV_VAR, env_file))
    result["from"] = source
    if env_file.exists():
        result["env_file_changed"] = pgconn.make_private(env_file) or result["env_file_changed"]
        result["gitignore_changed"] = pgconn.ensure_ignored(root, pgconn.ENV_FILE) or result["gitignore_changed"]
    try:
        result["driver_installed"] = install(log=log or (lambda message: print(message, file=sys.stderr)))
    except pgconn.DatabaseError as exc:
        raise DatabaseUnavailable(str(exc))
    result["schema_created"] = PgStore.open(uri, source).create_schema()
    result["database"] = pgconn.redact(uri, uri)
    result["project_trusted"] = False
    if source != pgconn.FROM_ENVIRONMENT and not trusted(root, uri):
        trust_project(root, uri)
        result["project_trusted"] = True
    result["changed"] = any(result[k] for k in ("env_file_changed", "gitignore_changed", "driver_installed",
                                                "schema_created", "project_trusted"))
    return result


def cmd_db_setup(args) -> Any:
    return db_setup(connect=args.connect, trust=args.trust)


def as_store(root: Any) -> FileStore:
    return root if isinstance(root, FileStore) else FileStore(Path(root))


def rels_of(store: FileStore, files: Optional[List[Any]]) -> List[str]:
    """The notes to read: every note in the store, or the ones named (paths, or paths relative to it)."""
    if files is None:
        return store.files()
    return [f.relative_to(store.root).as_posix() if isinstance(f, Path) else f for f in files]


def find_note(store: FileStore, name: str) -> Optional[str]:
    """A note in the store by its path, its file name, or its topic slug."""
    if store.exists(name):
        return name
    for rel in store.files():
        stem = Path(rel).stem
        if Path(rel).name == name or slug(stem) == slug(Path(name).stem):
            return rel
    return None


def open_store(root_flag: Optional[str], file_flag: Optional[str] = None
               ) -> Tuple[FileStore, Optional[List[str]]]:
    """Where a command reads and writes, and which notes: a --file that exists on disk is always that
    file; --root always means files; else the database when one is set, else the notes folder."""
    if file_flag and normalize_path(file_flag).is_file():
        root, files = select_files(root_flag, file_flag)
        return FileStore(root), rels_of(FileStore(root), files)
    db = None if root_flag else open_db()
    if db is None:
        root, files = select_files(root_flag, file_flag)
        store = FileStore(root)
        return store, (rels_of(store, files) if file_flag else None)
    if not file_flag:
        return db, None
    rel = find_note(db, file_flag)
    if rel is None:
        raise NotesError("no note %s, neither a file nor in the database" % file_flag)
    return db, [rel]


# --- where the notes are -----------------------------------------------------


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "ai-agency" / "notes.json"


def normalize_path(text: str) -> Path:
    """Accept a Windows path like C:\\Users\\me\\notes and map it to /mnt/c/... under WSL."""
    text = text.strip().strip('"')
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", text)
    if match and os.name != "nt":
        drive, rest = match.group(1).lower(), match.group(2).replace("\\", "/")
        mount = Path("/mnt") / drive
        if mount.is_dir():
            return mount / rest
    return Path(os.path.expanduser(text))


def load_config() -> Dict[str, Any]:
    cfg = config_path()
    if not cfg.is_file():
        return {}
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except ValueError:
        raise NotesError("%s is not valid JSON; fix it or delete it and run `set-root` again" % cfg)
    return data if isinstance(data, dict) else {}


def save_config(**changes: Any) -> Path:
    """Merge changes into the config file; a None value removes the key."""
    data = load_config()
    for key, value in changes.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    cfg = config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if os.name != "nt":
        os.chmod(str(cfg), 0o600)  # it records which databases this user trusts
    return cfg


def resolve_root(flag: Optional[str]) -> Tuple[Path, str]:
    if flag:
        return normalize_path(flag), "--root"
    if os.environ.get("NOTES_DIR"):
        return normalize_path(os.environ["NOTES_DIR"]), "$NOTES_DIR"
    saved = load_config().get("root")
    if saved:
        return normalize_path(saved), str(config_path())
    raise NotesError("no notes folder set. Run `notes.py set-root PATH`, set $NOTES_DIR, or pass --root")


def notes_root(flag: Optional[str]) -> Path:
    root, source = resolve_root(flag)
    if not root.is_dir():
        raise NotesError("the notes folder %s (from %s) does not exist" % (root, source))
    return root


def select_files(root_flag: Optional[str], file_flag: Optional[str]) -> Tuple[Path, List[Path]]:
    """The folder that file paths are relative to, and the note files to read: every file under the
    notes folder, or the one named by --file (its own folder is then the root)."""
    if not file_flag:
        root = notes_root(root_flag)
        return root, note_files(root)
    path = normalize_path(file_flag)
    if not path.is_file() and not path.is_absolute():
        try:
            inside = notes_root(root_flag) / file_flag
        except NotesError:
            inside = None
        if inside is not None and inside.is_file():
            path = inside
    if not path.is_file():
        raise NotesError("notes file %s does not exist" % path)
    path = path.resolve()
    return path.parent, [path]


def note_files(root: Path) -> List[Path]:
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        files += [Path(dirpath) / f for f in sorted(filenames) if f.endswith(".md") and not f.startswith(".")]
    return files


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "untitled"


# --- parsing -----------------------------------------------------------------


def split_front_matter(lines: List[str]) -> Tuple[List[str], Dict[str, str], List[str]]:
    if lines and lines[0].strip() == "---":
        for end in range(1, len(lines)):
            if lines[end].strip() == "---":
                meta = {}
                for raw in lines[1:end]:
                    if ":" in raw:
                        key, value = raw.split(":", 1)
                        meta[key.strip().lower()] = value.strip().strip('"\'')
                return lines[:end + 1], meta, lines[end + 1:]
    return [], {}, lines


def indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def parse(text: str, name: str = "") -> Dict[str, Any]:
    """Split a note into front matter, title, items (with their indented children) and prose."""
    lines = text.splitlines()
    fm_lines, meta, body = split_front_matter(lines)
    offset = len(fm_lines)
    title, items, blocks = None, [], []
    section, group = "notes", None
    i = 0
    while i < len(body):
        line, number = body[i], offset + i + 1
        heading = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if heading:
            level, label = len(heading.group(1)), heading.group(2)
            if level == 1 and title is None and not items:
                title = label
            elif level == 2:
                known = SECTION_ALIASES.get(label.lower())
                section, group = (known, None) if known else ("custom", label)
                if not known:
                    blocks.append({"kind": "heading", "lines": [line], "group": label, "line": number})
            elif section in STATUSES and level >= 3:
                group = label
            else:
                blocks.append({"kind": "prose", "lines": [line], "group": group, "section": section, "line": number})
            i += 1
            continue
        item = ITEM_RE.match(line)
        loose = None if item else LOOSE_RE.match(line)
        if (item or loose) and outcome_line(line):
            item = loose = None  # a line holding only outcomes is not an item
        if item or loose:
            base = indent(line)
            if item:
                status, rest = MARK[item.group(2)], item.group(3)
            else:
                status, rest = LOOSE_STATUS[loose.group(2).lower()], loose.group(3)
            children = []
            j = i + 1
            while j < len(body) and (not body[j].strip() or indent(body[j]) > base):
                if not body[j].strip():
                    # a blank line ends the item unless more indented lines follow it
                    k = j
                    while k < len(body) and not body[k].strip():
                        k += 1
                    if k >= len(body) or indent(body[k]) <= base:
                        break
                children.append(body[j])
                j += 1
            if INLINE_RE.search(line):
                # the marker's scope moves with its item, so organize never separates them
                end = scope_end(body, j)
                children += body[j:end]
                j = end
            end = outcome_end(body, j)  # its outcomes move with it too
            children += body[j:end]
            j = end
            ticket = TICKET_RE.search(rest)
            items.append({
                "status": status, "text": strip_outcomes(TICKET_RE.sub("", rest)),
                "ticket": ticket.group(1) if ticket else None, "line": number,
                "raw": line, "children": children, "section": section, "group": group,
                "loose": bool(loose), "indent": base,
            })
            i = j
            continue
        end = outcome_end(body, scope_end(body, i + 1)) if INLINE_RE.search(line) else i + 1
        blocks.append({"kind": "prose", "lines": body[i:end], "group": group, "section": section, "line": number})
        i = end
    topic = meta.get("topic") or title or Path(name).stem.replace("-", " ").replace("_", " ").strip() or "untitled"
    return {"front_matter": fm_lines, "meta": meta, "title": title, "topic": topic,
            "items": items, "blocks": blocks}


def inline_items(text: str) -> List[Dict[str, Any]]:
    """Every inline `"text"(todo|optional|wip|done|+)` marker, outside front matter and code fences."""
    lines = text.splitlines()
    fm_lines, _, body = split_front_matter(lines)
    found, fenced = [], False
    for offset, line in enumerate(body):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        markers = list(INLINE_RE.finditer(line))
        scope = body[offset + 1:scope_end(body, offset + 1)] if markers else []
        for n, m in enumerate(markers):
            found.append({"status": INLINE_STATUS[m.group(2).lower()], "text": m.group(1).strip(),
                          "ticket": m.group(4), "board": (m.group(3) or "").strip() or None,
                          "line": len(fm_lines) + offset + 1, "raw": line,
                          "children": [], "scope": scope if n == len(markers) - 1 else [],
                          "section": None, "group": None, "loose": False,
                          "inline": True, "optional": m.group(2).lower() == "optional", "indent": 0,
                          "col": m.start()})
    return found


def attach_outcomes(text: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Give each item, as `outcomes`, the outcome markers that belong to it: the marker on the
    outcome's own line (the last one before it), else the item whose line, scope or details hold
    it, else the nearest item above it before a blank line or a heading. Returns the outcomes
    that belong to no item."""
    lines = text.splitlines()
    floor = len(split_front_matter(lines)[0])
    owner: Dict[int, List[Dict[str, Any]]] = {}
    for it in items:
        it["outcomes"] = []
        start = it["line"] - 1
        for n in range(start, start + 1 + len(it.get("scope") or []) + len(it.get("children") or [])):
            owner.setdefault(n, []).append(it)
    orphans, fenced = [], False
    for idx in range(floor, len(lines)):
        if lines[idx].lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        for m in OUTCOME_RE.finditer(lines[idx]):
            entry = {"text": m.group(1).strip(), "line": idx + 1, "ticket": m.group(3), "board": m.group(2)}
            it = outcome_owner(lines, idx, m.start(), owner, floor)
            (it["outcomes"] if it else orphans).append(entry)
    return orphans


def outcome_owner(lines: List[str], idx: int, col: int, owner: Dict[int, List[Dict[str, Any]]],
                  floor: int) -> Optional[Dict[str, Any]]:
    k = idx
    while k >= floor and lines[k].strip() and not re.match(r"^#{1,6}\s", lines[k]) \
            and not (k < idx and lines[k].lstrip().startswith("```")):
        mine = owner.get(k)
        if mine:
            if k == idx and len(mine) > 1:
                before = [it for it in mine if it.get("col", 0) < col]
                return before[-1] if before else mine[0]
            return mine[-1]
        k -= 1
    return None


def note_items(note: Dict[str, Any], text: str) -> List[Dict[str, Any]]:
    """Checkbox and loose items, plus inline markers. A checkbox line holding a marker counts once, as the marker."""
    scoped = {n for it in inline_items(text) for n in range(it["line"] + 1, it["line"] + 1 + len(it["scope"]))}
    plain = [dict(it, inline=False) for it in note["items"]
             if not INLINE_RE.search(it["raw"]) and it["line"] not in scoped]
    return sorted(plain + inline_items(text), key=lambda it: it["line"])


def item_line(item: Dict[str, Any]) -> str:
    """The canonical one-line form of an item: loose TODO:/WIP: lines become task items."""
    ticket = " → %s" % item["ticket"] if item["ticket"] else ""
    return "- [%s] %s%s" % (CANON[item["status"]], item["text"], ticket)


# --- organize and check ------------------------------------------------------


def organize_text(text: str, name: str = "") -> str:
    note = parse(text, name)
    out: List[str] = list(note["front_matter"])
    out.append("# %s" % (note["title"] or note["topic"]))
    for status in STATUSES:
        mine = [it for it in note["items"] if it["status"] == status]
        if not mine:
            continue
        out += ["", "## %s" % SECTION[status]]
        groups: Dict[Optional[str], List[Dict[str, Any]]] = {}
        for it in mine:
            groups.setdefault(it["group"], []).append(it)
        for group, members in groups.items():
            if group:
                out += ["", "### %s" % group]
            for it in members:
                out.append(item_line(it))
                out += [c[it["indent"]:] if c[:it["indent"]].strip() == "" else c for c in it["children"]]
    notes = [b for b in note["blocks"] if b["kind"] == "prose" and b.get("section") in ("notes", None)]
    custom: Dict[str, List[Dict[str, Any]]] = {}
    for b in note["blocks"]:
        if b.get("section") == "custom" and b["kind"] == "prose":
            custom.setdefault(b["group"], []).append(b)
        elif b.get("section") in STATUSES and b["kind"] == "prose":
            notes.append(b)  # prose that sat inside a status section moves to Notes, in order
    notes.sort(key=lambda b: b["line"])
    if any(line.strip() for b in notes for line in b["lines"]):
        out += ["", "## Notes"] + trim([line for b in notes for line in b["lines"]])
    for group, members in custom.items():
        content = trim([line for b in members for line in b["lines"]])
        if any(line.strip() for line in content):
            out += ["", "## %s" % group] + content
    return "\n".join(collapse_blanks(drop_empty_headings(out))).rstrip() + "\n"


def drop_empty_headings(lines: List[str]) -> List[str]:
    """Remove a ## or deeper heading that has no content before the next heading of its level or above."""
    out: List[str] = []
    for idx, line in enumerate(lines):
        m = re.match(r"^(#{2,6})\s", line)
        if m:
            level = len(m.group(1))
            has_content = False
            for nxt in lines[idx + 1:]:
                h = re.match(r"^(#{1,6})\s", nxt)
                if h and len(h.group(1)) <= level:
                    break
                if nxt.strip() and not h:
                    has_content = True
                    break
            if not has_content:
                continue
        out.append(line)
    return out


def trim(lines: List[str]) -> List[str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    return lines


def collapse_blanks(lines: List[str]) -> List[str]:
    out: List[str] = []
    for line in lines:
        if not line.strip() and out and not out[-1].strip():
            continue
        out.append(line.rstrip())
    return out


def content_lines(text: str) -> Counter:
    """Every line that carries content, normalized so a regroup compares equal and a loss does not."""
    counts: Counter = Counter()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped == "---" or re.match(r"^#{1,6}\s", stripped):
            continue
        loose = LOOSE_RE.match(stripped)
        if loose:
            stripped = "- [%s] %s" % (CANON[LOOSE_STATUS[loose.group(2).lower()]], loose.group(3).strip())
        item = ITEM_RE.match(stripped)
        if item:
            stripped = "- [%s] %s" % (CANON[MARK[item.group(2)]], item.group(3).strip())
        counts[re.sub(r"\s+", " ", stripped)] += 1
    return counts


def compare(before: str, after: str) -> Dict[str, List[str]]:
    a, b = content_lines(before), content_lines(after)
    return {"lost": sorted((a - b).elements()), "added": sorted((b - a).elements())}


# --- capture -----------------------------------------------------------------


def add_to(text: str, topic: str, kind: str, entry: str, today: str) -> str:
    """Append one item or note to a topic file's text, creating the section it belongs in."""
    lines = text.splitlines() if text.strip() else ["# %s" % topic]
    if kind in ("todo", "wip"):
        heading, new = "## %s" % SECTION[kind], ["- [%s] %s" % (CANON[kind], entry)]
    else:
        heading, new = "## Notes", ["### %s" % today, entry]
    order = ["## %s" % SECTION[s] for s in STATUSES] + ["## Notes"]
    if heading in lines:
        start = lines.index(heading)
        end = next((k for k in range(start + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        if kind == "note" and "### %s" % today in lines[start:end]:
            new = [entry]
        return "\n".join(lines[:end] + new + lines[end:]).rstrip() + "\n"
    rank = order.index(heading)
    later = [k for k, line in enumerate(lines) if line in order[rank + 1:]]
    at = later[0] if later else len(lines)
    block = ([""] if at and lines[at - 1].strip() else []) + [heading] + new + ([""] if later else [])
    return "\n".join(lines[:at] + block + lines[at:]).rstrip() + "\n"


# --- export, file, link ------------------------------------------------------


def item_key(rel: str, item: Dict[str, Any]) -> str:
    kind = "inline" if item.get("inline") else ""
    digest = hashlib.sha1(("%s\0%s\0%s" % (rel, item["text"], kind)).encode("utf-8")).hexdigest()[:10]
    return "n-%s" % digest


def clean_text(text: str) -> str:
    """An item's text as a title would read it: no inline #tags, single spaces, no closing period."""
    text = re.sub(r"\s+#[\w-]+", "", text)
    return re.sub(r"\s+", " ", text).strip().rstrip(".")


def too_long(text: str) -> bool:
    return len(clean_text(text)) > TITLE_MAX


def ticket_title(text: str) -> str:
    """The title for an item's text. Text over TITLE_MAX is cut at a word with "…" -- only a fallback:
    export flags such items, and the skill gives each a short title with `retitle` before filing."""
    text = clean_text(text)
    if len(text) <= TITLE_MAX:
        return text
    cut = text[:TITLE_MAX - 1].rsplit(" ", 1)[0]
    return cut + "…"


def ticket_body(topic: str, rel: str, item: Dict[str, Any]) -> str:
    # outcomes go to Acceptance criteria, so details and tasks never repeat them
    details = "\n".join(filter(None, (strip_outcomes(c) for c in item["children"] if c.strip())))
    label = "Optional" if item.get("optional") else SECTION[item["status"]]
    parts = ["From my notes: **%s** (`%s`, line %d, %s)." % (topic, rel, item["line"], label),
             "", item["text"]]
    context = strip_outcomes(INLINE_RE.sub(lambda m: m.group(1), item["raw"])) if item.get("inline") else ""
    if context and context != item["text"]:
        parts += ["", "> " + context]
    if item.get("optional"):
        parts += ["", "Marked optional: nice to have, not committed."]
    tasks = []
    for line in item.get("scope") or []:
        m = SCOPE_RE.match(line)
        task = strip_outcomes(m.group(2))
        if task:
            tasks.append("- [%s] %s" % ("x" if m.group(1) in ("x", "X") else " ", task))
    if not tasks:
        # never an empty checklist: without scope lines, the item itself is the one thing to do
        tasks = ["- [%s] %s" % ("x" if item["status"] == "done" else " ", clean_text(item["text"]))]
    parts += ["", "**Checklist**", ""] + tasks
    if item.get("outcomes"):
        parts += ["", "**Acceptance criteria**", ""] + ["- [ ] %s" % o["text"] for o in item["outcomes"]]
    if details:
        parts += ["", details]
    return "\n".join(parts) + "\n"


def export(root: Path, statuses: List[str], topic: Optional[str], repo: Optional[str],
           board: Optional[Any], columns: Dict[str, str], assignee: Optional[str] = None,
           files: Optional[List[Path]] = None, after_filing: str = "remove",
           warnings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Group the unfiled items into one ticket plan per (repo, board, status).

    Open checkbox items and every inline marker are filed; a done checkbox item never is.
    The board, first match wins: the item's `(todo)(Board)` marker, the front matter, `board`;
    each a number or a board name. Outcomes that cannot reach a ticket (no item, or an item
    already filed) and board markers on outcomes go to `warnings`."""
    warnings = [] if warnings is None else warnings
    store = as_store(root)
    boards: Dict[Tuple[str, str], Tuple[int, str]] = {}
    plans: Dict[Tuple[str, Optional[int], str], Dict[str, Any]] = {}
    problems = []
    for rel, text in (store.notes() if files is None else [(r, store.read(r)) for r in rels_of(store, files)]):
        note = parse(text, Path(rel).name)
        if topic and slug(topic) not in (slug(note["topic"]), slug(Path(rel).stem)):
            continue
        target_repo = note["meta"].get("repo") or repo
        target_board = note["meta"].get("board") or board
        target_assignee = note["meta"].get("assignee") or assignee
        if target_assignee and target_assignee.lower() == "none":
            target_assignee = "none"  # tickets.py assigns the user by default; "none" files it unassigned
        items = note_items(note, text)
        orphans = attach_outcomes(text, items)
        for o in orphans:
            warnings.append("%s:%d: outcome %r belongs to no item — put it under the item it is for"
                            % (rel, o["line"], o["text"]))
        for o in sorted(orphans + [o for it in items for o in it["outcomes"]], key=lambda o: o["line"]):
            if o["board"]:
                warnings.append("%s:%d: the board marker on outcome %r changes nothing — an outcome goes to "
                                "its item's ticket; put the board on the item's marker" % (rel, o["line"], o["text"]))
        for item in items:
            if item["ticket"] and item["status"] in statuses:
                for o in item["outcomes"]:
                    if not o["ticket"] and o["line"] != item["line"]:
                        warnings.append("%s:%d: outcome %r is under %s, which is already filed — add it to "
                                        "that ticket by hand" % (rel, o["line"], o["text"], item["ticket"]))
            if item["status"] not in statuses or item["ticket"]:
                continue
            if item["status"] == "done" and not item["inline"]:
                continue
            if not target_repo:
                problems.append("%s: no repo — add `repo: owner/name` to its front matter or pass --repo" % rel)
                break
            try:
                board_number, board_title = board_ref(item.get("board") or target_board, target_repo, boards)
            except NotesError as exc:
                raise NotesError("%s:%d: %s" % (rel, item["line"], exc))
            lane = "optional" if item.get("optional") else item["status"]  # an optional todo has its own column
            key = (target_repo, board_number, lane)
            plan = plans.setdefault(key, {"repo": target_repo, "board": board_number, "board_title": board_title,
                                          "status": lane,
                                          "column": columns.get(lane, DEFAULT_COLUMNS[lane]),
                                          "issues": [], "sources": {}, **store.plan_source(),
                                          "close": item["status"] == "done", "after_filing": after_filing})
            plan["board_title"] = plan["board_title"] or board_title
            title = ticket_title(item["text"])
            if any(i["title"] == title for i in plan["issues"]):
                title = ticket_title("%s (%s)" % (item["text"], note["topic"]))
            k = item_key(rel, item)
            issue = {"key": k, "title": title, "body": ticket_body(note["topic"], rel, item)}
            plan.setdefault("scope_counts", {})[k] = sum(1 for line in item.get("scope") or []
                                                         if strip_outcomes(SCOPE_RE.match(line).group(2)))
            plan.setdefault("outcome_counts", {})[k] = len(item["outcomes"])
            if target_assignee:
                issue["assignees"] = [target_assignee]
            plan["issues"].append(issue)
            plan["sources"][k] = {"file": rel, "line": item["line"], "text": item["text"], "title": title,
                                  "too_long": too_long(item["text"]),
                                  "repo_in_file": bool(note["meta"].get("repo")), "inline": item["inline"],
                                  "outcomes": [{"text": o["text"], "offset": o["line"] - item["line"]}
                                               for o in item["outcomes"]]}
    if problems:
        raise NotesError("cannot export:\n  " + "\n  ".join(dict.fromkeys(problems)))
    return list(plans.values())


def board_ref(value: Any, repo: str, cache: Dict[Tuple[str, str], Tuple[int, str]]
              ) -> Tuple[Optional[int], Optional[str]]:
    """A board given as a number or a name, to its number and, when looked up by name, its title.
    A name is found among the boards of the repo's owner, once per run."""
    if value in (None, ""):
        return None, None
    text = str(value).strip().lstrip("#")
    if text.isdigit():
        return int(text), None
    owner = repo.split("/")[0]
    key = (owner.lower(), text.lower())
    if key not in cache:
        found = find_board(owner, text)
        cache[key] = (found["number"], found["title"])
    return cache[key]


def scope_note(count: int, outcomes: int = 0) -> str:
    said = ["%d scope item%s" % (count, "" if count == 1 else "s")] if count else []
    said += ["%d outcome%s" % (outcomes, "" if outcomes == 1 else "s")] if outcomes else []
    return " (%s)" % ", ".join(said) if said else ""


def write_plans(plans: List[Dict[str, Any]], out: Path) -> List[Dict[str, Any]]:
    out.mkdir(parents=True, exist_ok=True)
    summary = []
    for plan in plans:
        name = "%s-%s-%s" % (slug(plan["repo"]), plan["board"] or "noboard", plan["status"])
        (out / (name + ".json")).write_text(json.dumps({"issues": plan["issues"]}, indent=2) + "\n", encoding="utf-8")
        meta = {k: plan.get(k) for k in ("repo", "board", "status", "column", "sources", "close", "root",
                                         "store", "after_filing")}
        (out / (name + ".meta.json")).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        summary.append({"plan": str(out / (name + ".json")), "repo": plan["repo"], "board": plan["board"],
                        "board_title": plan.get("board_title"),
                        "column": plan["column"], "closed_after": plan["close"],
                        "assignees": sorted({a for i in plan["issues"] for a in i.get("assignees", [])}),
                        "items": [i["title"] + scope_note(plan.get("scope_counts", {}).get(i["key"], 0),
                                                          plan.get("outcome_counts", {}).get(i["key"], 0))
                                  for i in plan["issues"]],
                        "needs_short_title": [{"key": k, "chars": len(clean_text(src["text"])), "text": src["text"],
                                               "title_now": src["title"]}
                                              for k, src in plan["sources"].items() if src.get("too_long")]})
    return summary


def block_end(lines: List[str], idx: int) -> int:
    """Index past an item line's own block: its indented children, as `parse` reads them."""
    base, j = indent(lines[idx]), idx + 1
    while j < len(lines) and (not lines[j].strip() or indent(lines[j]) > base):
        if not lines[j].strip():
            k = j
            while k < len(lines) and not lines[k].strip():
                k += 1
            if k >= len(lines) or indent(lines[k]) <= base:
                break
        j += 1
    return j


def ticket_url(ref: str, repo: str) -> Tuple[int, str]:
    """`#12` or `owner/name#12` to its number and issue URL; a bare `#12` belongs to `repo`."""
    where, number = ref.rsplit("#", 1)
    return int(number), "https://github.com/%s/issues/%s" % (where or repo, number)


def ticket_links(line: str, repo: str, titles: Optional[Dict[str, str]] = None) -> List[str]:
    """The link lines that replace a filed line: one per ticket it carries, as `→ [#N title](url)`.
    A link line is neither an item nor a scope bullet, so it is never filed and never joins a scope."""
    pad = line[:indent(line)]
    pairs = [(m.group(1).strip(), m.group(4)) for m in INLINE_RE.finditer(line) if m.group(4)]
    if not pairs:
        m = ITEM_RE.match(line) or LOOSE_RE.match(line)
        ref = TICKET_RE.search(m.group(3)) if m else None
        if ref:
            pairs = [(strip_outcomes(TICKET_RE.sub("", m.group(3))), ref.group(1))]
    out = []
    for text, ref in pairs:
        number, url = ticket_url(ref, repo)
        out.append("%s→ [#%d %s](%s)" % (pad, number, (titles or {}).get(text) or ticket_title(text), url))
    return out


def remove_filed(lines: List[str], filed: List[int], repo: str = "",
                 titles: Optional[Dict[str, str]] = None,
                 outcomes: Optional[List[int]] = None) -> List[Tuple[int, int]]:
    """Replace each filed line, and what belongs to it, with a link to its ticket, unless the line
    still holds an unfiled marker. `outcomes` are lines whose outcomes went into a filed ticket;
    one not already replaced with its item is removed, since the ticket now holds it.
    Returns the (first, last, linked) 1-based line ranges replaced, linked False for a removed outcome line."""
    spans = []
    for idx in sorted(set(filed)):
        line = lines[idx]
        if any(not m.group(4) for m in INLINE_RE.finditer(line)):
            continue  # another marker on this line is not filed yet: keep the line, its link marks the filed one
        end = block_end(lines, idx) if (ITEM_RE.match(line) or LOOSE_RE.match(line)) else idx + 1
        if INLINE_RE.search(line):
            end = scope_end(lines, end)
        spans.append((idx, outcome_end(lines, end), True))
    for idx in sorted(set(outcomes or [])):
        if not any(start <= idx < end for start, end, _ in spans) and not INLINE_RE.search(lines[idx]) \
                and all(m.group(3) for m in OUTCOME_RE.finditer(lines[idx])):
            spans.append((idx, idx + 1, False))
    for start, end, link in sorted(spans, reverse=True):
        lines[start:end] = ticket_links(lines[start], repo, titles) if link else []
    return sorted((start + 1, end, link) for start, end, link in spans)


def link_back(root: Path, meta: Dict[str, Any], numbers: Dict[str, int],
              backed_up: Optional[set] = None) -> List[str]:
    """Mark each filed item's line `→ #N`, found by its text even if the file moved lines around.
    With after_filing "remove" (the default), then remove the filed items, keeping <file>.bak.
    `backed_up` names the files already backed up in this run: a run files several plans (todo,
    optional, wip, done) one after another, and the .bak must hold the note as it was before the run."""
    backed_up = set() if backed_up is None else backed_up
    store = as_store(root)
    remove = meta.get("after_filing", "remove") == "remove"
    linked = []
    by_file: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
    for key, src in meta["sources"].items():
        if key in numbers:
            by_file.setdefault(src["file"], []).append((key, src))
    for rel, entries in by_file.items():
        note_key = store.label(rel)
        original = store.read(rel)
        lines = original.splitlines()
        filed: List[int] = []
        outcome_at: List[int] = []
        for key, src in entries:
            ref = "#%d" % numbers[key] if src["repo_in_file"] else "%s#%d" % (meta["repo"], numbers[key])
            at = None
            for idx, line in enumerate(lines):
                if src.get("inline"):
                    hit = next((m for m in INLINE_RE.finditer(line)
                                if m.group(1).strip() == src["text"] and not m.group(4)), None)
                    if hit:
                        lines[idx] = "%s → %s%s" % (line[:hit.end()], ref, line[hit.end():])
                        at = idx
                        break
                    continue
                m = ITEM_RE.match(line) or LOOSE_RE.match(line)
                if m and strip_outcomes(TICKET_RE.sub("", m.group(3))) == src["text"] \
                        and not TICKET_RE.search(m.group(3)) and not INLINE_RE.search(line):
                    lines[idx] = "%s → %s" % (line.rstrip(), ref)
                    at = idx
                    break
            if at is None:
                linked.append("%s: could not find %r to link %s — add `→ %s` to it by hand" % (rel, src["text"], ref, ref))
                continue
            filed.append(at)
            linked.append("%s:%d → %s" % (rel, at + 1, ref))
            outcome_at += mark_outcomes(lines, at, src.get("outcomes") or [], ref)
        keep = bool(remove and filed and note_key not in backed_up)
        if keep:
            backed_up.add(note_key)
        if remove and filed:
            titles = {src["text"]: src["title"] for src in meta["sources"].values() if src.get("title")}
            for first, last, link in remove_filed(lines, filed, meta["repo"], titles, outcome_at):
                linked.append("%s:%s %s (previous version in %s)"
                              % (rel, first if first == last else "%d-%d" % (first, last),
                                 "replaced by a link to its ticket" if link else "removed: its outcome is in the ticket",
                                 store.previous_label(rel)))
        if remove and filed:
            while lines and not lines[-1].strip():
                lines.pop()  # removing the last item leaves no trailing blank line
        store.write(rel, "\n".join(lines) + "\n" if lines else "", keep_previous=keep)
    return linked


def mark_outcomes(lines: List[str], at: int, outcomes: List[Dict[str, Any]], ref: str) -> List[int]:
    """Mark the outcomes of the item filed at line `at` with `→ ref`, each found at its offset from
    the item or, if the note moved, as the first unmarked outcome with its text below the item.
    One on the item's own line is marked by the item's link. Returns the lines marked."""
    marked = []
    for o in outcomes:
        if not o["offset"]:
            continue
        guess = at + o["offset"]
        for idx in [guess] + list(range(at + 1, len(lines))):
            if not 0 <= idx < len(lines):
                continue
            hit = next((m for m in OUTCOME_RE.finditer(lines[idx])
                        if m.group(1).strip() == o["text"] and not m.group(3)), None)
            if hit:
                lines[idx] = "%s → %s%s" % (lines[idx][:hit.end()], ref, lines[idx][hit.end():])
                marked.append(idx)
                break
    return marked


def retitle(plans_dir: Path, key: str, title: str) -> Dict[str, Any]:
    """Set the title of one exported item, in its plan and its meta, before `file` runs."""
    title = re.sub(r"\s+", " ", title).strip()
    if not title:
        raise NotesError("the title is empty")
    if len(title) > TITLE_MAX:
        raise NotesError("the title is %d characters; keep it to %d" % (len(title), TITLE_MAX))
    for plan_path in sorted(plans_dir.glob("*.json")):
        if plan_path.name.endswith(".meta.json"):
            continue
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        issue = next((i for i in plan["issues"] if i["key"] == key), None)
        if issue is None:
            continue
        if any(i["title"] == title and i["key"] != key for i in plan["issues"]):
            raise NotesError("another ticket in this plan already has the title %r" % title)
        old, issue["title"] = issue["title"], title
        plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        meta_path = plan_path.with_name(plan_path.stem + ".meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["sources"][key]["title"] = title
        meta["sources"][key]["too_long"] = False
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        return {"key": key, "title": title, "was": old, "plan": str(plan_path)}
    raise NotesError("no exported item with key %r in %s" % (key, plans_dir))


def tickets_script() -> Path:
    """tickets.py from the shared ticket-management skill: beside this skill in a built bundle,
    or in plugins/_shared when running from the repository."""
    skills = Path(__file__).resolve().parent.parent.parent
    for candidate in (skills / "ticket-management" / "scripts" / "tickets.py",
                      skills.parent.parent / "_shared" / "skills" / "ticket-management" / "scripts" / "tickets.py"):
        if candidate.is_file():
            return candidate
    raise NotesError("ticket-management/scripts/tickets.py is missing beside this skill")


def file_plans(root: Optional[Path], plans_dir: Path) -> List[Dict[str, Any]]:
    """File every exported plan. Each plan names the folder its notes were read from, so a plan
    exported with --file links back into that file; `root` serves plans that predate it."""
    results = []
    backed_up: set = set()
    db: Optional[PgStore] = None
    for plan in sorted(plans_dir.glob("*.json")):
        if plan.name.endswith(".meta.json"):
            continue
        meta = json.loads(plan.with_name(plan.stem + ".meta.json").read_text(encoding="utf-8"))
        if meta.get("store") == PgStore.kind:
            db = db or open_db()
            if db is None:
                ignored = ignored_env()
                raise NotesError("%s was exported from the database, but %s" % (
                    plan.name, "notes is not set up here for the database %s names: run `notes.py db-setup`"
                    % ignored if ignored else "AI_AGENCY_DATABASE_URL is not set here"))
            target: Any = db
        else:
            target = Path(meta["root"]) if meta.get("root") else root
        cmd = [sys.executable, str(tickets_script()), "batch", "--plan", str(plan)]
        if meta["board"]:
            cmd += ["--project", str(meta["board"]), "--status", meta["column"]]
        env = dict(os.environ, GH_REPO=meta["repo"])
        run = subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)
        if run.returncode != 0:
            raise CheckFailed("filing %s into %s failed: %s" % (plan.name, meta["repo"], run.stderr.strip()))
        report = json.loads(run.stdout)
        numbers = {i["key"]: i["number"] for i in report["issues"]}
        closed = []
        if meta.get("close"):
            for issue in report["issues"]:
                if not issue["created"]:
                    continue
                done = subprocess.run([sys.executable, str(tickets_script()), "close", "--issue", str(issue["number"]),
                                       "--reason", "completed"], capture_output=True, text=True, env=env, check=False)
                if done.returncode != 0:
                    raise CheckFailed("#%d was created in %s but could not be closed: %s"
                                      % (issue["number"], meta["repo"], done.stderr.strip()))
                closed.append(issue["number"])
        results.append({"repo": meta["repo"], "board": meta["board"], "column": meta["column"],
                        "created": report["created"], "skipped": report["skipped"], "closed": closed,
                        "issues": [{"number": i["number"], "title": i["title"], "created": i["created"]}
                                   for i in report["issues"]],
                        "linked": link_back(target, meta, numbers, backed_up)})
    return results


# --- commands ----------------------------------------------------------------


def cmd_where(args) -> Any:
    db = None if args.root else open_db()
    if db is not None:
        return db.describe()
    root, source = resolve_root(args.root)
    where: Dict[str, Any] = {"root": str(root), "from": source, "exists": root.is_dir()}
    ignored = None if args.root else ignored_env()
    if ignored:
        where["database_ignored"] = ("%s names a database, but notes was never set up for this project here; "
                                     "run `notes.py db-setup` to use it" % ignored)
    return where


def cmd_set_root(args) -> Any:
    root = normalize_path(args.path)
    if not root.is_dir():
        raise NotesError("%s does not exist; create it first" % root)
    return {"root": str(root), "saved_in": str(save_config(root=args.path))}


def find_board(owner: str, wanted: str) -> Dict[str, Any]:
    """A board of `owner` by exact title (case-insensitive), through board.py's GraphQL plumbing."""
    sys.path.insert(0, str(tickets_script().parent))
    import board  # type: ignore
    nodes = "projectsV2(first:50){nodes{number title closed}}"
    data = board.graphql("query($owner:String!){repositoryOwner(login:$owner){... on User{%s} ... on Organization{%s}}}"
                         % (nodes, nodes), owner=owner)
    boards = (((data.get("repositoryOwner") or {}).get("projectsV2") or {}).get("nodes")) or []
    match = [b for b in boards if not b["closed"] and b["title"].strip().lower() == wanted.strip().lower()]
    if not match:
        raise NotesError("%s has no open board named %r. Boards: %s"
                         % (owner, wanted, ", ".join("#%d %s" % (b["number"], b["title"]) for b in boards) or "none"))
    return match[0]


def cmd_defaults(args) -> Any:
    cfg = load_config()
    changes: Dict[str, Any] = {}
    if args.repo:
        if args.repo.lower() == "none":
            changes["repo"] = None
        elif not re.match(r"^[\w.-]+/[\w.-]+$", args.repo):
            raise NotesError("--repo is owner/name, not %r" % args.repo)
        else:
            changes["repo"] = args.repo
    if args.board:
        if args.board.lower() == "none":
            changes.update(board=None, board_title=None)
        elif args.board.isdigit():
            changes.update(board=int(args.board), board_title=None)
        else:
            repo = changes.get("repo") or cfg.get("repo")
            if not repo:
                raise NotesError("set --repo first: a board is found by name among its owner's boards")
            found = find_board(repo.split("/")[0], args.board)
            changes.update(board=found["number"], board_title=found["title"])
    if args.assignee:
        changes["assignee"] = None if args.assignee.lower() == "default" else args.assignee
    if args.after_filing:
        if args.after_filing not in AFTER_FILING:
            raise NotesError("--after-filing is remove or link")
        changes["after_filing"] = args.after_filing
    if changes:
        save_config(**changes)
        cfg = load_config()
    return {"repo": cfg.get("repo"), "board": cfg.get("board"), "board_title": cfg.get("board_title"),
            "assignee": cfg.get("assignee", DEFAULT_ASSIGNEE),
            "after_filing": cfg.get("after_filing", "remove"), "saved_in": str(config_path())}


def cmd_add(args) -> Any:
    kind = "todo" if args.todo else "wip" if args.wip else "note"
    entry = " ".join(args.text).strip()
    if not entry:
        raise NotesError("nothing to add")
    store, _ = open_store(args.root)
    existing = [rel for rel, text in store.notes()
                if slug(parse(text, Path(rel).name)["topic"]) == slug(args.topic)
                or slug(Path(rel).stem) == slug(args.topic)]
    rel = existing[0] if existing else "%s.md" % slug(args.topic)
    text = store.read(rel) if store.exists(rel) else ""
    store.write(rel, add_to(text, args.topic, kind, entry, dt.date.today().isoformat()))
    return {"file": str(Path(rel)), "added": kind, "text": entry}


def scan_items(root: Any, topic: Optional[str], files: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    rows = []
    store = as_store(root)
    for rel, text in (store.notes() if files is None else [(r, store.read(r)) for r in rels_of(store, files)]):
        note = parse(text, Path(rel).name)
        if topic and slug(topic) not in (slug(note["topic"]), slug(Path(rel).stem)):
            continue
        for it in note_items(note, text):
            rows.append({"topic": note["topic"], "file": rel, "line": it["line"], "status": it["status"],
                         "text": it["text"], "ticket": it["ticket"], "group": it["group"],
                         "loose": it["loose"], "inline": it["inline"],
                         "repo": note["meta"].get("repo"), "board": note["meta"].get("board")})
    return rows


def cmd_scan(args) -> Any:
    store, files = open_store(args.root, args.file)
    return scan_items(store, args.topic, files)


def cmd_status(args) -> Any:
    store, files = open_store(args.root, args.file)
    rows = scan_items(store, args.topic, files)
    topics: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        t = topics.setdefault(r["topic"], {"file": r["file"], "wip": 0, "todo": 0, "done": 0, "dropped": 0,
                                            "unfiled_open": 0, "unfiled_done_markers": 0, "loose": 0})
        t[r["status"]] += 1
        t["unfiled_open"] += r["status"] in ("todo", "wip") and not r["ticket"]
        t["unfiled_done_markers"] += r["status"] == "done" and r["inline"] and not r["ticket"]
        t["loose"] += r["loose"]
    return topics


def cmd_organize(args) -> Any:
    if Path(args.file).is_file():  # a path as given, relative to here: the file itself
        store, rel, label = FileStore(Path(args.file).parent), Path(args.file).name, str(Path(args.file))
    else:
        store, rels = open_store(args.root, args.file)
        rel = rels[0]
        label = store.label(rel)
    before = store.read(rel)
    after = organize_text(before, Path(rel).name)
    diff = compare(before, after)
    if diff["lost"] or diff["added"]:
        raise CheckFailed("organize would change content, so nothing was written: %s" % json.dumps(diff))
    if args.write and after != before:
        store.write(rel, after, keep_previous=True)
    return {"file": label, "changed": after != before, "written": bool(args.write and after != before),
            "preview": None if args.write else after}


def cmd_check(args) -> Any:
    if args.topic:
        path = normalize_path(args.topic)
        if path.is_file():
            store, rels = FileStore(path.resolve().parent), [path.name]
        else:  # a topic by its name, on files as in the database
            store = (None if args.root else open_db()) or FileStore(notes_root(args.root))
            found = find_note(store, args.topic)
            if found is None:
                raise NotesError("no note %s in %s" % (args.topic, store.label("")))
            rels = [found]
        before = store.previous(rels[0])
        if before is None:
            raise NotesError("%s has no previous version to compare with" % store.label(rels[0]))
        diff = compare(before, store.read(rels[0]))
        if diff["lost"] or diff["added"]:
            raise CheckFailed("content differs: %s" % json.dumps(diff, ensure_ascii=False))
        return {"same_content": True}
    if not (args.before and args.after):
        raise NotesError("check takes BEFORE AFTER files, or --topic T")
    diff = compare(Path(args.before).read_text(encoding="utf-8"), Path(args.after).read_text(encoding="utf-8"))
    if diff["lost"] or diff["added"]:
        raise CheckFailed("content differs: %s" % json.dumps(diff, ensure_ascii=False))
    return {"same_content": True}


def cmd_export(args) -> Any:
    statuses = [s.strip() for s in args.status.split(",") if s.strip()]
    bad = [s for s in statuses if s not in ("todo", "wip", "done")]
    if bad:
        raise NotesError("--status takes todo, wip and/or done, not %s" % ", ".join(bad))
    columns = {"todo": args.todo_column, "optional": args.optional_column, "wip": args.wip_column,
               "done": args.done_column}
    cfg = load_config()
    repo = args.repo or cfg.get("repo")
    board = args.board or cfg.get("board")
    assignee = args.assignee or cfg.get("assignee", DEFAULT_ASSIGNEE)
    after_filing = "link" if args.keep else cfg.get("after_filing", "remove")
    root, files = open_store(args.root, args.file)
    warnings: List[str] = []
    plans = export(root, statuses, args.topic, repo, board, columns, assignee, files, after_filing, warnings)
    result: Dict[str, Any] = {"plans": write_plans(plans, Path(args.out)) if plans else []}
    if not plans:
        result["message"] = "nothing to file: every open item already has a ticket"
    if warnings:
        result["outcome_warnings"] = warnings
    return result


def cmd_file(args) -> Any:
    if not args.yes:
        raise NotesError("filing creates GitHub issues; show the export to the user first, then pass --yes")
    plans = Path(args.plans)
    metas = [json.loads(m.read_text(encoding="utf-8")) for m in plans.glob("*.meta.json")]
    root = None if metas and all(m.get("root") or m.get("store") == PgStore.kind for m in metas) \
        else notes_root(args.root)
    return file_plans(root, plans)


def main(argv: Optional[List[str]] = None) -> int:
    # Notes and their "→ #N" markers are UTF-8; a Windows console defaults to cp1252 and would crash.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", help="notes folder (overrides $NOTES_DIR and the saved one)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("where", help="the notes folder in use, and where that came from")
    p = sub.add_parser("set-root", help="remember the notes folder")
    p.add_argument("path")
    p = sub.add_parser("add", help="capture a todo, an in-progress item or a note")
    p.add_argument("--topic", required=True)
    kind = p.add_mutually_exclusive_group(required=True)
    kind.add_argument("--todo", action="store_true")
    kind.add_argument("--wip", action="store_true")
    kind.add_argument("--note", action="store_true")
    p.add_argument("text", nargs="+")
    for name in ("scan", "status"):
        p = sub.add_parser(name)
        p.add_argument("--topic")
        p.add_argument("--file", help="one notes file, anywhere; instead of the whole notes folder")
        p.add_argument("--json", action="store_true")
    p = sub.add_parser("organize", help="regroup one file into the standard sections")
    p.add_argument("--file", required=True, help="path, or a name inside the notes folder")
    p.add_argument("--write", action="store_true", help="write it (keeps <file>.bak); default is a preview")
    p = sub.add_parser("check", help="prove an edit lost or duplicated no line")
    p.add_argument("before", nargs="?")
    p.add_argument("after", nargs="?")
    p.add_argument("--topic", help="compare a note with its version before the last rewrite (files or database)")
    p = sub.add_parser("defaults", help="show or set where tickets go when a topic names nothing")
    p.add_argument("--repo", help="owner/name, or none")
    p.add_argument("--board", help="project number or exact board name, or none")
    p.add_argument("--assignee", help="login, @me, none (unassigned), or default (@me)")
    p.add_argument("--after-filing", help="remove (default): take filed items out of the note; link: keep them, marked → #N")
    p = sub.add_parser("export", help="unfiled items to ticket plans")
    p.add_argument("--status", default="todo,wip,done")
    p.add_argument("--topic")
    p.add_argument("--file", help="one notes file, anywhere; instead of the whole notes folder")
    p.add_argument("--repo", help="owner/name for topics whose front matter names none")
    p.add_argument("--board", help="board number or exact name, for topics whose front matter names none")
    p.add_argument("--todo-column", default=DEFAULT_COLUMNS["todo"])
    p.add_argument("--optional-column", default=DEFAULT_COLUMNS["optional"])
    p.add_argument("--wip-column", default=DEFAULT_COLUMNS["wip"])
    p.add_argument("--done-column", default=DEFAULT_COLUMNS["done"])
    p.add_argument("--assignee", help="login, @me or none; overrides the saved default")
    p.add_argument("--keep", action="store_true", help="this run, keep filed items in the note, marked → #N")
    p.add_argument("--out", required=True)
    p = sub.add_parser("retitle", help="give an exported item a short title before filing")
    p.add_argument("--plans", required=True)
    p.add_argument("--key", required=True, help="the item's key, from export's needs_short_title")
    p.add_argument("--title", required=True)
    p = sub.add_parser("db-setup", help="keep notes in Postgres: the string in the project's .env, the driver, the tables")
    p.add_argument("--connect", action="store_true", help="type a new connection string even if one is set")
    p.add_argument("--trust", action="store_true", help="use the database the project's .env already names")
    p = sub.add_parser("file", help="create the exported tickets and link them back into the notes")
    p.add_argument("--plans", required=True)
    p.add_argument("--yes", action="store_true", help="the user approved the exported list")
    args = parser.parse_args(argv)
    handlers = {"where": cmd_where, "set-root": cmd_set_root, "add": cmd_add, "scan": cmd_scan,
                "status": cmd_status, "organize": cmd_organize, "check": cmd_check,
                "defaults": cmd_defaults, "export": cmd_export, "file": cmd_file, "db-setup": cmd_db_setup,
                "retitle": lambda a: retitle(Path(a.plans), a.key, a.title)}
    try:
        result = handlers[args.cmd](args)
    except NotesError as exc:
        print("notes: %s" % exc, file=sys.stderr)
        return exc.exit_code
    finally:
        while OPENED:
            OPENED.pop().close()
    if args.cmd == "organize" and result.get("preview") is not None:
        print(result["preview"], end="")
    elif args.cmd == "status" and not getattr(args, "json", False):
        if not result:
            print("no items yet")
        for topic, t in result.items():
            print("%-28s %2d in progress  %2d todo  %2d done   %d open unfiled%s  (%s)"
                  % (topic[:28], t["wip"], t["todo"], t["done"], t["unfiled_open"],
                     ", %d loose" % t["loose"] if t["loose"] else "", t["file"]))
    elif args.cmd == "scan" and not getattr(args, "json", False):
        for r in result:
            print("%-8s %s:%d  %s%s" % (r["status"], r["file"], r["line"], r["text"],
                                        "  → %s" % r["ticket"] if r["ticket"] else ""))
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
