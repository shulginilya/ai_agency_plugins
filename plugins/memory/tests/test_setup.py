#!/usr/bin/env python3
"""Setup (#231): the driver in its own environment, the Neon string asked for at a hidden prompt, tested, saved
and kept out of every output; a string saved before is only checked."""

from __future__ import annotations

import contextlib
import getpass
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

from helpers import PLUGIN, isolated_env
import memconfig
import setup_db
import store as store_module

PASSWORD = "Hq4" + "-made-up-" + "9zT"  # put together so no file holds a whole password
NEON = "postgresql://captain:%s@ep-calm-sea-123-pooler.eu-central-1.aws.neon.tech/neondb" % PASSWORD
SAVED = NEON + "?sslmode=require&channel_binding=require"
REAL = setup_db.Setup  # PromptTests patch the module's name; the tool is always the real class
OTHER = {"uri": "mysql://someone:old-pw-1@127.0.0.1:3306/db", "port": 3306}  # a config holding no Postgres string


class Machine:
    """Python and the database as setup sees them."""

    def __init__(self):
        self.driver = None
        self.can_venv = True
        self.state = {}  # uri -> "ok" | "auth" | a message; a uri not named here is "ok"
        self.tables_error = None  # what making the tables raises, when it fails
        self.tables = set()
        self.commands = []

    def run(self, cmd, input=None, timeout=None):
        self.commands.append(list(cmd))
        if cmd[1:3] == ["-m", "venv"]:
            if not self.can_venv:
                return 1, "The virtual environment was not created successfully because ensurepip is not available."
            python = memconfig.python_in(Path(cmd[-1]))
            python.parent.mkdir(parents=True, exist_ok=True)
            python.write_text("", encoding="utf-8")
            self.driver = None
            return 0, ""
        if cmd[1] == "-c":
            return (0, self.driver) if self.driver else (1, "ModuleNotFoundError")
        if cmd[1:4] == ["-m", "pip", "install"]:
            self.driver = setup_db.pinned_driver()
            return 0, "installed"
        raise AssertionError("unexpected command %r" % cmd)

    def check(self, uri):
        return self.state.get(uri, "ok")

    def ensure_tables(self, uri):
        if self.tables_error:
            raise self.tables_error
        new = uri not in self.tables
        self.tables.add(uri)
        return new


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "ai_agency_plugins"
        self.repo.mkdir()
        self.env = isolated_env(Path(self.tmp.name), AI_AGENCY_PLUGINS_DIR=str(self.repo))
        self.machine = Machine()
        self.lines = []

    def tool(self, env=None):
        self.lines = []
        return REAL(env or self.env, run=self.machine.run, check=self.machine.check,
                    ensure_tables=self.machine.ensure_tables, log=self.lines.append)

    def saved(self):
        """The string setup saved in the ai_agency_plugins root's .env (#259), None when there is none."""
        return memconfig.envfile.read(self.env).get(memconfig.ENV_URI)

    def env_text(self):
        path = self.repo / ".env"
        return path.read_bytes() if path.exists() else None

    def setup(self, typed=NEON, connect=False, env=None):
        self.asked = []

        def ask():
            self.asked.append(True)
            return typed

        return self.tool(env).run(ask=ask, connect=connect)

    def fails(self, *phrases, **kwargs):
        before = memconfig.load(self.env), self.env_text()
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup(**kwargs)
        for phrase in phrases:
            self.assertIn(phrase, str(caught.exception))
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertEqual((memconfig.load(self.env), self.env_text()), before)  # nothing saved on a failure
        return str(caught.exception)

    def output(self):
        return "\n".join(self.lines)


