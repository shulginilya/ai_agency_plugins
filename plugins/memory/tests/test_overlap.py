#!/usr/bin/env python3
"""Repeated, replaced and out-of-date memories pointed out, and merged on approval (#179)."""

from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeStore
import memory
import records

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"


def doc(title="Plan", words=(), type="fact"):
    return {"title": title, "body": " ".join(words) or "x", "type": type}


def words(prefix, count):
    return ["%s%d" % (prefix, n) for n in range(count)]


class OverlapRuleTests(unittest.TestCase):
    def test_it_is_the_share_of_distinct_words_ignoring_case_and_punctuation(self):
        self.assertEqual(records.overlap(doc("Plan", ["A", "b"]), doc("plan", ["a.", "B!"])), 1.0)
        self.assertEqual(records.overlap(doc("Plan", words("w", 8) + ["a1"]), doc("Plan", words("w", 8))), 0.9)
        self.assertAlmostEqual(records.overlap(doc("Plan", words("w", 7) + ["a1"]), doc("Plan", words("w", 7))), 8 / 9)
        self.assertEqual(records.overlap(doc("Alpha", words("w", 3)), doc("Beta", words("w", 3))), 0.6)
        self.assertEqual(records.overlap(doc("Alpha", words("w", 2)), doc("Beta", words("w", 2))), 0.5)

    def test_repeating_a_word_changes_nothing_and_text_in_any_script_counts(self):
        self.assertEqual(records.overlap(doc("Plan", ["a", "a", "a"]), doc("Plan", ["a"])), 1.0)
        self.assertEqual(records.overlap(doc("План", ["тест"]), doc("план", ["ТЕСТ"])), 1.0)
        self.assertEqual(records.overlap(doc("...", ["--"]), doc("!!!", ["??"])), 0.0)  # no words at all


class CitationRuleTests(unittest.TestCase):
    def cited(self, text):
        return records.cited_files({"title": "t", "body": text})

    def test_a_path_in_backticks_with_an_extension_or_a_trailing_slash_is_a_citation(self):
        self.assertEqual(self.cited("See `plugins/memory/README.md` and `src/` or `setup.py`."),
                         ["plugins/memory/README.md", "src/", "setup.py"])
        self.assertEqual(records.cited_files({"title": "About `a/b.py`", "body": "x"}), ["a/b.py"])

    def test_anything_else_in_backticks_is_not(self):
        for text in ("`os.path.join`", "`make db-up`", "`python3`", "`read/write`", "`https://x.io/a.py`",
                     "`$HOME/a.py`", "`a.py b.py`", "``", "plain a/b.py without ticks", "`\\n`"):
            with self.subTest(text=text):
                self.assertEqual(self.cited(text), [])

    def test_a_path_that_leaves_the_project_is_still_named_but_never_looked_at(self):
        self.assertEqual(self.cited("`../a.py` `/etc/a.conf` `~/a.py` `C:/a.py` `a/../../b.py`"),
                         ["../a.py", "/etc/a.conf", "~/a.py", "C:/a.py", "a/../../b.py"])

    def test_each_is_named_once_and_at_most_five(self):
        self.assertEqual(self.cited("`a.py` `a.py` `b.py`"), ["a.py", "b.py"])
        many = " ".join("`f%d.py`" % n for n in range(9))
        self.assertEqual(self.cited(many), ["f%d.py" % n for n in range(5)])


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir()
        self.mine = memory.Memory(self.store, MINE, root=self.root)
        self.clock = 0

    def saved(self, title="Plan", body="x", type="fact", service=None, **given):
        """Memories saved one after another: a later one is newer."""
        self.clock += 1
        made = (service or self.mine).remember(title=title, body=body, type=type, **given)
        self.store.docs[made["_id"]]["confirmedAt"] = (dt.datetime.now(dt.timezone.utc)
                                                        - dt.timedelta(days=1) + dt.timedelta(seconds=self.clock))
        return made["_id"]

    def listed(self, **given):
        return {c["id"]: c for c in self.mine.clean(**given)}

    def untouched(self, memory_id, error, action):
        before, events = dict(self.store.docs[memory_id]), len(self.store.log_book)
        with self.assertRaises(error) as caught:
            action()
        self.assertEqual((self.store.docs[memory_id], len(self.store.log_book)), (before, events))
        return str(caught.exception)


