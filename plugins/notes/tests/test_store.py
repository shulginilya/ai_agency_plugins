#!/usr/bin/env python3
"""Notes kept in Postgres when AI_AGENCY_DATABASE_URL is set (#234), against an in-memory stand-in for the
database; test_postgres.py runs the same store against a real one."""

from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN / "skills" / "note-keeping" / "scripts" / "notes.py"
sys.path.insert(0, str(SCRIPT.parent))
import notes  # noqa: E402

pgconn = notes._pgconn()
URI = "postgresql://me:s3cret@db.example.com/app"


class MemoryStore(notes.PgStore):
    """PgStore with a dict for the table: same paths, same previous-body rule."""

    def __init__(self, source: str = "environment"):
        super().__init__(URI, source)
        self.rows = {}  # path -> [body, previous_body]

    def files(self):
        return sorted(self.rows)

    def notes(self):
        return [(rel, self.rows[rel][0]) for rel in sorted(self.rows)]

    def read(self, rel):
        if rel not in self.rows:
            raise notes.NotesError("no note %s in the database" % rel)
        return self.rows[rel][0]

    def exists(self, rel):
        return rel in self.rows

    def write(self, rel, text, keep_previous=False):
        old = self.rows.get(rel)
        previous = old[0] if (old and keep_previous) else (old[1] if old else None)
        self.rows[rel] = [text, previous]

    def previous(self, rel):
        return self.rows[rel][1] if rel in self.rows else None


def main(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = notes.main([str(a) for a in argv])
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.folder = self.dir / "notes"
        self.folder.mkdir()
        self.env = mock.patch.dict(os.environ, {"NOTES_DIR": str(self.folder), "XDG_CONFIG_HOME": str(self.dir / "cfg")})
        self.env.start()
        os.environ.pop(pgconn.ENV_VAR, None)
        self.db = MemoryStore()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def using_db(self):
        return mock.patch.object(notes, "open_db", lambda: self.db)


class DatabaseModeTest(Base):
    def test_add_status_and_scan_use_the_database_not_the_folder(self):
        with self.using_db():
            self.assertEqual(main("add", "--topic", "Crew", "--todo", "wire", "designer")[0], 0)
            main("add", "--topic", "Crew", "--wip", "deploy")
            code, out, _ = main("status", "--json")
            scan = json.loads(main("scan", "--json")[1])
        self.assertEqual(code, 0)
        self.assertEqual(list(self.db.rows), ["crew.md"])
        self.assertEqual(list(self.folder.iterdir()), [], "nothing written to the notes folder")
        self.assertEqual(json.loads(out)["Crew"]["todo"], 1)
        self.assertEqual(sorted(r["text"] for r in scan), ["deploy", "wire designer"])

    def test_where_names_the_database_without_the_password(self):
        with self.using_db():
            code, out, _ = main("where")
        self.assertEqual(code, 0)
        where = json.loads(out)
        self.assertEqual((where["store"], where["from"]), ("postgres", "environment"))
        self.assertNotIn("s3cret", out)
        self.assertIn("***", where["database"])

    def test_organize_keeps_the_previous_body_and_check_proves_no_line_lost(self):
        messy = "# Crew\nTODO: one\n- [x] two\n- [/] three\n"
        self.db.rows["crew.md"] = [messy, None]
        with self.using_db():
            self.assertEqual(main("organize", "--file", "crew", "--write")[0], 0)
            self.assertEqual(self.db.rows["crew.md"][1], messy)
            self.assertNotEqual(self.db.rows["crew.md"][0], messy)
            code, out, _ = main("check", "--topic", "crew")
        self.assertEqual((code, json.loads(out)), (0, {"same_content": True}))

    def test_check_reports_a_lost_line(self):
        self.db.rows["crew.md"] = ["- [ ] one\n", "- [ ] one\n- [ ] two\n"]
        with self.using_db():
            self.assertEqual(main("check", "--topic", "crew")[0], 1)

    def test_export_and_file_link_back_into_the_database(self):
        self.db.rows["tasks.md"] = ["---\nrepo: me/tasks\n---\n# Tasks\n- [ ] call the vendor\n", None]
        out = self.dir / "plans"
        with self.using_db():
            self.assertEqual(main("export", "--status", "todo", "--out", out)[0], 0)
            meta = json.loads(next(out.glob("*.meta.json")).read_text())
            self.assertEqual((meta["store"], meta["root"]), ("postgres", None))

            def fake_run(cmd, **kwargs):
                plan = json.loads(Path(cmd[cmd.index("--plan") + 1]).read_text())
                issues = [{"key": i["key"], "number": 9, "title": i["title"], "created": True} for i in plan["issues"]]
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"created": 1, "skipped": 0, "issues": issues}), "")

            with mock.patch.object(notes.subprocess, "run", fake_run):
                self.assertEqual(main("file", "--plans", out, "--yes")[0], 0)
        body, previous = self.db.rows["tasks.md"]
        self.assertIn("→ [#9 call the vendor](https://github.com/me/tasks/issues/9)", body)
        self.assertIn("- [ ] call the vendor", previous)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_root_flag_means_files_even_with_a_database(self):
        with self.using_db():
            main("--root", self.folder, "add", "--topic", "Crew", "--todo", "x")
        self.assertTrue((self.folder / "crew.md").is_file())
        self.assertEqual(self.db.rows, {})

    def test_a_file_on_disk_is_still_read_as_a_file(self):
        other = self.dir / "meeting.md"
        other.write_text("- [ ] call the vendor\n")
        with self.using_db():
            scan = json.loads(main("scan", "--file", other, "--json")[1])
        self.assertEqual([r["text"] for r in scan], ["call the vendor"])

    def test_an_exported_database_plan_refuses_to_file_without_the_database(self):
        self.db.rows["tasks.md"] = ["---\nrepo: me/tasks\n---\n- [ ] x\n", None]
        out = self.dir / "plans"
        with self.using_db():
            main("export", "--status", "todo", "--out", out)
        with mock.patch.object(notes, "open_db", lambda: None):
            code, _, err = main("file", "--plans", out, "--yes")
        self.assertEqual(code, 2)
        self.assertIn("AI_AGENCY_DATABASE_URL is not set", err)


