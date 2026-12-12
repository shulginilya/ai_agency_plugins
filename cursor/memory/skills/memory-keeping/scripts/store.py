"""The Postgres side (Neon, or any Postgres): the only module that imports the driver."""

from __future__ import annotations

import contextlib
import datetime as dt
import threading
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

import memconfig

Clauses = List[Dict[str, str]]

# A memory's fields, as records builds them, and the column each is kept in.
MEMORY_COLUMNS = {
    "_id": "id", "scope": "scope", "project": "project", "owner": "owner", "type": "type", "title": "title",
    "body": "body", "tags": "tags", "source": "source", "status": "status", "pinned": "pinned",
    "version": "version", "createdAt": "created_at", "confirmedAt": "confirmed_at", "usedAt": "used_at",
    "reviewAfter": "review_after", "supersededBy": "superseded_by", "purgeAt": "purge_at", "origin": "origin",
}
OPTIONAL_MEMORY_FIELDS = ("origin",)  # a crew memory's project of origin; other memories have no such field
EVENT_COLUMNS = {
    "_id": "id", "action": "action", "memory": "memory", "project": "project", "scope": "scope", "owner": "owner",
    "actor": "actor", "session": "session", "version": "version", "at": "at", "fromScope": "from_scope",
}
OPTIONAL_EVENT_FIELDS = ("fromScope",)  # left out of an event that has none, as records.event leaves it out
# The log, newest first. A memory's version breaks a tie of time; a forget keeps the version of the change before
# it, and "forget" sorts ahead of every other action: a new action must too, which is why a confirmation is logged
# as "reconfirm" and an archiving as "shelve".
EVENT_ORDER = [("at", -1), ("version", -1), ("action", 1)]
AUTH_STATES = ("28P01", "28000")  # invalid_password, invalid_authorization_specification
AUTH_WORDS = ("password authentication failed", "authentication failed", "no pg_hba.conf entry")
CONNECT_TIMEOUT = 5  # seconds for one address: a Neon database that scaled to zero takes a moment to wake
# Seconds for the whole connect, however many addresses the host has (a Neon host has six, each tried in turn):
# well inside the session-start hook's 20 s, with room for its queries.
CONNECT_BUDGET = 7
NOT_FOUND_WORDS = ("does not exist",)  # the server's answer for a database or role it does not have
# No startup "options": Neon's pooled address (PgBouncer) refuses settings it does not track, and they would
# replace the options a string names. Times are turned to UTC here instead of by the session's TimeZone.
WEIGHTS = "{0.1, 0.1, 0.5, 1.0}"  # D, C (body), B (tags), A (title): the 1:5:10 the text index had

# Each is created when missing; the name in the second place is what says whether it is there.
SCHEMA: List[Tuple[str, str]] = [
    ("memory_search_text", """
        CREATE OR REPLACE FUNCTION memory_search_text(title text, tags text[], body text) RETURNS tsvector
        LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
            SELECT setweight(to_tsvector('english'::regconfig, coalesce(title, '')), 'A')
                || setweight(to_tsvector('english'::regconfig, coalesce(array_to_string(tags, ' '), '')), 'B')
                || setweight(to_tsvector('english'::regconfig, coalesce(body, '')), 'C')
        $$"""),
    ("memories", """
        CREATE TABLE IF NOT EXISTS memories (
            id text PRIMARY KEY,
            scope text NOT NULL,
            project text NOT NULL,
            owner text NOT NULL,
            type text NOT NULL,
            title text NOT NULL,
            body text NOT NULL,
            tags text[] NOT NULL DEFAULT '{}',
            source jsonb NOT NULL DEFAULT '{}',
            status text NOT NULL,
            pinned boolean NOT NULL DEFAULT false,
            version integer NOT NULL,
            created_at timestamptz,
            confirmed_at timestamptz,
            used_at timestamptz,
            review_after timestamptz,
            superseded_by text,
            purge_at timestamptz,
            origin text,
            search tsvector GENERATED ALWAYS AS (memory_search_text(title, tags, body)) STORED
        )"""),
    ("memories_search", "CREATE INDEX IF NOT EXISTS memories_search ON memories USING gin (search)"),
    ("memories_recent", "CREATE INDEX IF NOT EXISTS memories_recent "
                        "ON memories (project, pinned DESC, confirmed_at DESC)"),
    ("memory_events", """
        CREATE TABLE IF NOT EXISTS memory_events (
            id text PRIMARY KEY,
            action text NOT NULL,
            memory text NOT NULL,
            project text NOT NULL,
            scope text NOT NULL,
            owner text NOT NULL,
            actor text NOT NULL,
            session text,
            version integer NOT NULL,
            at timestamptz NOT NULL,
            from_scope text
        )"""),
    ("events_by_project", "CREATE INDEX IF NOT EXISTS events_by_project "
                          "ON memory_events (project, scope, at DESC, version DESC, action COLLATE \"C\")"),
    ("events_by_scope", "CREATE INDEX IF NOT EXISTS events_by_scope "
                        "ON memory_events (scope, at DESC, version DESC, action COLLATE \"C\")"),
    ("events_by_memory", "CREATE INDEX IF NOT EXISTS events_by_memory "
                         "ON memory_events (memory, at DESC, version DESC, action COLLATE \"C\")"),
]
EVENT_SORT = 'at DESC, version DESC, action COLLATE "C"'  # byte order, as EVENT_ORDER sorts in Python
RECENT_SORT = "pinned DESC, confirmed_at DESC NULLS LAST, id"


