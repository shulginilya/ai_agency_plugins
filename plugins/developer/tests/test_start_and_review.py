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

sys.path.insert(0, str(SHARED / "skills" / "ticket-claims" / "scripts"))
import claims  # noqa: E402

BRANCH = "7-feat-thing"
MAIN_FOLDER = '[ "$(git rev-parse --path-format=absolute --git-dir)" = "$(git rev-parse --path-format=absolute --git-common-dir)" ]'


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class StartCase(unittest.TestCase):
    """A repository with an origin, a ticket #7 on board 1, and gh and board.py answered here. No tests of its own."""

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
        self.epic, self.epic_column, self.epic_boards, self.epic_fails = None, "In Definition", [1], False
        cwd = os.getcwd()
        os.chdir(str(self.repo))
        self.addCleanup(os.chdir, cwd)

    def board(self, *args):
        if self.epic is not None and "--issue" in args and args[args.index("--issue") + 1] == str(self.epic):
            if args[0] == "where":
                return {"issue": self.epic, "boards": [{"number": n, "title": "B%d" % n, "status": self.epic_column}
                                                       for n in self.epic_boards]}
            if args[0] == "move":
                if self.epic_fails:
                    raise start_ticket.ship_check.CheckError("board.py move failed: no access")
                self.moves.append(args)
                self.epic_column = args[args.index("--status") + 1]
                return {"status": self.epic_column}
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
                mock.patch.object(start_ticket, "epic_of", lambda number: self.epic), \
                redirect_stdout(out), redirect_stderr(err):
            code = start_ticket.main(["--issue", "7", "--default", "main", *args])
        return code, out.getvalue(), err.getvalue()

    def unchanged(self, code, err, why):
        self.assertEqual(code, 1, err)
        self.assertIn(why, err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH), "")
        self.assertEqual(self.moves, [])

