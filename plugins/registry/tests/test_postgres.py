#!/usr/bin/env python3
"""Setup against a real, throwaway Postgres (#245, AC2, AC3, AC6).

Runs when AI_AGENCY_REGISTRY_TEST_URI names a Postgres server and a login that may create
databases, and psycopg is importable; otherwise every test is skipped. Each test gets a database
of its own, dropped afterwards. With AI_AGENCY_REGISTRY_TEST_REQUIRED set, as in CI's database
job, a skip is a failure.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from helpers import MIGRATIONS, SCRIPTS, isolated_env

SERVER_URI = os.environ.get("AI_AGENCY_REGISTRY_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_REGISTRY_TEST_REQUIRED"))
SECRET = "s3cr3t-pa55"
TABLES = ["agent", "crew", "crew_role", "role", "role_agent", "role_skill", "schema_migrations", "skill"]


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_REGISTRY_TEST_URI is not set"
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return "psycopg is not installed"
    return None


REASON = why_not()


class PreconditionTests(unittest.TestCase):
    def test_the_database_tests_are_not_silently_skipped_where_required(self):
        if REQUIRED:
            self.assertIsNone(REASON)


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class SetupTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "registry_test_" + secrets.token_hex(4)
        self.admin = psycopg.connect(SERVER_URI, autocommit=True)
        self.addCleanup(self.admin.close)
        self.admin.execute("CREATE DATABASE %s" % self.name)
        self.addCleanup(lambda: self.admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.name))
        parts = urlsplit(SERVER_URI)
        self.uri = urlunsplit((parts.scheme, parts.netloc, "/" + self.name, parts.query, ""))
        self.db = psycopg.connect(self.uri, autocommit=True)
        self.addCleanup(self.db.close)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        self.env = isolated_env(root, AI_AGENCY_MEMORY_URI=self.uri, PYTHONPATH=os.environ.get("PYTHONPATH", ""))

    def setup(self, *args, migrations=None):
        env = dict(self.env)
        if migrations:
            env["AI_AGENCY_REGISTRY_MIGRATIONS"] = str(migrations)
        return subprocess.run([sys.executable, str(SCRIPTS / "setup_db.py"), *args], capture_output=True,
                              text=True, env=env, stdin=subprocess.DEVNULL, timeout=120)

    def run_with(self, env):
        return subprocess.run([sys.executable, str(SCRIPTS / "setup_db.py")], capture_output=True, text=True,
                              env=env, stdin=subprocess.DEVNULL, timeout=120)

    def query(self, sql, *params):
        return self.db.execute(sql, params).fetchall()

    def tables(self, schema):
        return [r[0] for r in self.query("SELECT table_name FROM information_schema.tables "
                                         "WHERE table_schema = %s ORDER BY table_name", schema)]

    def test_setup_creates_the_registry_schema_and_records_each_migration(self):
        result = self.setup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.tables("registry"), TABLES)
        applied = [r[0] for r in self.query("SELECT version FROM registry.schema_migrations ORDER BY version")]
        self.assertEqual(applied, [p.name.split("_", 1)[0] for p in sorted(MIGRATIONS.glob("*.sql"))])
        self.assertIn("applied 0001", result.stdout)

    def test_a_second_run_applies_nothing(self):
        self.assertEqual(self.setup().returncode, 0)
        before = self.query("SELECT version, applied_at FROM registry.schema_migrations ORDER BY version")
        result = self.setup()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("up to date", result.stdout)
        self.assertEqual(self.query("SELECT version, applied_at FROM registry.schema_migrations "
                                    "ORDER BY version"), before)

    def test_a_new_migration_alone_is_applied(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        for path in MIGRATIONS.glob("*.sql"):
            shutil.copy(path, folder)
        self.assertEqual(self.setup(migrations=folder).returncode, 0)
        number = len(list(folder.glob("*.sql"))) + 1
        (folder / ("%04d_extra.sql" % number)).write_text(
            "CREATE TABLE registry.extra (id integer PRIMARY KEY);\n", encoding="utf-8")
        result = self.setup(migrations=folder)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("applied %04d" % number, result.stdout)
        self.assertIn("extra", self.tables("registry"))

    def test_a_changed_applied_migration_is_refused(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        for path in MIGRATIONS.glob("*.sql"):
            shutil.copy(path, folder)
        self.assertEqual(self.setup(migrations=folder).returncode, 0)
        first = sorted(folder.glob("*.sql"))[0]
        first.write_text(first.read_text(encoding="utf-8") + "\n-- edited\n", encoding="utf-8")
        result = self.setup(migrations=folder)
        self.assertEqual(result.returncode, 1)
        self.assertIn("changed after it was applied", result.stdout)

    def test_a_failing_migration_leaves_nothing_behind(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "0001_broken.sql").write_text(
            "CREATE TABLE registry.half (id integer);\nCREATE TABLE registry.half (id integer);\n",
            encoding="utf-8")
        result = self.setup(migrations=folder)
        self.assertEqual(result.returncode, 1)
        self.assertIn("already exists", result.stdout)
        self.assertEqual(self.tables("registry"), [])  # rolled back whole, its bookkeeping included

    def test_a_migration_with_a_dollar_quoted_body_is_applied_whole(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        for path in MIGRATIONS.glob("*.sql"):
            shutil.copy(path, folder)
        number = len(list(folder.glob("*.sql"))) + 1
        (folder / ("%04d_touch.sql" % number)).write_text(
            "CREATE FUNCTION registry.touch() RETURNS trigger LANGUAGE plpgsql AS $$\n"
            "BEGIN\n    NEW.updated_at = now();\n    RETURN NEW;\nEND\n$$;\n"
            "CREATE TABLE registry.after_touch (id integer); -- a trailing note\n", encoding="utf-8")
        result = self.setup(migrations=folder)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("after_touch", self.tables("registry"))

    def test_an_unreachable_database_is_reported_as_such(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://me:%s@127.0.0.1:1/db" % SECRET)
        result = self.run_with(env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertNotIn("driver is not installed", result.stdout)
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_a_password_the_driver_quotes_in_its_error_is_not_printed(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://me:ab%%zz%s@127.0.0.1:1/db" % SECRET)
        result = self.run_with(env)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_memorys_tables_are_untouched(self):
        self.db.execute("CREATE TABLE public.memories (id text PRIMARY KEY, title text)")
        self.db.execute("INSERT INTO public.memories VALUES ('m1', 'kept')")
        columns = "SELECT column_name FROM information_schema.columns WHERE table_name = 'memories' ORDER BY 1"
        before = (self.tables("public"), self.query(columns))
        self.assertEqual(self.setup().returncode, 0)
        self.assertEqual((self.tables("public"), self.query(columns)), before)
        self.assertEqual(self.query("SELECT id, title FROM public.memories"), [("m1", "kept")])

    def test_the_links_hold_their_rows_to_real_resources(self):
        import psycopg
        self.assertEqual(self.setup().returncode, 0)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.db.execute("INSERT INTO registry.crew_role (crew, role, member) VALUES ('x', 'y', 'z')")


if __name__ == "__main__":
    unittest.main(verbosity=2)
