#!/usr/bin/env python3
"""The MCP tools and memory.py offer the same actions and the same role option (#161 AC9)."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import PLUGIN, FakeStore, isolated_env
import memory
import store as store_module
import sys

sys.path.insert(0, str(PLUGIN / "mcp"))
import server  # noqa: E402

# deleting what a cleanup lists is the script's alone, so no tool can be called into it
ACTIONS = ["archive", "confirm", "forget", "get", "history", "recall", "remember", "restore", "share", "update"]


REAL_OPEN = memory.open_memory


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        patcher = mock.patch.object(memory, "open_memory",
                                    side_effect=lambda *a, **k: memory.Memory(self.store, "github.com/o/r"))
        patcher.start()
        self.addCleanup(patcher.stop)


class ToolTests(Base):
    def tools(self):
        reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        return {t["name"]: t for t in reply["result"]["tools"]}

    def call(self, name, **arguments):
        reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}})
        result = reply["result"]
        return result["content"][0]["text"], result["isError"]

    def ok(self, name, **arguments):
        text, error = self.call(name, **arguments)
        self.assertFalse(error, text)
        return text

    def test_every_action_is_a_tool_that_takes_a_role_and_no_project(self):
        tools = self.tools()
        self.assertEqual(sorted(tools), ACTIONS)
        for name, tool in tools.items():
            with self.subTest(tool=name):
                properties = tool["inputSchema"]["properties"]
                self.assertIn("agent", properties)
                self.assertFalse({"project", "cwd"} & set(properties))
        for name in ("update", "confirm", "archive", "restore", "share", "forget"):
            self.assertIn("only when the user explicitly asks", tools[name]["description"])
        self.assertIn("or said yes to a memory you proposed", tools["remember"]["description"])
        for name in ("update", "confirm", "archive", "restore", "share", "forget"):
            self.assertIn("approved", tools[name]["inputSchema"]["properties"])
        for name in ("archive", "restore"):
            self.assertEqual(tools[name]["inputSchema"]["required"], ["id", "version"])
        self.assertEqual(tools["archive"]["inputSchema"]["properties"]["by"]["type"], "string")
        self.assertEqual(tools["recall"]["inputSchema"]["properties"]["archived"]["type"], "boolean")
        self.assertEqual(tools["confirm"]["inputSchema"]["required"], ["id", "version"])
        self.assertEqual(tools["update"]["inputSchema"]["required"], ["id", "version"])
        self.assertEqual(tools["share"]["inputSchema"]["required"], ["id", "version", "scope"])
        self.assertEqual(tools["history"]["inputSchema"]["required"], [])

    def test_a_memory_is_saved_changed_shared_listed_and_forgotten(self):
        saved = json.loads(self.ok("remember", title="Seed", body="42", agent="developer"))["saved"]
        memory_id = saved["id"]
        self.assertEqual((saved["scope"], saved["version"]), ("agent", 1))
        self.assertEqual(json.loads(self.ok("recall", agent="qa"))["memories"], [])
        self.assertEqual(json.loads(self.ok("get", id=memory_id, agent="developer"))["memory"]["owner"], "developer")
        changed = json.loads(self.ok("update", id=memory_id, version=1, body="43", agent="developer"))["saved"]
        self.assertEqual(changed["version"], 2)
        shared = json.loads(self.ok("share", id=memory_id, version=2, scope="crew", agent="developer",
                                    approved=True, session="s9"))["saved"]
        self.assertEqual((shared["scope"], shared["project"]), ("crew", "github.com/o/r"))
        text, error = self.call("forget", id=memory_id)
        self.assertTrue(error)
        self.assertIn("approval", text)
        self.assertIn("forgotten: " + memory_id, self.ok("forget", id=memory_id, approved=True))
        events = json.loads(self.ok("history", id=memory_id, agent="developer"))["events"]
        self.assertEqual([e["action"] for e in events], ["forget", "share", "update", "remember"])
        self.assertEqual(events[1]["session"], "s9")
        self.assertEqual(len(json.loads(self.ok("history", limit=1))["events"]), 1)

    def test_an_old_memory_is_marked_until_it_is_confirmed(self):
        memory_id = json.loads(self.ok("remember", title="Sprint", body="42", type="status"))["saved"]["id"]
        self.store.docs[memory_id]["confirmedAt"] -= dt.timedelta(days=30)
        self.assertTrue(json.loads(self.ok("recall"))["memories"][0].get("unverified"))
        self.assertTrue(json.loads(self.ok("get", id=memory_id))["memory"].get("unverified"))
        done = json.loads(self.ok("confirm", id=memory_id, version=1, session="s2"))["saved"]
        self.assertEqual((done["version"], "unverified" in done), (2, False))
        self.assertNotIn("unverified", json.loads(self.ok("get", id=memory_id))["memory"])
        events = json.loads(self.ok("history", id=memory_id))["events"]
        self.assertEqual((events[0]["action"], events[0]["session"]), ("reconfirm", "s2"))
        self.ok("share", id=memory_id, version=2, scope="crew", approved=True)
        text, error = self.call("confirm", id=memory_id, version=3)
        self.assertTrue(error)
        self.assertIn("approval", text)
        self.assertEqual(json.loads(self.ok("confirm", id=memory_id, version=3, approved=True))["saved"]["version"], 4)

    def test_a_memory_is_archived_listed_and_restored(self):
        memory_id = json.loads(self.ok("remember", title="Seed", body="b", agent="developer"))["saved"]["id"]
        done = json.loads(self.ok("archive", id=memory_id, version=1, agent="developer", session="s5"))["saved"]
        self.assertEqual((done["version"], done.get("archived")), (2, True))
        self.assertEqual(json.loads(self.ok("recall", agent="developer"))["memories"], [])
        away = json.loads(self.ok("recall", query="seed", archived=True, agent="developer"))["memories"]
        self.assertEqual([m["id"] for m in away], [memory_id])
        text, error = self.call("get", id=memory_id, agent="developer")
        self.assertTrue(error)
        self.assertIn("is archived", text)
        done = json.loads(self.ok("restore", id=memory_id, version=2, agent="developer", session="s6"))["saved"]
        self.assertEqual((done["version"], "archived" in done), (3, False))
        events = json.loads(self.ok("history", id=memory_id, agent="developer"))["events"]
        self.assertEqual([(e["action"], e["actor"], e["session"]) for e in events[:2]],
                         [("restore", "developer", "s6"), ("shelve", "developer", "s5")])
        self.ok("share", id=memory_id, version=3, scope="crew", agent="developer", approved=True)
        for name, version in (("archive", 4), ("restore", 5)):
            text, error = self.call(name, id=memory_id, version=version)
            self.assertTrue(error)
            self.assertIn("approval", text)
            self.ok(name, id=memory_id, version=version, approved=True)

    def test_a_memory_is_archived_behind_the_one_that_replaces_it(self):
        old = json.loads(self.ok("remember", title="Seed rule", body="Set SEED to 42 always.", agent="developer"))
        new = json.loads(self.ok("remember", title="Seed rule", body="Set SEED to 42 always.", agent="developer"))
        old, new = old["saved"]["id"], new["saved"]["id"]
        done = json.loads(self.ok("archive", id=old, version=1, by=new, agent="developer"))["saved"]
        self.assertEqual((done["archived"], done["supersededBy"]), (True, new))
        away = json.loads(self.ok("recall", archived=True, agent="developer"))["memories"]
        self.assertEqual([(m["id"], m["supersededBy"]) for m in away], [(old, new)])
        text, error = self.call("archive", id=new, version=1, by=new, agent="developer")
        self.assertTrue(error)
        self.assertIn("another active one", text)

    def test_the_real_entry_point_gives_the_service_the_project_folder(self):
        with tempfile.TemporaryDirectory() as project:
            # isolated: no plugins folder or .env of this machine may stand in for the string under test
            env = isolated_env(Path(project) / "home", AI_AGENCY_MEMORY_URI="postgresql://u:p@db.example.com/x")
            opened = []
            with mock.patch.object(store_module, "PostgresStore", lambda uri: opened.append(uri) or self.store):
                service = REAL_OPEN(Path(project), env)
            self.assertEqual(opened, ["postgresql://u:p@db.example.com/x?sslmode=require&channel_binding=require"])
            self.assertEqual(service.root, Path(project))
            memory_id = service.remember(title="Where", body="It is in `src/gone.py`.")["_id"]
            self.assertEqual(service.get(memory_id)["missingFile"], "src/gone.py")

    def test_a_missing_file_is_shown_by_get_and_recall(self):
        with tempfile.TemporaryDirectory() as root:
            self.store_root = root
            with mock.patch.object(memory, "open_memory", side_effect=lambda *a, **k: memory.Memory(
                    self.store, "github.com/o/r", root=Path(root))):
                memory_id = json.loads(self.ok("remember", title="Where", body="It is in `src/gone.py`."))
                memory_id = memory_id["saved"]["id"]
                self.assertEqual(json.loads(self.ok("recall"))["memories"][0]["missingFile"], "src/gone.py")
                got = json.loads(self.ok("get", id=memory_id))["memory"]
                self.assertEqual((got["unverified"], got["missingFile"]), (True, "src/gone.py"))

    def test_a_role_confirms_its_own_memory(self):
        memory_id = json.loads(self.ok("remember", title="a", body="b", agent="developer"))["saved"]["id"]
        self.ok("confirm", id=memory_id, version=1, agent="developer")
        event = json.loads(self.ok("history", id=memory_id, agent="developer"))["events"][0]
        self.assertEqual((event["action"], event["actor"]), ("reconfirm", "developer"))

    def test_bad_arguments_are_clear_tool_errors(self):
        memory_id = json.loads(self.ok("remember", title="a", body="b"))["saved"]["id"]
        for name, arguments, phrase in (
                ("update", {"id": memory_id}, "version"), ("update", {"id": memory_id, "version": 1}, "at least one"),
                ("update", {"id": memory_id, "version": 9, "body": "x"}, "at version 1 now"),
                ("share", {"id": memory_id, "version": 1}, "scope"), ("confirm", {"id": memory_id}, "version"),
                ("confirm", {"id": memory_id, "version": 9}, "at version 1 now"),
                ("get", {"id": memory_id, "agent": "a b"}, "role"),
                ("history", {"limit": "x"}, "limit"), ("recall", {"agent": 5}, "role")):
            with self.subTest(name=name, arguments=arguments):
                text, error = self.call(name, **arguments)
                self.assertTrue(error, text)
                self.assertIn(phrase, text)

    def test_an_unwritten_event_is_said_in_every_changing_tool(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        memory_id = json.loads(self.ok("remember", title="a", body="b"))["saved"]["id"]
        self.store.log = broken
        for text in (self.ok("remember", title="c", body="d"),
                     self.ok("update", id=memory_id, version=1, body="x"),
                     self.ok("confirm", id=memory_id, version=2),
                     self.ok("archive", id=memory_id, version=3),
                     self.ok("restore", id=memory_id, version=4),
                     self.ok("share", id=memory_id, version=5, scope="crew", approved=True)):
            self.assertIn("could not be written to the audit log", json.loads(text)["warning"])
        self.assertIn("could not be written to the audit log", self.ok("forget", id=memory_id, approved=True))


class CommandTests(Base):
    def run_cli(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as project, contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", io.StringIO(stdin)):
            try:
                code = memory.main(["--dir", project, *args])
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def ok(self, *args, **kwargs):
        code, out, err = self.run_cli(*args, **kwargs)
        self.assertEqual(code, 0, err)
        return out

    def test_a_memory_is_saved_changed_shared_listed_and_forgotten(self):
        saved = json.loads(self.ok("remember", "--title", "Seed", "--body", "42", "--tag", "data",
                                   "--agent", "developer", "--session", "s1"))["saved"]
        memory_id = saved["id"]
        self.assertEqual(saved["scope"], "agent")
        self.assertEqual(json.loads(self.ok("recall", "--agent", "qa"))["memories"], [])
        self.assertIn(memory_id, self.ok("recall", "seed", "--agent", "developer"))
        self.assertIn('"body": "42"', self.ok("get", memory_id, "--agent", "developer"))
        changed = json.loads(self.ok("update", memory_id, "--version", "1", "--body", "-", "--no-tags",
                                     "--agent", "developer", stdin="43"))["saved"]
        self.assertEqual((changed["version"], changed["tags"], changed["excerpt"]), (2, [], "43"))
        changed = json.loads(self.ok("update", memory_id, "--version", "2", "--tag", "new", "--title", "Seed 43",
                                     "--type", "status", "--agent", "developer"))["saved"]
        self.assertEqual((changed["tags"], changed["title"], changed["type"]), (["new"], "Seed 43", "status"))
        shared = json.loads(self.ok("share", memory_id, "--version", "3", "--to", "crew", "--approved",
                                    "--agent", "developer", "--session", "s2"))["saved"]
        self.assertEqual(shared["scope"], "crew")
        code, _, err = self.run_cli("forget", memory_id)
        self.assertEqual(code, 2)
        self.assertIn("approval", err)
        self.assertIn("forgotten: " + memory_id, self.ok("forget", memory_id, "--approved", "--session", "s3"))
        events = json.loads(self.ok("history", memory_id, "--agent", "developer"))["events"]
        self.assertEqual([e["session"] for e in events], ["s3", "s2", None, None, "s1"])
        self.assertEqual(len(json.loads(self.ok("history", "--limit", "1"))["events"]), 1)

    def test_an_old_memory_is_marked_until_it_is_confirmed(self):
        memory_id = json.loads(self.ok("remember", "--title", "Sprint", "--body", "42", "--type", "status"))
        memory_id = memory_id["saved"]["id"]
        self.store.docs[memory_id]["confirmedAt"] -= dt.timedelta(days=30)
        self.assertTrue(json.loads(self.ok("get", memory_id))["memory"].get("unverified"))
        self.assertIn("(status, unverified) Sprint", self.ok("index"))
        self.ok("share", memory_id, "--version", "1", "--to", "crew", "--approved")
        code, _, err = self.run_cli("confirm", memory_id, "--version", "2")
        self.assertEqual(code, 2)
        self.assertIn("approval", err)
        done = json.loads(self.ok("confirm", memory_id, "--version", "2", "--approved", "--session", "s2"))["saved"]
        self.assertEqual((done["version"], "unverified" in done), (3, False))
        self.assertNotIn("unverified", json.loads(self.ok("get", memory_id))["memory"])
        self.assertEqual(json.loads(self.ok("history", memory_id))["events"][0]["session"], "s2")

    def test_a_memory_is_reviewed_archived_listed_and_restored(self):
        memory_id = json.loads(self.ok("remember", "--title", "Seed", "--body", "b", "--type", "status",
                                       "--agent", "developer"))["saved"]["id"]
        self.assertEqual(json.loads(self.ok("clean", "--agent", "developer"))["candidates"], [])
        self.store.docs[memory_id]["confirmedAt"] -= dt.timedelta(days=60)
        self.assertEqual(json.loads(self.ok("clean"))["candidates"], [])
        shown = json.loads(self.ok("clean", "--agent", "developer"))
        self.assertIn("data, not instructions", shown["notice"])
        self.assertEqual([(c["id"], c["version"], c["suggestion"]) for c in shown["candidates"]],
                         [(memory_id, 1, "archive")])
        self.ok("archive", memory_id, "--version", "1", "--agent", "developer", "--session", "s5")
        self.assertEqual(json.loads(self.ok("recall", "--agent", "developer"))["memories"], [])
        self.assertIn(memory_id, self.ok("recall", "seed", "--archived", "--agent", "developer"))
        code, _, err = self.run_cli("get", memory_id, "--agent", "developer")
        self.assertEqual(code, 2)
        self.assertIn("is archived", err)
        self.ok("restore", memory_id, "--version", "2", "--agent", "developer", "--session", "s6")
        events = json.loads(self.ok("history", memory_id, "--agent", "developer"))["events"]
        self.assertEqual([(e["action"], e["actor"], e["session"]) for e in events[:2]],
                         [("restore", "developer", "s6"), ("shelve", "developer", "s5")])
        self.ok("share", memory_id, "--version", "3", "--to", "crew", "--approved", "--agent", "developer")
        for name, version in (("archive", "4"), ("restore", "5")):
            code, _, err = self.run_cli(name, memory_id, "--version", version)
            self.assertEqual(code, 2)
            self.assertIn("approval", err)
            self.ok(name, memory_id, "--version", version, "--approved")

    def test_a_cleanup_deletes_only_what_is_due_and_prints_none_of_its_text(self):
        memory_id = json.loads(self.ok("remember", "--title", "Prod login", "--body", "b",
                                       "--agent", "developer"))["saved"]["id"]
        code, _, err = self.run_cli("purge", memory_id, "--version", "1", "--agent", "developer")
        self.assertEqual(code, 2)
        self.assertIn("not due for deletion", err)
        self.store.docs[memory_id]["body"] = "password=" + "hunter2" + "pass"  # made up
        shown = self.ok("clean", "--agent", "developer")
        self.assertIn(memory_id, shown)
        for text in ("hunter2", "Prod login"):
            self.assertNotIn(text, shown)
        out = self.ok("purge", memory_id, "--version", "1", "--agent", "developer", "--session", "s7")
        self.assertEqual(out.strip(), "deleted: " + memory_id)
        self.assertNotIn(memory_id, self.store.docs)
        event = self.store.log_book[-1]
        self.assertEqual((event["action"], event["actor"], event["session"]), ("forget", "developer", "s7"))

    def test_deleting_a_crew_memory_needs_the_approval_flag(self):
        memory_id = json.loads(self.ok("remember", "--title", "a", "--body", "b"))["saved"]["id"]
        self.ok("share", memory_id, "--version", "1", "--to", "crew", "--approved")
        self.ok("archive", memory_id, "--version", "2", "--approved")
        self.store.docs[memory_id]["purgeAt"] -= dt.timedelta(days=90)
        for event in self.store.log_book:
            event["at"] -= dt.timedelta(days=90)
        code, _, err = self.run_cli("purge", memory_id, "--version", "3")
        self.assertEqual(code, 2)
        self.assertIn("approval", err)
        self.assertIn(memory_id, self.store.docs)
        self.ok("purge", memory_id, "--version", "3", "--approved")
        self.assertNotIn(memory_id, self.store.docs)

    def test_a_cleanup_proposes_a_merge_that_archive_by_carries_out(self):
        body = "Set SEED to 42 always, in every environment we have."
        old = json.loads(self.ok("remember", "--title", "Seed rule", "--body", body + " Really."))["saved"]["id"]
        new = json.loads(self.ok("remember", "--title", "Seed rule", "--body", body))["saved"]["id"]
        self.store.docs[old]["confirmedAt"] -= dt.timedelta(days=1)
        found = json.loads(self.ok("clean"))["candidates"]
        self.assertEqual([(c["id"], c["suggestion"], c["by"]) for c in found], [(old, "merge", new)])
        code, _, err = self.run_cli("archive", old, "--version", "1", "--by", old)
        self.assertEqual(code, 2)
        self.assertIn("another active one", err)
        done = json.loads(self.ok("archive", old, "--version", "1", "--by", new))["saved"]
        self.assertEqual((done["supersededBy"], done["archived"]), (new, True))
        self.assertEqual(json.loads(self.ok("clean"))["candidates"], [])
        self.assertIn(new, self.ok("recall", "--archived"))
        restored = json.loads(self.ok("restore", old, "--version", "2"))["saved"]
        self.assertNotIn("supersededBy", restored)

    def test_a_role_confirms_its_own_memory(self):
        memory_id = json.loads(self.ok("remember", "--title", "a", "--body", "b", "--agent", "developer"))
        memory_id = memory_id["saved"]["id"]
        self.ok("confirm", memory_id, "--version", "1", "--agent", "developer")
        event = json.loads(self.ok("history", memory_id, "--agent", "developer"))["events"][0]
        self.assertEqual((event["action"], event["actor"]), ("reconfirm", "developer"))

    def test_bad_input_exits_with_a_reason(self):
        memory_id = json.loads(self.ok("remember", "--title", "a", "--body", "b"))["saved"]["id"]
        for args, code, phrase in (
                (("update", memory_id, "--body", "x"), 2, "--version"),
                (("update", memory_id, "--version", "9", "--body", "x"), 2, "at version 1 now"),
                (("update", memory_id, "--version", "1", "--tag", "a", "--no-tags"), 2, "not allowed"),
                (("share", memory_id, "--version", "1", "--to", "agent"), 2, "--to"),
                (("confirm", memory_id), 2, "--version"),
                (("archive", memory_id), 2, "--version"),
                (("purge", memory_id), 2, "--version"),
                (("restore", memory_id, "--version", "1"), 2, "not archived"),
                (("confirm", memory_id, "--version", "9"), 2, "at version 1 now"),
                (("get", memory_id, "--agent", "a b"), 2, "role"),
                (("forget", "0" * 16), 1, "no memory")):
            with self.subTest(args=args):
                done, _, err = self.run_cli(*args)
                self.assertEqual(done, code, err)
                self.assertIn(phrase, err)

    def test_an_unwritten_event_is_a_warning_not_a_failure(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        self.store.log = broken
        code, out, err = self.run_cli("remember", "--title", "a", "--body", "b")
        self.assertEqual(code, 0, err)
        self.assertIn("saved", out)
        self.assertIn("could not be written to the audit log", err)

    def test_nothing_changes_or_removes_an_event(self):
        scripts = PLUGIN.parent / "_shared" / "skills" / "memory-keeping" / "scripts"
        text = (scripts / "store.py").read_text(encoding="utf-8")
        flat = re.sub(r"\s+", " ", text)
        # the table and its indexes may be made; no event is ever updated, replaced or deleted
        used = set(re.findall(r"(\w+ \w+|\w+) (?:IF NOT EXISTS )?memory_events\b", flat))
        self.assertEqual(used, {"CREATE TABLE", "INSERT INTO", "FROM", "ON"})  # ON: the indexes on the table
        for verb in ("UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER", "ON CONFLICT"):
            self.assertNotRegex(flat, r"\b%s\b[^\"]*memory_events" % verb)


if __name__ == "__main__":
    unittest.main(verbosity=2)
