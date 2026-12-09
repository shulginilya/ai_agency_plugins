#!/usr/bin/env python3
"""Reviewing old memories, archiving them and getting them back (#165)."""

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


class RuleTests(unittest.TestCase):
    def suggested(self, type, days, used=None, pinned=False):
        doc = {"type": type, "confirmedAt": NOW - dt.timedelta(days=days), "pinned": pinned,
               "usedAt": None if used is None else NOW - dt.timedelta(days=used)}
        found = records.cleanup_advice(doc, NOW)
        return found and found[0]

    def test_a_status_is_proposed_for_archive_after_30_stale_days(self):
        self.assertEqual([self.suggested("status", days) for days in (1, 30, 59, 60, 400)],
                         [None, None, None, "archive", "archive"])
        self.assertEqual(self.suggested("status", 60, used=0), "archive")

    def test_a_stale_fact_or_reference_is_for_review_however_old(self):
        for type in ("fact", "reference"):
            with self.subTest(type=type):
                self.assertEqual([self.suggested(type, days) for days in (89, 90, 4000)], [None, "review", "review"])
                self.assertIsNone(self.suggested(type, 4000, used=89))

    def test_preferences_feedback_and_pinned_memories_are_never_listed(self):
        for type in ("preference", "feedback"):
            self.assertIsNone(self.suggested(type, 4000))
        for type in records.TYPES:
            self.assertIsNone(self.suggested(type, 4000, pinned=True))

    def test_the_reason_says_how_long(self):
        old = {"type": "status", "confirmedAt": NOW - dt.timedelta(days=75), "usedAt": None, "pinned": False}
        self.assertEqual(records.cleanup_advice(old, NOW)[1], "a status not confirmed for 75 days")
        old = {"type": "fact", "confirmedAt": NOW - dt.timedelta(days=200),
               "usedAt": NOW - dt.timedelta(days=120), "pinned": False}
        self.assertEqual(records.cleanup_advice(old, NOW)[1], "a fact neither confirmed nor read for 120 days")


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)

    def saved(self, type="fact", days=0, title="Seed is 42", **given):
        doc = self.mine.remember(title=title, body="Set SEED=42.", type=type, tags=["seed"], **given)
        self.store.docs[doc["_id"]]["confirmedAt"] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        return doc["_id"]

    def kept(self, memory_id):
        return dict(self.store.docs[memory_id])

    def untouched(self, memory_id, error, action):
        before, events = self.kept(memory_id), len(self.store.log_book)
        with self.assertRaises(error) as caught:
            action()
        self.assertEqual((self.kept(memory_id), len(self.store.log_book)), (before, events))
        return str(caught.exception)


class CleanTests(Base):
    def test_a_cleanup_reads_the_log_once_however_many_memories_are_archived(self):
        for n in range(5):
            self.mine.archive(self.saved(title="Kestrel %d" % n), 1)
        events = []
        self.store.events = lambda *a: events.append(a) or []  # the per-memory read it no longer does
        self.mine.clean()
        self.assertEqual((self.store.last_event_reads, events), (1, []))

    def test_the_dry_run_lists_each_candidate_and_changes_nothing(self):
        old_fact = self.saved("fact", 100, title="Old fact")
        older_status = self.saved("status", 90, title="Older status")
        old_status = self.saved("status", 61, title="Old status")
        self.saved("status", 31, title="Only just stale")
        self.saved("preference", 900, title="Preference")
        self.saved("fact", 1, title="Fresh")
        before = {key: dict(doc) for key, doc in self.store.docs.items()}
        events = len(self.store.log_book)
        found = self.mine.clean()
        self.assertEqual([(c["id"], c["suggestion"]) for c in found],
                         [(older_status, "archive"), (old_status, "archive"), (old_fact, "review")])
        first = found[0]
        self.assertEqual((first["version"], first["title"], first["scope"], first["type"], first["reason"]),
                         (1, "Older status", "project", "status", "a status not confirmed for 90 days"))
        self.assertEqual(({k: dict(d) for k, d in self.store.docs.items()}, len(self.store.log_book)),
                         (before, events))

    def test_a_roles_own_memory_is_listed_only_to_it(self):
        own = self.saved("status", 61, agent="developer")
        self.assertEqual(self.mine.clean(), [])
        self.assertEqual([c["id"] for c in self.mine.clean("developer")], [own])

    def test_an_archived_one_is_not_listed_again(self):
        memory_id = self.saved("status", 61)
        self.mine.archive(memory_id, 1)
        self.assertEqual(self.mine.clean(), [])


