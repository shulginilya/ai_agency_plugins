"""The registry's connection, and the read API over it: what registry.py list/get and the MCP server both give.

Every response is {"api_version": 1, "type": <kind>, ...}: list_records adds "items", get_record adds "item",
and for a crew also the full "roles" on it and their "skills" and "agents". Each record is valid against its
kind's JSON Schema. Reads run in one read-only transaction, so the database itself refuses a write and every
part of a response is from the same moment. A failure is a Refused or an Unavailable, whose message is safe
to show: never the connection string.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import registry  # noqa: E402  (puts the postgres-layer skill's scripts on the path)
import pgconfig  # noqa: E402

API_VERSION = 1  # raised only when a field is removed or changes its meaning, never when one is added
# the columns of each kind's own table; the links are read and written beside them
COLUMNS = {"skill": ("name", "description", "license", "version"), "agent": ("name", "description", "model", "tools"),
           "role": ("name", "title", "description"), "crew": ("name", "description")}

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
        raise Unavailable("the registry tables do not exist yet. Run /postgres:setup, then run this again.") from exc
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        # libpq quotes a string it cannot parse, from its first word on
        first = first.replace(uri.strip(), "the connection string")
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
    for table, field in (("role_skill", "skill"), ("role_agent", "agent")):
        for role, name in connection.execute("SELECT role, %s FROM registry.%s" % (field, table)).fetchall():
            out["role"][role].setdefault(field + "s", []).append(name)
    for record in out["role"].values():
        for field in ("skills", "agents"):
            if field in record:
                record[field].sort()  # here, not in SQL: the server's collation may order differently
    for record in out["crew"].values():
        record["roles"] = []
    for crew, role, member in connection.execute("SELECT crew, role, member FROM registry.crew_role").fetchall():
        out["crew"][crew]["roles"].append({"role": role, "member": member})
    for record in out["crew"].values():
        record["roles"].sort(key=lambda entry: entry["role"])
    return out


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


def get_record(kind: Any, name: Any, env: Mapping[str, str] = os.environ) -> Dict[str, Any]:
    """One record; with a crew, the roles on it and the skills and agents those roles use."""
    kind = _kind(kind)
    if not isinstance(name, str) or not name:
        raise Refused("name the %s to get: name must be text" % kind)
    with reading(env) as connection:
        records = stored(connection)
    if name not in records[kind]:
        raise Refused("there is no %s named %s in the registry" % (kind, json.dumps(name)))
    item = records[kind][name]
    out: Dict[str, Any] = {"api_version": API_VERSION, "type": kind, "item": item}
    if kind == "crew":
        out["roles"] = [records["role"][entry["role"]] for entry in item["roles"]]
        for field, linked in (("skills", "skill"), ("agents", "agent")):
            names: List[str] = sorted({one for role in out["roles"] for one in role.get(field, [])})
            out[field] = [records[linked][one] for one in names]
    return out
