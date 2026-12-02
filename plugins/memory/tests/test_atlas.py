#!/usr/bin/env python3
"""A hosted (Atlas) database: how its string is taken, saved and kept out of output, and that Docker is left alone."""

from __future__ import annotations

import contextlib
import getpass
import io
import os
import stat
import sys
import unittest
import warnings
from unittest import mock

import helpers  # noqa: F401
import memconfig
import setup_db
from test_setup import SetupCase

PASSWORD = "Hq4" + "-made-up-" + "9zT"  # put together so no file holds a whole password
REAL = setup_db.Setup
URI = "mongodb+srv://captain:%s@cluster0.example.mongodb.net/?retryWrites=true" % PASSWORD


class AtlasCase(SetupCase):
    def tool(self, state="ok", env=None):
        self.lines = []
        self.created = []
        self.asked = []

        def indexes(uri):
            self.created.append(uri)
            return True

        def check(uri):
            self.asked.append(uri)
            return state

        return REAL(env or self.env, run=self.machine.run, check=check, ensure_indexes=indexes,
                              sleep=lambda s: None, log=self.lines.append)

    def hosted(self):
        self.tool().atlas(URI)
        self.machine.commands.clear()


class SavingTests(AtlasCase):
    def test_the_string_is_checked_indexed_and_saved(self):
        self.assertTrue(self.tool().atlas(URI))
        self.assertEqual(self.asked, [URI])
        self.assertEqual(self.created, [URI])
        config = memconfig.load(self.env)
        self.assertEqual((config["uri"], config["hosted"]), (URI, True))

    @unittest.skipIf(os.name == "nt", "no POSIX modes")
    def test_the_config_file_is_readable_by_its_owner_only(self):
        self.tool().atlas(URI)
        self.assertEqual(stat.S_IMODE(memconfig.config_path(self.env).stat().st_mode), 0o600)

    def test_the_password_is_in_no_output_and_no_command(self):
        self.tool().atlas(URI)
        self.assertNotIn(PASSWORD, "\n".join(self.lines))
        self.assertIn("hosted", "\n".join(self.lines))
        for cmd in self.machine.commands:
            self.assertNotIn(PASSWORD, " ".join(cmd))

    def test_a_pause_of_the_local_database_does_not_outlive_the_switch(self):
        self.setup()
        setup_db.Setup(self.env, run=self.machine.run, sleep=lambda s: None, log=lambda m: None).pause()
        self.assertTrue(memconfig.paused(self.env))
        self.tool().atlas(URI)
        self.assertFalse(memconfig.paused(self.env))

    def test_the_local_database_credentials_are_kept(self):
        self.setup()
        local = memconfig.load(self.env)
        self.tool().atlas(URI)
        self.assertEqual(memconfig.load(self.env)["local"], {"uri": local["uri"], "port": local["port"]})


class RefusalTests(AtlasCase):
    def refused(self, uri, state="ok", env=None):
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool(state, env).atlas(uri)
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertFalse(memconfig.config_path(self.env).exists())
        self.assertEqual(self.created, [])
        return str(caught.exception)

    def test_a_string_that_is_not_a_mongodb_one(self):
        self.refused("https://captain:%s@example.com/" % PASSWORD)

    def test_a_string_without_a_password(self):
        self.refused("mongodb+srv://cluster0.example.mongodb.net/")

    def test_a_refused_login(self):
        self.assertIn("refuses the login", self.refused(URI, "auth"))

    def test_a_database_that_does_not_answer(self):
        self.assertIn("does not answer", self.refused(URI, "down"))

    def test_a_failure_keeps_the_previous_config(self):
        self.setup()
        before = memconfig.load(self.env)
        with self.assertRaises(setup_db.SetupError):
            self.tool("auth").atlas(URI)
        self.assertEqual(memconfig.load(self.env), before)

    def test_the_environment_variable_would_win_so_it_is_refused(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="mongodb://u:pw-1@elsewhere:27017/db")
        self.assertIn(memconfig.ENV_URI, self.refused(URI, env=env))


class LeftAloneTests(AtlasCase):
    def test_pause_and_resume_do_not_touch_docker(self):
        self.hosted()
        for action in ("pause", "resume"):
            with self.subTest(action=action):
                with self.assertRaises(setup_db.SetupError) as caught:
                    getattr(self.tool(), action)()
                self.assertIn("hosted", str(caught.exception))
        self.assertFalse([c for c in self.machine.commands if c[0] == "docker"])
        self.assertFalse(memconfig.paused_path(self.env).exists())

    def test_setup_only_checks_the_login_and_the_indexes(self):
        self.hosted()
        before = memconfig.load(self.env)
        self.machine.docker = "missing"
        self.tool().run()
        self.assertFalse([c for c in self.machine.commands if c[0] == "docker"])
        self.assertEqual(self.asked, [URI])
        self.assertEqual(self.created, [URI])
        self.assertEqual(memconfig.load(self.env), before)

    def test_setup_stops_when_the_hosted_login_is_refused(self):
        self.hosted()
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool("auth").run()
        self.assertNotIn(PASSWORD, str(caught.exception))
        self.assertEqual(memconfig.load(self.env)["uri"], URI)


class PromptTests(AtlasCase):
    def main(self, tty=True, typed=URI):
        out, err = io.StringIO(), io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = tty
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(sys, "stdin", stdin), \
                mock.patch("getpass.getpass", return_value=typed) as ask, \
                mock.patch.object(setup_db, "Setup", side_effect=lambda env: self.tool(env=env)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup_db.main(["--atlas"])
        return code, out.getvalue() + err.getvalue(), ask

    def test_the_string_is_typed_at_a_hidden_prompt_and_saved(self):
        code, output, ask = self.main()
        self.assertEqual(code, 0, output)
        ask.assert_called_once()
        self.assertNotIn(PASSWORD, output)
        self.assertEqual(memconfig.load(self.env)["uri"], URI)

    def test_without_a_terminal_nothing_is_asked_or_saved(self):
        code, output, ask = self.main(tty=False)
        self.assertEqual(code, 1)
        ask.assert_not_called()
        self.assertIn("terminal", output)
        self.assertFalse(memconfig.config_path(self.env).exists())

    def test_a_terminal_that_cannot_hide_the_input_stops_before_anything_is_typed_in(self):
        out, err = io.StringIO(), io.StringIO()
        stdin = mock.Mock()
        stdin.isatty.return_value = True

        def echoing(prompt):
            warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning)
            return URI

        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(sys, "stdin", stdin), \
                mock.patch("getpass.getpass", side_effect=echoing), \
                mock.patch.object(setup_db, "Setup", side_effect=lambda env: self.tool(env=env)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup_db.main(["--atlas"])
        self.assertEqual(code, 1)
        self.assertNotIn(PASSWORD, out.getvalue() + err.getvalue())
        self.assertFalse(memconfig.config_path(self.env).exists())

    def test_a_bad_string_is_reported_without_it(self):
        code, output, _ = self.main(typed="https://captain:%s@example.com/" % PASSWORD)
        self.assertEqual(code, 1)
        self.assertNotIn(PASSWORD, output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
