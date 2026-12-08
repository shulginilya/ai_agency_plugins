#!/usr/bin/env python3
"""Setup (#231): the driver in its own environment, the Neon string asked for at a hidden prompt, tested, saved
and kept out of every output; a string saved before is only checked; no Docker anywhere."""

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
OLD_LOCAL = {"uri": "mongodb://agent_memory:old-pw-1@127.0.0.1:27027/agent_memory?authSource=admin", "port": 27027}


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
        self.env = isolated_env(Path(self.tmp.name))
        self.machine = Machine()
        self.lines = []

    def tool(self, env=None):
        self.lines = []
        return REAL(env or self.env, run=self.machine.run, check=self.machine.check,
                              ensure_tables=self.machine.ensure_tables, log=self.lines.append)

    def setup(self, typed=NEON, connect=False, env=None):
        self.asked = []

        def ask():
            self.asked.append(True)
            return typed

        return self.tool(env).run(ask=ask, connect=connect)

    def fails(self, *phrases, **kwargs):
        before = memconfig.load(self.env)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup(**kwargs)
        for phrase in phrases:
            self.assertIn(phrase, str(caught.exception))
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertEqual(memconfig.load(self.env), before)  # nothing saved on a failure
        return str(caught.exception)

    def output(self):
        return "\n".join(self.lines)


class FreshTests(SetupCase):
    def test_a_fresh_setup_asks_tests_makes_the_tables_and_saves_the_string(self):
        self.assertTrue(self.setup())
        self.assertEqual(self.asked, [True])
        self.assertEqual(memconfig.load(self.env), {"uri": SAVED})
        self.assertEqual(self.machine.tables, {SAVED})
        self.assertEqual(self.machine.driver, setup_db.pinned_driver())
        self.assertIn("Restart the session", self.output())

    def test_the_config_file_is_readable_by_its_owner_only(self):
        self.setup()
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(memconfig.config_path(self.env).stat().st_mode), 0o600)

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
        self.assertEqual(memconfig.load(self.env), {"uri": SAVED})

    def test_running_again_makes_missing_tables(self):
        self.setup()
        self.machine.tables.clear()
        self.assertTrue(self.setup())
        self.assertIn("Created the tables", self.output())

    def test_connect_replaces_the_saved_string(self):
        self.setup()
        other = NEON.replace("calm-sea", "dry-lake")
        self.assertTrue(self.setup(typed=other, connect=True))
        self.assertEqual(memconfig.load(self.env)["uri"], other + "?sslmode=require&channel_binding=require")

    def test_a_leftover_pause_mark_is_removed(self):
        mark = memconfig.config_path(self.env).with_name("memory.paused")
        mark.parent.mkdir(parents=True)
        mark.write_text("paused\n", encoding="utf-8")
        self.setup()
        self.assertFalse(mark.exists())

    def test_no_docker_command_is_ever_run(self):
        memconfig.save(OLD_LOCAL, self.env)
        self.setup()
        self.assertFalse([c for c in self.machine.commands if c[0] == "docker"])


class OldMongoTests(SetupCase):
    def test_a_local_mongodb_config_is_kept_aside_and_never_used(self):
        memconfig.save(OLD_LOCAL, self.env)
        self.assertTrue(self.setup())
        self.assertEqual(self.asked, [True])
        saved = memconfig.load(self.env)
        self.assertEqual(saved, {"uri": SAVED, "mongo": OLD_LOCAL})

    def test_a_hosted_mongodb_config_is_kept_aside_whole(self):
        hosted = {"uri": "mongodb+srv://c:old-pw-2@cluster0.example.mongodb.net/", "hosted": True,
                  "local": OLD_LOCAL}
        memconfig.save(hosted, self.env)
        self.setup()
        self.assertEqual(memconfig.load(self.env)["mongo"], hosted)

    def test_the_old_config_survives_a_later_connect(self):
        memconfig.save(OLD_LOCAL, self.env)
        self.setup()
        self.setup(typed=NEON.replace("calm-sea", "dry-lake"), connect=True)
        self.assertEqual(memconfig.load(self.env)["mongo"], OLD_LOCAL)

    def test_the_old_password_is_in_no_output(self):
        memconfig.save(OLD_LOCAL, self.env)
        self.setup()
        self.assertNotIn("old-pw-1", self.output())


class RefusalTests(SetupCase):
    def test_a_mongodb_string(self):
        self.fails("Postgres", typed="mongodb+srv://captain:%s@cluster0.example.mongodb.net/" % PASSWORD)

    def test_a_string_that_is_not_a_connection_string(self):
        for typed in ("https://captain:%s@example.com/" % PASSWORD, PASSWORD, ""):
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
        memconfig.save(OLD_LOCAL, self.env)
        self.machine.state[SAVED] = "auth"
        self.fails("refused")
        self.assertEqual(memconfig.load(self.env), OLD_LOCAL)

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
        self.assertEqual(self.machine.tables, {"postgresql://ci:x@127.0.0.1:5432/postgres"})

    def test_a_mongodb_string_in_the_variable_is_refused(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="mongodb://u:p@127.0.0.1:27027/x")
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup(env=env)
        self.assertIn("Postgres", str(caught.exception))

    def test_connect_is_refused_while_the_variable_would_win(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="postgresql://ci:x@127.0.0.1:5432/postgres")
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup(env=env, connect=True)
        self.assertIn("unset it first", str(caught.exception))


class PromptTests(SetupCase):
    def main(self, argv=(), tty=True, typed=NEON, getpass_side_effect=None):
        out, err = io.StringIO(), io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = tty
        ask = mock.patch("getpass.getpass", return_value=typed, side_effect=getpass_side_effect)
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(sys, "stdin", stdin), \
                ask as asked, mock.patch.object(setup_db, "Setup", side_effect=lambda env: self.tool(env=env)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup_db.main(list(argv))
        return code, out.getvalue() + err.getvalue() + self.output(), asked

    def test_the_string_is_typed_at_a_hidden_prompt_and_saved(self):
        code, output, ask = self.main()
        self.assertEqual(code, 0, output)
        ask.assert_called_once()
        self.assertNotIn(PASSWORD, output)
        self.assertEqual(memconfig.load(self.env), {"uri": SAVED})

    def test_without_a_terminal_nothing_is_asked_and_the_user_is_told_how(self):
        code, output, ask = self.main(tty=False)
        self.assertEqual(code, 1)
        ask.assert_not_called()
        self.assertIn("! python", output)
        self.assertIn(str(Path(setup_db.__file__).resolve()), output)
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

    def test_a_bad_string_is_reported_without_it(self):
        code, output, _ = self.main(typed="https://captain:%s@example.com/" % PASSWORD)
        self.assertEqual(code, 1)
        self.assertNotIn(PASSWORD, output)

    def test_pause_and_resume_are_gone(self):
        for flag in ("--pause", "--resume", "--atlas", "--port"):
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

    def test_no_docker_or_mongodb_is_left_in_the_plugin_code(self):
        for path in list((PLUGIN / "skills").rglob("*.py")) + list((PLUGIN / "mcp").rglob("*.py")) \
                + list((PLUGIN / "scripts").rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("docker", text.lower())
                self.assertNotIn("pymongo", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
