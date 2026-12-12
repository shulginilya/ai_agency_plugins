#!/usr/bin/env python3
"""Notes in a real, throwaway Postgres (#234).

Runs when AI_AGENCY_NOTES_TEST_URI names a Postgres server and a login that may create databases,
and psycopg is importable; otherwise every test is reported as skipped. Each test gets a database
of its own, dropped afterwards. With AI_AGENCY_NOTES_TEST_REQUIRED set, as in the CI database job,
a skip is a failure.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import secrets
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

PLUGIN = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN / "skills" / "note-keeping" / "scripts"))
import notes  # noqa: E402

pgconn = notes._pgconn()
SERVER_URI = os.environ.get("AI_AGENCY_NOTES_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_NOTES_TEST_REQUIRED"))


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_NOTES_TEST_URI is not set"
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


def with_database(uri: str, name: str) -> str:
    return urlunsplit(urlsplit(uri)._replace(path="/" + name))


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = notes.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


@unittest.skipIf(REASON, REASON or "")
class PostgresTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "notes_test_%s" % secrets.token_hex(4)
        with psycopg.connect(SERVER_URI, autocommit=True) as admin:
            admin.execute("CREATE DATABASE %s" % self.name)
        self.uri = with_database(SERVER_URI, self.name)
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "notes"
        self.folder.mkdir()
        self.env = mock.patch.dict(os.environ, {pgconn.ENV_VAR: self.uri, "NOTES_DIR": str(self.folder),
                                                "XDG_CONFIG_HOME": self.tmp.name})
        self.env.start()

    def tearDown(self):
        import psycopg
        while notes.OPENED:
            notes.OPENED.pop().close()
        self.env.stop()
        self.tmp.cleanup()
        with psycopg.connect(SERVER_URI, autocommit=True) as admin:
            admin.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % self.name)

    def store(self):
        store = notes.PgStore.open(self.uri, "environment")
        store.create_schema()
        return store

    def test_schema_is_created_once(self):
        store = notes.PgStore.open(self.uri, "environment")
        self.assertTrue(store.create_schema())
        self.assertFalse(store.create_schema())

    def test_before_setup_a_command_says_to_run_it(self):
        code, _, err = main("status")
        self.assertEqual(code, 1)
        self.assertIn("db-setup", err)

    def test_rows_and_the_previous_body(self):
        store = self.store()
        store.write("crew.md", "one\n")
        store.write("crew.md", "two\n")
        self.assertIsNone(store.previous("crew.md"), "a plain write keeps no previous body")
        store.write("crew.md", "three\n", keep_previous=True)
        store.write("crew.md", "four\n")
        self.assertEqual((store.read("crew.md"), store.previous("crew.md")), ("four\n", "two\n"))
        self.assertEqual(store.files(), ["crew.md"])
        self.assertTrue(store.exists("crew.md") and not store.exists("other.md"))

    def test_a_note_changed_by_someone_else_meanwhile_is_not_overwritten(self):
        mine, theirs = self.store(), self.store()
        mine.write("crew.md", "- [ ] one\n")
        body = mine.read("crew.md")
        theirs.write("crew.md", "- [ ] one\n- [ ] theirs\n")
        with self.assertRaisesRegex(notes.CheckFailed, "changed"):
            mine.write("crew.md", body + "- [ ] mine\n")
        self.assertEqual(theirs.read("crew.md"), "- [ ] one\n- [ ] theirs\n")

    def test_a_later_read_sees_what_someone_else_wrote_meanwhile(self):
        mine, theirs = self.store(), self.store()
        mine.write("crew.md", "- [ ] one\n")
        mine.read("crew.md")
        theirs.write("crew.md", "- [ ] one\n- [ ] theirs\n")
        body = mine.read("crew.md")  # as link_back does for each plan of one `file` run
        self.assertEqual(body, "- [ ] one\n- [ ] theirs\n")
        mine.write("crew.md", body + "- [ ] mine\n")

    def test_a_note_created_by_someone_else_meanwhile_is_not_overwritten(self):
        mine, theirs = self.store(), self.store()
        self.assertFalse(mine.exists("new.md"))
        theirs.write("new.md", "theirs\n")
        with self.assertRaisesRegex(notes.CheckFailed, "changed"):
            mine.write("new.md", "mine\n")

    def test_commands_end_to_end(self):
        self.store().write("crew.md", "# Crew\nTODO: one\n- [x] two\n- [/] three\n")
        self.assertEqual(main("add", "--topic", "Crew", "--todo", "wire designer")[0], 0)
        main("add", "--topic", "Crew", "--note", "talked about the crew")
        status = json.loads(main("status", "--json")[1])
        self.assertEqual(status["Crew"]["todo"], 2)
        self.assertEqual(main("organize", "--file", "crew", "--write")[0], 0)
        self.assertEqual(json.loads(main("check", "--topic", "crew")[1]), {"same_content": True})
        where = json.loads(main("where")[1])
        self.assertEqual(where["store"], "postgres")
        self.assertEqual(list(self.folder.iterdir()), [])

    def count_queries(self):
        calls = []
        real = notes.PgStore._run

        def counted(store, sql, params=()):
            calls.append(sql)
            return real(store, sql, params)
        return calls, mock.patch.object(notes.PgStore, "_run", counted)

    def test_add_and_status_take_a_fixed_number_of_queries_whatever_the_topic_count(self):
        store = self.store()
        for n in range(50):
            store.write("topic-%02d.md" % n, "# Topic %d\n- [ ] item\n" % n)
        calls, counting = self.count_queries()
        with counting:
            self.assertEqual(main("add", "--topic", "topic-49", "--todo", "more")[0], 0)
        self.assertLessEqual(len(calls), 3, calls)
        calls, counting = self.count_queries()
        with counting:
            self.assertEqual(main("status", "--json")[0], 0)
            self.assertEqual(main("scan", "--topic", "topic-07", "--json")[0], 0)
        self.assertLessEqual(len(calls), 2, calls)

    def test_an_unreachable_server_says_so_without_the_password(self):
        with mock.patch.dict(os.environ, {pgconn.ENV_VAR: "postgresql://ci:s3cret@127.0.0.1:1/x"}):
            code, out, err = main("add", "--topic", "t", "--todo", "x")
        self.assertEqual(code, 1)
        self.assertIn("does not answer", err)
        self.assertNotIn("s3cret", out + err)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_wrong_password_never_shows_it(self):
        self.store()  # the tables exist, so a refusal can only be the login
        parts = urlsplit(self.uri)
        wrong = urlunsplit(parts._replace(netloc="%s:wr%%40ng-pass@%s" % (parts.username, parts.hostname
                                                                          + (":%d" % parts.port if parts.port else ""))))
        with mock.patch.dict(os.environ, {pgconn.ENV_VAR: wrong}):
            code, out, err = main("status")
        self.assertEqual(code, 1)
        self.assertIn("refused the login", err)
        for form in ("wr%40ng-pass", "wr@ng-pass"):
            self.assertNotIn(form, out + err)
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