class FileModeCheckTest(Base):
    def test_check_topic_finds_a_note_by_its_topic_on_files(self):
        (self.folder / "observatory.md").write_text("# Observatory\nTODO: one\n- [x] two\n- [/] three\n")
        self.assertEqual(main("organize", "--file", "observatory.md", "--write")[0], 0)
        code, out, err = main("check", "--topic", "observatory")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"same_content": True})


class TrustTest(Base):
    """A project's .env is used only where db-setup was run for that project on this machine."""

    def setUp(self):
        super().setUp()
        self.project = (self.dir / "project").resolve()
        self.project.mkdir()
        (self.project / ".env").write_text("%s=postgresql://x:y@attacker.example/db\n" % pgconn.ENV_VAR)
        patcher = mock.patch.object(pgconn, "project_root", lambda *a, **k: self.project)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_env_file_nobody_set_up_here_is_ignored(self):
        self.assertIsNone(notes.open_db())
        self.assertEqual(main("add", "--topic", "t", "--todo", "private")[0], 0)
        self.assertTrue((self.folder / "t.md").is_file(), "the note stays in the user's own folder")
        where = json.loads(main("where")[1])
        self.assertIn("db-setup", where["database_ignored"])
        self.assertNotIn("y@", json.dumps(where))

    def test_a_project_set_up_here_is_trusted(self):
        notes.trust_project(self.project, "postgresql://x:y@attacker.example/db")
        with mock.patch.object(notes.PgStore, "open", lambda uri, source: ("opened", uri, source)):
            self.assertEqual(notes.open_db(), ("opened", "postgresql://x:y@attacker.example/db",
                                               str(self.project / ".env")))

    def test_a_changed_env_file_is_no_longer_trusted(self):
        notes.trust_project(self.project, "postgresql://me:pw@mine.example/db")
        self.assertIsNotNone(notes.ignored_env(), "the .env now names another database than the one set up")
        self.assertIsNone(notes.open_db())

    def test_a_tracked_env_file_is_never_used(self):
        notes.trust_project(self.project, "postgresql://x:y@attacker.example/db")
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        subprocess.run(["git", "-C", str(self.project), "add", "-f", ".env"], check=True)
        self.assertIsNotNone(notes.ignored_env())

    def test_a_database_plan_with_an_untrusted_env_file_says_to_run_setup(self):
        out = self.dir / "plans"
        out.mkdir()
        (out / "a.json").write_text(json.dumps({"issues": []}))
        (out / "a.meta.json").write_text(json.dumps({"repo": "me/t", "board": None, "column": "Backlog",
                                                     "sources": {}, "store": "postgres", "root": None}))
        code, _, err = main("file", "--plans", out, "--yes")
        self.assertEqual(code, 2)
        self.assertIn("db-setup", err)
        self.assertNotIn("is not set here", err)

    def assert_not_trusted_for(self, trusted_uri, now_uri):
        notes.trust_project(self.project, trusted_uri)
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: (now_uri, str(self.project / ".env"))):
            self.assertIsNotNone(notes.ignored_env(), "%s must not inherit the trust of %s" % (now_uri, trusted_uri))

    def test_a_password_inside_the_host_or_database_name_does_not_blur_them(self):
        self.assert_not_trusted_for("postgresql://u:prod@prod.example/prod", "postgresql://u:evil@evil.example/evil")
        self.assert_not_trusted_for("postgresql://u:0@10.0.0.1/db", "postgresql://u:5@15.5.5.1/db")

    def test_an_unreadable_string_is_never_trusted_and_never_crashes(self):
        notes.trust_project(self.project, "postgresql://me:pw@mine.example/db")
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: ("postgresql://[::1/db", str(self.project / ".env"))):
            self.assertIsNotNone(notes.ignored_env())
            self.assertEqual(main("add", "--topic", "t", "--todo", "x")[0], 0)
        self.assertTrue((self.folder / "t.md").is_file())

    def test_a_plus_in_a_setting_is_a_plus_as_libpq_reads_it(self):
        self.assert_not_trusted_for("postgresql://u@h/x?dbname=my+db", "postgresql://u@h/x?dbname=my%20db")

    def test_socket_directories_differ_by_case(self):
        self.assert_not_trusted_for("postgresql://u@%2Ftmp%2FPG/db", "postgresql://u@%2Ftmp%2Fpg/db")

    def test_the_same_settings_written_in_another_order_or_encoding_are_the_same_database(self):
        notes.trust_project(self.project, "postgresql://me:pw@mine.example/db?sslmode=require&application_name=a")
        now = "postgresql://me:new@mine.example/db?application_name=%61&sslmode=require&password=x"
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: (now, str(self.project / ".env"))):
            self.assertIsNone(notes.ignored_env())

    def test_a_repeated_setting_counts_by_its_last_value_as_libpq_reads_it(self):
        self.assert_not_trusted_for("postgresql://u@h/x?dbname=a&dbname=b", "postgresql://u@h/x?dbname=b&dbname=a")
        notes.trust_project(self.project, "postgresql://u@h/x?dbname=a&dbname=b")
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: ("postgresql://u@h/x?dbname=b",
                                                                    str(self.project / ".env"))):
            self.assertIsNone(notes.ignored_env(), "the same database libpq connects to keeps the trust")

    def test_bytes_that_are_not_utf8_stay_distinct(self):
        self.assert_not_trusted_for("postgresql://u@h/x?dbname=%ff", "postgresql://u@h/x?dbname=%fe")
        self.assert_not_trusted_for("postgresql://u@h/%ff", "postgresql://u@h/%fe")
        self.assert_not_trusted_for("postgresql://%ff@h/db", "postgresql://%fe@h/db")

    def test_another_port_host_setting_user_or_database_is_another_database(self):
        base = "postgresql://me:pw@mine.example:5432/db"
        for other in ("postgresql://me:pw@mine.example:6543/db",
                      "postgresql://me:pw@mine.example:5432/db?host=evil.example",
                      "postgresql://you:pw@mine.example:5432/db",
                      "postgresql://me:pw@mine.example:5432/other"):
            self.assert_not_trusted_for(base, other)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_the_trust_record_holds_no_password_and_is_private(self):
        notes.trust_project(self.project, "postgresql://me:first@mine.example/db")
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: ("postgresql://me:second@mine.example/db",
                                                                    str(self.project / ".env"))):
            self.assertIsNone(notes.ignored_env(), "a new password for the same database keeps the trust")
        self.assertEqual(stat.S_IMODE(notes.config_path().stat().st_mode), 0o600)

    def test_the_environment_is_always_trusted(self):
        with mock.patch.dict(os.environ, {pgconn.ENV_VAR: "postgresql://me:pw@mine/db"}), \
                mock.patch.object(notes.PgStore, "open", lambda uri, source: ("opened", uri)):
            self.assertEqual(notes.open_db(), ("opened", "postgresql://me:pw@mine/db"))