class ArchiveTests(Base):
    def test_archiving_changes_only_the_status_and_version_and_logs_it(self):
        memory_id = self.saved("status", 61)
        before = self.kept(memory_id)
        done = self.mine.archive(memory_id, 1, session="s1")
        after = self.kept(memory_id)
        self.assertIsNotNone(after["purgeAt"])  # the deletion date, which test_purge holds
        self.assertEqual(after, dict(before, status="archived", version=2, purgeAt=after["purgeAt"]))
        self.assertEqual(done["version"], 2)
        event = self.store.log_book[-1]
        self.assertEqual((event["action"], event["memory"], event["version"], event["session"]),
                         ("shelve", memory_id, 2, "s1"))
        self.assertEqual(len(self.store.log_book), 2)

    def test_restoring_brings_it_back_unchanged_and_logs_it(self):
        memory_id = self.saved("status", 61, agent="developer")
        before = self.kept(memory_id)
        self.mine.archive(memory_id, 1, agent="developer")
        self.mine.restore(memory_id, 2, agent="developer", session="s2")
        self.assertEqual(self.kept(memory_id), dict(before, version=3))
        event = self.store.log_book[-1]
        self.assertEqual((event["action"], event["actor"], event["session"]), ("restore", "developer", "s2"))
        self.assertEqual(self.mine.get(memory_id, agent="developer")["body"], "Set SEED=42.")

    def test_only_the_listed_version_is_archived_or_restored(self):
        memory_id = self.saved()
        for version in (1, 2, 3):
            self.mine.update(memory_id, version, body="moved on %d" % version)
        for action in (self.mine.archive, self.mine.restore):
            if action == self.mine.restore:
                self.mine.archive(memory_id, 4)
                self.mine.restore(memory_id, 5)
                self.mine.archive(memory_id, 6)
            current = self.kept(memory_id)["version"]
            message = self.untouched(memory_id, memory.StaleVersion, lambda: action(memory_id, 1))
            self.assertIn("at version %d now" % current, message)
            for bad in (None, str(current), True, 0):
                self.untouched(memory_id, records.RecordError, lambda: action(memory_id, bad))

    def test_a_change_made_between_reading_and_writing_is_not_overwritten(self):
        memory_id = self.saved("status", 61)
        read = self.store.get

        def raced(visible, wanted):
            found = read(visible, wanted)
            self.store.docs[wanted]["version"] = 4  # three other writes
            self.store.get = read
            return found

        self.store.get = raced
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.archive(memory_id, 1)
        self.assertIn("at version 4 now", str(caught.exception))
        self.assertEqual((self.kept(memory_id)["status"], len(self.store.log_book)), ("active", 1))

    def test_doing_it_twice_is_refused(self):
        memory_id = self.saved()
        message = self.untouched(memory_id, records.RecordError, lambda: self.mine.restore(memory_id, 1))
        self.assertIn("not archived", message)
        self.mine.archive(memory_id, 1)
        message = self.untouched(memory_id, records.RecordError, lambda: self.mine.archive(memory_id, 2))
        self.assertIn("already archived", message)

    def test_a_crew_memory_needs_the_users_approval_both_ways(self):
        memory_id = self.saved()
        self.mine.share(memory_id, 1, "crew", approved=True)
        for action, version, word in ((self.mine.archive, 2, "archiving"), (self.mine.restore, 3, "restoring")):
            for approved in (False, None, "yes", 1):
                with self.subTest(word=word, approved=approved):
                    message = self.untouched(memory_id, memory.NotApproved,
                                             lambda: action(memory_id, version, approved=approved))
                    self.assertIn("%s a crew memory needs the user's approval" % word, message)
            self.assertEqual(action(memory_id, version, approved=True)["version"], version + 1)

    def test_another_role_cannot_archive_or_restore_it(self):
        memory_id = self.saved(agent="developer")
        for agent in ("qa", None):
            self.untouched(memory_id, memory.NotFound, lambda: self.mine.archive(memory_id, 1, agent=agent))
        self.mine.archive(memory_id, 1, agent="developer")
        self.assertEqual(self.store.log_book[-1]["actor"], "developer")
        for agent in ("qa", None):
            self.untouched(memory_id, memory.NotFound, lambda: self.mine.restore(memory_id, 2, agent=agent))

    def test_a_bad_session_is_refused_before_anything_changes(self):
        memory_id = self.saved()
        for bad in (7, "x" * 201, "password=" + "hunter2pass"):
            self.untouched(memory_id, records.RecordError, lambda: self.mine.archive(memory_id, 1, session=bad))

    def test_a_change_that_cannot_be_logged_stands_and_says_so(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        memory_id = self.saved()
        self.store.log = broken
        for action, version, status in ((self.mine.archive, 1, "archived"), (self.mine.restore, 2, "active")):
            self.mine.warning = None
            action(memory_id, version)
            self.assertEqual(self.kept(memory_id)["status"], status)
            self.assertIn("audit log", self.mine.warning)

    def test_a_forget_of_the_same_instant_is_still_listed_first(self):
        with mock.patch.object(records, "dt", Frozen):
            doc = self.mine.remember(title="Seed", body="1")
            self.mine.archive(doc["_id"], 1)
            self.mine.restore(doc["_id"], 2)
            self.mine.forget(doc["_id"])
            other = self.mine.remember(title="Other", body="1")
            self.mine.archive(other["_id"], 1)
            self.mine.forget(other["_id"])
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])],
                         ["forget", "restore", "shelve", "remember"])
        self.assertEqual([e["action"] for e in self.mine.history(other["_id"])], ["forget", "shelve", "remember"])