class FreshTests(SetupCase):
    def test_a_fresh_setup_asks_tests_makes_the_tables_and_saves_the_string(self):
        self.assertTrue(self.setup())
        self.assertEqual(self.asked, [True])
        self.assertEqual(self.saved(), SAVED)
        self.assertFalse(memconfig.config_path(self.env).exists())  # #259: .env is the one place it is saved
        self.assertEqual((self.repo / ".gitignore").read_text(encoding="utf-8"), ".env\n")
        example = (self.repo / ".env.example").read_text(encoding="utf-8")
        self.assertEqual(example, "AI_AGENCY_MEMORY_URI=\n")
        self.assertIn(str(self.repo / ".env"), self.output())
        self.assertEqual(self.machine.tables, {SAVED})
        self.assertEqual(self.machine.driver, setup_db.pinned_driver())
        self.assertIn("Restart the session", self.output())

    def test_the_env_file_is_readable_by_its_owner_only(self):
        self.setup()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE((self.repo / ".env").stat().st_mode), 0o600)

    def test_the_string_reaches_no_file_but_env(self):
        self.setup()
        for name in (".gitignore", ".env.example"):
            self.assertNotIn(PASSWORD, (self.repo / name).read_text(encoding="utf-8"))

    def test_every_other_line_of_an_existing_env_file_is_kept(self):
        before = "# app\nPORT=3000\nAI_AGENCY_MEMORY_URI=postgresql://old:x@ep-old.neon.tech/db\nexport KEY='v'\n"
        (self.repo / ".env").write_text(before, encoding="utf-8")
        self.assertTrue(self.setup(connect=True))
        self.assertEqual((self.repo / ".env").read_text(encoding="utf-8"),
                         before.replace("postgresql://old:x@ep-old.neon.tech/db", SAVED))

    def test_the_password_is_in_no_output_and_no_command(self):
        self.setup()
        self.assertNotIn(PASSWORD, self.output())
        for cmd in self.machine.commands:
            self.assertNotIn(PASSWORD, " ".join(cmd))

    def test_running_again_only_checks_and_says_nothing_changed(self):
        self.setup()
        self.assertFalse(self.setup(typed="unused"))
        self.assertEqual(self.asked, [])
        self.assertIn("Nothing changed", self.output())
        self.assertEqual(self.saved(), SAVED)

    def test_running_again_makes_missing_tables(self):
        self.setup()
        self.machine.tables.clear()
        self.assertTrue(self.setup())
        self.assertIn("Created the tables", self.output())

    def test_connect_replaces_the_saved_string(self):
        self.setup()
        other = NEON.replace("calm-sea", "dry-lake")
        self.assertTrue(self.setup(typed=other, connect=True))
        self.assertEqual(self.saved(), other + "?sslmode=require&channel_binding=require")



class OtherConfigTests(SetupCase):
    def test_a_saved_string_that_is_not_a_postgres_one_is_asked_again(self):
        memconfig.save(OTHER, self.env)
        self.assertTrue(self.setup())
        self.assertEqual(self.asked, [True])
        self.assertEqual(self.saved(), SAVED)
        self.assertEqual(memconfig.load(self.env), OTHER)  # the old file is left as it was
        self.assertNotIn("old-pw-1", self.output())

    def test_a_string_saved_by_an_earlier_version_is_still_checked_and_left_where_it_is(self):
        memconfig.save({"uri": SAVED}, self.env)
        self.setup(typed="unused")  # the first run also installs the driver
        self.assertEqual(self.asked, [])
        self.assertEqual(self.machine.tables, {SAVED})
        self.assertIsNone(self.env_text())
        self.assertIn("--connect", self.output())  # says how to move it into .env

    def test_the_env_file_wins_over_the_environment_and_the_saved_config(self):
        memconfig.save({"uri": "postgresql://c:pw@ep-c.neon.tech/db"}, self.env)
        (self.repo / ".env").write_text("AI_AGENCY_MEMORY_URI=%s\n" % SAVED, encoding="utf-8")
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://ci:x@127.0.0.1:5432/postgres")
        self.assertTrue(self.setup(env=env, typed="unused"))
        self.assertEqual(self.asked, [])
        self.assertEqual(self.machine.tables, {SAVED})
        self.assertIn(str(self.repo / ".env"), self.output())


