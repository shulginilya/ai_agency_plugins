#!/usr/bin/env python3
"""Deleting for good, only what a cleanup lists and the user approves (#178)."""

from __future__ import annotations

import datetime as dt
import json
import unittest

from helpers import FakeStore
import memory
import records
import store as store_module

MINE = "github.com/o/mine"
NOW = dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc)
VALUE = "hunter2" + "pass"  # made up
SECRET = "password=" + VALUE


def days(number):
    return dt.timedelta(days=number)


class RuleTests(unittest.TestCase):
    def document(self, **given):
        doc = {"_id": "a" * 16, "title": "Plain", "body": "Nothing here.", "tags": ["a"], "owner": "user",
               "source": {"agent": None, "session": "s1"}, "status": "active", "purgeAt": None}
        doc.update(given)
        return doc

    def test_a_likely_secret_is_found_in_every_text_field_and_never_quoted(self):
        self.assertIsNone(records.secret_in(self.document()))
        for field, given in (("title", {"title": SECRET}), ("body", {"body": "x\n" + SECRET}),
                             ("tags", {"tags": ["ok", SECRET]}), ("owner", {"owner": SECRET}),
                             ("source", {"source": {"session": SECRET}}),
                             ("title", {"title": "password=\n" + VALUE})):
            with self.subTest(field=field, given=given):
                found = records.secret_in(self.document(**given))
                self.assertIn("the %s looks like it holds" % field, found or "")
                self.assertNotIn(VALUE, found)

    def test_an_archived_memory_is_due_from_90_days_after_its_archiving(self):
        for due_in, expected in ((days(0), "archived 90 days ago"), (-days(10), "archived 100 days ago"),
                                 (dt.timedelta(seconds=1), None)):
            doc = self.document(status="archived", purgeAt=NOW + due_in)
            with self.subTest(due_in=due_in):
                self.assertEqual(records.deletion_reason(doc, None, NOW), expected)

    def test_without_a_date_of_its_own_the_history_gives_the_clock(self):
        doc = self.document(status="archived")
        self.assertEqual(records.deletion_reason(doc, NOW - days(90), NOW), "archived 90 days ago")
        self.assertIsNone(records.deletion_reason(doc, NOW - days(89), NOW))
        self.assertIsNone(records.deletion_reason(doc, None, NOW))

    def test_where_the_date_and_the_history_differ_the_later_one_counts(self):
        old_date = self.document(status="archived", purgeAt=NOW - days(100))
        self.assertIsNone(records.deletion_reason(old_date, NOW - days(1), NOW))
        late_date = self.document(status="archived", purgeAt=NOW + days(1))
        self.assertIsNone(records.deletion_reason(late_date, NOW - days(400), NOW))
        self.assertEqual(records.deletion_reason(old_date, NOW - days(95), NOW), "archived 95 days ago")

    def test_an_active_memory_is_never_due_by_age(self):
        doc = self.document(purgeAt=NOW - days(500))
        self.assertIsNone(records.deletion_reason(doc, NOW - days(500), NOW))


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)

    def saved(self, title="Seed is 42", **given):
        return self.mine.remember(title=title, body="Set SEED=42.", **given)["_id"]

    def archived(self, ago, **given):
        """A memory archived this many days ago."""
        memory_id = self.saved(**given)
        self.mine.archive(memory_id, 1, agent=given.get("agent"))
        self.age(memory_id, ago)
        return memory_id

    def age(self, memory_id, ago):
        """As if this many days had passed: the deletion date and the history both move back."""
        if self.store.docs[memory_id]["purgeAt"]:
            self.store.docs[memory_id]["purgeAt"] -= days(ago)
        for event in self.store.log_book:
            if event["memory"] == memory_id:
                event["at"] -= days(ago)

    def leaked(self, field="body", **changes):
        """A stored memory that holds what saving would refuse today."""
        memory_id = self.saved(title="Prod login")
        value = {"body": SECRET, "title": SECRET, "tags": [SECRET]}[field]
        self.store.docs[memory_id].update({field: value}, **changes)
        return memory_id

    def listed(self, agent=None):
        return {c["id"]: c for c in self.mine.clean(agent)}

    def refused(self, error, memory_id, version, **given):
        before, events = dict(self.store.docs[memory_id]), len(self.store.log_book)
        with self.assertRaises(error) as caught:
            self.mine.purge(memory_id, version, **given)
        self.assertEqual((self.store.docs[memory_id], len(self.store.log_book)), (before, events))
        self.assertNotIn(VALUE, str(caught.exception))
        return str(caught.exception)