class MergeTests(Base):
    def pair(self, **given):
        """Two near-identical memories: 20 shared words, one more in the first."""
        body = " ".join(words("w", 20))
        older = self.saved(title="Seed rule", body=body + " extra", **given)
        newer = self.saved(title="Seed rule", body=body, **given)
        return older, newer

    def test_the_older_is_proposed_for_a_merge_into_the_newer_and_nothing_changes(self):
        older, newer = self.pair()
        before = ({k: dict(d) for k, d in self.store.docs.items()}, len(self.store.log_book))
        found = self.listed()
        self.assertEqual(set(found), {older})
        entry = found[older]
        self.assertEqual((entry["suggestion"], entry["by"], entry["byTitle"], entry["version"]),
                         ("merge", newer, "Seed rule", 1))
        self.assertIn(newer, entry["reason"])
        self.assertEqual(({k: dict(d) for k, d in self.store.docs.items()}, len(self.store.log_book)), before)

    def test_a_chain_all_points_to_the_newest(self):
        first, second = self.pair()
        third = self.saved(title="Seed rule", body=" ".join(words("w", 20)))
        found = self.listed()
        self.assertEqual({k: v["by"] for k, v in found.items()}, {first: third, second: third})

    def test_a_chain_where_only_neighbours_match_points_to_the_end_of_it(self):
        def text(first):  # 40 words, shifted by one each time: neighbours share 39, the ends 38
            return " ".join(words("w", 43)[first:first + 40])

        x = self.saved(title="One", body=text(0))
        y = self.saved(title="Two", body=text(1))
        z = self.saved(title="Three", body=text(2))
        found = self.listed()
        self.assertEqual({k: (v["suggestion"], v["by"]) for k, v in found.items()},
                         {x: ("merge", z), y: ("merge", z)})
        self.assertEqual(found[x]["byTitle"], "Three")  # the end of the chain, not its neighbour

    def test_memories_of_different_owners_in_one_scope_are_not_compared(self):
        body = " ".join(words("w", 20))
        mine = self.saved(title="Seed rule", body=body)
        for role in ("developer", "qa"):
            shared = self.saved(title="Seed rule", body=body, agent=role)
            self.mine.share(shared, 1, "project", agent=role)
        self.assertEqual(set(self.listed()), set())  # three owners, one scope
        self.assertIn(mine, self.store.docs)

    def test_a_different_scope_owner_or_type_is_not_compared(self):
        body = " ".join(words("w", 20))
        self.saved(title="Seed rule", body=body)
        self.saved(title="Seed rule", body=body, agent="developer")
        self.saved(title="Seed rule", body=body, agent="qa")
        self.saved(title="Seed rule", body=body, type="reference")
        self.assertEqual(self.mine.clean("developer"), [])
        self.assertEqual(self.mine.clean("qa"), [])

    def test_two_of_one_role_are_compared_for_that_role_only(self):
        older, newer = self.pair(agent="developer")
        self.assertEqual(self.mine.clean(), [])
        self.assertEqual(set(self.listed(agent="developer")), {older})

    def test_an_archived_or_leaked_memory_is_left_out(self):
        older, newer = self.pair()
        self.mine.archive(older, 1)
        self.assertEqual(self.mine.clean(), [])
        again, latest = self.pair()
        self.store.docs[again]["body"] += " password=" + "hunter2" + "pass"  # saving would refuse it
        found = self.listed()
        self.assertEqual(found[again]["suggestion"], "delete")
        self.assertNotIn("by", found[again])
        self.assertNotIn(again, [c.get("by") for c in found.values()])

    def test_the_boundary_is_90_percent(self):
        older = self.saved(title="Plan", body=" ".join(words("w", 8) + ["a1"]))
        newer = self.saved(title="Plan", body=" ".join(words("w", 8)))
        self.assertEqual(self.listed()[older]["suggestion"], "merge")
        self.store.docs[older]["body"] = " ".join(words("w", 7) + ["a1"])
        self.store.docs[newer]["body"] = " ".join(words("w", 7))
        self.assertEqual(self.listed()[older]["suggestion"], "replace")  # 8 of 9, with the same title

    def test_only_the_newest_of_each_kind_are_compared(self):
        older, newer = self.pair()
        with mock.patch.object(records, "COMPARED", 1):
            self.assertEqual(self.mine.clean(), [])

    def test_an_older_one_with_a_later_confirmation_is_the_newer(self):
        older, newer = self.pair()
        self.store.docs[older]["confirmedAt"] += dt.timedelta(days=5)
        self.assertEqual(set(self.listed()), {newer})