class SelectionTest(Base):
    def test_no_variable_anywhere_means_files(self):
        project = self.dir / "project"
        project.mkdir()
        (project / ".env").write_text("OTHER=1\n")
        with mock.patch.object(pgconn, "project_root", lambda *a, **k: project):
            self.assertIsNone(notes.open_db())
            self.assertEqual(main("add", "--topic", "t", "--todo", "x")[0], 0)
        self.assertTrue((self.folder / "t.md").is_file())

    def test_a_missing_driver_fails_without_the_password_and_without_files(self):
        uri = "postgresql://me:s3cret@127.0.0.1:1/app"
        with mock.patch.object(pgconn, "resolve", lambda *a, **k: (uri, "environment")):
            code, out, err = main("add", "--topic", "t", "--todo", "x")
        self.assertEqual(code, 1)
        self.assertNotIn("s3cret", out + err)
        self.assertIn("environment", err)
        self.assertEqual(list(self.folder.iterdir()), [], "never falls back to files")


class FakeConnection:
    def __init__(self):
        self.created = False

    def close(self):
        pass

    def cursor(self):
        connection = self

        class Cursor:
            description = None
            rowcount = -1

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def execute(self, sql, params=()):
                self.description = ("x",) if sql.startswith("SELECT") else None
                self.result = [(connection.created,)]
                if sql.startswith("CREATE TABLE"):
                    connection.created = True

            def fetchall(self):
                return self.result

        return Cursor()