class StartTest(StartCase):
    """start in the main folder."""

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
        for column in ("Backlog", "In Definition", "In review", "QA", "Ready for Merge", "Done"):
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
        git(self.repo, "checkout", "-q", BRANCH)
        (self.repo / "e.txt").write_text("e\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "its own work, on top")
        git(self.repo, "checkout", "-q", "5-feat-other")
        self.moves = []
        code, _, err = self.start()  # from 5-feat-other, which it must come back to
        self.assertEqual(code, 1)
        self.assertIn("5-feat-other", err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "5-feat-other")
        self.assertEqual(self.moves, [])

    def test_its_branch_made_from_another_tickets_branch_with_no_commit_of_its_own_is_refused(self):
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        git(self.repo, "push", "-q", "origin", "5-feat-other")
        git(self.repo, "branch", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn("5-feat-other", err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(self.moves, [])

    def _own_work(self):
        git(self.repo, "checkout", "-qb", BRANCH)
        (self.repo / "d.txt").write_text("d\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "work so far")

    def test_another_tickets_branch_made_from_its_own_is_no_base(self):
        for how in ("branch", "checkout"):
            with self.subTest(how=how):
                self._own_work()
                if how == "branch":
                    git(self.repo, "branch", "9-feat-next", BRANCH)
                else:
                    git(self.repo, "checkout", "-qb", "9-feat-next")
                git(self.repo, "checkout", "-q", "main")
                code, _, err = self.start()
                self.assertEqual(code, 0, err)
                git(self.repo, "checkout", "-q", "main")
                git(self.repo, "branch", "-qD", BRANCH, "9-feat-next")

    def test_a_later_switch_from_its_branch_to_the_one_it_is_built_on_changes_nothing(self):
        git(self.repo, "checkout", "-qb", "9-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        git(self.repo, "checkout", "-qb", BRANCH)  # stacked on 9-feat-other
        git(self.repo, "checkout", "-q", "9-feat-other")  # an ordinary switch, later
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn("9-feat-other", err)

    def test_a_deleted_branch_of_the_same_name_does_not_vouch_for_the_new_one(self):
        self._own_work()
        git(self.repo, "checkout", "-qb", "9-feat-other")  # once made from the ticket's branch
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "branch", "-qD", BRANCH, "9-feat-other")
        git(self.repo, "checkout", "-qb", "9-feat-other")  # now from main, and the ticket's branch on top of it
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        git(self.repo, "checkout", "-qb", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn("9-feat-other", err)

    def test_a_deleted_pair_made_at_the_same_commit_does_not_vouch_for_the_new_one(self):
        old = dict(os.environ, GIT_COMMITTER_DATE="2026-01-01T00:00:00Z")  # an earlier day: the moves are older
        for step in (("checkout", "-qb", BRANCH), ("checkout", "-qb", "9-feat-other"), ("checkout", "-q", "main"),
                     ("branch", "-qD", BRANCH, "9-feat-other")):
            subprocess.run(["git", *step], cwd=str(self.repo), env=old, check=True, capture_output=True)
        git(self.repo, "checkout", "-qb", "9-feat-other")  # at the same commit as the deleted pair
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other ticket")
        git(self.repo, "checkout", "-qb", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn("9-feat-other", err)

    def test_an_older_copy_of_its_own_branch_is_no_base(self):
        self._own_work()
        git(self.repo, "push", "-q", "origin", BRANCH + ":" + BRANCH + "-old")
        (self.repo / "e.txt").write_text("e\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "more")
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "fetch", "-q")
        code, _, err = self.start()
        self.assertEqual(code, 0, err)

    def test_a_copy_of_its_own_branch_is_no_base(self):
        git(self.repo, "checkout", "-qb", BRANCH)
        (self.repo / "d.txt").write_text("d\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "work so far")
        git(self.repo, "branch", BRANCH + "-backup")
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 0, err)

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
        git(self.repo, "checkout", "-qb", "5-feat-other")  # it comes back to where it started
        code, _, err = self.start()
        self.assertEqual((code, git(self.repo, "branch", "--show-current")), (1, "5-feat-other"), err)


class WorktreeTest(StartCase):
    """#290: a ticket worked in its own git worktree, beside the main folder that has main checked out."""

    def board(self, *args):
        if args[0] == "branch":
            return {"branch": "%s-feat-thing" % args[args.index("--issue") + 1]}
        return super().board(*args)

    def start(self, *args, issue="7"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(start_ticket, "board", self.board), \
                mock.patch.object(start_ticket, "issue_state", lambda number: self.state), \
                mock.patch.object(start_ticket, "epic_of", lambda number: self.epic), \
                redirect_stdout(out), redirect_stderr(err):
            code = start_ticket.main(["--issue", issue, "--default", "main", *args])
        return code, out.getvalue(), err.getvalue()

    def pushed_elsewhere(self):
        other = self.repo.parent / "other"
        git(self.repo.parent, "clone", "-q", str(self.origin), str(other))
        for key, value in (("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false")):
            git(other, "config", key, value)
        (other / "b.txt").write_text("b\n", encoding="utf-8")
        git(other, "add", ".")
        git(other, "commit", "-qm", "merged elsewhere")
        git(other, "push", "-q", "origin", "HEAD:main")
        return git(other, "rev-parse", "HEAD")

    def linked(self, name="wt"):
        path = self.repo.parent / name
        git(self.repo, "worktree", "add", "-q", "--detach", str(path))
        return path

    def main_folder_untouched(self, head):
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_in_a_linked_worktree_it_branches_there_and_leaves_the_main_folder_alone(self):
        head = git(self.repo, "rev-parse", "HEAD")
        tip = self.pushed_elsewhere()
        wt = self.linked()
        os.chdir(str(wt))
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(wt, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(wt, "rev-parse", "HEAD"), tip)
        self.main_folder_untouched(head)
        self.assertEqual(self.moves, [("move", "--project", "1", "--issue", "7", "--status", "In progress")])
        self.assertIn(BRANCH, out)

    def test_two_linked_worktrees_get_their_two_tickets(self):
        head = git(self.repo, "rev-parse", "HEAD")
        tip = self.pushed_elsewhere()
        first, second = self.linked("wt7"), self.linked("wt8")
        os.chdir(str(first))
        self.assertEqual(self.start(issue="7")[0], 0)
        os.chdir(str(second))
        code, _, err = self.start(issue="8")
        self.assertEqual(code, 0, err)
        self.assertEqual(git(first, "branch", "--show-current"), "7-feat-thing")
        self.assertEqual(git(second, "branch", "--show-current"), "8-feat-thing")
        self.assertEqual((git(first, "rev-parse", "HEAD"), git(second, "rev-parse", "HEAD")), (tip, tip))
        self.main_folder_untouched(head)

    def test_worktree_makes_the_tickets_folder_beside_the_main_one_and_reuses_it(self):
        head = git(self.repo, "rev-parse", "HEAD")
        tip = self.pushed_elsewhere()
        path = self.repo.parent / "repo-7"
        code, out, err = self.start("--worktree")
        self.assertEqual(code, 0, err)
        self.assertEqual(git(path, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(path, "rev-parse", "HEAD"), tip)
        self.assertIn(str(path.resolve()), out)
        self.assertIn('herdr worktree open --path "%s"' % path.resolve(), out)
        self.main_folder_untouched(head)
        (path / "work.txt").write_text("w\n", encoding="utf-8")
        self.column = "In progress"
        code, out, err = self.start("--worktree")
        self.assertEqual(code, 0, err)
        self.assertIn("already", out)
        self.assertTrue((path / "work.txt").exists())

    def test_worktree_leaves_changes_in_the_main_folder_where_they_are(self):
        (self.repo / "a.txt").write_text("mine\n", encoding="utf-8")
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.repo / "a.txt").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")

    def test_worktree_refuses_a_folder_at_its_path_on_another_branch_or_not_a_worktree(self):
        path = self.repo.parent / "repo-7"
        git(self.repo, "worktree", "add", "-q", "-b", "5-feat-other", str(path))
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn(str(path.resolve()), err)
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH), "")
        self.assertEqual(self.moves, [])
        git(self.repo, "worktree", "remove", str(path))
        path.mkdir()
        (path / "x.txt").write_text("x\n", encoding="utf-8")
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn(str(path.resolve()), err)
        self.assertEqual(self.moves, [])

    def test_in_a_linked_worktree_it_takes_up_the_tickets_own_branch_at_its_own_commit(self):
        wt = self.linked()
        os.chdir(str(wt))
        self.assertEqual(self.start()[0], 0)
        (wt / "work.txt").write_text("w\n", encoding="utf-8")
        git(wt, "add", ".")
        git(wt, "commit", "-qm", "work on #7")
        mine = git(wt, "rev-parse", "HEAD")
        self.pushed_elsewhere()
        git(wt, "checkout", "-q", "--detach")
        self.column = "In progress"
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(wt, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(wt, "rev-parse", "HEAD"), mine)
        self.assertIn("already exists", out)

    def test_a_checkout_git_refuses_changes_nothing_and_says_so(self):
        # 7's branch tracks new.txt; the linked worktree has an untracked new.txt in the way.
        git(self.repo, "branch", BRANCH)
        wt = self.linked()
        git(wt, "checkout", "-q", BRANCH)
        (wt / "new.txt").write_text("tracked\n", encoding="utf-8")
        git(wt, "add", ".")
        git(wt, "commit", "-qm", "new.txt")
        git(wt, "checkout", "-q", "--detach", "main")
        (wt / "new.txt").write_text("untracked\n", encoding="utf-8")
        os.chdir(str(wt))
        code, out, err = self.start()
        self.assertEqual(code, 1, out)
        self.assertIn("could not check out %s" % BRANCH, err)
        self.assertEqual(git(wt, "branch", "--show-current"), "")
        self.assertEqual(self.moves, [])
        os.chdir(str(self.repo))  # the same in the main folder: it goes back to where it started
        git(wt, "checkout", "-q", "--detach")
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "new.txt").write_text("untracked\n", encoding="utf-8")
        code, _, err = self.start()
        self.assertEqual(code, 1)
        self.assertIn("could not check out %s" % BRANCH, err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "5-feat-other")
        self.assertEqual(self.moves, [])

    def test_in_the_main_folder_a_branch_checked_out_in_a_worktree_is_refused(self):
        git(self.repo, "branch", BRANCH)
        wt = self.repo.parent / "wt"
        git(self.repo, "worktree", "add", "-q", str(wt), BRANCH)
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn(str(wt.resolve()), err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")
        self.assertEqual(self.moves, [])

    def test_worktree_refuses_a_registered_worktree_whose_folder_is_gone_and_makes_no_branch(self):
        path = self.repo.parent / "repo-7"
        git(self.repo, "worktree", "add", "-q", "--detach", str(path))
        import shutil
        shutil.rmtree(str(path))
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn("git worktree prune", err)
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH), "")
        self.assertEqual(self.moves, [])

    def test_a_failed_worktree_add_takes_its_new_branch_away_again(self):
        with mock.patch.object(start_ticket, "git", side_effect=self._failing_add):
            code, _, err = self.start("--worktree")
        self.assertEqual(code, 2, err)
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH), "")
        self.assertEqual(self.moves, [])

    def _failing_add(self, *args):
        if args[:2] == ("worktree", "add"):
            return subprocess.CompletedProcess(args, 128, "", "fatal: could not create the folder")
        return start_ticket.ship_check.git(*args)

    def test_a_branch_another_session_made_meanwhile_is_left_alone(self):
        # Two panes start #7 at once: both find no branch; the other one makes it first.
        def racing(*args):
            if args[:1] == ("branch",) and BRANCH in args and not git(self.repo, "branch", "--list", BRANCH):
                git(self.repo, "branch", BRANCH, "origin/main")
            return start_ticket.ship_check.git(*args)
        with mock.patch.object(start_ticket, "git", side_effect=racing):
            code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn("start it again", err)
        self.assertEqual(git(self.repo, "branch", "--list", BRANCH).strip(), BRANCH)
        self.assertFalse((self.repo.parent / "repo-7").exists())
        self.assertEqual(self.moves, [])

    def test_worktree_refuses_a_bare_repository_layout(self):
        bare = self.repo.parent / "proj" / ".bare"
        git(self.repo.parent, "clone", "-q", "--bare", str(self.origin), str(bare))
        main = self.repo.parent / "proj" / "main"
        git(bare, "worktree", "add", "-q", str(main), "main")
        for key, value in (("user.email", "t@example.com"), ("user.name", "T")):
            git(main, "config", key, value)
        git(main, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
        git(main, "fetch", "-q", "origin")
        os.chdir(str(main))
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn("bare", err)
        self.assertFalse((bare.parent / ".bare-7").exists())
        self.assertEqual(self.moves, [])

    def test_worktree_from_a_linked_worktree_makes_the_ticket_its_own_beside_the_main_folder(self):
        wt = self.linked("repo-5")
        os.chdir(str(wt))
        git(wt, "checkout", "-qb", "5-feat-other")
        code, out, err = self.start("--worktree")
        self.assertEqual(code, 0, err)
        path = self.repo.parent / "repo-7"
        self.assertEqual(git(path, "branch", "--show-current"), BRANCH)
        self.assertEqual(git(wt, "branch", "--show-current"), "5-feat-other")
        self.assertIn(str(path.resolve()), out)

    def test_worktree_takes_up_the_tickets_existing_branch_at_its_own_commit(self):
        git(self.repo, "checkout", "-qb", BRANCH)
        (self.repo / "work.txt").write_text("w\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "work on #7")
        mine = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        self.column = "In progress"
        code, out, err = self.start("--worktree")
        self.assertEqual(code, 0, err)
        path = self.repo.parent / "repo-7"
        self.assertEqual((git(path, "branch", "--show-current"), git(path, "rev-parse", "HEAD")), (BRANCH, mine))

    def test_worktree_refuses_a_stacked_branch_or_one_checked_out_elsewhere(self):
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other")
        git(self.repo, "checkout", "-qb", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        path = self.repo.parent / "repo-7"
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn("5-feat-other", err)
        self.assertFalse(path.exists())
        self.assertEqual(self.moves, [])
        git(self.repo, "branch", "-qD", BRANCH)
        git(self.repo, "checkout", "-qb", BRANCH, "main")
        code, _, err = self.start("--worktree")
        self.assertEqual(code, 1, err)
        self.assertIn("checked out in %s" % self.repo.resolve(), err)
        self.assertFalse(path.exists())
        self.assertEqual(self.moves, [])

    def test_its_refusals_hold_in_a_linked_worktree(self):
        wt = self.linked()
        os.chdir(str(wt))
        (wt / "a.txt").write_text("changed\n", encoding="utf-8")
        self.assertIn("uncommitted changes", self.start()[2])
        git(wt, "checkout", "-q", "--", "a.txt")
        self.state = "CLOSED"
        self.assertIn("#7 is closed", self.start()[2])
        self.state, self.column = "OPEN", "QA"
        self.assertIn("is in QA", self.start()[2])
        self.column = "Ready"
        git(wt, "checkout", "-qb", "5-feat-other")
        (wt / "c.txt").write_text("c\n", encoding="utf-8")
        git(wt, "add", ".")
        git(wt, "commit", "-qm", "other")
        git(wt, "checkout", "-qb", BRANCH)
        git(wt, "checkout", "-q", "--detach")
        code, _, err = self.start()
        self.assertEqual(code, 1)
        self.assertIn("5-feat-other", err)
        self.assertEqual(self.moves, [])
        self.assertEqual(git(self.repo, "branch", "--show-current"), "main")

    def test_a_branch_checked_out_in_another_folder_is_refused(self):
        git(self.repo, "checkout", "-qb", BRANCH)
        wt = self.linked()
        os.chdir(str(wt))
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn(str(self.repo.resolve()), err)
        self.assertEqual(self.moves, [])


class ClaimTest(StartCase):
    """#291: start claims the ticket for the folder it is worked in, so two sessions never work the same one."""

    def where(self):
        return self.repo / ".git" / "crew-claims"

    def holder(self):
        claim = claims.read(self.where(), 7)
        return claim and claim["holder"]

    def other(self, name="other"):
        folder = self.repo.parent / name
        folder.mkdir()
        return folder

    def test_start_claims_the_ticket_for_its_folder_and_its_own_claim_never_stops_it(self):
        code, _, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.holder(), str(self.repo.resolve()))
        self.assertEqual(claims.read(self.where(), 7)["branch"], BRANCH)
        self.column = "In progress"
        self.assertEqual(self.start()[0], 0)

    def test_a_ticket_another_folder_holds_is_refused_and_nothing_changes(self):
        other = self.other()
        claims.take(self.where(), 7, other, BRANCH)
        self.unchanged(*self.start()[::2], why="claimed by %s" % other.resolve())
        self.assertEqual(self.holder(), str(other.resolve()))
        self.unchanged(*self.start("--take-over")[::2], why="another session is working on it")

    def test_a_stale_claim_is_taken_only_with_take_over_and_names_the_old_holder(self):
        other = self.other()
        claims.take(self.where(), 7, other, BRANCH, now=start_ticket.time.time() - claims.STALE - 10)
        self.unchanged(*self.start()[::2], why="--take-over")
        code, out, err = self.start("--take-over")
        self.assertEqual(code, 0, err)
        self.assertIn("Took over the claim on #7 from %s" % other.resolve(), out)
        self.assertEqual(self.holder(), str(self.repo.resolve()))

    def test_a_claim_whose_folder_is_gone_is_taken_and_named(self):
        other = self.other()
        claims.take(self.where(), 7, other, BRANCH)
        other.rmdir()
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertIn("Took over the claim on #7 from %s" % other.resolve(), out)

    def test_a_refusal_after_the_claim_gives_it_back(self):
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other")
        git(self.repo, "checkout", "-qb", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start()
        self.assertEqual(code, 1, err)
        self.assertIn("5-feat-other", err)
        self.assertIsNone(claims.read(self.where(), 7))

    def test_a_refusal_keeps_a_claim_the_folder_already_held(self):
        claims.take(self.where(), 7, self.repo, BRANCH)
        self.state = "CLOSED"  # refused before the claim step
        self.assertEqual(self.start()[0], 1)
        self.state = "OPEN"
        (self.repo / "new.txt").write_text("x\n", encoding="utf-8")
        git(self.repo, "branch", BRANCH)
        wt = self.repo.parent / "wt"
        git(self.repo, "worktree", "add", "-q", str(wt), BRANCH)  # refused after the claim step
        self.assertEqual(self.start()[0], 1)
        self.assertEqual(self.holder(), str(self.repo.resolve()))

    def test_a_worktree_another_start_is_making_is_refused_and_its_claim_kept(self):
        coming = self.repo.parent / "repo-7"
        claims.take(self.where(), 7, coming, BRANCH, run="other", pending=True)
        self.unchanged(*self.start()[::2], why="claimed by %s" % coming.resolve())
        self.unchanged(*self.start("--worktree")[::2], why="claimed by %s" % coming.resolve())
        self.assertEqual(claims.read(self.where(), 7)["run"], "other")

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "a read-only folder needs POSIX permissions and a user who is not root")
    def test_a_claims_folder_it_cannot_write_stops_start_with_exit_2(self):
        self.where().mkdir()
        os.chmod(str(self.where()), 0o555)
        self.addCleanup(os.chmod, str(self.where()), 0o755)
        code, _, err = self.start()
        self.assertEqual(code, 2, err)
        self.assertIn("could not claim #7", err)
        self.assertEqual(self.moves, [])

    def test_a_refusal_after_a_take_over_puts_the_old_claim_back(self):
        other = self.other()
        claims.take(self.where(), 7, other, BRANCH, now=start_ticket.time.time() - claims.STALE - 10, run="old")
        before = claims.read(self.where(), 7)
        git(self.repo, "checkout", "-qb", "5-feat-other")
        (self.repo / "c.txt").write_text("c\n", encoding="utf-8")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "other")
        git(self.repo, "checkout", "-qb", BRANCH)
        git(self.repo, "checkout", "-q", "main")
        code, _, err = self.start("--take-over")
        self.assertEqual(code, 1, err)
        self.assertEqual(claims.read(self.where(), 7), before)

    def test_worktree_claims_the_ticket_for_its_new_folder(self):
        making = []
        real = start_ticket.new_worktree

        def watched(*args):
            making.append(claims.read(self.where(), 7).get("pending"))  # while the folder is being made
            return real(*args)

        start_ticket.new_worktree = watched
        self.addCleanup(setattr, start_ticket, "new_worktree", real)
        code, _, err = self.start("--worktree")
        self.assertEqual(making, [True])
        self.assertEqual(code, 0, err)
        self.assertEqual(self.holder(), str((self.repo.parent / "repo-7").resolve()))
        self.assertNotIn("pending", claims.read(self.where(), 7))  # settled once the folder exists

    def test_a_linked_worktree_claims_it_for_itself_and_the_main_folder_is_then_refused(self):
        wt = self.repo.parent / "wt"
        git(self.repo, "worktree", "add", "-q", "--detach", str(wt))
        os.chdir(str(wt))
        self.assertEqual(self.start()[0], 0)
        self.assertEqual(self.holder(), str(wt.resolve()))
        os.chdir(str(self.repo))
        self.moves = []
        code, _, err = self.start()
        self.assertEqual(code, 1)
        self.assertIn("claimed by %s" % wt.resolve(), err)
        self.assertEqual(self.moves, [])


class EpicTest(StartCase):
    """#297: starting a ticket of an epic moves the epic's card to In progress, one column at a time."""

    def epic_moves(self):
        return [m[m.index("--status") + 1] for m in self.moves if m[m.index("--issue") + 1] == "289"]

    def again(self):
        """Back to a ticket not started yet, so start runs again from Ready."""
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "branch", "-qD", BRANCH)
        claims.release(self.repo / ".git" / "crew-claims", 7)
        self.moves, self.column = [], "Ready"

    def test_the_epic_goes_one_column_at_a_time_to_in_progress(self):
        self.epic = 289
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.epic_moves(), ["Backlog", "Ready", "In progress"])
        self.assertIn("Moved epic #289 from In Definition to In progress on board 1", out)

    def test_an_epic_in_ready_moves_one_column(self):
        self.epic, self.epic_column = 289, "Ready"
        self.assertEqual(self.start()[0], 0)
        self.assertEqual(self.epic_moves(), ["In progress"])

    def test_an_epic_already_in_progress_or_later_stays(self):
        for column in ("In progress", "In review", "Done"):
            self.epic, self.epic_column = 289, column
            code, out, err = self.start()
            self.assertEqual(code, 0, err)
            self.assertEqual(self.epic_moves(), [], column)
            self.assertNotIn("epic", out)
            self.again()

    def test_no_epic_or_an_epic_on_another_board_moves_no_other_card(self):
        self.assertEqual(self.start()[0], 0)
        self.assertEqual([m[m.index("--issue") + 1] for m in self.moves], ["7"])
        self.again()
        self.epic, self.epic_boards = 289, [2]
        self.assertEqual(self.start()[0], 0)
        self.assertEqual(self.epic_moves(), [])

    def test_a_failed_epic_move_is_reported_and_the_start_still_succeeds(self):
        self.epic, self.epic_fails = 289, True
        code, out, err = self.start()
        self.assertEqual(code, 0, err)
        self.assertEqual(git(self.repo, "branch", "--show-current"), BRANCH)
        self.assertIn("Could not move epic #289", out)
        self.assertIn("ticket-management", out)

    def test_an_epic_that_cannot_be_looked_up_never_stops_the_start(self):
        with mock.patch.object(start_ticket.subprocess, "run", side_effect=FileNotFoundError("gh")):
            self.assertIsNone(start_ticket.epic_of(7))

    def gh_says(self, stdout, code=0):
        """epic_of with GitHub's answer to its query: (the epic, the command it ran)."""
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="")
        with mock.patch.object(start_ticket.subprocess, "run", return_value=done) as run:
            return start_ticket.epic_of(7), run.call_args[0][0]

    def test_the_epic_is_read_from_github_with_its_repository(self):
        epic, args = self.gh_says("289 acme/shop acme/shop\n")
        self.assertEqual(epic, 289)
        self.assertIn("n=7", args)
        self.assertIn("query=" + start_ticket.EPIC_QUERY, args)
        self.assertIn("repository{nameWithOwner}", start_ticket.EPIC_QUERY)

    def test_an_epic_in_another_repository_is_not_this_repositorys_card(self):
        # acme/shop#7 is a sub-issue of acme/planning#12: acme/shop#12 is another ticket, never moved.
        self.assertIsNone(self.gh_says("12 acme/planning acme/shop\n")[0])
        self.assertEqual(self.gh_says("12 Acme/Shop acme/shop\n")[0], 12)  # GitHub names are not case-sensitive

    def test_no_parent_or_a_failed_lookup_is_no_epic(self):
        for stdout, code in (("null null acme/shop\n", 0), ("", 0), ("289 acme/shop acme/shop\n", 1)):
            self.assertIsNone(self.gh_says(stdout, code)[0], (stdout, code))


