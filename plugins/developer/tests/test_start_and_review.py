#!/usr/bin/env python3
"""The shared start and address-review commands' scripts (#280): start_ticket.py and review_findings.py."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
SHARED = PLUGIN.parent / "_shared"
SCRIPTS = SHARED / "skills" / "ship-change" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import review_findings  # noqa: E402
import start_ticket  # noqa: E402

BRANCH = "7-feat-thing"


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class StartTest(unittest.TestCase):
    """A repository with an origin, a ticket #7 on board 1, and gh and board.py answered here."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.origin, self.repo = root / "origin.git", root / "repo"
        git(root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(root, "clone", "-q", str(self.origin), str(self.repo))
        for key, value in (("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false")):
            git(self.repo, "config", key, value)
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "first")
        git(self.repo, "push", "-q", "origin", "HEAD:main")
        self.state, self.column, self.boards, self.moves = "OPEN", "Ready", [1], []
        cwd = os.getcwd()
        os.chdir(str(self.repo))
        self.addCleanup(os.chdir, cwd)

    def board(self, *args):
        if args[0] == "where":
            return {"issue": 7, "boards": [{"number": n, "title": "B%d" % n, "status": self.column} for n in self.boards]}
        if args[0] == "branch":
            return {"branch": BRANCH}
        if args[0] == "move":
            self.moves.append(args)
            return {"status": args[args.index("--status") + 1]}
        raise AssertionError(args)

    def start(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(start_ticket, "board", self.board), \
                mock.patch.object(start_ticket, "issue_state", lambda number: self.state), \
                redirect_stdout(out), redirect_stderr(err):
            code = start_ticket.main(["--issue", "7", "--default", "main", *args])
        return code, out.getvalue(), err.getvalue()

    def unchanged(self, code, err, why):
        self.assertEqual(code, 1, err)
        self.assertIn(why, err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH), "")
        self.assertEqual(self.moves, [])

    def test_a_ready_ticket_gets_its_branch_from_the_up_to_date_default_and_moves_to_in_progress(self):
        other = self.repo.parent / "other"
        git(self.repo.parent, "clone", "-q", str(self.origin), str(other))
        for key, value in (("user.email", "t@example.com"), ("user.name", "T")):
            git(other, "config", key, value)
        (other / "b.txt").write_text("b\n", encoding="utf-8")
        git(other, "add", ".")
        git(other, "commit", "-qm", "merged elsewhere")
        git(other, "push", "-q", "origin", "HEAD:main")
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), git(other, "rev-parse", "HEAD"))
        self.assertEqual(git(self.repo, "rev-parse", "main"), git(other, "rev-parse", "HEAD"))
        self.assertEqual(self.moves, [("move", "--project", "1", "--issue", "7", "--status", "In progress")])
        self.assertIn(BRANCH, out)
        self.assertIn("In progress", out)

    def test_a_ticket_already_in_progress_is_not_moved(self):
        self.column = "In progress"
        code, _, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.moves, [])
        self.assertEqual(git(self.repo, "branch", "--show-current"), BRANCH)

    def test_changes_in_the_tree_change_nothing(self):
        (self.repo / "a.txt").write_text("changed\n", encoding="utf-8")
        self.unchanged(*self.start()[::2], why="uncommitted changes")
        git(self.repo, "add", "a.txt")
        self.unchanged(*self.start()[::2], why="uncommitted changes")

    def test_an_untracked_file_is_no_reason_to_stop(self):
        (self.repo / "notes.txt").write_text("mine\n", encoding="utf-8")
        self.assertEqual(self.start()[0], 0)

    def test_a_closed_ticket_changes_nothing(self):
        self.state = "CLOSED"
        self.unchanged(*self.start()[::2], why="#7 is closed")

    def test_a_card_in_another_column_or_on_no_board_changes_nothing(self):
        for column in ("Backlog", "In Definition", "In review", "In approval", "QA", "Done"):
            with self.subTest(column=column):
                self.column = column
                self.unchanged(*self.start()[::2], why="is in %s" % column)
        self.column, self.boards = "Ready", []
        self.unchanged(*self.start()[::2], why="on no board")

    def test_a_ticket_on_two_boards_needs_the_board_named(self):
        self.boards = [1, 2]
        self.unchanged(*self.start()[::2], why="--project")
        code, _, err = self.start("--project", "2")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.moves[0][2], "2")
        self.boards = [1]
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "branch", "-qD", BRANCH)
        self.moves = []
        self.unchanged(*self.start("--project", "3")[::2], why="not on board 3")

    def test_it_never_branches_from_another_tickets_branch(self):
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        code, _, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), git(self.repo, "rev-parse", "origin/main"))
        self.assertFalse((self.repo / "c.txt").exists())

    def test_its_own_branch_is_taken_up_again_but_not_one_built_on_another_ticket(self):
        git(self.repo, "checkout", "-qb", BRANCH)
        (self.repo / "d.txt").write_text("d\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "work so far")
        mine = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), mine)
        self.assertIn("already exists", out)
        # rebuilt on top of another ticket's unmerged branch
        git(self.repo, "checkout", "-qb", "5-feat-other", "main")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        git(self.repo, "branch", "-qf", BRANCH, "HEAD")
        git(self.repo, "checkout", "-q", "main")
        self.moves = []
        code, _, err = self.start()
        self.assertEqual(code, 1)
        self.assertIn("5-feat-other", err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(self.moves, [])

    def test_a_pull_that_cannot_fast_forward_changes_nothing(self):
        (self.repo / "local.txt").write_text("local\n", encoding="utf-8")  # no conflict: a merge would succeed
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "local only")
        mine = git(self.repo, "rev-parse", "HEAD")
        other = self.repo.parent / "other"
        git(self.repo.parent, "clone", "-q", str(self.origin), str(other))
        for key, value in (("user.email", "t@example.com"), ("user.name", "T")):
            git(other, "config", key, value)
        (other / "a.txt").write_text("remote\n", encoding="utf-8")
        git(other, "commit", "-qam", "remote")
        git(other, "push", "-q", "origin", "HEAD:main")
        self.unchanged(*self.start()[::2], why="fast-forward")
        self.assertEqual(git(self.repo, "rev-parse", "main"), mine)


