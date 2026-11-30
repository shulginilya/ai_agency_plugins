#!/usr/bin/env python3
"""Pause and resume against a pretend Docker, and what a paused memory says (#171)."""

from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

from helpers import PLUGIN
import memconfig
import memory
import setup_db
import store as store_module
import test_setup
import sys

sys.path.insert(0, str(PLUGIN / "scripts"))
import session_index  # noqa: E402

NAME, VOLUME = setup_db.CONTAINER, setup_db.VOLUME
CHANGING = ("run", "start", "stop", "rm", "exec", "update")


class Case(test_setup.SetupCase):
    def tool(self, env=None):
        self.lines = []
        return setup_db.Setup(env or self.env, run=self.machine.run, check=self.machine.check,
                              ensure_indexes=self.machine.ensure_indexes, count=lambda uri: 7,
                              port_free=lambda p: p not in self.machine.taken,
                              sleep=lambda s: None, log=self.lines.append)

    def ready(self):
        self.setup()
        self.machine.commands.clear()

    def verbs(self):
        found = [c[1] for c in self.machine.commands if c[0] == "docker"]
        self.machine.commands.clear()
        return found

    def kept(self):
        return (dict(self.machine.containers[NAME], running=None, restart=None), set(self.machine.volumes),
                memconfig.config_path(self.env).read_text(encoding="utf-8"))

    def restart(self):
        """The container's restart policy; setup creates it as unless-stopped."""
        return self.machine.containers[NAME].get("restart", "unless-stopped")

    @property
    def marker(self):
        return memconfig.paused_path(self.env)

    def said(self, *phrases):
        for phrase in phrases:
            self.assertIn(phrase, " ".join(self.lines))


class PauseTests(Case):
    def test_pause_stops_our_container_and_keeps_everything(self):
        self.ready()
        before = self.kept()
        self.assertTrue(self.tool().pause())
        self.assertFalse(self.machine.containers[NAME]["running"])
        self.assertEqual(self.verbs(), ["version", "container", "update", "stop"])
        self.assertEqual((self.kept(), self.restart()), (before, "no"))
        self.assertTrue(self.marker.exists())
        self.said("Memory is paused", "/memory:resume")

    def test_pausing_twice_changes_nothing(self):
        self.ready()
        self.tool().pause()
        self.verbs()
        self.assertFalse(self.tool().pause())
        self.assertEqual(self.verbs(), ["version", "container"])
        self.said("already paused", "Nothing changed")

    def test_a_database_stopped_by_hand_is_marked_paused(self):
        self.ready()
        self.machine.containers[NAME]["running"] = False
        self.assertTrue(self.tool().pause())
        self.assertEqual(self.verbs(), ["version", "container", "update"])
        self.assertEqual(self.restart(), "no")  # Docker must not bring it back by itself
        self.assertTrue(self.marker.exists())

    def test_a_stop_that_fails_does_not_say_paused(self):
        self.ready()
        run = self.machine.run
        self.machine.run = lambda cmd, **k: (1, "daemon busy") if cmd[1] == "stop" else run(cmd, **k)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().pause()
        self.assertIn("daemon busy", str(caught.exception))
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())

    def test_a_restart_policy_that_cannot_be_changed_stops_nothing(self):
        self.ready()
        run = self.machine.run
        self.machine.run = lambda cmd, **k: (1, "no permission") if cmd[1] == "update" else run(cmd, **k)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().pause()
        self.assertIn("no permission", str(caught.exception))
        self.assertTrue(self.machine.containers[NAME]["running"])
        self.assertFalse(self.marker.exists())


class ResumeTests(Case):
    def paused(self):
        self.ready()
        self.tool().pause()
        self.verbs()

    def test_resume_starts_it_and_counts_the_memories(self):
        self.paused()
        self.assertTrue(self.tool().resume())
        self.assertTrue(self.machine.containers[NAME]["running"])
        self.assertIn("start", self.verbs())
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())
        self.said("Memory is ready", "7 memories")

    def test_resuming_a_running_database_changes_nothing(self):
        self.ready()
        self.assertFalse(self.tool().resume())
        self.assertEqual(self.verbs(), ["version", "container"])
        self.said("already running", "Nothing changed")

    def test_a_database_started_by_hand_loses_the_paused_mark(self):
        self.paused()
        self.machine.containers[NAME]["running"] = True
        self.assertTrue(self.tool().resume())
        self.assertNotIn("start", self.verbs())
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())

    def failing(self, phrase):
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().resume()
        self.assertIn(phrase, str(caught.exception))
        self.assertTrue(self.marker.exists())
        self.assert_no_data_removed()

    def test_a_database_that_does_not_answer_says_why_and_stays_paused(self):
        self.paused()
        self.machine.check = lambda uri: "down"
        self.failing("no answer")

    def test_a_refused_login_says_so(self):
        self.paused()
        self.machine.users[VOLUME] = "another"
        self.failing("login refused")

    def test_a_taken_port_says_so(self):
        self.paused()
        self.machine.taken.add(setup_db.DEFAULT_PORT)
        self.failing("is taken")

    def test_setup_also_ends_the_pause(self):
        self.paused()
        self.setup()
        self.assertTrue(self.machine.containers[NAME]["running"])
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())


