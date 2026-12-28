#!/usr/bin/env python3
"""The layer against a real, throwaway Postgres (#253): login check, migrations runner, errors without passwords.

Runs when AI_AGENCY_PG_TEST_URI names a Postgres server and a login that may create databases, and psycopg is
importable; otherwise every test is skipped. With AI_AGENCY_PG_TEST_REQUIRED set, as in CI's database job, a
skip is a failure. Each test gets a database of its own, dropped afterwards.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent.parent.parent
SCRIPTS = ROOT / "plugins" / "_shared" / "skills" / "postgres-layer" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import pg_setup  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixture_repo as fixture  # noqa: E402
sys.path.insert(0, str(ROOT / "plugins" / "_shared" / "skills" / "registry" / "scripts"))
import registry  # noqa: E402
import releases  # noqa: E402
import seed  # noqa: E402
import store  # noqa: E402
import transfer  # noqa: E402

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


REGISTRY = ROOT / "plugins" / "_shared" / "skills" / "registry" / "migrations"
REGISTRY_TABLES = ["agent", "crew", "crew_member", "crew_role", "member", "member_agent", "member_skill", "release",
                   "release_file", "role", "role_agent", "role_skill", "schema_migrations", "skill",
                   "skill_file"]


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class RegistryTests(unittest.TestCase):
    """The registry tables (#254), applied the way /postgres:setup applies them."""

    def migrate(self, folder=REGISTRY):
        env = dict(self.env, AI_AGENCY_PG_URI=self.uri)
        return subprocess.run([sys.executable, str(SCRIPTS / "pgmigrate.py"), "--schema", "registry",
                               "--migrations", str(folder)], capture_output=True, text=True, env=env,
                              stdin=subprocess.DEVNULL, timeout=120)

    tables = LayerTests.tables

    def setUp(self):
        LayerTests.setUp(self)  # its database and environment, not its tests
        result = self.migrate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_setup_creates_every_table_and_a_second_run_applies_nothing(self):
        self.assertEqual(self.tables("registry"), REGISTRY_TABLES)
        again = self.migrate()
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("registry: up to date", again.stdout)
        self.assertEqual(self.tables("public"), [])

    def test_each_link_is_a_foreign_key(self):
        links = self.db.execute(
            "SELECT tc.table_name, ccu.table_name FROM information_schema.table_constraints tc "
            "JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name "
            "AND ccu.constraint_schema = tc.constraint_schema WHERE tc.constraint_type = 'FOREIGN KEY' "
            "AND tc.table_schema = 'registry' ORDER BY 1, 2").fetchall()
        self.assertEqual(links, [("crew_member", "crew"), ("crew_member", "member"), ("crew_member", "role"),
                                 ("crew_role", "crew"), ("crew_role", "role"), ("member", "role"),
                                 ("member_agent", "agent"), ("member_agent", "member"),
                                 ("member_skill", "member"), ("member_skill", "skill"), ("release_file", "release"),
                                 ("role_agent", "agent"),
                                 ("role_agent", "role"), ("role_skill", "role"), ("role_skill", "skill")])

    def test_a_link_to_a_missing_record_is_refused_and_one_to_existing_records_is_kept(self):
        import psycopg
        db = self.db
        db.execute("INSERT INTO registry.skill (name, description) VALUES ('pdf-tools', 'PDFs')")
        db.execute("INSERT INTO registry.role (name, title) VALUES ('developer', 'Developer')")
        db.execute("INSERT INTO registry.role_skill (role, skill) VALUES ('developer', 'pdf-tools')")
        db.execute("INSERT INTO registry.crew (name) VALUES ('default')")
        for member in ("ada", "bob"):  # several members on one role of one crew
            db.execute("INSERT INTO registry.member (name, role) VALUES (%s, 'developer')", (member,))
            db.execute("INSERT INTO registry.crew_member VALUES ('default', 'developer', %s)", (member,))
        db.execute("DELETE FROM registry.member WHERE name = 'bob'")
        self.assertEqual(db.execute("SELECT member FROM registry.crew_member").fetchall(), [("ada",)])
        for statement in ("INSERT INTO registry.role_skill (role, skill) VALUES ('developer', 'gone')",
                          "INSERT INTO registry.role_agent (role, agent) VALUES ('nobody', 'gone')",
                          "INSERT INTO registry.member (name, role) VALUES ('cy', 'nobody')",
                          "INSERT INTO registry.member_skill VALUES ('nobody', 'pdf-tools')",
                          "INSERT INTO registry.crew_member (crew, role, member) VALUES ('none', 'developer', 'ada')",
                          "INSERT INTO registry.crew_member (crew, role, member) VALUES ('default', 'developer', 'x')"):
            with self.subTest(statement=statement):
                with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                    db.execute(statement)

    def test_removing_a_record_removes_its_links(self):
        db = self.db
        links = {"role_skill": ("developer", "pdf-tools"), "role_agent": ("developer", "reviewer"),
                 "member_skill": ("ada", "pdf-tools"), "member_agent": ("ada", "reviewer"),
                 "crew_member": ("default", "developer", "ada")}
        for gone, emptied in (("crew", ["crew_member"]), ("member", ["crew_member", "member_agent", "member_skill"]),
                              ("skill", ["member_skill", "role_skill"]), ("agent", ["member_agent", "role_agent"]),
                              ("role", sorted(links))):
            with self.subTest(gone=gone):
                db.execute("TRUNCATE registry.skill, registry.agent, registry.role, registry.crew CASCADE")
                db.execute("INSERT INTO registry.skill (name, description) VALUES ('pdf-tools', 'PDFs')")
                db.execute("INSERT INTO registry.agent (name, description) VALUES ('reviewer', 'Reviews')")
                db.execute("INSERT INTO registry.role (name, title) VALUES ('developer', 'Developer')")
                db.execute("INSERT INTO registry.crew (name) VALUES ('default')")
                db.execute("INSERT INTO registry.member (name, role) VALUES ('ada', 'developer')")
                for table, row in links.items():
                    db.execute("INSERT INTO registry.%s VALUES (%s)" % (table, ", ".join(["%s"] * len(row))), row)
                db.execute("DELETE FROM registry.%s" % gone)
                self.assertEqual([table for table in sorted(links) if not db.execute(
                    "SELECT count(*) FROM registry.%s" % table).fetchone()[0]], emptied)

    def test_the_members_migration_keeps_what_the_registry_holds(self):
        db = self.db
        db.execute("DROP SCHEMA registry CASCADE")
        first = self.folder / "first"
        first.mkdir()
        shutil.copy(str(REGISTRY / "0001_registry.sql"), str(first))
        self.assertEqual(self.migrate(first).returncode, 0)
        for statement in (
                "INSERT INTO registry.skill (name, description) VALUES ('building', 'B'), ('testing', 'T'), ('alone', 'A')",
                "INSERT INTO registry.agent (name, description) VALUES ('implementer', 'I')",
                "INSERT INTO registry.role (name, title, description) VALUES ('developer', 'Developer', 'Builds.'), "
                "('qa', 'QA', NULL), ('devops', 'DevOps', 'Off everywhere.'), ('design', 'D', NULL)",
                "INSERT INTO registry.crew (name) VALUES ('default'), ('other'), ('third')",
                "INSERT INTO registry.role_skill VALUES ('developer', 'building'), ('qa', 'testing'), ('devops', 'alone')",
                "INSERT INTO registry.role_agent VALUES ('developer', 'implementer')",
                "INSERT INTO registry.crew_role VALUES ('default', 'developer', 'ada'), ('default', 'qa', 'qa'), "
                "('other', 'developer', 'qa'), ('other', 'design', 'both'), ('default', 'design', 'ada'), "
                "('other', 'qa', 'both'), ('third', 'developer', 'developer')"):
            db.execute(statement)
        kept = ["skill", "agent", "role", "crew", "role_skill", "role_agent", "crew_role"]
        before = {table: db.execute("SELECT * FROM registry.%s ORDER BY 1, 2" % table).fetchall() for table in kept}
        result = self.migrate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({table: db.execute("SELECT * FROM registry.%s ORDER BY 1, 2" % table).fetchall()
                          for table in kept}, before)
        self.assertEqual(sorted(db.execute("SELECT * FROM registry.crew_member").fetchall()), sorted(before["crew_role"]))
        # the role named like the member first, else the first by name
        self.assertEqual(db.execute("SELECT name, role, specialty, description FROM registry.member ORDER BY 1").fetchall(),
                         [("ada", "design", "general", None), ("both", "design", "general", None),
                          ("developer", "developer", "general", "Builds."), ("qa", "qa", "general", None)])
        self.assertEqual(sorted(db.execute("SELECT * FROM registry.member_skill").fetchall()),
                         [("developer", "building"), ("qa", "testing")])
        self.assertEqual(db.execute("SELECT * FROM registry.member_agent").fetchall(), [("developer", "implementer")])
        for kind, records in store.stored(db).items():
            for record in records.values():
                registry.validate(kind, record)

    def test_a_name_the_schemas_refuse_is_refused_by_the_table_too(self):
        import psycopg
        inserts = {"skill": "INSERT INTO registry.skill (name, description) VALUES (%s, 'x')",
                   "agent": "INSERT INTO registry.agent (name, description) VALUES (%s, 'x')",
                   "role": "INSERT INTO registry.role (name, title) VALUES (%s, 'x')",
                   "member": "INSERT INTO registry.member (name, role) VALUES (%s, 'developer')",
                   "crew": "INSERT INTO registry.crew (name) VALUES (%s)"}
        self.db.execute("INSERT INTO registry.role (name, title) VALUES ('developer', 'Developer')")
        for table, statement in inserts.items():
            for name in ("Pdf", "a--b", "-a", "pdf\n", "x" * 65, ""):
                with self.subTest(table=table, name=name):
                    with self.assertRaises(psycopg.errors.CheckViolation):
                        self.db.execute(statement, (name,))
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.db.execute("INSERT INTO registry.member (name, role, specialty) VALUES ('ada', 'developer', 'Type Script')")


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class SeedTests(unittest.TestCase):
    """/postgres:seed against a real registry (#255)."""

    migrate = RegistryTests.migrate

    def setUp(self):
        LayerTests.setUp(self)
        self.repo = fixture.make(self.folder.parent / "repo")

    def seed(self, repo=None):
        return subprocess.run([sys.executable, str(REGISTRY.parent / "scripts" / "seed.py")], capture_output=True,
                              text=True, env=self.env, cwd=str(repo or self.repo), stdin=subprocess.DEVNULL,
                              timeout=120)

    def seeded(self, repo=None):
        result = self.seed(repo)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def rows(self, sql):
        return self.db.execute(sql).fetchall()

    def stamps(self):
        return {(kind, name): at for kind in registry.KINDS
                for name, at in self.rows("SELECT name, updated_at FROM registry.%s" % kind)}

    def changed(self, before):
        after = self.stamps()
        return sorted(key for key in after if after[key] != before.get(key))

    def ready(self):
        self.assertEqual(self.migrate().returncode, 0)
        self.seeded()

    def test_every_record_and_link_is_loaded(self):
        self.assertEqual(self.migrate().returncode, 0)
        out = self.seeded()
        self.assertIn("Registry: 13 inserted, 0 updated, 0 unchanged", out)
        self.assertEqual(self.rows("SELECT name, description, license, version FROM registry.skill "
                                   "WHERE name = 'building'"), [("building", "Does a thing.", "MIT", "0.1.0")])
        self.assertEqual(self.rows("SELECT name, model, tools FROM registry.agent ORDER BY 1"),
                         [("checker", "sonnet", ["Read", "Grep"]), ("implementer", "sonnet", ["Read", "Grep"])])
        self.assertEqual(self.rows("SELECT crew, role, member FROM registry.crew_member ORDER BY 2"),
                         [("default", "developer", "developer"), ("default", "qa", "qa")])
        self.assertEqual(self.rows("SELECT role, skill FROM registry.role_skill ORDER BY 1, 2"),
                         [("developer", "building"), ("developer", "tickets"), ("qa", "testing"), ("qa", "tickets")])
        self.assertEqual(self.rows("SELECT role, agent FROM registry.role_agent"), [("developer", "implementer")])
        self.assertEqual(self.rows("SELECT name, role, specialty FROM registry.member ORDER BY 1"),
                         [("developer", "developer", "general"), ("other-qa", "qa", "general"), ("qa", "qa", "general")])
        self.assertEqual(self.rows("SELECT member, skill FROM registry.member_skill ORDER BY 1, 2"),
                         [("developer", "building"), ("developer", "tickets"), ("other-qa", "other-testing"),
                          ("qa", "testing"), ("qa", "tickets")])
        self.assertEqual(self.rows("SELECT member, agent FROM registry.member_agent ORDER BY 1"),
                         [("developer", "implementer"), ("other-qa", "checker")])

    def test_a_seed_after_the_migration_gives_each_member_its_own_skills(self):
        first = self.folder / "first"
        first.mkdir()
        shutil.copy(str(REGISTRY / "0001_registry.sql"), str(first))
        self.assertEqual(self.migrate(first).returncode, 0)
        before = self.seed()  # this version needs the new tables, and says how to get them
        self.assertEqual(before.returncode, 1)
        self.assertIn("an older version's. Run /postgres:setup", before.stdout)
        self.db.execute("INSERT INTO registry.role (name, title) VALUES ('developer', 'Developer')")
        self.db.execute("INSERT INTO registry.skill (name, description) VALUES ('mixed', 'Both.')")
        self.db.execute("INSERT INTO registry.role_skill VALUES ('developer', 'mixed')")
        self.db.execute("INSERT INTO registry.crew (name) VALUES ('default')")
        self.db.execute("INSERT INTO registry.crew_role VALUES ('default', 'developer', 'developer')")
        self.assertEqual(self.migrate().returncode, 0)
        fixture.specialist(self.repo)
        self.seeded()
        self.assertEqual(self.rows("SELECT member, skill FROM registry.member_skill WHERE member LIKE '%developer' "
                                   "ORDER BY 1, 2"),
                         [("developer", "building"), ("developer", "tickets"), ("ts-developer", "typing")])
        self.assertEqual(self.rows("SELECT crew, member FROM registry.crew_member WHERE role = 'developer' ORDER BY 1, 2"),
                         [("default", "developer"), ("typescript", "ts-developer")])
        self.assertIn("Registry: 0 inserted, 0 updated", self.seeded())

    def test_this_repo_loads_and_a_second_run_changes_nothing(self):
        self.assertEqual(self.migrate().returncode, 0)
        self.assertRegex(self.seeded(ROOT), r"Registry: [1-9]\d* inserted, 0 updated, 0 unchanged")
        before = self.stamps()
        self.assertIn("Registry: 0 inserted, 0 updated", self.seeded(ROOT))
        self.assertEqual(self.changed(before), [])

    def test_the_consoles_client_encoding_does_not_change_what_is_read(self):
        self.ready()
        self.env["PGCLIENTENCODING"] = "SQL_ASCII"
        self.assertIn("Registry: 0 inserted, 0 updated, 13 unchanged", self.seeded())

    def test_one_changed_version_updates_only_that_row(self):
        self.ready()
        before = self.stamps()
        fixture.skill(self.repo, "developer", "building", version="0.2.0")
        self.assertIn("Registry: 0 inserted, 1 updated", self.seeded())
        self.assertEqual(self.changed(before), [("skill", "building")])
        self.assertEqual(self.rows("SELECT version FROM registry.skill WHERE name = 'building'"), [("0.2.0",)])

    def test_a_field_that_was_removed_is_cleared(self):
        self.ready()
        fixture.write(self.repo / "plugins/qa/skills/testing/SKILL.md", "---\nname: testing\ndescription: Tests.\n---\n")
        self.assertIn("Registry: 0 inserted, 1 updated", self.seeded())
        self.assertEqual(self.rows("SELECT license, version FROM registry.skill WHERE name = 'testing'"), [(None, None)])

    def test_a_changed_member_updates_the_role_and_the_crew_with_their_links(self):
        self.ready()
        before = self.stamps()
        fixture.roster(self.repo, {"qa": "other-qa", "developer": "off"})
        self.assertIn("Registry: 0 inserted, 2 updated", self.seeded())
        self.assertEqual(self.changed(before), [("crew", "default"), ("role", "qa")])
        self.assertEqual(self.rows("SELECT role, member FROM registry.crew_member"), [("qa", "other-qa")])
        self.assertEqual(self.rows("SELECT skill FROM registry.role_skill WHERE role = 'qa'"), [("other-testing",)])
        self.assertEqual(self.rows("SELECT agent FROM registry.role_agent WHERE role = 'qa'"), [("checker",)])

    def test_a_removed_resource_is_kept_and_reported(self):
        self.ready()
        shutil.rmtree(str(self.repo / "plugins" / "other-qa" / "skills"))
        out = self.seeded()
        self.assertIn("Registry: 0 inserted, 1 updated", out)  # the member that used it
        self.assertIn("skill other-testing", out)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.skill WHERE name = 'other-testing'"), [(1,)])

    def test_an_invalid_source_writes_nothing_at_all(self):
        self.ready()
        before = self.stamps()
        fixture.skill(self.repo, "developer", "building", version="9.9.9")
        fixture.write(self.repo / "plugins/qa/skills/testing/SKILL.md", "---\nname: testing\n---\n")
        result = self.seed()
        self.assertEqual(result.returncode, 1)
        self.assertIn("plugins/qa/skills/testing/SKILL.md: /description", result.stdout)
        self.assertEqual(self.changed(before), [])

    def test_a_write_that_fails_part_way_leaves_nothing_behind(self):
        self.assertEqual(self.migrate().returncode, 0)
        self.db.execute("ALTER TABLE registry.crew ADD CONSTRAINT no_crew CHECK (name <> 'default')")
        result = self.seed()
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.stdout.startswith("Not done:"), result.stdout)
        self.assertEqual(self.stamps(), {})

    def test_without_the_tables_it_says_to_run_setup(self):
        result = self.seed()
        self.assertEqual(result.returncode, 1)
        self.assertIn("/postgres:setup", result.stdout)
        self.assertNotIn("Traceback", result.stderr)


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class ReadTests(unittest.TestCase):
    """Reading the registry through the script and the MCP server (#256)."""

    migrate = RegistryTests.migrate
    seed = SeedTests.seed
    seeded = SeedTests.seeded

    def setUp(self):
        SeedTests.setUp(self)
        self.assertEqual(self.migrate().returncode, 0)

    def script(self, *args):
        return subprocess.run([sys.executable, str(REGISTRY.parent / "scripts" / "registry.py"), *args],
                              capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL, timeout=60)

    def tool(self, command, **arguments):
        message = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": command, "arguments": arguments}})
        done = subprocess.run([sys.executable, str(ROOT / "plugins" / "postgres" / "mcp" / "server.py")],
                              input=message + "\n", capture_output=True, text=True, env=self.env, timeout=60)
        result = json.loads(done.stdout)["result"]
        return result["isError"], result["content"][0]["text"]

    def read(self, command, kind, *name):
        """What the script prints, which the MCP tool must give too."""
        done = self.script(command, kind, *name)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        data = json.loads(done.stdout)
        is_error, text = self.tool(command, type=kind, **({"name": name[0]} if name else {}))
        self.assertFalse(is_error, text)
        self.assertEqual(json.loads(text), data)
        self.assertEqual((data["api_version"], data["type"]), (1, kind))
        return data

    def test_list_gives_every_record_as_it_was_seeded_and_each_is_valid(self):
        for repo in (self.repo, ROOT):
            self.seeded(repo)
        source = dict(seed.collect(self.repo))
        for kind, records in seed.collect(ROOT).items():
            source[kind] = dict(source[kind], **records)
        for kind in registry.KINDS:
            with self.subTest(kind=kind):
                data = self.read("list", kind)
                self.assertEqual(sorted(data), ["api_version", "items", "type"])
                self.assertEqual(data["items"], [source[kind][name] for name in sorted(source[kind])])
                for record in data["items"]:
                    registry.validate(kind, record)

    def test_get_gives_one_record(self):
        self.seeded()
        source = seed.collect(self.repo)
        for kind, name in (("skill", "building"), ("agent", "implementer"), ("role", "developer"),
                           ("member", "other-qa")):
            with self.subTest(kind=kind):
                self.assertEqual(self.read("get", kind, name),
                                 {"api_version": 1, "type": kind, "item": source[kind][name]})

    def test_get_crew_carries_its_roles_skills_and_agents_and_no_others(self):
        fixture.roster(self.repo, {"qa": "off"})
        self.seeded()
        source = seed.collect(self.repo)
        data = self.read("get", "crew", "default")
        self.assertEqual(data["item"], source["crew"]["default"])
        self.assertEqual(data["item"]["roles"], [{"role": "developer", "member": "developer"}])
        self.assertEqual(data["roles"], [source["role"]["developer"]])
        self.assertEqual(data["members"], [source["member"]["developer"]])
        self.assertEqual(data["skills"], [source["skill"][name] for name in ("building", "tickets")])
        self.assertEqual(data["agents"], [source["agent"]["implementer"]])
        for field, kind in (("roles", "role"), ("members", "member"), ("skills", "skill"), ("agents", "agent")):
            for record in data[field]:
                registry.validate(kind, record)

    def test_a_skill_two_roles_share_is_listed_once(self):
        self.seeded()
        names = [record["name"] for record in self.read("get", "crew", "default")["skills"]]
        self.assertEqual(names, ["building", "testing", "tickets"])

    def test_an_unknown_name_is_an_error_and_an_empty_registry_is_not(self):
        self.assertEqual(self.read("list", "skill")["items"], [])
        self.seeded()
        for kind in registry.KINDS:
            for name in ("nobody", "x' OR 'a'='a", "a\ud800"):
                with self.subTest(kind=kind, name=name):
                    is_error, text = self.tool("get", type=kind, name=name)
                    self.assertTrue(is_error)
                    self.assertIn("no %s named" % kind, text)
        done = self.script("get", "skill", "nobody")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn('no skill named "nobody"', done.stderr)

    def test_text_outside_ascii_comes_back_as_it_was(self):
        fixture.skill(self.repo, "qa", "testing", description="Tests \u2014 \U0001f600 \"quoted\"")
        self.env["PYTHONIOENCODING"] = "ascii"
        self.seeded()
        self.assertEqual(self.read("get", "skill", "testing")["item"]["description"],
                         "Tests \u2014 \U0001f600 \"quoted\"")

    def test_without_the_tables_it_says_to_run_setup(self):
        self.db.execute("DROP SCHEMA registry CASCADE")
        done = self.script("list", "skill")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("/postgres:setup", done.stderr)
        is_error, text = self.tool("list", type="skill")
        self.assertTrue(is_error)
        self.assertIn("/postgres:setup", text)

    def test_an_unusable_connection_is_reported_without_the_connection_string(self):
        # the password of the second is quoted back by libpq; the others could be, if not read as a URI
        for uri in ("postgresql://someone:%s@127.0.0.1:1/x", "postgresql://someone:ab%%zz%s@127.0.0.1:1/x",
                    "POSTGRESQL://someone:%s@localhost:1/x", " postgresql://someone:%s@localhost:1/x",
                    "POSTGRESQL://someone:%s x@localhost:1/x", "postgresql://someone:ab%%zz%s\tx@localhost:1/x",
                    "postgresql://someone:%s@[::1]x:1/d"):
            with self.subTest(uri=uri):
                self.env["AI_AGENCY_PG_URI"] = uri % SECRET
                done = self.script("get", "skill", "building")
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                is_error, text = self.tool("get", type="skill", name="building")
                self.assertTrue(is_error)
                for message in (done.stderr, text):
                    self.assertIn("the registry cannot be read: ", message)
                    for leak in (SECRET, "someone", "@localhost", "@127.0.0.1", "@[::1]", "Traceback"):
                        self.assertNotIn(leak, message)

    def test_a_message_that_quotes_the_whole_connection_string_does_not_show_it(self):
        import psycopg
        given = self.env["AI_AGENCY_PG_URI"] = "POSTGRESQL://someone:%s@localhost:1/x" % SECRET
        uri = store.pgconfig.connection(given, {})  # as it is given to libpq, which is what libpq quotes
        self.assertNotEqual(uri, given)
        error = psycopg.OperationalError('unexpected character in URI: "%s"' % uri)
        with mock.patch.object(psycopg, "connect", side_effect=error), self.assertRaises(store.Unavailable) as caught:
            store.list_records("skill", self.env)
        self.assertEqual(str(caught.exception), 'unexpected character in URI: "the connection string".')

    def test_list_and_get_read_where_postgres_refuses_a_write(self):
        import psycopg
        real = store.stored

        def writes(connection):
            connection.execute("INSERT INTO registry.crew (name) VALUES ('x')")
            return real(connection)
        for read in (lambda: store.list_records("crew", self.env), lambda: store.get_record("crew", "x", self.env)):
            with mock.patch.object(store, "stored", writes), self.assertRaises(store.Unavailable) as caught:
                read()
            self.assertIsInstance(caught.exception.__cause__, psycopg.errors.ReadOnlySqlTransaction)
        self.assertEqual(self.db.execute("SELECT count(*) FROM registry.crew").fetchone()[0], 0)

    def test_a_read_sees_one_moment(self):
        with store.reading(self.env) as connection:
            self.assertEqual(connection.execute("SHOW transaction_isolation").fetchone()[0], "repeatable read")

    def test_links_come_back_in_name_order_however_they_are_stored(self):
        self.seeded()
        for owner, field in (("role", "skill"), ("role", "agent"), ("member", "skill"), ("member", "agent")):
            names = sorted(seed.collect(self.repo)[field])
            self.db.execute("DELETE FROM registry.%s_%s" % (owner, field))
            for name in reversed(names):
                self.db.execute("INSERT INTO registry.%s_%s VALUES ('qa', %%s)" % (owner, field), (name,))
            self.assertEqual(self.read("get", owner, "qa")["item"][field + "s"], names)
        self.db.execute("DELETE FROM registry.crew_member")
        filled = [("qa", "qa"), ("qa", "other-qa"), ("developer", "developer")]
        for role, member in filled:
            self.db.execute("INSERT INTO registry.crew_member VALUES ('default', %s, %s)", (role, member))
        self.assertEqual([(entry["role"], entry["member"]) for entry in self.read("get", "crew", "default")["item"]["roles"]],
                         sorted(filled))

    def test_the_database_refuses_a_write_on_the_connection_reads_use(self):
        import psycopg
        with self.assertRaises(store.Unavailable) as caught:
            with store.reading(self.env) as connection:
                connection.execute("INSERT INTO registry.crew (name) VALUES ('x')")
        self.assertIsInstance(caught.exception.__cause__, psycopg.errors.ReadOnlySqlTransaction)
        self.assertEqual(self.db.execute("SELECT count(*) FROM registry.crew").fetchone()[0], 0)


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class TransferTests(unittest.TestCase):
    """Exporting the registry to a file and importing it (#257)."""

    migrate = RegistryTests.migrate
    seed = SeedTests.seed
    seeded = SeedTests.seeded

    def setUp(self):
        SeedTests.setUp(self)
        self.assertEqual(self.migrate().returncode, 0)
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out, True)
        self.file = self.out / "crew-default.json"

    def transfer(self, *args):
        return subprocess.run([sys.executable, str(REGISTRY.parent / "scripts" / "transfer.py"), *map(str, args)],
                              capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL, timeout=60,
                              cwd=str(self.out))

    def exported(self, *args):
        done = self.transfer("export", *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def preview(self, *args):
        """What an import would do, and the code that approves it."""
        before = self.everything()
        done = self.transfer("import", self.file, *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.everything(), before)
        self.assertIn("Nothing was written", done.stdout)
        last = done.stdout.strip().splitlines()[-1]
        return done.stdout, last.split("--approved ")[1].split()[0] if "--approved " in last else None

    def refused(self, *args):
        before = self.everything()
        done = self.transfer(*args)
        self.assertEqual((done.returncode, done.stderr), (1, ""), done.stdout)
        self.assertTrue(done.stdout.startswith("Not done: "), done.stdout)
        self.assertEqual(self.everything(), before)
        return done.stdout

    def everything(self):
        """Every row of every table, when each was written aside."""
        columns = dict(store.COLUMNS, crew_member=("crew", "role", "member"), role_skill=("role", "skill"),
                       role_agent=("role", "agent"), member_skill=("member", "skill"), member_agent=("member", "agent"))
        return {table: sorted(self.db.execute("SELECT %s FROM registry.%s" % (", ".join(names), table)).fetchall(), key=str)
                for table, names in columns.items()}

    def emptied(self):
        self.db.execute("TRUNCATE registry.skill, registry.agent, registry.role, registry.crew CASCADE")

    def test_a_crew_imported_into_an_empty_registry_gives_the_same_rows(self):
        self.seeded()
        self.db.execute("DELETE FROM registry.skill WHERE name IN ('crew-workflow', 'other-testing')")
        self.db.execute("DELETE FROM registry.agent WHERE name = 'checker'")  # what the crew does not use
        self.db.execute("DELETE FROM registry.member WHERE name = 'other-qa'")
        self.db.execute("UPDATE registry.skill SET description = %s WHERE name = 'testing'", ("T \u2014 \U0001f600 \"q\"\nx",))
        self.db.execute("UPDATE registry.agent SET tools = '{\"Bash(a, b)\",Read}'")
        before = self.everything()
        self.assertTrue(all(before.values()), before)
        self.assertIn("crew-default.json", self.exported("crew", "default"))
        self.emptied()
        out, code = self.preview()
        self.assertIn("insert  crew default", out)
        self.assertIn("insert  skill testing", out)
        done = self.transfer("import", self.file, "--approved", code)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.everything(), before)
        out, code = self.preview()
        self.assertIn("0 to insert, 0 to update, 0 skipped, %d unchanged" % sum(
            len(before[kind]) for kind in registry.KINDS), out)
        self.assertIsNone(code)

    def test_this_repositorys_own_crews_go_through(self):
        for name in ("default", "typescript"):
            with self.subTest(crew=name):
                self.emptied()
                self.seeded(ROOT)
                self.file = self.out / ("crew-%s.json" % name)
                self.exported("crew", name)
                self.emptied()
                code = self.preview()[1]
                self.assertEqual(self.transfer("import", self.file, "--approved", code).returncode, 0)
                again = self.out / "again.json"
                self.exported("crew", name, again)
                self.assertEqual(again.read_bytes(), self.file.read_bytes())
                again.unlink()
                source = seed.collect(ROOT)
                crew = source["crew"][name]
                with store.session(self.env) as connection:
                    now = store.stored(connection)
                self.assertEqual(now["crew"], {name: crew})
                self.assertEqual(now["member"], {entry["member"]: source["member"][entry["member"]] for entry in crew["roles"]})

    def older(self):
        """The exported crew as the version before members wrote it."""
        data = json.loads(self.file.read_text(encoding="utf-8"))
        del data["members"]
        self.file.write_text(json.dumps(dict(data, format_version=1)), encoding="utf-8")

    def test_a_file_from_before_members_imports_with_members_from_its_roles(self):
        self.seeded()
        self.exported("crew", "default")
        source = seed.collect(self.repo)["member"]
        self.older()
        self.assertIsNone(self.preview()[1])  # the registry knows these members: nothing to change
        self.emptied()
        out, code = self.preview()
        self.assertIn("insert  member qa\n      role: qa\n      specialty: general\n", out)
        self.assertEqual(self.transfer("import", self.file, "--approved", code).returncode, 0)
        with store.session(self.env) as connection:
            self.assertEqual(store.stored(connection)["member"], {name: source[name] for name in ("developer", "qa")})
        self.emptied()
        self.assertIn("crew default needs member qa", self.refused("import", self.file, "--skip", "member/qa"))
        out = self.preview("--skip", "crew/default", "--skip", "member/qa")[0]  # what that refusal asks for
        self.assertIn("skip    crew default", out)
        self.assertNotIn("member qa", out)

    def test_a_file_from_before_members_makes_no_member_for_a_skipped_crew(self):
        self.seeded()
        self.exported("crew", "default")
        self.older()
        self.emptied()
        out, code = self.preview("--skip", "crew/default", "--skip", "role/qa")
        self.assertNotIn(" member ", out)
        self.assertIn("skip    crew default", out)
        done = self.transfer("import", self.file, "--skip", "crew/default", "--skip", "role/qa", "--approved", code)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.everything()["member"], [])

    def test_a_file_from_before_members_leaves_a_member_the_registry_holds_as_it_is(self):
        self.seeded(ROOT)
        self.file = self.out / "crew-typescript.json"
        self.exported("crew", "typescript")
        self.older()
        self.db.execute("DELETE FROM registry.crew WHERE name = 'typescript'")
        before = self.everything()
        out, code = self.preview()
        self.assertNotIn("member typescript-developer", out)
        self.assertEqual(self.transfer("import", self.file, "--approved", code).returncode, 0)
        now = self.everything()
        for table in ("member", "member_skill", "member_agent"):
            self.assertEqual(now[table], before[table], table)
        self.assertIn(("typescript", "developer", "typescript-developer"), now["crew_member"])

    def test_each_export_holds_what_it_references_and_no_more(self):
        self.seeded()
        source = seed.collect(self.repo)
        for kind, name, expected in (
                ("crew", "default", (["building", "testing", "tickets"], ["implementer"], ["developer", "qa"],
                                     ["developer", "qa"], ["default"])),
                ("role", "developer", (["building", "tickets"], ["implementer"], ["developer"], [], [])),
                ("member", "other-qa", (["other-testing", "testing", "tickets"], ["checker"], ["qa"], ["other-qa"], [])),
                ("skill", "testing", (["testing"], [], [], [], [])), ("agent", "checker", ([], ["checker"], [], [], []))):
            with self.subTest(kind=kind):
                self.exported(kind, name)
                data = json.loads((self.out / ("%s-%s.json" % (kind, name))).read_text(encoding="utf-8"))
                self.assertEqual((data["format_version"], data["type"], data["name"]), (2, kind, name))
                for one, names in zip(registry.KINDS, expected):
                    self.assertEqual(data[one + "s"], [source[one][each] for each in names])
                    for record in data[one + "s"]:
                        registry.validate(one, record)

    def test_an_export_never_replaces_a_file_nor_leaves_one_behind(self):
        self.seeded()
        self.file.write_text("mine", encoding="utf-8")
        self.assertIn("already exists", self.refused("export", "crew", "default"))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "mine")
        self.assertIn('no crew named "nobody"', self.refused("export", "crew", "nobody", self.out / "x.json"))
        self.refused("export", "crew", "default", self.out / "no" / "folder.json")
        self.assertEqual(os.listdir(str(self.out)), ["crew-default.json"])

    def test_a_record_holding_a_secret_is_named_and_nothing_is_exported(self):
        self.seeded()
        self.db.execute("UPDATE registry.skill SET description = %s WHERE name = 'testing'",
                        ("Log in with postgresql://me:%s@h/db" % SECRET,))
        out = self.refused("export", "crew", "default")
        self.assertIn("skill testing: /description", out)
        self.assertNotIn(SECRET, out)
        self.assertEqual(os.listdir(str(self.out)), [])
        self.exported("skill", "building")  # one it does not touch

    def test_the_password_of_the_database_itself_is_never_exported(self):
        records = {"skill": {"a": {"name": "a", "description": "it is My-Pa55word."}}, "agent": {}, "role": {}, "member": {},
                   "crew": {}}
        env = dict(self.env, AI_AGENCY_PG_URI="postgresql://u:My-Pa55word@h/db")
        with mock.patch.object(store, "reading"), mock.patch.object(store, "stored", return_value=records), \
                self.assertRaises(transfer.Refused) as caught:
            transfer.export("skill", "a", self.out / "a.json", env)
        self.assertNotIn("My-Pa55word", str(caught.exception))
        self.assertEqual(os.listdir(str(self.out)), [])

    def test_a_stored_record_its_schema_refuses_is_not_exported(self):
        self.seeded()
        self.db.execute("UPDATE registry.agent SET tools = '{\"\"}' WHERE name = 'implementer'")  # the table takes it
        self.assertIn("/agents/0/tools/0", self.refused("export", "crew", "default"))
        self.assertEqual(os.listdir(str(self.out)), [])

    def test_a_write_that_fails_leaves_no_file_and_deletes_it_only_once_closed(self):
        self.seeded()
        real, opened = open, []

        def failing(*args, **kwargs):
            out = real(*args, **kwargs)
            if "x" in args[1:2]:
                opened.append(out)
                out.write = mock.Mock(side_effect=OSError(28, "full"))
            return out

        def unlink(path, real=os.unlink):  # as on Windows, which refuses to delete an open file
            self.assertTrue(opened[0].closed)
            real(path)
        with mock.patch("builtins.open", failing), mock.patch.object(os, "unlink", unlink), \
                self.assertRaises(transfer.Refused):
            transfer.export("skill", "building", self.out / "a.json", self.env)
        self.assertEqual((len(opened), os.listdir(str(self.out))), (1, []))

    def test_a_field_only_the_registry_has_is_an_update_that_clears_it(self):
        self.seeded()
        self.db.execute("UPDATE registry.role SET description = NULL WHERE name = 'qa'")
        self.exported("crew", "default")
        wanted = self.everything()
        self.db.execute("UPDATE registry.role SET description = 'Local.' WHERE name = 'qa'")
        out, code = self.preview()
        self.assertIn("update  role qa (description)\n", out)
        self.assertIn("description: Local. -> (none)\n", out)
        self.assertEqual(self.transfer("import", self.file, "--approved", code).returncode, 0)
        self.assertEqual(self.everything(), wanted)

    def test_the_preview_shows_the_text_that_is_approved(self):
        self.seeded()
        self.exported("crew", "default")
        self.db.execute("DELETE FROM registry.agent WHERE name = 'implementer'")
        self.db.execute("INSERT INTO registry.member (name, role) VALUES ('old', 'qa')")
        self.db.execute("UPDATE registry.crew_member SET member = 'old' WHERE role = 'qa'")
        data = json.loads(self.file.read_text(encoding="utf-8"))
        data["skills"][0]["description"] = "New\n\x1b[31m" + "x" * 500 + " end"
        data["skills"][1]["description"] = "z" * 300 + " new"
        self.db.execute("UPDATE registry.skill SET description = %s WHERE name = %s",
                        ("z" * 300 + " old", data["skills"][1]["name"]))
        data["agents"][0]["tools"] = ["Read", "Grep", "Glob"]
        data["skills"].append({"name": "late", "description": "y" * 900 + " end"})
        data["roles"].append({"name": "writer", "title": "Writer", "skills": ["late", data["skills"][0]["name"]]})
        self.file.write_text(json.dumps(data), encoding="utf-8")
        out = self.preview()[0]
        self.assertIn("      description: Does one pass: reads only.\n", out)
        self.assertIn("      tools: Read, Grep, Glob\n", out)
        self.assertIn("insert  role writer\n      title: Writer\n      skills: %s\n" % ", ".join(
            sorted(["late", data["skills"][0]["name"]])), out)
        self.assertIn("      roles: developer=developer, qa=old -> developer=developer, qa=qa\n", out)
        self.assertIn("      description: Does a thing. -> New\\u000a\\u001b[31m%s end\n" % ("x" * 500), out)
        self.assertIn("      description: %s end\n" % ("y" * 900), out)  # whole: nothing is approved unseen
        self.assertIn("      description: %s old -> %s new\n" % ("z" * 300, "z" * 300), out)

    def test_the_preview_names_each_change_and_approval_makes_it(self):
        self.seeded()
        self.exported("crew", "default")
        wanted = self.everything()
        self.db.execute("DELETE FROM registry.skill WHERE name = 'building'")
        self.db.execute("UPDATE registry.role SET title = 'Other' WHERE name = 'qa'")
        self.db.execute("DELETE FROM registry.role_agent")
        self.db.execute("INSERT INTO registry.skill (name, description) VALUES ('mine', 'Kept.')")
        out, code = self.preview()
        self.assertIn("insert  skill building\n", out)
        self.assertIn("update  role developer (agents, skills)\n", out)
        self.assertIn("update  role qa (title)\n", out)
        self.assertIn("update  member developer (skills)\n", out)
        self.assertIn("1 to insert, 3 to update, 0 skipped, 5 unchanged", out)
        done = self.transfer("import", self.file, "--approved", code)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("1 inserted, 3 updated, 0 skipped, 5 unchanged", done.stdout)
        now = self.everything()
        now["skill"] = [row for row in now["skill"] if row[0] != "mine"]  # what the file does not hold stays
        self.assertEqual(now, wanted)
        self.assertEqual(self.db.execute("SELECT count(*) FROM registry.skill WHERE name = 'mine'").fetchone(), (1,))

    def test_approval_is_for_exactly_what_was_listed(self):
        self.seeded()
        self.exported("crew", "default")
        self.db.execute("UPDATE registry.role SET title = 'Other' WHERE name = 'qa'")
        _, code = self.preview()
        self.assertRegex(code, r"\A[0-9a-f]{32,}\Z")  # long enough that no other change shares it
        self.assertIn("preview", self.refused("import", self.file, "--approved", "000000000000"))
        self.assertIn("preview", self.refused("import", self.file, "--approved", ""))
        self.assertIn("preview", self.refused("import", self.file, "--approved", code, "--skip", "role/qa"))
        self.db.execute("UPDATE registry.role SET title = 'Third' WHERE name = 'qa'")  # still an update of the title
        self.assertIn("preview", self.refused("import", self.file, "--approved", code))
        self.db.execute("UPDATE registry.role SET title = 'Other' WHERE name = 'qa'")
        data = json.loads(self.file.read_text(encoding="utf-8"))
        data["roles"][1]["title"] = "Changed"
        self.file.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("preview", self.refused("import", self.file, "--approved", code))

    def test_a_skipped_record_is_left_as_it_is(self):
        self.seeded()
        self.exported("crew", "default")
        self.db.execute("UPDATE registry.role SET title = 'Mine' WHERE name = 'qa'")
        self.db.execute("UPDATE registry.role SET title = 'Other' WHERE name = 'developer'")
        out, code = self.preview("--skip", "role/qa")
        self.assertIn("skip    role qa\n", out)
        done = self.transfer("import", self.file, "--skip", "role/qa", "--approved", code)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.db.execute("SELECT title FROM registry.role ORDER BY name").fetchall(),
                         [("Developer",), ("Mine",)])

    def test_a_skip_that_cannot_be_done_is_refused(self):
        self.seeded()
        self.exported("crew", "default")
        self.assertIn("role/nobody", self.refused("import", self.file, "--skip", "role/nobody"))
        self.assertIn("building", self.refused("import", self.file, "--skip", "building"))
        self.emptied()
        for skip, needs in (("skill/tickets", "role developer"), ("agent/implementer", "role developer"),
                            ("role/qa", "member qa"), ("member/qa", "crew default")):
            with self.subTest(skip=skip):
                out = self.refused("import", self.file, "--skip", skip)
                self.assertIn(needs, out)
                self.assertIn(skip.replace("/", " "), out)

    def test_a_bad_file_writes_nothing(self):
        self.seeded()
        self.exported("crew", "default")
        good = json.loads(self.file.read_text(encoding="utf-8"))
        self.emptied()
        code = self.preview()[1]
        for bad, named in ((dict(good, format_version=3), "/format_version"),
                           (dict(good, skills=good["skills"][1:]), "/roles/0/skills/0"),
                           (dict(good, crews=[{"name": "default"}]), "/crews/0/roles: required")):
            with self.subTest(named=named):
                self.file.write_text(json.dumps(bad), encoding="utf-8")
                self.assertIn(named, self.refused("import", self.file))
                self.assertIn(named, self.refused("import", self.file, "--approved", code))

    def test_a_write_that_fails_part_way_leaves_nothing_behind(self):
        self.seeded()
        self.exported("crew", "default")
        self.emptied()
        code = self.preview()[1]
        self.db.execute("ALTER TABLE registry.crew ADD CONSTRAINT no_crew CHECK (name <> 'default')")
        self.refused("import", self.file, "--approved", code)

    def test_a_setting_the_driver_refuses_is_not_quoted(self):
        # a raw & in a password= setting: what follows it, with one = in it, reads as a setting's name
        # or, after the name of a real one, as its value
        for rest, said in (("%s=z", "invalid URI query parameter"), ("port=%s", "port"), ("sslmode=%s", "sslmode"),
                           ("port=%s%%0Ab", "invalid integer value"),
                           ("host=b%%5C%s", "host"), ("target_session_attrs=%s", "target_session_attrs"),
                           ("require_auth=md5,!%s", "require_auth"), ("channel_binding=a%%22%s", "channel_binding")):
            with self.subTest(rest=rest):
                self.env["AI_AGENCY_PG_URI"] = "postgresql://u@127.0.0.1:1/x?password=ab&" + rest % SECRET
                done = self.transfer("export", "skill", "building")
                self.assertEqual((done.returncode, done.stderr), (1, ""))
                self.assertIn(said, done.stdout)
                self.assertNotIn(SECRET, done.stdout)

    def test_an_import_waits_for_a_seed_that_is_running_and_then_sees_what_it_wrote(self):
        self.seeded()
        self.exported("crew", "default")
        self.db.execute("UPDATE registry.role SET title = 'Other' WHERE name = 'qa'")
        code = self.preview()[1]
        import psycopg
        with psycopg.connect(self.uri) as other:
            store.lock(other)
            running = subprocess.Popen([sys.executable, str(REGISTRY.parent / "scripts" / "transfer.py"), "import",
                                        str(self.file), "--approved", code], env=self.env, stdout=subprocess.PIPE,
                                       universal_newlines=True)
            self.addCleanup(running.kill)
            for _ in range(100):
                if self.db.execute("SELECT count(*) FROM pg_locks JOIN pg_database d ON d.oid = database WHERE "
                                   "locktype = 'advisory' AND NOT granted AND datname = %s", (self.name,)).fetchone()[0]:
                    break
                time.sleep(0.1)
            else:
                self.fail("the import did not wait")
            other.execute("UPDATE registry.role SET title = 'Third' WHERE name = 'qa'")
        out = running.communicate(timeout=30)[0]
        self.assertEqual(running.returncode, 1, out)  # not what was approved any more
        self.assertIn("Preview it again", out)
        self.assertEqual(self.db.execute("SELECT title FROM registry.role WHERE name = 'qa'").fetchone(), ("Third",))

    def test_without_the_tables_or_a_database_it_says_so_and_shows_no_password(self):
        self.seeded()
        self.exported("crew", "default")
        self.db.execute("DROP SCHEMA registry CASCADE")
        for args in (("import", self.file), ("export", "skill", "building")):
            done = self.transfer(*args)
            self.assertEqual((done.returncode, done.stderr), (1, ""))
            self.assertIn("/postgres:setup", done.stdout)
        self.env["AI_AGENCY_PG_URI"] = "postgresql://someone:%s@127.0.0.1:1/x" % SECRET
        for args in (("import", self.file), ("export", "skill", "building")):
            done = self.transfer(*args)
            self.assertEqual((done.returncode, done.stderr), (1, ""))
            self.assertNotIn(SECRET, done.stdout)