def review(verdict=None, commit="abc", body="", state="COMMENTED", at="2026-12-20T10:00:00Z", url="https://r/1"):
    if verdict:
        body += "\n<!-- code-review:verdict verdict=%s pr=9 commit=%s round=1 -->" % (verdict, commit)
    return {"state": state, "body": body, "commit_id": commit, "submitted_at": at, "html_url": url}


BODY = """Code review: **REQUEST CHANGES** — PR #9 · 7

**blocker** `src/a.py:12` — It crashes on empty input.
- Why: no guard.
- Failure: `a([])` raises IndexError.
- Fix: return early.

**major** `src/b.py:3` — Wrong total.
- Why: off by one.
- Failure: total of [1, 2] is 2.
- Fix: include the last item.

**minor** `src/c.py:1` — A name is unclear.
- Why: x.
- Failure: a reader misreads it.
- Fix: rename.

Nits (optional, never blocking): `src/d.py:2` A typo.
"""


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.pr = {"number": 9, "state": "OPEN", "isCrossRepository": False, "headRefName": BRANCH,
                   "headRefOid": "abc", "baseRefName": "main", "url": "https://pr/9"}
        self.reviews = [review("approve", commit="old", at="2026-12-19T10:00:00Z"), review("request-changes", body=BODY)]

    def found(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(review_findings, "pull", lambda number: self.pr), \
                mock.patch.object(review_findings, "reviews_of", lambda number: self.reviews), \
                redirect_stdout(out), redirect_stderr(err):
            code = review_findings.main(["--pr", "9"])
        return code, out.getvalue(), err.getvalue()

    def refused(self, why):
        code, out, err = self.found()
        self.assertEqual((code, out), (1, ""), err)
        self.assertIn(why, err)

    def test_the_latest_request_for_changes_gives_its_blockers_and_majors_to_fix(self):
        code, out, err = self.found()
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual((data["pr"], data["branch"], data["base"], data["head"]), (9, BRANCH, "main", "abc"))
        self.assertEqual(data["review"], {"url": "https://r/1", "commit": "abc", "verdict": "request-changes"})
        self.assertEqual([(f["severity"], f["file"], f["line"]) for f in data["fix"]],
                         [("blocker", "src/a.py", 12), ("major", "src/b.py", 3)])
        self.assertEqual(data["fix"][0], {"severity": "blocker", "file": "src/a.py", "line": 12,
                                          "claim": "It crashes on empty input.", "why": "no guard.",
                                          "failure": "`a([])` raises IndexError.", "fix": "return early."})
        self.assertEqual([(f["severity"], f["claim"]) for f in data["left"]],
                         [("minor", "A name is unclear."), ("nit", "`src/d.py:2` A typo.")])

    def test_a_merged_closed_or_forked_pr_is_refused(self):
        for state in ("MERGED", "CLOSED"):
            with self.subTest(state=state):
                self.pr["state"] = state
                self.refused("is %s" % state.lower())
        self.pr["state"], self.pr["isCrossRepository"] = "OPEN", True
        self.refused("from a fork")

    def test_a_pr_whose_latest_verdict_asks_for_no_changes_is_refused(self):
        for reviews, why in (([], "no review"), ([review(body="Looks fine.")], "no review"),
                             ([review("request-changes", body=BODY, at="2026-12-19T10:00:00Z"), review("approve")],
                              "approve"),
                             ([review("stop", body=BODY)], "stopped")):
            with self.subTest(why=why):
                self.reviews = reviews
                self.refused(why)

    def test_the_latest_review_is_the_last_submitted_whatever_order_they_come_in(self):
        self.reviews = [review("approve", at="2026-12-21T10:00:00Z"), review("request-changes", body=BODY)]
        self.refused("approve")
        self.reviews.reverse()
        self.refused("approve")

    def test_a_person_asking_for_changes_counts_and_their_text_is_kept_whole(self):
        self.reviews = [review(state="CHANGES_REQUESTED", body="Please rename `x` and add a test.", url="https://r/2")]
        code, out, err = self.found()
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["review"]["verdict"], "changes-requested")
        self.assertEqual(data["fix"], [])
        self.assertEqual(data["text"], "Please rename `x` and add a test.")

    def test_a_review_of_an_older_commit_is_named(self):
        self.pr["headRefOid"] = "def"
        data = json.loads(self.found()[1])
        self.assertIn("older commit", data["note"])