class WorkTests(Base):
    def test_a_memorys_words_are_found_once_however_many_it_is_compared_with(self):
        for n in range(30):
            self.saved(title="Memory %d" % n, body=" ".join(words("w%d_" % n, 5)))
        real = records._words
        calls = []

        def counting(doc):
            calls.append(doc["_id"])
            return real(doc)

        with mock.patch.object(records, "_words", counting):
            self.assertEqual(self.mine.clean(), [])
        self.assertLessEqual(len(calls), 30)


class ReplaceAndOverlapTests(Base):
    def test_the_same_title_and_type_with_other_text_is_replaced_by_the_newer(self):
        older = self.saved(title="Deploy window", body="Fridays are frozen for releases.")
        newer = self.saved(title="deploy  window", body="Releases go out on Mondays now, never at weekends.")
        found = self.listed()
        self.assertEqual({k: (v["suggestion"], v["by"]) for k, v in found.items()}, {older: ("replace", newer)})

    def test_another_title_with_60_to_89_percent_is_for_review_naming_the_other(self):
        older = self.saved(title="Alpha", body=" ".join(words("w", 3)))
        newer = self.saved(title="Beta", body=" ".join(words("w", 3)))
        found = self.listed()
        self.assertEqual(set(found), {older})
        self.assertEqual((found[older]["suggestion"], found[older]["other"]), ("review", newer))
        self.assertNotIn("by", found[older])
        self.assertIn("60%", found[older]["reason"])
        self.store.docs[newer]["body"] = " ".join(words("w", 2))  # 2 of 4
        self.assertEqual(self.listed(), {})

    def test_the_closest_overlap_is_the_one_named(self):
        base = words("w", 20)
        older = self.saved(title="Alpha", body=" ".join(base))
        closer = self.saved(title="Beta", body=" ".join(base[:17] + ["x1", "x2"]))  # 17 of 24 distinct words
        newest = self.saved(title="Gamma", body=" ".join(base[:15]))  # 15 of 22: the weaker overlap, and newer
        found = self.listed()
        self.assertEqual(found[older]["suggestion"], "review")
        self.assertEqual((found[older]["other"], found[older]["reason"]),
                         (closer, "its words overlap %d%% with the newer %s" % (
                             round(records.overlap(self.store.docs[older], self.store.docs[closer]) * 100), closer)))
        self.assertGreater(records.overlap(self.store.docs[older], self.store.docs[closer]),
                           records.overlap(self.store.docs[older], self.store.docs[newest]))

    def test_they_come_after_what_is_deleted_and_before_the_rest(self):
        old_status = self.saved(title="Old status", body="alpha beta", type="status")
        self.store.docs[old_status]["confirmedAt"] -= dt.timedelta(days=70)
        older, newer = (self.saved(title="Seed rule", body=" ".join(words("w", 20))) for _ in range(2))
        leaked = self.saved(title="Leak", body="x")
        self.store.docs[leaked]["body"] = "password=" + "hunter2" + "pass"  # saving would refuse it
        self.assertEqual([c["id"] for c in self.mine.clean()], [leaked, older, old_status])

    def test_a_memory_others_point_to_is_not_proposed_for_archive(self):
        body = " ".join(words("w", 20))
        older = self.saved(title="Deploy state", body=body + " extra", type="status")
        newer = self.saved(title="Deploy state", body=body, type="status")
        self.store.docs[older]["confirmedAt"] -= dt.timedelta(days=120)
        self.store.docs[newer]["confirmedAt"] -= dt.timedelta(days=100)
        found = self.listed()
        self.assertEqual((found[older]["suggestion"], found[older]["by"]), ("merge", newer))
        self.assertEqual(found[newer]["suggestion"], "review")
        self.assertNotIn("by", found[newer])
        self.assertIn("a status not confirmed for 100 days", found[newer]["reason"])
        self.assertIn("the memories it replaces point to it", found[newer]["reason"])

    def test_each_memory_is_listed_once(self):
        older, newer = self.saved(title="Alpha", body="a b c"), self.saved(title="Alpha", body="a b c")
        self.store.docs[older]["type"] = self.store.docs[newer]["type"] = "status"
        self.store.docs[older]["confirmedAt"] -= dt.timedelta(days=90)
        self.assertEqual([c["id"] for c in self.mine.clean()], [older])