def run_git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.com", GIT_CONFIG_NOSYSTEM="1")
    done = subprocess.run(["git", "-c", "init.defaultBranch=main", *args], cwd=str(cwd), capture_output=True,
                          text=True, env=env)
    if done.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), done.stderr))
    return done.stdout.strip()


def published_copy(into: Path) -> Path:
    """This repository's plugins, targets and tools, committed on main and pushed to an origin: what a seed
    publishes releases from."""
    repo = into / "plugins-repo"
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z", "--", *releases.BUILD_READS],
                            cwd=str(ROOT), capture_output=True, text=True, check=True).stdout
    for rel in [".gitignore", *filter(None, listed.split("\0"))]:
        source = ROOT / rel
        if source.is_file():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(source), str(repo / rel))
    run_git(into, "init", "-q", str(repo))
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "plugins")
    run_git(into, "clone", "-q", "--bare", str(repo), str(into / "origin.git"))
    run_git(repo, "remote", "add", "origin", str(into / "origin.git"))
    run_git(repo, "fetch", "-q", "origin")
    run_git(repo, "branch", "-q", "--set-upstream-to", "origin/main")
    run_git(repo, "remote", "set-head", "origin", "main")
    return repo


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
@unittest.skipIf(shutil.which("git") is None, "git is not installed")
class ReleaseTests(unittest.TestCase):
    """Every plugin's built files published by the seed, and read back (#331)."""

    migrate = RegistryTests.migrate
    seed = SeedTests.seed
    seeded = SeedTests.seeded
    script = ReadTests.script
    tool = ReadTests.tool

    def setUp(self):
        LayerTests.setUp(self)
        self.assertEqual(self.migrate().returncode, 0)
        self.repo = published_copy(self.folder.parent)

    def rows(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()

    def read(self, *args, **arguments):
        """What the script prints, which the MCP tool must give too."""
        done = self.script(*args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        data = json.loads(done.stdout)
        is_error, text = self.tool(args[0], **arguments)
        self.assertFalse(is_error, text)
        self.assertEqual(json.loads(text), data)
        self.assertEqual(data["api_version"], 1)
        return data

    def stored_files(self, release_id):
        return {path: releases.File(bytes(content), executable) for path, content, executable in self.rows(
            "SELECT path, content, executable FROM registry.release_file WHERE release = %s", (release_id,))}

    def commit_change(self, rel, text):
        (self.repo / rel).write_text(text, encoding="utf-8")
        run_git(self.repo, "commit", "-q", "-am", "change")
        run_git(self.repo, "push", "-q", "origin", "main")

    def test_a_seed_publishes_every_plugin_byte_for_byte_and_a_second_publishes_nothing(self):
        out = self.seeded(self.repo)
        built = releases.collect(self.repo, run_git(self.repo, "rev-parse", "HEAD"))
        self.assertIn("Releases: %d published, 0 unchanged, from %s." % (
            len(built), run_git(self.repo, "rev-parse", "--short=7", "HEAD")), out)
        stored = {plugin: (release_id, version, commit, digest, count, where) for
                  release_id, plugin, version, commit, digest, count, where in self.rows(
                      "SELECT id, plugin, version, source_commit, content_hash, file_count, placements "
                      "FROM registry.release")}
        self.assertEqual(sorted(stored), sorted(built))
        for name, release in built.items():
            with self.subTest(plugin=name):
                release_id, version, commit, digest, count, where = stored[name]
                self.assertEqual(self.stored_files(release_id), release.files)
                self.assertEqual((version, commit, digest, count, where), (
                    release.version, release.source_commit, release.content_hash, len(release.files),
                    release.placements))
        bodies = self.rows("SELECT count(*) FILTER (WHERE body IS NULL), count(*) FROM registry.release_file")[0]
        self.assertLess(bodies[0], bodies[1])
        again = self.seeded(self.repo)
        self.assertIn("Releases: 0 published, %d unchanged" % len(built), again)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.release")[0][0], len(built))

    def test_a_changed_plugin_gets_a_new_release_and_the_old_one_stays_readable(self):
        self.seeded(self.repo)
        first = self.rows("SELECT id FROM registry.release WHERE plugin = 'qa'")[0][0]
        skill = "plugins/qa/commands/plan.md"
        before = (self.repo / skill).read_text(encoding="utf-8")
        self.commit_change(skill, before + "\nA line only the new release has.\n")
        out = self.seeded(self.repo)
        self.assertIn("Releases: 1 published", out)
        self.assertIn("  published: qa ", out)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.release WHERE plugin <> 'qa'")[0][0],
                         self.rows("SELECT count(DISTINCT plugin) FROM registry.release WHERE plugin <> 'qa'")[0][0])
        path = "commands/plan.md"
        old = self.read("file", "qa", path, "--release", str(first), plugin="qa", path=path, release=first)
        new = self.read("file", "qa", path, plugin="qa", path=path)
        self.assertEqual(old["item"]["text"].encode("utf-8"), self.stored_files(first)[path].content)
        self.assertNotIn("A line only the new release has.", old["item"]["text"])
        self.assertTrue(new["item"]["text"].endswith("A line only the new release has.\n"))
        self.assertGreater(new["item"]["release"], first)
        both = self.read("search", "argument-hint", "--plugin", "qa", phrase="argument-hint", plugin="qa")["items"]
        self.assertEqual([(item["path"], item["release"]) for item in both if item["path"] == path],
                         [(path, new["item"]["release"])], "search reads only each plugin's newest release")
        history = self.read("releases", "qa", plugin="qa")
        self.assertEqual([item["id"] for item in history["items"]], [new["item"]["release"], first])

    def test_a_revert_publishes_the_old_files_again_as_the_newest(self):
        self.seeded(self.repo)
        skill = "plugins/qa/commands/plan.md"
        before = (self.repo / skill).read_text(encoding="utf-8")
        self.commit_change(skill, before + "x\n")
        self.seeded(self.repo)
        self.commit_change(skill, before)
        self.assertIn("Releases: 1 published", self.seeded(self.repo))
        hashes = [digest for digest, in self.rows(
            "SELECT content_hash FROM registry.release WHERE plugin = 'qa' ORDER BY id")]
        self.assertEqual((len(hashes), hashes[0] == hashes[2], hashes[0] == hashes[1]), (3, True, False))

    def test_from_a_feature_branch_the_records_load_and_no_release_is_published(self):
        run_git(self.repo, "checkout", "-q", "-b", "9-feat-x")
        out = self.seeded(self.repo)
        self.assertRegex(out, r"Registry: [1-9]\d* inserted")
        self.assertIn("Releases: none published, because the checkout is on 9-feat-x, not the default branch main.", out)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.release")[0][0], 0)

    def test_an_uncommitted_change_publishes_nothing(self):
        (self.repo / "plugins" / "qa" / "plugin.json").write_text("{}", encoding="utf-8")
        out = self.seeded(self.repo)
        self.assertIn("Releases: none published, because there are uncommitted changes", out)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.release")[0][0], 0)

    def test_without_the_release_tables_the_seed_writes_nothing(self):
        # a database from before 0003: neither the release tables nor the view over them
        self.db.execute("DROP VIEW registry.skill_file")
        self.db.execute("DROP TABLE registry.release_file, registry.release")
        result = self.seed(self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Run /postgres:setup", result.stdout)
        self.assertIn(seed.NOTHING, result.stdout)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.skill")[0][0], 0)

    def test_a_failed_build_writes_nothing(self):
        (self.repo / "targets" / "claude-code.json").write_text("{}", encoding="utf-8")
        self.commit_change("targets/claude-code.json", "{}")
        result = self.seed(self.repo)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("could not be built", result.stdout)
        self.assertEqual(self.rows("SELECT count(*) FROM registry.skill")[0][0], 0)

    def test_the_reads_list_files_give_text_and_search(self):
        self.seeded(self.repo)
        files = self.read("files", "plugin-maintainer", plugin="plugin-maintainer")["item"]
        paths = [entry["path"] for entry in files["files"]]
        self.assertIn("skills/plugin-freshness/SKILL.md", paths)
        self.assertEqual(paths, sorted(paths))
        script = next(entry for entry in files["files"] if entry["path"].endswith("check.py"))
        data = (self.repo / "plugins" / "_shared" / "skills" / "plugin-freshness" / "scripts" / "check.py").read_bytes()
        self.assertEqual((script["bytes"], script["sha256"]), (len(data), releases.File(data, False).sha256))
        found = self.read("search", "SAFE SOURCE", "--plugin", "plugin-maintainer", phrase="SAFE SOURCE",
                          plugin="plugin-maintainer")
        self.assertEqual(found["type"], "match")
        self.assertIn("skills/plugin-freshness/SKILL.md", [item["path"] for item in found["items"]])
        for item in found["items"]:
            self.assertEqual(item["plugin"], "plugin-maintainer")
            self.assertTrue(item["lines"])
            for line in item["lines"]:
                self.assertIn("safe source", line["text"].lower())
        everywhere = self.read("search", "ticket", phrase="ticket")
        self.assertEqual((len(everywhere["items"]), everywhere["truncated"]), (releases.SEARCH_LIMIT, True))
        none = self.read("search", "no file says zq9xk", phrase="no file says zq9xk")
        self.assertEqual((none["items"], none["truncated"]), ([], False))

    def test_what_is_not_there_is_refused_by_name(self):
        self.seeded(self.repo)
        for args, arguments, part in (
                (("files", "nope"), {"plugin": "nope"}, 'no release of "nope"'),
                (("files", "qa", "--release", "999999"), {"plugin": "qa", "release": 999999}, "no release 999999"),
                (("file", "qa", "skills/none.md"), {"plugin": "qa", "path": "skills/none.md"}, "has no file"),
                (("releases", "nope"), None, None)):
            with self.subTest(args=args):
                done = self.script(*args)
                if part is None:
                    self.assertEqual(json.loads(done.stdout)["items"], [])
                    continue
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertIn(part, done.stderr)
                is_error, text = self.tool(args[0], **arguments)
                self.assertTrue(is_error)
                self.assertIn(part, text)

    def shipping(self, skill):
        """The plugins whose newest release holds skills/<skill>/SKILL.md, from the release tables themselves."""
        return sorted(row[0] for row in self.rows(
            "SELECT r.plugin FROM registry.release r JOIN registry.release_file f ON f.release = r.id "
            "WHERE f.path = %s AND r.id IN (SELECT max(id) FROM registry.release GROUP BY plugin)",
            ("skills/%s/SKILL.md" % skill,)))

    def test_a_skill_is_read_by_its_name_once_for_every_plugin_that_ships_it(self):
        self.seeded(self.repo)
        plugins = self.shipping("ticket-management")
        self.assertGreater(len(plugins), 1)
        files = self.read("skill-files", "ticket-management", skill="ticket-management")["item"]
        self.assertEqual((files["skill"], files["identical"]), ("ticket-management", True))
        self.assertEqual([entry["plugin"] for entry in files["plugins"]], plugins)
        paths = [entry["path"] for entry in files["files"]]
        self.assertIn("SKILL.md", paths)
        self.assertEqual(paths, sorted(paths))
        self.assertFalse(any(path.startswith("skills/") for path in paths))
        source = self.repo / "plugins" / "_shared" / "skills" / "ticket-management"
        self.assertEqual(sorted(paths), sorted(p.relative_to(source).as_posix() for p in source.rglob("*")
                                               if p.is_file() and "__pycache__" not in p.parts))
        text = self.read("skill-file", "ticket-management", skill="ticket-management")["item"]
        self.assertEqual(text["path"], "SKILL.md")
        stored = self.rows("SELECT DISTINCT f.body FROM registry.release_file f JOIN registry.release r ON "
                           "r.id = f.release WHERE f.path = 'skills/ticket-management/SKILL.md'")
        self.assertEqual([row[0] for row in stored], [text["text"]])  # one copy, as built (the build renders it)
        self.assertEqual([entry["plugin"] for entry in text["plugins"]], plugins)
        one = self.read("skill-file", "ticket-management", "scripts/tickets.py", "--plugin", plugins[0],
                        skill="ticket-management", path="scripts/tickets.py", plugin=plugins[0])["item"]
        self.assertEqual([entry["plugin"] for entry in one["plugins"]], [plugins[0]])
        self.assertEqual(one["text"].encode("utf-8"), (source / "scripts" / "tickets.py").read_bytes())

    def test_copies_that_differ_need_a_plugin_and_only_the_newest_release_counts(self):
        self.seeded(self.repo)
        plugins = self.shipping("ticket-management")
        first, newest = plugins[0], self.rows("SELECT max(id) FROM registry.release WHERE plugin = %s",
                                              (plugins[0],))[0][0]
        changed = b"a copy of its own\n"
        self.db.execute("UPDATE registry.release_file SET content = %s, body = %s, sha256 = %s WHERE release = %s "
                        "AND path = 'skills/ticket-management/SKILL.md'",
                        (changed, changed.decode(), releases.File(changed, False).sha256, newest))
        done = self.script("skill-file", "ticket-management")
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertIn("the plugins ship different copies of \"SKILL.md\"", done.stderr)
        for name in plugins:
            self.assertIn(name, done.stderr)
        self.assertIn("name one with --plugin", done.stderr)
        is_error, text = self.tool("skill-file", skill="ticket-management")
        self.assertTrue(is_error)
        self.assertIn("different copies", text)
        mine = self.read("skill-file", "ticket-management", "--plugin", first, skill="ticket-management",
                         plugin=first)["item"]
        self.assertEqual(mine["text"], changed.decode())
        files = self.read("skill-files", "ticket-management", skill="ticket-management")["item"]
        self.assertFalse(files["identical"])
        self.assertNotIn("files", files)
        self.assertEqual([copy["plugin"] for copy in files["copies"]], plugins)
        # an older release of that plugin, with the shared copy, is not read
        self.db.execute("INSERT INTO registry.release (plugin, version, target, source_commit, content_hash, "
                        "placements, file_count) SELECT plugin, '0.0.1-old', target, source_commit, content_hash, "
                        "placements, file_count FROM registry.release WHERE id = %s", (newest,))
        self.db.execute("UPDATE registry.release SET id = 0 WHERE version = '0.0.1-old'")
        other = self.rows("SELECT max(id) FROM registry.release WHERE plugin = %s", (plugins[1],))[0][0]
        self.db.execute("INSERT INTO registry.release_file (release, path, sha256, executable, content, body) "
                        "SELECT 0, path, sha256, executable, content, body FROM registry.release_file "
                        "WHERE release = %s AND path LIKE 'skills/ticket-management/%%'", (other,))
        self.assertGreater(self.rows("SELECT count(*) FROM registry.release_file WHERE release = 0")[0][0], 0)
        self.assertEqual(self.read("skill-file", "ticket-management", "--plugin", first, skill="ticket-management",
                                   plugin=first)["item"]["text"], changed.decode())

    def test_a_changed_skill_is_read_from_the_newest_release(self):
        self.seeded(self.repo)
        self.commit_change("plugins/_shared/skills/test-planning/SKILL.md", "---\nname: test-planning\n"
                           "description: changed for the newest release. Use when testing.\n---\n\nzq9 marker\n")
        self.seeded(self.repo)
        text = self.read("skill-file", "test-planning", skill="test-planning")["item"]
        self.assertIn("zq9 marker", text["text"])
        newest = dict(self.rows("SELECT plugin, max(id) FROM registry.release GROUP BY plugin"))
        for entry in text["plugins"]:
            self.assertEqual(entry["release"], newest[entry["plugin"]])

    def test_a_skill_that_is_not_there_is_refused_by_name(self):
        self.seeded(self.repo)
        self.db.execute("INSERT INTO registry.skill (name, description) VALUES ('unshipped', 'Not in any plugin.')")
        # a name that starts another skill's name matches only its own folder
        self.db.execute("INSERT INTO registry.skill (name, description) VALUES ('ticket', 'A prefix of others.')")
        for args, arguments, part in (
                (("skill-files", "no-such-skill"), {"skill": "no-such-skill"}, 'there is no skill "no-such-skill"'),
                (("skill-file", "unshipped"), {"skill": "unshipped"}, 'no published release ships the skill "unshipped"'),
                (("skill-files", "ticket"), {"skill": "ticket"}, 'no published release ships the skill "ticket"'),
                (("skill-files", "pr-review", "--plugin", "notes"), {"skill": "pr-review", "plugin": "notes"},
                 'no published release of "notes" ships the skill'),
                (("skill-file", "pr-review", "nope.md"), {"skill": "pr-review", "path": "nope.md"},
                 'the skill "pr-review" has no file "nope.md"')):
            with self.subTest(args=args):
                done = self.script(*args)
                self.assertEqual((done.returncode, done.stdout), (1, ""))
                self.assertIn(part, done.stderr)
                is_error, text = self.tool(args[0], **arguments)
                self.assertTrue(is_error)
                self.assertIn(part, text)

    def test_the_reads_are_read_only(self):
        self.seeded(self.repo)
        with self.assertRaises(Exception):
            with store.reading(self.env) as connection:
                connection.execute("DELETE FROM registry.release")
        self.assertGreater(self.rows("SELECT count(*) FROM registry.release")[0][0], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
