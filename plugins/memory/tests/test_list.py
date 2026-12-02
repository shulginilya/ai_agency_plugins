#!/usr/bin/env python3
"""/memory:list: the memories as a table that changes nothing."""

from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

import helpers  # noqa: F401
from helpers import FakeStore
import memory

MINE = "github.com/o/mine"
OTHER = "github.com/o/other"
SECRET = "password=" + "Xq7" + "vbn2LmK9"  # made up, put together so no file holds it whole


class Base(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        self.mine = memory.Memory(self.store, MINE)

    def run_list(self, *args, project=MINE):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(memory, "open_memory", return_value=memory.Memory(self.store, project)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = memory.main(["--dir", "/tmp", "list", *args])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()


class ListTests(Base):
    def test_a_row_per_active_memory_with_the_count_and_nothing_changed(self):
        first = self.mine.remember(title="Run tests first", body="x", type="feedback", tags=["ci"])
        second = self.mine.remember(title="Use docker", body="y")
        before = {k: dict(v) for k, v in self.store.docs.items()}
        out = self.run_list()
        self.assertIn("2 active memories", out)
        for doc in (first, second):
            self.assertIn(doc["_id"], out)
        self.assertIn("Run tests first", out)
        self.assertIn("#ci", out)
        self.assertIn("feedback", out)
        self.assertEqual(self.store.docs, before)

    def test_no_memories_says_so(self):
        self.assertIn("no active memories", self.run_list())

    def test_archived_ones_with_the_day_they_are_due(self):
        keep = self.mine.remember(title="Keeps", body="x")
        gone = self.mine.remember(title="Archived one", body="y")
        self.mine.archive(gone["_id"], 1)
        out = self.run_list("--archived")
        self.assertIn("Archived one", out)
        self.assertNotIn("Keeps", out)
        self.assertIn("deleted on", out)
        self.assertNotIn(keep["_id"], out)

    def test_all_shows_both_with_a_status(self):
        self.mine.remember(title="Keeps", body="x")
        gone = self.mine.remember(title="Archived one", body="y")
        self.mine.archive(gone["_id"], 1)
        out = self.run_list("--all")
        self.assertIn("Keeps", out)
        self.assertIn("Archived one", out)
        self.assertIn("archived", out)
        self.assertIn("2 memories", out)

    def test_other_projects_and_other_roles_are_not_listed(self):
        memory.Memory(self.store, OTHER).remember(title="Elsewhere", body="x")
        self.mine.remember(title="Qa private", body="x", agent="qa")
        out = self.run_list()
        self.assertNotIn("Elsewhere", out)
        self.assertNotIn("Qa private", out)
        self.assertIn("Qa private", self.run_list("--agent", "qa"))

    def test_a_title_with_line_breaks_stays_on_one_row(self):
        self.mine.remember(title="two\nlines here\x1b[31m", body="x")
        rows = [line for line in self.run_list().splitlines() if "lines" in line]
        self.assertEqual(len(rows), 1)
        self.assertNotIn("\x1b", rows[0])

    def test_a_memory_holding_a_secret_shows_no_text(self):
        doc = self.mine.remember(title="Plain title", body="x")
        self.store.docs[doc["_id"]]["body"] = "the " + SECRET
        out = self.run_list()
        self.assertIn(doc["_id"], out)
        self.assertNotIn("Plain title", out)
        self.assertNotIn(SECRET, out)
        self.assertIn("holds a secret", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
