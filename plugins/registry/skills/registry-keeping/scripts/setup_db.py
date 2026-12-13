#!/usr/bin/env python3
"""Create or bring up to date the registry's tables, in their own `registry` schema of memory's database.

Each numbered file in ../migrations/ is applied once, in order, in a transaction with its row in
registry.schema_migrations, so a migration that fails leaves nothing behind. A file that changed after
it was applied is refused: add a new numbered file instead. Running it again applies nothing.

Exit 0: applied what was missing, or up to date. Exit 1: it could not, and says why. It never asks for
the connection string and never prints it.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import List, Mapping, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import regconfig  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
LOCK = 72_656_769  # pg_advisory_xact_lock key: two setups never migrate at once
NO_CONNECTION = (
    "No database: the registry uses the memory plugin's. Set AI_AGENCY_MEMORY_URI, or run /memory:setup "
    "first, then run this again.")
NO_DRIVER = "The Postgres driver is not installed: run /memory:setup first, then run this again."
BOOKKEEPING = """
    CREATE TABLE IF NOT EXISTS registry.schema_migrations (
        version text PRIMARY KEY,
        name text NOT NULL,
        checksum text NOT NULL,
        applied_at timestamptz NOT NULL DEFAULT now()
    )"""


class Refused(Exception):
    """Setup cannot go on. The message is safe to show."""


def migrations(folder: Path) -> List[Tuple[str, str, str, str]]:
    """(version, file name, checksum, text) for each numbered .sql file, in order."""
    out = []
    for path in sorted(folder.glob("*.sql")):
        raw = path.read_bytes()
        out.append((path.name.split("_", 1)[0], path.name, hashlib.sha256(raw).hexdigest(), raw.decode("utf-8")))
    return out


def apply(connection, folder: Path) -> List[str]:
    """Apply what is missing; the names of the files applied."""
    applied: List[str] = []
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        connection.execute("CREATE SCHEMA IF NOT EXISTS registry")
        connection.execute(BOOKKEEPING)
        done = dict(connection.execute("SELECT version, checksum FROM registry.schema_migrations").fetchall())
        for version, name, checksum, text in migrations(folder):
            if version in done:
                if done[version] != checksum:
                    raise Refused("migration %s changed after it was applied: put the change in a new "
                                  "numbered file instead" % name)
                continue
            connection.execute(text)  # whole: with no parameters psycopg sends it as one simple query
            connection.execute("INSERT INTO registry.schema_migrations (version, name, checksum) "
                               "VALUES (%s, %s, %s)", (version, name, checksum))
            applied.append(name)
    return applied


def main(argv: Optional[List[str]] = None, env: Mapping[str, str] = os.environ) -> int:
    uri = regconfig.uri(env)
    if not uri:
        print(NO_CONNECTION)
        return 1
    try:
        uri = regconfig.connection(uri, env)
    except regconfig.ConfigError as exc:
        print("Not done: %s" % exc)
        return 1
    regconfig.add_driver_path(env)
    try:
        import psycopg
    except ImportError:
        print(NO_DRIVER)
        return 1
    folder = Path(env.get("AI_AGENCY_REGISTRY_MIGRATIONS") or MIGRATIONS)
    try:
        with psycopg.connect(uri, connect_timeout=10, autocommit=True) as connection:
            applied = apply(connection, folder)
    except Refused as exc:
        print("Not done: %s" % exc)
        return 1
    except psycopg.Error as exc:
        first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
        print("Not done: %s" % regconfig.redact(first, uri))
        return 1
    if applied:
        print("Registry: applied %s." % ", ".join(applied))
    else:
        print("Registry: up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
