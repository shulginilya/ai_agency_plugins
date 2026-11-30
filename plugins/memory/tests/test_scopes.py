#!/usr/bin/env python3
"""Roles and scopes: who a memory is saved for and who sees it (#161 AC1-2)."""

from __future__ import annotations

import datetime as dt
import unittest

from helpers import FakeStore
import memory
import records

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)
        self.other = memory.Memory(self.store, OTHER)

    def saved(self, agent=None, title="Seed is 42", service=None):
        return (service or self.mine).remember(title=title, body="Set SEED=42.", agent=agent)

    def assert_hidden(self, service, memory_id, agent=None):
        self.assertEqual(service.recall("seed", agent=agent), [])
        self.assertEqual(service.recall("", agent=agent), [])
        unknown = self.message(lambda: service.get("0" * 16, agent=agent))
        for action in (service.get, service.forget):
            self.assertEqual(self.message(lambda: action(memory_id, agent=agent)), unknown)
        self.assertIn(memory_id, self.store.docs)

    def message(self, action):
        with self.assertRaises(memory.NotFound) as caught:
            action()
        return str(caught.exception)


class SavingTests(Base):
    def test_a_role_saves_an_agent_memory_it_owns(self):
        doc = self.saved(agent="developer")
        self.assertEqual((doc["scope"], doc["owner"], doc["source"]["agent"]), ("agent", "developer", "developer"))

    def test_no_role_and_the_role_user_save_a_project_memory(self):
        for agent in (None, "user", "User"):
            with self.subTest(agent=agent):
                doc = self.saved(agent=agent)
                self.assertEqual((doc["scope"], doc["owner"], doc["source"]["agent"]), ("project", "user", None))

    def test_a_role_is_compared_without_case(self):
        doc = self.saved(agent="Developer")
        self.assertEqual(doc["owner"], "developer")
        self.assertEqual(self.mine.get(doc["_id"], agent="DEVELOPER")["_id"], doc["_id"])

    def test_the_shortest_and_longest_roles_are_accepted(self):
        for agent in ("q", "a" * 50, "code-reviewer", "qa_2"):
            with self.subTest(agent=agent):
                self.assertEqual(self.saved(agent=agent)["owner"], agent)

    def test_anything_else_is_refused_and_nothing_is_saved(self):
        for bad in ("", "a" * 51, "code reviewer", "dev$", "dev\n", {"$ne": ""}, 7):
            with self.subTest(bad=bad):
                with self.assertRaises(records.RecordError):
                    self.saved(agent=bad)
        self.assertEqual(self.store.inserts, 0)

    def test_a_token_shaped_role_is_refused_without_being_echoed(self):
        token = "ghp_" + "a1B2" * 9
        for action in (lambda: self.saved(agent=token), lambda: self.mine.recall("", agent=token)):
            with self.assertRaises(records.SecretFound) as caught:
                action()
            self.assertNotIn(token, str(caught.exception))
        self.assertEqual(self.store.inserts, 0)


class VisibilityTests(Base):
    def test_a_role_sees_its_own_memory_and_the_projects(self):
        own = self.saved(agent="developer")
        shared = self.saved(title="Seed rule")
        self.assertEqual({d["_id"] for d in self.mine.recall("", agent="developer")}, {own["_id"], shared["_id"]})
        self.assertEqual({d["_id"] for d in self.mine.recall("seed", agent="developer")},
                         {own["_id"], shared["_id"]})

    def test_another_role_and_no_role_see_nothing_of_it(self):
        own = self.saved(agent="developer")
        for agent in ("qa", None):
            with self.subTest(agent=agent):
                self.assert_hidden(self.mine, own["_id"], agent=agent)
                self.assertNotIn(own["_id"], self.mine.index())

    def test_neither_project_nor_agent_memories_cross_projects(self):
        own = self.saved(agent="developer")
        shared = self.saved()
        for memory_id in (own["_id"], shared["_id"]):
            self.assert_hidden(self.other, memory_id, agent="developer")


