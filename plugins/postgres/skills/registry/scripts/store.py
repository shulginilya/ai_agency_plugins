"""The registry's connection, the read API over it, and the one way a record is written.

The read API is what registry.py list/get and the MCP server both give. Every response is
{"api_version": 1, "type": <kind>, ...}: list_records adds "items", get_record adds "item", and for a crew
also the full "roles" and "members" on it and their "skills" and "agents". Each record is valid against its kind's JSON
Schema. Reads run in one read-only transaction, so the database itself refuses a write and every part of a
response is from the same moment. lock and write are for seed.py and transfer.py. A failure is a Refused or
an Unavailable, whose message is safe to show: never the connection string.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import registry  # noqa: E402  (puts the postgres-layer skill's scripts on the path)
import pgconfig  # noqa: E402
import pgmigrate  # noqa: E402

API_VERSION = 1  # raised only when a field is removed or changes its meaning, never when one is added
# the columns of each kind's own table; the links are read and written beside them
COLUMNS = {"skill": ("name", "description", "license", "version"), "agent": ("name", "description", "model", "tools"),
           "role": ("name", "title", "description"), "member": ("name", "role", "specialty", "description"),
           "crew": ("name", "description")}
LINKED = ("role", "member")  # the kinds with skills and agents, each in a table of its own: role_skill, ...

Records = Dict[str, Dict[str, Dict[str, Any]]]


class Refused(Exception):
    """The request names no such type or record."""


class Unavailable(Exception):
    """The registry cannot be used. The message says what to do and is safe to show."""


@contextlib.contextmanager
def session(env: Mapping[str, str] = os.environ) -> Iterator[Any]:
    """A connection to the registry's database. Any database failure inside becomes an Unavailable."""
    try:
        found = pgconfig.uri(env)
        uri = pgconfig.connection(found, env) if found else None
    except pgconfig.ConfigError as exc:
        raise Unavailable("%s." % str(exc).rstrip("."))
    if uri is None:
        raise Unavailable("no database is connected yet. Run /postgres:setup, then run this again.")
    pgconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        raise Unavailable("the Postgres driver is not installed. Run /postgres:setup, then run this again.")
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True, client_encoding="utf8") as connection:
            yield connection
    except (psycopg.errors.UndefinedTable, psycopg.errors.InvalidSchemaName) as exc:
        raise Unavailable("the registry tables do not exist yet, or are an older version's. Run /postgres:setup, then "
                          "run this again.") from exc
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        first = first.replace(uri, "the connection string")  # libpq quotes a URI it cannot parse
        raise Unavailable("%s." % pgconfig.redact(first, uri).rstrip(".")) from exc


@contextlib.contextmanager
def reading(env: Mapping[str, str] = os.environ) -> Iterator[Any]:
    """A session in one transaction that sees a single moment and in which Postgres refuses every write."""
    with session(env) as connection, connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield connection


def stored(connection: Any) -> Records:
    """{kind: {name: record}}: every record, in the shape its JSON Schema describes."""
    out: Records = {}
    for kind, columns in COLUMNS.items():
        out[kind] = {}
        for row in connection.execute("SELECT %s FROM registry.%s" % (", ".join(columns), kind)).fetchall():
            out[kind][row[0]] = {field: value for field, value in zip(columns, row) if value not in (None, [])}
    for kind in LINKED:
        for field in ("skill", "agent"):
            for owner, name in connection.execute(
                    "SELECT %s, %s FROM registry.%s_%s" % (kind, field, kind, field)).fetchall():
                out[kind][owner].setdefault(field + "s", []).append(name)
        for record in out[kind].values():
            for field in ("skills", "agents"):
                if field in record:
                    record[field].sort()  # here, not in SQL: the server's collation may order differently
    for record in out["crew"].values():
        record["roles"] = []
    for crew, role, member in connection.execute("SELECT crew, role, member FROM registry.crew_member").fetchall():
        out["crew"][crew]["roles"].append({"role": role, "member": member})
    for record in out["crew"].values():
        record["roles"].sort(key=lambda entry: (entry["role"], entry["member"]))
    return out


