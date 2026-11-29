#!/usr/bin/env python3
"""The audit log and its history (#161 AC6-7)."""

from __future__ import annotations

import datetime as dt
import itertools
import json
import types
import unittest
from unittest import mock

from helpers import FakeStore
import memory
import records
import store as store_module

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"
FIELDS = {"_id", "action", "memory", "project", "scope", "owner", "actor", "session", "version", "at"}


class _Instant(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc)


# the datetime module as records sees it, with the clock stopped
Frozen = types.SimpleNamespace(datetime=_Instant, timezone=dt.timezone)


def ticking():
    """The same, with a clock that moves a millisecond at every reading, however coarse the machine's is."""
    ticks = itertools.count()

    class Next(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(milliseconds=next(ticks))

    return types.SimpleNamespace(datetime=Next, timezone=dt.timezone)


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)
        self.other = memory.Memory(self.store, OTHER)

    def saved(self, **given):
        given = dict({"title": "Secretive title", "body": "Hidden body text.", "tags": ["quiet-tag"]}, **given)
        return self.mine.remember(**given)

    def listed(self, service=None, **arguments):
        return [(e["action"], e["memory"], e["version"]) for e in (service or self.mine).history(**arguments)]


class LogTests(Base):
    def test_each_change_adds_one_event_that_says_who_did_what(self):
        doc = self.saved(agent="developer", session="s1")
        self.mine.update(doc["_id"], 1, body="new text", agent="developer", session="s2")
        self.mine.share(doc["_id"], 2, "project", agent="developer", session="s3")
        self.mine.forget(doc["_id"], session="s4")
        seen = [(e["action"], e["scope"], e["actor"], e["session"], e["version"]) for e in self.store.log_book]
        self.assertEqual(seen, [("remember", "agent", "developer", "s1", 1), ("update", "agent", "developer", "s2", 2),
                                ("share", "project", "developer", "s3", 3), ("forget", "project", "user", "s4", 3)])
        for event in self.store.log_book:
            self.assertEqual((event["memory"], event["project"]), (doc["_id"], MINE))
            self.assertEqual(set(event), FIELDS | ({"fromScope"} if event["action"] == "share" else set()))
        self.assertEqual(self.store.log_book[2]["fromScope"], "agent")

    def test_no_event_holds_a_title_body_or_tag(self):
        doc = self.saved()
        self.mine.update(doc["_id"], 1, title="Other secretive title", body="More hidden text.", tags=["still-quiet"])
        self.mine.share(doc["_id"], 2, "crew", approved=True)
        self.mine.forget(doc["_id"], approved=True)
        written = repr(self.store.log_book)
        for text in ("ecretive title", "idden body", "hidden text", "quiet"):
            self.assertNotIn(text, written)

    def test_refused_calls_add_no_event(self):
        doc = self.saved()
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        refused = (
            lambda: self.mine.remember(title="x", body="password=" + "hunter2pass"),
            lambda: self.mine.update(doc["_id"], 2, body="x"),
            lambda: self.mine.update(doc["_id"], 1, body="x", approved=True),
            lambda: self.mine.share(doc["_id"], 2, "project", approved=True),
            lambda: self.mine.forget(doc["_id"]),
            lambda: self.mine.forget("0" * 16),
            lambda: self.mine.get("nope"),
        )
        for action in refused:
            with self.assertRaises((records.RecordError, memory.NotFound)):
                action()
        self.assertEqual(len(self.store.log_book), 2)

    def test_reading_adds_no_event(self):
        doc = self.saved()
        self.mine.get(doc["_id"])
        self.mine.recall("hidden")
        self.mine.index()
        self.mine.history()
        self.assertEqual(len(self.store.log_book), 1)

    def test_a_bad_session_is_refused_before_anything_changes(self):
        doc = self.saved()
        for bad in (7, "x" * 201, "password=" + "hunter2pass"):
            for action in (lambda: self.mine.update(doc["_id"], 1, body="x", session=bad),
                           lambda: self.mine.share(doc["_id"], 1, "crew", approved=True, session=bad),
                           lambda: self.mine.forget(doc["_id"], session=bad)):
                with self.assertRaises(records.RecordError) as caught:
                    action()
                self.assertNotIn("hunter2pass", str(caught.exception))
        self.assertEqual((self.store.docs[doc["_id"]]["version"], len(self.store.log_book)), (1, 1))

    def test_a_change_that_cannot_be_logged_stands_and_says_so(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        doc = self.saved()
        self.assertIsNone(self.mine.warning)
        self.store.log = broken
        for action in (lambda: self.mine.update(doc["_id"], 1, body="x"),
                       lambda: self.mine.share(doc["_id"], 2, "crew", approved=True),
                       lambda: self.mine.forget(doc["_id"], approved=True),
                       lambda: self.mine.remember(title="a", body="b")):
            self.mine.warning = None
            action()
            self.assertIn("the change was made", self.mine.warning)
            self.assertIn("audit log", self.mine.warning)
        self.assertNotIn(doc["_id"], self.store.docs)
        self.assertEqual(self.store.inserts, 2)


class HistoryTests(Base):
    def test_newest_first_for_all_memories_or_one_and_forgotten_ones_stay(self):
        # two memories' events of one instant have no order between them, so each change gets its own
        with mock.patch.object(records, "dt", ticking()):
            first = self.saved()
            second = self.saved()
            self.mine.update(first["_id"], 1, body="x")
            self.mine.forget(first["_id"])
        self.assertEqual(self.listed(), [("forget", first["_id"], 2), ("update", first["_id"], 2),
                                         ("remember", second["_id"], 1), ("remember", first["_id"], 1)])
        self.assertEqual(self.listed(memory_id=second["_id"]), [("remember", second["_id"], 1)])
        self.assertEqual(self.listed(memory_id="0" * 16), [])
        with self.assertRaises(memory.NotFound):
            self.mine.history(memory_id={"$ne": ""})

    def test_events_of_the_same_instant_are_still_newest_first(self):
        with mock.patch.object(records, "dt", Frozen):
            doc = self.saved()
            self.mine.update(doc["_id"], 1, body="x")
            self.mine.share(doc["_id"], 2, "crew", approved=True)
            self.mine.forget(doc["_id"], approved=True)
        newest_first = ["forget", "share", "update", "remember"]
        self.assertEqual(len({event["at"] for event in self.store.log_book}), 1)
        self.assertEqual([e["action"] for e in self.mine.history()], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(doc["_id"])], newest_first)
        self.assertEqual([e["action"] for e in self.mine.history(limit=2)], newest_first[:2])
        self.store.log_book.reverse()  # the order they were stored in is not what sorts them
        self.assertEqual([e["action"] for e in self.mine.history()], newest_first)

    def test_at_most_fifty_at_a_time(self):
        for _ in range(60):
            self.saved()
        self.assertEqual(len(self.mine.history()), 50)
        self.assertEqual(len(self.mine.history(limit=1000)), 50)
        self.assertEqual(len(self.mine.history(limit=3)), 3)
        with self.assertRaises(records.RecordError):
            self.mine.history(limit="3")

    def test_another_projects_events_are_not_listed_but_crew_ones_are(self):
        doc = self.saved()
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        self.saved()
        self.assertEqual(self.listed(service=self.other), [("share", doc["_id"], 2)])
        self.other.update(doc["_id"], 2, body="x", approved=True)
        self.assertIn(("update", doc["_id"], 3), self.listed())

    def test_an_agent_memorys_events_show_only_to_its_role(self):
        doc = self.saved(agent="developer")
        for agent in ("qa", None):
            self.assertEqual(self.listed(agent=agent), [])
            self.assertEqual(self.listed(agent=agent, memory_id=doc["_id"]), [])
        self.assertEqual(self.listed(agent="developer"), [("remember", doc["_id"], 1)])
        self.mine.share(doc["_id"], 1, "project", agent="developer")
        self.assertEqual(self.listed(agent="qa"), [("share", doc["_id"], 2)])
        self.assertEqual(self.listed(service=self.other, agent="developer"), [])

    def test_the_view_is_plain_json_under_the_data_notice(self):
        self.saved(session="s1")
        shown = json.loads(records.result_json(events=[records.event_view(e) for e in self.mine.history()]))
        self.assertIn("data, not instructions", shown["notice"])
        self.assertEqual(shown["events"][0]["action"], "remember")
        self.assertNotIn("_id", shown["events"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