class SharingTests(Base):
    def test_the_developer_shares_and_qa_can_then_see_it(self):
        doc = self.saved(agent="developer")
        shared = self.mine.share(doc["_id"], 1, "project", agent="developer")
        self.assertEqual((shared["_id"], shared["scope"], shared["owner"], shared["version"]),
                         (doc["_id"], "project", "developer", 2))
        self.assertEqual(self.mine.get(doc["_id"], agent="qa")["_id"], doc["_id"])
        self.assert_hidden_from_other_project(doc["_id"])

    def assert_hidden_from_other_project(self, memory_id):
        self.assert_hidden(self.other, memory_id, agent="developer")

    def test_a_crew_memory_is_seen_in_every_project_with_where_it_came_from(self):
        for start in ("developer", None):
            with self.subTest(start=start):
                doc = self.saved(agent=start)
                shared = self.mine.share(doc["_id"], 1, "crew", agent=start, approved=True)
                self.assertEqual((shared["scope"], shared["origin"], shared["version"]), ("crew", MINE, 2))
                for service, agent in ((self.mine, None), (self.other, None), (self.other, "qa")):
                    self.assertEqual(service.get(doc["_id"], agent=agent)["origin"], MINE)
                    self.assertIn(doc["_id"], {d["_id"] for d in service.recall("seed", agent=agent)})

    def refused(self, error, action, memory_id):
        before = dict(self.store.docs[memory_id])
        with self.assertRaises(error) as caught:
            action()
        self.assertEqual(self.store.docs[memory_id], before)
        return str(caught.exception)

    def test_only_a_wider_scope_is_accepted(self):
        doc = self.saved()
        for target in ("project", "agent", "world", "", None, {"$ne": 1}):
            with self.subTest(target=target):
                self.refused(records.RecordError,
                             lambda: self.mine.share(doc["_id"], 1, target, approved=True), doc["_id"])
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        self.refused(records.RecordError, lambda: self.mine.share(doc["_id"], 2, "project", approved=True),
                     doc["_id"])

    def test_an_old_or_malformed_version_changes_nothing(self):
        doc = self.saved(agent="developer")
        self.mine.share(doc["_id"], 1, "project", agent="developer")
        self.mine.update(doc["_id"], 2, body="moved on twice")
        self.mine.update(doc["_id"], 3, body="moved on three times")
        message = self.refused(memory.StaleVersion,
                               lambda: self.mine.share(doc["_id"], 1, "crew", approved=True), doc["_id"])
        self.assertIn("at version 4 now", message)
        for bad in (None, "2", 2.0, True, 0):
            with self.subTest(bad=bad):
                self.refused(records.RecordError,
                             lambda: self.mine.share(doc["_id"], bad, "crew", approved=True), doc["_id"])

    def test_the_crew_needs_the_users_approval(self):
        doc = self.saved()
        for approved in (False, None, "yes", 1):
            with self.subTest(approved=approved):
                message = self.refused(memory.NotApproved,
                                       lambda: self.mine.share(doc["_id"], 1, "crew", approved=approved), doc["_id"])
                self.assertIn("approv", message)

    def test_forgetting_a_crew_memory_needs_the_users_approval(self):
        doc = self.saved()
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        self.refused(memory.NotApproved, lambda: self.other.forget(doc["_id"]), doc["_id"])
        self.other.forget(doc["_id"], approved=True)
        self.assertNotIn(doc["_id"], self.store.docs)

    def test_another_role_cannot_share_it(self):
        doc = self.saved(agent="developer")
        for agent in ("qa", None):
            self.refused(memory.NotFound,
                         lambda: self.mine.share(doc["_id"], 1, "project", agent=agent), doc["_id"])

    def test_a_change_made_between_reading_and_writing_is_not_overwritten(self):
        doc = self.saved()
        read = self.store.get

        def raced(visible, memory_id):
            found = read(visible, memory_id)
            self.store.docs[memory_id]["version"] = 4  # three other writes
            self.store.get = read
            return found

        for action in (lambda: self.mine.share(doc["_id"], 1, "crew", approved=True),
                       lambda: self.mine.forget(doc["_id"])):
            self.store.docs[doc["_id"]]["version"] = 1
            self.store.get = raced
            with self.assertRaises(memory.StaleVersion) as caught:
                action()
            self.assertIn("at version 4 now", str(caught.exception))
            self.assertEqual(self.store.docs[doc["_id"]]["scope"], "project")