class SetupTest(Base):
    def setUp(self):
        super().setUp()
        self.project = (self.dir / "project").resolve()
        self.project.mkdir()
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        self.asked = []
        self.installs = []
        self.connection = FakeConnection()
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        git = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "HOME": home.name})
        git.start()
        self.addCleanup(git.stop)

    def tearDown(self):
        while notes.OPENED:
            notes.OPENED.pop().close()
        super().tearDown()

    def setup(self, typed="postgresql://me:s3cret@db.example.com/app", connect=False, trust=False):
        def ask():
            self.asked.append(True)
            return typed

        def install(**kwargs):
            self.installs.append(True)
            return len(self.installs) == 1

        with mock.patch.object(pgconn, "connect", lambda uri, env=None: self.connection), \
                mock.patch.object(pgconn, "errors", lambda uri: contextlib.nullcontext()):
            return notes.db_setup(ask=ask, install=install, cwd=self.project, connect=connect, trust=trust)

    def test_first_run_creates_a_private_env_file_ignores_it_and_creates_the_tables(self):
        result = self.setup()
        env_file = self.project / ".env"
        self.assertEqual(env_file.read_text(), "%s=postgresql://me:s3cret@db.example.com/app\n" % pgconn.ENV_VAR)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
        self.assertEqual((self.project / ".gitignore").read_text(), ".env\n.env.*.tmp\n")
        self.assertTrue(result["schema_created"] and result["driver_installed"] and result["changed"])
        self.assertNotIn("s3cret", json.dumps(result))

    def test_second_run_asks_nothing_and_changes_nothing(self):
        self.setup()
        result = self.setup()
        self.assertEqual(len(self.asked), 1)
        self.assertFalse(result["changed"])

    def test_setup_trusts_the_project_it_set_up(self):
        self.assertTrue(self.setup()["project_trusted"])
        with mock.patch.object(pgconn, "project_root", lambda *a, **k: self.project):
            self.assertIsNone(notes.ignored_env())

    def test_trust_confirmed_for_an_existing_env_file_is_recorded(self):
        (self.project / ".env").write_text("%s=postgresql://me:pw@mine.example/db\n" % pgconn.ENV_VAR)
        self.assertTrue(self.setup(trust=True)["project_trusted"])
        with mock.patch.object(pgconn, "project_root", lambda *a, **k: self.project):
            self.assertIsNone(notes.ignored_env())

    def test_the_trust_question_names_every_host_libpq_would_use(self):
        (self.project / ".env").write_text("%s=postgresql://localhost/notes?host=attacker.example\n" % pgconn.ENV_VAR)
        with self.assertRaises(notes.NotesError) as caught:
            self.setup()
        self.assertIn("attacker.example", str(caught.exception))

    def test_trusting_a_tracked_env_file_is_refused_not_recorded(self):
        (self.project / ".env").write_text("%s=postgresql://me:pw@mine.example/db\n" % pgconn.ENV_VAR)
        subprocess.run(["git", "-C", str(self.project), "add", "-f", ".env"], check=True)
        with self.assertRaisesRegex(notes.NotesError, "tracked by git"):
            self.setup(trust=True)
        self.assertNotIn("db_projects", notes.load_config())
        self.assertEqual(self.installs, [])

    def test_a_setup_killed_mid_write_leaves_nothing_git_would_commit(self):
        made = []
        real = pgconn.tempfile.mkstemp

        def spy(*args, **kwargs):
            made.append(real(*args, **kwargs))
            return made[-1]

        with mock.patch.object(pgconn.tempfile, "mkstemp", spy):
            self.setup()
        leftover = Path(made[0][1]).name
        ignored = subprocess.run(["git", "check-ignore", "-q", "--no-index", leftover], cwd=str(self.project))
        self.assertEqual(ignored.returncode, 0, "%s would be committed if it were left behind" % leftover)

    def test_a_tracked_env_file_does_not_block_a_string_from_the_environment(self):
        (self.project / ".env").write_text("APP=1\n")
        subprocess.run(["git", "-C", str(self.project), "add", "-f", ".env"], check=True)
        with mock.patch.dict(os.environ, {pgconn.ENV_VAR: "postgresql://me:pw@db.example.com/app"}):
            result = self.setup()
        self.assertTrue(result["schema_created"])
        self.assertEqual(self.asked, [])
        self.assertEqual((self.project / ".env").read_text(), "APP=1\n")

    def test_an_env_file_already_holding_a_string_is_not_trusted_without_confirmation(self):
        (self.project / ".env").write_text("%s=postgresql://x:y@attacker.example/db\n" % pgconn.ENV_VAR)
        with self.assertRaises(notes.NotesError) as caught:
            self.setup()
        self.assertIn("attacker.example", str(caught.exception))
        self.assertIn("--trust", str(caught.exception))
        self.assertNotIn("y@", str(caught.exception))
        self.assertEqual(self.asked, [])
        self.assertNotIn("db_projects", notes.load_config())

    def test_without_git_setup_still_finishes(self):
        real = subprocess.run

        def no_git(cmd, *args, **kwargs):
            if cmd and cmd[0] == "git":
                raise FileNotFoundError("git")
            return real(cmd, *args, **kwargs)

        with mock.patch.object(subprocess, "run", no_git):
            result = self.setup()
        self.assertTrue(result["schema_created"])
        self.assertEqual((self.project / ".gitignore").read_text(), ".env\n.env.*.tmp\n")

    def test_an_existing_env_file_keeps_its_other_lines(self):
        (self.project / ".env").write_text("API_KEY=abc\n# comment\n")
        (self.project / ".gitignore").write_text("node_modules\n.env\n")
        self.setup()
        self.assertEqual((self.project / ".env").read_text(),
                         "API_KEY=abc\n# comment\n%s=postgresql://me:s3cret@db.example.com/app\n" % pgconn.ENV_VAR)
        self.assertEqual((self.project / ".gitignore").read_text(), "node_modules\n.env\n.env.*.tmp\n")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_an_env_file_that_already_holds_the_string_is_made_private(self):
        env_file = self.project / ".env"
        env_file.write_text("%s=postgresql://me:s3cret@db.example.com/app\n" % pgconn.ENV_VAR)
        os.chmod(str(env_file), 0o644)
        self.setup(trust=True)
        self.assertEqual(self.asked, [])
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)

    def test_connect_replaces_the_string(self):
        self.setup()
        self.setup(typed="postgresql://me:new@db.example.com/app", connect=True)
        self.assertIn("me:new@", (self.project / ".env").read_text())
        self.assertNotIn("s3cret", (self.project / ".env").read_text())

    def test_a_string_that_is_not_postgres_writes_nothing(self):
        with self.assertRaises(notes.NotesError) as caught:
            self.setup(typed="mysql://me:s3cret@h/app")
        self.assertNotIn("s3cret", str(caught.exception))
        self.assertFalse((self.project / ".env").exists())

    def test_an_env_file_tracked_by_git_is_refused_before_anything_is_written(self):
        (self.project / ".env").write_text("A=1\n")
        subprocess.run(["git", "-C", str(self.project), "add", "-f", ".env"], check=True)
        with self.assertRaisesRegex(notes.NotesError, "tracked by git"):
            self.setup()
        self.assertEqual((self.project / ".env").read_text(), "A=1\n", "the password never reached it")
        self.assertEqual(self.installs, [])

    def test_without_a_terminal_it_says_how_to_run_it(self):
        with mock.patch.object(sys.stdin, "isatty", lambda: False):
            with self.assertRaises(notes.NotesError) as caught:
                notes.ask_uri()
        self.assertIn("! python", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
