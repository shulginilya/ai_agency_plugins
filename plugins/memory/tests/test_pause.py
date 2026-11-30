#!/usr/bin/env python3
"""Pause and resume against a pretend Docker, and what a paused memory says (#171)."""

from __future__ import annotations

import contextlib
import io
import subprocess
import unittest
from unittest import mock

from helpers import PLUGIN, SCRIPTS
import memconfig
import memory
import setup_db
import store as store_module
import test_setup
import sys

sys.path.insert(0, str(PLUGIN / "scripts"))
import session_index  # noqa: E402

NAME, VOLUME = setup_db.CONTAINER, setup_db.VOLUME
CHANGING = ("run", "start", "stop", "unpause", "network", "rm", "exec", "update")


class Case(test_setup.SetupCase):
    driver = True

    def tool(self, env=None):
        self.lines = []
        return setup_db.Setup(env or self.env, run=self.machine.run, check=self.machine.check,
                              ensure_indexes=self.machine.ensure_indexes, count=lambda uri: 7,
                              port_free=lambda p: p not in self.machine.taken,
                              driver=lambda: self.driver, sleep=lambda s: None, log=self.lines.append)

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

    def break_docker(self, broken):
        """Docker fails every command `broken(verb, command)` picks, saying what it returns."""
        run = self.machine.run

        def failing(cmd, **kwargs):
            why = broken(cmd[1], cmd)
            return (1, why) if why else run(cmd, **kwargs)
        self.machine.run = failing
        self.addCleanup(setattr, self.machine, "run", run)
        return lambda: setattr(self.machine, "run", run)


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

    def test_a_running_database_that_still_has_the_mark_is_stopped(self):
        self.ready()
        self.tool().pause()
        self.machine.containers[NAME]["running"] = True  # started by hand, which leaves the restart off
        self.verbs()
        self.assertTrue(self.tool().pause())
        self.assertIn("stop", self.verbs())
        self.assertFalse(self.machine.containers[NAME]["running"])

    def test_a_pause_cut_off_before_the_restart_was_turned_off_is_finished_by_the_next(self):
        self.ready()
        self.machine.containers[NAME]["running"] = False
        self.marker.write_text("paused\n", encoding="utf-8")
        self.assertTrue(self.tool().pause())
        self.assertEqual(self.restart(), "no")

    def test_an_empty_restart_policy_counts_as_off(self):
        self.ready()
        self.machine.containers[NAME].update(running=False, restart="")
        self.marker.write_text("paused\n", encoding="utf-8")
        self.assertFalse(self.tool().pause())
        self.said("already paused")
        self.marker.unlink()
        self.machine.containers[NAME].update(running=True)
        self.assertTrue(self.tool().resume())
        self.assertEqual(self.restart(), "unless-stopped")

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

    def stop_ends_with(self, code, stops):
        """`docker stop` returns this exit status, having stopped the container or not."""
        run = self.machine.run

        def failing(cmd, **kwargs):
            if cmd[1] != "stop":
                return run(cmd, **kwargs)
            if stops:
                run(cmd, **kwargs)
            return code, "timed out after 120 s" if code == 124 else "unexpected EOF"
        self.machine.run = failing
        self.addCleanup(setattr, self.machine, "run", run)
        return lambda: setattr(self.machine, "run", run)

    def test_a_stop_that_reports_failure_but_stopped_the_database_is_a_pause(self):
        for code in (124, 1):
            with self.subTest(code=code):
                self.ready()
                repair = self.stop_ends_with(code, stops=True)
                self.assertTrue(self.tool().pause())
                self.assertEqual((self.restart(), self.marker.exists()), ("no", True))
                self.said("Memory is paused")
                repair()

    def test_a_stop_that_has_not_finished_keeps_the_mark(self):
        self.ready()
        self.stop_ends_with(124, stops=False)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().pause()
        for phrase in ("timed out after 120 s", "may still stop", "/memory:resume"):
            self.assertIn(phrase, str(caught.exception))
        self.assertEqual((self.restart(), self.marker.exists()), ("unless-stopped", True))

    def test_a_stop_that_has_not_finished_keeps_the_mark_when_docker_stops_answering(self):
        self.ready()
        run = self.machine.run
        asked = []

        def hung(cmd, **kwargs):
            if cmd[1] == "stop":
                asked.append(cmd)
            return (124, "timed out") if asked else run(cmd, **kwargs)
        self.machine.run = hung
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().pause()
        self.assertIn("may still stop", str(caught.exception))
        self.assertTrue(self.marker.exists())

    def test_the_mark_is_there_before_the_database_stops(self):
        self.ready()
        marked = []
        self.break_docker(lambda verb, cmd: marked.append(self.marker.exists()) if verb == "stop" else None)
        self.tool().pause()
        self.assertEqual(marked, [True])  # a pause cut off after the stop is still a pause

    def test_a_failed_stop_leaves_automatic_restart_as_it_was(self):
        for policy, marked in (("unless-stopped", False), ("always", False), ("no", True), ("", True)):
            with self.subTest(policy=policy):
                self.ready()
                self.machine.containers[NAME]["restart"] = policy
                if marked:
                    self.marker.write_text("paused\n", encoding="utf-8")
                repair = self.break_docker(lambda verb, cmd: "daemon busy" if verb == "stop" else None)
                with self.assertRaises(setup_db.SetupError):
                    self.tool().pause()
                self.assertEqual((self.restart(), self.marker.exists()), (policy or "no", marked))
                repair()

    def half_paused(self):
        """The stop fails, and then so does putting the restart policy back."""
        self.ready()
        updates = []

        def broken(verb, cmd):
            if verb == "stop":
                return "daemon busy"
            if verb == "update":
                updates.append(cmd)
                return "docker went away" if len(updates) > 1 else None
        repair = self.break_docker(broken)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().pause()
        repair()
        self.assertEqual((self.restart(), self.marker.exists()), ("no", False))
        self.verbs()
        return str(caught.exception)

    def test_a_pause_that_cannot_undo_itself_keeps_its_own_error(self):
        error = self.half_paused()
        for phrase in ("could not stop the container: daemon busy", "docker went away", "/memory:resume"):
            self.assertIn(phrase, error)

    def test_resume_repairs_the_restart_policy(self):
        self.half_paused()
        self.assertTrue(self.tool().resume())
        self.assertEqual(self.restart(), "unless-stopped")
        self.said("automatic restart back on", "Memory is ready")

    def test_setup_repairs_the_restart_policy(self):
        self.half_paused()
        self.assertTrue(self.setup())
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertIn("automatic restart back on", " ".join(self.lines))
        self.assertFalse(self.setup())

    def test_a_mark_that_cannot_be_written_changes_nothing(self):
        self.ready()
        nowhere = self.marker.parent / "missing" / self.marker.name
        with mock.patch.object(memconfig, "paused_path", return_value=nowhere):
            with self.assertRaises(setup_db.SetupError) as caught:
                self.tool().pause()
        self.assertIn("could not write %s" % nowhere, str(caught.exception))
        self.assertEqual(self.verbs(), ["version", "container"])
        self.assertTrue(self.machine.containers[NAME]["running"])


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

    def test_the_mark_alone_is_enough_for_resume_to_end_a_pause(self):
        self.ready()
        self.marker.write_text("paused\n", encoding="utf-8")  # cut off before the restart was turned off
        self.assertTrue(self.tool().resume())
        self.assertFalse(self.marker.exists())

    def test_a_database_started_by_hand_loses_the_paused_mark(self):
        self.paused()
        self.machine.containers[NAME]["running"] = True
        self.assertTrue(self.tool().resume())
        self.assertNotIn("start", self.verbs())
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())

    def failing(self, *phrases):
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().resume()
        for phrase in phrases:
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

    def test_a_taken_port_says_so_and_how_to_choose_another(self):
        self.paused()
        self.machine.taken.add(setup_db.DEFAULT_PORT)
        self.failing("port 27027 is taken", "/memory:setup --port N")

    def test_without_the_driver_nothing_is_started(self):
        self.paused()
        self.driver = False
        for running in (False, True):
            with self.subTest(running=running):
                self.machine.containers[NAME]["running"] = running
                self.failing("driver is not installed", "run /memory:setup")
                self.assertEqual(self.verbs(), ["version", "container"])

    def test_a_frozen_container_is_unfrozen(self):
        for was_paused in (True, False):
            with self.subTest(was_paused=was_paused):
                self.ready()
                if was_paused:
                    self.marker.write_text("paused\n", encoding="utf-8")
                self.machine.containers[NAME]["frozen"] = True
                self.assertTrue(self.tool().resume())
                self.assertNotIn("frozen", self.machine.containers[NAME])
                self.assertFalse(self.marker.exists())
                self.assertNotIn("start", self.verbs())
                self.said("Unfroze", "Memory is ready")

    def test_a_container_that_cannot_be_unfrozen_says_what_to_run(self):
        self.paused()
        self.machine.containers[NAME].update(running=True, frozen=True)
        run = self.machine.run
        self.machine.run = lambda cmd, **k: (1, "cannot unpause") if cmd[1] == "unpause" else run(cmd, **k)
        self.failing("frozen", "cannot unpause", "`docker unpause %s`" % NAME)

    def test_a_running_database_with_a_refused_login_is_not_called_running(self):
        self.ready()
        self.machine.users[VOLUME] = "another"
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().resume()
        self.assertIn("login refused", str(caught.exception))

    def test_resume_waits_for_the_database_to_start(self):
        self.paused()
        self.break_docker(lambda verb, cmd: "not yet" if verb == "exec" else None)
        self.failing("MongoDB did not start")

    def test_memories_that_cannot_be_counted_are_reported(self):
        self.paused()
        tool = self.tool()
        tool.count = mock.Mock(side_effect=store_module.Unavailable("the database returned error 2"))
        with self.assertRaises(setup_db.SetupError) as caught:
            tool.resume()
        self.assertIn("the memories cannot be read: the database returned error 2", str(caught.exception))
        self.assertTrue(self.marker.exists())

    def test_a_start_that_fails_says_why(self):
        self.paused()
        self.break_docker(lambda verb, cmd: "no space left on device" if verb == "start" else None)
        self.failing("could not start the container: no space left on device")

    def test_the_mark_stays_when_automatic_restart_cannot_be_turned_on(self):
        self.paused()
        self.break_docker(lambda verb, cmd: "no permission" if verb == "update" else None)
        self.failing("could not change the container's restart policy: no permission")

    def test_setup_also_ends_the_pause(self):
        self.paused()
        self.setup()
        self.assertTrue(self.machine.containers[NAME]["running"])
        self.assertEqual(self.restart(), "unless-stopped")
        self.assertFalse(self.marker.exists())