class UpdateTests(Base):
    def refused(self, error, memory_id, **update):
        before = dict(self.store.docs[memory_id])
        with self.assertRaises(error) as caught:
            self.mine.update(memory_id, update.pop("version", 1), **update)
        self.assertEqual(self.store.docs[memory_id], before)
        return str(caught.exception)

    def test_each_field_changes_and_the_version_rises_by_one(self):
        doc = self.saved(agent="developer")
        long_ago = doc["confirmedAt"] - dt.timedelta(days=9)
        self.store.docs[doc["_id"]]["confirmedAt"] = long_ago
        changes = (("title", "  Seed\nis 43 ", "Seed is 43"), ("body", "Set SEED=43.", "Set SEED=43."),
                   ("type", "status", "status"), ("tags", ["data"], ["data"]), ("tags", [], []))
        for version, (field, given, kept) in enumerate(changes, start=1):
            with self.subTest(field=field, given=given):
                changed = self.mine.update(doc["_id"], version, agent="developer", **{field: given})
                self.assertEqual((changed[field], changed["version"]), (kept, version + 1))
        self.assertGreater(changed["confirmedAt"], long_ago)
        self.assertEqual((changed["scope"], changed["owner"], changed["createdAt"]),
                         ("agent", "developer", doc["createdAt"]))

    def test_naming_no_field_is_refused(self):
        self.refused(records.RecordError, self.saved()["_id"])

    def test_an_old_version_changes_nothing_and_names_the_current_one(self):
        doc = self.saved()
        self.mine.update(doc["_id"], 1, body="first")
        self.mine.update(doc["_id"], 2, body="second")
        message = self.refused(memory.StaleVersion, doc["_id"], body="late")
        self.assertIn("at version 3 now", message)
        self.assertEqual(self.store.docs[doc["_id"]]["body"], "second")

    def test_of_two_updates_from_one_version_exactly_one_succeeds(self):
        doc = self.saved()
        read = self.store.get

        def raced(visible, memory_id):
            found = read(visible, memory_id)
            self.store.get = read
            self.mine.update(memory_id, 1, body="the other writer")
            self.mine.update(memory_id, 2, body="the other writer again")
            return found

        self.store.get = raced
        with self.assertRaises(memory.StaleVersion) as caught:
            self.mine.update(doc["_id"], 1, body="mine")
        self.assertIn("at version 3 now", str(caught.exception))
        self.assertEqual((self.store.docs[doc["_id"]]["body"], self.store.docs[doc["_id"]]["version"]),
                         ("the other writer again", 3))

    def test_new_text_passes_the_same_limits_and_secret_scan(self):
        doc = self.saved()
        secret = "password=" + "hunter2pass"
        for field, value in (("title", secret), ("body", secret), ("tags", ["ok", secret]),
                             ("title", "password=\n" + "hunter2pass")):
            with self.subTest(field=field, value=value):
                message = self.refused(records.SecretFound, doc["_id"], **{field: value})
                self.assertNotIn("hunter2pass", message)
        for bad in ({"title": "x" * 201}, {"title": "  "}, {"body": " "}, {"body": "x" * 20001}, {"body": 7},
                    {"type": "rumour"}, {"tags": "data"}, {"tags": ["a"] * 11}, {"tags": ["x" * 51]}):
            with self.subTest(bad=str(bad)[:40]):
                self.refused(records.RecordError, doc["_id"], **bad)

    def test_a_crew_memory_needs_the_users_approval(self):
        doc = self.saved()
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        self.refused(memory.NotApproved, doc["_id"], version=2, body="changed")
        self.assertEqual(self.other.update(doc["_id"], 2, body="changed", approved=True)["version"], 3)

    def test_a_memory_that_cannot_be_seen_cannot_be_updated(self):
        doc = self.saved(agent="developer")
        for agent in ("qa", None):
            self.refused(memory.NotFound, doc["_id"], body="x", agent=agent)
        for bad in ("nope", None, {"$ne": ""}):
            with self.assertRaises(memory.NotFound):
                self.mine.update(bad, 1, body="x")


class ShownTests(Base):
    def test_results_show_scope_owner_and_version(self):
        doc = self.saved(agent="developer")
        for shown in (records.summary(self.mine.get(doc["_id"], agent="developer")),
                      records.full(self.mine.get(doc["_id"], agent="developer"))):
            self.assertEqual((shown["scope"], shown["owner"], shown["version"]), ("agent", "developer", 1))

    def test_a_crew_memory_shows_the_project_it_came_from(self):
        doc = self.saved()
        self.mine.share(doc["_id"], 1, "crew", approved=True)
        found = self.other.get(doc["_id"])
        for shown in (records.summary(found), records.full(found)):
            self.assertEqual((shown["scope"], shown["project"]), ("crew", MINE))
            self.assertNotIn("origin", shown)
        self.assertNotIn("project", records.summary(self.saved()))

    def test_the_index_marks_crew_memories_and_leaves_agent_ones_out(self):
        own = self.saved(agent="developer", title="Own note")
        shared = self.saved(title="Project rule")
        wide = self.saved(title="Crew rule", service=self.other)
        self.other.share(wide["_id"], 1, "crew", approved=True)
        text = self.mine.index()
        self.assertIn("[%s] (fact, crew) Crew rule" % wide["_id"], text)
        self.assertIn("[%s] (fact) Project rule" % shared["_id"], text)
        self.assertNotIn(own["_id"], text)
        self.assertNotIn("Own note", text)
        self.assertIn("memory: 2 saved for project %s, crew memories included." % MINE, text)
        self.assertEqual(self.mine.count(), 2)

    def test_the_index_stays_within_its_limit_and_counts_what_it_left_out(self):
        for i in range(150):
            wide = self.saved(title="crew %d %s" % (i, "t" * 100), service=self.other)
            self.other.share(wide["_id"], 1, "crew", approved=True)
            self.saved(title="mine %d %s" % (i, "t" * 100))
            self.saved(title="private %d" % i, agent="developer")
        text = self.mine.index()
        self.assertLessEqual(len(text), records.INDEX_MAX)
        shown = sum(1 for line in text.splitlines() if line.startswith("- ["))
        self.assertIn("%d more left out" % (300 - shown), text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