def _links(kind: str, record: Dict[str, Any]) -> Iterator[Tuple[str, str, List[Tuple[str, ...]]]]:
    """(table, its columns, its rows) for the links a record holds."""
    name = record["name"]
    if kind in LINKED:
        for field in ("skill", "agent"):
            yield "%s_%s" % (kind, field), "%s, %s" % (kind, field), [(name, one) for one in record.get(field + "s", [])]
    elif kind == "crew":
        yield "crew_member", "crew, role, member", [(name, entry["role"], entry["member"]) for entry in record["roles"]]


def write(connection: Any, kind: str, record: Dict[str, Any]) -> None:
    """Insert or replace one record, and its links."""
    columns = COLUMNS[kind]
    values = [record.get(field, [] if field == "tools" else None) for field in columns]
    connection.execute(
        "INSERT INTO registry.%s (%s) VALUES (%s) ON CONFLICT (name) DO UPDATE SET %s, updated_at = now()" % (
            kind, ", ".join(columns), ", ".join(["%s"] * len(columns)),
            ", ".join("%s = EXCLUDED.%s" % (field, field) for field in columns[1:])), values)
    for table, names, rows in _links(kind, record):
        connection.execute("DELETE FROM registry.%s WHERE %s = %%s" % (table, kind), (record["name"],))
        for row in rows:
            connection.execute("INSERT INTO registry.%s (%s) VALUES (%s)" % (
                table, names, ", ".join(["%s"] * len(row))), row)


def lock(connection: Any) -> None:
    """Hold the migrations' own lock until this transaction ends: no two seeds, imports or setups run at once."""
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (pgmigrate._lock(registry.SCHEMA),))


def _kind(kind: Any) -> str:
    if kind is None:
        raise Refused("name the type: one of %s" % ", ".join(registry.KINDS))
    if not isinstance(kind, str) or kind not in registry.KINDS:
        raise Refused("no such type %s: use one of %s" % (json.dumps(kind), ", ".join(registry.KINDS)))
    return kind


def list_records(kind: Any, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """Every record of a kind, by name."""
    kind = _kind(kind)
    with reading(env) as connection:
        records = stored(connection)[kind]
    return {"api_version": API_VERSION, "type": kind, "items": [records[name] for name in sorted(records)]}


def with_links(records: Records, kind: str, name: str) -> Dict[str, List[Dict[str, Any]]]:
    """{kind: its records, by name}: the named record and every record it links to, however far. Refused when
    there is no such record."""
    if name not in records[kind]:
        raise Refused("there is no %s named %s in the registry" % (kind, json.dumps(name)))
    names: Dict[str, Any] = {each: set() for each in registry.KINDS}
    names[kind].add(name)
    for crew in names["crew"]:
        for entry in records["crew"][crew]["roles"]:
            names["role"].add(entry["role"])
            names["member"].add(entry["member"])
    names["role"].update(records["member"][member]["role"] for member in names["member"])
    for each in LINKED:
        for one in names[each]:
            names["skill"].update(records[each][one].get("skills", []))
            names["agent"].update(records[each][one].get("agents", []))
    return {each: [records[each][one] for one in sorted(names[each])] for each in registry.KINDS}


def wanted(kind: Any, name: Any) -> Tuple[str, str]:
    """The kind and name asked for, or Refused: checked before any connection."""
    kind = _kind(kind)
    if not isinstance(name, str) or not name:
        raise Refused("name the %s to get: name must be text" % kind)
    return kind, name


def get_record(kind: Any, name: Any, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """One record; with a crew, the roles and members on it and the skills and agents those use."""
    kind, name = wanted(kind, name)
    with reading(env) as connection:
        found = with_links(stored(connection), kind, name)
    out: Dict[str, Any] = {"api_version": API_VERSION, "type": kind, "item": found[kind][0]}
    if kind == "crew":
        out.update(roles=found["role"], members=found["member"], skills=found["skill"], agents=found["agent"])
    return out