class LostNetworkTests(Case):
    """Docker 29.0 to 29.9 removes the network when a start fails on the port, and then starts it with none."""

    def lost(self, running):
        self.ready()
        self.machine.containers[NAME].update(running=running, networks=0)

    def repaired(self):
        container = self.machine.containers[NAME]
        self.assertEqual((container["running"], container.get("networks", 1)), (True, 1))
        self.assertFalse(self.marker.exists())

    def test_resume_works_again_after_a_taken_port(self):
        self.ready()
        self.tool().pause()
        self.machine.drops_networks = True
        self.machine.taken.add(setup_db.DEFAULT_PORT)
        with self.assertRaises(setup_db.SetupError):
            self.tool().resume()
        self.machine.taken.clear()
        self.assertTrue(self.tool().resume())
        self.repaired()
        self.said("Reconnected", "Memory is ready")

    def test_resume_reconnects_a_container_without_a_network(self):
        for running in (False, True):
            with self.subTest(running=running):
                self.lost(running)
                self.assertTrue(self.tool().resume())
                self.repaired()
                verbs = [v for v in self.verbs() if v in ("stop", "network", "start")]
                self.assertEqual(verbs, ["stop", "network", "start"] if running else ["network", "start"])

    def test_setup_reconnects_a_container_without_a_network(self):
        for running in (False, True):
            with self.subTest(running=running):
                self.lost(running)
                self.assertTrue(self.setup())
                self.repaired()
                self.assertEqual(len(self.docker_runs()), 0)  # the same container, not a new one
                self.assertIn("Reconnected", " ".join(self.lines))

    def test_a_network_that_cannot_be_reconnected_says_why(self):
        self.lost(False)
        self.break_docker(lambda verb, cmd: "network bridge not found" if verb == "network" else None)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().resume()
        self.assertIn("no network and could not be reconnected: network bridge not found", str(caught.exception))
        self.assertNotIn("start", self.verbs())

    def test_a_running_container_that_cannot_be_stopped_is_reported(self):
        self.lost(True)
        self.break_docker(lambda verb, cmd: "daemon busy" if verb == "stop" else None)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.tool().resume()
        self.assertIn("could not stop the container: daemon busy", str(caught.exception))
        self.assertNotIn("network", self.verbs())