class ArchiveBehindTests(Base):
    def pair(self):
        body = " ".join(words("w", 20))
        return self.saved(title="Seed rule", body=body + " extra"), self.saved(title="Seed rule", body=body)

    def test_approving_archives_it_pointing_to_the_newer_and_restore_clears_that(self):
        older, newer = self.pair()
        done = self.mine.archive(older, 1, by=newer)
        self.assertEqual((done["status"], done["supersededBy"], done["version"]), ("archived", newer, 2))
        self.assertEqual(self.store.log_book[-1]["action"], "shelve")
        shown = self.mine.recall("", archived=True)
        self.assertEqual(records.summary(shown[0])["supersededBy"], newer)
        self.assertEqual(self.mine.clean(), [])
        restored = self.mine.restore(older, 2)
        self.assertEqual((restored["status"], restored["supersededBy"]), ("active", None))
        self.assertNotIn("supersededBy", records.summary(restored))

    def test_archiving_without_one_points_nowhere(self):
        older, newer = self.pair()
        self.assertIsNone(self.mine.archive(older, 1)["supersededBy"])

    def test_it_can_only_point_to_an_active_one_of_the_same_scope_and_owner(self):
        older, newer = self.pair()
        gone = self.saved(title="Gone", body="y")
        self.mine.archive(gone, 1)
        project_wide = self.saved(title="Other", body="z")
        role_only = self.saved(title="Mine", body="z", agent="developer")
        other_role = self.saved(title="Theirs", body="z", agent="qa")
        for target, agent in ((gone, None), (older, None), ("0" * 16, None), ("nope", None), (7, None),
                              (role_only, None), (other_role, "developer"), (project_wide, "developer")):
            with self.subTest(target=target, agent=agent):
                self.untouched(older if agent is None else role_only, (records.RecordError, memory.NotFound),
                               lambda: self.mine.archive(older if agent is None else role_only, 1,
                                                         agent=agent, by=target))

    def test_a_crew_memory_needs_approval_and_a_crew_target(self):
        body = " ".join(words("w", 20))
        older, newer = (self.saved(title="Seed rule", body=body) for _ in range(2))
        project = self.saved(title="Local", body="z")
        for memory_id in (older, newer):
            self.mine.share(memory_id, 1, "crew", approved=True)
        self.untouched(older, memory.NotApproved, lambda: self.mine.archive(older, 2, by=newer))
        self.untouched(older, records.RecordError, lambda: self.mine.archive(older, 2, by=project, approved=True))
        self.assertEqual(self.mine.archive(older, 2, by=newer, approved=True)["supersededBy"], newer)

    def test_another_owner_of_the_same_scope_cannot_be_pointed_to(self):
        body = " ".join(words("w", 20))
        mine, theirs = (self.saved(title="Seed rule", body=body, agent=role) for role in ("developer", "qa"))
        self.mine.share(mine, 1, "project", agent="developer")
        self.mine.share(theirs, 1, "project", agent="qa")
        message = self.untouched(mine, records.RecordError,
                                 lambda: self.mine.archive(mine, 2, agent="developer", by=theirs))
        self.assertIn("same scope and owner", message)

    def test_the_target_changing_meanwhile_does_not_matter_but_the_version_does(self):
        older, newer = self.pair()
        self.untouched(older, memory.StaleVersion, lambda: self.mine.archive(older, 9, by=newer))
        self.mine.update(newer, 1, body="changed since")
        self.assertEqual(self.mine.archive(older, 1, by=newer)["supersededBy"], newer)


