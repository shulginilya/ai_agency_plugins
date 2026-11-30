#!/usr/bin/env python3
"""The session-start list shares its room between project and crew memories (#163 AC1)."""

from __future__ import annotations

import datetime as dt
import unittest

from helpers import FakeStore
import memory
import records

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"
START = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)  # recent, so none is marked unverified


class IndexRoomTests(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)
        self.other = memory.Memory(self.store, OTHER)
        self.clock = 0

    def save(self, count, crew=False, width=100):
        """Memories saved one after another, so a later one is newer; the ids in that order."""
        ids = []
        service = self.other if crew else self.mine
        for _ in range(count):
            self.clock += 1
            title = ("%s %04d " % ("crew" if crew else "proj", self.clock)).ljust(width, "t")
            doc = service.remember(title=title, body="x")
            if crew:
                service.share(doc["_id"], 1, "crew", approved=True)
            self.store.docs[doc["_id"]]["confirmedAt"] = START + dt.timedelta(seconds=self.clock)
            ids.append(doc["_id"])
        return ids

    def listed(self):
        """(project lines, crew lines), after checking what holds for every list."""
        text = self.mine.index()
        self.assertLessEqual(len(text), records.INDEX_MAX)
        lines = [line for line in text.splitlines() if line.startswith("- [")]
        crew = [line for line in lines if "(fact, crew)" in line]
        project = [line for line in lines if line not in crew]
        self.assertEqual(lines, project + crew, "project memories come first")
        left = self.mine.count() - len(lines)
        if left:
            self.assertTrue(text.endswith("%d more left out: find them with the memory `recall` tool." % left), text[-90:])
        else:
            self.assertNotIn("left out", text)
        self.text = text
        return project, crew

    def ids(self, lines):
        return [line[3:19] for line in lines]

    def assert_full(self, lines):
        self.assertGreater(len(self.text) + max(len(line) for line in lines) + 1, records.INDEX_MAX - 20)

    def test_everything_that_fits_is_listed_project_first_and_newest_first(self):
        old = self.save(2)
        wide = self.save(2, crew=True)
        new = self.save(1)
        project, crew = self.listed()
        self.assertEqual(self.ids(project), (old + new)[::-1])
        self.assertEqual(self.ids(crew), wide[::-1])

    def test_only_one_group_fills_the_whole_list(self):
        for crew_only in (False, True):
            with self.subTest(crew=crew_only):
                self.setUp()
                ids = self.save(120, crew=crew_only)
                groups = self.listed()
                mine, none = groups[::-1] if crew_only else groups
                self.assertEqual(none, [])
                self.assertEqual(self.ids(mine), ids[::-1][:len(mine)])
                self.assert_full(mine)

    def test_newer_crew_memories_do_not_push_the_projects_out(self):
        old = self.save(1)
        self.save(45, crew=True, width=180)
        project, crew = self.listed()
        self.assertEqual(self.ids(project), old)
        self.assert_full(crew)

    def test_more_newer_memories_of_one_group_than_are_fetched_do_not_hide_the_other(self):
        for old_is_crew in (False, True):
            with self.subTest(old_is_crew=old_is_crew):
                self.setUp()
                old = self.save(1, crew=old_is_crew)
                self.save(memory.INDEX_FETCH + 1, crew=not old_is_crew)
                project, crew = self.listed()
                self.assertEqual(self.ids(crew if old_is_crew else project), old)

    def test_when_neither_fits_each_has_half_the_room(self):
        for widths in ((100, 100), (180, 40), (40, 180)):
            with self.subTest(widths=widths):
                self.setUp()
                mine = self.save(200, width=widths[0])
                wide = self.save(200, crew=True, width=widths[1])
                project, crew = self.listed()
                size = lambda lines: sum(len(line) + 1 for line in lines)
                self.assertLessEqual(abs(size(project) - size(crew)), 2 * (max(widths) + 40))
                self.assertEqual(self.ids(project), mine[::-1][:len(project)])
                self.assertEqual(self.ids(crew), wide[::-1][:len(crew)])
                self.assert_full(project + crew)

    def test_room_one_group_does_not_need_goes_to_the_other(self):
        for few_crew in (False, True):
            with self.subTest(few_crew=few_crew):
                self.setUp()
                few = self.save(3, crew=few_crew)
                self.save(200, crew=not few_crew)
                project, crew = self.listed()
                small, large = (crew, project) if few_crew else (project, crew)
                self.assertEqual(self.ids(small), few[::-1])
                self.assert_full(large)

    def test_a_group_of_hundreds_of_short_memories_still_fills_the_room(self):
        for crew_only in (False, True):
            with self.subTest(crew=crew_only):
                self.setUp()
                self.save(400, crew=crew_only, width=1)
                project, crew = self.listed()
                if not crew_only:
                    self.assertGreater(len(project), 200)  # a crew entry is too long for that many to fit
                self.assert_full(project + crew)


if __name__ == "__main__":
    unittest.main(verbosity=2)