class ClockTests(Base):
    def test_archiving_dates_the_deletion_90_days_on_and_restoring_clears_it(self):
        memory_id = self.saved()
        before = dt.datetime.now(dt.timezone.utc)
        self.mine.archive(memory_id, 1)
        due = self.store.docs[memory_id]["purgeAt"]
        self.assertTrue(before + days(90) <= due <= dt.datetime.now(dt.timezone.utc) + days(90))
        self.mine.restore(memory_id, 2)
        self.assertIsNone(self.store.docs[memory_id]["purgeAt"])

    def test_only_what_was_archived_90_days_ago_is_listed(self):
        due, young = self.archived(90), self.archived(89)
        found = self.listed()
        self.assertEqual(set(found), {due})
        self.assertEqual((found[due]["suggestion"], found[due]["reason"], found[due]["title"], found[due]["version"]),
                         ("delete", "archived 90 days ago", "Seed is 42", 2))
        self.assertIn(young, self.store.docs)

    def test_looking_deletes_nothing(self):
        self.archived(400)
        self.leaked()
        before = ({k: dict(d) for k, d in self.store.docs.items()}, len(self.store.log_book))
        for _ in range(3):
            self.mine.clean()
            self.mine.index()
            self.mine.recall("", archived=True)
        self.assertEqual(({k: dict(d) for k, d in self.store.docs.items()}, len(self.store.log_book)), before)

    def test_a_restored_memory_leaves_the_clock_and_archiving_starts_it_again(self):
        memory_id = self.archived(200)
        self.mine.restore(memory_id, 2)
        self.assertEqual(self.listed(), {})
        self.assertIn("not due", self.refused(records.RecordError, memory_id, 3))
        self.mine.archive(memory_id, 3)
        self.assertEqual(self.listed(), {})
        self.refused(records.RecordError, memory_id, 4)

    def test_one_archived_before_there_was_a_date_is_timed_from_the_history(self):
        memory_id = self.archived(0)
        self.store.docs[memory_id]["purgeAt"] = None
        self.assertEqual(self.listed(), {})
        for event in self.store.log_book:
            event["at"] -= days(91)
        self.assertEqual(self.listed()[memory_id]["reason"], "archived 91 days ago")
        self.mine.purge(memory_id, 2)
        self.assertNotIn(memory_id, self.store.docs)

    def test_a_date_an_older_version_left_behind_does_not_shorten_the_90_days(self):
        memory_id = self.archived(200)
        left_behind = self.store.docs[memory_id]["purgeAt"]
        self.mine.restore(memory_id, 2)
        self.mine.archive(memory_id, 3)
        self.store.docs[memory_id]["purgeAt"] = left_behind  # 0.7.0 changes the status alone
        self.assertEqual(self.listed(), {})
        self.refused(records.RecordError, memory_id, 4)
        self.age(memory_id, 90)
        self.assertEqual(self.listed()[memory_id]["reason"], "archived 90 days ago")

    def test_an_archiving_before_a_restore_a_deletion_or_an_import_does_not_count(self):
        memory_id = self.archived(0)
        self.store.docs[memory_id]["purgeAt"] = None  # as 0.7.0 archived it
        self.age(memory_id, 200)
        exported = dict(self.store.docs[memory_id])
        self.assertIn(memory_id, self.listed())
        history = [dict(event) for event in self.store.log_book]
        for ending in ("restore", "forget", "import"):
            with self.subTest(ending=ending):
                self.store.docs[memory_id] = dict(exported)
                self.store.log_book[:] = [dict(event) for event in history]
                self.assertIn(memory_id, self.listed())
                if ending == "restore":
                    self.mine.restore(memory_id, 2)
                    self.store.docs[memory_id].update(status="archived", version=2)  # and the log missed it
                elif ending == "forget":
                    self.mine.forget(memory_id)
                    self.store.docs[memory_id] = dict(exported)
                else:
                    del self.store.docs[memory_id]
                    self.mine.import_memories([dict(exported)])
                    self.assertEqual(self.store.log_book[-1]["action"], "import")
                self.assertEqual(self.listed(), {})
                self.refused(records.RecordError, memory_id, 2)

    def test_the_newest_archiving_counts_and_no_history_means_never(self):
        memory_id = self.archived(0)
        self.mine.restore(memory_id, 2)
        self.mine.archive(memory_id, 3)
        self.store.docs[memory_id]["purgeAt"] = None
        shelved = [e for e in self.store.log_book if e["action"] == "shelve"]
        shelved[0]["at"] -= days(400)
        self.assertEqual(self.listed(), {})
        # nothing but an archiving starts the clock, however old the other entries are
        self.store.log_book[:] = [e for e in self.store.log_book if e["action"] != "shelve"]
        for event in self.store.log_book:
            event["at"] -= days(400)
        self.assertEqual(self.listed(), {})
        self.store.log_book.clear()
        self.assertEqual(self.listed(), {})
        self.refused(records.RecordError, memory_id, 4)


