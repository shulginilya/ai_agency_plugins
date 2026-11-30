#!/usr/bin/env python3
"""Confirming a memory, and marking old ones unverified (#177)."""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeStore
from test_audit import Frozen
import memimport
import memory
import records
import store as store_module

MINE = "github.com/o/mine"
NOW = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
SECOND = dt.timedelta(seconds=1)


def ago(days, extra=dt.timedelta(0)):
    return NOW - dt.timedelta(days=days) + extra


def document(type, confirmed, used=None, pinned=False):
    return {"type": type, "confirmedAt": confirmed, "usedAt": used, "pinned": pinned}


class RuleTests(unittest.TestCase):
    def stale(self, type, confirmed, **given):
        return records.stale(document(type, confirmed, **given), NOW)

    def test_a_status_is_stale_from_30_days_after_its_confirmation(self):
        self.assertTrue(self.stale("status", ago(30)))
        self.assertTrue(self.stale("status", ago(400)))
        self.assertFalse(self.stale("status", ago(30, SECOND)))

    def test_reading_a_status_makes_no_difference(self):
        self.assertTrue(self.stale("status", ago(30), used=NOW))

    def test_a_fact_or_reference_is_stale_from_90_days_without_confirmation_or_read(self):
        for type in ("fact", "reference"):
            with self.subTest(type=type):
                self.assertTrue(self.stale(type, ago(90)))
                self.assertFalse(self.stale(type, ago(90, SECOND)))
                self.assertTrue(self.stale(type, ago(400), used=ago(90)))
                self.assertFalse(self.stale(type, ago(400), used=ago(90, SECOND)))
                self.assertFalse(self.stale(type, ago(1), used=ago(400)))

    def test_preferences_feedback_and_pinned_memories_are_never_stale(self):
        for type in ("preference", "feedback"):
            with self.subTest(type=type):
                self.assertFalse(self.stale(type, ago(4000)))
        for type in records.TYPES:
            with self.subTest(pinned=type):
                self.assertFalse(self.stale(type, ago(4000), pinned=True))

    def test_without_a_time_given_it_is_judged_now(self):
        now = dt.datetime.now(dt.timezone.utc)
        self.assertFalse(records.stale(document("status", now)))
        self.assertTrue(records.stale(document("status", now - dt.timedelta(days=31))))

class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)

    def saved(self, type="fact", confirmed=0, used=None, title="Seed is 42", **given):
        """A memory last confirmed, and last read, this many days ago."""
        doc = self.mine.remember(title=title, body="Set SEED=42.", type=type, **given)
        now = dt.datetime.now(dt.timezone.utc)
        self.store.docs[doc["_id"]].update(
            confirmedAt=now - dt.timedelta(days=confirmed),
            usedAt=None if used is None else now - dt.timedelta(days=used))
        return doc["_id"]

    def kept(self, memory_id):
        return dict(self.store.docs[memory_id])


