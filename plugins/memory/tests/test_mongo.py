#!/usr/bin/env python3
"""The same promises against a real, throwaway MongoDB (AC6, AC7, AC8, AC10).

Runs when AI_AGENCY_MEMORY_TEST_URI names the server (no database in the path)
and pymongo is importable; otherwise every test is reported as skipped. With
AI_AGENCY_MEMORY_TEST_REQUIRED set, as in the CI database job, a skip is a failure.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit, urlunsplit

from helpers import PLUGIN, FakeStore, isolated_env
from test_audit import Frozen
import memimport
import memory
import records
import store as store_module

SERVER_URI = os.environ.get("AI_AGENCY_MEMORY_TEST_URI")
REQUIRED = bool(os.environ.get("AI_AGENCY_MEMORY_TEST_REQUIRED"))


def why_not():
    if not SERVER_URI:
        return "AI_AGENCY_MEMORY_TEST_URI is not set"
    try:
        import pymongo  # noqa: F401
    except ImportError:
        return "pymongo is not installed"
    return None


REASON = why_not()


class PreconditionTests(unittest.TestCase):
    def test_the_database_tests_are_not_silently_skipped_where_required(self):
        if REQUIRED:
            self.assertIsNone(REASON)


def _stages(plan):
    """Every stage name in an explained plan."""
    if isinstance(plan, dict):
        own = [plan["stage"]] if isinstance(plan.get("stage"), str) else []
        return own + [name for value in plan.values() for name in _stages(value)]
    if isinstance(plan, list):
        return [name for item in plan for name in _stages(item)]
    return []


@unittest.skipIf(REASON is not None, "database tests skipped: %s" % REASON)
class MongoTests(unittest.TestCase):
    def setUp(self):
        self.database = "agent_memory_test_" + secrets.token_hex(4)
        parts = urlsplit(SERVER_URI)
        self.uri = urlunsplit((parts.scheme, parts.netloc, "/" + self.database, parts.query, ""))
        self.store = store_module.MongoStore(self.uri)
        self.addCleanup(self.store.close)
        self.addCleanup(lambda: self.store.database.client.drop_database(self.database))
        self.assertTrue(self.store.ensure_indexes())
        self.mine = memory.Memory(self.store, "github.com/o/mine")
        self.other = memory.Memory(self.store, "github.com/o/other")

    def test_indexes_are_created_once(self):
        self.assertFalse(self.store.ensure_indexes())
        self.store.check()

    def test_save_search_read_delete(self):
        a = self.mine.remember(title="Deploy window", body="Fridays are frozen.", tags=["release"])
        b = self.mine.remember(title="Other", body="The deploy script needs VPN.")
        self.assertEqual([d["_id"] for d in self.mine.recall("deploy")], [a["_id"], b["_id"]])  # title ranks first
        self.assertEqual([d["_id"] for d in self.mine.recall("release")], [a["_id"]])
        self.assertEqual([d["_id"] for d in self.mine.recall("frozen")], [a["_id"]])
        self.assertEqual(self.mine.recall("zebra"), [])
        for odd in ('"', "-deploy", "--", '-"x"', "$ne", "{}"):
            with self.subTest(query=odd):
                self.mine.recall(odd)  # operators and braces are plain words, never an error
        self.assertEqual({d["_id"] for d in self.mine.recall("-deploy")}, {a["_id"], b["_id"]})
        self.assertNotIn("score", self.mine.recall("deploy")[0])
        got = self.mine.get(a["_id"])
        self.assertEqual(got["body"], "Fridays are frozen.")
        records.result_json(memory=records.full(got))  # dates read back serialise
        self.assertIsNotNone(self.store.get(records.visible("github.com/o/mine", None), a["_id"])["usedAt"])
        self.assertEqual(self.mine.count(), 2)
        self.assertIn(a["_id"], self.mine.index())
        self.mine.forget(a["_id"])
        self.assertEqual(self.mine.count(), 1)
        with self.assertRaises(memory.NotFound):
            self.mine.get(a["_id"])

    def test_the_newest_and_the_pinned_come_first(self):
        first = self.mine.remember(title="first", body="x")
        second = self.mine.remember(title="second", body="x")
        # two saves can land in the same millisecond, MongoDB's precision, so the older one is dated back
        self.store.database["memories"].update_one(
            {"_id": first["_id"]}, {"$set": {"confirmedAt": second["confirmedAt"] - dt.timedelta(minutes=1)}})
        self.assertEqual([d["_id"] for d in self.mine.recall("")], [second["_id"], first["_id"]])
        self.store.database["memories"].update_one({"_id": first["_id"]}, {"$set": {"pinned": True}})
        self.assertEqual(self.mine.recall("")[0]["_id"], first["_id"])

    def test_an_export_imports_back_exactly_and_never_over_an_existing_id(self):
        own = self.mine.remember(title="Own", body="ünïcode 漢字", tags=["t"], agent="developer", session="s1")
        wide = self.other.remember(title="Crew", body="x")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        self.mine.get(own["_id"], agent="developer")  # sets usedAt
        collection = self.store.database["memories"]
        before = sorted(collection.find(), key=lambda d: d["_id"])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(records.export_json("github.com/o/mine", self.mine.export("developer")),
                              encoding="utf-8")
            docs, _ = memimport.read(target)
        collection.delete_many({})
        done = self.mine.import_memories(docs, approved_crew=True)
        self.assertEqual(len(done["add"]), 2)
        self.assertEqual(sorted(collection.find(), key=lambda d: d["_id"]), before)
        self.assertIsNone(self.mine.warning)
        self.assertEqual(self.store.existing([own["_id"], "0" * 16]), {own["_id"]})
        self.assertFalse(self.store.add(dict(own, title="changed")))
        self.assertEqual(sorted(collection.find(), key=lambda d: d["_id"]), before)
        self.assertEqual(self.mine.history(own["_id"], agent="developer")[0]["action"], "import")

    def test_projects_do_not_see_each_other(self):
        doc = self.mine.remember(title="Private fact", body="only here")
        self.assertEqual(self.other.recall("private"), [])
        self.assertEqual(self.other.recall(""), [])
        self.assertEqual(self.other.count(), 0)
        self.assertNotIn(doc["_id"], self.other.index())
        for action in (self.other.get, self.other.forget):
            with self.assertRaises(memory.NotFound):
                action(doc["_id"])
        self.assertEqual(self.mine.count(), 1)

    def test_a_role_sees_its_own_memories_and_search_covers_project_and_crew(self):
        own = self.mine.remember(title="Deploy notes", body="deploy deploy", agent="developer")
        shared = self.mine.remember(title="Window", body="The deploy window is Monday.")
        wide = self.other.remember(title="Deploy rule", body="Never deploy on Friday.")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        everything = {own["_id"], shared["_id"], wide["_id"]}
        for query in ("deploy", ""):
            with self.subTest(query=query):
                self.assertEqual({d["_id"] for d in self.mine.recall(query, agent="developer")}, everything)
                for agent in ("qa", None):
                    self.assertEqual({d["_id"] for d in self.mine.recall(query, agent=agent)},
                                     everything - {own["_id"]})
                self.assertEqual([d["_id"] for d in self.other.recall(query, agent="developer")], [wide["_id"]])
                self.assertEqual(len(self.mine.recall(query, agent="developer", limit=2)), 2)
        self.assertEqual(self.mine.recall("deploy", agent="developer", limit=1)[0]["_id"] in everything, True)
        self.assertNotIn("score", self.mine.recall("deploy")[0])
        self.assertEqual((self.mine.count(), self.other.count()), (2, 1))
        for action in (self.mine.get, self.mine.forget):
            with self.assertRaises(memory.NotFound):
                action(own["_id"], agent="qa")
        self.assertEqual(self.other.get(wide["_id"])["origin"], "github.com/o/other")

    def test_a_memory_is_updated_shared_and_forgotten_with_its_history(self):
        unrelated = self.mine.remember(title="Unrelated", body="stays out of the other one's history")
        doc = self.mine.remember(title="Seed", body="42", agent="developer", session="s1")
        changed = self.mine.update(doc["_id"], 1, body="43", agent="developer")
        self.assertEqual((changed["body"], changed["version"]), ("43", 2))
        with self.assertRaises(memory.StaleVersion):
            self.mine.update(doc["_id"], 1, body="44", agent="developer")
        shared = self.mine.share(doc["_id"], 2, "crew", agent="developer", approved=True)
        self.assertEqual((shared["scope"], shared["origin"], shared["version"]), ("crew", "github.com/o/mine", 3))
        records.result_json(memory=records.full(self.other.get(doc["_id"])))
        self.other.forget(doc["_id"], approved=True)
        with self.assertRaises(memory.NotFound):
            self.mine.get(doc["_id"])
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"], agent="developer")],
                         ["forget", "share", "update", "remember"])
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])], ["forget", "share"])
        self.assertEqual([e["action"] for e in self.other.history()], ["forget", "share"])
        records.result_json(events=[records.event_view(e) for e in self.mine.history()])
        self.assertEqual([e["memory"] for e in self.mine.history(unrelated["_id"])], [unrelated["_id"]])
        self.assertEqual(len(self.mine.history(limit=1)), 1)

    def test_of_many_updates_from_one_version_exactly_one_succeeds(self):
        doc = self.mine.remember(title="Seed", body="0")
        start = threading.Barrier(8)
        outcomes = []

        def write(number):
            with contextlib.closing(store_module.MongoStore(self.uri)) as store:
                service = memory.Memory(store, "github.com/o/mine")
                start.wait(timeout=30)
                try:
                    service.update(doc["_id"], 1, body=str(number))
                    outcomes.append("won")
                except memory.StaleVersion as exc:
                    outcomes.append("stale at 2" if "at version 2 now" in str(exc) else str(exc))

        writers = [threading.Thread(target=write, args=(n,)) for n in range(1, 9)]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join(timeout=60)
        self.assertEqual(sorted(outcomes), ["stale at 2"] * 7 + ["won"])
        self.assertEqual(self.mine.get(doc["_id"])["version"], 2)
        self.assertEqual([e["action"] for e in self.mine.history()], ["update", "remember"])

    def test_an_export_reads_every_visible_memory_and_no_other(self):
        own = {self.mine.remember(title="Own %d" % n, body="x")["_id"] for n in range(60)}
        role = self.mine.remember(title="Developer", body="x", agent="developer")["_id"]
        wide = self.other.remember(title="Crew", body="x")
        self.other.share(wide["_id"], 1, "crew", approved=True)
        self.other.remember(title="Elsewhere", body="x")
        self.assertEqual({d["_id"] for d in self.mine.export()}, own | {wide["_id"]})
        self.assertEqual({d["_id"] for d in self.mine.export("developer")}, own | {wide["_id"], role})
        records.result_json(memories=[records.full(d) for d in self.mine.export()])

    def test_search_puts_the_better_match_first_whichever_group_it_is_in(self):
        weak = self.other.remember(title="Notes", body="one passing word about the kestrel among many others here")
        self.other.share(weak["_id"], 1, "crew", approved=True)
        strong = self.mine.remember(title="Kestrel", body="kestrel kestrel", tags=["kestrel"])
        self.assertEqual([d["_id"] for d in self.mine.recall("kestrel")], [strong["_id"], weak["_id"]])
        self.assertEqual([d["_id"] for d in self.mine.recall("kestrel", limit=1)], [strong["_id"]])

    def test_search_cuts_a_projects_surplus_matches_by_score(self):
        # Unsorted matches come back in an order that differs between MongoDB processes. Three strong ones among
        # thirty weak ones make it very unlikely that such an order keeps exactly the strong three.
        strong = set()
        for n in range(33):
            if n in (15, 16, 17):
                strong.add(self.mine.remember(title="Kestrel %d" % n, body="kestrel kestrel", tags=["kestrel"])["_id"])
            else:
                self.mine.remember(title="Notes %d" % n, body="one passing word about the kestrel among many others here")
        self.assertEqual({d["_id"] for d in self.mine.recall("kestrel", limit=3)}, strong)

    def test_forget_leaves_a_memory_that_moved_on_since_it_was_read(self):
        doc = self.mine.remember(title="Seed", body="1")
        read = self.store.get

        def raced(visible, memory_id):
            found = read(visible, memory_id)
            self.store.get = read
            self.store.database["memories"].update_one({"_id": memory_id}, {"$inc": {"version": 3}})
            return found

        self.store.get = raced
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.forget(doc["_id"])
        self.assertIn("at version 4 now", str(caught.exception))
        self.assertEqual(self.mine.get(doc["_id"])["version"], 4)
        self.assertEqual([e["action"] for e in self.mine.history()], ["remember"])

    def test_a_stale_memory_stays_marked_through_reads_until_it_is_confirmed(self):
        doc = self.mine.remember(title="Sprint goal", body="Ship it.", type="status")
        kept = self.mine.remember(title="Port", body="Use 8080.")
        collection = self.store.database["memories"]
        ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=91)
        collection.update_one({"_id": doc["_id"]}, {"$set": {"confirmedAt": ago}})
        collection.update_one({"_id": kept["_id"]},
                              {"$set": {"confirmedAt": ago, "usedAt": ago + dt.timedelta(days=2)}})
        for _ in range(2):
            self.assertTrue(records.read_view(self.mine.get(doc["_id"]))["unverified"])
        self.assertIsNone(collection.find_one({"_id": doc["_id"]})["usedAt"])
        self.assertIn("(status, unverified) Sprint goal", self.mine.index())
        self.assertTrue(records.summary(self.mine.recall("sprint")[0])["unverified"])
        # a fact read 89 days ago is still in use, and this read renews that
        self.assertNotIn("unverified", records.read_view(self.mine.get(kept["_id"])))
        self.assertGreater(collection.find_one({"_id": kept["_id"]})["usedAt"], ago + dt.timedelta(days=90))
        with self.assertRaises(memory.StaleVersion):
            self.mine.confirm(doc["_id"], 2)
        self.assertNotIn("unverified", records.summary(self.mine.confirm(doc["_id"], 1)))
        self.assertNotIn("unverified", records.read_view(self.mine.get(doc["_id"])))
        self.assertEqual(self.mine.history(doc["_id"])[0]["action"], "reconfirm")

    def test_an_archived_memory_is_hidden_until_it_is_restored(self):
        doc = self.mine.remember(title="Kestrel goal", body="kestrel", type="status", tags=["kestrel"])
        live = self.mine.remember(title="Kestrel port", body="kestrel")
        collection = self.store.database["memories"]
        ago = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=61)
        collection.update_one({"_id": doc["_id"]}, {"$set": {"confirmedAt": ago}})
        self.assertEqual([c["id"] for c in self.mine.clean()], [doc["_id"]])
        before = collection.find_one({"_id": doc["_id"]})
        self.mine.archive(doc["_id"], 1)
        for query in ("kestrel", ""):
            with self.subTest(query=query):
                self.assertEqual([d["_id"] for d in self.mine.recall(query)], [live["_id"]])
                self.assertEqual([d["_id"] for d in self.mine.recall(query, archived=True)], [doc["_id"]])
        self.assertEqual((self.mine.count(), self.mine.clean()), (1, []))
        self.assertNotIn(doc["_id"], self.mine.index())
        with self.assertRaises(memory.Archived):
            self.mine.get(doc["_id"])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(records.export_json("github.com/o/mine", self.mine.export()), encoding="utf-8")
            docs, _ = memimport.read(target)
        away = collection.find_one({"_id": doc["_id"]})
        collection.delete_many({})
        self.mine.import_memories(docs)
        self.assertEqual(collection.find_one({"_id": doc["_id"]}), away)
        self.mine.restore(doc["_id"], 2)
        self.assertEqual(collection.find_one({"_id": doc["_id"]}), dict(before, version=3))
        self.assertEqual(self.mine.count(), 2)

    def test_vectors_are_kept_apart_from_the_memory_and_deleted_with_it(self):
        doc = self.mine.remember(title="Automobile upkeep", body="Change the oil.")
        self.store.save_vectors([(doc["_id"], "mark-1", [1.0, 0.0])])
        self.store.save_vectors([(doc["_id"], "mark-2", [0.0, 1.0])])  # replaces, never adds a second
        self.assertEqual(self.store.vectors([doc["_id"], "nothing"]), {doc["_id"]: ("mark-2", [0.0, 1.0])})
        self.assertNotIn("vector", self.store.database["memories"].find_one({"_id": doc["_id"]}))
        self.mine.forget(doc["_id"])
        self.assertEqual(self.store.vectors([doc["_id"]]), {})

    def test_a_cleanup_points_out_repeated_and_out_of_date_memories(self):
        with tempfile.TemporaryDirectory() as root:
            service = memory.Memory(self.store, "github.com/o/mine", root=Path(root))
            body = " ".join("word%d" % n for n in range(20))
            older = service.remember(title="Seed rule", body=body + " extra")["_id"]
            newer = service.remember(title="Seed rule", body=body)["_id"]
            moved = service.remember(title="Where", body="It lives in `src/gone.py`.")["_id"]
            collection = self.store.database["memories"]
            collection.update_one({"_id": older}, {"$set": {"confirmedAt": dt.datetime.now(dt.timezone.utc)
                                                            - dt.timedelta(days=1)}})
            found = {c["id"]: c for c in service.clean()}
            self.assertEqual({k: v["suggestion"] for k, v in found.items()}, {older: "merge", moved: "review"})
            self.assertEqual((found[older]["by"], found[moved]["reason"]),
                             (newer, "cites `src/gone.py`, which no longer exists"))
            self.assertEqual(service.recall("lives")[0]["missingFile"], "src/gone.py")
            self.assertIn("`src/gone.py` is gone", service.index())
            done = service.archive(older, 1, by=newer)
            self.assertEqual(done["supersededBy"], newer)
            self.assertEqual(collection.find_one({"_id": older})["supersededBy"], newer)
            self.assertEqual([c["id"] for c in service.clean()], [moved])
            service.restore(older, 2)
            self.assertIsNone(collection.find_one({"_id": older})["supersededBy"])

    def test_a_cleanup_deletes_what_is_due_or_leaked_and_nothing_else(self):
        collection = self.store.database["memories"]
        due, young, legacy, live = (self.mine.remember(title="Kestrel %d" % n, body="x")["_id"] for n in range(4))
        for memory_id in (due, young, legacy):
            self.mine.archive(memory_id, 1)
        now = dt.datetime.now(dt.timezone.utc)
        collection.update_one({"_id": due}, {"$set": {"purgeAt": now - dt.timedelta(seconds=5)}})
        self.store.database["memory_events"].update_many(
            {"memory": due}, {"$set": {"at": now - dt.timedelta(days=90, seconds=5)}})  # its whole history
        collection.update_one({"_id": legacy}, {"$set": {"purgeAt": None}})  # as 0.7.0 archived it
        self.assertEqual([c["id"] for c in self.mine.clean()], [due])
        self.store.database["memory_events"].update_many(
            {"memory": legacy}, {"$set": {"at": now - dt.timedelta(days=95)}})
        self.assertEqual([c["id"] for c in self.mine.clean()], [legacy, due])
        value = "hunter2" + "pass"  # made up
        collection.update_one({"_id": live}, {"$set": {"body": "password=" + value}})
        listed = self.mine.clean()
        self.assertEqual([c["id"] for c in listed], [live, legacy, due])
        self.assertNotIn(value, records.result_json(candidates=listed))
        with self.assertRaises(records.RecordError):
            self.mine.purge(young, 2)
        with self.assertRaises(memory.StaleVersion):
            self.mine.purge(due, 1)
        for memory_id, version in ((live, 1), (legacy, 2), (due, 2)):
            self.mine.purge(memory_id, version)
        self.assertEqual([d["_id"] for d in collection.find()], [young])
        self.assertEqual(self.mine.history(live)[0]["action"], "forget")
        self.assertNotIn(value, repr(list(self.store.database["memory_events"].find())))

    def test_events_of_the_same_instant_are_still_newest_first(self):
        self.store.database["memory_events"].drop_indexes()  # they end in the same order, and would hide the sort
        with mock.patch.object(records, "dt", Frozen):
            doc = self.mine.remember(title="Seed", body="1")
            self.mine.update(doc["_id"], 1, body="2")
            self.mine.share(doc["_id"], 2, "crew", approved=True)
            self.mine.confirm(doc["_id"], 3, approved=True)
            self.mine.archive(doc["_id"], 4, approved=True)
            self.mine.restore(doc["_id"], 5, approved=True)
            self.mine.forget(doc["_id"], approved=True)
        newest_first = ["forget", "restore", "shelve", "reconfirm", "share", "update", "remember"]
        self.assertEqual([e["action"] for e in self.mine.history()], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(limit=2)], newest_first[:2])

    def test_history_reads_its_indexes_in_order_without_sorting_the_log(self):
        start = dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)
        events = []
        for n in range(6000):
            scope = ("project", "agent", "crew")[n % 3]
            events.append({"_id": "%016x" % n, "action": "update", "memory": "m%d" % (n % 50), "scope": scope,
                           "project": "github.com/o/%s" % ("mine" if n % 2 else "other"),
                           "owner": ("developer", "qa")[n % 5 % 2], "actor": "user", "session": None,
                           "version": n % 7 + 1, "at": start + dt.timedelta(milliseconds=n // 4)})
        self.store.database["memory_events"].insert_many(events)
        for role in (None, "developer"):
            with self.subTest(role=role):
                visible = records.visible_events("github.com/o/mine", role)
                plan = self.store._event_cursor(visible, None, 50).explain()["queryPlanner"]["winningPlan"]
                stages = _stages(plan)
                self.assertIn("IXSCAN", stages)
                self.assertNotIn("SORT", stages, stages)
                seen = [e for e in events if FakeStore.matches(e, visible)]
                for key, direction in reversed(store_module.EVENT_ORDER):
                    seen.sort(key=lambda e, k=key: e[k], reverse=direction < 0)
                found = self.store.events(visible, None, 50)
                keys = [key for key, _ in store_module.EVENT_ORDER]
                self.assertEqual([[e[k] for k in keys] for e in found], [[e[k] for k in keys] for e in seen[:50]])

    def test_a_0_2_0_database_gets_the_new_log_indexes_and_loses_the_old(self):
        log = self.store.database["memory_events"]
        self.store.database.client.drop_database(self.database)
        self.store.ensure_indexes()
        for name in list(log.index_information()):
            if name != "_id_":
                log.drop_index(name)
        log.create_index([("project", 1), ("at", -1)], name="project_events")
        log.create_index([("scope", 1), ("at", -1)], name="scope_events")
        log.create_index([("memory", 1), ("at", -1)], name="memory_events")
        self.assertTrue(self.store.ensure_indexes())
        self.assertEqual(set(log.index_information()),
                         {"_id_", "events_by_project", "events_by_role", "events_by_scope", "events_by_memory"})
        self.assertFalse(self.store.ensure_indexes())

    def test_a_phase_one_database_is_upgraded_without_losing_a_memory(self):
        # as 0.1.x left it: the two memory indexes, no log, and documents with project scope at version 1
        self.store.database.client.drop_database(self.database)
        old = records.build("github.com/o/mine", "Old fact", "Saved before roles.", owner="developer",
                            source={"agent": "developer"})
        self.store.database["memories"].create_index(
            [("project", 1), ("title", "text"), ("body", "text"), ("tags", "text")],
            name="project_text", weights={"title": 10, "tags": 5, "body": 1})
        self.store.database["memories"].create_index(
            [("project", 1), ("pinned", -1), ("confirmedAt", -1)], name="project_recent")
        self.store.database["memories"].insert_one(dict(old))
        self.assertTrue(self.store.ensure_indexes())
        self.assertFalse(self.store.ensure_indexes())
        self.assertEqual([d["_id"] for d in self.mine.recall("old")], [old["_id"]])
        found = self.mine.get(old["_id"])
        self.assertEqual((found["scope"], found["version"]), ("project", 1))
        self.assertEqual(self.mine.update(old["_id"], 1, body="Updated.")["version"], 2)

    def test_a_wrong_password_is_a_login_failure_not_a_crash(self):
        parts = urlsplit(self.uri)
        host = parts.netloc.rsplit("@", 1)[-1]
        bad = urlunsplit((parts.scheme, "nobody:wrong-pw-1@" + host, parts.path, "authSource=admin", ""))
        with self.assertRaises(store_module.AuthFailed) as caught:
            with contextlib.closing(store_module.MongoStore(bad)) as store:
                store.check()
        self.assertNotIn("wrong-pw-1", str(caught.exception))

    def test_the_hook_gives_up_on_a_down_database_well_inside_its_timeout(self):
        hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        allowed = hooks["hooks"]["SessionStart"][0]["hooks"][0]["timeout"]
        with tempfile.TemporaryDirectory() as tmp:
            env = isolated_env(Path(tmp), AI_AGENCY_MEMORY_URI="mongodb://u:p@127.0.0.1:1/x",
                               CLAUDE_PROJECT_DIR=tmp)
            started = time.monotonic()
            done = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "session_index.py")], env=env, cwd=tmp,
                                  input="{}", capture_output=True, text=True, encoding="utf-8", timeout=120)
            took = time.monotonic() - started
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("memory is unavailable (the database does not answer)", done.stdout)
        self.assertLess(took, allowed / 2)

    def test_a_database_that_is_down(self):
        with self.assertRaises(store_module.Unavailable) as caught:
            with contextlib.closing(store_module.MongoStore("mongodb://127.0.0.1:1/x")) as store:
                store.check()
        self.assertIn("does not answer", str(caught.exception))

    def test_one_session_saves_and_the_next_one_lists_and_reads_it(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as elsewhere:
            # the processes start in another directory: only CLAUDE_PROJECT_DIR says which project this is
            env = isolated_env(Path(tmp), AI_AGENCY_MEMORY_URI=self.uri, CLAUDE_PROJECT_DIR=tmp,
                               PYTHONPATH=os.pathsep.join(p for p in sys.path if p))

            def server(name, **arguments):
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": arguments}}
                done = subprocess.run([sys.executable, str(PLUGIN / "mcp" / "server.py")], env=env, cwd=elsewhere,
                                      input=json.dumps(request) + "\n", capture_output=True, text=True,
                                      encoding="utf-8", timeout=60)
                result = json.loads(done.stdout)["result"]
                self.assertFalse(result["isError"], result)
                return result["content"][0]["text"]

            saved = json.loads(server("remember", title="Seed is 42", body="Set SEED=42."))["saved"]["id"]
            hook = subprocess.run([sys.executable, str(PLUGIN / "scripts" / "session_index.py")], env=env,
                                  cwd=elsewhere,
                                  input="{}", capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(hook.returncode, 0, hook.stderr)
            self.assertIn("[%s] (fact) Seed is 42" % saved, hook.stdout)
            self.assertEqual(json.loads(server("get", id=saved))["memory"]["body"], "Set SEED=42.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