class RefusalTests(Case):
    def refused(self, phrase, env=None, may_inspect=True):
        for action in ("pause", "resume"):
            with self.subTest(action=action):
                with self.assertRaises(setup_db.SetupError) as caught:
                    getattr(self.tool(env), action)()
                self.assertIn(phrase, str(caught.exception))
                verbs = self.verbs()
                self.assertFalse(set(verbs) & set(CHANGING), verbs)
                if not may_inspect:
                    self.assertEqual(verbs, [])
        self.assertFalse(self.marker.exists())

    def test_before_setup(self):
        self.refused("run /memory:setup", may_inspect=False)

    def test_with_another_database_set(self):
        self.ready()
        self.refused(memconfig.ENV_URI, env=dict(self.env, AI_AGENCY_MEMORY_URI="mongodb://elsewhere/x"),
                     may_inspect=False)

    def test_a_container_setup_did_not_create(self):
        self.ready()
        self.machine.containers[NAME]["label"] = ""
        self.refused("did not create")
        self.assertTrue(self.machine.containers[NAME]["running"])

    def test_no_container(self):
        self.ready()
        del self.machine.containers[NAME]
        self.refused("there is no container")

    def test_docker_not_answering_or_missing(self):
        self.ready()
        self.machine.docker = "stopped"
        self.refused("Docker does not answer")
        self.machine.docker = "missing"
        self.refused("Docker is not installed")

    def test_a_broken_config(self):
        self.ready()
        memconfig.config_path(self.env).write_text("{", encoding="utf-8")
        self.refused("not valid JSON", may_inspect=False)


class Database:
    answers = False
    closed = 0

    def __init__(self, uri):
        pass

    def check(self):
        if not self.answers:
            raise store_module.Unavailable("the database does not answer")

    def count(self, visible):
        return self.check() or 0

    def recent(self, visible, limit):
        return self.check() or []

    def close(self):
        Database.closed += 1


class PausedMessageTests(Case):
    def setUp(self):
        super().setUp()
        self.ready()
        self.tool().pause()
        patcher = mock.patch.object(store_module, "MongoStore", Database)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(setattr, Database, "answers", False)
        self.project = memconfig.config_path(self.env).parent

    def test_the_session_message_names_resume(self):
        message = session_index.message(self.project, self.env)
        self.assertIn("memory is paused: run /memory:resume", message)

    def test_status_names_resume(self):
        err = io.StringIO()
        with mock.patch.dict("os.environ", self.env, clear=True), contextlib.redirect_stderr(err):
            code = memory.main(["--dir", str(self.project), "status"])
        self.assertEqual(code, 1)
        self.assertIn("memory is paused: run /memory:resume", err.getvalue())

    def test_a_database_that_answers_is_used_even_with_the_mark(self):
        Database.answers = True
        self.assertNotIn("paused", session_index.message(self.project, self.env))

    def test_without_the_mark_it_is_not_called_paused(self):
        self.marker.unlink()
        message = session_index.message(self.project, self.env)
        self.assertIn("does not answer", message)
        self.assertNotIn("paused", message)

    def test_another_database_ignores_the_mark(self):
        env = dict(self.env, AI_AGENCY_MEMORY_URI="mongodb://elsewhere/x")
        self.assertNotIn("paused", session_index.message(self.project, env))


class CommandLineTests(unittest.TestCase):
    def run_main(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = setup_db.main(list(args))
        return code, err.getvalue()

    def test_the_flags_run_pause_and_resume(self):
        for action in ("pause", "resume"):
            with self.subTest(action=action):
                with mock.patch.object(setup_db.Setup, action,
                                       side_effect=setup_db.SetupError("broken")) as called:
                    code, err = self.run_main("--" + action)
                self.assertEqual((code, called.call_count), (1, 1))
                self.assertIn("memory %s stopped: broken." % action, err)

    def test_the_flags_do_not_mix(self):
        for args in (("--pause", "--resume"), ("--pause", "--port", "1000")):
            with self.subTest(args=args):
                with self.assertRaises(SystemExit):
                    self.run_main(*args)


if __name__ == "__main__":
    unittest.main(verbosity=2)
