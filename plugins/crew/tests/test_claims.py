#!/usr/bin/env python3
"""The shared ticket-claims skill (#291): a lock file per ticket, so two sessions never work the same ticket."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent.parent / "_shared" / "skills" / "ticket-claims" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import claims  # noqa: E402

NOW = 1_800_000_000.0


def git(repo, *args):
    done = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


class ClaimsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.where = self.root / "claims"
        self.one, self.two = self.root / "one", self.root / "two"
        self.one.mkdir()
        self.two.mkdir()

    def take(self, folder, number=7, now=NOW, take_over=False):
        return claims.take(self.where, number, folder, "%d-feat-x" % number, now=now, take_over=take_over)

    def test_a_ticket_is_claimed_by_one_folder_and_refused_to_another(self):
        self.assertIsNone(self.take(self.one))
        claim = claims.read(self.where, 7)
        self.assertEqual((claim["ticket"], claim["holder"], claim["branch"]), (7, str(self.one.resolve()), "7-feat-x"))
        self.assertEqual((claim["taken"], claim["seen"]), (NOW, NOW))
        with self.assertRaises(claims.Held) as held:
            self.take(self.two, now=NOW + 60)
        self.assertEqual(held.exception.claim["holder"], str(self.one.resolve()))
        self.assertIn(str(self.one.resolve()), str(held.exception))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.one.resolve()))

    def test_its_own_claim_never_stops_a_folder_and_is_seen_again(self):
        self.take(self.one)
        self.assertIsNone(self.take(self.one, now=NOW + 100))
        self.assertEqual(claims.read(self.where, 7)["seen"], NOW + 100)
        self.assertEqual(claims.read(self.where, 7)["taken"], NOW)

    def test_folders_starting_at_the_same_moment_get_one_claim_between_them(self):
        folders = [self.root / ("f%d" % i) for i in range(8)]
        for folder in folders:
            folder.mkdir()
        won, lost, gate = [], [], threading.Barrier(len(folders))

        def race(folder):
            gate.wait()
            try:
                self.take(folder)
                won.append(folder)
            except claims.Held:
                lost.append(folder)

        threads = [threading.Thread(target=race, args=(f,)) for f in folders]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((len(won), len(lost)), (1, 7))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(won[0].resolve()))

    def test_processes_racing_for_many_tickets_get_one_claim_each(self):
        # Real processes, so the takes truly overlap: every ticket is won exactly once.
        script = (
            "import sys, time\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import claims\n"
            "where, me, go = sys.argv[2], sys.argv[3], float(sys.argv[4])\n"
            "time.sleep(max(0.0, go - time.time()))\n"
            "won = []\n"
            "for n in range(1, 301):\n"
            "    try:\n"
            "        claims.take(where, n, me, 'x', now=go)\n"
            "        won.append(n)\n"
            "    except claims.Held:\n"
            "        pass\n"
            "print(' '.join(map(str, won)))\n")
        folders = [self.root / ("p%d" % i) for i in range(8)]
        for folder in folders:
            folder.mkdir()
        import time
        go = time.time() + 1.5
        runs = [subprocess.Popen([sys.executable, "-c", script, str(SCRIPTS), str(self.where), str(f), repr(go)],
                                 stdout=subprocess.PIPE, text=True) for f in folders]
        won = [int(n) for run in runs for n in run.communicate(timeout=60)[0].split()]
        self.assertEqual(sorted(won), list(range(1, 301)))  # each ticket won once, by one process

    def _race_take_over(self, seed_holder, seen, take_over):
        script = (
            "import sys, time\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import claims\n"
            "where, me, go, over = sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5] == '1'\n"
            "time.sleep(max(0.0, go - time.time()))\n"
            "won = []\n"
            "for n in range(1, 201):\n"
            "    try:\n"
            "        claims.take(where, n, me, 'x', now=go, take_over=over)\n"
            "        won.append(n)\n"
            "    except claims.Held:\n"
            "        pass\n"
            "print(' '.join(map(str, won)))\n")
        for n in range(1, 201):
            claims.take(self.where, n, seed_holder, "x", now=seen)
        folders = [self.root / ("q%d" % i) for i in range(8)]
        for folder in folders:
            folder.mkdir(exist_ok=True)
        import time
        go = time.time() + 1.5
        runs = [subprocess.Popen([sys.executable, "-c", script, str(SCRIPTS), str(self.where), str(f), repr(go),
                                  "1" if take_over else "0"], stdout=subprocess.PIPE, text=True) for f in folders]
        return sorted(int(n) for run in runs for n in run.communicate(timeout=60)[0].split())

    def test_processes_taking_over_abandoned_claims_get_one_each(self):
        gone = self.root / "gone"
        gone.mkdir()
        won = self._race_take_over(gone, NOW, take_over=False)
        self.assertEqual(won, [])  # its folder still exists: live, refused to all
        gone.rmdir()
        import time
        self.assertEqual(self._race_take_over(gone, time.time(), take_over=False), list(range(1, 201)))

    def test_processes_taking_over_stale_claims_get_one_each(self):
        import time
        self.assertEqual(self._race_take_over(self.one, time.time() - claims.STALE - 60, take_over=True),
                         list(range(1, 201)))

    def test_a_claim_for_a_folder_still_being_made_is_not_abandoned(self):
        coming = self.root / "repo-7"  # start --worktree claims it before it makes the folder
        claims.take(self.where, 7, coming, "7-feat-x", now=NOW, run="A", pending=True)
        with self.assertRaises(claims.Held):
            self.take(self.two, now=NOW + 60)
        with self.assertRaises(claims.Held):  # the same folder from another run: that run is making it
            claims.take(self.where, 7, coming, "7-feat-x", now=NOW + 60, run="B", pending=True)
        self.assertIsNone(claims.release(self.where, 7, run="B"))  # B's give-back keeps A's claim
        self.assertEqual(claims.read(self.where, 7)["run"], "A")
        coming.mkdir()
        self.assertTrue(claims.settle(self.where, 7, "A"))
        self.assertNotIn("pending", claims.read(self.where, 7))
        self.assertFalse(claims.settle(self.where, 7, "B"))
        coming.rmdir()  # once made, a folder that is gone frees the claim as for any other
        self.assertIsNotNone(self.take(self.two, now=NOW + 120))

    def test_a_pending_claim_left_by_a_run_that_died_goes_stale(self):
        claims.take(self.where, 7, self.root / "never-made", "7-feat-x", now=NOW, run="A", pending=True)
        self.assertIsNotNone(self.take(self.two, now=NOW + claims.STALE + 1))

    def test_a_lock_left_by_a_session_that_died_is_broken(self):
        lock = self.where / ".7.lock"
        lock.mkdir(parents=True)
        import time
        os.utime(str(lock), (time.time() - claims.LOCK_STALE - 5,) * 2)
        self.assertIsNone(self.take(self.one))
        self.assertFalse(lock.exists())

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "a read-only folder needs POSIX permissions and a user who is not root")
    def test_a_claims_folder_it_cannot_write_gives_up_soon(self):
        self.take(self.one)
        os.chmod(str(self.where), 0o555)
        self.addCleanup(os.chmod, str(self.where), 0o755)
        import time
        for act in (lambda: claims.seen(self.where, self.one, now=NOW + 1),
                    lambda: self.take(self.two, 8),
                    lambda: claims.release(self.where, 7)):
            began = time.monotonic()
            with self.assertRaises(PermissionError):
                act()
            self.assertLess(time.monotonic() - began, claims.DENIED_WAIT + 2)
        self.assertEqual(claims.read(self.where, 7)["seen"], NOW)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "a read-only folder needs POSIX permissions and a user who is not root")
    def test_a_dead_sessions_lock_in_a_folder_it_cannot_write_gives_up_soon(self):
        self.take(self.one)
        lock = self.where / ".7.lock"
        lock.mkdir()
        import time
        os.utime(str(lock), (time.time() - claims.LOCK_STALE - 70,) * 2)
        os.chmod(str(self.where), 0o555)
        try:
            began = time.monotonic()
            with self.assertRaises(PermissionError):
                claims.seen(self.where, self.one, now=NOW + 1)
            took = time.monotonic() - began
        finally:
            os.chmod(str(self.where), 0o755)
        self.assertLess(took, claims.DENIED_WAIT + 2)

    def test_a_dead_sessions_lock_on_a_read_only_filesystem_gives_up_soon(self):
        import errno
        import time
        from unittest import mock
        self.take(self.one)
        lock = self.where / ".7.lock"
        lock.mkdir()
        os.utime(str(lock), (time.time() - claims.LOCK_STALE - 70,) * 2)
        real = os.rmdir

        def read_only(path, *args, **kwargs):
            if str(path) == str(lock):
                raise OSError(errno.EROFS, "Read-only file system", str(path))
            return real(path, *args, **kwargs)

        began = time.monotonic()
        with mock.patch.object(claims.os, "rmdir", read_only):
            with self.assertRaises(OSError):
                claims.seen(self.where, self.one, now=NOW + 1)
        self.assertLess(time.monotonic() - began, claims.DENIED_WAIT + 2)

    def test_sessions_breaking_a_dead_sessions_lock_never_hold_it_together(self):
        # 60 tickets, each with a lock left by a session that died; 8 processes go through every one.
        # Inside the lock each makes a marker file that must not exist: two inside at once would find it.
        script = (
            "import os, sys, time\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import claims\n"
            "where, go = Path(sys.argv[2]), float(sys.argv[3])\n"
            "time.sleep(max(0.0, go - time.time()))\n"
            "both = 0\n"
            "for n in range(1, 61):\n"
            "    with claims._locked(where, n):\n"
            "        try:\n"
            "            fd = os.open(str(where / ('in-%d' % n)), os.O_CREAT | os.O_EXCL | os.O_WRONLY)\n"
            "        except FileExistsError:\n"
            "            both += 1\n"
            "            continue\n"
            "        os.close(fd)\n"
            "        time.sleep(0.001)\n"
            "        os.remove(str(where / ('in-%d' % n)))\n"
            "print(both)\n")
        import time
        self.where.mkdir()
        dead = time.time() - claims.LOCK_STALE - 70
        for n in range(1, 61):
            lock = self.where / (".%d.lock" % n)
            lock.mkdir()
            (lock / "dead-session").touch()
            os.utime(str(lock), (dead, dead))
        go = time.time() + 1.5
        runs = [subprocess.Popen([sys.executable, "-c", script, str(SCRIPTS), str(self.where), repr(go)],
                                 stdout=subprocess.PIPE, text=True) for _ in range(8)]
        both = [int(run.communicate(timeout=60)[0].strip() or "-1") for run in runs]
        self.assertEqual(both, [0] * 8)
        self.assertEqual(sorted(n for n in os.listdir(str(self.where)) if n.startswith(".")), [])

    def test_a_lock_made_just_after_it_was_seen_stale_is_never_broken(self):
        # Session A breaks the dead lock and makes its own right after this session saw the dead one stale:
        # this session must not break A's lock, and gets in only once A lets go.
        import time
        from unittest import mock
        self.where.mkdir()
        lock = self.where / ".7.lock"
        lock.mkdir()
        dead = time.time() - claims.LOCK_STALE - 70
        os.utime(str(lock), (dead, dead))
        real = Path.stat
        calls = []

        def stat(path, *args, **kwargs):
            result = real(path, *args, **kwargs)
            if path == lock and not calls:
                calls.append(path)
                claims._remove_lock(lock)  # A, in between: the dead lock out, its own in
                lock.mkdir()
                (lock / "session-a").touch()
            return result

        inside = []
        with mock.patch.object(Path, "stat", stat):
            worker = threading.Thread(target=lambda: claims.release(self.where, 7) or inside.append(1))
            worker.start()
            time.sleep(0.3)
            self.assertTrue((lock / "session-a").exists())  # A's lock still stands
            self.assertEqual(inside, [])
            claims._remove_lock(lock)  # A lets go
            worker.join(10)
        self.assertEqual(inside, [1])

    def test_a_lock_whose_session_lost_it_is_not_removed_by_that_session(self):
        with claims._locked(self.where, 7):
            lock = self.where / ".7.lock"
            claims._remove_lock(lock)  # broken under it, then taken by another session
            lock.mkdir()
            (lock / "other-session").touch()
        self.assertTrue((lock / "other-session").exists())

    def test_a_pending_claim_of_a_run_that_died_is_adopted_by_the_next_run_of_its_folder(self):
        coming = self.root / "repo-7"
        claims.take(self.where, 7, coming, "7-feat-x", now=NOW, run="dead", pending=True)
        late = NOW + claims.STALE + 1
        self.assertIsNone(claims.take(self.where, 7, coming, "7-feat-x", now=late, run="next", pending=True))
        self.assertEqual(claims.read(self.where, 7)["run"], "next")
        self.assertTrue(claims.give_back(self.where, 7, "next"))  # so a refusal frees it at once
        self.assertIsNone(claims.read(self.where, 7))

    def test_a_give_back_puts_back_the_claim_it_took_over(self):
        claims.take(self.where, 7, self.one, "7-feat-x", now=NOW, run="old")
        late = NOW + claims.STALE + 1
        replaced = claims.take(self.where, 7, self.two, "7-feat-x", now=late, take_over=True, run="new")
        self.assertTrue(claims.give_back(self.where, 7, "new", replaced))
        self.assertEqual(claims.read(self.where, 7), replaced)
        self.assertFalse(claims.give_back(self.where, 7, "new", replaced))  # no longer this run's: kept

    def test_seen_never_brings_back_a_claim_released_while_it_ran(self):
        from unittest import mock
        self.take(self.one)
        listed = claims.all_claims(self.where)
        claims.release(self.where, 7)  # released after seen listed the claims, before it writes
        with mock.patch.object(claims, "all_claims", return_value=listed):
            self.assertEqual(claims.seen(self.where, self.one, now=NOW + 5), [])
        self.assertIsNone(claims.read(self.where, 7))

    def test_the_holder_reports_each_move_to_qa_once(self):
        # #292: the claim decides which session runs QA on a card moved to QA.
        self.take(self.one)
        self.assertTrue(claims.qa_turn(self.where, 7, self.one, "2026-01-01T10:00:00Z", now=NOW + 5))
        self.assertFalse(claims.qa_turn(self.where, 7, self.one, "2026-01-01T10:00:00Z", now=NOW + 6))
        self.assertTrue(claims.qa_turn(self.where, 7, self.one, "2026-01-02T10:00:00Z", now=NOW + 7))  # moved again
        self.assertEqual(claims.read(self.where, 7)["seen"], NOW + 7)

    def test_another_folders_live_claim_keeps_qa_off_this_session(self):
        self.take(self.one)
        self.assertFalse(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW + 60))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.one.resolve()))
        self.assertTrue(claims.qa_turn(self.where, 7, self.one, "m1", now=NOW + 61))  # the holder still reports it

    def test_with_no_live_claim_the_session_takes_it_and_reports(self):
        self.assertTrue(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW))  # no claim
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.two.resolve()))
        claims.release(self.where, 7)
        self.take(self.one)
        self.assertTrue(claims.qa_turn(self.where, 8, self.two, "m1", now=NOW))
        self.assertTrue(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW + claims.STALE + 1))  # stale
        gone = self.root / "gone"
        gone.mkdir()
        claims.take(self.where, 9, gone, "9-x", now=NOW)
        gone.rmdir()
        self.assertTrue(claims.qa_turn(self.where, 9, self.two, "m1", now=NOW + 1))  # its folder is gone
        self.assertEqual(claims.read(self.where, 7)["branch"], "7-feat-x")  # what it knew is kept

    def test_a_claim_for_a_worktree_still_being_made_is_not_taken_for_qa(self):
        coming = self.root / "repo-7"  # start --worktree has claimed it and is making the folder
        claims.take(self.where, 7, coming, "7-feat-x", now=NOW, run="A", pending=True)
        self.assertFalse(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW + 60))
        self.assertEqual(claims.read(self.where, 7)["run"], "A")
        self.assertTrue(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW + claims.STALE + 1))  # once stale

    def test_a_claim_taken_for_qa_records_the_prs_branch(self):
        self.assertTrue(claims.qa_turn(self.where, 7, self.two, "m1", now=NOW, branch="7-feat-x"))
        self.assertEqual(claims.read(self.where, 7)["branch"], "7-feat-x")
        claims.take(self.where, 8, self.two, "", now=NOW)  # its own claim, with no branch yet
        self.assertTrue(claims.qa_turn(self.where, 8, self.two, "m1", now=NOW, branch="8-fix-y"))
        self.assertEqual(claims.read(self.where, 8)["branch"], "8-fix-y")
        claims.take(self.where, 9, self.two, "9-a", now=NOW)
        self.assertTrue(claims.qa_turn(self.where, 9, self.two, "m1", now=NOW, branch="9-other"))
        self.assertEqual(claims.read(self.where, 9)["branch"], "9-a")  # a known branch is kept

    def test_sessions_seeing_a_move_to_qa_at_once_report_it_once(self):
        script = (
            "import sys, time\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import claims\n"
            "where, me, go = sys.argv[2], sys.argv[3], float(sys.argv[4])\n"
            "time.sleep(max(0.0, go - time.time()))\n"
            "print(' '.join(str(n) for n in range(1, 101) if claims.qa_turn(where, n, me, 'm1', now=go)))\n")
        folders = [self.root / ("s%d" % i) for i in range(6)]
        for folder in folders:
            folder.mkdir()
        import time
        go = time.time() + 1.5
        runs = [subprocess.Popen([sys.executable, "-c", script, str(SCRIPTS), str(self.where), str(f), repr(go)],
                                 stdout=subprocess.PIPE, text=True) for f in folders]
        reported = sorted(int(n) for run in runs for n in run.communicate(timeout=60)[0].split())
        self.assertEqual(reported, list(range(1, 101)))  # each move reported by exactly one session

    def test_a_give_back_frees_only_its_own_runs_claim(self):
        claims.take(self.where, 7, self.one, "7-feat-x", now=NOW, run="A")
        self.assertIsNone(claims.take(self.where, 7, self.one, "7-feat-x", now=NOW + 5, run="B"))  # refresh
        self.assertIsNone(claims.release(self.where, 7, run="B"))
        self.assertEqual(claims.release(self.where, 7, run="A")["holder"], str(self.one.resolve()))

    def test_a_stale_claim_is_refused_without_take_over_and_taken_with_it(self):
        self.take(self.one)
        late = NOW + claims.STALE + 1
        with self.assertRaises(claims.Held) as held:
            self.take(self.two, now=late)
        self.assertTrue(held.exception.stale)
        self.assertIn("--take-over", str(held.exception))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.one.resolve()))
        old = self.take(self.two, now=late, take_over=True)
        self.assertEqual(old["holder"], str(self.one.resolve()))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.two.resolve()))

    def test_a_live_claim_is_not_taken_over(self):
        self.take(self.one)
        with self.assertRaises(claims.Held):
            self.take(self.two, now=NOW + claims.STALE - 1, take_over=True)
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.one.resolve()))

    def test_a_claim_whose_folder_is_gone_is_free(self):
        gone = self.root / "gone"
        gone.mkdir()
        self.take(gone)
        gone.rmdir()
        old = self.take(self.two, now=NOW + 1)
        self.assertEqual(old["holder"], str(gone.resolve()))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.two.resolve()))

    def test_an_unreadable_claim_counts_as_held_until_it_goes_stale(self):
        self.where.mkdir()
        (self.where / "7.json").write_text("{not json", encoding="utf-8")
        os.utime(str(self.where / "7.json"), (NOW, NOW))
        with self.assertRaises(claims.Held):
            self.take(self.two, now=NOW + 60)
        with self.assertRaises(claims.Held):
            self.take(self.two, now=NOW + claims.STALE + 1)
        self.assertIsNotNone(self.take(self.two, now=NOW + claims.STALE + 1, take_over=True))
        self.assertEqual(claims.read(self.where, 7)["holder"], str(self.two.resolve()))

    def test_release_frees_the_ticket_and_says_whose_it_was(self):
        self.take(self.one)
        self.assertIsNone(claims.release(self.where, 7, holder=self.two))  # not its claim: kept
        self.assertIsNotNone(claims.read(self.where, 7))
        self.assertEqual(claims.release(self.where, 7)["holder"], str(self.one.resolve()))
        self.assertIsNone(claims.read(self.where, 7))
        self.assertIsNone(claims.release(self.where, 7))
        self.assertIsNone(self.take(self.two))

    def test_seen_refreshes_only_the_claims_its_folder_holds(self):
        self.take(self.one, 7)
        self.take(self.one, 8)
        self.take(self.two, 9)
        self.assertEqual(claims.seen(self.where, self.one, now=NOW + 300), [7, 8])
        self.assertEqual([claims.read(self.where, n)["seen"] for n in (7, 8, 9)], [NOW + 300, NOW + 300, NOW])
        self.assertEqual(claims.seen(self.root / "nowhere", self.one, now=NOW), [])

    def test_all_lists_every_claim_in_ticket_order(self):
        self.take(self.two, 12)
        self.take(self.one, 3)
        self.assertEqual([c["ticket"] for c in claims.all_claims(self.where)], [3, 12])
        self.assertEqual(claims.all_claims(self.root / "nowhere"), [])

    def test_the_claims_folder_is_shared_by_every_worktree_of_a_repository(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "-b", "main", str(repo))
        for key, value in (("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false")):
            git(repo, "config", key, value)
        (repo / "a.txt").write_text("a\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "first")
        wt = self.root / "repo-7"
        git(repo, "worktree", "add", "-q", "--detach", str(wt))
        here = claims.claims_dir(repo)
        self.assertEqual(here, (repo / ".git" / "crew-claims").resolve())
        self.assertEqual(claims.claims_dir(wt), here)
        (repo / "sub").mkdir()
        self.assertEqual(claims.claims_dir(repo / "sub"), here)

    def test_release_command_prints_whose_claim_it_was(self):
        repo = self.root / "repo"
        git(self.root, "init", "-q", "-b", "main", str(repo))
        claims.take(claims.claims_dir(repo), 7, self.one, "7-feat-x", now=NOW)
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        os.chdir(str(repo))
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = claims.main(["release", "--issue", "7"])
            self.assertEqual(code, 0, err.getvalue())
            self.assertIn("Released #7", out.getvalue())
            self.assertIn(str(self.one.resolve()), out.getvalue())
            with redirect_stdout(out), redirect_stderr(err):
                self.assertEqual(claims.main(["release", "--issue", "7"]), 0)
            self.assertIn("#7 is not claimed", out.getvalue())
            out = io.StringIO()
            claims.take(claims.claims_dir(repo), 8, self.two, "8-feat-y", now=NOW)
            with redirect_stdout(out):
                self.assertEqual(claims.main(["list"]), 0)
            self.assertEqual([c["ticket"] for c in json.loads(out.getvalue())["claims"]], [8])
        finally:
            os.chdir(cwd)



class StatusTest(unittest.TestCase):
    """#294: who works on which ticket, read-only."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        git(self.root, "init", "-q", "-b", "main", str(self.repo))
        git(self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first")
        self.where = claims.claims_dir(self.repo)

    def worktree(self, branch):
        folder = self.root / ("repo-" + branch.split("-", 1)[0] if branch[0].isdigit() else "repo-" + branch)
        git(self.repo, "worktree", "add", "-q", "-b", branch, str(folder))
        return folder

    def status(self, info=None, now=NOW):
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        os.chdir(str(self.repo))
        try:
            with mock.patch.object(claims, "issue_info", return_value={} if info is None else info), \
                    mock.patch.object(claims.time, "time", return_value=now), redirect_stdout(out), redirect_stderr(err):
                code = claims.main(["status"])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue()

    def row(self, out, number):
        return next(line for line in out.splitlines() if line.startswith("| #%d " % number))

    def test_each_claimed_ticket_is_listed_with_title_column_folder_branch_and_last_seen(self):
        seven, eight = self.worktree("7-feat-x"), self.worktree("8-fix-y")
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW - 120)
        claims.take(self.where, 8, eight, "8-fix-y", now=NOW - 5)
        out = self.status({7: ("Add the thing", "In progress"), 8: ("Fix | the bug", "In review")})
        seven_row, eight_row = self.row(out, 7), self.row(out, 8)
        for part in ("Add the thing", "In progress", str(seven), "7-feat-x", "2 min ago"):
            self.assertIn(part, seven_row)
        for part in ("Fix \\| the bug", "In review", str(eight), "8-fix-y", "just now"):
            self.assertIn(part, eight_row)
        self.assertLess(out.index("| #7 "), out.index("| #8 "))

    def test_a_claim_not_seen_for_30_minutes_is_marked_stale(self):
        seven, eight = self.worktree("7-feat-x"), self.worktree("8-fix-y")
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW - claims.STALE)
        claims.take(self.where, 8, eight, "8-fix-y", now=NOW - claims.STALE + 60)
        out = self.status()
        self.assertIn("stale", self.row(out, 7))
        self.assertNotIn("stale", self.row(out, 8))
        self.assertIn("30 min ago", self.row(out, 7))

    def test_a_ticket_worktree_no_claim_holds_is_listed_as_unclaimed(self):
        seven, nine = self.worktree("7-feat-x"), self.worktree("9-chore-z")
        self.worktree("spike")  # not a ticket's branch
        git(self.repo, "checkout", "-q", "-b", "5-main-work")  # the main folder, even on a ticket's branch
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW)
        out = self.status()
        unclaimed = out[out.index("Unclaimed"):]
        self.assertIn("#9", unclaimed)
        self.assertIn(str(nine), unclaimed)
        self.assertIn("9-chore-z", unclaimed)
        self.assertNotIn("#7", unclaimed)
        self.assertNotIn(str(self.repo) + " ", unclaimed)
        self.assertNotIn("(spike)", unclaimed)
        self.assertNotIn("#5", unclaimed)

    def test_with_nothing_claimed_it_says_so(self):
        out = self.status()
        self.assertIn("No ticket is claimed", out)
        self.assertNotIn("Unclaimed", out)

    def test_without_an_answer_from_github_the_claims_are_still_listed_with_a_question_mark(self):
        seven = self.worktree("7-feat-x")
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW)
        row = self.row(self.status({}), 7)
        self.assertEqual([cell.strip() for cell in row.strip("|").split("|")][1:3], ["?", "?"])
        self.assertIn(str(seven), row)

    def test_it_changes_no_claim_file_worktree_or_card(self):
        seven, eight = self.worktree("7-feat-x"), self.worktree("8-fix-y")
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW - claims.STALE * 3)
        claims.take(self.where, 8, eight, "8-fix-y", now=NOW)
        git(self.repo, "worktree", "add", "-q", "-b", "9-gone", str(self.root / "repo-9"))
        import shutil
        shutil.rmtree(str(self.root / "repo-9"))  # a worktree whose folder is gone: prune would drop it
        files = lambda: {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.where.iterdir()}
        trees = lambda: git(self.repo, "worktree", "list", "--porcelain")
        before, listed = files(), trees()
        sent = []

        def run(args, **kwargs):
            if args[:1] == ["gh"]:
                sent.append(args)
                return subprocess.CompletedProcess(args, 1, "", "offline")
            return real(args, **kwargs)

        real = subprocess.run
        out, cwd = io.StringIO(), os.getcwd()
        os.chdir(str(self.repo))
        try:
            with mock.patch.object(claims.subprocess, "run", run), redirect_stdout(out):
                self.assertEqual(claims.main(["status"]), 0)
        finally:
            os.chdir(cwd)
        self.assertEqual(files(), before)
        self.assertEqual(trees(), listed)
        self.assertEqual(len(sent), 1)  # cards: one read query, never a mutation
        query = next(a for a in sent[0] if a.startswith("query="))
        self.assertTrue(query.startswith("query=query("), query[:40])
        self.assertNotIn("mutation", query)

    def test_a_claim_whose_folder_is_gone_is_marked(self):
        seven, eight = self.worktree("7-feat-x"), self.root / "gone-8"
        claims.take(self.where, 7, seven, "7-feat-x", now=NOW)
        claims.take(self.where, 8, eight, "8-fix-y", now=NOW)  # its folder was never made, or was removed
        claims.take(self.where, 9, self.root / "coming-9", "9-z", now=NOW, run="A", pending=True)
        out = self.status()
        self.assertIn("folder gone", self.row(out, 8))
        self.assertNotIn("folder gone", self.row(out, 7))
        self.assertNotIn("folder gone", self.row(out, 9))  # start --worktree is still making it

    def test_a_hand_edited_claim_shows_its_files_ticket_and_never_crashes(self):
        self.where.mkdir(parents=True, exist_ok=True)
        (self.where / "8.json").write_text(json.dumps({"holder": str(self.repo)}), encoding="utf-8")
        (self.where / "9.json").write_text(json.dumps({"ticket": 4, "holder": str(self.repo), "seen": "x"}),
                                           encoding="utf-8")
        self.assertEqual([c["ticket"] for c in claims.all_claims(self.where)], [8, 9])
        out = self.status()
        self.assertNotIn("| #0 ", out)
        self.assertNotIn("| #4 ", out)
        self.assertIn("stale", self.row(out, 9))  # a "last seen" that is no time counts as never seen
        self.assertIn("stale", self.row(out, 8))

    def test_seen_on_a_hand_edited_claim_writes_only_its_own_file(self):
        # #300 review: a claim's ticket is its file's, for every reader and writer, so seen() never writes
        # one ticket's claim into another's file.
        other = self.root / "other"
        other.mkdir()
        claims.take(self.where, 4, other, "4-theirs", now=NOW)
        theirs = (self.where / "4.json").read_bytes()
        (self.where / "9.json").write_text(json.dumps({"ticket": 4, "holder": str(self.repo), "seen": NOW}),
                                           encoding="utf-8")
        self.assertEqual(claims.read(self.where, 9)["ticket"], 9)
        self.assertEqual(claims.seen(self.where, self.repo, now=NOW + 60), [9])
        self.assertEqual((self.where / "4.json").read_bytes(), theirs)
        self.assertEqual(claims.read(self.where, 9)["seen"], NOW + 60)

    def test_titles_and_columns_come_from_one_github_query(self):
        reply = {"data": {"repository": {
            "i7": {"title": "Add the thing", "projectItems": {"nodes": [
                {"fieldValueByName": {"name": "In progress"}}, {"fieldValueByName": None},
                {"fieldValueByName": {"name": "In progress"}}]}},
            "i8": {"title": "Fix", "projectItems": {"nodes": []}},
            "i9": None}}}
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, json.dumps(reply), "")

        with mock.patch.object(claims.subprocess, "run", run):
            info = claims.issue_info([7, 8, 9])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["gh", "api", "graphql"])
        query = next(a for a in calls[0] if a.startswith("query="))
        for number in (7, 8, 9):
            self.assertIn("i%d: issue(number:%d)" % (number, number), query)
        self.assertEqual(info, {7: ("Add the thing", "In progress"), 8: ("Fix", "no board")})
        for failure in (OSError("no gh"), subprocess.CompletedProcess([], 1, "", "boom"),
                        subprocess.CompletedProcess([], 0, "not json", "")):
            effect = {"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure}
            with mock.patch.object(claims.subprocess, "run", **effect):
                self.assertEqual(claims.issue_info([7]), {})
        self.assertEqual(claims.issue_info([]), {})

    def test_a_reply_with_errors_keeps_the_tickets_that_came_back(self):
        # gh exits 1 whenever the reply has errors, even when it carries data for the other tickets.
        reply = {"data": {"repository": {"i7": {"title": "Add the thing", "projectItems": {"nodes": [
                     {"fieldValueByName": {"name": "In review"}}]}}, "i8": None}},
                 "errors": [{"type": "NOT_FOUND", "path": ["repository", "i8"],
                             "message": "Could not resolve to an Issue with the number of 8."}]}
        done = subprocess.CompletedProcess([], 1, json.dumps(reply), "gh: Could not resolve to an Issue")
        with mock.patch.object(claims.subprocess, "run", return_value=done):
            self.assertEqual(claims.issue_info([7, 8]), {7: ("Add the thing", "In review")})
        for empty in ({"errors": [{"message": "Bad credentials"}]}, {"data": None}):
            done = subprocess.CompletedProcess([], 1, json.dumps(empty), "")
            with mock.patch.object(claims.subprocess, "run", return_value=done):
                self.assertEqual(claims.issue_info([7]), {})


class StatusCommandTest(unittest.TestCase):
    def test_crew_status_runs_the_claims_script_and_changes_nothing(self):
        crew = Path(__file__).resolve().parent.parent
        text = " ".join((crew / "commands" / "status.md").read_text(encoding="utf-8").split())
        self.assertIn("python {{PLUGIN_ROOT}}/skills/ticket-claims/scripts/claims.py status", text)
        self.assertIn("changes nothing", text.lower())
        self.assertIn("/crew:release #N", text)
        self.assertIn("folder gone", text)


class ReleaseCommandTest(unittest.TestCase):
    def test_crew_release_runs_the_claims_script_and_never_deletes_by_hand(self):
        crew = Path(__file__).resolve().parent.parent
        text = " ".join((crew / "commands" / "release.md").read_text(encoding="utf-8").split())
        self.assertIn("python {{PLUGIN_ROOT}}/skills/ticket-claims/scripts/claims.py release --issue", text)
        self.assertIn("never delete a claim file by hand", text.lower())
        manifest = json.loads((crew / "plugin.json").read_text(encoding="utf-8"))
        self.assertIn("ticket-claims", manifest["shared_skills"])

    def test_the_crew_workflow_names_claims(self):
        skill = Path(__file__).resolve().parent.parent.parent / "_shared" / "skills" / "crew-workflow" / "SKILL.md"
        text = " ".join(skill.read_text(encoding="utf-8").split())
        self.assertIn("/crew:release #N", text)
        self.assertIn("claimed by another folder", text)

if __name__ == "__main__":
    unittest.main(verbosity=2)