class PauseTests(SetupCase):
    def test_pause_marks_memory_paused_and_resume_clears_it(self):
        self.setup()
        self.assertTrue(self.tool().pause())
        self.assertTrue(memconfig.paused(self.env))
        self.assertIn("paused", " ".join(self.lines))
        self.assertIn("kept", " ".join(self.lines))
        self.assertTrue(self.tool().resume())
        self.assertFalse(memconfig.paused(self.env))

    def test_pausing_twice_or_resuming_when_not_paused_changes_nothing(self):
        self.assertFalse(self.tool().resume())
        self.assertIn("not paused", " ".join(self.lines))
        self.assertTrue(self.tool().pause())
        self.assertFalse(self.tool().pause())
        self.assertIn("already paused", " ".join(self.lines))

    def test_pause_touches_neither_the_config_nor_the_database(self):
        self.setup()
        saved = self.env_text()
        self.machine.tables.clear()
        self.tool().pause()
        self.tool().resume()
        self.assertEqual(self.env_text(), saved)
        self.assertEqual(self.machine.tables, set())

    def test_pause_needs_no_saved_string(self):
        self.assertTrue(self.tool().pause())
        self.assertTrue(memconfig.paused(self.env))

    def test_pause_holds_even_when_the_database_is_given_in_the_environment(self):
        self.tool().pause()
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://ci:x@127.0.0.1:5432/postgres")
        self.assertTrue(memconfig.paused(env))

    def test_setup_leaves_a_pause_in_place_and_says_so(self):
        self.tool().pause()
        self.setup()
        self.assertTrue(memconfig.paused(self.env))
        self.assertIn("/memory:resume", " ".join(self.lines))

    def test_a_mark_that_cannot_be_written_is_reported(self):
        with mock.patch.object(Path, "write_text", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(setup_db.SetupError) as caught:
                self.tool().pause()
        self.assertIn("Permission denied", str(caught.exception))

    def test_the_command_line_takes_pause_or_resume_and_never_both(self):
        for flag in ("--pause", "--resume"):
            with self.subTest(flag=flag), mock.patch.dict(os.environ, self.env), \
                    mock.patch.object(setup_db, "Setup") as fake:
                fake.return_value.pause.return_value = fake.return_value.resume.return_value = True
                self.assertEqual(setup_db.main([flag]), 0)
        with mock.patch.dict(os.environ, self.env), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            setup_db.main(["--pause", "--resume"])


class RefusalTests(SetupCase):
    def test_a_string_that_is_not_a_connection_string(self):
        for typed in ("https://captain:%s@example.com/" % PASSWORD, "mysql://captain:%s@db/x" % PASSWORD,
                      PASSWORD, ""):
            with self.subTest(typed=typed[:8]):
                self.fails("Postgres", typed=typed)

    def test_a_string_without_a_host_or_a_password(self):
        for typed in ("postgresql:///neondb", "postgresql://captain@ep-x.neon.tech/neondb"):
            with self.subTest(typed=typed):
                self.fails("user and password", typed=typed)

    def test_a_refused_login(self):
        self.machine.state[SAVED] = "auth"
        self.fails("refused the login")

    def test_a_database_that_does_not_answer(self):
        self.machine.state[SAVED] = "the database does not answer"
        self.fails("does not answer")

    def test_a_failure_keeps_the_previous_config(self):
        memconfig.save(OTHER, self.env)
        self.machine.state[SAVED] = "auth"
        self.fails("refused")
        self.assertEqual(memconfig.load(self.env), OTHER)

    def test_a_saved_string_whose_login_is_now_refused(self):
        self.setup()
        self.machine.state[SAVED] = "auth"
        self.fails("refused the login", "--connect")

    def test_tables_that_cannot_be_made(self):
        self.machine.tables_error = store_module.Unavailable("the database returned error 42501")
        self.fails("could not create the tables", "42501")

    def test_another_setup_holding_the_lock(self):
        holder = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; sys.path[:0] = %r; import setup_db, memconfig, os; "
             "ctx = setup_db.exclusive(memconfig.lock_path(dict(os.environ))); ctx.__enter__(); print('held', "
             "flush=True); time.sleep(30)" % [str(Path(setup_db.__file__).parent)]],
            env=dict(os.environ, **self.env), stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        self.fails("another memory setup is running")
        self.assertEqual(self.asked, [])

    def test_a_lock_that_cannot_be_opened(self):
        lock = memconfig.lock_path(self.env)
        lock.mkdir(parents=True)
        self.fails("could not open %s" % lock)

    def test_python_that_cannot_make_an_environment(self):
        self.machine.can_venv = False
        self.fails("python3-venv")
        self.assertEqual(self.asked, [])

    def test_a_corrupt_config(self):
        path = memconfig.config_path(self.env)
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup()
        self.assertIn("Nothing was deleted", str(caught.exception))
        self.assertEqual(path.read_text(encoding="utf-8"), "{")


