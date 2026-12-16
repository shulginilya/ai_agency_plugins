#!/usr/bin/env python3
"""The layer against a real, throwaway Postgres (#253): login check, migrations runner, errors without passwords.

Runs when AI_AGENCY_PG_TEST_URI names a Postgres server and a login that may create databases, and psycopg is
importable; otherwise every test is skipped. With AI_AGENCY_PG_TEST_REQUIRED set, as in CI's database job, a
skip is a failure. Each test gets a database of its own, dropped afterwards.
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

ROOT = Path(__file__).resolve().parent.parent.parent.parent
SCRIPTS = ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pg_setup  # noqa: E402

SERVER_URI = os.environ.get("AI_AGENCY_PG_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_PG_TEST_REQUIRED"))
SECRET = "s3cr3t-pa55"


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_PG_TEST_URI is not set"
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
class LayerTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "pglayer_test_" + secrets.token_hex(4)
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
        self.folder = root / "migrations"
        self.folder.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AI_AGENCY_")}
        self.env.update(XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(root / "data"),
                        AI_AGENCY_PG_URI=self.uri, PYTHONPATH=os.environ.get("PYTHONPATH", ""))

    def migration(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def migrate(self, schema="registry", uri=None):
        env = dict(self.env, AI_AGENCY_PG_URI=uri or self.uri)
        return subprocess.run([sys.executable, str(SCRIPTS / "pgmigrate.py"), "--schema", schema,
                               "--migrations", str(self.folder)], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=120)

    def tables(self, schema):
        return [r[0] for r in self.db.execute("SELECT table_name FROM information_schema.tables WHERE "
                                              "table_schema = %s ORDER BY 1", (schema,)).fetchall()]

    def test_each_migration_is_applied_once(self):
        self.migration("0001_a.sql", "CREATE TABLE IF NOT EXISTS registry.a (id text PRIMARY KEY);\n")
        self.migration("0002_b.sql", "CREATE TABLE IF NOT EXISTS registry.b (id text PRIMARY KEY);\n")
        first = self.migrate()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertIn("applied 0001_a.sql, 0002_b.sql", first.stdout)
        self.assertEqual(self.tables("registry"), ["a", "b", "schema_migrations"])
        again = self.migrate()
        self.assertEqual(again.returncode, 0)
        self.assertIn("registry: up to date", again.stdout)

    def test_a_dollar_quoted_body_and_a_trailing_comment_apply_whole(self):
        self.migration("0001_touch.sql",
                       "CREATE TABLE registry.t (id integer, updated_at timestamptz);\n"
                       "CREATE FUNCTION registry.touch() RETURNS trigger LANGUAGE plpgsql AS $$\n"
                       "BEGIN\n    NEW.updated_at = now();\n    RETURN NEW;\nEND\n$$;\n"
                       "CREATE TABLE registry.after (id integer); -- a note\n")
        result = self.migrate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("after", self.tables("registry"))

    def test_a_failing_file_leaves_nothing_behind(self):
        self.migration("0001_x.sql", "CREATE TABLE registry.x (id integer);\nCREATE TABLE registry.x (id integer);\n")
        result = self.migrate()
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertEqual(self.tables("registry"), [])

    def test_a_file_edited_after_it_was_applied_is_refused(self):
        self.migration("0001_a.sql", "CREATE TABLE registry.a (id text);\n")
        self.assertEqual(self.migrate().returncode, 0)
        self.migration("0001_a.sql", "CREATE TABLE registry.a (id text);\n-- edited\n")
        result = self.migrate()
        self.assertEqual(result.returncode, 1)
        self.assertIn("0001_a.sql changed after it was applied", result.stdout)

    def test_each_plugin_schema_keeps_its_own_bookkeeping(self):
        self.migration("0001_a.sql", "CREATE TABLE IF NOT EXISTS one.a (id text);\n")
        self.assertEqual(self.migrate("one").returncode, 0)
        shutil.rmtree(self.folder)
        self.folder.mkdir()
        self.migration("0001_a.sql", "CREATE TABLE IF NOT EXISTS two.a (id text);\n")
        self.assertEqual(self.migrate("two").returncode, 0)
        self.assertEqual(self.tables("one"), ["a", "schema_migrations"])
        self.assertEqual(self.tables("two"), ["a", "schema_migrations"])
        self.assertEqual(self.tables("public"), [])

    def test_an_unreachable_database_is_reported_as_a_failed_connection(self):
        result = self.migrate(uri="postgresql://me:%s@127.0.0.1:1/db" % SECRET)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertIn("connect", result.stdout.lower())
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_a_password_the_driver_quotes_in_its_error_is_not_printed(self):
        result = self.migrate(uri="postgresql://me:ab%%zz%s@127.0.0.1:1/db" % SECRET)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertNotIn(SECRET, result.stdout + result.stderr)

    def test_the_login_check_never_returns_a_password_the_driver_quotes(self):
        state = pg_setup.check_login("postgresql://me:ab%%zz%s@127.0.0.1:1/db" % SECRET)
        self.assertNotEqual(state, "ok")
        self.assertNotIn(SECRET, state)

    def test_a_reserved_word_is_a_schema_name_a_plugin_may_use(self):
        self.migration("0001_a.sql", 'CREATE TABLE IF NOT EXISTS "user".a (id text);\n')
        result = self.migrate("user")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.tables("user"), ["a", "schema_migrations"])

    def test_the_login_check_tells_a_refused_login_from_a_working_one(self):
        self.assertEqual(pg_setup.check_login(self.uri), "ok")
        parts = urlsplit(self.uri)
        wrong = urlunsplit((parts.scheme, "%s:%s@%s:%s" % (parts.username, "wrong" + SECRET, parts.hostname,
                                                             parts.port), parts.path, parts.query, ""))
        state = pg_setup.check_login(wrong)
        self.assertEqual(state, "auth")


if __name__ == "__main__":
    unittest.main(verbosity=2)