class Unavailable(Exception):
    """Memory cannot be used right now. The message is safe to show."""


class AuthFailed(Unavailable):
    pass


def _where(visible: Clauses, columns: Dict[str, str]) -> Tuple[str, List[Any]]:
    """The clauses as SQL: a row counts when it matches one of them, field for field. [{}] matches every row."""
    parts, params = [], []
    for clause in visible:
        terms = []
        for key, value in sorted(clause.items()):
            terms.append("%s = %%s" % columns[key])  # a KeyError for a field no clause may name
            params.append(value)
        parts.append("(%s)" % (" AND ".join(terms) or "TRUE"))
    return "(%s)" % (" OR ".join(parts) or "FALSE"), params


def _utc(value: Any) -> Any:
    return value.astimezone(dt.timezone.utc) if isinstance(value, dt.datetime) else value


def _memory(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    out = {field: _utc(row[column]) for field, column in MEMORY_COLUMNS.items()}
    for field in OPTIONAL_MEMORY_FIELDS:
        if out[field] is None:
            del out[field]
    return out


def _event(row: Dict[str, Any]) -> Dict[str, Any]:
    out = {field: _utc(row[column]) for field, column in EVENT_COLUMNS.items()}
    for field in OPTIONAL_EVENT_FIELDS:
        if out[field] is None:
            del out[field]
    return out


class PostgresStore:
    def __init__(self, uri: str):
        try:
            import psycopg
            from psycopg.rows import dict_row
            from psycopg.types.json import Jsonb
        except ImportError:
            raise Unavailable("the Postgres driver is not installed: run /memory:setup")
        self._psycopg = psycopg
        self._jsonb = Jsonb
        self._uri = uri
        self._connection = self._connect(lambda: psycopg.connect(
            uri, autocommit=True, row_factory=dict_row, connect_timeout=CONNECT_TIMEOUT))

    def _connect(self, opening: Callable[[], Any]) -> Any:
        """Open the connection within CONNECT_BUDGET seconds in all. A connection that opens after that is closed
        by the thread that opened it."""
        outcome: Dict[str, Any] = {}
        late = threading.Event()

        def attempt() -> None:
            try:
                connection = opening()
            except BaseException as exc:  # handed to the caller below
                outcome["error"] = exc
                return
            if late.is_set():
                connection.close()
            else:
                outcome["connection"] = connection

        worker = threading.Thread(target=attempt, name="memory-connect", daemon=True)
        worker.start()
        worker.join(CONNECT_BUDGET)
        if worker.is_alive():
            late.set()
            if "connection" in outcome:  # opened in the instant between the join and the flag
                return outcome["connection"]
            raise Unavailable("the database does not answer")
        with self._errors():
            if "error" in outcome:
                raise outcome["error"]
            return outcome["connection"]

    @contextlib.contextmanager
    def _errors(self) -> Iterator[None]:
        psycopg = self._psycopg
        try:
            yield
        except psycopg.OperationalError as exc:
            state = getattr(exc, "sqlstate", None)
            text = str(exc).lower()
            if state in AUTH_STATES or any(words in text for words in AUTH_WORDS):
                raise AuthFailed("the database refused the login")
            if "channel binding" in text:
                raise Unavailable("the server cannot bind the login to a TLS certificate (channel binding): name an "
                                  "sslmode in the connection string, e.g. sslmode=require, to connect without it")
            if any(words in text for words in NOT_FOUND_WORDS):
                raise Unavailable("the database or user named in the connection string does not exist")
            if state and not state.startswith("08"):
                raise Unavailable("the database returned error %s" % state)
            raise Unavailable("the database does not answer")
        except psycopg.Error as exc:
            state = getattr(exc, "sqlstate", None)
            if state:
                raise Unavailable("the database returned error %s" % state)
            raise Unavailable("the database cannot be used: %s" % memconfig.redact(str(exc), self._uri)[:200])
        except ValueError as exc:
            raise Unavailable("the database cannot be used: %s" % memconfig.redact(str(exc), self._uri)[:200])

    def _rows(self, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
        with self._errors():
            return self._connection.execute(sql, params).fetchall()

    def close(self) -> None:
        self._connection.close()

    def ping(self) -> None:
        """Raise unless the database answers and takes this login; the tables need not exist yet."""
        self._rows("SELECT 1 AS ok", [])

    def check(self) -> None:
        """Raise unless the database answers and this login may read the memories."""
        self._rows("SELECT id FROM memories LIMIT 1", [])

    def _present(self) -> Set[str]:
        names = [name for name, _ in SCHEMA]
        found = self._rows("SELECT c.relname AS name FROM pg_class c "
                           "WHERE c.relnamespace = current_schema()::regnamespace AND c.relname = ANY(%s) "
                           "UNION SELECT p.proname FROM pg_proc p "
                           "WHERE p.pronamespace = current_schema()::regnamespace AND p.proname = ANY(%s)",
                           [names, names])
        return {row["name"] for row in found}

    def ensure_indexes(self) -> bool:
        """Create the tables, the search function and the indexes that are missing; True when one was."""
        before = self._present()
        for name, statement in SCHEMA:
            if name not in before:
                self._run(statement)
        return self._present() != before

    def _run(self, sql: str, params: Optional[List[Any]] = None) -> int:
        with self._errors():
            return self._connection.execute(sql, params or []).rowcount

    def _values(self, doc: Dict[str, Any]) -> Tuple[List[str], List[Any]]:
        columns, values = [], []
        for field, column in MEMORY_COLUMNS.items():
            value = doc.get(field)
            columns.append(column)
            values.append(self._jsonb(value) if field == "source" else value)
        return columns, values

    def _insert_sql(self, doc: Dict[str, Any], skip_taken: bool) -> Tuple[str, List[Any]]:
        unknown = set(doc) - set(MEMORY_COLUMNS)
        if unknown:
            raise ValueError("a memory has no field %s" % ", ".join(sorted(unknown)))
        columns, values = self._values(doc)
        sql = "INSERT INTO memories (%s) VALUES (%s)" % (", ".join(columns), ", ".join(["%s"] * len(columns)))
        if skip_taken:
            sql += " ON CONFLICT (id) DO NOTHING RETURNING id"
        return sql, values

    def insert(self, doc: Dict[str, Any]) -> None:
        self._run(*self._insert_sql(doc, skip_taken=False))

    def existing(self, ids: List[str]) -> Set[str]:
        """Which of these ids are taken, by any project or role. Only the ids are read."""
        if not ids:
            return set()
        return {row["id"] for row in self._rows("SELECT id FROM memories WHERE id = ANY(%s)", [list(ids)])}

    def add(self, doc: Dict[str, Any]) -> bool:
        """Insert unless the id is taken: False then, and nothing changes."""
        return bool(self._rows(*self._insert_sql(doc, skip_taken=True)))

    # "visible" is records.visible(): a memory counts when it matches one of its clauses
    def get(self, visible: Clauses, memory_id: str) -> Optional[Dict[str, Any]]:
        where, params = _where(visible, MEMORY_COLUMNS)
        found = self._rows("SELECT * FROM memories WHERE id = %%s AND %s" % where, [memory_id] + params)
        return _memory(found[0]) if found else None

    def recent(self, visible: Clauses, limit: int) -> List[Dict[str, Any]]:
        where, params = _where(visible, MEMORY_COLUMNS)
        return [_memory(row) for row in self._rows(
            "SELECT * FROM memories WHERE %s ORDER BY %s LIMIT %%s" % (where, RECENT_SORT), params + [limit])]

    def everything(self, visible: Clauses) -> List[Dict[str, Any]]:
        where, params = _where(visible, MEMORY_COLUMNS)
        return [_memory(row) for row in self._rows(
            "SELECT * FROM memories WHERE %s ORDER BY %s" % (where, RECENT_SORT), params)]

    def search(self, visible: Clauses, query: str, limit: int) -> List[Dict[str, Any]]:
        # plain words only, any of them: each becomes its own plain query, and the queries are OR-ed
        words = [word.lstrip("-") for word in query.replace('"', " ").replace("\x00", "").split()]
        words = [word for word in words if word]
        if not words:
            return []
        either = " || ".join(["plainto_tsquery('english', %s)"] * len(words))
        where, params = _where(visible, MEMORY_COLUMNS)
        sql = ("SELECT *, ts_rank('%s', search, q) AS score FROM memories, (SELECT %s AS q) AS asked "
               "WHERE search @@ q AND %s ORDER BY score DESC, %s LIMIT %%s" % (WEIGHTS, either, where, RECENT_SORT))
        return [_memory(row) for row in self._rows(sql, words + params + [limit])]

    def count(self, visible: Clauses) -> int:
        where, params = _where(visible, MEMORY_COLUMNS)
        return self._rows("SELECT count(*) AS n FROM memories WHERE %s" % where, params)[0]["n"]

    def change(self, visible: Clauses, memory_id: str, version: int,
               changes: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The changed memory at its next version, or None when it is gone or no longer at this one."""
        sets, values = [], []
        for field, value in changes.items():
            if field in ("_id", "version") or field not in MEMORY_COLUMNS:
                raise ValueError("a change cannot set %s" % field)
            sets.append("%s = %%s" % MEMORY_COLUMNS[field])
            values.append(self._jsonb(value) if field == "source" else value)
        sets.append("version = version + 1")
        where, params = _where(visible, MEMORY_COLUMNS)
        found = self._rows("UPDATE memories SET %s WHERE id = %%s AND version = %%s AND %s RETURNING *"
                           % (", ".join(sets), where), values + [memory_id, version] + params)
        return _memory(found[0]) if found else None

    def delete(self, visible: Clauses, memory_id: str, version: int) -> Optional[Dict[str, Any]]:
        """The deleted memory, or None when it is gone or no longer at that version."""
        where, params = _where(visible, MEMORY_COLUMNS)
        found = self._rows("DELETE FROM memories WHERE id = %%s AND version = %%s AND %s RETURNING *" % where,
                           [memory_id, version] + params)
        return _memory(found[0]) if found else None

    def log(self, event: Dict[str, Any]) -> None:
        unknown = set(event) - set(EVENT_COLUMNS)
        if unknown:
            raise ValueError("an event has no field %s" % ", ".join(sorted(unknown)))
        columns = [EVENT_COLUMNS[field] for field in EVENT_COLUMNS]
        self._run("INSERT INTO memory_events (%s) VALUES (%s)" % (", ".join(columns), ", ".join(["%s"] * len(columns))),
                  [event.get(field) for field in EVENT_COLUMNS])

    def events(self, visible: Clauses, memory_id: Optional[str], limit: int) -> List[Dict[str, Any]]:
        # one sorted, limited branch per clause, each read from its index, then the newest of them all (UNION: a row two clauses match comes once)
        branches, params = [], []
        for clause in visible:
            where, values = _where([clause], EVENT_COLUMNS)
            if memory_id is not None:
                where += " AND memory = %s"
                values.append(memory_id)
            branches.append("(SELECT * FROM memory_events WHERE %s ORDER BY %s LIMIT %%s)" % (where, EVENT_SORT))
            params += values + [limit]
        if not branches:
            return []
        sql = "SELECT * FROM (%s) AS found ORDER BY %s LIMIT %%s" % (" UNION ".join(branches), EVENT_SORT)
        return [_event(row) for row in self._rows(sql, params + [limit])]

    def last_events(self, visible: Clauses, memory_ids: List[str], actions: Tuple[str, ...]) -> Dict[str, Any]:
        """For each of these memories, the newest of its events with one of these actions, in one query."""
        if not memory_ids:
            return {}
        where, params = _where(visible, EVENT_COLUMNS)
        rows = self._rows("SELECT DISTINCT ON (memory) * FROM memory_events WHERE memory = ANY(%%s) "
                          "AND action = ANY(%%s) AND %s ORDER BY memory, %s" % (where, EVENT_SORT),
                          [list(memory_ids), list(actions)] + params)
        return {row["memory"]: _event(row) for row in rows}

    def mark_used(self, visible: Clauses, memory_id: str, when: Any) -> None:
        where, params = _where(visible, MEMORY_COLUMNS)
        self._run("UPDATE memories SET used_at = %%s WHERE id = %%s AND %s" % where, [when, memory_id] + params)