class ConfirmTests(Base):
    def test_confirming_renews_the_date_raises_the_version_and_logs_it(self):
        memory_id = self.saved("status", confirmed=31)
        before = self.kept(memory_id)
        done = self.mine.confirm(memory_id, 1, session="s1")
        after = self.kept(memory_id)
        self.assertGreater(after["confirmedAt"], before["confirmedAt"] + dt.timedelta(days=30))
        self.assertEqual(after, dict(before, confirmedAt=after["confirmedAt"], version=2))
        self.assertEqual((done["version"], records.stale(done)), (2, False))
        event = self.store.log_book[-1]
        self.assertEqual((event["action"], event["memory"], event["actor"], event["session"], event["version"]),
                         ("reconfirm", memory_id, "user", "s1", 2))
        self.assertEqual(len(self.store.log_book), 2)

    def refused(self, error, memory_id, version=1, **given):
        before, events = self.kept(memory_id), len(self.store.log_book)
        with self.assertRaises(error) as caught:
            self.mine.confirm(memory_id, version, **given)
        self.assertEqual((self.kept(memory_id), len(self.store.log_book)), (before, events))
        return str(caught.exception)

    def test_an_old_or_malformed_version_changes_nothing_and_names_the_current_one(self):
        memory_id = self.saved()
        for version in (1, 2, 3):
            self.mine.update(memory_id, version, body="moved on %d" % version)
        self.assertIn("at version 4 now", self.refused(memory.StaleVersion, memory_id, 1))
        for bad in (None, "4", 4.0, True, 0):
            with self.subTest(bad=bad):
                self.refused(records.RecordError, memory_id, bad)

    def test_a_change_made_between_reading_and_writing_is_not_overwritten(self):
        memory_id = self.saved("status", confirmed=31)
        read = self.store.get

        def raced(visible, wanted):
            found = read(visible, wanted)
            self.store.docs[wanted]["version"] = 4  # three other writes
            self.store.get = read
            return found

        self.store.get = raced
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.confirm(memory_id, 1)
        self.assertIn("at version 4 now", str(caught.exception))
        self.assertTrue(records.stale(self.kept(memory_id)))
        self.assertEqual(len(self.store.log_book), 1)

    def test_another_role_cannot_confirm_it(self):
        memory_id = self.saved(agent="developer")
        for agent in ("qa", None):
            self.refused(memory.NotFound, memory_id, agent=agent)
        self.assertEqual(self.mine.confirm(memory_id, 1, agent="developer")["version"], 2)
        self.assertEqual(self.store.log_book[-1]["actor"], "developer")

    def test_a_crew_memory_needs_the_users_approval(self):
        memory_id = self.saved("status", confirmed=31)
        self.mine.share(memory_id, 1, "crew", approved=True)
        for approved in (False, None, "yes", 1):
            with self.subTest(approved=approved):
                message = self.refused(memory.NotApproved, memory_id, 2, approved=approved)
                self.assertIn("confirming a crew memory needs the user's approval", message)
        self.assertEqual(self.mine.confirm(memory_id, 2, approved=True)["version"], 3)

    def test_a_bad_session_is_refused_before_anything_changes(self):
        memory_id = self.saved()
        for bad in (7, "x" * 201, "password=" + "hunter2pass"):
            self.assertNotIn("hunter2pass", self.refused(records.RecordError, memory_id, session=bad))

    def test_a_confirmation_that_cannot_be_logged_stands_and_says_so(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        memory_id = self.saved()
        self.store.log = broken
        self.mine.confirm(memory_id, 1)
        self.assertEqual(self.kept(memory_id)["version"], 2)
        self.assertIn("audit log", self.mine.warning)

    def test_a_forget_of_the_same_instant_is_still_listed_first(self):
        with mock.patch.object(records, "dt", Frozen):
            doc = self.mine.remember(title="Seed", body="1")
            self.mine.confirm(doc["_id"], 1)
            self.mine.forget(doc["_id"])
        self.assertEqual([e["action"] for e in self.mine.history()], ["forget", "reconfirm", "remember"])


class ReadingTests(Base):
    def test_reading_never_changes_the_confirmation_date(self):
        memory_id = self.saved(confirmed=10)
        confirmed = self.kept(memory_id)["confirmedAt"]
        self.mine.get(memory_id)
        self.mine.recall("seed")
        self.mine.recall("")
        self.mine.index()
        self.assertEqual(self.kept(memory_id)["confirmedAt"], confirmed)

    def test_a_read_keeps_a_fresh_fact_in_use(self):
        memory_id = self.saved(confirmed=200, used=89)
        before = self.kept(memory_id)["usedAt"]
        self.assertFalse(records.stale(self.mine.get(memory_id)))
        self.assertGreater(self.kept(memory_id)["usedAt"], before + dt.timedelta(days=88))

    def test_a_read_never_makes_a_stale_one_fresh(self):
        for type, used in (("fact", None), ("reference", 90), ("status", 1)):
            with self.subTest(type=type):
                memory_id = self.saved(type, confirmed=100, used=used)
                before = self.kept(memory_id)
                for _ in range(2):
                    self.assertTrue(records.stale(self.mine.get(memory_id)))
                self.assertEqual(self.kept(memory_id), before)

    def test_search_and_the_list_are_not_use(self):
        memory_id = self.saved(confirmed=89)
        self.mine.recall("seed")
        self.mine.recall("")
        self.mine.index()
        self.assertIsNone(self.kept(memory_id)["usedAt"])


class MarkTests(Base):
    def setUp(self):
        super().setUp()
        self.old = self.saved("status", confirmed=31, title="Old seed")
        self.new = self.saved("status", confirmed=1, title="New seed")

    def marks(self, docs):
        return {d["_id"]: records.summary(d).get("unverified") for d in docs}

    def test_recall_returns_a_stale_memory_marked_and_others_unmarked(self):
        for query in ("seed", ""):
            with self.subTest(query=query):
                self.assertEqual(self.marks(self.mine.recall(query)), {self.old: True, self.new: None})
        self.assertNotIn("unverified", records.summary(self.store.docs[self.new]))

    def test_get_shows_the_mark_beside_the_whole_memory(self):
        old, new = (records.read_view(self.mine.get(i)) for i in (self.old, self.new))
        self.assertEqual((old.pop("unverified", None), old["body"]), (True, "Set SEED=42."))
        self.assertEqual(set(old), set(records.EXPORTED))
        self.assertEqual(set(new), set(records.EXPORTED))

    def test_the_session_list_marks_it(self):
        self.mine.share(self.old, 1, "crew", approved=True)
        text = self.mine.index()
        self.assertIn("[%s] (status, crew, unverified) Old seed" % self.old, text)
        self.assertIn("[%s] (status) New seed" % self.new, text)
        self.assertEqual(text.count("unverified)"), 1)

    def test_sharing_leaves_the_mark_and_confirm_or_update_removes_it(self):
        shared = self.mine.share(self.old, 1, "crew", approved=True)
        self.assertTrue(records.summary(shared)["unverified"])
        self.assertNotIn("unverified", records.summary(self.mine.confirm(self.old, 2, approved=True)))
        other = self.saved("fact", confirmed=91)
        self.assertNotIn("unverified", records.summary(self.mine.update(other, 1, body="Still true.")))
        self.assertNotIn("unverified)", self.mine.index())

    def test_an_export_holds_no_mark_and_imports_back_still_stale(self):
        text = records.export_json(MINE, self.mine.export())
        self.assertNotIn('"unverified"', text)
        self.assertEqual({m["id"] for m in json.loads(text)["memories"]}, {self.old, self.new})
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(text, encoding="utf-8")
            docs, _ = memimport.read(target)
        self.store.docs.clear()
        self.mine.import_memories(docs)
        self.assertEqual(self.marks(self.mine.recall("")), {self.old: True, self.new: None})


if __name__ == "__main__":
    unittest.main(verbosity=2)