class HiddenTests(Base):
    def setUp(self):
        super().setUp()
        self.live = self.saved(title="Live seed")
        self.away = self.saved(title="Old seed")
        self.mine.archive(self.away, 1)

    def found(self, **given):
        return [d["_id"] for d in self.mine.recall(**given)]

    def test_search_the_list_and_the_count_leave_it_out(self):
        for query in ("seed", "", None):
            with self.subTest(query=query):
                self.assertEqual(self.found(query=query), [self.live])
        self.assertNotIn(self.away, self.mine.index())
        self.assertIn("memory: 1 saved", self.mine.index())
        self.assertEqual(self.mine.count(), 1)

    def test_with_only_archived_ones_the_list_says_there_are_none(self):
        self.mine.archive(self.live, 1)
        self.assertIn("no memories saved", self.mine.index())

    def test_recall_lists_the_archived_ones_when_asked_and_marks_them(self):
        for query in ("seed", ""):
            with self.subTest(query=query):
                found = self.mine.recall(query, archived=True)
                self.assertEqual([d["_id"] for d in found], [self.away])
                self.assertTrue(records.summary(found[0])["archived"])
        self.assertNotIn("archived", records.summary(self.mine.recall("")[0]))
        for bad in ("yes", 1, None):
            with self.assertRaises(records.RecordError):
                self.mine.recall("", archived=bad)

    def test_it_cannot_be_read_or_changed_until_it_is_restored(self):
        for action in (lambda: self.mine.get(self.away), lambda: self.mine.update(self.away, 2, body="x"),
                       lambda: self.mine.confirm(self.away, 2), lambda: self.mine.share(self.away, 2, "crew",
                                                                                       approved=True)):
            message = self.untouched(self.away, records.RecordError, action)
            self.assertIn("that memory is archived: restore it", message)

    def test_forget_still_deletes_it(self):
        self.mine.forget(self.away)
        self.assertNotIn(self.away, self.store.docs)

    def test_an_export_holds_it_marked_and_an_import_keeps_it_archived(self):
        text = records.export_json(MINE, self.mine.export())
        statuses = {m["id"]: m["status"] for m in json.loads(text)["memories"]}
        self.assertEqual(statuses, {self.live: "active", self.away: "archived"})
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "m.json"
            target.write_text(text, encoding="utf-8")
            docs, code = memimport.read(target)
        self.store.docs.clear()
        preview = records.import_preview("m.json", self.mine.plan_import(docs), code)
        lines = {line.split("]")[0].split("[")[1]: line for line in preview.splitlines() if line.startswith("  - [")}
        self.assertIn("archived", lines[self.away])
        self.assertNotIn("archived", lines[self.live])
        self.mine.import_memories(docs)
        self.assertEqual({i: d["status"] for i, d in self.store.docs.items()}, statuses)
        self.assertEqual(self.found(query=""), [self.live])


if __name__ == "__main__":
    unittest.main(verbosity=2)