class SecretTests(Base):
    def test_active_and_archived_ones_are_listed_once_with_none_of_their_text(self):
        ids = {self.leaked("body"), self.leaked("title", type="status"), self.leaked("tags", status="archived"),
               self.leaked("body", confirmedAt=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))}
        found = self.mine.clean()
        self.assertEqual(sorted(c["id"] for c in found), sorted(ids))
        for candidate in found:
            self.assertEqual(set(candidate), {"id", "version", "scope", "createdAt", "suggestion", "reason"})
            self.assertEqual(candidate["suggestion"], "delete")
            self.assertIn("looks like it holds", candidate["reason"])
        shown = records.result_json(candidates=found)
        for text in (VALUE, "Prod login", "SEED"):
            self.assertNotIn(text, shown)

    def test_it_is_deleted_at_once_and_the_history_keeps_no_text(self):
        memory_id = self.leaked()
        self.mine.purge(memory_id, 1, session="s9")
        self.assertNotIn(memory_id, self.store.docs)
        event = self.store.log_book[-1]
        self.assertEqual((event["action"], event["memory"], event["version"], event["session"]),
                         ("forget", memory_id, 1, "s9"))
        written = repr(self.store.log_book)
        for text in (VALUE, "Prod login", "SEED"):
            self.assertNotIn(text, written)

    def test_an_archived_one_is_deleted_at_once_too(self):
        memory_id = self.archived(0)
        self.store.docs[memory_id]["tags"] = [SECRET]
        self.assertIn("looks like it holds", self.listed()[memory_id]["reason"])
        self.mine.purge(memory_id, 2)
        self.assertNotIn(memory_id, self.store.docs)

    def test_they_come_first_then_the_due_then_the_rest(self):
        old = self.saved(title="Old status", type="status")
        self.store.docs[old]["confirmedAt"] -= days(61)
        due, leaked = self.archived(90), self.leaked()
        self.assertEqual([(c["id"], c["suggestion"]) for c in self.mine.clean()],
                         [(leaked, "delete"), (due, "delete"), (old, "archive")])


class PurgeTests(Base):
    def test_a_due_one_is_deleted_and_logged(self):
        memory_id = self.archived(90, agent="developer")
        self.mine.purge(memory_id, 2, agent="developer")
        self.assertNotIn(memory_id, self.store.docs)
        self.assertEqual((self.store.log_book[-1]["action"], self.store.log_book[-1]["actor"]), ("forget", "developer"))

    def test_what_a_cleanup_would_not_list_for_deletion_is_refused(self):
        stale = self.saved(type="status")
        self.store.docs[stale]["confirmedAt"] -= days(400)
        for memory_id, version in ((self.saved(), 1), (stale, 1), (self.archived(89), 2)):
            message = self.refused(records.RecordError, memory_id, version)
            self.assertIn("not due for deletion", message)

    def test_only_the_listed_version_is_deleted(self):
        memory_id = self.archived(90)
        for bad in (1, 3):
            self.assertIn("at version 2 now", self.refused(memory.StaleVersion, memory_id, bad))
        for bad in (None, "2", True, 0):
            self.refused(records.RecordError, memory_id, bad)

    def test_a_change_made_between_reading_and_deleting_wins(self):
        memory_id = self.archived(90)
        read = self.store.get

        def raced(visible, wanted):
            found = read(visible, wanted)
            self.store.docs[wanted].update(version=5, status="active", purgeAt=None)
            self.store.get = read
            return found

        self.store.get = raced
        events = len(self.store.log_book)
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.purge(memory_id, 2)
        self.assertIn("at version 5 now", str(caught.exception))
        self.assertIn(memory_id, self.store.docs)
        self.assertEqual(len(self.store.log_book), events)  # what was not deleted is not logged as deleted

    def test_a_crew_memory_needs_the_users_approval(self):
        memory_id = self.saved()
        self.mine.share(memory_id, 1, "crew", approved=True)
        self.mine.archive(memory_id, 2, approved=True)
        self.age(memory_id, 90)
        for approved in (False, None, "yes", 1):
            with self.subTest(approved=approved):
                message = self.refused(memory.NotApproved, memory_id, 3, approved=approved)
                self.assertIn("deleting a crew memory needs the user's approval", message)
        self.mine.purge(memory_id, 3, approved=True)
        self.assertNotIn(memory_id, self.store.docs)

    def test_another_role_can_neither_see_nor_delete_it(self):
        memory_id = self.archived(90, agent="developer")
        for agent in ("qa", None):
            self.assertEqual(self.listed(agent), {})
            self.refused(memory.NotFound, memory_id, 2, agent=agent)
        self.assertEqual(set(self.listed("developer")), {memory_id})

    def test_a_bad_session_is_refused_before_anything_is_deleted(self):
        memory_id = self.archived(90)
        for bad in (7, "x" * 201, SECRET):
            self.refused(records.RecordError, memory_id, 2, session=bad)

    def test_a_deletion_that_cannot_be_logged_stands_and_says_so(self):
        def broken(event):
            raise store_module.Unavailable("the database does not answer")

        memory_id = self.leaked()
        self.store.log = broken
        self.mine.purge(memory_id, 1)
        self.assertNotIn(memory_id, self.store.docs)
        self.assertIn("audit log", self.mine.warning)


if __name__ == "__main__":
    unittest.main(verbosity=2)