class EnvironmentVariableTests(SetupCase):
    def test_the_database_in_the_variable_is_checked_and_nothing_is_asked_or_saved(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://ci:x@127.0.0.1:5432/postgres")
        self.assertTrue(self.setup(env=env))
        self.assertEqual(self.asked, [])
        self.assertEqual(memconfig.load(self.env), {})
        self.assertIsNone(self.env_text())
        self.assertEqual(self.machine.tables, {"postgresql://ci:x@127.0.0.1:5432/postgres"})

    def test_a_string_in_the_variable_that_is_not_a_postgres_one_is_refused(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="mysql://u:p@127.0.0.1:3306/x")
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup(env=env)
        self.assertIn("Postgres", str(caught.exception))

    def test_connect_with_the_variable_set_saves_to_the_env_file_which_then_wins(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://ci:x@127.0.0.1:5432/postgres")
        self.assertTrue(self.setup(env=env, connect=True))
        self.assertEqual(self.asked, [True])
        self.assertEqual(self.saved(), SAVED)
        self.assertEqual(memconfig.uri(env), SAVED)


class RootTests(SetupCase):
    """#259: the string goes to the ai_agency_plugins root's .env, never to the project Claude is working in."""

    def test_the_working_project_gets_no_env_files(self):
        project = Path(self.tmp.name) / "project"
        project.mkdir()
        subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True)
        self.assertTrue(self.setup(env=dict(self.env, CLAUDE_PROJECT_DIR=str(project))))
        self.assertEqual(sorted(p.name for p in project.iterdir()), [".git"])
        self.assertEqual(self.saved(), SAVED)

    def test_with_no_plugins_repo_known_the_string_is_saved_in_the_config_file(self):
        env = {k: v for k, v in self.env.items() if k != "AI_AGENCY_PLUGINS_DIR"}
        self.assertTrue(self.setup(env=env))
        self.assertEqual(memconfig.load(env), {"uri": SAVED})
        self.assertIsNone(self.env_text())
        self.assertEqual(memconfig.uri(env), SAVED)
        self.assertIn(str(memconfig.config_path(env)), self.output())
        self.assertNotIn(PASSWORD, self.output())


class PromptTests(SetupCase):
    def main(self, argv=(), tty=True, typed=NEON, getpass_side_effect=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = tty
        ask = mock.patch("getpass.getpass", return_value=typed, side_effect=getpass_side_effect)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(sys, "stdin", stdin), \
                ask as asked, mock.patch.object(setup_db, "Setup", side_effect=lambda env, **given: self.tool(env=env)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup_db.main(list(argv))
        return code, out.getvalue() + err.getvalue() + self.output(), asked

    def test_the_string_is_typed_at_a_hidden_prompt_and_saved(self):
        code, output, ask = self.main()
        self.assertEqual(code, 0, output)
        ask.assert_called_once()
        self.assertNotIn(PASSWORD, output)
        self.assertEqual(self.saved(), SAVED)

    def test_without_a_terminal_nothing_is_asked_and_the_user_is_told_how(self):
        code, output, ask = self.main(tty=False)
        self.assertEqual(code, 1)
        ask.assert_not_called()
        self.assertIn("! python", output)
        self.assertIn(str(Path(setup_db.__file__).resolve()), output)
        self.assertIn("own terminal", output)
        self.assertIn("outside Claude Code", output)  # #242: `!` may have no terminal, so a separate one is named
        self.assertNotIn("settings.json", output)  # #242: the only route is the user's own terminal
        self.assertIn('--plugins-dir "%s"' % self.repo, output)  # #259: a terminal elsewhere saves to this .env
        self.assertFalse(memconfig.config_path(self.env).exists())
        self.assertIsNone(self.env_text())

    def test_a_plugins_dir_that_does_not_exist_stops_and_saves_nothing(self):
        missing = Path(self.tmp.name) / "missing"
        code, output, ask = self.main(["--plugins-dir", str(missing)])
        self.assertEqual(code, 1)
        ask.assert_not_called()
        self.assertIn(str(missing), output)
        self.assertFalse(memconfig.config_path(self.env).exists())

    def test_without_a_terminal_a_saved_string_is_still_checked(self):
        memconfig.save({"uri": SAVED}, self.env)
        code, output, ask = self.main(tty=False)
        self.assertEqual(code, 0, output)
        ask.assert_not_called()

    def test_a_terminal_that_cannot_hide_the_input_stops_before_anything_is_typed_in(self):
        def echoing(prompt):
            warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)
            return NEON

        code, output, _ = self.main(getpass_side_effect=echoing)
        self.assertEqual(code, 1)
        self.assertNotIn(PASSWORD, output)
        self.assertFalse(memconfig.config_path(self.env).exists())
        self.assertIsNone(self.env_text())

    def test_a_bad_string_is_reported_without_it(self):
        code, output, _ = self.main(typed="https://captain:%s@example.com/" % PASSWORD)
        self.assertEqual(code, 1)
        self.assertNotIn(PASSWORD, output)

    def test_the_old_docker_and_atlas_flags_are_gone(self):
        for flag in ("--atlas", "--port"):
            with self.subTest(flag=flag), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    setup_db.main([flag])


class RealCheckTests(unittest.TestCase):
    def test_a_database_that_does_not_answer_is_reported_as_such(self):
        try:
            import psycopg  # noqa: F401
        except ImportError:
            self.skipTest("psycopg is not installed")
        state = setup_db.check_database("postgresql://u:%s@127.0.0.1:1/x" % PASSWORD)
        self.assertIn("does not answer", state)
        self.assertNotIn(PASSWORD, state)


class RunCommandTests(unittest.TestCase):
    def run_python(self, status):
        code = "import sys; sys.stderr.write('WARNING: bad config\\n'); print('true|1|1'); sys.exit(%d)" % status
        return setup_db.run_command([sys.executable, "-c", code])

    def test_a_warning_on_stderr_is_not_part_of_a_successful_answer(self):
        self.assertEqual(self.run_python(0), (0, "true|1|1"))

    def test_a_failure_keeps_what_stderr_said(self):
        code, out = self.run_python(3)
        self.assertEqual(code, 3)
        self.assertIn("WARNING: bad config", out)


class PinTests(unittest.TestCase):
    def test_the_driver_is_pinned_and_nothing_else_is_installed(self):
        self.assertRegex(setup_db.pinned_driver(), r"^\d+\.\d+\.\d+$")
        lines = [line for line in setup_db.REQUIREMENTS.read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.startswith("#")]
        self.assertEqual(lines, ["psycopg[binary]==" + setup_db.pinned_driver()])


if __name__ == "__main__":
    unittest.main(verbosity=2)