def review(verdict=None, commit="abc", body="", state="COMMENTED", at="2026-12-20T10:00:00Z", url="https://r/1",
           kind="code-review", user="captain"):
    if verdict:
        body += "\n<!-- %s:verdict verdict=%s pr=9 commit=%s round=1 -->" % (kind, verdict, commit)
    return {"state": state, "body": body, "commit_id": commit, "submitted_at": at, "html_url": url,
            "user": {"login": user}}


BODY = """Code review: **REQUEST CHANGES** — PR #9 · 7

**blocker** `src/a.py:12` — It crashes on empty input.
- Why: no guard.
- Failure: `a([])` raises IndexError.
- Fix: return early.

**major** `src/b.py:3` — Wrong total.
- Why: off by one.
- Failure: total of [1, 2] is 2.
- Fix: include the last item.

**major** `src/e.py` — The whole file is unused.
- Why: nothing imports it.
- Failure: a change to it
ships without any effect.
- Fix: delete it.

**minor** `src/c.py:1` — A name is unclear.
- Why: x.
- Failure: a reader misreads it.
- Fix: rename.

Nits (optional, never blocking): `src/d.py:2` A typo; a second one; `src/f.py:1` Another.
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
        self.assertEqual(data["reviews"], [{"by": "code-review", "url": "https://r/1", "commit": "abc",
                                             "verdict": "request-changes"}])
        self.assertEqual([(f["severity"], f["file"], f["line"]) for f in data["fix"]],
                         [("blocker", "src/a.py", 12), ("major", "src/b.py", 3), ("major", "src/e.py", None)])
        self.assertEqual(data["fix"][0], {"severity": "blocker", "file": "src/a.py", "line": 12,
                                          "claim": "It crashes on empty input.", "why": "no guard.",
                                          "failure": "`a([])` raises IndexError.", "fix": "return early.",
                                          "by": "code-review"})
        self.assertEqual(data["fix"][2]["failure"], "a change to it\nships without any effect.")
        self.assertEqual([(f["severity"], f["claim"]) for f in data["left"]],
                         [("minor", "A name is unclear."), ("nit", "`src/d.py:2` A typo; a second one"),
                          ("nit", "`src/f.py:1` Another.")])

    def test_blank_lines_inside_a_claim_or_a_field_are_kept(self):
        body = ("**major** `a.py:1` — Bad.\n\nsecond claim line\n- Why: w1\n\nafter blank\n- Failure: f\n- Fix: x\n\n"
                "**minor** `b.py:2` — m\n- Why: w\n- Failure: f\n- Fix: last fix\n\n"
                "Nits (optional, never blocking): `c.py:3` n\n")
        self.reviews = [review("request-changes", body=body)]
        data = json.loads(self.found()[1])
        found = data["fix"][0]
        self.assertEqual((found["claim"], found["why"], found["fix"]), ("Bad.\n\nsecond claim line", "w1\n\nafter blank", "x"))
        self.assertEqual(data["left"][0]["fix"], "last fix")

    def test_a_field_label_inside_a_value_is_text(self):
        body = "**major** `a.py:1` — Wrong.\n- Why: x.\n- Failure: input []\n- Why: not a label here\n- Fix: guard."
        self.reviews = [review("request-changes", body=body)]
        found = json.loads(self.found()[1])["fix"][0]
        self.assertEqual((found["failure"], found["fix"]), ("input []\n- Why: not a label here", "guard."))

    def test_the_typescript_reviewers_request_for_changes_counts_beside_the_code_reviewers(self):
        ts = ("**major** (types) `web/a.ts:4` — An any leaks.\n- Why: untyped.\n- Failure: a string passes.\n"
              "- Fix: type it.\n")
        self.reviews = [review("approve", at="2026-12-20T10:00:00Z"),
                        review("request-changes", body=ts, at="2026-12-20T10:05:00Z", kind="typescript-review",
                               url="https://r/ts")]
        code, out, err = self.found()
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual([r["by"] for r in data["reviews"]], ["typescript-review"])
        self.assertEqual([(f["file"], f["line"], f["by"]) for f in data["fix"]], [("web/a.ts", 4, "typescript-review")])
        # both ask: every reviewer's blockers and majors come back
        self.reviews[0] = review("request-changes", body=BODY, at="2026-12-20T10:00:00Z")
        data = json.loads(self.found()[1])
        self.assertEqual([r["by"] for r in data["reviews"]], ["code-review", "typescript-review"])
        self.assertEqual(len(data["fix"]), 4)
        # a request for changes on an older commit is a finished round
        self.reviews = [review("request-changes", body=ts, commit="old", at="2026-12-19T10:00:00Z",
                               kind="typescript-review"), review("approve")]
        self.refused("approve")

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
        self.assertEqual([(r["by"], r["verdict"]) for r in data["reviews"]], [("captain", "changes-requested")])
        self.assertEqual(data["fix"], [])
        self.assertEqual(data["reviews"][0]["text"], "Please rename `x` and add a test.")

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

    def test_a_step_returns_to_the_default_branch_only_in_the_main_folder(self):
        root = PLUGIN.parent
        docs = {"address-review": self.text("address-review"),
                "ship-change": (SHARED / "skills" / "ship-change" / "SKILL.md").read_text(encoding="utf-8"),
                "qa verify": (root / "qa" / "commands" / "verify.md").read_text(encoding="utf-8"),
                "acceptance-testing": (root / "_shared" / "skills" / "acceptance-testing" / "SKILL.md").read_text(
                    encoding="utf-8")}
        for name, text in docs.items():
            with self.subTest(doc=name):
                text = " ".join(text.split())
                self.assertIn(MAIN_FOLDER, text)
                self.assertIn("linked worktree", text)
                back = 'git checkout "$base" && git pull --ff-only'
                at = text.find(back)
                while at != -1:
                    self.assertIn(MAIN_FOLDER, text[max(0, at - 160):at],
                                  "%s returns to the default branch without checking the folder" % name)
                    at = text.find(back, at + 1)

    def test_start_names_the_worktree_option(self):
        text = self.text("start")
        self.assertIn("--worktree", text)
        self.assertIn("herdr worktree open", text)

    def test_start_says_when_a_claim_may_be_taken_over(self):
        text = " ".join(self.text("start").split())
        self.assertIn("--take-over", text)
        self.assertIn("only when the Captain asks", text)

    def test_both_developers_carry_the_ticket_claims_skill(self):
        root = PLUGIN.parent
        for plugin in ("developer", "typescript-developer", "crew"):
            manifest = json.loads((root / plugin / "plugin.json").read_text(encoding="utf-8"))
            self.assertIn("ticket-claims", manifest["shared_skills"], plugin)

    def test_the_crew_workflow_starts_tickets_and_answers_reviews_with_them(self):
        text = (SHARED / "skills" / "crew-workflow" / "SKILL.md").read_text(encoding="utf-8")
        steps = text.split('## "Do ticket #N"', 1)[1].split("## Routing", 1)[0]
        ready = steps.split("   - Ready:", 1)[1].split("\n   - ", 1)[0]
        self.assertIn("`/developer:start #N`", ready)
        changes = steps.split("   - request changes:", 1)[1].split("\n   - ", 1)[0]
        self.assertIn("`/developer:address-review <PR>`", changes)
        moves = text.split("## Who moves which card", 1)[1]
        self.assertIn("| Ready → In progress | `/developer:start`", moves)
        self.assertIn("| In progress → In review, after a fix | `/developer:address-review`", moves)

    def test_both_developers_have_both_commands_from_one_source(self):
        root = PLUGIN.parent
        for plugin in ("developer", "typescript-developer"):
            manifest = json.loads((root / plugin / "plugin.json").read_text(encoding="utf-8"))
            for name in ("start", "address-review"):
                self.assertIn(name, manifest["shared_commands"], plugin)
                self.assertFalse((root / plugin / "commands" / (name + ".md")).exists(), plugin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
