#!/usr/bin/env python3
"""Apply a plugin's numbered SQL migrations to its own Postgres schema.

    pgmigrate.py --schema NAME --migrations DIR

Any plugin that borrows the postgres-layer skill calls this with its own schema name and folder.
Each NNNN_<what>.sql file is applied once, in order, whole, in one transaction together with its
row in <schema>.schema_migrations, so a file that fails leaves nothing behind. A file edited after
it was applied is refused: put the change in a new numbered file. Running it again applies nothing.

Exit 0: applied, or up to date. Exit 1: it could not, and says why, never with the connection
string or its password.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pgconfig  # noqa: E402

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")  # a schema name used unquoted in SQL: lowercase, no surprises
FILE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
NO_CONNECTION = ("No database: set %s, or run the plugin's setup command first, then run this again."
                 % pgconfig.ENV_URI)
NO_DRIVER = "The Postgres driver is not installed: run the plugin's setup command first, then run this again."


class Refused(Exception):
    """The migrations cannot be applied. The message is safe to show."""


def schema_name(name: str) -> str:
    if not NAME.match(name or "") or name in ("public", "pg_catalog", "information_schema"):
        raise Refused("%r is not a schema name a plugin may own: lowercase letters, digits and _, "
                      "starting with a letter, and not public" % name)
    return name


def migrations(folder: Path) -> List[Tuple[str, str, str, str]]:
    """(version, file name, checksum, text) for each numbered .sql file, in order. Any other .sql name is refused."""
    out = []
    for path in sorted(folder.glob("*.sql")):
        match = FILE.match(path.name)
        if not match:
            raise Refused("%s is not named NNNN_<what>.sql" % path.name)
        raw = path.read_bytes()
        out.append((match.group(1), path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return out


def statements(text: str) -> List[str]:
    """A migration file's statements, for a static check of what a migration touches: each ends with a
    semicolon at the end of a line, and comment lines are dropped. The runner applies each file whole."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("--")]
    out, current = [], []
    for line in lines:
        current.append(line)
        if line.rstrip().endswith(";"):
            statement = "\n".join(current).strip()[:-1].strip()
            if statement:
                out.append(statement)
            current = []
    rest = "\n".join(current).strip()
    if rest:
        out.append(rest)
    return out


_TARGET = re.compile(r"\b(?:SCHEMA(?:\s+IF\s+NOT\s+EXISTS)?|TABLE(?:\s+IF\s+NOT\s+EXISTS)?|REFERENCES|"
                     r"FUNCTION|TRIGGER\s+\w+\s+\w+\s+\w+\s+ON|"
                     r"INDEX(?:\s+IF\s+NOT\s+EXISTS)?\s+\w+\s+ON)\s+([\w.\"]+)", re.IGNORECASE)


def outside(text: str, schema: str) -> List[str]:
    """The statements of a migration that reach outside schema: an unqualified or foreign name, a DROP,
    TRUNCATE, DELETE or a search_path change. A plugin's tests assert this is []."""
    found = []
    for statement in statements(text):
        if re.search(r"(?i)\b(DROP|TRUNCATE|(?<!ON )DELETE|search_path)\b", statement):
            found.append(statement)
            continue
        for target in _TARGET.findall(statement):
            if target != schema and not target.startswith(schema + "."):
                found.append(statement)
                break
    return found


def _lock(schema: str) -> int:
    """A pg_advisory_xact_lock key of the schema's own, so two setups never migrate one schema at once."""
    return int.from_bytes(hashlib.sha256(("pgmigrate:" + schema).encode()).digest()[:8], "big", signed=True)


def apply(connection, schema: str, folder: Path) -> List[str]:
    """Apply what is missing in one transaction per run; the names of the files applied."""
    schema = schema_name(schema)
    files = migrations(folder)
    applied: List[str] = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (_lock(schema),))
        connection.execute("CREATE SCHEMA IF NOT EXISTS %s" % schema)
        connection.execute("CREATE TABLE IF NOT EXISTS %s.schema_migrations (version text PRIMARY KEY, "
                           "name text NOT NULL, checksum text NOT NULL, "
                           "applied_at timestamptz NOT NULL DEFAULT now())" % schema)
        done = dict(connection.execute("SELECT version, checksum FROM %s.schema_migrations" % schema).fetchall())
        for version, name, checksum, text in files:
            if version in done:
                if done[version] != checksum:
                    raise Refused("migration %s changed after it was applied: put the change in a new numbered "
                                  "file instead" % name)
                continue
            connection.execute(text)  # whole: with no parameters psycopg sends it as one simple query
            connection.execute("INSERT INTO %s.schema_migrations (version, name, checksum) VALUES (%%s, %%s, %%s)"
                               % schema, (version, name, checksum))
            applied.append(name)
    return applied


def run(schema: str, folder: Path, env: Mapping[str, str] = os.environ, log=print) -> int:
    """Connect with the layer's string and apply; the exit status."""
    try:
        found = pgconfig.uri(env)
    except pgconfig.ConfigError as exc:
        log("Not done: %s" % exc)
        return 1
    if not found:
        log(NO_CONNECTION)
        return 1
    try:
        uri = pgconfig.connection(found, env)
    except pgconfig.ConfigError as exc:
        log("Not done: %s" % exc)
        return 1
    pgconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        log(NO_DRIVER)
        return 1
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True) as connection:
            done = apply(connection, schema, folder)
    except Refused as exc:
        log("Not done: %s" % exc)
        return 1
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        log("Not done: %s" % pgconfig.redact(first, uri))
        return 1
    log("%s: applied %s." % (schema, ", ".join(done)) if done else "%s: up to date." % schema)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--schema", required=True, help="the plugin's own Postgres schema")
    parser.add_argument("--migrations", required=True, type=Path, help="the folder of NNNN_<what>.sql files")
    args = parser.parse_args(argv)
    return run(args.schema, args.migrations)


if __name__ == "__main__":
    raise SystemExit(main())