class CommandTest(unittest.TestCase):
    def text(self, name):
        return (SHARED / "commands" / (name + ".md")).read_text(encoding="utf-8")

    def test_start_runs_its_script_and_never_stacks(self):
        text = self.text("start")
        self.assertIn("python {{PLUGIN_ROOT}}/skills/ship-change/scripts/start_ticket.py --issue", text)
        self.assertIn("never", text)

    def test_address_review_fixes_test_first_never_force_pushes_and_ends_on_the_default_branch(self):
        text = " ".join(self.text("address-review").split())
        self.assertIn("python {{PLUGIN_ROOT}}/skills/ship-change/scripts/review_findings.py --pr", text)
        for part in ("test-driven-development", "Never force-push", "In review",
                     "git checkout \"$base\" && git pull --ff-only", "fixed", "not fixed"):
            self.assertIn(part, text)
        self.assertNotIn("--force-with-lease", text)

    def test_both_developers_have_both_commands_from_one_source(self):
        root = PLUGIN.parent
        for plugin in ("developer", "typescript-developer"):
            manifest = json.loads((root / plugin / "plugin.json").read_text(encoding="utf-8"))
            for name in ("start", "address-review"):
                self.assertIn(name, manifest["shared_commands"], plugin)
                self.assertFalse((root / plugin / "commands" / (name + ".md")).exists(), plugin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