class MissingFileTests(Base):
    def setUp(self):
        super().setUp()
        (self.root / "src").mkdir()
        (self.root / "src" / "a.py").write_text("x", encoding="utf-8")
        self.outside = Path(self.tmp.name) / "secret.txt"
        self.outside.write_text("x", encoding="utf-8")

    def test_a_file_that_is_gone_is_named_and_the_memory_is_unverified_everywhere(self):
        kept = self.saved(title="Kept", body="Lives in `src/a.py`.")
        gone = self.saved(title="Moved", body="Lives in `src/b.py` and `src/a.py`.")
        for shown in (self.mine.recall("")[0], self.mine.recall("moved")[0], self.mine.get(gone)):
            self.assertEqual((shown["_id"], shown["missingFile"]), (gone, "src/b.py"))
        marks = {d["_id"]: records.summary(d) for d in self.mine.recall("")}
        self.assertEqual((marks[gone]["unverified"], marks[gone]["missingFile"]), (True, "src/b.py"))
        self.assertNotIn("unverified", marks[kept])
        self.assertTrue(records.read_view(self.mine.get(gone))["unverified"])
        self.assertIn("(fact, unverified, `src/b.py` is gone) Moved", self.mine.index())
        self.assertIn("(fact) Kept", self.mine.index())
        entry = self.listed()[gone]
        self.assertEqual((entry["suggestion"], entry["reason"]), ("review", "cites `src/b.py`, which no longer exists"))
        self.assertNotIn(kept, self.listed())

    def test_a_folder_is_checked_too_and_a_file_that_comes_back_clears_the_mark(self):
        memory_id = self.saved(body="See `docs/`.")
        self.assertEqual(self.mine.recall("")[0]["missingFile"], "docs/")
        (self.root / "docs").mkdir()
        self.assertEqual(self.mine.recall("")[0]["missingFile"], "docs/")  # answers are kept for one call
        fresh = memory.Memory(self.store, MINE, root=self.root)
        self.assertNotIn("missingFile", fresh.recall("")[0])

    def test_the_reason_adds_to_one_the_memory_already_has(self):
        memory_id = self.saved(title="Old status", body="In `src/b.py`.", type="status")
        self.store.docs[memory_id]["confirmedAt"] -= dt.timedelta(days=70)
        entry = self.listed()[memory_id]
        self.assertEqual(entry["suggestion"], "archive")
        self.assertTrue(entry["reason"].endswith("; it cites `src/b.py`, which no longer exists"))

    def test_nothing_outside_the_project_is_looked_at(self):
        for body in ("`../` `../secret.txt` `%s` `~/x.py` `src/../../secret.txt`" % self.outside,
                     "`src/../../` `C:/a.py` `../../../../outside/z.py`"):  # five citations are looked at at most
            memory_id = self.saved(body=body)
        looked = []
        spied = {name: getattr(os, name) for name in ("stat", "lstat", "readlink", "scandir", "listdir")}

        def watching(name):
            def spy(path, *args, **kwargs):
                looked.append(str(path))
                return spied[name](path, *args, **kwargs)
            return spy

        with mock.patch.multiple(os, **{name: watching(name) for name in spied}):
            shown = self.mine.recall("")[0]
            self.mine.get(memory_id)
            self.mine.index()
            self.mine.clean()
        self.assertNotIn("missingFile", shown)
        top = str(self.root)
        # the project folder itself and what is in it may be read; nothing beside or above it
        self.assertEqual([p for p in looked if not os.path.normpath(p).startswith(top) and "tmp" in p.lower()], [])
        self.assertEqual([p for p in looked if "secret.txt" in p or "outside" in p or "x.py" in p], [])

    def test_a_path_that_cannot_be_checked_is_skipped_not_raised(self):
        locked = self.root / "locked"
        locked.mkdir()
        (locked / "x.py").write_text("x", encoding="utf-8")
        long_name = "a" * 300
        self.saved(title="Locked", body="In `locked/x.py`, and `%s.py`, and `src/b.py`." % long_name)
        self.saved(title="Long", body="In `%s.py`." % long_name)
        try:
            os.chmod(locked, 0)
            if os.name != "nt" and os.access(locked / "x.py", os.R_OK):
                self.skipTest("this account reads everything")
            found = {d["title"]: d for d in self.mine.recall("")}
            self.assertEqual(found["Locked"].get("missingFile"), "src/b.py")  # the others cannot be told
            self.assertNotIn("missingFile", found["Long"])
            self.mine.get(found["Long"]["_id"])
            self.mine.index()
            self.assertEqual({c["id"] for c in self.mine.clean()}, {found["Locked"]["_id"]})
        finally:
            os.chmod(locked, 0o755)

    def test_a_path_is_looked_up_once_however_many_memories_cite_it(self):
        for n in range(5):
            self.saved(title="Memory %d" % n, body="In `src/a.py` and `src/b.py`.")
        looked = []
        stat = os.stat

        def watching(path, *args, **kwargs):
            looked.append(str(path))
            return stat(path, *args, **kwargs)

        with mock.patch.object(os, "stat", watching):
            self.assertEqual(len(self.mine.recall("")), 5)
        self.assertEqual(sum(1 for p in looked if p.endswith("b.py")), 1)
        self.assertEqual(sum(1 for p in looked if p.endswith("a.py")), 1)

    @unittest.skipUnless(hasattr(os, "symlink"), "no symbolic links here")
    def test_a_link_inside_the_project_to_a_place_outside_is_not_followed(self):
        try:
            os.symlink(self.outside, self.root / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("cannot make a symbolic link")
        self.saved(body="In `link.txt`.")
        self.assertNotIn("missingFile", self.mine.recall("")[0])

    def test_a_crew_memory_is_checked_only_in_the_project_it_came_from(self):
        memory_id = self.saved(body="In `src/b.py`.")
        self.mine.share(memory_id, 1, "crew", approved=True)
        self.assertEqual(self.mine.recall("")[0]["missingFile"], "src/b.py")
        elsewhere = memory.Memory(self.store, OTHER, root=self.root)
        self.assertNotIn("missingFile", elsewhere.recall("")[0])
        self.assertEqual(elsewhere.clean(), [])

    def test_without_a_project_folder_nothing_is_checked(self):
        self.saved(body="In `src/b.py`.")
        bare = memory.Memory(self.store, MINE)
        self.assertNotIn("missingFile", bare.recall("")[0])

    def test_an_export_holds_no_mark_and_the_saved_text_is_untouched(self):
        memory_id = self.saved(body="In `src/b.py`.")
        self.mine.recall("")
        self.assertNotIn("missingFile", self.store.docs[memory_id])
        text = records.export_json(MINE, self.mine.export())
        self.assertNotIn("missingFile", text)
        self.assertNotIn("unverified", text)
        self.assertEqual(set(json.loads(text)["memories"][0]), set(records.EXPORTED))


if __name__ == "__main__":
    unittest.main(verbosity=2)