class FrozenSetupTests(Case):
    def test_setup_unfreezes_a_frozen_container(self):
        for networks in (1, 0):
            with self.subTest(networks=networks):
                self.ready()
                self.machine.containers[NAME]["frozen"] = True
                if not networks:
                    self.machine.containers[NAME]["networks"] = 0
                self.assertTrue(self.setup())
                container = self.machine.containers[NAME]
                self.assertEqual((container["running"], "frozen" in container, container.get("networks", 1)),
                                 (True, False, 1))
                self.assertIn("Unfroze", " ".join(self.lines))
                self.assertEqual(len(self.docker_runs()), 0)

    def test_setup_says_what_to_run_when_it_cannot_unfreeze(self):
        self.ready()
        self.machine.containers[NAME]["frozen"] = True
        self.break_docker(lambda verb, cmd: "cannot unpause" if verb == "unpause" else None)
        with self.assertRaises(setup_db.SetupError) as caught:
            self.setup()
        for phrase in ("frozen", "cannot unpause", "`docker unpause %s`" % NAME):
            self.assertIn(phrase, str(caught.exception))


class OneAtATimeTests(Case):
    def actions(self):
        return (("pause", lambda: self.tool().pause()), ("resume", lambda: self.tool().resume()),
                ("setup", self.setup))

    def attempt_all(self):
        """Each action while another is under way: what it said, and the Docker verbs it reached."""
        found = []
        for name, action in self.actions():
            before = len(self.machine.commands)
            try:
                action()
                said = "ran"
            except setup_db.SetupError as exc:
                said = str(exc)
            found.append((name, said, [c[1] for c in self.machine.commands[before:] if c[0] == "docker"]))
        return found

    def refused(self, found):
        self.assertEqual([name for name, _, _ in found], ["pause", "resume", "setup"])
        for name, said, verbs in found:
            with self.subTest(action=name):
                self.assertIn("another memory setup, pause or resume is running", said)
                self.assertEqual(verbs, [])

    def test_nothing_else_runs_during_a_pause(self):
        self.ready()
        found = []
        self.break_docker(lambda verb, cmd: found.extend(self.attempt_all()) if verb == "stop" else None)
        self.tool().pause()
        self.refused(found)
        self.assertEqual((self.machine.containers[NAME]["running"], self.marker.exists()), (False, True))

    def test_a_pause_cannot_slip_into_a_resume(self):
        self.ready()
        self.tool().pause()
        found = []
        tool = self.tool()
        tool.count = lambda uri: found.extend(self.attempt_all()) or 7  # just before the mark goes
        tool.resume()
        self.refused(found)
        self.assertEqual((self.machine.containers[NAME]["running"], self.marker.exists()), (True, False))

    def test_another_process_holding_the_lock_stops_all_three(self):
        self.ready()
        holder = ("import sys, memconfig, setup_db\n"
                  "with setup_db.exclusive(memconfig.lock_path()):\n"
                  "    print('held', flush=True)\n"
                  "    sys.stdin.read()\n")
        other = subprocess.Popen([sys.executable, "-c", holder], env=dict(self.env, PYTHONPATH=str(SCRIPTS)),
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(other.stdout.readline().strip(), "held")
            self.refused(self.attempt_all())
        finally:
            other.communicate(timeout=30)
        self.assertTrue(self.tool().pause())  # free again once it has finished

    def test_a_lock_that_cannot_be_opened_says_so(self):
        self.ready()
        memconfig.lock_path(self.env).unlink()
        memconfig.lock_path(self.env).mkdir()
        for name, action in self.actions():
            with self.subTest(action=name):
                with self.assertRaises(setup_db.SetupError) as caught:
                    action()
                self.assertIn("could not open %s" % memconfig.lock_path(self.env), str(caught.exception))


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
        self.refused("is not valid JSON. Fix it or move it away. Nothing was deleted", may_inspect=False)


class Database:
    answers = False
    refuses = False
    closed = 0

    def __init__(self, uri):
        pass

    def check(self):
        if self.refuses:
            raise store_module.AuthFailed("the database refused the login")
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
        self.addCleanup(setattr, Database, "refuses", False)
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

    def test_a_refused_login_is_not_called_paused(self):
        Database.refuses = True
        message = session_index.message(self.project, self.env)
        self.assertIn("refused the login", message)
        self.assertNotIn("paused", message)

    def test_the_connection_is_closed_when_memory_is_paused(self):
        before = Database.closed
        session_index.message(self.project, self.env)
        self.assertEqual(Database.closed, before + 1)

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
